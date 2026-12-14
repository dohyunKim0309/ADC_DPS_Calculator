"""macOS 포팅 오프라인 테스트 — sys.platform 과 지연 import 모듈(Quartz, mss, pynput, HIServices,
subprocess 의 say)을 가짜로 바꿔 Linux 에서 돈다. 실제 Mac 동작(창 이름·권한·경로)은 검증하지 못한다.
"""
from __future__ import annotations

import re
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from coach.vision import capture as cap

REPO = Path(__file__).resolve().parents[2]


# ─────────────────────────── 가짜 Quartz / mss ───────────────────────────
def _win(owner, name, x, y, w, h, layer=0, pid=100, num=1):
    d = {"kCGWindowOwnerName": owner, "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h},
         "kCGWindowLayer": layer, "kCGWindowOwnerPID": pid, "kCGWindowNumber": num}
    if name is not None:
        d["kCGWindowName"] = name
    return d


def fake_quartz(windows, *, pixel_w=2880, point_w=1440, preflight=True, display=(0, 0, 1440, 900)):
    """Quartz 의 필요한 부분만. preflight=None 이면 CGPreflightScreenCaptureAccess 가 없는 구버전 흉내."""
    q = types.ModuleType("Quartz")
    q.kCGWindowListOptionOnScreenOnly = 1
    q.kCGWindowListExcludeDesktopElements = 16
    q.kCGNullWindowID = 0
    q.CGWindowListCopyWindowInfo = lambda opts, wid: list(windows)
    q.CGMainDisplayID = lambda: 1
    q.CGDisplayCopyDisplayMode = lambda d: "mode"
    q.CGDisplayModeGetPixelWidth = lambda m: pixel_w
    q.CGDisplayModeGetWidth = lambda m: point_w
    x, y, w, h = display
    q.CGDisplayBounds = lambda d: SimpleNamespace(origin=SimpleNamespace(x=x, y=y),
                                                  size=SimpleNamespace(width=w, height=h))
    if preflight is not None:
        q.CGPreflightScreenCaptureAccess = lambda: preflight
    return q


class FakeMSS:
    """mss.mss() 대체: 요청(포인트)을 기록하고 Retina 배율만큼 큰 BGRA 이미지를 돌려준다."""

    def __init__(self, scale=2.0, value=120):
        self.scale = scale
        self.value = value
        self.requests = []

    def grab(self, mon):
        self.requests.append(dict(mon))
        h, w = int(mon["height"] * self.scale), int(mon["width"] * self.scale)
        return np.full((h, w, 4), self.value, np.uint8)


@pytest.fixture
def mac(monkeypatch):
    """darwin 흉내 + Quartz/mss 주입 헬퍼."""
    monkeypatch.setattr(sys, "platform", "darwin")
    cap._LAST_MAC_LOG[0] = None

    def install(windows, sct=None, **kw):
        q = fake_quartz(windows, **kw)
        monkeypatch.setitem(sys.modules, "Quartz", q)
        sct = sct or FakeMSS()
        monkeypatch.setitem(sys.modules, "mss", SimpleNamespace(mss=lambda: sct))
        return q, sct
    return install


GAME = _win("League Of Legends", "League of Legends (TM) Client", 100, 50, 1280, 720, pid=200, num=7)
LOBBY = _win("LeagueClientUx", "League of Legends", 0, 0, 1600, 900, pid=300, num=8)
TERM = _win("Terminal", "zsh", 0, 0, 800, 600, pid=400, num=9)


# ─────────────────────────── 창 찾기 · Retina ───────────────────────────
def test_list_and_pick_mac_game_window_excludes_lobby():
    q = fake_quartz([LOBBY, TERM, GAME, _win("League Of Legends", "tooltip", 0, 0, 50, 20, layer=25)])
    wins = cap.list_mac_windows(q)
    assert len(wins) == 4 and wins[2].owner == "League Of Legends" and wins[2].width == 1280
    g = cap.pick_mac_game_window(wins)
    assert g is not None and g.window_id == 7          # 로비(LeagueClientUx)·툴팁(layer≠0)은 제외


def test_pick_mac_game_window_tolerant_naming():
    # [Hypothesis] 제목이 없거나(권한 없음) 다른 표기여도 소유자 이름으로 찾는다
    w = cap.list_mac_windows(fake_quartz([_win("LeagueofLegends", None, 0, 0, 1920, 1080), TERM]))
    assert cap.pick_mac_game_window(w).owner == "LeagueofLegends"
    assert cap.pick_mac_game_window(cap.list_mac_windows(fake_quartz([TERM, LOBBY]))) is None


def test_retina_math_points_pixels_roundtrip():
    assert cap.points_to_pixels((100, 50, 1280, 720), 2.0) == (200, 100, 2560, 1440)
    assert cap.pixels_to_points((200, 100, 2560, 1440), 2.0) == (100, 50, 1280, 720)
    assert cap.pixels_to_points((10, 10, 10, 10), 0) == (10, 10, 10, 10)


def test_backing_scale_from_display_mode_and_fallback(monkeypatch):
    assert cap.mac_backing_scale(fake_quartz([], pixel_w=2880, point_w=1440)) == 2.0
    assert cap.mac_backing_scale(fake_quartz([], pixel_w=1920, point_w=1920)) == 1.0
    broken = fake_quartz([])
    broken.CGDisplayCopyDisplayMode = lambda d: (_ for _ in ()).throw(RuntimeError("x"))
    monkeypatch.setitem(sys.modules, "AppKit", None)       # AppKit 도 없으면 1.0
    assert cap.mac_backing_scale(broken) == 1.0


def test_find_game_window_returns_pixels_on_retina(mac, caplog):
    mac([LOBBY, GAME])
    with caplog.at_level("INFO", logger="coach.vision.capture"):
        assert cap.find_game_window() == (200, 100, 2560, 1440)
    assert "League Of Legends" in caplog.text and "2560x1440px" in caplog.text


def test_find_game_window_missing_logs_candidates(mac, caplog):
    mac([LOBBY, TERM])
    with caplog.at_level("WARNING", logger="coach.vision.capture"):
        assert cap.find_game_window() is None
    assert "LeagueClientUx" in caplog.text


def test_screen_source_grabs_roi_in_pixel_space(mac):
    _, sct = mac([GAME])
    rect = cap.MinimapRect(2100, 1000, 400)            # 창 기준 픽셀(2560x1440 프레임)
    src = cap.ScreenMinimapSource(rect)
    img = src.grab()
    # mss 에는 포인트로: (창 픽셀 200+2100, 100+1000) / 2 = (1150, 550), 400px / 2 = 200pt
    assert sct.requests[-1] == {"left": 1150, "top": 550, "width": 200, "height": 200}
    assert img.shape == (400, 400, 3)                   # 결과는 요청 픽셀 크기 그대로


def test_screen_source_resizes_when_scale_guess_is_off(mac):
    _, sct = mac([GAME], sct=FakeMSS(scale=1.0))       # 실제 캡처는 1배인데 배율 추정은 2배
    img = cap.ScreenMinimapSource(cap.MinimapRect(0, 0, 300)).grab()
    assert img.shape == (300, 300, 3)                   # ROI 크기는 프레임 픽셀 공간으로 유지


# ─────────────────────────── 권한 ───────────────────────────
def test_permission_missing_preflight_raises_korean_message(mac):
    mac([GAME], preflight=False)
    with pytest.raises(cap.ScreenRecordingPermissionMissing) as ei:
        cap.ScreenMinimapSource(cap.MinimapRect(0, 0, 100))
    assert "화면 기록" in str(ei.value) and "개인정보 보호 및 보안" in str(ei.value)
    ok, why = cap.capture_support()
    assert not ok and "화면 기록" in why


def test_permission_heuristic_without_preflight():
    hidden = [_win("League Of Legends", None, 0, 0, 1280, 720, pid=1), _win("Finder", None, 0, 0, 800, 600, pid=2)]
    q = fake_quartz(hidden, preflight=None)
    assert cap.mac_screen_recording_allowed(q) is False
    assert cap.mac_screen_recording_allowed(fake_quartz([GAME, TERM], preflight=None)) is True


def test_grab_screen_black_frame_means_permission(mac):
    mac([GAME], sct=FakeMSS(value=0))
    with pytest.raises(cap.ScreenRecordingPermissionMissing):
        cap.grab_screen()


def test_grab_screen_uses_game_window_on_mac(mac):
    _, sct = mac([GAME])
    img = cap.grab_screen()
    assert img.shape == (1440, 2560, 3) and sct.requests[-1]["width"] == 1280


def test_blank_frames_warn_once(mac, caplog):
    mac([GAME], sct=FakeMSS(value=0))
    src = cap.ScreenMinimapSource(cap.MinimapRect(0, 0, 50))
    with caplog.at_level("WARNING", logger="coach.vision.capture"):
        for _ in range(cap.BLANK_FRAMES_BEFORE_WARN + 3):
            src.grab()
    assert sum("검은 화면" in r.getMessage() for r in caplog.records) == 1


def test_capture_support_other_platforms(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    ok, why = cap.capture_support()
    assert not ok and "Windows/macOS" in why
    with pytest.raises(cap.CaptureUnavailable):
        cap.find_game_window()


def test_request_screen_recording_once_before_game(mac):
    """채팅 읽기용 화면 기록 권한(최종 리뷰): 채팅 캡처는 게임 중에만 돌므로 시작 때 확인하고, 없으면 한 번 요청해
    macOS 대화상자를 게임 전에 띄운다. 있으면 요청하지 않는다."""
    calls = []
    q, _ = mac([GAME], preflight=True)
    q.CGRequestScreenCaptureAccess = lambda: calls.append("req") or False
    ok, why = cap.request_mac_screen_recording()
    assert ok and "권한 있음" in why and calls == []
    q, _ = mac([GAME], preflight=False)
    q.CGRequestScreenCaptureAccess = lambda: calls.append("req") or False
    ok, why = cap.request_mac_screen_recording()
    assert not ok and calls == ["req"]
    assert "요청" in why and "다시" in why and "LoLCoach" in why           # 허용한 뒤 다시 켜라는 안내
    q.CGRequestScreenCaptureAccess = lambda: True                           # 요청 즉시 허용된 경우
    ok, why = cap.request_mac_screen_recording()
    assert ok and "권한 있음" in why


def test_request_screen_recording_fallbacks(monkeypatch):
    """macOS 아님·Quartz 없음·구버전(확인/요청 함수 없음)이면 (False, 사유) — 예외 없음, 요청도 없음."""
    monkeypatch.setattr(sys, "platform", "linux")
    ok, why = cap.request_mac_screen_recording()
    assert not ok and "macOS" in why
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "Quartz", None)                        # import 실패
    ok, why = cap.request_mac_screen_recording()
    assert not ok and "Quartz" in why
    ok, why = cap.request_mac_screen_recording(fake_quartz([GAME], preflight=None))
    assert not ok and "10.15" in why
    q = fake_quartz([GAME], preflight=False)                                # 확인은 되는데 요청 함수가 없음
    ok, why = cap.request_mac_screen_recording(q)
    assert not ok and "화면 기록" in why


def test_app_vision_probe_reports_mac_permission(mac):
    from coach.app import _probe_vision
    mac([GAME], preflight=False)
    cfg = SimpleNamespace(get=lambda k, d=None: True if k == "vision.enabled" else d)
    worker, get, feat = _probe_vision(cfg, SimpleNamespace(no_vision=False))
    assert worker is None and not feat.on and "화면 기록" in feat.detail


# ─────────────────────────── game.cfg 경로 ───────────────────────────
def test_game_cfg_candidates_per_platform():
    mac = [str(p) for p in cap.game_cfg_candidates("darwin")]
    assert "/Applications/League of Legends.app/Contents/LoL/Config/game.cfg" in mac
    assert any(p.endswith("Applications/League of Legends.app/Contents/LoL/Game/Config/game.cfg")
               and not p.startswith("~") for p in mac)
    assert [str(p) for p in cap.game_cfg_candidates("win32")] == list(cap.GAME_CFG_CANDIDATES)
    assert cap.game_cfg_candidates("linux") == []
    assert all(p.name == "PersistedSettings.json" for p in cap.persisted_settings_candidates("darwin"))


def test_read_game_cfg_falls_back_to_persisted_settings(tmp_path, monkeypatch):
    d = tmp_path / "Config"
    d.mkdir()
    (d / "PersistedSettings.json").write_text(
        '{"files": [{"name": "Game.cfg", "sections": [{"name": "HUD", "settings": ['
        '{"name": "MinimapScale", "value": "2.0"}, {"name": "FlipMiniMap", "value": "1"}]}]},'
        '{"name": "Input.ini", "sections": []}]}', encoding="utf-8")
    monkeypatch.setattr(cap, "config_dirs", lambda platform=None: [d])
    s = cap.minimap_settings(cap.read_game_cfg())
    assert s["scale"] == 2.0 and s["flip"] is True
    (d / "game.cfg").write_text("[HUD]\nMinimapScale=0.5\n", encoding="utf-8")   # game.cfg 가 우선
    assert cap.minimap_settings(cap.read_game_cfg())["scale"] == 0.5


# ─────────────────────────── say 싱크 ───────────────────────────
class FakeProc:
    def __init__(self, cmd, rc=0, block=False):
        self.cmd = cmd
        self.rc = rc
        self._done = threading.Event()
        self.started = threading.Event()
        self.terminated = False
        if not block:
            self._done.set()

    def wait(self):
        self.started.set()
        self._done.wait(5)
        return -15 if self.terminated else self.rc

    def poll(self):
        return None if not self._done.is_set() else self.rc

    def terminate(self):
        self.terminated = True
        self._done.set()


def test_say_command_construction():
    from coach.io.speech import SaySink
    s = SaySink(voice="Yuna", rate=210)
    assert s.command("용 1분 전") == ["say", "-v", "Yuna", "-r", "210", "용 1분 전"]
    assert SaySink(voice=None).command("-5초") == ["say", " -5초"]


def test_say_sink_runs_and_falls_back_to_default_voice():
    from coach.io.speech import ConsoleSink, SaySink
    procs, lines = [], []

    def popen(cmd, **kw):
        procs.append(FakeProc(cmd, rc=1 if "-v" in cmd else 0))
        return procs[-1]
    s = SaySink(voice="Nope", console=ConsoleSink(lines.append), popen=popen)
    s.say("안녕")
    assert [p.cmd for p in procs] == [["say", "-v", "Nope", "안녕"], ["say", "안녕"]]
    assert s.voice is None and any("기본 목소리" in x for x in lines)


def test_say_sink_stop_interrupts_current_utterance():
    from coach.io.speech import ConsoleSink, SaySink
    procs = []

    def popen(cmd, **kw):
        procs.append(FakeProc(cmd, block=True))
        return procs[-1]
    s = SaySink(voice="Yuna", console=ConsoleSink(lambda _: None), popen=popen)
    t = threading.Thread(target=s.say, args=("긴 문장",))
    t.start()
    for _ in range(100):
        if procs and procs[0].started.is_set():
            break
        threading.Event().wait(0.01)
    s.stop()
    t.join(2)
    assert not t.is_alive() and procs[0].terminated and len(procs) == 1   # 끊긴 건 재시도하지 않는다


def test_speech_queue_priority0_interrupts_say():
    from coach.io.speech import SaySink, SpeechQueue
    from coach.live.state import Alert  # noqa: F401 — 실제 Alert 타입 사용 확인
    s = SaySink(popen=lambda cmd, **kw: FakeProc(cmd))
    stops = []
    s.stop = lambda: stops.append(1)
    q = SpeechQueue(s)
    q._speaking = SimpleNamespace(interruptible=True, priority=2)
    q.push(_alert("urgent", 0))
    assert stops == [1]


def _alert(text, pri):
    from coach.live.state import Alert
    import inspect
    params = inspect.signature(Alert).parameters
    kw = {"text": text, "priority": pri}
    for name, val in (("key", text), ("source", "rules"), ("created_at", 0.0), ("ttl", 30.0)):
        if name in params:
            kw[name] = val
    return Alert(**kw)


def test_make_sink_picks_say_on_mac(monkeypatch):
    import shutil
    import subprocess
    from coach.io import speech
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/say")
    out = "Alice   it_IT    # Ciao\nYuna    ko_KR    # 안녕하세요. 제 이름은 유나입니다.\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out))
    sink, why = speech.make_sink(tts_cfg={"enabled": True, "engine": "auto", "rate": 200})
    assert isinstance(sink, speech.SaySink) and sink.voice == "Yuna" and sink.rate == 200
    assert "say" in why and "Yuna" in why
    sink, why = speech.make_sink(tts_cfg={"engine": "console"})
    assert isinstance(sink, speech.ConsoleSink)
    monkeypatch.setattr(sys, "platform", "win32")
    sink, why = speech.make_sink(tts_cfg={"engine": "say"})
    assert isinstance(sink, speech.ConsoleSink) and "macOS" in why


def test_pick_say_voice_korean_fallback():
    from coach.io.speech import parse_say_voices, pick_say_voice
    v = parse_say_voices("Eddy (Korean (South Korea)) ko_KR    # 안녕\nAlex    en_US    # hi\n")
    assert v == [("Eddy (Korean (South Korea))", "ko_KR"), ("Alex", "en_US")]
    # 2026-12-14 사용자 결정: 장난감 목소리(Eddy·Flo·Grandma…)는 자동으로 고르지 않는다(예전: 첫 한국어 목소리 Eddy)
    assert pick_say_voice("Yuna", v)[0] is None
    assert pick_say_voice("Yuna", [("Alex", "en_US")])[0] is None
    assert pick_say_voice("Eddy (Korean (South Korea))", v)[0] == "Eddy (Korean (South Korea))"   # 직접 적으면 그대로


# 사용자 맥의 실제 `say -v '?'` 출력(2026-12-14, 프리미엄·향상된 목소리 내려받은 뒤) — 한국어 줄 + 다른 언어 몇 줄.
SAY_LIST_2026_12_14 = """\
Alex                en_US    # Most people recognize me by my voice.
Eddy (한국어(한국))      ko_KR    # 안녕하세요. 제 이름은 Eddy입니다.
Flo (한국어(한국))       ko_KR    # 안녕하세요. 제 이름은 Flo입니다.
Grandma (이탈리아어(이탈리아)) it_IT    # Ciao! Mi chiamo Grandma.
Grandma (한국어(한국))   ko_KR    # 안녕하세요. 제 이름은 Grandma입니다.
Grandpa (한국어(한국))   ko_KR    # 안녕하세요. 제 이름은 Grandpa입니다.
Jian (Premium)      ko_KR    # 안녕하세요. 제 이름은 지안입니다.
Suhyun (Enhanced)   ko_KR    # 안녕하세요. 제 이름은 수현입니다.
Reed (한국어(한국))      ko_KR    # 안녕하세요. 제 이름은 Reed입니다.
Rocko (한국어(한국))     ko_KR    # 안녕하세요. 제 이름은 Rocko입니다.
Sandy (한국어(한국))     ko_KR    # 안녕하세요. 제 이름은 Sandy입니다.
Shelley (한국어(한국))   ko_KR    # 안녕하세요. 제 이름은 Shelley입니다.
Sora (Enhanced)     ko_KR    # 안녕하세요. 제 이름은 소라입니다.
Yuna                ko_KR    # 안녕하세요. 제 이름은 유나입니다.
Yuna (Enhanced)     ko_KR    # 안녕하세요. 제 이름은 유나입니다.
Yuna (Premium)      ko_KR    # 안녕하세요. 제 이름은 유나입니다.
"""


def test_parse_say_voices_names_with_spaces_and_parentheses():
    from coach.io.speech import parse_say_voices
    v = parse_say_voices(SAY_LIST_2026_12_14)
    ko = [n for n, loc in v if loc == "ko_KR"]
    assert "Jian (Premium)" in ko and "Yuna (Premium)" in ko and "Suhyun (Enhanced)" in ko and "Yuna" in ko
    assert "Eddy (한국어(한국))" in ko and len(ko) == 14
    assert ("Grandma (이탈리아어(이탈리아))", "it_IT") in v          # 이름과 로캘 사이 공백 하나


def test_pick_say_voice_auto_premium_enhanced_yuna():
    """tts_voice 가 null 이면 설치된 한국어 목소리 중 Premium > Enhanced > Yuna, 같은 등급은 이름순(결정적)."""
    import random
    from coach.io.speech import parse_say_voices, pick_say_voice
    v = parse_say_voices(SAY_LIST_2026_12_14)
    assert pick_say_voice(None, v)[0] == "Jian (Premium)"
    for seed in range(5):                               # 목록 순서가 달라도 같은 목소리
        w = list(v)
        random.Random(seed).shuffle(w)
        assert pick_say_voice(None, w)[0] == "Jian (Premium)"
    enhanced = [x for x in v if "Premium" not in x[0]]
    assert pick_say_voice(None, enhanced)[0] == "Sora (Enhanced)"
    assert pick_say_voice(None, [("Yuna", "ko_KR"), ("Yuna (향상됨)", "ko_KR")])[0] == "Yuna (향상됨)"
    compact = [x for x in v if "(" not in x[0] or "한국어" in x[0]]   # Yuna + 장난감 목소리뿐
    name, why = pick_say_voice(None, compact)
    assert name == "Yuna" and "음성 관리" in why and "손쉬운 사용" in why   # 압축 목소리뿐이면 내려받기 안내
    name, why = pick_say_voice(None, [x for x in v if x[0].startswith(("Eddy", "Flo", "Grandma", "Alex"))])
    assert name is None and "음성 관리" in why                          # 장난감 목소리는 자동으로 안 고른다
    assert "음성 관리" not in pick_say_voice(None, v)[1]                 # 좋은 목소리가 있으면 안내 없음


def test_pick_say_voice_explicit_name_wins_exactly():
    from coach.io.speech import SaySink, parse_say_voices, pick_say_voice
    v = parse_say_voices(SAY_LIST_2026_12_14)
    assert pick_say_voice("Jian (Premium)", v) == ("Jian (Premium)", "Jian (Premium)")
    assert pick_say_voice("Yuna", v)[0] == "Yuna"                     # 명시값이 자동 선택보다 우선
    assert pick_say_voice("jian (premium)", v)[0] == "Jian (Premium)"
    name, why = pick_say_voice("Nope", v)                            # 없는 이름 → 자동 선택 + 이유
    assert name == "Jian (Premium)" and "Nope 없음" in why
    assert pick_say_voice(None, []) == ("Yuna", "Yuna(목록 확인 불가)")   # 목록을 못 읽으면 예전 기본값
    # 공백·괄호가 든 이름이 say -v 인자 하나로 그대로 간다(셸을 거치지 않는다)
    assert SaySink(voice="Jian (Premium)").command("안녕") == ["say", "-v", "Jian (Premium)", "안녕"]


def test_make_sink_auto_voice_and_explicit_voice(monkeypatch):
    import shutil
    import subprocess
    from coach.io import speech
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/say")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=SAY_LIST_2026_12_14))
    sink, why = speech.make_sink(tts_cfg={"enabled": True, "engine": "say"})           # tts_voice: null
    assert sink.voice == "Jian (Premium)" and why == "TTS(say, 목소리 Jian (Premium))"
    sink, why = speech.make_sink(tts_cfg={"engine": "say", "voice": "Yuna (Premium)"})
    assert sink.voice == "Yuna (Premium)" and "Yuna (Premium)" in why


# ─────────────────────────── pynput 핫키 ───────────────────────────
class _Mod:
    def __init__(self, n):
        self.n = n

    def __repr__(self):
        return f"Key.{self.n}"


def fake_pynput(trusted=True):
    """pynput.keyboard 의 HotKey/KeyCode/Listener 를 실제 동등성·해시 규칙(repr 해시)대로 흉내."""
    kb = types.ModuleType("pynput.keyboard")

    class KeyCode:
        def __init__(self, vk=None, char=None):
            self.vk, self.char = vk, char

        @classmethod
        def from_vk(cls, vk):
            return cls(vk=vk)

        @classmethod
        def from_char(cls, c):
            return cls(char=c)

        def __eq__(self, o):
            if not isinstance(o, KeyCode):
                return False
            if self.char is not None and o.char is not None:
                return self.char == o.char
            return self.vk == o.vk

        def __hash__(self):
            return hash(repr(self))

        def __repr__(self):
            return repr(self.char) if self.char is not None else f"<{self.vk}>"

    mods = {n: _Mod(n) for n in ("ctrl", "shift", "alt", "cmd")}
    SPACE_VK = 49
    Key = SimpleNamespace(**mods, ctrl_l=_Mod("ctrl_l"), shift_l=_Mod("shift_l"), alt_l=_Mod("alt_l"),
                          space=_Mod("space"))

    class HotKey:
        def __init__(self, keys, on_activate):
            self._state, self._keys, self._cb = set(), set(keys), on_activate

        @staticmethod
        def parse(s):
            out = []
            for t in s.split("+"):
                if len(t) == 1:
                    out.append(KeyCode.from_char(t.lower()))
                elif t[1:-1] in mods:
                    out.append(mods[t[1:-1]])
                elif t == "<space>":
                    out.append(KeyCode.from_vk(SPACE_VK))
                else:
                    out.append(KeyCode.from_vk(int(t[1:-1])))
            return out

        def press(self, k):
            if k in self._keys and k not in self._state:
                self._state.add(k)
                if self._state == self._keys:
                    self._cb()

        def release(self, k):
            self._state.discard(k)

    class Listener:
        instances = []

        def __init__(self, on_press, on_release):
            self.on_press, self.on_release = on_press, on_release
            self.started = self.stopped = False
            Listener.instances.append(self)

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

        def canonical(self, key):
            if isinstance(key, KeyCode) and key.char is not None:
                return KeyCode.from_char(key.char.lower())
            if key in (Key.ctrl_l,):
                return mods["ctrl"]
            if key in (Key.shift_l,):
                return mods["shift"]
            if key in (Key.alt_l,):
                return mods["alt"]
            if key is Key.space:
                return KeyCode.from_vk(SPACE_VK)
            return key

    kb.KeyCode, kb.Key, kb.HotKey, kb.Listener = KeyCode, Key, HotKey, Listener
    pkg = types.ModuleType("pynput")
    pkg.keyboard = kb
    hi = SimpleNamespace(AXIsProcessTrusted=lambda: trusted)
    return pkg, kb, hi


@pytest.fixture
def mac_input(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")

    def install(trusted=True):
        pkg, kb, hi = fake_pynput(trusted)
        monkeypatch.setitem(sys.modules, "pynput", pkg)
        monkeypatch.setitem(sys.modules, "pynput.keyboard", kb)
        monkeypatch.setitem(sys.modules, "HIServices", hi)
        return kb
    return install


def test_hotkey_defaults_and_combo_conversion():
    from coach.io.input import resolve_hotkey, to_pynput_combo
    assert resolve_hotkey("auto", "darwin") == "ctrl+shift+space"
    assert resolve_hotkey("auto", "win32") == "ctrl+alt+space"
    assert resolve_hotkey(None) == "" and resolve_hotkey("ctrl+alt+y") == "ctrl+alt+y"
    assert to_pynput_combo("ctrl+shift+space", "darwin") == "<ctrl>+<shift>+<space>"
    assert to_pynput_combo("Ctrl+Option+V", "darwin") == "<ctrl>+<alt>+<9>"
    assert to_pynput_combo("ctrl+alt+v", "win32") == "<ctrl>+<alt>+v"


def test_pynput_push_to_talk_fires_brief_on_mac(mac_input):
    from coach.io.input import PushToTalk
    kb = mac_input()
    calls = []
    ptt = PushToTalk("auto", on_text=lambda t: None, on_press_no_stt=lambda: calls.append("shop"),
                     approve_hotkey="ctrl+alt+y", on_approve=lambda: calls.append("approve"))
    ok, why = ptt.start()
    assert ok and "ctrl+shift+space" in why and "ctrl+alt+y" in why
    lst = kb.Listener.instances[-1]
    assert lst.started
    for k in (kb.Key.ctrl_l, kb.Key.shift_l, kb.Key.space):
        lst.on_press(k)
    assert calls == ["shop"]
    for k in (kb.Key.space, kb.Key.shift_l, kb.Key.ctrl_l):
        lst.on_release(k)
    # ⌥ 를 누르면 문자가 바뀐다(⌥Y → '¥'): 키코드(16)로 맞춰야 승인 핫키가 동작
    for k in (kb.Key.ctrl_l, kb.Key.alt_l, kb.KeyCode(vk=16, char="¥")):
        lst.on_press(k)
    assert calls == ["shop", "approve"]
    ptt.stop()
    assert lst.stopped


def test_pynput_release_key_callback(mac_input):
    from coach.io.input import PynputHotkeys
    kb = mac_input()
    hk = PynputHotkeys(kb, platform="darwin")
    rel = []
    hk.on_release_key("space", lambda e: rel.append(e))
    kb.Listener.instances[-1].on_release(kb.Key.space)
    assert rel == [kb.Key.space]


def test_pynput_without_accessibility_gives_korean_hint(mac_input):
    from coach.io.input import PushToTalk
    mac_input(trusted=False)
    ok, why = PushToTalk("auto", on_text=lambda t: None, on_press_no_stt=lambda: None).start()
    assert not ok and "손쉬운 사용" in why


def test_pynput_missing_reports_install_hint(monkeypatch):
    from coach.io.input import PushToTalk
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "pynput", None)
    monkeypatch.setitem(sys.modules, "pynput.keyboard", None)
    ok, why = PushToTalk.available()
    assert not ok and "pynput" in why


# ─────────────────────────── requirements 마커 ───────────────────────────
def test_requirements_coach_platform_markers():
    from packaging.requirements import Requirement
    reqs = {}
    for line in (REPO / "requirements-coach.txt").read_text(encoding="utf-8").splitlines():
        body = line.lstrip("#").strip()
        body = re.split(r"\s+#", body, maxsplit=1)[0].strip()
        if not re.match(r"^[A-Za-z][A-Za-z0-9._-]*\s*(>=|==|~=|;|$)", body):
            continue
        try:
            r = Requirement(body)
        except Exception:
            continue
        reqs[r.name.lower()] = r

    def on(name, plat):
        m = reqs[name].marker
        return True if m is None else m.evaluate({"sys_platform": plat})
    for name, mac_, win_ in (("pynput", True, False), ("pyobjc-framework-quartz", True, False),
                             ("dxcam", False, True), ("pyttsx3", False, True), ("keyboard", False, True),
                             ("mss", True, True), ("pyyaml", True, True)):
        assert on(name, "darwin") is mac_, name
        assert on(name, "win32") is win_, name

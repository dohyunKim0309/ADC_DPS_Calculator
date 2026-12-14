# -*- coding: utf-8 -*-
"""앱 통합(Task 7) — 오버레이 모드·주문 클릭·조용히·채팅·앱 묶음 재실행·비용 장부·설정/CLI.

게임·마이크·네트워크·실제 창 없이 돈다: 오버레이 호스트는 가짜(``FakeHost``)를 주입하고, 앱 묶음 실행은
가짜 ``open`` 프로세스·가짜 실행 앱 목록으로 흉내 낸다. 리플레이 픽스처는 ``fixtures/app/mini_replay.jsonl.gz``
(게임 9:00~10:00, 10초 간격 7개, 적 = Yorick/Bel'Veth/Hwei/Caitlyn/Janna, 9:18 내가 죽음).
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import coach.app as app_mod
from coach.agent.coach_agent import CAP_REASON, FakeClient, FakeResponse
from coach.agent.usage_ledger import UsageLedger
from coach.app import AppOptions, CoachApp, main
from coach.live.client import ReplaySource
from coach.live.state import Alert

FIX = Path(__file__).parent / "fixtures" / "app" / "mini_replay.jsonl.gz"
CONTRACT_KEYS = {"v", "mode", "game_time", "icon_base", "buy", "timers", "alert", "enemies"}
CAIT = "Player10#TEST"           # 적 원딜 케이틀린(SummonerHaste, SummonerFlash)


@pytest.fixture(autouse=True)
def _hermetic_config(tmp_path, monkeypatch):
    """사용자 ~/.lolcoach/config.yaml 대신 빈 오버라이드(기본 default.yaml 값으로 검사). 앱 묶음 표시도 지운다."""
    empty = tmp_path / "_empty_override.yaml"
    empty.write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("LOLCOACH_CONFIG", str(empty))
    monkeypatch.delenv("LOLCOACH_IN_BUNDLE", raising=False)


def _opts(lines, **kw):
    base = dict(mode="replay", replay_path=str(FIX), speed=0.0, text_only=True, no_input=True, no_vision=True,
                no_reco=True, no_llm=True, threaded_speech=False, print_fn=lines.append)
    base.update(kw)
    return AppOptions(**base)


def _snaps():
    return [s.data for s in ReplaySource(str(FIX), speed=0)]


class FakeHost:
    """OverlayHost 흉내: call_every 로 받은 함수를 start() 안에서(메인 스레드) 돌리고 close() 까지 블록한다.

    script(host) 가 있으면 매 틱마다 부른다(웹 클릭 흉내 — 메인 스레드에서 on_message 를 부르는 것과 같다).
    """

    def __init__(self, on_message, script=None):
        self.on_message = on_message
        self.script = script
        self.pushes = []
        self.visible = []
        self.periodic = []
        self.closed = threading.Event()
        self.start_thread = None
        self.interrupted = False

    def call_every(self, interval, fn):
        self.periodic.append((interval, fn))

    def push(self, state):
        json.dumps(state)                       # 계약: JSON 직렬화 가능
        self.pushes.append(state)

    def set_visible(self, v):
        self.visible.append(bool(v))

    def close(self):
        self.closed.set()

    def start(self):
        self.start_thread = threading.current_thread()
        deadline = time.monotonic() + 20
        while not self.closed.is_set() and time.monotonic() < deadline:
            for _interval, fn in self.periodic:
                fn()
            if self.script is not None:
                self.script(self)
            self.closed.wait(0.005)


# ─────────────────────────── 오버레이 모드 ───────────────────────────
def test_overlay_mode_runs_poll_in_worker():
    """오버레이 모드: 호스트는 메인 스레드, 폴링은 워커 스레드. 상태 JSON 이 계약 키로 들어간다."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    poll_threads = []
    orig = app.on_data

    def on_data(d):
        poll_threads.append(threading.current_thread())
        orig(d)
    app.on_data = on_data
    hosts = []

    def factory(on_message):
        h = FakeHost(on_message)
        hosts.append(h)
        return h
    n = app.run_with_overlay(host_factory=factory)
    app.shutdown()
    host = hosts[0]
    assert n == 7
    assert host.start_thread is threading.main_thread()
    assert poll_threads and all(t is not threading.main_thread() for t in poll_threads)
    assert host.closed.is_set()                              # 리플레이가 끝나면 워커가 오버레이를 닫는다
    assert len(host.pushes) >= 1
    last = host.pushes[-1]
    assert set(last) == CONTRACT_KEYS
    assert last["mode"] == "replay" and last["game_time"] == 600.0 and len(last["enemies"]) == 5
    assert host.visible and all(host.visible)                # 리플레이는 롤 없이 항상 표시(스펙 §6.7)
    assert not [l for l in lines if "error" in l.lower() or "오류" in l], lines


def test_overlay_host_failure_falls_back_to_console_run():
    """호스트를 만들지 못하면 로그만 남기고 기존 run() 을 그대로 돈다(음성 코치는 계속, 스펙 §6.1)."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()

    def factory(on_message):
        raise RuntimeError("PyObjC 없음")
    n = app.run_with_overlay(host_factory=factory)
    app.shutdown()
    assert n == 7
    assert any(l.startswith("[overlay]") and "PyObjC 없음" in l for l in lines), lines


def test_spell_click_message_records_silently():
    """웹 주문 클릭 → hub.spell_click → 즉시 상태 다시 넣기. 두 번째 클릭은 취소.
    클릭은 말로 받지 않는다(사용자 결정 2026-12-14: 받기 문장은 음성 입력에만) — 콘솔 로그 한 줄만."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    clicked = threading.Event()
    seen = {}
    orig = app.on_data

    def on_data(d):
        orig(d)
        clicked.wait(5.0)                        # 첫 상태 뒤 클릭이 처리될 때까지 워커를 잡아 둔다

    app.on_data = on_data

    def script(host):
        if clicked.is_set() or app.hub.state is None:
            return
        before = len(host.pushes)
        host.on_message({"type": "spell_click", "player": CAIT, "spell": "SummonerFlash"})
        seen["after_click"] = host.pushes[before:]
        seen["phase1"] = app.hub.spells.phase(CAIT, "SummonerFlash", app.hub.game_time())[0]
        host.on_message({"type": "spell_click", "player": CAIT, "spell": "SummonerFlash"})
        seen["phase2"] = app.hub.spells.phase(CAIT, "SummonerFlash", app.hub.game_time())[0]
        host.on_message({"type": "spell_click", "player": "Nobody#X", "spell": "SummonerFlash"})
        host.on_message({"type": "minimize", "panel": "spells", "value": True})
        host.on_message({"type": "spell_click"})                 # 모양이 이상해도 죽지 않는다
        seen["thread"] = threading.current_thread()
        clicked.set()

    app.run_with_overlay(host_factory=lambda on_message: FakeHost(on_message, script))
    app.shutdown()
    assert clicked.is_set() and seen["thread"] is threading.main_thread()
    assert seen["phase1"] == "cooldown" and seen["phase2"] == "ready"
    after = seen["after_click"]
    assert after, "클릭 직후 상태를 다시 넣어야 한다"
    cait = [e for e in after[0]["enemies"] if e["id"] == CAIT][0]
    assert [s["phase"] for s in cait["spells"] if s["key"] == "SummonerFlash"] == ["cooldown"]
    assert not [a for a in app.speech.spoken if a.source == "ack"]          # 클릭은 조용히
    assert [l for l in lines if l.startswith("[overlay] 주문 클릭: ")][:2] == [
        "[overlay] 주문 클릭: Caitlyn 노플", "[overlay] 주문 클릭: Caitlyn 플 취소"]
    assert not [l for l in lines if "error" in l.lower() or "오류" in l], lines


def test_perf_logged_only_when_slow_and_visible(monkeypatch):
    """perf 메시지: 보일 때 fps < 30 만 [overlay] fps=… 로그(앱 묶음이 아니면 게임 모드 감속 안내). 숨김 중엔 무시."""
    monkeypatch.setattr(app_mod, "PERF_GRACE_S", 0.0)
    monkeypatch.delenv("LOLCOACH_IN_BUNDLE", raising=False)
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    sent = threading.Event()
    orig = app.on_data

    def on_data(d):
        orig(d)
        sent.wait(5.0)
    app.on_data = on_data

    def script(host):
        if sent.is_set() or not host.visible:
            return
        host.on_message({"type": "perf", "page": "coach", "fps": 59.8})
        host.on_message({"type": "perf", "page": "spells", "fps": 12.5})
        host.on_message({"type": "perf", "page": "spells", "fps": 11.0})       # 같은 패널은 드물게만
        sent.set()

    app.run_with_overlay(host_factory=lambda on_message: FakeHost(on_message, script))
    perf = [l for l in lines if "fps=" in l]
    assert len(perf) == 1 and perf[0].startswith("[overlay] fps=12.5") and "게임 모드" in perf[0], lines
    # 숨김 중(웹 rAF 가 멈춰 fps 0 이 올 수 있다) → 무시
    app._overlay_visible = False
    app.on_overlay_message({"type": "perf", "page": "coach", "fps": 0})
    app.shutdown()
    assert len([l for l in lines if "fps=" in l]) == 1


# ─────────────────────────── 기존 경로 유지 ───────────────────────────
OLD_FEATURES = ["설정", "정적 데이터", "타이머", "소환사 주문 추적", "규칙 엔진", "아이템 추천", "킬각", "미니맵",
                "출력", "LLM 코치", "입력", "상태 소스"]


def _feature_names(status):
    return [l.strip()[6:].split(":")[0] for l in status[1:]]


def test_no_overlay_path_unchanged(monkeypatch, capsys):
    """오버레이가 꺼지면(배속 0 리플레이·--no-overlay) 기존 run() 이 메인 스레드에서 돌고 자기 점검 줄이 유지된다."""
    def boom(self, host_factory=None):
        raise AssertionError("run_with_overlay 를 부르면 안 된다")
    monkeypatch.setattr(CoachApp, "run_with_overlay", boom)
    monkeypatch.setattr(app_mod, "_run_bundle", lambda *a, **k: pytest.fail("앱 묶음 재실행 금지(리플레이)"))
    rc = main(["--replay", str(FIX), "--speed", "0", "--no-llm", "--text-only", "--no-input", "--no-vision"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "코치 자기 점검" in out and "종료(상태 7개 처리" in out
    assert "[OFF] 오버레이: 리플레이 배속 0" in out

    threads = []
    orig = CoachApp.on_data

    def on_data(self, d):
        threads.append(threading.current_thread())
        orig(self, d)
    monkeypatch.setattr(CoachApp, "on_data", on_data)
    rc = main(["--replay", str(FIX), "--speed", "1000", "--no-overlay", "--no-llm", "--text-only", "--no-input",
               "--no-vision", "--no-reco"])
    assert rc == 0 and threads and all(t is threading.main_thread() for t in threads)
    assert "[OFF] 오버레이: --no-overlay" in capsys.readouterr().out

    lines = []
    app = CoachApp(_opts(lines))
    status = app.build()
    names = _feature_names(status)
    assert [n for n in names if n in OLD_FEATURES] == OLD_FEATURES          # 기존 줄·순서 그대로
    assert {"오버레이", "채팅 읽기", "비용 장부"} <= set(names)
    assert app.run() == 7
    app.shutdown()


# ─────────────────────────── 조용히 ───────────────────────────
def test_quiet_until_suppresses_speech():
    """"조용히" → hub.flags["quiet_until"] 동안 교전으로 판정(자동 감지가 아니어도), 받기는 그대로 말한다."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    snaps = _snaps()
    app.on_data(snaps[0])                                        # 9:00
    app.commands.handle("조용히")
    assert app.hub.flags["quiet_until"] == pytest.approx(600.0)
    app.on_data(snaps[1])                                        # 9:10 — 자동 감지는 교전 아님
    assert app.speech.in_fight is True and app.hub.flags["fight"] is True
    app.speech.push(Alert(key="test:info", text="정보 알림", priority=2, created_at=550.0, ttl=600.0, source="test"))
    app.speech.speak_pending()
    assert "정보 알림" not in [a.text for a in app.speech.spoken]
    assert "오케이, 조용히" in [a.text for a in app.speech.spoken]      # 받기(priority 0)는 교전 중에도
    app.on_data(snaps[6])                                        # 10:00 — 60초 지남
    assert app.speech.in_fight is False
    assert "정보 알림" in [a.text for a in app.speech.spoken]
    app.shutdown()


def test_speak_command_clears_quiet():
    """"말해" 는 quiet_until 을 지운다 → 다음 폴링에서 교전 판정이 풀린다(.get 으로 읽어야 한다)."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    snaps = _snaps()
    app.on_data(snaps[0])
    app.commands.handle("조용히")
    app.on_data(snaps[1])
    assert app.speech.in_fight is True
    app.commands.handle("말해")
    assert "quiet_until" not in app.hub.flags
    app.on_data(snaps[1])
    assert app.speech.in_fight is False
    app.shutdown()


def test_summary_hides_voice_input_flags():
    """LLM 요약(hub.summary)의 flags 에서 음성 입력 내부 상태(pending_confirm·quiet_until)는 뺀다."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    app.on_data(_snaps()[0])
    app.hub.flags.update(pending_confirm={"kind": "spell", "until": 1.0}, quiet_until=600.0, fight=True)
    s = app.hub.summary()
    assert s["flags"] == {"fight": True}
    assert "pending_confirm" in app.hub.flags and "quiet_until" in app.hub.flags   # 허브 자체는 그대로
    app.hub.flags.clear()
    app.hub.flags.update(quiet_until=600.0)
    assert "flags" not in app.hub.summary()
    app.shutdown()


# ─────────────────────────── 채팅 읽기 ───────────────────────────
def test_chat_line_applied_only_when_fresh_and_announced_once():
    """채팅 새 줄: 타임스탬프가 지금 게임 시각 30초 이내일 때만 기록·알림. 같은 기록(OCR 재방출)이면 조용히."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    app.on_data(_snaps()[0])                                     # 9:00 = 540초
    tr = app.hub.spells
    hwei = "Player9#TEST"
    app.on_chat_line("07:00 나 (Jinx): Hwei 점멸 - 100초")       # 2분 전 줄(첫 폴에 남아 있던 옛 줄)
    app.on_chat_line("나 (Jinx): Hwei 점멸 - 100초")             # 타임스탬프 없음
    app.on_chat_line("09:30 나 (Jinx): Hwei 점멸 - 100초")       # 미래 시각(OCR 오독)
    app.on_chat_line("3.50 나 (Jinx): Hwei 점멸 - 100초")        # 3:50 으로 읽힘 → 오래된 줄
    assert tr.status(hwei, "SummonerFlash", 540.0).tracked is False

    app.on_chat_line("08:59 나 (Jinx): Caitlyn 점멸 - 120초")
    st = tr.status(CAIT, "SummonerFlash", 540.0)
    assert st.tracked and st.remaining == pytest.approx(119.0, abs=0.01)
    app.on_chat_line("08:59 나 (Jinx): Caitlyn 점멸 - 120초")    # OCR 깜빡임으로 다시 옴
    app.on_chat_line("09:00 나 (Jinx): Caitlyn 점멸 - 119초")    # 같은 복귀 시각
    chat = [a for a in app.speech.spoken if a.source == "chat"]
    assert [a.text for a in chat] == ["Caitlyn 노플이라고 합니다"]
    assert chat[0].priority == 0 and chat[0].ttl == 5.0          # 계획: 받기와 같은 priority 0(교전 중에도)
    # 교전 중(수동 표시)에도 팀원 주문 소식은 바로 말한다
    app.hub.flags["fight_manual"] = True
    app.on_data(_snaps()[0])
    assert app.speech.in_fight is True
    app.on_chat_line("08:59 나 (Jinx): Hwei 점멸 - 200초")
    assert [a.text for a in app.speech.spoken if a.source == "chat"][-1] == "Hwei 노플이라고 합니다"
    app.shutdown()


def test_chat_already_on_cooldown_updates_silently():
    """스펙 §6.9 '이미 기록한 것과 같으면 조용히 갱신': 이미 쿨 중으로 기록된 주문은 채팅의 복귀 시각이 지금 기록보다
    3초 넘게 늦지 않으면 말하지 않는다(채팅의 더 정확한 시각은 반영). 몇 초 늦게 기록한 주문을 팀원이 찍어도 다시
    말하지 않는다. 새 소식(기록 없음·이미 돌아옴·채팅이 3초 넘게 더 늦음)만 말한다."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    app.on_data(_snaps()[0])                                     # 9:00 = 540초
    tr = app.hub.spells
    tr.mark_used(CAIT, "SummonerFlash", 535.0)                   # 내가 기록 — 실제 사용보다 몇 초 늦게 눌렀다
    mine = tr.status(CAIT, "SummonerFlash", 540.0).remaining
    left = int(mine) - 8                                         # 채팅: 내 기록보다 8초 이르게 돌아온다(더 정확)
    app.on_chat_line(f"09:00 나 (Jinx): Caitlyn 점멸 - {left}초")
    assert tr.status(CAIT, "SummonerFlash", 540.0).remaining == pytest.approx(left, abs=0.01)   # 시각은 반영
    app.on_chat_line(f"09:00 나 (Jinx): Caitlyn 점멸 - {left + 2}초")    # 2초 늦음 = 같은 사용(타임스탬프 반올림)
    assert tr.status(CAIT, "SummonerFlash", 540.0).remaining == pytest.approx(left + 2, abs=0.01)
    assert not [a for a in app.speech.spoken if a.source == "chat"]       # 둘 다 조용히
    app.on_chat_line(f"09:00 나 (Jinx): Caitlyn 점멸 - {left + 12}초")   # 3초 넘게 늦음 = 새 소식(다시 썼다)
    assert [a.text for a in app.speech.spoken if a.source == "chat"] == ["Caitlyn 노플이라고 합니다"]
    # 기록이 이미 돌아온 주문을 채팅이 쿨 중이라고 하면 새 소식
    tr.mark_used("Player9#TEST", "SummonerFlash", 100.0)          # 오래전 사용 → 지금은 돌아옴
    app.on_chat_line("09:00 나 (Jinx): Hwei 점멸 - 200초")
    assert [a.text for a in app.speech.spoken if a.source == "chat"][-1] == "Hwei 노플이라고 합니다"
    app.shutdown()


def test_chat_freshness_window_boundaries():
    """신선도 창 = 지금 게임 시각 기준 [−2초, +30초] 과거. 지금은 마지막 폴 시각(최대 0.5초 과거)이라 방금 찍힌 줄이
    살짝 '미래'로 보일 수 있다(−2초까지 받는다). 더 먼 미래(OCR 오독)·30초 넘게 지난 줄은 버린다."""
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    app.on_data(_snaps()[0])                                     # 9:00 = 540초
    tr = app.hub.spells
    app.on_chat_line("09:02 나 (Jinx): Yorick 점멸 - 100초")      # now − t = −2 → 받음
    app.on_chat_line("09:03 나 (Jinx): Hwei 점멸 - 100초")        # −3 → 버림
    app.on_chat_line("08:30 나 (Jinx): Janna 점멸 - 100초")       # +30 → 받음
    app.on_chat_line("08:29 나 (Jinx): Caitlyn 점멸 - 100초")     # +31 → 버림
    yorick = tr.status("Player7#TEST", "SummonerFlash", 540.0)
    assert yorick.tracked and yorick.remaining == pytest.approx(102.0, abs=0.01)   # 그 줄의 시각(542) 기준
    assert tr.status("Player9#TEST", "SummonerFlash", 540.0).tracked is False
    janna = tr.status("Player11#TEST", "SummonerFlash", 540.0)
    assert janna.tracked and janna.remaining == pytest.approx(70.0, abs=0.01)
    assert tr.status(CAIT, "SummonerFlash", 540.0).tracked is False
    app.shutdown()


def test_chat_feature_gating(tmp_path, monkeypatch):
    """chat.enabled auto 는 실게임에서만, --no-chat 은 끔, true 면 리플레이에서도 ChatReader(설정 영역) 를 만든다."""
    import coach.vision.chat_ocr as chat_ocr
    monkeypatch.setattr(chat_ocr, "available", lambda: (True, "가짜 Vision"))
    lines = []
    app = CoachApp(_opts(lines))
    app.build()
    assert app.chat is None and any("[OFF] 채팅 읽기: 리플레이" in l for l in app.status_lines())
    app.shutdown()

    cfg = tmp_path / "c.yaml"
    cfg.write_text("chat:\n  enabled: true\n  region: [10, 20, 300, 200]\n", encoding="utf-8")
    app = CoachApp(_opts(lines, config_path=str(cfg)))
    app.build()
    assert app.chat is not None and app.chat.region == (10, 20, 300, 200)
    assert app.chat.enabled_fn() is True                        # 리플레이 = 항상 보임(should_show)
    app.shutdown()

    app = CoachApp(_opts(lines, config_path=str(cfg), no_chat=True))
    app.build()
    assert app.chat is None and any("[OFF] 채팅 읽기: --no-chat" in l for l in app.status_lines())
    app.shutdown()


def test_chat_requests_screen_recording_before_game(tmp_path, monkeypatch):
    """채팅 캡처는 게임 중(롤이 맨 앞)에만 돌므로, 실게임(--live) 시작 때 화면 기록 권한이 없으면 한 번 요청해 macOS
    대화상자를 게임 전에 띄우고, 자기 점검 채팅 줄에 '요청함 — 허용한 뒤 다시 켜기'를 찍는다(채팅은 꺼짐).
    권한이 있으면 요청하지 않고 '화면 기록 권한 있음'. 리플레이는 요청하지 않는다(캡처가 시작 즉시 돈다)."""
    import types
    import coach.vision.chat_ocr as chat_ocr
    monkeypatch.setattr(app_mod.sys, "platform", "darwin")
    monkeypatch.setattr(chat_ocr, "vision_support", lambda: (True, "가짜 Vision"))
    monkeypatch.setattr(chat_ocr, "available", lambda: (True, "가짜 Vision + 캡처"))
    calls = []
    for preflight, on, want in ((False, False, "요청"), (True, True, "화면 기록 권한 있음")):
        q = types.ModuleType("Quartz")
        q.CGPreflightScreenCaptureAccess = lambda p=preflight: p
        q.CGRequestScreenCaptureAccess = lambda: calls.append("req") or False
        monkeypatch.setitem(sys.modules, "Quartz", q)
        lines = []
        app = CoachApp(_opts(lines, mode="live", replay_path=None, no_overlay=True))
        status = app.build()
        (line,) = [l for l in status if "] 채팅 읽기:" in l]
        assert (line.startswith("  [ON ]") is on) and want in line, line
        if not on:
            assert "다시" in line and app.chat is None
        app.shutdown()
    assert calls == ["req"]                                       # 권한 없을 때 한 번만 요청
    # 리플레이(chat.enabled true)는 요청하지 않는다
    q.CGPreflightScreenCaptureAccess = lambda: False
    cfg = tmp_path / "c.yaml"
    cfg.write_text("chat:\n  enabled: true\n", encoding="utf-8")
    app = CoachApp(_opts([], config_path=str(cfg)))
    app.build()
    assert app.chat is not None                                  # 리플레이에서도 켜짐(요청 경로를 타지 않음)
    app.shutdown()
    assert calls == ["req"]


# ─────────────────────────── 음성 입력(PTT) ───────────────────────────
class _FakePTT:
    made = []
    results = []

    def __init__(self, hotkey, on_text, **kw):
        self.hotkey, self.kw = hotkey, kw
        self.on_text = on_text
        self.stt = None
        _FakePTT.made.append(self)

    def start(self):
        return _FakePTT.results.pop(0)

    def stop(self):
        pass


class _FakeConsole:
    def __init__(self, *a, **k):
        pass

    def start(self):
        pass


def test_ptt_mouse_settings_and_hotkey_fallback(tmp_path, monkeypatch):
    """voice.ptt=mouse4 → 마우스 PTT(게임 중·롤이 맨 앞일 때만, 힌트·STT 장치 설정). 실패하면 키보드 핫키로."""
    import coach.io.input as inp
    monkeypatch.setattr(inp, "PushToTalk", _FakePTT)
    monkeypatch.setattr(inp, "ConsoleInput", _FakeConsole)
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "가짜")))
    monkeypatch.setattr(app_mod.sys, "platform", "darwin")
    cfg = tmp_path / "c.yaml"
    cfg.write_text("voice:\n  hotkey: ctrl+alt+space\n", encoding="utf-8")
    _FakePTT.made, _FakePTT.results = [], [(False, "입력 모니터링 권한 필요"), (True, "핫키 ctrl+alt+space(STT)")]
    lines = []
    app = CoachApp(_opts(lines, no_input=False, config_path=str(cfg)))
    status = app.build()
    first, second = _FakePTT.made
    assert first.kw["ptt"] == "mouse4" and first.kw["use_stt"] is True
    assert first.kw["model_size"] == "medium" and first.kw["stt_device"] == "mps"
    assert first.kw["enabled_fn"] == app._should_show and callable(first.kw["hint_fn"])
    assert callable(first.kw["on_device_fallback"])
    assert first.kw["mic_check"] is True                         # macOS: 시작 때 마이크 확인(권한 대화상자를 게임 전에)
    assert second.kw["ptt"] == "" and second.hotkey == "ctrl+alt+space"
    joined = "\n".join(status)
    assert "입력 모니터링 권한 필요" in joined and "핫키 ctrl+alt+space(STT)" in joined
    # 받아쓰기 힌트에 그 판 챔피언 이름이 들어간다
    app.on_data(_snaps()[0])
    assert "Caitlyn" in first.kw["hint_fn"]()
    # mps → CPU 대체 알림은 짧게 말한다
    first.kw["on_device_fallback"]("mps 로드 실패")
    assert any(a.text == "음성 인식을 CPU 로 바꿨어요" for a in app.speech.spoken)
    app.shutdown()

    # macOS 가 아니면 마우스는 건너뛰고 바로 핫키(기존 Windows 동작), mps 대신 auto
    monkeypatch.setattr(app_mod.sys, "platform", "win32")
    _FakePTT.made, _FakePTT.results = [], [(True, "핫키 ctrl+alt+space(STT)")]
    app = CoachApp(_opts(lines, no_input=False, config_path=str(cfg)))
    app.build()
    (only,) = _FakePTT.made
    assert only.kw["ptt"] == "" and only.kw["stt_device"] == "auto"
    assert only.kw["mic_check"] is False                         # 스펙 §3: macOS 가 아니면 예전처럼(첫 누름에 처음 연다)
    app.shutdown()


def test_stt_model_lowered_off_mac_unless_configured(tmp_path, monkeypatch):
    """macOS 가 아니면 기본 받아쓰기 모델 medium → small(mps 가 없어 CPU medium 은 문장당 약 2.7초, 스펙 §3 기존 동작).
    사용자가 voice.stt_model 을 직접 적었으면(medium 이라도) 그대로 둔다. macOS 는 기본 medium."""
    import coach.io.input as inp
    monkeypatch.setattr(inp, "PushToTalk", _FakePTT)
    monkeypatch.setattr(inp, "ConsoleInput", _FakeConsole)
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "가짜")))
    lines = []
    for platform, yaml_text, want in (
            ("win32", "voice:\n  ptt: ''\n  hotkey: ctrl+alt+space\n", "small"),
            ("linux", "voice:\n  ptt: ''\n  hotkey: ctrl+alt+space\n", "small"),
            ("win32", "voice:\n  ptt: ''\n  hotkey: ctrl+alt+space\n  stt_model: medium\n", "medium"),
            ("win32", "voice:\n  ptt: ''\n  hotkey: ctrl+alt+space\n  stt_model: large-v3\n", "large-v3"),
            ("darwin", "voice:\n  ptt: ''\n  hotkey: ctrl+alt+space\n", "medium")):
        monkeypatch.setattr(app_mod.sys, "platform", platform)
        cfg = tmp_path / "c.yaml"
        cfg.write_text(yaml_text, encoding="utf-8")
        _FakePTT.made, _FakePTT.results = [], [(True, "핫키 ctrl+alt+space(STT)")]
        app = CoachApp(_opts(lines, no_input=False, config_path=str(cfg)))
        app.build()
        (only,) = _FakePTT.made
        assert only.kw["model_size"] == want, (platform, yaml_text)
        assert only.kw["mic_check"] is (platform == "darwin"), platform     # 시작 때 마이크 확인은 macOS 만
        app.shutdown()


def test_input_status_reports_mic_probe(tmp_path, monkeypatch):
    """실제 PushToTalk(가짜 Quartz·가짜 sounddevice): 시작 때 마이크를 한 번 열었다 닫고 결과를 자기 점검 '입력' 줄에."""
    import coach.io.input as inp
    from tests.coach.test_ptt_mouse import fake_quartz, fake_sounddevice
    monkeypatch.setattr(app_mod.sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "Quartz", fake_quartz())
    monkeypatch.setattr(inp, "ConsoleInput", _FakeConsole)
    monkeypatch.setattr(inp, "MIC_PROBE_S", 0.01)
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "가짜")))
    monkeypatch.setattr(inp.STT, "warmup", lambda self: None)          # 모델을 받지 않는다
    from coach.io import ptt_mouse
    from tests.coach.test_ptt_mouse import FakeIOKit
    iokit = FakeIOKit(1)                                                 # 실제 TCC(입력 모니터링)를 건드리지 않는다
    monkeypatch.setattr(ptt_mouse, "_load_iokit", lambda: iokit)
    cases = ((fake_sounddevice(peak=0.2), "마이크 OK"),
             (fake_sounddevice(peak=0.0), "권한"),
             (fake_sounddevice(no_device=True), "입력 장치"))
    for sd, want in cases:
        monkeypatch.setitem(sys.modules, "sounddevice", sd)
        lines = []
        app = CoachApp(_opts(lines, no_input=False))
        status = app.build()
        (line,) = [l for l in status if "] 입력:" in l]
        assert "마우스 버튼 4" in line and want in line, line
        assert "입력 모니터링" in line and "IOHIDCheckAccess=1" in line, line   # 결과와 무관하게 '입력' 줄에
        assert sd.closed == sd.opened                                # 열었으면 닫았다(첫 누름 때 다시 연다)
        app.shutdown()
    assert iokit.requests == len(cases)                              # 허용이 아니면 시작 때마다 한 번 요청


# ─────────────────────────── LLM·비용 장부 ───────────────────────────
def test_ledger_wired_and_llm_model_override(tmp_path):
    """비용 장부를 에이전트에 넘기고, --llm-model 이 설정 모델을 덮는다. 자기 점검에 누적액·초기화 방법."""
    lines = []
    led = UsageLedger(tmp_path / "usage.json", cap_usd=10)
    app = CoachApp(_opts(lines, no_llm=False, agent_client=FakeClient([]), usage_ledger=led,
                         llm_model="claude-haiku-5-5"))
    status = app.build()
    assert app.agent is not None and app.agent.ledger is led
    assert app.agent.cfg["model"] == "claude-haiku-5-5"
    line = [l for l in status if "비용 장부" in l][0]
    assert "[ON ]" in line and "$0.00" in line and "--reset-usage" in line
    app.shutdown()

    # 주입한 테스트 클라이언트만 있으면 실제 장부 파일(~/.lolcoach)을 건드리지 않는다
    app = CoachApp(_opts(lines, no_llm=False, agent_client=FakeClient([])))
    app.build()
    assert app.agent.ledger is None
    app.shutdown()


def test_ledger_over_cap_shows_in_status_and_overlay(tmp_path):
    """상한에 닿아 있으면 LLM 이 꺼지고, 자기 점검과 오버레이 알림 줄에 남는다(발화는 교전·TTL 로 묻힐 수 있다)."""
    lines = []
    p = tmp_path / "usage.json"
    p.write_text(json.dumps({"v": 1, "total_usd": 10.5, "calls": 3, "by_model": {}}), encoding="utf-8")
    led = UsageLedger(p, cap_usd=10)
    app = CoachApp(_opts(lines, no_llm=False, agent_client=FakeClient([]), usage_ledger=led))
    status = app.build()
    joined = "\n".join(status)
    assert f"[OFF] LLM 코치: {CAP_REASON}" in joined
    assert "[OFF] 비용 장부" in joined and "$10.50" in joined
    from coach.io.commands import NO_LLM_CAP_REPLY
    assert app.commands.no_llm_reply == NO_LLM_CAP_REPLY      # 음성 질문엔 "비용 상한" 이라고 대답한다
    hosts = []

    def factory(on_message):
        h = FakeHost(on_message)
        hosts.append(h)
        return h
    app.run_with_overlay(host_factory=factory)
    app.shutdown()
    # 첫 장면부터 알림 줄에 공지가 뜬다. 이후에 실제로 말한 알림이 오면 그것으로 바뀐다(알림 줄은 하나뿐).
    alert = hosts[0].pushes[0]["alert"]
    assert alert is not None and "비용 상한" in alert["text"]
    assert hosts[0].pushes[-1]["alert"] is not None


def test_ledger_cap_reached_mid_run(tmp_path):
    """실행 중 상한을 넘기면 다음 폴링에서 한 번 알린다: 콘솔 안내 + /status 의 LLM·장부 줄 꺼짐 + 오버레이 공지."""
    from coach.agent.coach_agent import Trigger
    lines = []
    led = UsageLedger(tmp_path / "usage.json", cap_usd=0.5)
    big = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}     # haiku: $0.10 + $0.50 = $0.60 > 0.5
    client = FakeClient([FakeResponse(text="라인을 지키세요.", model="claude-haiku-5-5", usage=big)])
    app = CoachApp(_opts(lines, no_llm=False, agent_client=client, usage_ledger=led))
    app.build()
    snaps = _snaps()
    app.on_data(snaps[0])
    app.agent.run_turn(Trigger("user", "지금 뭐 해?", 540.0))
    assert led.over_cap and app.agent.disabled_reason == CAP_REASON
    app.on_data(snaps[1])
    status = "\n".join(app.status_lines())
    assert f"[OFF] LLM 코치: {CAP_REASON}" in status and "[OFF] 비용 장부: 상한 도달" in status
    assert sum("--reset-usage" in l and l.startswith("[agent]") for l in lines) == 1
    assert "비용 상한" in app._overlay_state()["alert"]["text"]
    app.on_data(snaps[2])                                            # 두 번 알리지 않는다
    assert sum("--reset-usage" in l and l.startswith("[agent]") for l in lines) == 1
    app.shutdown()


def test_reset_usage_cli(tmp_path, monkeypatch, capsys):
    """python -m coach --reset-usage → ~/.lolcoach/usage.json 을 0 으로(코치를 끈 상태에서 쓰는 명령)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    p = tmp_path / ".lolcoach" / "usage.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"v": 1, "total_usd": 3.25, "calls": 7, "by_model": {}}), encoding="utf-8")
    assert main(["--reset-usage"]) == 0
    assert json.loads(p.read_text(encoding="utf-8"))["total_usd"] == 0.0
    out = capsys.readouterr().out
    assert "3.25" in out and "0" in out


def test_cli_flags_reach_options(monkeypatch):
    """--no-overlay / --no-chat / --llm-model 이 AppOptions 로 간다."""
    got = {}

    class Stub:
        overlay_enabled = False
        alerts_pushed = 0

        def __init__(self, opts):
            got["opts"] = opts

        def build(self):
            return []

        def run(self):
            return 0

        def shutdown(self):
            pass
    monkeypatch.setattr(app_mod, "CoachApp", Stub)
    assert main(["--replay", str(FIX), "--no-overlay", "--no-chat", "--llm-model", "claude-haiku-5-5"]) == 0
    o = got["opts"]
    assert o.no_overlay is True and o.no_chat is True and o.llm_model == "claude-haiku-5-5"


# ─────────────────────────── 앱 묶음 재실행 ───────────────────────────
def _live_opts(**kw):
    base = dict(mode="live", print_fn=lambda s: None)
    base.update(kw)
    return AppOptions(**base)


def test_relaunch_in_bundle_decision(tmp_path, monkeypatch):
    """live + 오버레이 + macOS + 앱 묶음 밖 → ensure_bundle 후 open 명령으로 다시 띄운다(키 값은 출력 금지)."""
    from coach.overlay.host import OverlayHost
    monkeypatch.setattr(OverlayHost, "available", staticmethod(lambda: (True, "가짜")))
    monkeypatch.chdir(tmp_path)
    secret = "sk-ant-TEST-SECRET-123"
    env = {"ANTHROPIC_API_KEY": secret, "PATH": "/usr/bin"}
    printed, ran, ensured = [], [], []

    def ensure(python, repo, say=None):
        ensured.append((python, repo, say))
        say("[overlay] 앱 묶음을 다시 만들었습니다 — 권한")       # 다시 만들면 알리는 한 줄이 화면에 간다
        return Path("/tmp/LoLCoach.app")

    def runner(cmd, print_fn):
        ran.append(cmd)
        return 0

    kw = dict(platform="darwin", environ=env, tty_fn=lambda: "/dev/ttys999", ensure=ensure, runner=runner)
    argv = ["--live", "--config", "my.yaml", "--no-llm"]
    rc = app_mod._relaunch_in_bundle(_live_opts(print_fn=printed.append), argv, **kw)
    assert rc == 0 and len(ran) == 1
    cmd = ran[0]
    assert cmd[:4] == ["open", "-W", "-n", "-g"] and "--stdin" in cmd and "/dev/ttys999" in cmd
    args = cmd[cmd.index("--args") + 1:]
    # 묶음 실행 파일 = 인터프리터 → 인터프리터 인자부터. 경로 인자는 절대 경로(묶음은 저장소로 chdir 한다)
    assert args == ["-u", "-m", "coach", "--live", "--config", str(tmp_path / "my.yaml"), "--no-llm"]
    assert f"ANTHROPIC_API_KEY={secret}" in cmd
    repo = str(app_mod.REPO_ROOT)
    for pair in ("LOLCOACH_IN_BUNDLE=1", f"LOLCOACH_REPO={repo}", f"PYTHONPATH={repo}", "PYTHONUNBUFFERED=1",
                 "PYTHONIOENCODING=utf-8"):
        assert cmd[cmd.index(pair) - 1] == "--env", pair
    assert ensured and ensured[0][:2] == (sys.executable, repo)
    assert any("권한" in l for l in printed)
    assert printed and not any(secret in l for l in printed), printed

    none_cases = [
        (_live_opts(mode="replay", replay_path=str(FIX), speed=8.0), kw),
        (_live_opts(no_overlay=True), kw),
        (_live_opts(), {**kw, "platform": "linux"}),
        (_live_opts(), {**kw, "environ": {**env, "LOLCOACH_IN_BUNDLE": "1"}}),
    ]
    for opts, k in none_cases:
        assert app_mod._relaunch_in_bundle(opts, argv, **k) is None
    printed.clear()
    assert app_mod._relaunch_in_bundle(_live_opts(print_fn=printed.append), argv, **{**kw, "tty_fn": lambda: None}) \
        is None
    assert any("터미널" in l for l in printed)                  # tty 가 없으면 이 프로세스에서 띄운다고 알림
    assert len(ran) == 1


def test_enter_repo_in_bundle(tmp_path):
    """앱 묶음 안(LaunchServices 가 띄워 작업 폴더가 `/`)이면 LOLCOACH_REPO 로 chdir — 옛 실행 스크립트의 `cd repo` 대신."""
    moved = []
    env = {"LOLCOACH_IN_BUNDLE": "1", "LOLCOACH_REPO": str(tmp_path)}
    assert app_mod._enter_repo_in_bundle(env, chdir=moved.append) == str(tmp_path)
    assert moved == [str(tmp_path)]
    moved.clear()
    for e in ({"LOLCOACH_REPO": str(tmp_path)},                      # 묶음 밖: 사용자 작업 폴더를 건드리지 않는다
              {"LOLCOACH_IN_BUNDLE": "1"},                           # 저장소 경로를 못 받음
              {"LOLCOACH_IN_BUNDLE": "1", "LOLCOACH_REPO": ""}):
        assert app_mod._enter_repo_in_bundle(e, chdir=moved.append) is None
    assert moved == []

    def boom(p):
        raise FileNotFoundError(2, "없음", p)
    gone = {"LOLCOACH_IN_BUNDLE": "1", "LOLCOACH_REPO": str(tmp_path / "gone")}
    assert app_mod._enter_repo_in_bundle(gone, chdir=boom) is None   # 예외 없이 그대로 진행


def test_main_in_bundle_chdirs_to_repo(tmp_path, monkeypatch):
    """main() 은 묶음 안에서 시작하면 먼저 저장소로 chdir 한다(설정·녹화 등 상대 경로 기준)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    start = tmp_path / "start"
    start.mkdir()
    monkeypatch.chdir(start)
    monkeypatch.setenv("LOLCOACH_IN_BUNDLE", "1")
    monkeypatch.setenv("LOLCOACH_REPO", str(repo))
    seen = []

    class Stub:
        overlay_enabled = False
        alerts_pushed = 0

        def __init__(self, opts):
            seen.append(os.getcwd())

        def build(self):
            return []

        def run(self):
            return 0

        def shutdown(self):
            pass

    monkeypatch.setattr(app_mod, "CoachApp", Stub)
    assert main(["--replay", str(FIX), "--speed", "0", "--no-llm"]) == 0
    assert seen and Path(seen[0]).resolve() == repo.resolve()


class _FakeApp:
    def __init__(self):
        self.terminated = False
        self.forced = False

    def terminate(self):
        self.terminated = True
        return True

    def forceTerminate(self):
        self.forced = True
        return True


class _Apps:
    """가짜 실행 앱 목록(NSRunningApplication): 시작 때 남아 있던 옛 인스턴스(111, 선택), open 뒤 새 인스턴스(222).
    terminate 를 받으면 바로 끝난 것으로 본다."""

    def __init__(self, leftover=False):
        self.old, self.new = _FakeApp(), _FakeApp()
        self.leftover = leftover
        self.launched = False

    def __call__(self):
        out = []
        if self.leftover and not self.old.terminated:
            out.append((111, self.old))
        if self.launched and not self.new.terminated:
            out.append((222, self.new))
        return out

    def alive(self, pid):
        return any(p == pid for p, _a in self())


class _FakeOpen:
    """`open -W` 흉내: 첫 wait 에서 신호(sig — 설치된 처리기를 그대로 부른다)를 겪고, 그 뒤엔 그 신호로 끝난 것처럼 -sig.
    만들어지면 새 앱 묶음 인스턴스가 뜬다(apps.launched)."""

    def __init__(self, cmd, sig, apps):
        self.cmd, self.sig = cmd, sig
        self.calls = 0
        self.returncode = None
        apps.launched = True

    def wait(self, timeout=None):
        self.calls += 1
        if self.calls == 1:
            h = signal.getsignal(self.sig)
            h(self.sig, None)                    # 처리기가 없으면(기본값) 여기서 TypeError/KeyboardInterrupt
            raise subprocess.TimeoutExpired(self.cmd, timeout)
        self.returncode = -self.sig
        return -self.sig

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9


STOP_SIGNALS = [signal.SIGINT, signal.SIGHUP, signal.SIGTERM]


@pytest.mark.parametrize("sig", STOP_SIGNALS, ids=["SIGINT", "SIGHUP", "SIGTERM"])
def test_run_bundle_stop_signals_terminate_bundle_app(sig):
    """Ctrl+C·터미널 닫힘(SIGHUP)·종료(SIGTERM) 모두 터미널 쪽(부모·open)에만 간다 → 이번에 띄운 앱 묶음을
    terminate 하고 128+신호 번호를 돌려준다. 처리기는 원복. 터미널이 닫혀 출력이 실패해도(OSError) 끝까지 정리한다."""
    apps = _Apps()
    prev = {s: signal.getsignal(s) for s in STOP_SIGNALS}
    printed = []

    def say(s):
        printed.append(s)
        if sig == signal.SIGHUP:
            raise OSError(5, "Input/output error")    # 닫힌 터미널에 쓰기

    rc = app_mod._run_bundle(["open", "-W"], say, popen=lambda cmd: _FakeOpen(cmd, sig, apps), apps_fn=apps,
                             alive_fn=apps.alive, sleep=lambda s: None)
    assert rc == 128 + sig
    assert apps.new.terminated and not apps.new.forced
    assert {s: signal.getsignal(s) for s in STOP_SIGNALS} == prev
    assert printed


def test_run_bundle_second_signal_forces_quit():
    """정리를 기다리는 중 멈춤 신호가 또 오면(Ctrl+C 두 번) 기다리지 않고 forceTerminate."""
    apps = _Apps()
    sent = []

    def sleep(s):
        if not sent:
            sent.append(1)
            signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
    rc = app_mod._run_bundle(["open"], lambda s: None, popen=lambda cmd: _FakeOpen(cmd, signal.SIGINT, apps),
                             apps_fn=apps, alive_fn=lambda pid: pid == 222, sleep=sleep)   # 앱이 안 끝남
    assert rc == 130 and sent and apps.new.terminated and apps.new.forced


def test_run_bundle_stops_leftover_instance_first():
    """시작할 때 같은 번들 ID 의 옛 인스턴스(부모가 Ctrl+C 외 경로로 죽어 남은 보이지 않는 코치)가 있으면 끄고 한 줄 알린다."""
    apps = _Apps(leftover=True)

    class Done:
        def __init__(self, cmd):
            apps.launched = True
            self.returncode = 0

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0
    printed = []
    rc = app_mod._run_bundle(["open"], printed.append, popen=Done, apps_fn=apps, alive_fn=apps.alive,
                             sleep=lambda s: None)
    assert rc == 0
    assert apps.old.terminated and not apps.new.terminated
    assert sum("이전" in l and "111" in l for l in printed) == 1


def test_run_bundle_normal_exit_returns_code():
    class Done:
        def __init__(self, cmd):
            self.returncode = 0

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0
    assert app_mod._run_bundle(["open"], lambda s: None, popen=Done, apps_fn=lambda: [],
                               alive_fn=lambda pid: False, sleep=lambda s: None) == 0


def test_bundle_console_eof_stops_app(tmp_path, monkeypatch):
    """앱 묶음 안에서는 콘솔 EOF(터미널이 닫힘·Ctrl+D)에 stop() — 보이지 않는 코치로 남지 않게. 밖에서는 기존대로(None)."""
    import coach.io.input as inp
    got = {}

    class Cons:
        def __init__(self, on_line, on_eof=None, **kw):
            got["on_eof"] = on_eof

        def start(self):
            pass
    monkeypatch.setattr(inp, "ConsoleInput", Cons)
    cfg = tmp_path / "c.yaml"
    cfg.write_text('voice:\n  ptt: ""\n  hotkey: ""\n', encoding="utf-8")
    monkeypatch.setenv("LOLCOACH_IN_BUNDLE", "1")
    lines = []
    app = CoachApp(_opts(lines, no_input=False, config_path=str(cfg)))
    app.build()
    assert callable(got["on_eof"]) and not app.stop_event.is_set()
    got["on_eof"]()
    assert app.stop_event.is_set()
    app.shutdown()
    monkeypatch.delenv("LOLCOACH_IN_BUNDLE")
    app = CoachApp(_opts(lines, no_input=False, config_path=str(cfg)))
    app.build()
    assert got["on_eof"] is None
    app.shutdown()


# ─────────────── 음성 입력 대답·단계 로그·세션 로그(첫 실게임 시험 2026-12-14) ───────────────
def test_voice_input_wiring_and_replies(tmp_path, monkeypatch):
    """PTT 받아쓰기 → Commands.handle_voice(항상 말로 대답), 명령까지 못 간 누름 → on_feedback = 받기(priority 0).
    macOS 면 입력 모니터링 확인(input_check)·누름 소리·무시 이유 함수를 넘긴다. voice.ptt_cue: false 면 누름 소리 없음."""
    import coach.io.input as inp
    from coach.io.commands import UNCLEAR_REPLY
    monkeypatch.setattr(inp, "PushToTalk", _FakePTT)
    monkeypatch.setattr(inp, "ConsoleInput", _FakeConsole)
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "가짜")))
    monkeypatch.setattr(app_mod.sys, "platform", "darwin")

    class Cue:
        def available(self):
            return True, "누름 소리 Tink"

        def __call__(self):
            pass

    monkeypatch.setattr(inp, "PressCue", Cue)
    _FakePTT.made, _FakePTT.results = [], [(True, "마우스 버튼 4(STT · 마이크 OK)")]
    lines = []
    app = CoachApp(_opts(lines, no_input=False))
    app.build()
    (p,) = _FakePTT.made
    assert p.on_text == app._on_voice and p.kw["on_feedback"] == app._ack
    assert p.kw["input_check"] is True and p.kw["blocked_reason_fn"] == app._ptt_block_reason
    assert isinstance(p.kw["press_cue"], Cue)
    app.on_data(_snaps()[0])
    p.on_text("어어 음")                                 # 군말뿐 → 되묻기
    # 2026-12-14 사용자 결정: 명령이 아닌 짧은 말은 LLM 으로(예전: 되묻기) — 이 앱은 LLM 이 꺼져 있어 꺼짐 안내
    p.on_text("라인 밀어")
    p.on_text("케틀 노플")                               # 이 판(영어 표시명)엔 '케이틀린'이 없다
    p.kw["on_feedback"](inp.MIC_SILENT_REPLY)
    acks = [a for a in app.speech.spoken if a.source == "ack"]
    from coach.io.commands import NO_LLM_REPLY
    assert [a.text for a in acks] == [UNCLEAR_REPLY, NO_LLM_REPLY, "케틀은 이 판에 없어요.", inp.MIC_SILENT_REPLY]
    assert all(a.priority == 0 for a in acks)
    assert "케틀은 이 판에 없어요." in lines                # 콘솔(세션 로그)에도
    app.shutdown()

    cfg = tmp_path / "c.yaml"
    cfg.write_text("voice:\n  ptt_cue: false\n", encoding="utf-8")
    _FakePTT.made, _FakePTT.results = [], [(True, "마우스 버튼 4(STT)")]
    app = CoachApp(_opts([], no_input=False, config_path=str(cfg)))
    app.build()
    assert _FakePTT.made[0].kw["press_cue"] is None
    app.shutdown()


def test_ptt_block_reason():
    """옆 버튼을 무시한 이유(로그용, 스펙 §6.7과 같은 판정)."""
    f = app_mod.ptt_block_reason
    assert f("replay", False, None) == ""
    assert f("live", False, "League Of Legends") == "게임 아님(Live Client 응답 없음)"
    assert f("live", True, "Safari") == "롤이 맨 앞 아님(맨 앞: Safari)"
    assert f("live", True, "") == "롤이 맨 앞 아님(맨 앞: 알 수 없음)"
    assert f("live", True, "League Of Legends") == ""
    app = CoachApp(_opts([]))
    app.build()
    assert app._ptt_block_reason() == "직전 판정(0.5초 캐시)"    # 리플레이는 항상 켜짐 — 막혔다면 캐시 차이뿐
    app.shutdown()


def test_session_log_tees_redacts_and_rotates(tmp_path, monkeypatch):
    """세션 로그: 화면 줄을 그대로 찍고 파일에도(시각 머리) 남긴다. 키·토큰 값은 가린다. 최근 10개만 남긴다."""
    from datetime import datetime
    d = tmp_path / "logs"
    d.mkdir()
    for i in range(12):
        (d / f"coach-20261201-0000{i:02d}.log").write_text("old", encoding="utf-8")
    (d / "keep-me.txt").write_text("x", encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-SECRETVALUE1234567890")
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "tok_abcdefgh12345")
    log = app_mod.SessionLog.open(d, now=datetime(2026, 12, 14, 21, 5, 9))
    assert log.path.name == "coach-20261214-210509.log"
    shown = []
    pf = log.tee(shown.append)
    pf("[나] 케틀 노플")
    pf("[agent] sk-ant-api03-SECRETVALUE1234567890 / tok_abcdefgh12345 / sk-ant-other_KEY-9")
    pf("코치 자기 점검:\n  [ON ] 입력: 마우스 버튼 4")
    log.close()
    pf("닫은 뒤에도 화면 출력은 계속")
    assert shown[0] == "[나] 케틀 노플" and len(shown) == 4           # 화면 출력은 예전 그대로
    text = log.path.read_text(encoding="utf-8")
    assert "[나] 케틀 노플" in text and "입력: 마우스 버튼 4" in text and "닫은 뒤" not in text
    assert "SECRETVALUE" not in text and "tok_abcdefgh12345" not in text and "sk-ant-other" not in text
    assert "***" in text
    first = text.splitlines()[0]
    assert first[:1] == "[" and first.endswith("[나] 케틀 노플")       # [시:분:초.밀리] 머리
    logs = sorted(p.name for p in d.glob("coach-*.log"))
    assert len(logs) == 10 and logs[-1] == "coach-20261214-210509.log" and (d / "keep-me.txt").exists()
    assert (log.path.stat().st_mode & 0o777) == 0o600
    again = app_mod.SessionLog.open(d, now=datetime(2026, 12, 14, 21, 5, 9))   # 같은 초에 또 켜도 덮어쓰지 않는다
    assert again.path != log.path and again.path.name.startswith("coach-20261214-210509")
    again.close()


def test_live_main_writes_session_log(tmp_path, monkeypatch):
    """--live 는 ~/.lolcoach/logs/coach-*.log 에 앱이 찍는 모든 줄(자기 점검·단계 로그·종료)을 남긴다.
    리플레이는 만들지 않는다(테스트·개발 실행이 사용자 로그를 밀어내지 않게)."""
    monkeypatch.setenv("HOME", str(tmp_path))

    class Stub:
        overlay_enabled = False
        alerts_pushed = 0

        def __init__(self, opts):
            self.opts = opts

        def build(self):
            return ["코치 자기 점검:", "  [ON ] 입력: 마우스 버튼 4(STT · 입력 모니터링 허용됨(IOHIDCheckAccess=0))"]

        def run(self):
            self.opts.print_fn("[voice] 버튼 눌림")
            return 0

        def shutdown(self):
            pass

    monkeypatch.setattr(app_mod, "CoachApp", Stub)
    monkeypatch.setattr(app_mod, "_relaunch_in_bundle", lambda opts, argv: None)
    assert main(["--live", "--no-overlay", "--no-llm"]) == 0
    (f,) = (tmp_path / ".lolcoach" / "logs").glob("coach-*.log")
    t = f.read_text(encoding="utf-8")
    assert "세션 로그" in t and "IOHIDCheckAccess=0" in t and "[voice] 버튼 눌림" in t and "종료(" in t
    assert main(["--replay", str(FIX), "--speed", "0", "--no-llm"]) == 0
    assert len(list((tmp_path / ".lolcoach" / "logs").glob("coach-*.log"))) == 1

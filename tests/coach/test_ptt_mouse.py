"""마우스 옆 버튼 푸시투토크(coach.io.ptt_mouse) — 가짜 Quartz 로 이벤트 탭 콜백을 직접 부른다.

실제 CGEventTap·입력 모니터링 권한·버튼 번호는 맥에서 수동 확인(버튼 4 = 사용자 위쪽 옆 버튼, 2026-12-14 탐침).
"""
from __future__ import annotations

import sys
import threading
import time
import types

import numpy as np
import pytest

DOWN, UP, DRAG = 25, 26, 27
TIMEOUT, USERINPUT = 0xFFFFFFFE, 0xFFFFFFFF


class FakeEvent:
    def __init__(self, button):
        self.button = button


def fake_quartz(tap_ok=True):
    """CGEventTap 관련 Quartz 함수만. 등록된 콜백·활성화 호출을 기록한다."""
    q = types.ModuleType("Quartz")
    q.kCGEventOtherMouseDown, q.kCGEventOtherMouseUp, q.kCGEventOtherMouseDragged = DOWN, UP, DRAG
    q.kCGEventTapDisabledByTimeout, q.kCGEventTapDisabledByUserInput = TIMEOUT, USERINPUT
    q.kCGMouseEventButtonNumber = 3
    q.kCGSessionEventTap, q.kCGHeadInsertEventTap, q.kCGEventTapOptionListenOnly = 1, 0, 1
    q.kCFRunLoopCommonModes, q.kCFRunLoopDefaultMode = "common", "default"
    q.calls = {"enable": [], "create": [], "stop": 0}
    q.CGEventMaskBit = lambda t: 1 << t

    def create(where, place, opts, mask, cb, refcon):
        q.calls["create"].append((where, place, opts, mask))
        q.callback = cb
        return "TAP" if tap_ok else None

    q.CGEventTapCreate = create
    q.CGEventTapEnable = lambda tap, on: q.calls["enable"].append(on)
    q.CGEventGetIntegerValueField = lambda ev, field: ev.button
    q.CFMachPortCreateRunLoopSource = lambda alloc, port, order: "SRC"
    q.CFRunLoopGetCurrent = lambda: "LOOP"
    q.CFRunLoopAddSource = lambda loop, src, mode: None
    q.CFRunLoopRunInMode = lambda mode, secs, ret: time.sleep(0.01)

    def stop(loop):
        q.calls["stop"] += 1

    q.CFRunLoopStop = stop
    q.CFMachPortInvalidate = lambda port: None
    return q


@pytest.fixture
def quartz(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")

    def install(**kw):
        q = fake_quartz(**kw)
        monkeypatch.setitem(sys.modules, "Quartz", q)
        return q
    return install


def test_mouse_ptt_fake_quartz(quartz):
    from coach.io.ptt_mouse import MouseButtonPTT
    q = quartz()
    calls = []
    enabled = [True]
    m = MouseButtonPTT(4, on_press=lambda: calls.append("press"), on_release=lambda: calls.append("release"),
                       enabled_fn=lambda: enabled[0])
    assert m.available()[0]
    ok, why = m.start()
    assert ok and "4" in why
    # 듣기 전용 탭: 다른 버튼 이벤트도 그대로 돌려준다(가로채지 않음)
    assert q.calls["create"][0][2] == q.kCGEventTapOptionListenOnly
    assert q.calls["create"][0][3] == (1 << DOWN) | (1 << UP)
    cb = q.callback
    ev4, ev3 = FakeEvent(4), FakeEvent(3)
    assert cb(None, DOWN, ev4, None) is ev4
    assert cb(None, UP, ev4, None) is ev4
    assert calls == ["press", "release"]
    cb(None, DOWN, ev3, None)
    cb(None, UP, ev3, None)
    assert calls == ["press", "release"]                 # 버튼 3 무시
    enabled[0] = False
    cb(None, DOWN, ev4, None)
    cb(None, UP, ev4, None)
    assert calls == ["press", "release"]                 # 꺼져 있으면 무시
    # 누른 채로 꺼져도 떼기는 전달(녹음이 멈추게)
    enabled[0] = True
    cb(None, DOWN, ev4, None)
    enabled[0] = False
    cb(None, UP, ev4, None)
    assert calls == ["press", "release", "press", "release"]
    # 탭이 시간 초과로 꺼지면 다시 켠다
    n = len(q.calls["enable"])
    cb(None, TIMEOUT, None, None)
    assert q.calls["enable"][n:] == [True]
    m.stop()
    assert q.calls["stop"] >= 1 and not m.running


def test_mouse_ptt_callback_errors_do_not_escape(quartz):
    from coach.io.ptt_mouse import MouseButtonPTT
    q = quartz()

    def boom():
        raise RuntimeError("x")

    logs = []
    m = MouseButtonPTT(4, on_press=boom, on_release=boom, enabled_fn=lambda: 1 / 0, log=logs.append)
    assert m.start()[0]
    ev = FakeEvent(4)
    assert q.callback(None, DOWN, ev, None) is ev        # enabled_fn 예외 = 꺼진 것으로
    m.enabled_fn = lambda: True
    assert q.callback(None, DOWN, ev, None) is ev
    assert q.callback(None, UP, ev, None) is ev
    m.stop()
    assert any("RuntimeError" in s for s in logs)


def test_mouse_ptt_tap_failure_and_platform(quartz, monkeypatch):
    from coach.io.ptt_mouse import MouseButtonPTT
    quartz(tap_ok=False)
    ok, why = MouseButtonPTT(4, on_press=lambda: None, on_release=lambda: None).start()
    assert not ok and "입력 모니터링" in why
    monkeypatch.setattr(sys, "platform", "linux")
    ok, why = MouseButtonPTT(4, on_press=lambda: None, on_release=lambda: None).available()
    assert not ok and "macOS" in why


def test_mouse_button_spec():
    from coach.io.ptt_mouse import mouse_button_from_spec
    assert mouse_button_from_spec("mouse4") == 4
    assert mouse_button_from_spec(" Mouse5 ") == 5
    assert mouse_button_from_spec("ctrl+shift+space") is None
    assert mouse_button_from_spec("") is None and mouse_button_from_spec(None) is None


class FakeRecorder:
    def __init__(self, sr):
        self.sr = sr
        self.started = 0

    def start(self):
        self.started += 1

    def stop(self):
        return np.zeros(int(self.sr * 1.0), dtype="float32")


class FakeSTT:
    def __init__(self):
        self.prompts = []
        self.warm = threading.Event()

    def warmup(self):
        self.warm.set()

    def transcribe(self, audio, initial_prompt=None):
        self.prompts.append(initial_prompt)
        return "케틀 노플"


def test_push_to_talk_mouse_mode_uses_hint(quartz, monkeypatch):
    """PushToTalk(ptt="mouse4"): 버튼 누름 → 녹음, 뗌 → 힌트(initial_prompt)와 함께 받아쓰기 → on_text."""
    from coach.io import input as inp
    q = quartz()
    monkeypatch.setattr(inp, "_Recorder", FakeRecorder)
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "fake")))
    got = threading.Event()
    texts = []
    stt = FakeSTT()

    def on_text(t):
        texts.append(t)
        got.set()

    ptt = inp.PushToTalk("", on_text=on_text, ptt="mouse4", use_stt=True, stt=stt,
                         hint_fn=lambda: "챔피언: 케이틀린(케틀).", enabled_fn=lambda: True, log=lambda m: None)
    ok, why = ptt.start()
    assert ok and "마우스" in why
    assert stt.warm.wait(2.0)                            # 첫 누름 전에 모델을 미리 올린다
    ev = FakeEvent(4)
    q.callback(None, DOWN, ev, None)
    assert ptt._rec.started == 1
    q.callback(None, UP, ev, None)
    assert got.wait(2.0)
    assert texts == ["케틀 노플"] and stt.prompts == ["챔피언: 케이틀린(케틀)."]
    ptt.stop()


def test_push_to_talk_mouse_without_stt_requests_briefing(quartz, monkeypatch):
    from coach.io import input as inp
    q = quartz()
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (False, "없음")))
    calls = []
    ptt = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True,
                         on_press_no_stt=lambda: calls.append("shop"), log=lambda m: None)
    ok, why = ptt.start()
    assert ok
    ev = FakeEvent(4)
    q.callback(None, DOWN, ev, None)
    q.callback(None, UP, ev, None)
    assert calls == ["shop"]
    ptt.stop()


def test_push_to_talk_keyboard_ptt_value(monkeypatch):
    """ptt 에 핫키 문자열을 주면 그 핫키를 쓴다(기존 hotkey 인자와 같은 경로)."""
    from coach.io import input as inp
    ptt = inp.PushToTalk("auto", on_text=lambda t: None, ptt="ctrl+alt+k")
    assert ptt.hotkey == "ctrl+alt+k" and ptt.mouse_button is None
    ptt = inp.PushToTalk("ctrl+alt+j", on_text=lambda t: None)
    assert ptt.hotkey == "ctrl+alt+j" and ptt.mouse_button is None
    assert inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4").mouse_button == 4


class _Seg:
    def __init__(self, text):
        self.text = text


def fake_whisper(fail_load_on=(), fail_run_on=(), text="케틀 노플"):
    """faster_whisper 가짜 모듈(선택 의존성 없이 돈다). 만든 모델·받아쓰기 호출을 기록한다.

    fail_load_on : 이 장치로 모델을 만들면 예외. fail_run_on : 이 장치 모델은 받아쓰기(세그먼트 순회) 중 예외 —
    faster-whisper 는 세그먼트가 지연 생성기라 오류가 순회 중에 난다.
    """
    fw = types.ModuleType("faster_whisper")
    fw.made, fw.runs = [], []

    class WhisperModel:
        def __init__(self, size, device="auto", compute_type="int8"):
            if device in fail_load_on:
                raise RuntimeError(f"{device} unsupported")
            self.device = device
            fw.made.append((size, device, compute_type))

        def transcribe(self, audio, **kw):
            fw.runs.append(self.device)

            def gen():
                if self.device in fail_run_on:
                    raise RuntimeError(f"{self.device} kernel error")
                yield _Seg(text)
            return gen(), None

    fw.WhisperModel = WhisperModel
    return fw


def test_stt_mps_falls_back_to_cpu(monkeypatch):
    """voice.stt_device=mps(CTranslate2 실험 백엔드)가 안 올라가면 같은 모델을 CPU(int8)로 올리고 한 번 알린다."""
    from coach.io import input as inp
    fw = fake_whisper(fail_load_on=("mps",))
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    notes = []
    stt = inp.STT(model_size="medium", device="mps", compute_type="float16", on_device_fallback=notes.append)
    stt._ensure()
    assert fw.made == [("medium", "cpu", "int8")] and stt.device_used == "cpu"
    assert "mps" in stt.fallback_reason and len(notes) == 1 and "mps" in notes[0]
    ok = inp.STT(model_size="small", device="cpu")
    ok._ensure()
    assert ok.device_used == "cpu" and ok.fallback_reason == ""


def test_stt_mps_runtime_failure_retries_on_cpu(monkeypatch):
    """로드는 됐는데 받아쓰기 중 mps 가 실패하면: CPU 로 다시 올려 그 말을 다시 받아쓰고, 한 번만 알린다."""
    from coach.io import input as inp
    fw = fake_whisper(fail_run_on=("mps",))
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    notes = []
    stt = inp.STT(model_size="medium", device="mps", on_device_fallback=notes.append)
    audio = np.zeros(16000, dtype="float32")
    assert stt.transcribe(audio) == "케틀 노플"                  # 이번 말도 잃지 않는다
    assert fw.made == [("medium", "mps", "int8"), ("medium", "cpu", "int8")]
    assert fw.runs == ["mps", "cpu"] and stt.device_used == "cpu"
    assert len(notes) == 1 and "mps" in notes[0]
    assert stt.transcribe(audio, initial_prompt="힌트") == "케틀 노플"
    assert fw.runs[-1] == "cpu" and len(notes) == 1             # 두 번째부터는 CPU, 알림 없음
    # CPU 에서 난 오류는 대체 없이 그대로 올린다(기존 동작)
    fw2 = fake_whisper(fail_run_on=("cpu",))
    monkeypatch.setitem(sys.modules, "faster_whisper", fw2)
    with pytest.raises(RuntimeError):
        inp.STT(model_size="small", device="cpu").transcribe(audio)


def test_push_to_talk_device_fallback_logs_and_notifies(quartz, monkeypatch):
    """PushToTalk: mps 실패 → 로그 한 줄 + on_device_fallback(앱이 말로 알림) 한 번, 음성 입력은 계속 된다."""
    from coach.io import input as inp
    q = quartz()
    fw = fake_whisper(fail_run_on=("mps",))
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    monkeypatch.setattr(inp, "_Recorder", FakeRecorder)
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "fake")))
    spoken, logs, texts = [], [], []
    got = threading.Event()
    noted = threading.Event()

    def on_fb(why):
        spoken.append(why)
        noted.set()

    def on_text(t):
        texts.append(t)
        got.set()

    ptt = inp.PushToTalk("", on_text=on_text, ptt="mouse4", use_stt=True, model_size="medium", stt_device="mps",
                         on_device_fallback=on_fb, log=logs.append)
    assert ptt.start()[0]
    assert noted.wait(2.0)                                     # 미리 올리기(warmup) 에서 mps 실패 → CPU
    ev = FakeEvent(4)
    q.callback(None, DOWN, ev, None)
    q.callback(None, UP, ev, None)
    assert got.wait(2.0) and texts == ["케틀 노플"]
    assert len(spoken) == 1 and "mps" in spoken[0]
    assert len([m for m in logs if "CPU" in m]) == 1
    assert not any("STT 실패" in m for m in logs)
    ptt.stop()


def test_push_to_talk_passes_model_and_device(quartz, monkeypatch):
    from coach.io import input as inp
    quartz()
    monkeypatch.setattr(inp, "_Recorder", FakeRecorder)
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "fake")))
    monkeypatch.setattr(inp.STT, "warmup", lambda self: None)
    ptt = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True, model_size="medium",
                         stt_device="mps", log=lambda m: None)
    assert ptt.start()[0]
    assert (ptt.stt.model_size, ptt.stt.device) == ("medium", "mps")
    ptt.stop()


# ─────────────────── 시작 때 마이크 확인(최종 리뷰: 게임 중 권한 대화상자 방지) ───────────────────
def fake_sounddevice(peak=0.2, no_device=False, open_error=None, block=None):
    """sounddevice 가짜 모듈(실제 마이크를 열지 않는다). 연/닫은 스트림을 기록한다.

    peak : start() 때 콜백에 넣을 표본 값(0 = 무음 — macOS 가 권한 없을 때 주는 것과 같은 모양).
    no_device : 기본 입력 장치 없음(query_devices(kind="input") 가 PortAudioError).
    open_error : InputStream 생성 때 던질 예외. block : start() 가 이 Event 가 설정될 때까지 멈춘다(응답 없음 흉내).
    """
    sd = types.ModuleType("sounddevice")
    sd.opened, sd.closed = [], []

    class PortAudioError(Exception):
        pass

    def query_devices(device=None, kind=None):
        if no_device:
            raise PortAudioError("Error querying device -1")
        return {"name": "가짜 마이크", "max_input_channels": 1}

    class InputStream:
        def __init__(self, samplerate=None, channels=None, dtype=None, callback=None):
            if open_error is not None:
                raise open_error
            self.callback = callback
            sd.opened.append(self)

        def start(self):
            if block is not None:
                block.wait(5.0)
            self.callback(np.full((160, 1), peak, dtype="float32"), 160, None, None)

        def stop(self):
            pass

        def close(self):
            sd.closed.append(self)

    sd.PortAudioError = PortAudioError
    sd.query_devices = query_devices
    sd.InputStream = InputStream
    return sd


def test_probe_microphone_reports_ok_denied_no_device(monkeypatch):
    """probe_microphone: 기본 입력 장치를 잠깐 열었다 닫는다 → ok / denied(전부 0) / no_device / error."""
    from coach.io import input as inp
    monkeypatch.setattr(sys, "platform", "darwin")                  # 거부 문구의 macOS 안내(LoLCoach)까지 본다
    sd = fake_sounddevice(peak=0.2)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    status, text = inp.probe_microphone(seconds=0.01)
    assert status == "ok" and "마이크 OK" in text
    assert len(sd.opened) == 1 and sd.closed == sd.opened          # 열었으면 반드시 닫는다

    sd = fake_sounddevice(peak=0.0)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    status, text = inp.probe_microphone(seconds=0.01)
    assert status == "denied" and "권한" in text and "LoLCoach" in text
    assert sd.closed == sd.opened

    sd = fake_sounddevice(no_device=True)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    status, text = inp.probe_microphone(seconds=0.01)
    assert status == "no_device" and "입력 장치" in text and sd.opened == []

    sd = fake_sounddevice(open_error=RuntimeError("busy"))
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    status, text = inp.probe_microphone(seconds=0.01)
    assert status == "error" and "RuntimeError" in text


def test_probe_microphone_does_not_hang(monkeypatch):
    """스트림 시작이 멈춰도(권한 대화상자 대기 등) 시간 안에 돌아온다 — 시작이 막히지 않게."""
    from coach.io import input as inp
    gate = threading.Event()
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sounddevice(block=gate))
    t0 = time.monotonic()
    status, text = inp.probe_microphone(seconds=0.01, timeout=0.2)
    gate.set()
    assert time.monotonic() - t0 < 2.0
    assert status == "error" and "응답 없음" in text


def test_push_to_talk_mic_check_opens_mic_at_start(quartz, monkeypatch):
    """mic_check=True: STT 가 켜진 PTT 시작 때 마이크를 한 번 열었다 닫고(권한 대화상자를 게임 전에), 결과를 시작 문구에.
    기본(mic_check=False)은 예전처럼 첫 누름 전에는 마이크를 열지 않는다."""
    from coach.io import input as inp
    quartz()
    monkeypatch.setattr(inp, "MIC_PROBE_S", 0.01)
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "fake")))
    sd = fake_sounddevice(peak=0.2)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    ptt = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True, stt=FakeSTT(),
                         enabled_fn=lambda: True, log=lambda m: None, mic_check=True)
    ok, why = ptt.start()
    assert ok and "마이크 OK" in why and "STT" in why
    assert len(sd.opened) == 1 and sd.closed == sd.opened          # 누르기 전에 열었다 닫았다
    ptt.stop()

    sd = fake_sounddevice(peak=0.0)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    logs = []
    ptt = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True, stt=FakeSTT(),
                         enabled_fn=lambda: True, log=logs.append, mic_check=True)
    ok, why = ptt.start()
    assert ok and "권한" in why                                     # 거부(무음)도 PTT 는 켜 두고 이유를 알린다
    ptt.stop()

    sd = fake_sounddevice(peak=0.2)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    ptt = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True, stt=FakeSTT(),
                         enabled_fn=lambda: True, log=lambda m: None)
    ok, why = ptt.start()
    assert ok and "마이크" not in why and sd.opened == []           # 기본은 기존 동작
    ptt.stop()

    # STT 가 없으면(브리핑 요청 모드) 마이크를 쓸 일이 없으니 열지 않는다
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (False, "없음")))
    sd = fake_sounddevice(peak=0.2)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    ptt = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True, on_press_no_stt=lambda: None,
                         log=lambda m: None, mic_check=True)
    assert ptt.start()[0] and sd.opened == []
    ptt.stop()


# ─────────────── 단계 로그 + 말 대답(첫 실게임 시험 2026-12-14: 옆 버튼에 아무 반응이 없었다) ───────────────
class ScriptedRecorder:
    """stop() 이 돌려줄 녹음(seconds 초, 값 level)을 정한다. fail_start 면 start() 가 실패(마이크 열기 실패 흉내)."""

    def __init__(self, sr=16000, seconds=1.0, level=0.0, fail_start=False):
        self.sr, self.seconds, self.level, self.fail_start = sr, seconds, level, fail_start

    def start(self):
        if self.fail_start:
            raise RuntimeError("Invalid device")

    def stop(self):
        return np.full(int(self.sr * self.seconds), self.level, dtype="float32")


class ScriptSTT:
    """받아쓰기 결과(문자열) 또는 예외를 정해 둔 STT."""

    device_used = "mps"

    def __init__(self, result=""):
        self.result = result

    def warmup(self):
        pass

    def transcribe(self, audio, initial_prompt=None):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_mouse_ptt_logs_each_press_and_why_blocked(quartz):
    """탭 콜백이 버튼 4 누름을 받을 때마다 한 줄: 켜져 있으면 '버튼 눌림', 꺼져 있으면 왜 무시했는지."""
    from coach.io.ptt_mouse import MouseButtonPTT
    q = quartz()
    logs, calls = [], []
    enabled = [False]
    m = MouseButtonPTT(4, on_press=lambda: calls.append("press"), on_release=lambda: calls.append("release"),
                       enabled_fn=lambda: enabled[0], blocked_reason_fn=lambda: "롤이 맨 앞 아님(맨 앞: Safari)",
                       log=logs.append)
    assert m.start()[0]
    ev = FakeEvent(4)
    q.callback(None, DOWN, ev, None)
    q.callback(None, UP, ev, None)
    assert calls == [] and logs == ["[voice] 버튼 눌림 — 무시: 롤이 맨 앞 아님(맨 앞: Safari)"]
    enabled[0] = True
    q.callback(None, DOWN, ev, None)
    assert calls == ["press"] and logs[-1] == "[voice] 버튼 눌림"
    q.callback(None, UP, ev, None)
    q.callback(None, DOWN, FakeEvent(3), None)            # 다른 버튼은 로그도 없다
    assert len(logs) == 2
    m.stop()
    # 이유 함수가 없거나 실패해도 죽지 않는다
    m = MouseButtonPTT(4, on_press=lambda: None, enabled_fn=lambda: False, log=logs.append)
    assert m.start()[0]
    q.callback(None, DOWN, ev, None)
    assert logs[-1] == "[voice] 버튼 눌림 — 무시: 꺼짐"
    m.stop()
    m = MouseButtonPTT(4, on_press=lambda: None, enabled_fn=lambda: False, blocked_reason_fn=lambda: 1 / 0,
                       log=logs.append)
    assert m.start()[0]
    q.callback(None, DOWN, ev, None)
    assert logs[-1].startswith("[voice] 버튼 눌림 — 무시: 판정 실패")
    m.stop()


def test_push_to_talk_stage_logs_and_spoken_feedback(quartz, monkeypatch):
    """누름 → 녹음 길이·최대 음량 → 받아쓰기 결과(빈 것도)를 한 줄씩. 명령까지 못 가면 짧게 말한다(on_feedback)."""
    from coach.io import input as inp
    from coach.io.commands import UNCLEAR_REPLY
    q = quartz()
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "fake")))
    logs, said, texts, cues = [], [], [], []
    done = threading.Event()

    def feedback(t):
        said.append(t)
        done.set()

    def on_text(t):
        texts.append(t)
        done.set()

    stt = ScriptSTT("")
    ptt = inp.PushToTalk("", on_text=on_text, ptt="mouse4", use_stt=True, stt=stt, enabled_fn=lambda: True,
                         log=logs.append, on_feedback=feedback, press_cue=lambda: cues.append(1))
    assert ptt.start()[0]
    ev = FakeEvent(4)

    def utter(rec, result=""):
        done.clear()
        stt.result = result
        ptt._rec = rec
        q.callback(None, DOWN, ev, None)
        q.callback(None, UP, ev, None)
        assert done.wait(2.0)

    utter(ScriptedRecorder(seconds=1.0, level=0.0))                 # 무음(전부 0) + 빈 받아쓰기 → 마이크 안내
    assert said == [inp.MIC_SILENT_REPLY] and texts == []
    assert "[voice] 버튼 눌림" in logs
    assert any(l.startswith("[voice] 녹음 1.0초, 최대 음량 0.000") for l in logs), logs
    assert any(l.startswith("[voice] 받아쓰기 '' (") and "mps" in l for l in logs), logs
    utter(ScriptedRecorder(seconds=1.0, level=0.2))                 # 소리는 있는데 빈 받아쓰기 → 다시 말해 달라
    assert said[-1] == UNCLEAR_REPLY
    n = len(said)
    utter(ScriptedRecorder(seconds=1.0, level=0.2), "케틀 노플")    # 성공 → 명령으로(대답은 명령 쪽이 한다)
    assert texts == ["케틀 노플"] and len(said) == n
    assert any(l.startswith("[voice] 받아쓰기 '케틀 노플' (") for l in logs) and "[나] 케틀 노플" in logs
    utter(ScriptedRecorder(seconds=1.0, level=0.2), RuntimeError("boom"))   # STT 예외 → 로그 + 짧은 안내
    assert said[-1] == inp.STT_FAILED_REPLY and any("STT 실패" in l and "boom" in l for l in logs)
    utter(ScriptedRecorder(seconds=0.1, level=0.2), "들리면 안 됨")  # 너무 짧게 누름 → 받아쓰지 않고 안내
    assert said[-1] == inp.SHORT_PRESS_REPLY and "들리면 안 됨" not in texts
    assert any(l.startswith("[voice] 녹음 0.1초") for l in logs)
    utter(ScriptedRecorder(fail_start=True))                        # 녹음 시작 실패 → 로그 + 안내
    assert said[-1] == inp.MIC_OPEN_FAILED_REPLY
    assert any(l.startswith("[voice] 녹음 시작 실패: RuntimeError") for l in logs)
    assert len(cues) == 5                                           # 녹음이 시작된 누름마다 누름 소리 한 번
    ptt.stop()


class FakeIOKit:
    """IOHIDCheckAccess / IOHIDRequestAccess 흉내(실제 TCC 를 건드리지 않는다)."""

    def __init__(self, access, grant=False):
        self.access, self.grant = access, grant
        self.checked, self.requests = [], 0

    def IOHIDCheckAccess(self, request_type):
        self.checked.append(request_type)
        return self.access

    def IOHIDRequestAccess(self, request_type):
        self.requests += 1
        return self.grant


def test_input_monitoring_access(monkeypatch):
    """입력 모니터링(IOHIDCheckAccess, ListenEvent=1): 허용·거부·미정을 문구로. request=True 면 없을 때 한 번 요청."""
    from coach.io import ptt_mouse as pm
    monkeypatch.setattr(sys, "platform", "darwin")
    k = FakeIOKit(0)
    st, text = pm.input_monitoring_access(request=True, iokit=k)
    assert st == "granted" and "입력 모니터링 허용" in text and "IOHIDCheckAccess=0" in text
    assert k.checked == [1] and k.requests == 0
    k = FakeIOKit(1)
    st, text = pm.input_monitoring_access(request=False, iokit=k)
    assert st == "denied" and "IOHIDCheckAccess=1" in text and k.requests == 0
    st, text = pm.input_monitoring_access(request=True, iokit=k)
    assert st == "requested" and k.requests == 1 and "요청" in text and "입력 모니터링" in text
    k = FakeIOKit(2, grant=True)
    st, text = pm.input_monitoring_access(request=True, iokit=k)
    assert st == "granted" and k.requests == 1 and "IOHIDCheckAccess=2" in text

    def broken():
        raise OSError("no IOKit")

    monkeypatch.setattr(pm, "_load_iokit", broken)
    st, text = pm.input_monitoring_access(request=True)
    assert st == "unavailable" and "OSError" in text
    monkeypatch.setattr(sys, "platform", "linux")
    k = FakeIOKit(0)
    assert pm.input_monitoring_access(request=True, iokit=k)[0] == "unavailable" and k.checked == []


def test_push_to_talk_start_reports_tap_and_input_monitoring(quartz, monkeypatch):
    """input_check=True(앱, macOS): 시작 때 입력 모니터링을 확인·요청하고 결과를 시작 문구(자기 점검 '입력' 줄)와 로그에.
    탭을 만들었는지도 로그에. 기본(False)은 확인하지 않는다."""
    from coach.io import input as inp
    from coach.io import ptt_mouse as pm
    quartz()
    monkeypatch.setattr(inp.STT, "available", staticmethod(lambda: (True, "fake")))
    k = FakeIOKit(1)
    monkeypatch.setattr(pm, "_load_iokit", lambda: k)
    logs = []
    ptt = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True, stt=ScriptSTT(),
                         enabled_fn=lambda: True, log=logs.append, input_check=True)
    ok, why = ptt.start()
    assert ok and "입력 모니터링" in why and "IOHIDCheckAccess=1" in why and k.requests == 1
    assert any(l.startswith("[voice] 마우스 탭 생성됨") for l in logs), logs
    assert any(l.startswith("[voice] 입력 모니터링") for l in logs), logs
    ptt.stop()
    quartz(tap_ok=False)
    ok, why = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True, stt=ScriptSTT(),
                             log=logs.append, input_check=True).start()
    assert not ok and "IOHIDCheckAccess=1" in why
    assert any(l.startswith("[voice] 마우스 탭 생성 실패") for l in logs)
    quartz()
    k2 = FakeIOKit(1)
    monkeypatch.setattr(pm, "_load_iokit", lambda: k2)
    ptt = inp.PushToTalk("", on_text=lambda t: None, ptt="mouse4", use_stt=True, stt=ScriptSTT(), log=logs.append)
    ok, why = ptt.start()
    assert ok and "입력 모니터링" not in why and k2.checked == [] and k2.requests == 0
    ptt.stop()


def test_press_cue_plays_system_sound(monkeypatch):
    """누름 소리: macOS NSSound("Tink") 를 작은 음량으로. 없거나 다른 OS 면 꺼짐(예외 없음)."""
    from coach.io import input as inp

    class Snd:
        def __init__(self):
            self.volume, self.calls = None, []

        def setVolume_(self, v):
            self.volume = v

        def stop(self):
            self.calls.append("stop")

        def play(self):
            self.calls.append("play")

    snd = Snd()
    appkit = types.SimpleNamespace(NSSound=types.SimpleNamespace(soundNamed_=lambda n: snd if n == "Tink" else None))
    monkeypatch.setattr(sys, "platform", "darwin")
    cue = inp.PressCue(appkit=appkit)
    ok, why = cue.available()
    assert ok and "Tink" in why and snd.volume == inp.PTT_CUE_VOLUME < 0.5
    cue()
    assert snd.calls == ["stop", "play"]
    missing = inp.PressCue(name="Nope", appkit=appkit)
    assert not missing.available()[0]
    missing()                                             # 소리가 없어도 조용히
    monkeypatch.setattr(sys, "platform", "linux")
    assert not inp.PressCue(appkit=appkit).available()[0]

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


def test_stt_mps_falls_back_to_cpu(monkeypatch):
    """voice.stt_device=mps(CTranslate2 실험 백엔드)가 안 올라가면 같은 모델을 CPU 로 올린다."""
    import faster_whisper
    from coach.io import input as inp
    made = []

    class FakeModel:
        def __init__(self, size, device="auto", compute_type="int8"):
            if device == "mps":
                raise RuntimeError("mps unsupported")
            made.append((size, device, compute_type))

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeModel)
    stt = inp.STT(model_size="medium", device="mps")
    stt._ensure()
    assert made == [("medium", "cpu", "int8")] and stt.device_used == "cpu" and "mps" in stt.fallback_reason
    ok = inp.STT(model_size="small", device="cpu")
    ok._ensure()
    assert ok.device_used == "cpu" and ok.fallback_reason == ""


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

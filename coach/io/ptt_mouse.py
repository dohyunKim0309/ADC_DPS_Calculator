"""마우스 옆 버튼 푸시투토크(macOS) — 듣기 전용 ``CGEventTap``.

스펙 §6.5: 사용자 위쪽 옆 버튼 = CGEvent 버튼 번호 **4**(2026-12-14 듣기 전용 탭 탐침으로 확인).
누르면 ``on_press()``, 떼면 ``on_release()``. 탭은 ``kCGEventTapOptionListenOnly`` 라 **클릭을 가로채지 않는다** —
브라우저 "뒤로 가기" 같은 원래 동작은 그대로 일어난다. 그래서 게임 밖에서는 ``enabled_fn()`` 이 False 를 돌려
무시하게 한다(스펙 §6.7: 게임 진행 중 + 롤이 맨 앞일 때만).

· Quartz(pyobjc-framework-Quartz)는 함수 안에서 import 한다 — 맥이 아니거나 없으면 ``available()`` 이 (False, 사유).
· 탭 생성은 macOS **입력 모니터링** 권한이 필요할 수 있다 — 실패하면 ``start()`` 가 (False, 안내).
  [Hypothesis] 마우스 버튼만 듣는 듣기 전용 탭도 권한이 없으면 생성이 실패한다(키보드 탭과 같은 규칙으로 가정).
· 탭은 전용 데몬 스레드의 CFRunLoop 에서 돈다(메인 스레드가 AppKit 이어도 무관).
· 콜백 예외는 삼키고 ``log`` 로만 남긴다(탭이 죽지 않게).
"""
from __future__ import annotations

import re
import sys
import threading
from typing import Callable, Optional

INPUT_MONITORING_HELP = ("시스템 설정 → 개인정보 보호 및 보안 → 입력 모니터링에서 코치를 실행한 앱(터미널, "
                         "PyCharm 또는 코치 앱 묶음)을 켠 뒤 다시 실행하세요.")


def mouse_button_from_spec(spec) -> Optional[int]:
    """설정 값 "mouse4" → 4. 마우스 버튼 표기가 아니면(핫키 문자열·빈 값) None."""
    m = re.fullmatch(r"\s*mouse\s*(\d+)\s*", str(spec or ""), flags=re.IGNORECASE)
    return int(m.group(1)) if m else None


class MouseButtonPTT:
    """마우스 버튼 하나의 누름/뗌을 듣는다(가로채지 않음).

    Parameters
    ----------
    button : CGEvent 버튼 번호(0=왼쪽 1=오른쪽 2=휠, 3·4=옆 버튼). 기본 4.
    on_press / on_release : 누름·뗌 콜백(탭 스레드에서 불린다 — 오래 걸리는 일은 하지 말 것).
    enabled_fn : False 를 돌려주면 누름을 무시한다. 단 켜져 있을 때 누른 버튼의 뗌은 꺼진 뒤라도 전달한다
        (녹음이 멈추지 않는 일을 막기 위해). 예외는 False 로 본다.
    quartz : Quartz 모듈 주입(테스트용). None 이면 ``import Quartz``.
    log : 오류 로그 함수.
    """

    def __init__(self, button: int = 4, on_press: Optional[Callable[[], None]] = None,
                 on_release: Optional[Callable[[], None]] = None,
                 enabled_fn: Callable[[], bool] = lambda: True, *, quartz=None,
                 log: Callable[[str], None] = lambda m: print(m, flush=True)):
        self.button = int(button)
        self.on_press = on_press
        self.on_release = on_release
        self.enabled_fn = enabled_fn
        self.log = log
        self._q = quartz
        self._tap = None
        self._cb_ref = None                     # 탭 콜백(PyObjC 가 수거하지 않게 붙잡아 둔다)
        self._loop = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._pressed = False

    # ── 준비 ──
    def _quartz(self):
        """Quartz 모듈(주입값 우선)."""
        if self._q is None:
            import Quartz  # type: ignore
            self._q = Quartz
        return self._q

    def available(self) -> tuple[bool, str]:
        """(사용 가능, 사유). macOS + Quartz 가 있어야 한다."""
        if sys.platform != "darwin":
            return False, "마우스 버튼 푸시투토크는 macOS 전용"
        try:
            self._quartz()
        except Exception as e:
            return False, f"Quartz 없음({type(e).__name__}) — `pip install pyobjc-framework-Quartz`"
        return True, "Quartz CGEventTap"

    @property
    def running(self) -> bool:
        """탭 스레드가 도는 중인가."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> tuple[bool, str]:
        """듣기 전용 탭을 만들고 전용 스레드에서 돌린다. (성공, 사유)."""
        if self.running:
            return True, f"마우스 버튼 {self.button}"
        ok, why = self.available()
        if not ok:
            return False, why
        q = self._quartz()
        mask = q.CGEventMaskBit(q.kCGEventOtherMouseDown) | q.CGEventMaskBit(q.kCGEventOtherMouseUp)

        def _cb(proxy, etype, event, refcon):
            return self._on_event(proxy, etype, event, refcon)

        try:
            tap = q.CGEventTapCreate(q.kCGSessionEventTap, q.kCGHeadInsertEventTap,
                                     q.kCGEventTapOptionListenOnly, mask, _cb, None)
        except Exception as e:
            return False, f"이벤트 탭 생성 실패({type(e).__name__}: {e}) — {INPUT_MONITORING_HELP}"
        if tap is None:
            return False, f"이벤트 탭 생성 실패 — 입력 모니터링 권한 필요. {INPUT_MONITORING_HELP}"
        self._tap = tap
        self._cb_ref = _cb
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="coach-mouse-ptt", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        return True, f"마우스 버튼 {self.button}(듣기 전용)"

    def _run(self) -> None:
        """탭 스레드: 런루프에 탭을 붙이고 정지 신호까지 돈다."""
        q = self._quartz()
        try:
            src = q.CFMachPortCreateRunLoopSource(None, self._tap, 0)
            self._loop = q.CFRunLoopGetCurrent()
            q.CFRunLoopAddSource(self._loop, src, q.kCFRunLoopCommonModes)
            q.CGEventTapEnable(self._tap, True)
        except Exception as e:
            self.log(f"[voice] 마우스 탭 시작 실패: {type(e).__name__}: {e}")
            self._ready.set()
            return
        self._ready.set()
        while not self._stop.is_set():
            try:
                q.CFRunLoopRunInMode(q.kCFRunLoopDefaultMode, 0.5, False)
            except Exception as e:
                self.log(f"[voice] 마우스 탭 런루프 오류: {type(e).__name__}: {e}")
                break

    def stop(self) -> None:
        """탭을 끄고 스레드를 멈춘다(여러 번 불러도 안전)."""
        self._stop.set()
        q = self._q
        if q is not None:
            if self._tap is not None:
                try:
                    q.CGEventTapEnable(self._tap, False)
                except Exception:
                    pass
            if self._loop is not None:
                try:
                    q.CFRunLoopStop(self._loop)
                except Exception:
                    pass
            if self._tap is not None and hasattr(q, "CFMachPortInvalidate"):
                try:
                    q.CFMachPortInvalidate(self._tap)
                except Exception:
                    pass
        if self._thread is not None:
            self._thread.join(2.0)
        self._thread = None
        self._tap = None
        self._loop = None
        self._pressed = False

    # ── 이벤트 ──
    def _enabled(self) -> bool:
        """enabled_fn() 결과(예외는 꺼짐으로)."""
        try:
            return bool(self.enabled_fn())
        except Exception:
            return False

    def _call(self, fn) -> None:
        """콜백 호출(예외는 로그만 — 탭 스레드가 죽지 않게)."""
        if fn is None:
            return
        try:
            fn()
        except Exception as e:
            self.log(f"[voice] 마우스 버튼 콜백 오류: {type(e).__name__}: {e}")

    def _on_event(self, proxy, etype, event, refcon):
        """탭 콜백. 항상 event 를 그대로 돌려준다(듣기 전용)."""
        q = self._q
        try:
            if etype in (q.kCGEventTapDisabledByTimeout, q.kCGEventTapDisabledByUserInput):
                if self._tap is not None:
                    q.CGEventTapEnable(self._tap, True)    # 시간 초과·보안 입력으로 꺼지면 다시 켠다
                return event
            btn = int(q.CGEventGetIntegerValueField(event, q.kCGMouseEventButtonNumber))
        except Exception:
            return event
        if btn != self.button:
            return event
        if etype == q.kCGEventOtherMouseDown:
            if not self._pressed and self._enabled():
                self._pressed = True
                self._call(self.on_press)
        elif etype == q.kCGEventOtherMouseUp:
            if self._pressed:
                self._pressed = False
                self._call(self.on_release)
        return event

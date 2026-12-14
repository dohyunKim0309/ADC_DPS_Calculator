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
· 단계 로그(첫 실게임 시험 2026-12-14 — 옆 버튼에 반응이 없었고 어디서 끊겼는지 몰랐다): 버튼 누름마다
  ``[voice] 버튼 눌림`` 또는 ``[voice] 버튼 눌림 — 무시: <이유>``(이유 = ``blocked_reason_fn()``).
· ``input_monitoring_access()``: 이 프로세스의 입력 모니터링 권한(IOKit ``IOHIDCheckAccess``)을 확인하고, 필요하면
  한 번 요청한다(``IOHIDRequestAccess`` — 대화상자를 게임 전에). 자기 점검 '입력' 줄에 그대로 싣는다.
"""
from __future__ import annotations

import re
import sys
import threading
import types
from typing import Callable, Optional

INPUT_MONITORING_HELP = ("시스템 설정 → 개인정보 보호 및 보안 → 입력 모니터링에서 코치를 실행한 앱(터미널, "
                         "PyCharm 또는 코치 앱 묶음)을 켠 뒤 다시 실행하세요.")
IOKIT_PATH = "/System/Library/Frameworks/IOKit.framework/IOKit"
IOHID_REQUEST_LISTEN = 1          # IOHIDRequestType.kIOHIDRequestTypeListenEvent (IOKit/hidsystem/IOHIDLib.h)
IOHID_ACCESS = {0: "granted", 1: "denied", 2: "unknown"}   # IOHIDAccessType: Granted / Denied / Unknown(아직 안 물음)
IOHID_REQUEST_TIMEOUT_S = 2.0     # 요청이 이 안에 안 끝나면 '요청함'으로 보고 시작을 계속한다


def _load_iokit():
    """IOKit 의 ``IOHIDCheckAccess`` / ``IOHIDRequestAccess``(ctypes, macOS 10.15+) → 두 함수를 가진 객체. 없으면 예외."""
    import ctypes
    lib = ctypes.CDLL(IOKIT_PATH)
    check, request = lib.IOHIDCheckAccess, lib.IOHIDRequestAccess
    check.argtypes, check.restype = [ctypes.c_int], ctypes.c_int
    request.argtypes, request.restype = [ctypes.c_int], ctypes.c_bool
    return types.SimpleNamespace(IOHIDCheckAccess=check, IOHIDRequestAccess=request)


def input_monitoring_access(request: bool = False, iokit=None) -> tuple:
    """이 프로세스의 입력 모니터링 권한(IOHID ListenEvent) → ``(상태, 자기 점검 문구)``. 예외를 던지지 않는다.

    상태: ``"granted"`` | ``"denied"`` | ``"unknown"``(아직 묻지 않음) | ``"requested"``(없어서 요청함) | ``"unavailable"``.
    문구에는 원래 값(``IOHIDCheckAccess=n``)을 함께 적는다 — 앱 묶음에서 exec 한 python 을 macOS(TCC)가 어느 앱으로
    보는지 확인하는 데 쓴다(2026-12-14: 시스템 설정에 LoLCoach 를 켰는데도 옆 버튼이 안 됐다).
    request : 허용이 아니면 ``IOHIDRequestAccess`` 를 한 번 부른다(대화상자를 게임 전에 — 마이크·화면 기록 처리와 같은
        이유). 다른 스레드에서 ``IOHID_REQUEST_TIMEOUT_S`` 초까지만 기다린다.
    iokit : 테스트 주입(``IOHIDCheckAccess``·``IOHIDRequestAccess`` 를 가진 객체). None 이면 ``_load_iokit()``.
    [Hypothesis] 마우스 버튼만 듣는 듣기 전용 CGEventTap 도 이 권한(ListenEvent)의 적용을 받는다 — 권한이 없으면 탭 생성이
    실패하거나, 만들어져도 이벤트가 오지 않을 수 있다. 실기 확인 전.
    """
    if sys.platform != "darwin":
        return "unavailable", f"입력 모니터링 확인은 macOS 전용(platform={sys.platform})"
    try:
        k = iokit if iokit is not None else _load_iokit()
        raw = int(k.IOHIDCheckAccess(IOHID_REQUEST_LISTEN))
    except Exception as e:
        return "unavailable", f"입력 모니터링 확인 불가({type(e).__name__}: {e})"
    status = IOHID_ACCESS.get(raw, "unknown")
    tag = f"IOHIDCheckAccess={raw}"
    if status == "granted":
        return "granted", f"입력 모니터링 허용됨({tag})"
    word = "거부됨" if status == "denied" else "미정"
    if not request:
        return status, f"입력 모니터링 {word}({tag}) — {INPUT_MONITORING_HELP}"
    box: dict = {}

    def ask():
        try:
            box["granted"] = bool(k.IOHIDRequestAccess(IOHID_REQUEST_LISTEN))
        except Exception as e:
            box["error"] = f"{type(e).__name__}: {e}"

    t = threading.Thread(target=ask, name="coach-iohid-request", daemon=True)
    t.start()
    t.join(IOHID_REQUEST_TIMEOUT_S)
    if box.get("granted"):
        return "granted", f"입력 모니터링 허용됨(방금, {tag})"
    if "error" in box:
        return status, f"입력 모니터링 {word}({tag}), 요청 실패({box['error']}) — {INPUT_MONITORING_HELP}"
    return "requested", f"입력 모니터링 {word}({tag}) — 권한을 요청함. 허용했으면 코치를 다시 켜세요. {INPUT_MONITORING_HELP}"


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
    log : 오류·단계 로그 함수(누름마다 ``[voice] 버튼 눌림…`` 한 줄).
    blocked_reason_fn : ``enabled_fn`` 이 False 일 때 무시한 이유(예 "게임 아님", "롤이 맨 앞 아님(맨 앞: Safari)").
        None 이면 "꺼짐". 예외는 "판정 실패(…)".
    """

    def __init__(self, button: int = 4, on_press: Optional[Callable[[], None]] = None,
                 on_release: Optional[Callable[[], None]] = None,
                 enabled_fn: Callable[[], bool] = lambda: True, *, quartz=None,
                 log: Callable[[str], None] = lambda m: print(m, flush=True),
                 blocked_reason_fn: Optional[Callable[[], str]] = None):
        self.button = int(button)
        self.on_press = on_press
        self.on_release = on_release
        self.enabled_fn = enabled_fn
        self.log = log
        self.blocked_reason_fn = blocked_reason_fn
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

    def _blocked_reason(self) -> str:
        """누름을 무시한 이유(``blocked_reason_fn``, 없으면 "꺼짐", 실패하면 "판정 실패(…)")."""
        if self.blocked_reason_fn is None:
            return "꺼짐"
        try:
            return str(self.blocked_reason_fn() or "꺼짐")
        except Exception as e:
            return f"판정 실패({type(e).__name__})"

    def _log(self, msg: str) -> None:
        """단계 로그(로그 함수 실패가 탭 콜백을 깨지 않게)."""
        try:
            self.log(msg)
        except Exception:
            pass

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
            if self._pressed:
                return event
            if self._enabled():
                self._log("[voice] 버튼 눌림")
                self._pressed = True
                self._call(self.on_press)
            else:
                self._log(f"[voice] 버튼 눌림 — 무시: {self._blocked_reason()}")
        elif etype == q.kCGEventOtherMouseUp:
            if self._pressed:
                self._pressed = False
                self._call(self.on_release)
        return event

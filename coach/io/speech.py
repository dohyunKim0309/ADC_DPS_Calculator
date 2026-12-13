"""발화 큐 + 출력 싱크(콘솔 / TTS).

DESIGN §2 의 ``Alert`` 를 받아 말할 순서를 정한다.

규칙(테스트: ``tests/coach/test_io_speech.py``):
  · **우선순위**: ``priority`` 가 낮을수록 먼저(0=긴급 … 3=정보). 같은 우선순위는 들어온 순서.
  · **TTL**: 꺼낼 때 ``now > created_at + ttl`` 이면 버린다(말할 때를 놓친 알림은 말하지 않음).
    시각은 **게임 시간**(``now_fn``)이다 — 리플레이 배속에서도 같은 의미를 갖게.
  · **중복 억제**: 같은 ``key`` 가 ``dedupe_window`` 초 안에 다시 들어오면 버린다(받아들인 시각 기준).
  · **교전 중 억제**: ``in_fight`` 가 켜져 있으면 priority 0 만 말한다. 나머지는 큐에 남아 있다가
    교전이 끝난 뒤 TTL 안이면 말한다. 에이전트(LLM) 발화도 이 규칙으로 막힌다(DESIGN §6 "교전 중 발화 금지").
  · **LLM 은 priority 0 을 낼 수 없다**: ``source == "agent"`` 이면 priority 를 1 이상으로 올린다.
  · **끼어들기**: priority 0 이 들어왔는데 지금 말하는 항목이 ``interruptible`` 이고 우선순위가 더 낮으면
    싱크의 ``stop()`` 을 부른다(TTS 엔진이 지원할 때만 실제로 끊긴다).

싱크는 ``say(text, alert)`` / ``stop()`` 두 메서드만 있으면 된다. 큐의 핵심 로직(``push``/``pop_next``)은
스레드 없이도 동작하므로 테스트는 결정적으로 돈다. 실제 앱은 ``start()`` 로 워커 스레드를 띄운다.
"""
from __future__ import annotations

import heapq
import itertools
import sys
import threading
from dataclasses import replace
from typing import Callable, Optional

AGENT_SOURCE = "agent"


# ─────────────────────────────── 싱크 ───────────────────────────────
class ConsoleSink:
    """콘솔 출력 싱크. 말 대신 한 줄을 찍는다(텍스트 전용 모드·TTS 없을 때의 기본)."""

    name = "console"

    def __init__(self, print_fn: Callable[[str], None] | None = None):
        self._print = print_fn or (lambda s: print(s, flush=True))

    def say(self, text: str, alert=None) -> None:
        """한 문장 출력. alert 가 있으면 출처 태그를 앞에 붙인다."""
        src = getattr(alert, "source", "") if alert is not None else ""
        tag = f"[코치·{src}]" if src else "[코치]"
        self._print(f"{tag} {text}")

    def stop(self) -> None:
        """콘솔은 끊을 것이 없다."""


class TTSSink:
    """pyttsx3(Windows SAPI5) 음성 싱크. 콘솔에도 같은 문장을 찍는다.

    pyttsx3 엔진은 COM 객체라 **처음 말하는 스레드에서 지연 생성**한다(발화 큐 워커 스레드).
    엔진 생성·발화가 실패하면 이후로는 콘솔만 쓴다(게임 중 예외로 죽지 않게).

    Parameters
    ----------
    rate : 말 속도(pyttsx3 rate, 기본 200 근처가 보통). None 이면 엔진 기본값.
    voice_hint : 목소리 선택 힌트(부분 일치, 대소문자 무관). 기본 "ko" → 한국어 음성(예 "Microsoft Heami").
    """

    name = "tts"

    def __init__(self, rate: Optional[int] = 190, voice_hint: str = "ko",
                 console: Optional[ConsoleSink] = None):
        self.rate = rate
        self.voice_hint = (voice_hint or "").lower()
        self.console = console or ConsoleSink()
        self._engine = None
        self._broken = False

    @staticmethod
    def available() -> tuple[bool, str]:
        """pyttsx3 import 가능 여부와 사유."""
        try:
            import pyttsx3  # noqa: F401
        except Exception as e:  # ImportError 외 플랫폼 오류도 포함
            return False, f"pyttsx3 없음({type(e).__name__}) — `pip install pyttsx3`"
        return True, "pyttsx3"

    def _ensure_engine(self):
        """엔진 지연 생성 + 한국어 음성 선택. 실패 시 None."""
        if self._engine is not None or self._broken:
            return self._engine
        try:
            import pyttsx3
            eng = pyttsx3.init()
            if self.rate:
                eng.setProperty("rate", int(self.rate))
            if self.voice_hint:
                for v in eng.getProperty("voices") or []:
                    blob = " ".join(str(x) for x in (getattr(v, "id", ""), getattr(v, "name", ""),
                                                     getattr(v, "languages", ""))).lower()
                    if self.voice_hint in blob or "korean" in blob:
                        eng.setProperty("voice", v.id)
                        break
            self._engine = eng
        except Exception as e:
            self._broken = True
            self.console.say(f"(TTS 초기화 실패 → 콘솔만 사용: {type(e).__name__})")
        return self._engine

    def say(self, text: str, alert=None) -> None:
        """콘솔에 찍고, 엔진이 있으면 읽는다(블로킹 — 발화 큐 워커에서 호출)."""
        self.console.say(text, alert)
        eng = self._ensure_engine()
        if eng is None:
            return
        try:
            eng.say(text)
            eng.runAndWait()
        except Exception:
            self._broken = True
            self._engine = None

    def stop(self) -> None:
        """현재 발화 중단(지원될 때만)."""
        eng = self._engine
        if eng is not None:
            try:
                eng.stop()
            except Exception:
                pass


def make_sink(text_only: bool = False, tts_cfg: dict | None = None,
              print_fn: Callable[[str], None] | None = None):
    """설정에 맞는 싱크를 만든다.

    Returns
    -------
    (sink, reason) — reason 은 자기 점검 출력용 한 줄("TTS: pyttsx3" / "콘솔: --text-only" …).
    """
    console = ConsoleSink(print_fn)
    if text_only:
        return console, "콘솔(--text-only)"
    tts_cfg = tts_cfg or {}
    if not tts_cfg.get("enabled", True):
        return console, "콘솔(설정 io.tts.enabled=false)"
    ok, why = TTSSink.available()
    if not ok:
        return console, f"콘솔({why})"
    return TTSSink(rate=tts_cfg.get("rate", 190), voice_hint=tts_cfg.get("voice_hint", "ko"),
                   console=console), "TTS(pyttsx3)"


# ─────────────────────────────── 발화 큐 ───────────────────────────────
class SpeechQueue:
    """Alert 우선순위·TTL·중복 억제·교전 억제를 지키는 발화 큐(모듈 docstring 참조).

    Parameters
    ----------
    sink : ``say(text, alert)`` / ``stop()`` 를 가진 출력 싱크.
    now_fn : 현재 **게임 시간**(초)을 돌려주는 함수. TTL 판정에 쓴다.
    max_pending : 대기 항목 상한. 넘치면 가장 덜 중요한(우선순위 큰·오래된) 항목을 버린다.
    """

    def __init__(self, sink, now_fn: Callable[[], float] = lambda: 0.0, *, max_pending: int = 32):
        self.sink = sink
        self.now_fn = now_fn
        self.max_pending = max_pending
        self._heap: list = []
        self._seq = itertools.count()
        self._last_accept: dict[str, float] = {}
        self._in_fight = False
        self._speaking = None
        self._cv = threading.Condition()
        self._thread: Optional[threading.Thread] = None
        self._stop = False
        self.spoken: list = []           # 말한 Alert 기록(테스트·디버그; 최근 200개)
        self.dropped: list = []          # (사유, Alert) 최근 200개

    # ── 상태 ──
    @property
    def in_fight(self) -> bool:
        """교전 중 플래그."""
        return self._in_fight

    def set_in_fight(self, value: bool) -> None:
        """교전 플래그 설정. 해제되면 대기 중인 항목을 깨운다."""
        with self._cv:
            self._in_fight = bool(value)
            self._cv.notify_all()

    def pending(self) -> int:
        """대기 중 항목 수."""
        with self._cv:
            return len(self._heap)

    def _drop(self, reason: str, alert) -> None:
        self.dropped.append((reason, alert))
        del self.dropped[:-200]

    # ── 넣기 ──
    def push(self, alert) -> bool:
        """알림 하나를 넣는다. 받아들였으면 True(중복이면 False).

        에이전트 출처는 priority 를 1 이상으로 올린다(LLM 은 0 을 낼 수 없다, DESIGN §2).
        """
        if alert is None or not getattr(alert, "text", ""):
            return False
        if getattr(alert, "source", "") == AGENT_SOURCE and alert.priority < 1:
            alert = replace(alert, priority=1)
        with self._cv:
            last = self._last_accept.get(alert.key)
            if last is not None and alert.dedupe_window > 0 and \
                    (alert.created_at - last) < alert.dedupe_window:
                self._drop("dedupe", alert)
                return False
            self._last_accept[alert.key] = alert.created_at
            heapq.heappush(self._heap, (alert.priority, next(self._seq), alert))
            if len(self._heap) > self.max_pending:
                # 가장 덜 중요한 항목(우선순위 큰 것 중 가장 늦게 온 것)을 버린다
                worst = max(self._heap, key=lambda e: (e[0], e[1]))
                self._heap.remove(worst)
                heapq.heapify(self._heap)
                self._drop("overflow", worst[2])
            cur = self._speaking
            if alert.priority == 0 and cur is not None and cur.interruptible and cur.priority > 0:
                try:
                    self.sink.stop()
                except Exception:
                    pass
            self._cv.notify_all()
        return True

    # ── 꺼내기(동기 핵심 로직) ──
    def pop_next(self):
        """지금 말할 다음 Alert 를 꺼낸다. 없거나 교전 억제로 막혔으면 None.

        만료 항목(TTL)은 꺼내는 김에 버린다.
        """
        with self._cv:
            return self._pop_locked()

    def _pop_locked(self):
        now = self.now_fn()
        keep = []
        chosen = None
        while self._heap:
            pri, seq, a = heapq.heappop(self._heap)
            if now > a.created_at + a.ttl:
                self._drop("ttl", a)
                continue
            if self._in_fight and pri > 0:
                keep.append((pri, seq, a))
                continue
            chosen = a
            break
        for e in keep:
            heapq.heappush(self._heap, e)
        return chosen

    def speak_pending(self) -> int:
        """스레드 없이 지금 말할 수 있는 항목을 전부 말한다(테스트·텍스트 전용 루프용). 말한 수 반환."""
        n = 0
        while True:
            a = self.pop_next()
            if a is None:
                return n
            self._say(a)
            n += 1

    def _say(self, a) -> None:
        self._speaking = a
        try:
            self.sink.say(a.text, a)
        except Exception as e:  # 싱크 오류가 큐를 죽이지 않게
            print(f"[speech] sink error: {type(e).__name__}: {e}", file=sys.stderr)
        finally:
            self._speaking = None
        self.spoken.append(a)
        del self.spoken[:-200]

    # ── 워커 스레드 ──
    def start(self) -> None:
        """발화 워커 스레드를 띄운다(데몬)."""
        if self._thread is not None:
            return
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="coach-speech", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            with self._cv:
                if self._stop:
                    return
                a = self._pop_locked()
                if a is None:
                    # 교전 해제·새 항목·TTL 재평가를 위해 주기적으로 깬다
                    self._cv.wait(timeout=0.5)
                    continue
            self._say(a)

    def stop(self, timeout: float = 2.0) -> None:
        """워커 정지 + 진행 중 발화 중단."""
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        try:
            self.sink.stop()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

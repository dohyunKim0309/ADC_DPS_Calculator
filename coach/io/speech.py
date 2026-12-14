"""발화 큐 + 출력 싱크(콘솔 / TTS: Windows pyttsx3, macOS ``say``).

DESIGN §2 의 ``Alert`` 를 받아 말할 순서를 정한다.

규칙(테스트: ``tests/coach/test_io_speech.py``):
  · **우선순위**: ``priority`` 가 낮을수록 먼저(0=긴급 … 3=정보). 같은 우선순위는 들어온 순서.
  · **TTL**: 꺼낼 때 ``now > created_at + ttl`` 이면 버린다(말할 때를 놓친 알림은 말하지 않음).
    시각은 **게임 시간**(``now_fn``)이다 — 리플레이 배속에서도 같은 의미를 갖게.
  · **중복 억제**: 같은 ``key`` 가 ``dedupe_window`` 초 안에 다시 들어오면 버린다(받아들인 시각 기준).
  · **교전 중 억제**: ``in_fight`` 가 켜져 있으면 priority 0 만 말한다. 나머지는 큐에 남아 있다가
    교전이 끝난 뒤 TTL 안이면 말한다. 에이전트(LLM) 발화도 이 규칙으로 막힌다(DESIGN §6 "교전 중 발화 금지").
    예외: ``push(..., through_fight=True)`` — 사용자가 말로 물은 질문의 답(2026-12-14 사용자 결정).
  · **LLM 은 priority 0 을 낼 수 없다**: ``source == "agent"`` 이면 priority 를 1 이상으로 올린다.
  · **끼어들기**: priority 0 이 들어왔는데 지금 말하는 항목이 ``interruptible`` 이고 우선순위가 더 낮으면
    싱크의 ``stop()`` 을 부른다(TTS 엔진이 지원할 때만 실제로 끊긴다).

싱크는 ``say(text, alert)`` / ``stop()`` 두 메서드만 있으면 된다. 큐의 핵심 로직(``push``/``pop_next``)은
스레드 없이도 동작하므로 테스트는 결정적으로 돈다. 실제 앱은 ``start()`` 로 워커 스레드를 띄운다.
"""
from __future__ import annotations

import heapq
import itertools
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from typing import Callable, Optional

AGENT_SOURCE = "agent"
# 코치(LLM) 답이 발화 큐에서 이 초 이상 기다렸다 말하면 이유를 로그로 남긴다(두 번째 실게임 시험 2026-12-14: LLM 은
# 21:34:46 에 끝났는데 답은 21:34:57 에 들렸다 — 비용 장부 시각과 세션 로그 비교).
SPEAK_WAIT_LOG_S = 1.5
# 문장 하나를 말하는 데 이보다 오래 걸리면 로그(say 가 멈춘 것 — [Hypothesis] 블루투스 헤드셋이 마이크를 열 때 바뀌는 등).
SAY_SLOW_LOG_S = 15.0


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


class SaySink:
    """macOS 내장 ``say`` 명령 음성 싱크(의존성 없음). 콘솔에도 같은 문장을 찍는다.

    한 번에 한 문장: ``say`` 하위 프로세스를 띄우고 끝날 때까지 기다린다(발화 큐 워커 스레드에서
    호출되므로 메인 루프는 막히지 않는다). ``stop()`` 은 진행 중인 프로세스를 끝내 priority 0 끼어들기를
    지원한다. 목소리가 설치돼 있지 않아 ``say`` 가 실패하면 한 번 기본 목소리로 다시 말하고 이후 목소리
    지정을 끈다. ``say`` 실행 자체가 안 되면 콘솔만 쓴다.

    Parameters
    ----------
    voice : ``say -v`` 목소리 이름(예 "Yuna" = 한국어 여성). None/"" 이면 시스템 기본 목소리.
    rate : ``say -r`` 분당 단어 수(None 이면 기본, 보통 175~200).
    popen : 테스트 주입용 ``subprocess.Popen`` 대체.
    """

    name = "say"

    def __init__(self, voice: Optional[str] = "Yuna", rate: Optional[int] = None,
                 console: Optional[ConsoleSink] = None, popen: Optional[Callable] = None):
        self.voice = voice or None
        self.rate = rate
        self.console = console or ConsoleSink()
        self._popen = popen or subprocess.Popen
        self._proc = None
        self._lock = threading.Lock()
        self._stopped = False
        self._broken = False

    @staticmethod
    def available(which: Optional[Callable[[str], Optional[str]]] = None) -> tuple[bool, str]:
        """macOS 이고 ``say`` 가 PATH 에 있으면 (True, 경로). which 는 테스트 주입용(기본 shutil.which)."""
        which = which or shutil.which
        if sys.platform != "darwin":
            return False, f"say 는 macOS 전용(platform={sys.platform})"
        path = which("say")
        return (True, path) if path else (False, "say 명령 없음")

    @staticmethod
    def voices(run: Optional[Callable] = None) -> list[tuple[str, str]]:
        """설치된 목소리 [(이름, 로캘)] — ``say -v '?'`` 출력 파싱. 실패하면 []. run 은 테스트 주입용."""
        run = run or subprocess.run
        try:
            out = run(["say", "-v", "?"], capture_output=True, text=True, timeout=5).stdout or ""
        except Exception:
            return []
        return parse_say_voices(out)

    def command(self, text: str, voice: Optional[str] = "__self__") -> list[str]:
        """``say`` 인자 리스트. 문장이 '-' 로 시작하면 옵션으로 읽히지 않게 앞에 공백을 붙인다."""
        v = self.voice if voice == "__self__" else voice
        cmd = ["say"]
        if v:
            cmd += ["-v", v]
        if self.rate:
            cmd += ["-r", str(int(self.rate))]
        cmd.append(" " + text if text.startswith("-") else text)
        return cmd

    def _run(self, cmd: list[str]) -> Optional[int]:
        """프로세스를 띄우고 끝날 때까지 기다린다. stop() 으로 끊겼으면 None."""
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()     # 혹시 남은 이전 발화(정상 경로에선 없음)
            self._stopped = False
            self._proc = self._popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc = self._proc
        rc = proc.wait()
        with self._lock:
            stopped = self._stopped
            if self._proc is proc:
                self._proc = None
        return None if stopped else rc

    def say(self, text: str, alert=None) -> None:
        """콘솔에 찍고 ``say`` 로 읽는다(블로킹 — 발화 큐 워커에서 호출)."""
        self.console.say(text, alert)
        if self._broken:
            return
        try:
            rc = self._run(self.command(text))
            if rc not in (None, 0) and self.voice:
                self.console.say(f"(목소리 '{self.voice}' 로 말하기 실패 → 기본 목소리 사용. "
                                 "`say -v '?' | grep ko` 로 한국어 목소리를 확인하세요)")
                self.voice = None
                self._run(self.command(text))
        except Exception as e:
            self._broken = True
            self.console.say(f"(say 실행 실패 → 콘솔만 사용: {type(e).__name__})")

    def stop(self) -> None:
        """진행 중인 발화를 끊는다(say 프로세스 종료)."""
        with self._lock:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                self._stopped = True
                try:
                    proc.terminate()
                except Exception:
                    pass


_SAY_VOICE_RE = re.compile(r"^(?P<name>.+?)\s+(?P<loc>[a-z]{2,3}_[A-Za-z0-9]{2,4})\s+#")


def parse_say_voices(text: str) -> list[tuple[str, str]]:
    """``say -v '?'`` 출력 → [(이름, 로캘)]. 예: "Yuna  ko_KR  # 안녕하세요…" → ("Yuna", "ko_KR")."""
    out = []
    for line in text.splitlines():
        m = _SAY_VOICE_RE.match(line.strip())
        if m:
            out.append((m.group("name").strip(), m.group("loc")))
    return out


# 목록을 못 읽었을 때 쓰는 이름(예전 기본값). 목록이 있으면 아래 등급으로 자동 선택한다.
DEFAULT_SAY_VOICE = "Yuna"
# 자동 선택에서 빼는 macOS 장난감 목소리(여러 언어 공용, 이름 첫 단어로 본다). 직접 적으면 그대로 쓴다.
NOVELTY_SAY_VOICES = frozenset({"eddy", "flo", "grandma", "grandpa", "reed", "rocko", "sandy", "shelley"})
_PREMIUM_MARKS = ("(premium)", "(프리미엄)")
_ENHANCED_MARKS = ("(enhanced)", "(향상됨)")
# 압축(기본) 목소리뿐일 때 자기 점검에 붙이는 안내. [Hypothesis] 메뉴 이름은 macOS 버전에 따라 조금 다를 수 있다.
SAY_VOICE_HINT = ("더 자연스러운 한국어 목소리: 시스템 설정 → 손쉬운 사용 → 읽기 및 말하기 → 시스템 음성 → 음성 관리에서 "
                  "'Yuna (프리미엄)' 같은 프리미엄·향상된 목소리를 내려받으세요")


def say_voice_rank(name: str) -> Optional[int]:
    """한국어 ``say`` 목소리 자동 선택 등급(작을수록 좋음): 0 Premium · 1 Enhanced(향상됨) · 2 Yuna(압축) · 3 그 밖.

    장난감 목소리(``NOVELTY_SAY_VOICES``: "Eddy (한국어(한국))" 등)는 None — 자동으로 고르지 않는다(2026-12-14 사용자 결정).
    """
    low = (name or "").strip().lower()
    if not low or low.split()[0] in NOVELTY_SAY_VOICES:
        return None
    if any(m in low for m in _PREMIUM_MARKS):
        return 0
    if any(m in low for m in _ENHANCED_MARKS):
        return 1
    return 2 if low.split(" (")[0] == "yuna" else 3


def pick_say_voice(wanted: Optional[str], voices: list[tuple[str, str]]) -> tuple[Optional[str], str]:
    """``say`` 목소리 고르기 → (목소리 이름 또는 None = 시스템 기본, 자기 점검용 설명).

    · ``wanted``(설정 ``voice.tts_voice``)가 설치돼 있으면 그 이름 그대로(대소문자 무시, 공백·괄호 포함 "Jian (Premium)").
    · 없거나 null 이면 설치된 한국어(ko_*) 목소리 중 ``say_voice_rank`` 가 가장 좋은 것, 같은 등급은 이름순(결정적).
      장난감 목소리는 고르지 않는다. 고른 것이 압축 목소리(Yuna 등)뿐이거나 하나도 없으면 설명에 내려받기 안내를 붙인다.
    · 목록을 못 얻었으면(빈 리스트) ``wanted`` 또는 ``DEFAULT_SAY_VOICE`` 를 그대로 쓴다(실패 시 SaySink 가 기본 목소리로 내려감).
    """
    if not voices:
        w = wanted or DEFAULT_SAY_VOICE
        return w, f"{w}(목록 확인 불가)"
    names = {n.lower(): n for n, _ in voices}
    if wanted and wanted.strip().lower() in names:
        n = names[wanted.strip().lower()]
        return n, n
    ranked = sorted((r, n) for n, loc in voices
                    if loc.lower().startswith("ko") and (r := say_voice_rank(n)) is not None)
    if not ranked:
        return None, f"한국어 목소리 없음 → 기본 목소리. {SAY_VOICE_HINT}"
    rank, best = ranked[0]
    why = f"{best}({wanted} 없음)" if wanted else best
    return best, (f"{why} — {SAY_VOICE_HINT}" if rank >= 2 else why)


def default_tts_engine(platform: Optional[str] = None) -> str:
    """tts_engine "auto" 의 실제 엔진: macOS → "say", 그 외 → "pyttsx3"(기존 동작)."""
    return "say" if (platform or sys.platform) == "darwin" else "pyttsx3"


def make_sink(text_only: bool = False, tts_cfg: dict | None = None,
              print_fn: Callable[[str], None] | None = None):
    """설정에 맞는 싱크를 만든다.

    tts_cfg 키: enabled(bool), engine("auto"|"say"|"pyttsx3"|"console"), voice(say 목소리 이름 /
    pyttsx3 부분 일치 힌트), rate(말 속도), voice_hint(pyttsx3 전용, 기본 "ko").
    "auto" 는 macOS 에서 say, Windows(그 외)에서 pyttsx3.

    Returns
    -------
    (sink, reason) — reason 은 자기 점검 출력용 한 줄("TTS(pyttsx3)" / "TTS(say -v Yuna)" / "콘솔: --text-only" …).
    """
    console = ConsoleSink(print_fn)
    if text_only:
        return console, "콘솔(--text-only)"
    tts_cfg = tts_cfg or {}
    if not tts_cfg.get("enabled", True):
        return console, "콘솔(설정 io.tts.enabled=false)"
    engine = str(tts_cfg.get("engine") or "auto").lower()
    if engine == "console":
        return console, "콘솔(설정 voice.tts_engine=console)"
    if engine == "auto":
        engine = default_tts_engine()
    if engine == "say":
        ok, why = SaySink.available()
        if not ok:
            return console, f"콘솔({why})"
        voice, vwhy = pick_say_voice(tts_cfg.get("voice") or None, SaySink.voices())   # null → 자동(Premium 우선)
        return SaySink(voice=voice, rate=tts_cfg.get("rate"), console=console), f"TTS(say, 목소리 {vwhy})"
    if engine != "pyttsx3":
        return console, f"콘솔(알 수 없는 voice.tts_engine={engine!r})"
    ok, why = TTSSink.available()
    if not ok:
        return console, f"콘솔({why})"
    return TTSSink(rate=tts_cfg.get("rate", 190), voice_hint=tts_cfg.get("voice_hint") or tts_cfg.get("voice") or "ko",
                   console=console), "TTS(pyttsx3)"


# ─────────────────────────────── 발화 큐 ───────────────────────────────
class SpeechQueue:
    """Alert 우선순위·TTL·중복 억제·교전 억제를 지키는 발화 큐(모듈 docstring 참조).

    Parameters
    ----------
    sink : ``say(text, alert)`` / ``stop()`` 를 가진 출력 싱크.
    now_fn : 현재 **게임 시간**(초)을 돌려주는 함수. TTL 판정에 쓴다.
    max_pending : 대기 항목 상한. 넘치면 가장 덜 중요한(우선순위 큰·오래된) 항목을 버린다.
    log : 진단 로그 함수(선택). 코치(LLM) 답이 ``SPEAK_WAIT_LOG_S`` 초 넘게 기다렸다 말하면 기다린 이유(교전 억제·앞 발화)를,
        TTL 로 버리면 그 사실을, 문장 하나가 ``SAY_SLOW_LOG_S`` 초 넘게 걸리면 그것을 남긴다. None 이면 아무것도 안 남긴다.
    clock : 기다린 시간 재기용 벽시계(기본 ``time.monotonic``; 테스트 주입용). TTL 은 계속 게임 시간(now_fn)이다.
    """

    def __init__(self, sink, now_fn: Callable[[], float] = lambda: 0.0, *, max_pending: int = 32,
                 log: Optional[Callable[[str], None]] = None, clock: Optional[Callable[[], float]] = None):
        self.sink = sink
        self.now_fn = now_fn
        self.max_pending = max_pending
        self.log = log
        self._clock = clock or time.monotonic
        self._fight_total = 0.0          # 지금까지 교전 억제가 켜져 있던 벽시계 초(누적)
        self._fight_since: Optional[float] = None
        self._speak_total = 0.0          # 지금까지 말하는 데 쓴 벽시계 초(누적)
        self._waits: dict = {}           # id(코치 답 Alert) → (넣은 시각, 그때 교전 누적, 그때 발화 누적)
        self._thru_fight: set = set()    # 교전 억제를 통과하는 항목의 순번(push(through_fight=True))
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
            v = bool(value)
            if v and self._fight_since is None:
                self._fight_since = self._clock()
            elif not v and self._fight_since is not None:
                self._fight_total += self._clock() - self._fight_since
                self._fight_since = None
            self._in_fight = v
            self._cv.notify_all()

    def _fight_secs(self) -> float:
        """교전 억제가 켜져 있던 누적 벽시계 초(지금 켜져 있으면 지금까지 포함)."""
        since = self._fight_since
        return self._fight_total + (self._clock() - since if since is not None else 0.0)

    def _log(self, msg: str) -> None:
        """진단 로그(없거나 실패해도 큐는 계속)."""
        if self.log is None:
            return
        try:
            self.log(msg)
        except Exception:
            pass

    def pending(self) -> int:
        """대기 중 항목 수."""
        with self._cv:
            return len(self._heap)

    def _drop(self, reason: str, alert) -> None:
        self.dropped.append((reason, alert))
        del self.dropped[:-200]
        w = self._waits.pop(id(alert), None)
        if w is not None and reason == "ttl":
            self._log(f"코치 답변을 말할 때를 놓쳐 버림(TTL {alert.ttl:g}초, 기다린 {self._clock() - w[0]:.1f}초 중 "
                      f"교전 억제 {self._fight_secs() - w[1]:.1f}초): {alert.text[:30]}")

    # ── 넣기 ──
    def push(self, alert, *, through_fight: bool = False) -> bool:
        """알림 하나를 넣는다. 받아들였으면 True(중복이면 False).

        에이전트 출처는 priority 를 1 이상으로 올린다(LLM 은 0 을 낼 수 없다, DESIGN §2).
        through_fight : 교전 억제를 받지 않고 바로 말한다(우선순위는 그대로 — 0 처럼 끼어들지는 않는다). 사용자가 **말로 물은
            질문의 답**에만 쓴다(2026-12-14 사용자 결정). 자동 브리핑·규칙 알림은 예전 교전 규칙 그대로.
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
            seq = next(self._seq)
            heapq.heappush(self._heap, (alert.priority, seq, alert))
            if through_fight:
                self._thru_fight.add(seq)
            if getattr(alert, "source", "") == AGENT_SOURCE:
                self._waits[id(alert)] = (self._clock(), self._fight_secs(), self._speak_total)
            if len(self._heap) > self.max_pending:
                # 가장 덜 중요한 항목(우선순위 큰 것 중 가장 늦게 온 것)을 버린다
                worst = max(self._heap, key=lambda e: (e[0], e[1]))
                self._heap.remove(worst)
                heapq.heapify(self._heap)
                self._thru_fight.discard(worst[1])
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
                self._thru_fight.discard(seq)
                self._drop("ttl", a)
                continue
            if self._in_fight and pri > 0 and seq not in self._thru_fight:
                keep.append((pri, seq, a))
                continue
            self._thru_fight.discard(seq)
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
        t0 = self._clock()
        w = self._waits.pop(id(a), None)
        if w is not None and t0 - w[0] >= SPEAK_WAIT_LOG_S:
            wait, fight, busy = t0 - w[0], self._fight_secs() - w[1], self._speak_total - w[2]
            self._log(f"코치 답변이 {wait:.1f}초 기다린 뒤 말함(교전 억제 {fight:.1f}초 · 앞 발화 {busy:.1f}초 · "
                      f"그 밖 {max(0.0, wait - fight - busy):.1f}초)")
        self._speaking = a
        try:
            self.sink.say(a.text, a)
        except Exception as e:  # 싱크 오류가 큐를 죽이지 않게
            print(f"[speech] sink error: {type(e).__name__}: {e}", file=sys.stderr)
        finally:
            self._speaking = None
            took = self._clock() - t0
            self._speak_total += took
            if took > SAY_SLOW_LOG_S:
                self._log(f"문장 하나를 말하는 데 {took:.1f}초 걸림(출력 장치 확인): {a.text[:30]}")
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

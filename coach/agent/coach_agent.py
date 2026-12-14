"""CoachAgent — Claude Messages API 수동 도구 루프 + 스트리밍 문장 출력 (DESIGN §6).

왜 수동 루프인가: 도구가 로컬 게임 상태를 읽고, 규칙 변경은 사람 승인이 필요하다(도구 러너가 아닌
수동 루프 권장 경우). Managed Agents 가 아닌 로컬 Messages API 를 쓴다(실시간·로컬 상태).

요청 형태(``_request_params``):
  · ``tools`` = ``tools.api_tools(strict=True)`` (이름순 고정) → ``system`` = 고정 프롬프트 블록 1개에
    ``cache_control`` → 도구+시스템 접두부가 캐시된다. 시스템 프롬프트에 시각을 넣지 않는다.
  · ``messages`` = 최근 ``history_turns`` 턴(사용자 요청 텍스트 + 최종 답 텍스트만, 사고 블록·도구 블록은
    재생하지 않는 "단순 압축" 형태 → 앞에서 잘라내도 사고 블록 바인딩 문제 없음) + 이번 사용자 턴
    ``[<game_state>요약 JSON</game_state>, <request>…</request>]`` (캐시 접두부 뒤).
  · ``output_config={"effort": "low"}`` 기본(설정). thinking 은 claude-opus-5-5 에서 끌 수 없으므로 보내지 않는다.
  · ``tool_choice`` = auto(강제 any/tool 은 이 모델에서 400). 마지막 허용 반복에서는 ``none`` 으로
    텍스트 답을 받는다(도구 루프 상한).
  · 서버측 폴백(설정 ``agent.fallbacks``, 기본 켬): ``client.beta.messages.stream(betas=[
    "server-side-fallback-2026-07-01"], fallbacks="default", …)``. 폴백이 거부(400)되면 끄고 한 번 재시도.

출력: 스트림의 텍스트 델타를 ``SentenceSplitter`` 로 문장 단위로 끊어 첫 문장부터 ``output(sentence, trigger)``
로 보낸다(앱이 Alert 로 감싸 발화 큐에 넣는다 — 교전 중 억제는 발화 큐가 한다).

stop_reason 처리: ``refusal``(도구 실행 안 함, 대체 문장) · ``pause_turn``(그대로 이어서 재요청) ·
``tool_use``(로컬 실행 후 결과 반환) · ``max_tokens``(도구 입력이 잘렸을 수 있으니 실행 안 함) · ``end_turn``.

테스트는 ``FakeClient`` 로 네트워크 없이 돈다(``tests/coach/test_agent_loop.py``).
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from coach.agent import prompts, tools as _tools
from coach.agent import summary as _summary

FALLBACK_BETA = "server-side-fallback-2026-07-01"
PI_AUTH_PATH = "~/.pi/agent/auth.json"
CREDENTIAL_MODES = ("auto", "env", "pi")
CAP_REASON = "비용 상한 도달"

DEFAULTS = {
    "enabled": True,
    "model": "claude-opus-5-5",
    "effort": "low",
    "max_tokens": 400,
    "max_tool_loops": 3,          # 한 턴의 API 호출(반복) 상한
    "history_turns": 6,
    "calls_per_game": 40,         # 게임당 API 호출 예산(반복 단위)
    "auto_budget_frac": 0.75,     # 자동 브리핑은 예산의 이 비율까지만 쓴다(나머지는 사용자 질문용)
    "min_auto_interval": 60.0,    # 자동 브리핑 사이 최소 게임 시간(초)
    "fallbacks": True,
    "strict_tools": True,
    "timeout": 20.0,
    "max_retries": 1,
    "summary_tokens": 600,
    "objective_lead": 300.0,      # 오브젝트 몇 초 전 계획 브리핑
    "briefings": {"death": True, "objective": True, "shop": True},
    "rate_limit_cooldown": 30.0,  # 벽시계 초
    # 음성 질문 빠른 길(두 번째 실게임 시험 2026-12-14: "여보세요?" 답이 약 14초 뒤). 요청 하나의 타임아웃(재시도 없음)과
    # 턴 전체 마감(벽시계 초 — SSE 핑만 오며 늘어지는 스트림은 요청 타임아웃에 안 걸린다).
    "voice_timeout": 8.0,
    "voice_deadline": 15.0,
    # 클라이언트를 직접 만들 때의 자격 증명(auto|env|pi, 스펙 §6.6). 기본 "env" = 예전 동작(환경/프로필만).
    # 앱 설정(default.yaml)의 agent.credentials 가 이 값을 덮는다.
    "credentials": "env",
    "pi_auth_path": PI_AUTH_PATH,
}

_REFUSAL_LINE = "그 요청에는 답하기 어려워요."
_ERROR_LINE = "지금은 코치 답변을 가져오지 못했어요."
_CAP_LINE = "LLM 비용 상한 {cap}달러에 도달해 코치 답변을 끕니다."

# 사용자가 직접 한 질문의 트리거 종류("user" = 콘솔·/ask, "voice" = 받아쓴 음성 질문). 나머지는 자동 브리핑.
USER_KINDS = ("user", "voice")
# [Hypothesis] 음성 질문 중 도구가 필요한 것(상태 요약에 없는 계산·규칙 의논). 이 말이 없으면 도구 없이 한 번에 답한다
# — 상태 요약(<game_state>)에 타이머·추적 중인 적 주문·추천 1~3위·킬각 요약이 이미 있다. 실게임 질문으로 보정 전.
VOICE_TOOL_WORDS = ("규칙", "알림", "킬각", "잡을", "잡아", "잡나", "이길", "이겨", "싸워", "싸울", "들어가", "올인",
                    "딜 계산", "콤보", "몇 대", "승인")


def voice_needs_tools(text: str) -> bool:
    """음성 질문이 도구 루프가 필요한가(``VOICE_TOOL_WORDS`` 포함, 띄어쓰기 무시). [Hypothesis] 휴리스틱."""
    c = re.sub(r"\s+", "", str(text or ""))
    return any(w.replace(" ", "") in c for w in VOICE_TOOL_WORDS)


def _thinking_off_ok(model: str, effort: Optional[str] = None) -> bool:
    """``thinking: {type: disabled}`` 를 보내도 되는가. Claude Haiku 5.5 는 effort low·medium·high(또는 생략 = medium)
    에서만 받는다(xhigh·max 는 400). Opus 5.5·Sonnet 5.5 는 400 이라 보내지 않는다(그 모델은 effort low 만으로 짧게)."""
    eff = str(effort or "medium").strip().lower()
    return "haiku" in str(model or "").lower() and eff in ("low", "medium", "high")


# 음성 질문 턴에 덧붙이는 한 줄(캐시 접두부 뒤, 대화 기록에는 넣지 않는다). 답 길이는 교전 여부로 고른다:
# 교전 중(``hub.flags["fight"]``, app.py 가 폴링마다 갱신)이면 한 문장, 아니면 2~3문장(``_user_content``).
VOICE_HINT = "(음성 질문입니다. 2~3문장으로 답하세요.)"
VOICE_HINT_FIGHT = "(음성 질문입니다. 교전 중이니 한 문장으로 짧게 답하세요.)"


class _VoiceDeadline(Exception):
    """음성 턴이 마감(``voice_deadline``)을 넘김."""


# ─────────────────────────────── 문장 분할 ───────────────────────────────
class SentenceSplitter:
    """스트리밍 텍스트 → 완결 문장. 첫 문장을 최대한 빨리 내보내 TTS 지연을 줄인다.

    문장 끝 판정: 종결 부호(.!?。…) **뒤에 공백/줄바꿈**이 올 때(소수점 "1.5" 를 자르지 않게), 또는 줄바꿈.
    마크다운 기호(*, #, `)는 음성에 맞지 않아 지운다.
    """

    _END = re.compile(r"[.!?。…]+(?=\s)|\n+")

    def __init__(self):
        self._buf = ""

    def feed(self, text: str) -> list:
        """델타를 넣고 완결된 문장 리스트를 돌려준다."""
        self._buf += text
        out = []
        while True:
            m = self._END.search(self._buf)
            if not m:
                break
            sent = self._buf[:m.end()]
            self._buf = self._buf[m.end():]
            s = self._clean(sent)
            if s:
                out.append(s)
        return out

    def flush(self) -> list:
        """남은 버퍼를 문장으로 내보낸다."""
        s = self._clean(self._buf)
        self._buf = ""
        return [s] if s else []

    @staticmethod
    def _clean(s: str) -> str:
        s = re.sub(r"[*#`>_]+", "", s)
        return " ".join(s.split()).strip()


# ─────────────────────────────── 트리거·결과 ───────────────────────────────
@dataclass(frozen=True)
class Trigger:
    """에이전트 호출 사유.

    kind: "user"(콘솔·/ask 질문) | "voice"(받아쓴 음성 질문 — 빠른 길) | "death"(부활 대기) | "shop"(상점·귀환)
        | "objective"(오브젝트 5분 전).
    text: 사용자 질문 또는 브리핑 요청 문장.
    game_time: 생성 시각(게임 초).
    created: 만든 시각(``time.monotonic``, 비교 안 함) — 응답 시간 로그의 '대기' 계산용.
    """

    kind: str
    text: str
    game_time: float = 0.0
    created: float = field(default_factory=time.monotonic, compare=False)

    @property
    def auto(self) -> bool:
        """앱이 자동으로 만든 브리핑이면 True(사용자 질문 ``USER_KINDS`` 가 아니면)."""
        return self.kind not in USER_KINDS


@dataclass
class TurnResult:
    """한 턴의 결과(테스트·로그용)."""

    text: str = ""
    sentences: list = field(default_factory=list)
    stop_reason: Optional[str] = None
    iterations: int = 0
    tool_calls: list = field(default_factory=list)
    error: Optional[str] = None
    refused: bool = False
    fallback_used: bool = False
    first_at: Optional[float] = None      # 첫 문장을 출력 콜백에 넘긴 시각(time.monotonic) — 응답 시간 로그용


# ─────────────────────────────── 클라이언트 ───────────────────────────────
def make_client(timeout: float = 20.0, max_retries: int = 1, credentials: str = "auto",
                pi_auth_path: str = PI_AUTH_PATH):
    """Claude 클라이언트를 만든다. 자격 증명이 없으면 None.

    credentials:
      · ``"env"`` — 무인자 ``anthropic.Anthropic()``(ANTHROPIC_API_KEY/ANTHROPIC_AUTH_TOKEN 또는 ``ant auth login``
        프로필). 예전 ``make_client`` 동작 그대로.
      · ``"pi"`` — pi 에이전트 인증 파일(``pi_auth_path``)의 ``anthropic.key``(type api_key)를
        ``anthropic.Anthropic(api_key=...)`` 에 넘긴다. 키는 메모리에서만 쓴다 — 출력·로그·사유 문자열에 넣지 않는다.
      · ``"auto"`` — env 를 먼저 보고, 없으면 pi.

    Returns
    -------
    (client | None, reason) — reason 은 사람이 읽는 한국어 사유(키 문자열은 절대 포함하지 않음).
    """
    try:
        import anthropic
    except Exception as e:
        return None, f"anthropic 패키지 없음({type(e).__name__}) — `pip install anthropic`"
    mode = str(credentials or "auto").strip().lower()
    if mode not in CREDENTIAL_MODES:
        # 값을 되풀이하지 않는다(키를 설정 칸에 잘못 넣었을 수 있음)
        return None, "agent.credentials 값이 auto|env|pi 중 하나가 아님"
    client, why = None, ""
    if mode in ("auto", "env"):
        client, why = _env_client(anthropic)
    if client is None and mode in ("auto", "pi"):
        client, pi_why = _pi_client(anthropic, pi_auth_path)
        why = pi_why if (client is not None or mode == "pi") else f"{why}; {pi_why}"
    if client is None:
        return None, why
    try:
        client = client.with_options(timeout=timeout, max_retries=max_retries)
    except Exception:
        pass
    return client, why


def _env_client(anthropic):
    """환경 변수·``ant auth login`` 프로필로 만든 클라이언트. ``(client | None, reason)``."""
    try:
        client = anthropic.Anthropic()
    except Exception as e:
        return None, f"클라이언트 생성 실패({type(e).__name__}: {e})"
    has_creds = bool(getattr(client, "api_key", None) or getattr(client, "auth_token", None)
                     or getattr(client, "credentials", None) is not None)
    if not has_creds:
        return None, "자격 증명 없음 — `ant auth login` 또는 ANTHROPIC_API_KEY 설정"
    return client, "Claude API 자격 증명 확인"


def _read_pi_key(path) -> tuple[Optional[str], str]:
    """pi 인증 파일에서 Anthropic API 키를 읽는다. ``(key | None, reason)``.

    파일 형식: ``{"anthropic": {"type": "api_key", "key": "..."}, ...}``(다른 제공자 항목은 무시).
    오류 사유에는 예외 형식 이름만 넣는다(파싱 오류 메시지·파일 내용에 키가 섞일 수 있음).
    """
    p = Path(os.path.expanduser(str(path)))
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"pi 자격 증명 파일 없음({path})"
    except Exception as e:
        return None, f"pi 자격 증명 파일을 읽지 못함({type(e).__name__})"
    entry = data.get("anthropic") if isinstance(data, dict) else None
    if not isinstance(entry, dict):
        return None, "pi 자격 증명에 anthropic 항목 없음"
    if entry.get("type", "api_key") != "api_key":
        return None, "pi 의 anthropic 자격 증명이 API 키(type api_key)가 아님"
    key = entry.get("key")
    if not isinstance(key, str) or not key.strip():
        return None, "pi 의 anthropic.key 가 비어 있음"
    return key.strip(), "ok"


def _pi_client(anthropic, path):
    """pi 키로 만든 클라이언트. ``(client | None, reason)`` — 키는 클라이언트 객체 안에만 남는다."""
    key, why = _read_pi_key(path)
    if key is None:
        return None, why
    try:
        client = anthropic.Anthropic(api_key=key)   # 명시 인자 → SDK 는 환경 자격 증명을 보지 않는다
    except Exception as e:
        return None, f"pi 키로 클라이언트 생성 실패({type(e).__name__})"
    return client, f"pi 자격 증명 사용({path})"


def _error_classes():
    """anthropic 예외 클래스 묶음(패키지가 없으면 매칭되지 않는 더미)."""
    try:
        import anthropic as a
        return a
    except Exception:
        class _Dummy(Exception):
            pass

        class _NS:
            AuthenticationError = PermissionDeniedError = NotFoundError = BadRequestError = _Dummy
            RateLimitError = APIConnectionError = APITimeoutError = APIStatusError = APIError = _Dummy
        return _NS


def _btype(b) -> str:
    """콘텐츠 블록 type(객체/딕트 모두)."""
    return b.get("type") if isinstance(b, dict) else getattr(b, "type", "")


def _battr(b, name, default=None):
    """콘텐츠 블록 필드(객체/딕트 모두)."""
    return b.get(name, default) if isinstance(b, dict) else getattr(b, name, default)


def echo_content(content: list) -> list:
    """다음 요청에 되돌려 보낼 assistant 콘텐츠.

    폴백 경계(``fallback`` 블록)가 있으면 **마지막 fallback 블록 앞**의 thinking/redacted_thinking/tool_use
    블록을 뺀다(폴백 모델이 이어받은 턴의 규약). fallback 블록 자체는 제자리에 둔다.
    """
    content = list(content or [])
    last_fb = max((i for i, b in enumerate(content) if _btype(b) == "fallback"), default=-1)
    if last_fb < 0:
        return content
    drop = {"thinking", "redacted_thinking", "tool_use"}
    return [b for i, b in enumerate(content) if not (i < last_fb and _btype(b) in drop)]


# ─────────────────────────────── 에이전트 ───────────────────────────────
class CoachAgent:
    """이벤트 기반 LLM 코치.

    Parameters
    ----------
    hub : ``tools.CoachHub`` (상태 요약·도구 실행 대상).
    output : ``(sentence, trigger) -> None`` — 문장 단위 출력 콜백(앱: Alert 로 감싸 발화 큐에).
    client : 이미 만든 클라이언트(테스트: FakeClient). None 이면 ``make_client`` 로 만든다.
    config : ``DEFAULTS`` 위에 덮을 dict(앱은 ``config.get("agent")`` 를 넘긴다).
    log : 진단 메시지 출력 함수(기본 stderr).
    ledger : ``usage_ledger.UsageLedger``(선택). 있으면 응답마다 ``ledger.add(response.model, response.usage)`` 로
        비용을 쌓고, 상한(``over_cap``)이면 에이전트를 끈다(``disabled_reason = "비용 상한 도달"``).
        시작할 때 이미 상한이면 처음부터 꺼진다. None 이면 비용을 세지 않는다(예전 동작).
    timing_log : 턴마다 응답 시간 한 줄(``응답 시간(음성): 대기 · 첫 문장 · 끝 · 호출 · 도구``)을 받을 함수(선택).
        None 이면 남기지 않는다(예전 동작). 앱은 세션 로그(``[agent]``)로 보낸다.
    """

    def __init__(self, hub, output: Callable[[str, Trigger], None], *, client=None,
                 config: Optional[dict] = None, log: Optional[Callable[[str], None]] = None,
                 ledger=None, timing_log: Optional[Callable[[str], None]] = None):
        cfg = dict(DEFAULTS)
        for k, v in (config or {}).items():
            if k == "briefings" and isinstance(v, dict):
                cfg["briefings"] = {**DEFAULTS["briefings"], **v}
            elif v is not None:
                cfg[k] = v
        self.cfg = cfg
        self.hub = hub
        self.output = output
        self.log = log or (lambda m: print(f"[agent] {m}", file=sys.stderr, flush=True))
        self.timing_log = timing_log
        self.history: list = []            # [(request_text, answer_text)]
        self.calls_used = 0
        self.disabled_reason: Optional[str] = None
        self._fallbacks = bool(cfg["fallbacks"])
        self._rate_limited_until = 0.0
        self._last_auto_t = -1e9
        self._prev_dead = False
        self._prev_timer_vars: dict = {}
        self._last_game_time = -1.0
        self._turn_ids = itertools.count(1)
        self._q: "queue.PriorityQueue" = queue.PriorityQueue(maxsize=4)
        # 음성 질문 전용 줄(별도 워커) — 자동 브리핑·콘솔 질문이 API 를 기다리는 동안에도 바로 답한다
        self._voice_q: "queue.PriorityQueue" = queue.PriorityQueue(maxsize=2)
        self._seq = itertools.count()
        self._thread: Optional[threading.Thread] = None
        self._voice_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.RLock()         # 두 워커가 함께 쓰는 예산·대화 기록·busy 카운터
        self._busy_n = 0
        self.ledger = ledger
        self._cap_notice_due = False
        self._ledger_err_seen: Optional[str] = None
        if ledger is not None:
            self._report_ledger_error()      # 시작 때 장부를 못 읽었거나 깨져서 0 에서 시작했으면 알린다
        if not cfg["enabled"]:
            self.client = None
            self.disabled_reason = "설정 agent.enabled=false"
        elif client is not None:
            self.client = client
        else:
            self.client, why = make_client(float(cfg["timeout"]), int(cfg["max_retries"]),
                                           credentials=cfg["credentials"], pi_auth_path=cfg["pi_auth_path"])
            if self.client is None:
                self.disabled_reason = why
        if self.disabled_reason is None and ledger is not None and ledger.over_cap:
            self.disabled_reason = CAP_REASON

    # ── 상태 ──
    @property
    def enabled(self) -> bool:
        """에이전트 사용 가능 여부."""
        return self.client is not None and self.disabled_reason is None

    @property
    def busy(self) -> bool:
        """지금 처리 중인 턴이 있는가(일반 줄·음성 줄 어느 쪽이든)."""
        return self._busy_n > 0

    def idle(self) -> bool:
        """처리 중인 턴도, 대기 중인 트리거도 없다(앱 종료 때 남은 답을 기다리는 데 쓴다)."""
        return not self.busy and self._q.empty() and self._voice_q.empty()

    def budget_left(self) -> int:
        """이번 게임에 남은 API 호출 수."""
        return max(0, int(self.cfg["calls_per_game"]) - self.calls_used)

    def reset_game(self) -> None:
        """새 게임: 예산·대화·트리거 상태 초기화."""
        self.history.clear()
        self.calls_used = 0
        self._last_auto_t = -1e9
        self._prev_dead = False
        self._prev_timer_vars = {}

    # ── 트리거 ──
    def submit(self, trigger: Trigger) -> tuple[bool, str]:
        """트리거를 큐에 넣는다. ``(accepted, reason)``.

        거절 사유: 비활성, 예산 소진, 자동 브리핑 예산 비율 초과, 자동 브리핑 간격, 큐 가득.
        사용자 질문은 자동 브리핑보다 먼저 처리된다(우선순위 큐). 음성 질문("voice")은 자기 줄(``_voice_q``, 별도 워커)로
        간다 — 다른 턴이 API 를 기다리는 동안에도 줄 서지 않는다.
        """
        if not self.enabled:
            return False, f"에이전트 꺼짐: {self.disabled_reason}"
        if self.budget_left() <= 0:
            return False, "이번 게임 LLM 호출 예산 소진"
        if time.monotonic() < self._rate_limited_until:
            return False, "요청 한도 초과로 잠시 쉬는 중"
        if trigger.auto:
            if self.calls_used >= self.cfg["calls_per_game"] * self.cfg["auto_budget_frac"]:
                return False, "자동 브리핑 예산 소진(남은 예산은 질문용)"
            # 사망 브리핑은 간격 제한을 받지 않는다: 부활 대기는 플레이어가 말을 들을 수 있는 가장 좋은
            # 시간이고, 직전 오브젝트 브리핑 때문에 버려지면 안 된다(통합 리플레이에서 발견, 2026-12-13).
            if trigger.kind != "death" and \
                    trigger.game_time - self._last_auto_t < float(self.cfg["min_auto_interval"]):
                return False, "자동 브리핑 간격 미달"
            if not self.cfg["briefings"].get(trigger.kind, True):
                return False, f"브리핑 {trigger.kind} 꺼짐"
        pri = 1 if trigger.auto else 0
        q = self._voice_q if trigger.kind == "voice" else self._q
        try:
            q.put_nowait((pri, next(self._seq), trigger))
        except queue.Full:
            return False, "에이전트 대기열 가득"
        if trigger.auto:
            self._last_auto_t = trigger.game_time
        return True, "ok"

    def ask(self, text: str) -> tuple[bool, str]:
        """사용자 질문 제출(편의)."""
        return self.submit(Trigger("user", text.strip(), self.hub.game_time()))

    def ask_voice(self, text: str) -> tuple[bool, str]:
        """받아쓴 음성 질문 제출 — 빠른 길(자기 줄, 대화면 도구 없이 한 번, Haiku 면 사고 끔, 짧은 타임아웃·마감).

        ``coach.io.commands`` 가 음성 입력(``handle_voice``)의 질문을 여기로 보낸다. 콘솔 질문은 예전처럼 ``ask``.
        """
        return self.submit(Trigger("voice", text.strip(), self.hub.game_time()))

    def on_state(self, state) -> list:
        """폴링 루프 구독자: 자동 브리핑 트리거만 감지해 큐에 넣는다. Alert 는 돌려주지 않는다([]).

        · 사망(살아 있음 → 죽음 전이) → death 브리핑
        · 용/바론 스폰까지 남은 시간이 ``objective_lead`` 를 위→아래로 지날 때 → objective 브리핑
        · 게임 시간이 30초 넘게 거꾸로 가면 새 게임으로 보고 ``reset_game``
        """
        if state is None:
            return []
        t = float(state.game_time)
        if t + 30.0 < self._last_game_time:
            self.reset_game()
        self._last_game_time = t
        if not self.enabled:
            return []
        mp = state.me_player() if hasattr(state, "me_player") else None
        dead = bool(mp.is_dead) if mp is not None else False
        if dead and not self._prev_dead:
            self.submit(Trigger("death", f"{prompts.TRIGGER_PREFIX['death']} 부활 후 할 일을 짧게 알려줘.", t))
        self._prev_dead = dead
        tv = None
        if self.hub.timers is not None:
            try:
                tv = _tools._call(self.hub.timers, ("variables",), state)
            except Exception:
                tv = None
        if isinstance(tv, dict):
            lead = float(self.cfg["objective_lead"])
            for key, name in (("dragon_spawn_in", "용"), ("baron_spawn_in", "바론")):
                cur, prev = tv.get(key), self._prev_timer_vars.get(key)
                # 창(0 < 남은 시간 ≤ lead)에 "들어온" 순간 1회. 위에서 내려오며 지나는 경우뿐 아니라
                # 타이머가 lead 이하로 새로 시작되는 경우(용 처치 직후 리스폰 5:00, 첫 용)도 포함한다.
                was_in = isinstance(prev, (int, float)) and 0 < prev <= lead
                if isinstance(cur, (int, float)) and 0 < cur <= lead and not was_in:
                    self.submit(Trigger("objective",
                                        f"{prompts.TRIGGER_PREFIX['objective']} {name} 준비 계획을 짧게 알려줘.", t))
            self._prev_timer_vars = tv
        return []

    def request_shop_briefing(self) -> tuple[bool, str]:
        """상점/귀환 브리핑(사용자 명령·핫키에서). 자동 간격 제한은 받지만 사용자 요청이므로 user 우선순위."""
        return self.submit(Trigger("user", f"{prompts.TRIGGER_PREFIX['shop']} 지금 살 것을 짧게 알려줘.",
                                   self.hub.game_time()))

    # ── 워커 ──
    def start(self) -> None:
        """워커 스레드 시작(비활성이면 아무것도 안 함): 일반 줄 1개 + 음성 질문 줄 1개."""
        if self._thread is not None or not self.enabled:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(self._q,), name="coach-agent", daemon=True)
        self._thread.start()
        self._voice_thread = threading.Thread(target=self._run, args=(self._voice_q,), name="coach-agent-voice",
                                              daemon=True)
        self._voice_thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """워커 정지(두 줄 모두)."""
        self._stop.set()
        for q in (self._q, self._voice_q):
            try:
                q.put_nowait((-1, next(self._seq), None))
            except queue.Full:
                pass
        for name in ("_thread", "_voice_thread"):
            t = getattr(self, name)
            if t is not None:
                t.join(timeout)
                setattr(self, name, None)

    def _run(self, q: Optional["queue.PriorityQueue"] = None) -> None:
        """워커 루프: 우선순위 큐(기본 일반 줄)에서 트리거를 꺼내 처리."""
        q = self._q if q is None else q
        while not self._stop.is_set():
            try:
                _, _, trig = q.get(timeout=0.5)
            except queue.Empty:
                continue
            if trig is None:
                return
            try:
                self.run_turn(trig)
            except Exception as e:  # 마지막 방어선: 워커가 죽지 않게
                self.log(f"turn crashed: {type(e).__name__}: {e}")

    def drain(self) -> list:
        """(테스트용) 두 줄에 있는 트리거를 현재 스레드에서 모두 처리하고 결과 리스트를 돌려준다(음성 줄 먼저)."""
        out = []
        for q in (self._voice_q, self._q):
            while True:
                try:
                    _, _, trig = q.get_nowait()
                except queue.Empty:
                    break
                if trig is not None:
                    out.append(self.run_turn(trig))
        return out

    # ── 요청 구성 ──
    def _user_content(self, trigger: Trigger) -> list:
        """이번 사용자 턴: 상태 요약(가변) + 요청. 둘 다 캐시 접두부 뒤.

        음성 질문이면 끝에 답 길이 힌트를 붙인다 — 교전 중(``hub.flags["fight"]``)이면 ``VOICE_HINT_FIGHT``(한 문장),
        아니면 ``VOICE_HINT``(2~3문장). 힌트는 이 턴에만 있고 system·tools(캐시 접두부)와 대화 기록은 바뀌지 않는다.
        """
        try:
            summ = self.hub.summary(max_tokens=int(self.cfg["summary_tokens"]))
        except Exception as e:
            summ = {"error": f"summary failed: {type(e).__name__}"}
        content = [
            {"type": "text", "text": f"<game_state>{_summary.dumps(summ)}</game_state>"},
            {"type": "text", "text": f"<request>{trigger.text}</request>"},
        ]
        if trigger.kind == "voice":
            fight = bool((getattr(self.hub, "flags", None) or {}).get("fight"))
            content.append({"type": "text", "text": VOICE_HINT_FIGHT if fight else VOICE_HINT})
        return content

    def _history_messages(self) -> list:
        """최근 N 턴(요청 텍스트·최종 답 텍스트만 — 사고/도구 블록은 재생하지 않음)."""
        msgs = []
        for q, a in self.history[-int(self.cfg["history_turns"]):]:
            msgs.append({"role": "user", "content": q})
            msgs.append({"role": "assistant", "content": a})
        return msgs

    def _request_params(self, messages: list, last_iteration: bool, voice: bool = False) -> dict:
        """요청 파라미터. 마지막 허용 반복이면 tool_choice none 으로 텍스트 답을 받는다.

        voice : 음성 질문 빠른 길 — 사고를 끌 수 있는 모델(Haiku)이면 ``thinking: disabled``(첫 문장까지의 시간 단축).
            도구·시스템은 그대로 보낸다(캐시 접두부 유지 — 도구를 안 쓸 때는 tool_choice none 으로 막는다).
        """
        p = {
            "model": self.cfg["model"],
            "max_tokens": int(self.cfg["max_tokens"]),
            "system": prompts.build_system(cache=True),
            "tools": _tools.api_tools(strict=bool(self.cfg["strict_tools"])),
            "tool_choice": {"type": "none" if last_iteration else "auto"},
            "messages": messages,
        }
        if self.cfg.get("effort"):
            p["output_config"] = {"effort": self.cfg["effort"]}
        if voice and _thinking_off_ok(self.cfg["model"], self.cfg.get("effort")):
            p["thinking"] = {"type": "disabled"}
        return p

    def _open_stream(self, params: dict, voice: bool = False):
        """스트림 컨텍스트 매니저. 폴백 켜짐이면 beta 경로 + server-side fallback.

        voice 면 요청 타임아웃 ``voice_timeout`` 초·재시도 없음(클라이언트가 ``with_options`` 를 지원할 때).
        """
        client = self.client
        if voice and hasattr(client, "with_options"):
            try:
                client = client.with_options(timeout=float(self.cfg["voice_timeout"]), max_retries=0)
            except Exception:
                client = self.client
        if self._fallbacks:
            return client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **params)
        return client.messages.stream(**params)

    # ── 한 턴 ──
    def run_turn(self, trigger: Trigger) -> TurnResult:
        """트리거 하나를 끝까지 처리(동기). 출력은 문장 단위로 ``self.output`` 에 즉시 보낸다."""
        res = TurnResult()
        if not self.enabled:
            res.error = f"disabled: {self.disabled_reason}"
            return res
        with self._lock:
            self._busy_n += 1
        try:
            res = self._run_turn(trigger, res)
            if self._cap_notice_due:   # 이번 턴에 비용 상한을 넘김 → 답 뒤에 한 번 알린다(대화 기록에는 넣지 않음)
                self._cap_notice_due = False
                self._emit([_CAP_LINE.format(cap=f"{self.ledger.cap_usd:g}")], trigger, res)
                res.text = " ".join(res.sentences)
            return res
        finally:
            with self._lock:
                self._busy_n -= 1

    def _charge(self, final) -> None:
        """응답 1개의 사용량을 비용 장부에 더한다(장부가 있을 때만). 상한을 넘기면 에이전트를 끈다.

        단가는 응답의 ``model``(서버 폴백이면 실제로 답한 모델) 기준. 응답에 model 이 없으면(가짜 클라이언트)
        요청 모델로 센다. 장부 오류는 답변을 막지 않는다(로그만).
        """
        if self.ledger is None:
            return
        model = getattr(final, "model", None) or self.cfg["model"]
        try:
            self.ledger.add(model, getattr(final, "usage", None))
        except Exception as e:  # 마지막 방어선 — 장부 add 는 파일 오류를 스스로 삼킨다
            self.log(f"usage ledger error: {type(e).__name__}: {e}")
            return
        self._report_ledger_error()
        if self.ledger.over_cap and self.disabled_reason is None:
            self.disabled_reason = CAP_REASON
            self._cap_notice_due = True
            self.log(f"{CAP_REASON}: 누적 ${self.ledger.total:.4f} ≥ 상한 ${self.ledger.cap_usd:g} — LLM 끔")

    def _report_ledger_error(self) -> None:
        """장부의 새 파일 오류(``ledger.last_error``: 못 읽음·깨짐·못 씀)를 한 번 로그로 알린다.

        장부를 못 쓰면 다음 실행이 0 에서 시작해 실행 간 상한이 약해지므로 조용히 넘기지 않는다.
        같은 문구가 반복되면(예: 매 호출 같은 쓰기 실패) 다시 찍지 않는다.
        """
        err = getattr(self.ledger, "last_error", None)
        if err and err != self._ledger_err_seen:
            self.log(f"비용 장부: {err}")
        self._ledger_err_seen = err

    def _emit(self, sentences: list, trigger: Trigger, res: TurnResult) -> None:
        """문장들을 출력 콜백으로 보내고 결과에 기록(첫 문장 시각은 응답 시간 로그용)."""
        for s in sentences:
            if res.first_at is None:
                res.first_at = time.monotonic()
            res.sentences.append(s)
            try:
                self.output(s, trigger)
            except Exception as e:
                self.log(f"output sink error: {type(e).__name__}: {e}")

    def _log_timing(self, trigger: Trigger, res: TurnResult, t0: float, first_at: Optional[float]) -> None:
        """한 턴의 응답 시간을 한 줄로 남긴다(세션 로그 ``[agent] 응답 시간(…)``) — 어디서 시간이 가는지 보려고.

        대기 = 트리거를 만든 뒤 턴이 시작되기까지(다른 턴 뒤에 줄 선 시간), 첫 문장 = 턴 시작 → 첫 문장을 발화 큐에
        넘긴 때(실제로 들리는 시각은 발화 큐 로그 ``[speech]`` 참조), 끝 = 턴 시작 → 끝.
        """
        if self.timing_log is None:
            return
        kind = {"voice": "음성", "user": "질문"}.get(trigger.kind, f"자동 {trigger.kind}")
        end = time.monotonic()
        first = f"{first_at - t0:.1f}초" if first_at is not None else "없음"
        tools = ", ".join(str(n) for n, _, _ in res.tool_calls) or "없음"
        err = f" · 오류 {res.error}" if res.error else ""
        self.timing_log(f"응답 시간({kind}): 대기 {max(0.0, t0 - trigger.created):.1f}초 · 첫 문장 {first} · "
                        f"끝 {end - t0:.1f}초 · 호출 {res.iterations}회 · 도구 {tools}{err}")

    @staticmethod
    def _watchdog(stream, deadline: float, abort: threading.Event) -> threading.Timer:
        """음성 턴 마감 감시: ``deadline``(monotonic)에 ``abort`` 를 세우고 스트림을 닫는다(글자 없이 늘어지는 스트림 대비 —
        SSE 핑만 오면 요청 타임아웃에 걸리지 않는다). 닫기 실패는 무시한다. 시작한 Timer 를 돌려준다(끝나면 cancel)."""
        def fire():
            abort.set()
            close = getattr(stream, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass
        t = threading.Timer(max(0.0, deadline - time.monotonic()), fire)
        t.daemon = True
        t.start()
        return t

    def _run_turn(self, trigger: Trigger, res: TurnResult) -> TurnResult:
        """도구 루프 + 응답 시간 로그(``run_turn`` 이 busy 카운터로 감쌈)."""
        t0 = time.monotonic()
        try:
            return self._tool_loop(trigger, res, t0)
        finally:
            self._log_timing(trigger, res, t0, res.first_at)

    def _tool_loop(self, trigger: Trigger, res: TurnResult, t0: float) -> TurnResult:
        """도구 루프 본체. stop_reason·오류 처리는 모듈 docstring 참조.

        음성 질문("voice")은 빠른 길: ``voice_needs_tools`` 가 아니면 호출 1번(tool_choice none), Haiku 면 사고 끔,
        요청 타임아웃 ``voice_timeout``·재시도 없음, 턴 마감 ``voice_deadline``(넘으면 끊고 실패 문장).
        """
        A = _error_classes()
        voice = trigger.kind == "voice"
        tools_ok = not voice or voice_needs_tools(trigger.text)
        deadline = t0 + float(self.cfg["voice_deadline"]) if voice else None
        messages = self._history_messages() + [{"role": "user", "content": self._user_content(trigger)}]
        max_iter = max(1, int(self.cfg["max_tool_loops"])) if tools_ok else 1
        fallback_retry_done = False
        it = 0
        while it < max_iter:
            if self.budget_left() <= 0:
                res.error = "budget exhausted"
                break
            if self.disabled_reason is not None:   # 이번 턴 도중 비용 상한으로 꺼짐 → 다음 반복을 부르지 않는다
                res.error = f"disabled: {self.disabled_reason}"
                break
            last = (it == max_iter - 1)
            params = self._request_params(messages, last or not tools_ok, voice=voice)
            splitter = SentenceSplitter()
            with self._lock:
                self.calls_used += 1
            it += 1
            res.iterations = it
            abort = threading.Event()
            try:
                with self._open_stream(params, voice=voice) as stream:
                    watchdog = self._watchdog(stream, deadline, abort) if deadline is not None else None
                    try:
                        for event in stream:
                            if abort.is_set() or (deadline is not None and time.monotonic() > deadline):
                                raise _VoiceDeadline()
                            etype = getattr(event, "type", "")
                            if etype == "text":
                                self._emit(splitter.feed(getattr(event, "text", "")), trigger, res)
                            elif etype == "content_block_start" and \
                                    _btype(getattr(event, "content_block", None)) == "fallback":
                                res.fallback_used = True
                        final = stream.get_final_message()
                    except Exception:
                        if abort.is_set():           # 감시 타이머가 스트림을 닫아서 난 오류 → 마감
                            raise _VoiceDeadline()
                        raise
                    finally:
                        if watchdog is not None:
                            watchdog.cancel()
            except _VoiceDeadline:
                res.error = f"voice deadline {float(self.cfg['voice_deadline']):g}s"
                self.log(res.error)
                break
            except ValueError as e:
                # SDK 가 도구 입력 JSON 을 전혀 파싱하지 못함(strict 라 드묾) → 이번 턴 중단
                res.error = f"tool input parse error: {e}"
                break
            except A.BadRequestError as e:
                msg = str(e)
                if self._fallbacks and not fallback_retry_done and "fallback" in msg.lower():
                    self.log("server-side fallback 거부됨 → 끄고 재시도")
                    self._fallbacks = False
                    fallback_retry_done = True
                    self.calls_used -= 1
                    it -= 1
                    continue
                res.error = f"bad request: {msg[:200]}"
                self.log(res.error)
                break
            except (A.AuthenticationError, A.PermissionDeniedError) as e:
                self.disabled_reason = f"인증/권한 오류({type(e).__name__}) — `ant auth login` 확인"
                res.error = self.disabled_reason
                self.log(res.error)
                break
            except A.NotFoundError as e:
                self.disabled_reason = f"모델/엔드포인트 없음({self.cfg['model']}): {str(e)[:120]}"
                res.error = self.disabled_reason
                self.log(res.error)
                break
            except A.RateLimitError:
                self._rate_limited_until = time.monotonic() + float(self.cfg["rate_limit_cooldown"])
                res.error = "rate limited"
                self.log("요청 한도 초과 — 잠시 쉼")
                break
            except (A.APIConnectionError, A.APITimeoutError) as e:
                res.error = f"connection: {type(e).__name__}"
                self.log(res.error)
                break
            except A.APIStatusError as e:  # 5xx, overloaded, 스트림 중간 오류 이벤트
                res.error = f"api status {getattr(e, 'status_code', '?')}"
                self.log(res.error)
                break

            self._charge(final)                      # 응답마다 비용 장부(있으면). 상한이면 다음 반복 전에 멈춘다
            stop = getattr(final, "stop_reason", None)
            res.stop_reason = stop
            content = list(getattr(final, "content", None) or [])
            if any(_btype(b) == "fallback" for b in content):
                res.fallback_used = True
            if stop == "refusal":
                # 거부(분류기 또는 모델): 부분 출력은 버리고(이미 읽힌 문장은 어쩔 수 없음) 도구는 실행하지 않는다
                res.refused = True
                det = getattr(final, "stop_details", None)
                cat = getattr(det, "category", None) if det is not None else None
                self.log(f"refusal (category={cat})")
                if not res.sentences:
                    self._emit([_REFUSAL_LINE], trigger, res)
                return res
            self._emit(splitter.flush(), trigger, res)
            if stop == "pause_turn":
                messages.append({"role": "assistant", "content": echo_content(content)})
                continue
            echoed = echo_content(content)
            tool_uses = [b for b in echoed if _btype(b) == "tool_use"]
            if stop == "tool_use" and tool_uses:
                messages.append({"role": "assistant", "content": echoed})
                results = []
                for b in tool_uses:
                    name, args, tid = _battr(b, "name"), _battr(b, "input"), _battr(b, "id")
                    out, is_err = _tools.dispatch(self.hub, name, args)
                    res.tool_calls.append((name, args, is_err))
                    r = {"type": "tool_result", "tool_use_id": tid, "content": out}
                    if is_err:
                        r["is_error"] = True
                    results.append(r)
                messages.append({"role": "user", "content": results})
                continue
            if stop == "max_tokens" and tool_uses:
                res.error = "tool input truncated (max_tokens)"
                self.log(res.error)
            break
        else:
            # 반복 상한까지 도구만 부르고 끝남(마지막 반복은 tool_choice none 이라 드묾)
            if not res.sentences:
                res.error = res.error or "tool loop cap"

        res.text = " ".join(res.sentences)
        if not res.sentences and not res.error and not res.refused and not trigger.auto:
            # 글자 없이 끝난 답(사고가 max_tokens 를 다 씀 등) — 사용자 질문이면 조용히 사라지지 않게 실패로 본다
            # (두 번째 실게임 시험 2026-12-14: "여보세요?" 에 답이 안 들렸다. 비용 장부 평균 출력 357토큰/상한 400).
            res.error = f"empty answer (stop={res.stop_reason})"
            self.log(res.error)
        if res.error and not res.sentences and not trigger.auto:
            self._emit([_ERROR_LINE], trigger, res)
            res.text = " ".join(res.sentences)
        if res.text and not res.error and not res.refused:
            with self._lock:
                self.history.append((trigger.text, res.text))
                del self.history[:-int(self.cfg["history_turns"])]
        return res


# ─────────────────────────────── 테스트용 가짜 클라이언트 ───────────────────────────────
@dataclass
class FakeBlock:
    """콘텐츠 블록 흉내(type + 필드)."""

    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: Any = None


@dataclass
class FakeResponse:
    """스크립트된 응답 하나.

    text: 스트리밍할 텍스트(``chunks`` 가 없으면 6자씩 끊어서 흘림).
    tool_calls: [(name, input_dict)] → tool_use 블록.
    stop_reason: 기본은 도구가 있으면 "tool_use", 없으면 "end_turn".
    raise_exc: 이 응답 대신 던질 예외.
    model / usage: 최종 메시지의 ``model``·``usage``(비용 장부 테스트용). 기본 None = 예전과 같이 usage 없음.
    """

    text: str = ""
    tool_calls: list = field(default_factory=list)
    stop_reason: Optional[str] = None
    chunks: Optional[list] = None
    raise_exc: Optional[BaseException] = None
    stop_details: Any = None
    extra_blocks: list = field(default_factory=list)
    model: Optional[str] = None
    usage: Any = None


class _FakeEvent:
    def __init__(self, type_, **kw):
        self.type = type_
        for k, v in kw.items():
            setattr(self, k, v)


class _FakeMessage:
    def __init__(self, content, stop_reason, stop_details=None, model=None, usage=None):
        self.content = content
        self.stop_reason = stop_reason
        self.stop_details = stop_details
        self.model = model
        self.usage = usage


class _FakeStream:
    def __init__(self, resp: FakeResponse, n: int):
        self.resp = resp
        self.n = n

    def __enter__(self):
        if self.resp.raise_exc is not None:
            raise self.resp.raise_exc
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        r = self.resp
        chunks = r.chunks if r.chunks is not None else [r.text[i:i + 6] for i in range(0, len(r.text), 6)]
        for b in r.extra_blocks:
            yield _FakeEvent("content_block_start", content_block=b)
        for c in chunks:
            yield _FakeEvent("text", text=c)

    def get_final_message(self):
        r = self.resp
        content = list(r.extra_blocks)
        if r.text:
            content.append(FakeBlock("text", text=r.text))
        for i, (name, inp) in enumerate(r.tool_calls):
            content.append(FakeBlock("tool_use", id=f"toolu_{self.n}_{i}", name=name, input=inp))
        stop = r.stop_reason or ("tool_use" if r.tool_calls else "end_turn")
        return _FakeMessage(content, stop, r.stop_details, model=r.model, usage=r.usage)


class FakeClient:
    """``client.messages.stream`` / ``client.beta.messages.stream`` 를 흉내 내는 오프라인 클라이언트.

    responses 를 순서대로 소비한다. 모든 호출의 kwargs 는 ``calls`` 에 남는다(검증용).
    """

    def __init__(self, responses: list):
        self.responses = list(responses)
        self.calls: list = []
        outer = self

        class _Msgs:
            def stream(self_inner, **kw):
                return outer._stream(kw)

        class _Beta:
            messages = _Msgs()

        self.messages = _Msgs()
        self.beta = _Beta()
        self.api_key = "fake"

    def _stream(self, kw):
        import copy
        self.calls.append(copy.deepcopy(kw))   # 요청 시점 스냅샷(실 SDK 도 호출 시 직렬화한다)
        if not self.responses:
            raise AssertionError("FakeClient: no more scripted responses")
        return _FakeStream(self.responses.pop(0), len(self.calls))

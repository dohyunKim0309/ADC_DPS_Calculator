"""텍스트 명령 라우팅 + 실행.

입력 한 줄 → (평문이면 ``voice_text.interpret_utterance`` 로 말투 정규화) → ``route()`` → ``Command(kind, arg)``
→ ``Commands.handle()`` 이 실행하고 콘솔 출력 줄을 돌려준다. 콘솔 입력과 받아쓰기(STT)가 **같은 경로**를 탄다.

라우팅 규칙(테스트: ``tests/coach/test_io_commands.py``):
  · ``/ask <질문>``                         → ask(에이전트)
  · ``/approve [id]``, "승인", "승인해"      → approve(규칙 제안 적용 — **사용자 확인 경로는 여기뿐**)
  · ``/reject [id]``, "거절"                → reject
  · ``/rules`` ``/reco`` ``/timers`` ``/spells`` ``/shop`` ``/undo`` ``/status`` ``/help`` ``/quit``
  · ``/fight on|off``                        → 교전 플래그 수동 설정(자동 감지 보조)
  · ``LONG_UTTERANCE_LEN``(40)자 넘는 평문 → 바로 ask(즉답·주문으로 해석하지 않음)
  · 군말만("어어 음")·받아쓰기 잡음 → unclear(되묻기)
  · "조용히" → quiet(60초 교전 표시), "말해" → speak(해제), "취소" → undo(마지막 주문 기록)
  · "자세히" 가 든 말 → detail(LLM; 혼자 오면 직전 즉답 질문을 자세히)
  · "케틀 통찰 있어/없어/몰라" → cosmic(우주적 통찰력 고치기)
  · 짧은(≤ ``SPELL_MAX_LEN``자) 주문 명령("적 원딜 플", "탑 텔 빠짐") → spell
  · "지금 뭐 사?" → quick(buy), "용/바론/대포 언제?" → quick(dragon|baron|cannon|…) — LLM 없이 한 문장.
    스펙 §0·§6.5 가 선언한 동작 변경(예전에는 ask).
  · 그 밖의 평문 → ask. 긴 문장이 우연히 주문 별칭("플" ⊂ "플레이")을 포함해도 질문으로 간다.

받기(스펙 §6.5 "사람처럼 받기"): ``Commands(ack=…)`` 를 주면 주문 기록·돌아옴 보고·승인·통찰 고치기·조용히·취소를
처리한 뒤 ``ack("오케이, <들은 말>")`` 를 부르고, 즉답·조회 답·되묻기·실패 안내도 같은 콜백으로 말한다.
애매하면 되묻는다(``hub.flags["pending_confirm"]``, 10초 안 "응/맞아"·후보 이름·빠진 말로 확정).

음성 입력(받아쓰기)은 ``handle_voice`` 로 들어온다(첫 실게임 시험 2026-12-14, "말했을 때 반응해야 해"): 콘솔과 같은
경로에 더해 **말 대답을 정확히 한 번** 보장한다 — 이 판에 없는 챔피언("케틀은 이 판에 없어요"), 양 팀에 같은
챔피언("적 유나라요, 우리 유나라요?"). 명령이 아닌 말은 짧아도 LLM 으로(에이전트 ``ask_voice`` — 음성 빠른 길),
군말·잡음만 "잘 못 들었어요…"(두 번째 실게임 시험 2026-12-14 사용자 결정).
받아쓰기 보정(``voice_text`` 의 자모 유사도): 높은 확신은 조용히 적용, 중간 확신은 고친 뜻으로 되묻는다("카서스 탈진이요?").
주문 받기는 알아들은 뜻으로: 이름·줄임말로 지목했으면 그 말 그대로, 포지션·보정이면 챔피언 이름("오케이, 브랜드 노텔").
콘솔 입력(``handle``)은 같은 보정·받기를 쓰고, 그 밖의 라우팅·출력은 예전 그대로다.

실행부(``Commands``)는 허브·에이전트·발화 큐를 받아 동작하며, 의존 모듈이 없으면 이유를 출력한다.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from coach.io.voice_text import compact as _compact

SPELL_MAX_LEN = 20
LONG_UTTERANCE_LEN = 40          # 이보다 긴 평문은 명령으로 해석하지 않고 LLM 질문(스펙 Review Focus 4)
PENDING_SECONDS = 10.0           # 되묻기 답을 기다리는 시간(실제 초)
QUIET_SECONDS = 60.0             # "조용히" 지속(게임 초)
APPROVE_WORDS = {"승인", "승인해", "승인해줘", "승인합니다", "approve", "ok 승인"}
REJECT_WORDS = {"거절", "거절해", "취소해", "reject"}
QUIT_WORDS = {"/quit", "/exit", "/q"}
# 받아쓰기 변형(띄어쓰기·마침표 무시 비교). 기존 단어 집합은 그대로 두고 넓히기만 한다.
_APPROVE_C = {_compact(w) for w in APPROVE_WORDS} | {"승인이요", "승인할게", "승인해주세요", "승인해요"}
_REJECT_C = {_compact(w) for w in REJECT_WORDS} | {"거절이요", "거절할게", "거절해주세요", "거절해요"}

UNCLEAR_REPLY = "잘 못 들었어요. 다시 말해 주세요."
NO_LLM_REPLY = "코치 질문 기능이 꺼져 있어요."
NO_LLM_CAP_REPLY = "비용 상한에 도달해서 코치 질문이 꺼져 있어요."
VOICE_ERROR_REPLY = "명령을 처리하지 못했어요."
# (예전 규칙, 2026-12-14 두 번째 실게임 시험 뒤 쓰지 않음) 이 길이 이하의 못 알아들은 말은 질문처럼 보이지 않으면
# LLM 대신 되묻는다. 지금은 명령이 아닌 말은 짧아도 LLM 으로 보낸다(``_voice_not_command``). 다시 켤 때를 위해 남긴다.
VOICE_SHORT_LEN = SPELL_MAX_LEN
# [Hypothesis] 받아쓴 짧은 말이 질문인지: 물음표(whisper 는 올림 억양에 '?' 를 붙이는 편) · 의문사·요청 말 · 의문형 어미.
# 애매하면 질문으로 본다(예전 동작 = LLM 쪽으로 기운다). 실게임 받아쓰기로 보정 전.
_QUESTION_WORDS = ("뭐", "뭘", "무슨", "어떻게", "어떡", "어때", "어떤", "어디", "언제", "왜", "누구", "누가", "몇", "얼마",
                   "알려", "설명", "추천", "가르쳐")
_QUESTION_ENDINGS = ("까", "니", "냐", "나요", "죠", "지", "래", "돼", "되나", "는지")
TIMER_KEYS = {
    "dragon": ("dragon_spawn_in", "드래곤"), "baron": ("baron_spawn_in", "바론"),
    "cannon": ("next_cannon_wave_in", "대포 웨이브"), "grubs": ("grubs_spawn_in", "공허 유충"),
    "herald": ("herald_spawn_in", "협곡의 전령"), "atakhan": ("atakhan_spawn_in", "아타칸"),
}
# "자세히" 뒤에 붙는 말(이것만 남으면 직전 즉답 질문을 자세히 묻는 것으로 본다)
_DETAIL_FILL = ("자세히", "자세하게", "알려주세요", "알려줘", "알려", "설명해줘", "설명해", "말해줘", "말해",
                "주세요", "해줘", "줘", "좀", "더", "요")
# 받침이 붙는 조사(타이머 대상 말 뒤: "용은", "바론까지", "용젠")
_TIMER_SUFFIX = ("리젠", "까지", "타이머", "시간", "은", "는", "이", "가", "젠")

HELP_TEXT = """명령:
  (평문 질문)            코치에게 질문 (예: 라인전 어떻게 해?)
  적 원딜 플 / 탑 텔 빠짐  소환사 주문 기록  ·  '적 서폿 점멸 언제' 조회  ·  '정글 강타 돌아옴'
  케틀 노플 / 케틀 플 있음 말투도 그대로(줄임말·노+주문)  ·  '케틀 통찰 있어/없어' 우주적 통찰력
  지금 뭐 사? / 용·바론·대포 언제?   LLM 없이 즉답  ·  '자세히' 는 LLM
  조용히 / 말해          60초 동안 발화 억제 / 해제     취소   마지막 주문 기록 취소
  /ask <질문>            코치에게 질문(명시)
  /shop                  구매 브리핑 요청
  /reco                  현재 아이템 추천(엔진 결과, LLM 없이)
  /timers  /spells       타이머 / 적 주문 상태
  /rules                 알림 규칙 목록
  승인 | /approve [id]   LLM 이 제안한 규칙 변경 적용     거절 | /reject [id]   폐기
  /undo                  마지막 주문 기록 취소
  /fight on|off          교전 중 발화 억제 수동 설정
  /status  /help  /quit"""


@dataclass(frozen=True)
class Command:
    """라우팅 결과. kind: ask|spell|approve|reject|rules|reco|timers|spells|shop|undo|fight|status|help|quit|
    empty|unknown + 음성 입력용 quiet|speak|cosmic|quick|detail|unclear."""

    kind: str
    arg: str = ""


def _champion_names(hub) -> list:
    s = getattr(hub, "state", None) if hub is not None else None
    return [p.champion for p in s.players] if s is not None else []


def looks_like_spell(text: str, champion_names=()) -> bool:
    """짧고 주문 명령으로 파싱되면 True. coach.live.spells 가 없으면 False."""
    if len(text) > SPELL_MAX_LEN:
        return False
    try:
        from coach.live.spells import parse_spell_command
    except Exception:
        return False
    try:
        return parse_spell_command(text, champion_names) is not None
    except Exception:
        return False


class _VoiceWords:
    """aliases.yaml 의 명령 어휘(비교용 compact 형태). 읽지 못하면 빈 집합 — 기존 라우팅만 남는다."""

    def __init__(self):
        try:
            from coach.io.voice_text import load_aliases
            al = load_aliases()
        except Exception:
            al = {}
        self.al = al
        w = al.get("words") or {}
        self.quiet = {_compact(x) for x in w.get("quiet", ())}
        self.speak = {_compact(x) for x in w.get("speak", ())}
        self.undo = {_compact(x) for x in w.get("undo", ())}
        self.detail = [_compact(x) for x in w.get("detail", ()) if _compact(x)]
        self.cosmic = [_compact(x) for x in w.get("cosmic", ()) if _compact(x)]
        self.yes = {_compact(x) for x in al.get("yes_words", ())}
        self.no = {_compact(x) for x in al.get("no_words", ())}
        q = al.get("quick") or {}
        self.buy = [_compact(x) for x in q.get("buy", ()) if _compact(x)]
        self.question = [_compact(x) for x in q.get("question", ()) if _compact(x)]
        self.question_mark = "?" in q.get("question", ())
        self.timers = {k: [_compact(x) for x in v if _compact(x)] for k, v in (q.get("timers") or {}).items()}
        self.fillers = {_compact(x) for x in al.get("fillers", ())}

    def unclear(self, text: str) -> bool:
        """되묻기 대상인가(voice_text.is_unclear)."""
        if not self.al:
            return False
        from coach.io.voice_text import is_unclear
        return is_unclear(text, self.al)

    def quick(self, text: str) -> Optional[str]:
        """즉답 종류("buy"|타이머 키) 또는 None."""
        c = _compact(text)
        if not c:
            return None
        if any(b in c for b in self.buy) and "뭐사용" not in c:
            return "buy"
        forms = []
        for tok in text.split():
            t = _compact(tok)
            forms.append(t)
            for suf in _TIMER_SUFFIX:
                if t.endswith(suf) and len(t) > len(suf):
                    forms.append(t[:-len(suf)])
        asked = any(q in c for q in self.question) or (self.question_mark and "?" in text)
        for kind, words in self.timers.items():
            for w in words:
                hit = (w in forms) if len(w) <= 2 else (w in c)
                if not hit:
                    continue
                rest = [f for f in (_compact(x) for x in text.split()) if f and f not in self.fillers]
                if asked or "".join(rest) in words:
                    return kind
        return None


_VW: list = []


def _vw() -> _VoiceWords:
    """명령 어휘(지연 로드·캐시)."""
    if not _VW:
        _VW.append(_VoiceWords())
    return _VW[0]


def route(text: str, champion_names=()) -> Command:
    """입력 한 줄을 명령으로 분류(실행하지 않음). 평문 말투 정규화는 ``Commands.handle`` 이 먼저 한다."""
    t = (text or "").strip()
    if not t:
        return Command("empty")
    low = t.lower()
    c = _compact(low)
    if low in QUIT_WORDS:
        return Command("quit")
    if low.rstrip(".!") in APPROVE_WORDS or c in _APPROVE_C:
        return Command("approve")
    if low.rstrip(".!") in REJECT_WORDS or c in _REJECT_C:
        return Command("reject")
    if t.startswith("/"):
        head, _, rest = t[1:].partition(" ")
        head = head.lower()
        rest = rest.strip()
        simple = {"rules", "reco", "timers", "spells", "shop", "undo", "status", "help"}
        if head in simple:
            return Command(head, rest)
        if head in ("approve", "reject", "ask", "fight"):
            return Command(head, rest)
        if head in ("spell", "s"):
            return Command("spell", rest)
        return Command("unknown", t)
    if len(t) > LONG_UTTERANCE_LEN:
        return Command("ask", t)
    vw = _vw()
    if c in vw.quiet:
        return Command("quiet", t)
    if c in vw.speak:
        return Command("speak", t)
    if c in vw.undo:
        return Command("undo", "")
    if vw.unclear(t):
        return Command("unclear", t)
    if any(d in c for d in vw.detail):
        return Command("detail", t)
    if any(w in c for w in vw.cosmic):
        return Command("cosmic", t)
    if looks_like_spell(t, champion_names):
        return Command("spell", t)
    q = vw.quick(t)
    if q is not None:
        return Command("quick", q)
    return Command("ask", t)


def _looks_like_question(text: str) -> bool:
    """받아쓴 말이 질문처럼 보이는가(``_QUESTION_WORDS``·``_QUESTION_ENDINGS``·물음표). [Hypothesis] 휴리스틱."""
    if "?" in (text or ""):
        return True
    c = _compact(text)
    if not c:
        return False
    vw = _vw()
    return any(w in c for w in _QUESTION_WORDS + tuple(vw.question)) or c.endswith(_QUESTION_ENDINGS)


def _is_cap_reason(why) -> bool:
    """에이전트 거절 사유가 비용 상한(``coach.agent.coach_agent.CAP_REASON``)인가. 모듈을 못 읽으면 False."""
    try:
        from coach.agent.coach_agent import CAP_REASON
    except Exception:
        return False
    return CAP_REASON in str(why or "")


def _team_word(text: str) -> Optional[str]:
    """되묻기 답의 팀 말 → "enemy" | "ally". 둘 다 있거나 없으면 None(``coach.live.spells.TEAM_ALIASES``)."""
    from coach.live.spells import TEAM_ALIASES
    c = _compact(text)
    hits = {side for side in ("enemy", "ally") if any(_compact(w) in c for w in TEAM_ALIASES[side])}
    return hits.pop() if len(hits) == 1 else None


def _josa_eun(word: str) -> str:
    """주제 조사: 받침이 있으면 "은", 없으면 "는"("케틀은", "카이사는"). 한글이 아니면 "는"."""
    w = (word or "").strip()
    if not w:
        return "는"
    code = ord(w[-1]) - 0xAC00
    return "은" if 0 <= code < 11172 and code % 28 != 0 else "는"


def _ko_secs(sec: float) -> str:
    """초 → 말하기 좋은 한국어("1분 15초", "45초", "2분")."""
    s = max(0, int(round(float(sec))))
    m, s = divmod(s, 60)
    if m and s:
        return f"{m}분 {s}초"
    return f"{m}분" if m else f"{s}초"


class Commands:
    """명령 실행기.

    Parameters
    ----------
    hub : ``coach.agent.tools.CoachHub``.
    agent : ``CoachAgent`` 또는 None(--no-llm).
    speech : ``SpeechQueue`` 또는 None(교전 플래그 설정용).
    on_quit : 종료 콜백.
    status_fn : 자기 점검 문자열 목록을 돌려주는 함수(/status).
    say : 확인 문장을 발화 큐로도 보내고 싶을 때의 콜백(선택; 주문 기록 확인 등).
    ack : 짧은 말 대답 콜백(선택) — 받기("오케이, 케틀 노플")·즉답·되묻기·실패 안내. 앱이 발화 큐(우선순위 0)에 잇는다.
    clock : 되묻기 대기 시간용 시계(초, 기본 ``time.monotonic``; 테스트 주입용).
    """

    def __init__(self, hub, agent=None, speech=None, on_quit: Optional[Callable[[], None]] = None,
                 status_fn: Optional[Callable[[], list]] = None, say: Optional[Callable[[str], None]] = None,
                 ack: Optional[Callable[[str], None]] = None, clock: Optional[Callable[[], float]] = None):
        self.hub = hub
        self.agent = agent
        self.speech = speech
        self.on_quit = on_quit
        self.status_fn = status_fn
        self.say = say
        self.ack = ack
        self.clock = clock or time.monotonic
        self._lock = threading.RLock()       # 콘솔·STT·오버레이 스레드가 함께 부른다
        self._heard = ""                     # 지금 처리 중인 명령의 '들은 말'(받기 문장용)
        self._last_quick: Optional[str] = None
        # LLM 이 꺼져 있을 때 말할 문장. 앱이 시작 때 비용 상한으로 꺼졌으면 NO_LLM_CAP_REPLY 로 바꾼다.
        self.no_llm_reply = NO_LLM_REPLY
        # ── 음성 한 줄 처리 상태(handle_voice 동안만 의미) ──
        self._voice = False                  # 지금 처리 중인 줄이 받아쓰기(음성)인가
        self._spoke = 0                      # 이번 줄에서 ack 로 말한 횟수
        self._sent_llm = False               # 이번 줄을 LLM 에 넘겼다(그 답이 대답)
        self._failed = False                 # 이번 줄 처리 중 명령 예외가 났다
        self._corrected = False              # 이번 명령은 받아쓰기를 고친 것(받기는 알아들은 챔피언 이름으로)

    # ── 입구 ──
    def handle(self, text: str) -> list:
        """한 줄 처리 → 콘솔 출력 줄 리스트. 예외는 출력 줄로 바꾼다(입력 스레드가 죽지 않게)."""
        with self._lock:
            try:
                return self._handle(text)
            except Exception as e:
                return [f"명령 처리 오류: {type(e).__name__}: {e}"]

    def handle_voice(self, text: str) -> list:
        """받아쓴 말 한 줄 처리 → 콘솔 출력 줄 리스트. ``handle`` 과 같은 경로 + 음성 전용 대답(모듈 docstring).

        끝에 이번 줄에서 말한 대답이 없고 LLM 으로 넘기지도 않았으면 한 번 말한다(명령 예외면 ``VOICE_ERROR_REPLY``,
        아니면 ``UNCLEAR_REPLY``) — 음성 입력은 항상 정확히 한 번 말로 대답을 듣는다. 예외를 던지지 않는다.
        """
        with self._lock:
            self._voice, self._spoke, self._sent_llm, self._failed = True, 0, False, False
            try:
                out = self._handle(text)
            except Exception as e:
                self._failed = True
                out = [f"명령 처리 오류: {type(e).__name__}: {e}"]
            finally:
                self._voice = False
            if not self._spoke and not self._sent_llm:
                self._speak(VOICE_ERROR_REPLY if self._failed else UNCLEAR_REPLY)
            return out

    def _handle(self, text: str) -> list:
        """되묻기 답 → 슬래시 명령 → 긴 말(LLM) → 말투 정규화·되묻기·확인 → 라우팅·실행 순서로 처리."""
        raw = (text or "").strip()
        if not raw:
            return []
        self._corrected = False
        names = _champion_names(self.hub)
        out = self._answer_pending(raw, names)
        if out is not None:
            return out
        if raw.startswith("/"):
            cmd = route(raw, names)
            heard = {"approve": "승인", "reject": "거절", "undo": "취소"}.get(cmd.kind, cmd.arg)
            if cmd.kind == "spell":                  # "/spell 케틀 노플" 도 같은 말투 정규화
                from coach.io.voice_text import normalize_utterance
                cmd = Command("spell", normalize_utterance(cmd.arg, names))
            return self._run(cmd, heard)
        if len(raw) > LONG_UTTERANCE_LEN:
            return self._run(Command("ask", raw), raw)
        from coach.io.voice_text import interpret_utterance
        it = interpret_utterance(raw, names)
        if it.ambiguous:
            out = self._ask_choice(it, names)
            if out is not None:
                return out
        cmd = route(it.text, names)
        if self._voice and cmd.kind in ("spell", "cosmic"):
            out = self._ask_team(cmd, it, names)
            if out is not None:
                return out
        if cmd.kind == "ask":
            out = self._ask_missing_part(it, names)
            if out is not None:
                return out
            if self._voice:
                out = self._voice_not_command(it, names, raw)
                if out is not None:
                    return out
            cmd = Command("ask", raw)                # LLM 에는 사용자가 한 말 그대로
        if it.guesses and cmd.kind != "ask":
            # 2026-12-14 사용자 결정: 높은 확신 보정은 조용히 적용, 중간 확신은 상태를 바꾸기 전에 고친 뜻으로 되묻는다
            # 중간 확신은 조회에도 조용히 적용하지 않는다(리뷰 Fix C 1차) — 주문·통찰 명령이면 고친 뜻으로 되묻는다
            from coach.io.voice_text import FUZZY_HIGH
            if it.confidence < FUZZY_HIGH and (cmd.kind in ("spell", "cosmic") or self._changes_state(cmd, names)):
                return self._ask_confirm(cmd, it)
            self._corrected = True
        return self._run(cmd, it.heard)

    def _run(self, cmd: Command, heard: str) -> list:
        """명령 실행(받기 문장용 '들은 말'과 함께)."""
        self._heard = heard or ""
        fn = getattr(self, f"_do_{cmd.kind}", None)
        if fn is None:
            return [f"알 수 없는 명령: {cmd.arg} (/help)"]
        try:
            return fn(cmd.arg)
        except Exception as e:  # 명령 오류로 입력 스레드가 죽지 않게
            self._failed = True
            return [f"명령 처리 오류: {type(e).__name__}: {e}"]

    def _speak(self, text: str) -> None:
        """ack 콜백으로 짧게 말한다(없거나 실패해도 명령은 계속). 음성 한 줄의 대답 횟수(``_spoke``)를 센다."""
        if self.ack is None or not text:
            return
        self._spoke += 1
        try:
            self.ack(text)
        except Exception:
            pass

    def _ack_heard(self) -> None:
        """사용자 말투 그대로 받기("오케이, 케틀 노플")."""
        from coach.io.voice_text import ack_text
        if self._heard:
            self._speak(ack_text(self._heard))

    # ── 되묻기 ──
    def _set_pending(self, kind: str, ask: str, **data) -> list:
        """되묻기 상태 저장(``hub.flags["pending_confirm"]``) + 질문을 말하고 출력."""
        self.hub.flags["pending_confirm"] = dict(kind=kind, ask=ask, until=self.clock() + PENDING_SECONDS, **data)
        self._speak(ask)
        return [ask]

    def _changes_state(self, cmd: Command, names) -> bool:
        """추적 상태를 바꾸는 명령인가(주문 사용·돌아옴 보고, 통찰 고치기)."""
        if cmd.kind == "cosmic":
            return True
        if cmd.kind != "spell":
            return False
        from coach.live.spells import parse_spell_command
        sc = parse_spell_command(cmd.arg, names)
        return sc is not None and sc.action in ("used", "ready")

    def _ask_confirm(self, cmd: Command, it) -> list:
        """중간 확신으로 고친 명령은 고친 뜻으로 확인부터: "가오스 설진 없어" → "카서스 탈진이요?" → 10초 안 "응" 이면 실행.

        되묻는 말 = 들은 말에서 고친 말을 바꿔 넣고, 끝의 '사용' 동작 말("없어", "빠짐" …)은 뺀다(기본 동작이라 군더더기).
        """
        from coach.io.voice_text import josa_yo
        from coach.live.spells import ACTION_ALIASES
        heard = it.heard
        for form, name in it.guesses:
            heard = heard.replace(form, name, 1)
        words = heard.split()
        used = {_compact(w) for w in ACTION_ALIASES["used"]}
        if len(words) > 2 and _compact(words[-1]) in used:
            words = words[:-1]
        ask_what = " ".join(words)
        return self._set_pending("confirm", f"{ask_what}{josa_yo(ask_what)}?", command=[cmd.kind, cmd.arg],
                                 heard=heard, corrected=True)

    def _ask_choice(self, it, names) -> Optional[list]:
        """한 말이 두 챔피언에 걸리면 "카사딘이요, 카이사요?" — 후보 이름으로 답하면 실행. 명령이 아니면 None."""
        from coach.io.voice_text import interpret_utterance, josa_yo
        form, cands = it.ambiguous[0]
        s = getattr(self.hub, "state", None)
        if s is not None:   # 적을 먼저 묻는다(주문 추적은 대개 적)
            ally = {p.champion: p.is_ally for p in s.players}
            cands = tuple(sorted(cands, key=lambda n: bool(ally.get(n, False))))
        choices = {}
        for cand in cands:
            heard_c = it.heard.replace(form, cand, 1)
            cmd = route(interpret_utterance(heard_c, names).text, names)
            if cmd.kind in ("spell", "cosmic"):
                choices[cand] = [cmd.kind, cmd.arg, heard_c]
        if len(choices) < 2:
            return None
        ask = ", ".join(f"{n}{josa_yo(n)}" for n in choices) + "?"
        return self._set_pending("choose", ask, choices=choices)

    def _ask_missing_part(self, it, names) -> Optional[list]:
        """대상만("케틀") 또는 주문만("노플") 말했으면 빠진 쪽을 묻는다. 아니면 None."""
        from coach.live.spells import (ACTION_ALIASES, POSITION_ALIASES, SPELL_ALIASES, SPELL_KO, TEAM_ALIASES,
                                       parse_spell_command)
        text = it.text
        if not text or len(text.split()) > 3 or parse_spell_command(text, names) is not None:
            return None

        def residue(words) -> str:
            """text 에서 words 를 모두 지우고 남는 글자(비면 그 말들뿐이었다는 뜻)."""
            r = _compact(text)
            for w in sorted({_compact(x) for x in words if x}, key=len, reverse=True):
                if w:
                    r = r.replace(w, "")
            return r

        target_words = [n for n in names] + [a for vs in POSITION_ALIASES.values() for a in vs] + \
            [a for vs in TEAM_ALIASES.values() for a in vs]
        spell_words = [a for vs in SPELL_ALIASES.values() for a in vs] + list(SPELL_KO.values()) + \
            [a for vs in ACTION_ALIASES.values() for a in vs]
        with_spell = parse_spell_command(text + " 점멸", names)
        if with_spell is not None and not residue(target_words):
            who = with_spell.champion or it.heard
            return self._set_pending("complete", f"{who} 무슨 주문이요?", side="prefix", text=text, heard=it.heard)
        with_target = parse_spell_command("적 원딜 " + text, names)
        if with_target is not None and not residue(spell_words):
            from coach.io.voice_text import josa_yo
            sp = SPELL_KO.get(with_target.spell, with_target.spell)
            return self._set_pending("complete", f"누구 {sp}{josa_yo(sp)}?", side="suffix", text=text,
                                     heard=it.heard)
        return None

    # ── 음성 전용(handle_voice) ──
    def _ask_team(self, cmd: Command, it, names) -> Optional[list]:
        """같은 챔피언이 양 팀에 있는데 팀을 말하지 않았으면 "적 유나라요, 우리 유나라요?" 로 되묻는다. 아니면 None.

        예전에는 첫 번째로 찾은 플레이어(보통 우리 팀 — 나일 수도 있다)를 골랐다. 답은 ``_answer_pending`` 의 choose
        ("적"/"우리"/"적 유나라" …)로 받는다. 각 후보 명령은 팀 단어를 앞에 붙인 문장이라 ``resolve_player`` 가 그 팀을 고른다.
        """
        from coach.io.voice_text import josa_yo
        from coach.live.spells import parse_spell_command
        s = getattr(self.hub, "state", None)
        if s is None:
            return None
        probe = cmd.arg if cmd.kind == "spell" else f"{cmd.arg} 점멸"   # 통찰 명령은 주문 말을 붙여 대상만 본다
        sc = parse_spell_command(probe, names)
        if sc is None or not sc.champion or sc.explicit_team:
            return None
        sides = {p.is_ally for p in s.players if p.champion.lower() == sc.champion.lower()}
        if sides != {True, False}:
            return None
        choices, teams = {}, {}
        for side, word in (("enemy", "적"), ("ally", "우리")):
            label = f"{word} {sc.champion}"
            choices[label] = [cmd.kind, f"{word} {cmd.arg}", f"{word} {it.heard}"]
            teams[side] = label
        ask = ", ".join(f"{n}{josa_yo(n)}" for n in choices) + "?"
        return self._set_pending("choose", ask, choices=choices, teams=teams)

    def _voice_not_command(self, it, names, raw: str) -> Optional[list]:
        """명령으로 못 읽은 말에 대답한다. LLM 으로 보낼 말이면 None.

        · 주문 말투인데 대상이 이 판에 없다 → "케틀은 이 판에 없어요."(들은 말 그대로)
        · 그 밖에는 짧아도 LLM 으로 보낸다("안녕", "하이", "아니 대답 좀 해봐") — 2026-12-14 사용자 결정(두 번째 실게임
          시험: 대화가 "잘 못 들었어요"로 막혔다). 군말·잡음·빈 소리는 그 전에 ``route`` 가 unclear(되묻기)로 걸러 낸다.
          예전 규칙(``VOICE_SHORT_LEN`` 자 이하 + 질문처럼 안 보이면 되묻기)은 쓰지 않는다.
        """
        word = self._absent_target(it, names)
        if word:
            return self._reply(f"{word}{_josa_eun(word)} 이 판에 없어요.")
        return None

    def _absent_target(self, it, names) -> Optional[str]:
        """주문 말("노플", "플 언제")은 있는데 대상으로 한 말이 이 판 챔피언·포지션으로 안 읽히면 그 말. 아니면 None.

        대상 말 = 주문·동작·포지션·팀 어휘를 지우고도 글자가 남는 토큰 중 **진짜 챔피언 이름·줄임말**인 첫 말
        (``voice_text.is_champion_word`` — 컨트롤러 판정 2026-12-14: "지금 점멸 써도 돼?" 의 '지금' 은 대상이 아니다 →
        None 이면 명령이 아닌 말로 LLM 에 간다). 조사를 뗀 형태가 챔피언 말이면 뗀다("케틀이" → "케틀"). 그 밖에는 들은
        그대로 부른다("베이가"의 "가"를 조사로 오인하지 않게).
        """
        from coach.io.voice_text import is_champion_word
        from coach.live.spells import (ACTION_ALIASES, POSITION_ALIASES, SPELL_ALIASES, SPELL_KO, TEAM_ALIASES,
                                       parse_spell_command)
        text = it.text
        if not text or len(text.split()) > 4 or parse_spell_command("적 원딜 " + text, names) is None:
            return None                              # 주문 말이 없다 → 주문 명령이 아니다
        words = {_compact(w) for table in (SPELL_ALIASES, POSITION_ALIASES, TEAM_ALIASES, ACTION_ALIASES)
                 for vs in table.values() for w in vs}
        words |= {_compact(v) for v in SPELL_KO.values()}
        vocab = sorted((w for w in words if w), key=len, reverse=True)
        al = _vw().al or None
        for tok in text.split():
            rest = _compact(tok)
            for w in vocab:
                rest = rest.replace(w, "")
            if not rest:
                continue
            core = tok.rstrip("?.!,~")
            for p in ("이요", "이", "가", "은", "는", "을", "를", "도", "요"):
                if core.endswith(p) and len(core) > len(p) and is_champion_word(core[:-len(p)], al):
                    return core[:-len(p)]
            if is_champion_word(core, al):
                return core
        return None

    def _answer_pending(self, raw: str, names) -> Optional[list]:
        """되묻기 대기 중이면 이 말을 답으로 해석. 답이 아니면 대기를 버리고 None(보통 명령으로 처리)."""
        p = self.hub.flags.get("pending_confirm")
        if not isinstance(p, dict):
            return None
        self.hub.flags.pop("pending_confirm", None)
        if self.clock() > float(p.get("until", 0.0)):
            return None
        from coach.io.voice_text import clean_heard, interpret_utterance
        vw = _vw()
        c = _compact(clean_heard(raw))
        if c in vw.no:
            msg = "알겠어요, 안 할게요."
            self._speak(msg)
            return [msg]
        kind = p.get("kind")
        if kind == "confirm" and c in vw.yes:
            k, arg = p["command"]
            self._corrected = bool(p.get("corrected"))
            return self._run(Command(k, arg), p.get("heard", ""))
        if kind == "choose":
            choices = p.get("choices") or {}
            text = interpret_utterance(raw, list(choices)).text
            hit = [n for n in choices if n in text]
            teams = p.get("teams") or {}
            if len(hit) != 1 and teams:             # 팀 되묻기(_ask_team)엔 "적"/"우리"만으로도 답한다
                side = _team_word(raw)
                hit = [teams[side]] if side in teams else hit
            if len(hit) == 1:
                k, arg, heard = choices[hit[0]]
                return self._run(Command(k, arg), heard)
        if kind == "complete":
            it = interpret_utterance(raw, names)
            if p.get("side") == "prefix":
                text, heard = f"{p['text']} {it.text}", f"{p['heard']} {it.heard}"
            else:
                text, heard = f"{it.text} {p['text']}", f"{it.heard} {p['heard']}"
            cmd = route(text, names)
            if cmd.kind == "spell":
                return self._run(cmd, heard)
        return None

    # ── 개별 명령 ──
    def _do_empty(self, arg):
        return []

    def _do_help(self, arg):
        return [HELP_TEXT]

    def _do_quit(self, arg):
        if self.on_quit:
            self.on_quit()
        return ["종료합니다."]

    def _do_status(self, arg):
        return list(self.status_fn()) if self.status_fn else ["(상태 정보 없음)"]

    def _do_ask(self, arg):
        if not arg:
            return ["질문을 입력하세요. 예: /ask 지금 뭐 사?"]
        if self.agent is None:
            self._speak(self.no_llm_reply)
            return ["LLM 코치가 꺼져 있습니다(--no-llm 또는 자격 증명 없음). /reco /timers /spells 는 사용 가능."]
        # 음성 질문은 에이전트의 음성 전용 빠른 길(자동 브리핑 뒤에 줄 서지 않고, 대화는 도구 없이 한 번에)
        voice_ask = getattr(self.agent, "ask_voice", None) if self._voice else None
        ok, why = (voice_ask or self.agent.ask)(arg)
        if not ok:
            self._speak(NO_LLM_CAP_REPLY if _is_cap_reason(why) else "지금은 질문을 보낼 수 없어요.")
        else:
            self._sent_llm = True                 # LLM 답이 곧 대답(음성: 따로 말하지 않는다)
        return [] if ok else [f"코치 질문 불가: {why}"]

    def _do_shop(self, arg):
        if self.agent is None:
            return self._do_reco(arg)
        ok, why = self.agent.request_shop_briefing()
        self._sent_llm = self._sent_llm or ok
        return [] if ok else [f"브리핑 불가: {why}"] + self._do_reco(arg)

    def _do_spell(self, arg):
        tr = getattr(self.hub, "spells", None)
        s = getattr(self.hub, "state", None)
        if tr is None or not hasattr(tr, "handle_command"):
            self._speak("주문 추적기가 없어요.")
            return ["주문 추적기가 없습니다."]
        if s is None:
            self._speak("게임 상태가 아직 없어요.")
            return ["게임 상태가 아직 없습니다."]
        res = tr.handle_command(arg, s)
        msg = getattr(res, "message", str(res))
        ok = getattr(res, "ok", False)
        action = getattr(res, "action", None)
        if ok and action in ("used", "reused"):
            pid, sp = getattr(res, "player", None), getattr(res, "spell", None)
            if pid and sp:
                self.hub._mark_log.append((pid, sp))
        if self.say and ok:
            self.say(msg)
        if ok and action in ("used", "reused", "ready"):
            self._ack_spell(arg, res)
        else:
            self._speak(msg)                     # 조회 답 · 실패 안내는 그 문장을 말한다
        return [msg]

    def _ack_spell(self, arg: str, res) -> None:
        """주문 기록 받기 — 알아들은 뜻을 짧게(2026-12-14 사용자 결정).

        · 사용자가 이름·줄임말로 지목했고 고친 게 없으면 들은 말 그대로("오케이, 케틀 노플").
        · 포지션으로 지목했거나(누구인지 이름으로 확인시킨다) 받아쓰기를 고쳤으면 챔피언 이름 + 짧은 주문 말:
          사용 → "오케이, 브랜드 노텔", 돌아옴 → "오케이, 이렐리아 플 있음". 우리 팀(나 제외)은 "우리 "를 붙인다.
        arg : 실행한 정규화 명령 문장. res : 추적기 ``CommandResult``(player·spell·action).
        """
        from coach.live.spells import SPELL_KO, SPELL_SHORT_KO, parse_spell_command
        sc = parse_spell_command(arg, _champion_names(self.hub))
        if sc is not None and sc.champion and not self._corrected:
            self._ack_heard()
            return
        s = getattr(self.hub, "state", None)
        pid, spell = getattr(res, "player", None), getattr(res, "spell", None)
        pl = s.find_player(pid) if (s is not None and pid and hasattr(s, "find_player")) else None
        if pl is None or not spell:
            self._ack_heard()
            return
        short = SPELL_SHORT_KO.get(spell) or SPELL_KO.get(spell, spell)
        phrase = f"{short} 있음" if getattr(res, "action", "") == "ready" else f"노{short}"
        who = f"우리 {pl.champion}" if (pl.is_ally and not pl.is_me) else pl.champion
        self._speak(f"오케이, {who} {phrase}")

    def _do_undo(self, arg):
        r = self.hub.mark_spell("", "", undo=True)
        st = r.get("status")
        if st == "undone":
            self._ack_heard()
            return [f"취소: {r.get('target')} {r.get('spell')}"]
        msg = "취소할 주문 기록이 없습니다." if st == "nothing_to_undo" else f"취소 불가: {r.get('reason', st)}"
        self._speak(msg)
        return [msg]

    def _do_approve(self, arg):
        if self.hub.proposals.get(arg or None) is None:
            msg = self.hub.approve(arg or None)
            self._speak(msg)
            return [msg]
        self._ack_heard()                        # 스펙 §6.5: "승인"도 받은 뒤 적용
        msg = self.hub.approve(arg or None)
        if "적용 완료" not in msg:
            self._speak(msg)
        return [msg]

    def _do_reject(self, arg):
        had = self.hub.proposals.get(arg or None) is not None
        msg = self.hub.reject(arg or None)
        if had:
            self._ack_heard()
        else:
            self._speak(msg)
        return [msg]

    def _do_rules(self, arg):
        from coach.agent.tools import to_json
        pend = self.hub.proposals.pending()
        out = [to_json(self.hub.list_rules())]
        for p in pend:
            out.append(f"대기 중 제안 {p['id']}: {p['action']} {p['rule_id']} — {p.get('reason', '')} "
                       f"(승인: /approve {p['id']}, 거절: /reject {p['id']})")
            if p.get("diff"):
                out.append(p["diff"])
        return out

    def _do_reco(self, arg):
        from coach.agent.summary import _reco
        recs = self.hub.recos()
        if not recs:
            if getattr(self.hub, "reco_request", None):
                try:
                    self.hub.reco_request()
                except Exception:
                    pass
            return ["추천 결과가 아직 없습니다." if self.hub.reco_get else "추천 모듈이 없습니다."]
        lines = []
        for i, r in enumerate(recs[:3], 1):
            d = _reco(r)
            lines.append(f"{i}. {d.get('target')} ← 지금 {', '.join(map(str, d.get('buy_now', []))) or '저축'}"
                         f" ({d.get('cost', '?')}g) mDPG {d.get('mdpg')} score {d.get('score')}"
                         f" {' '.join(d.get('tags', []))} — {d.get('why', '')}")
        return lines

    def _do_timers(self, arg):
        from coach.agent.tools import to_json
        t = self.hub.timers_summary()
        return [to_json(t) if t is not None else "타이머 없음(상태/모듈 없음)"]

    def _do_spells(self, arg):
        from coach.agent.tools import to_json
        st = self.hub.spells_status(arg or "enemy")
        return [to_json(st) if st is not None else "주문 추적기 없음"]

    def _do_fight(self, arg):
        if self.speech is None:
            return ["발화 큐 없음"]
        on = arg.strip().lower() in ("on", "1", "true", "켜", "on!")
        self.speech.set_in_fight(on)
        self.hub.flags["fight_manual"] = on
        return [f"교전 플래그 {'켬' if on else '끔'}"]

    def _do_unknown(self, arg):
        return [f"알 수 없는 명령: {arg} (/help)"]

    # ── 음성 입력 명령(스펙 §6.5) ──
    def _do_unclear(self, arg):
        """군말·잡음 → 되묻기."""
        self._speak(UNCLEAR_REPLY)
        return [UNCLEAR_REPLY]

    def _do_quiet(self, arg):
        """"조용히": ``hub.flags["quiet_until"] = 게임 시간 + 60`` (앱이 교전 판정에 더한다) + 즉시 억제."""
        self.hub.flags["quiet_until"] = self.hub.game_time() + QUIET_SECONDS
        if self.speech is not None:
            try:
                self.speech.set_in_fight(True)
            except Exception:
                pass
        self._ack_heard()
        return [f"{int(QUIET_SECONDS)}초 동안 조용히 합니다('말해'로 해제)."]

    def _do_speak(self, arg):
        """"말해": 조용히 해제(수동 교전 표시는 그대로; 다음 폴링이 자동 판정을 다시 한다)."""
        self.hub.flags.pop("quiet_until", None)
        if self.speech is not None:
            try:
                self.speech.set_in_fight(bool(self.hub.flags.get("fight_manual")))
            except Exception:
                pass
        self._ack_heard()
        return ["다시 말합니다."]

    def _do_cosmic(self, arg):
        """"케틀 통찰 있어/없어/몰라" → 우주적 통찰력 3상태 고치기."""
        c = _compact(arg)
        if any(w in c for w in ("몰라", "모름", "모르")):
            value = "unknown"
        elif any(w in c for w in ("없", "안들", "안가")):
            value = "assumed_no"
        elif any(w in c for w in ("있", "들었", "들음", "가져", "맞아")):
            value = "assumed_yes"
        else:
            return self._reply("통찰 있어요, 없어요?")
        tr = getattr(self.hub, "spells", None)
        s = getattr(self.hub, "state", None)
        if tr is None or not hasattr(tr, "set_cosmic") or s is None:
            return self._reply("주문 추적기나 게임 상태가 없어요.")
        pid = self._resolve_target(arg, s, tr)
        if pid is None:
            return self._reply("누구 통찰이요?")
        tr.set_cosmic(pid, value)
        self._ack_heard()
        label = tr.label(pid) if hasattr(tr, "label") else pid
        word = {"assumed_yes": "있음", "assumed_no": "없음", "unknown": "모름"}[value]
        return [f"{label} 우주적 통찰력: {word}으로 기록."]

    def _resolve_target(self, text: str, state, tr) -> Optional[str]:
        """통찰 고치기 대상 → riot_id. 주문 명령과 같은 규칙(챔피언 이름 > 포지션, 팀 단어)을 쓴다."""
        from coach.live.spells import parse_spell_command
        names = [p.champion for p in state.players]
        sc = parse_spell_command(f"{text} 점멸", names)
        if sc is not None and hasattr(tr, "resolve_player"):
            pid = tr.resolve_player(sc, state)
            if pid:
                return pid
        p = self.hub.resolve_player(text) if hasattr(self.hub, "resolve_player") else None
        return p.riot_id if p is not None else None

    def _reply(self, text: str) -> list:
        """말하고 출력."""
        self._speak(text)
        return [text]

    def _do_quick(self, arg):
        """즉답(LLM 없이 한 문장): "buy" → 추천 1순위, 타이머 키 → 남은 시간."""
        line = self._buy_answer() if arg == "buy" else self._timer_answer(arg)
        self._last_quick = self._heard or None
        return self._reply(line)

    def _buy_answer(self) -> str:
        """추천 1순위 → "지금 A, B 사세요(950골드), 목표는 X." (없으면 없다고).

        태그 [통계](엔진 미지원 챔피언의 OP.GG 통계 추천)면 "통계로는 …" 으로 시작한다. [미지원](추천 데이터 없음)이면
        추천기의 근거 문장(예 "이 챔피언은 추천 데이터가 없어요.")을 그대로 말한다(2026-12-15).
        """
        from coach.agent.summary import _reco
        from coach.reco.types import TAG_STATS, TAG_UNSUPPORTED
        recs = self.hub.recos()
        if not recs:
            if getattr(self.hub, "reco_request", None):
                try:
                    self.hub.reco_request()
                except Exception:
                    pass
            return "추천 결과가 아직 없어요." if self.hub.reco_get else "추천 모듈이 없어요."
        d = _reco(recs[0])
        tags = d.get("tags") or []
        if TAG_UNSUPPORTED in tags and d.get("why"):
            return f"{str(d['why']).rstrip('.')}."
        prefix = "통계로는 " if TAG_STATS in tags else ""
        target = d.get("target") or "다음 아이템"
        items = [str(x) for x in d.get("buy_now", [])]
        cost = d.get("cost")
        if items:
            money = f"({cost}골드)" if isinstance(cost, (int, float)) and not isinstance(cost, bool) else ""
            return f"{prefix}지금 {', '.join(items)} 사세요{money}, 목표는 {target}."
        return f"{prefix}지금은 골드를 모으세요, 목표는 {target}."

    def _timer_answer(self, kind: str) -> str:
        """타이머 한 문장("드래곤 1분 15초 남았어요." / "바론 지금 나와 있어요." / "… 시간은 몰라요.")."""
        key, label = TIMER_KEYS.get(kind, (None, kind))
        t = self.hub.timers_summary()
        if not t or key is None:
            return "타이머 정보가 아직 없어요."
        if kind == "dragon" and t.get("dragon_is_elder"):
            label = "장로 드래곤"
        v = t.get(key)
        if isinstance(v, dict):
            v = v.get("seconds")
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return f"{label} 시간은 몰라요."
        if v <= 0:
            return f"{label} 지금 나와 있어요."
        return f"{label} {_ko_secs(v)} 남았어요."

    def _do_detail(self, arg):
        """"자세히" → LLM. 혼자 오면 직전 즉답 질문을 자세히 묻는다."""
        rest = _compact(arg)
        for w in _DETAIL_FILL:
            rest = rest.replace(w, "")
        q = arg
        if not rest and self._last_quick:
            q = f"{self._last_quick}? 자세히 알려 줘"
        return self._do_ask(q)

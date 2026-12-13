"""텍스트 명령 라우팅 + 실행.

입력 한 줄 → ``route()`` → ``Command(kind, arg)`` → ``Commands.handle()`` 가 실행하고 콘솔 출력 줄을 돌려준다.

라우팅 규칙(테스트: ``tests/coach/test_io_commands.py``):
  · ``/ask <질문>``                         → ask(에이전트)
  · ``/approve [id]``, "승인", "승인해"      → approve(규칙 제안 적용 — **사용자 확인 경로는 여기뿐**)
  · ``/reject [id]``, "거절"                → reject
  · ``/rules`` ``/reco`` ``/timers`` ``/spells`` ``/shop`` ``/undo`` ``/status`` ``/help`` ``/quit``
  · ``/fight on|off``                        → 교전 플래그 수동 설정(자동 감지 보조)
  · 그 밖의 평문: 짧은(≤ ``SPELL_MAX_LEN``자) 주문 명령으로 해석되면("적 원딜 플", "탑 텔 빠짐") spell,
    아니면 질문으로 보고 ask. 긴 문장이 우연히 주문 별칭("플" ⊂ "플레이")을 포함해도 질문으로 간다.

실행부(``Commands``)는 허브·에이전트·발화 큐를 받아 동작하며, 의존 모듈이 없으면 이유를 출력한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

SPELL_MAX_LEN = 20
APPROVE_WORDS = {"승인", "승인해", "승인해줘", "승인합니다", "approve", "ok 승인"}
REJECT_WORDS = {"거절", "거절해", "취소해", "reject"}
QUIT_WORDS = {"/quit", "/exit", "/q"}

HELP_TEXT = """명령:
  (평문 질문)            코치에게 질문 (예: 지금 뭐 사?)
  적 원딜 플 / 탑 텔 빠짐  소환사 주문 기록  ·  '적 서폿 점멸 언제' 조회  ·  '정글 강타 돌아옴'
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
    """라우팅 결과. kind: ask|spell|approve|reject|rules|reco|timers|spells|shop|undo|fight|status|help|quit|empty|unknown."""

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


def route(text: str, champion_names=()) -> Command:
    """입력 한 줄을 명령으로 분류(실행하지 않음)."""
    t = (text or "").strip()
    if not t:
        return Command("empty")
    low = t.lower()
    if low in QUIT_WORDS:
        return Command("quit")
    if low.rstrip(".!") in APPROVE_WORDS:
        return Command("approve")
    if low.rstrip(".!") in REJECT_WORDS:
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
    if looks_like_spell(t, champion_names):
        return Command("spell", t)
    return Command("ask", t)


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
    """

    def __init__(self, hub, agent=None, speech=None, on_quit: Optional[Callable[[], None]] = None,
                 status_fn: Optional[Callable[[], list]] = None, say: Optional[Callable[[str], None]] = None):
        self.hub = hub
        self.agent = agent
        self.speech = speech
        self.on_quit = on_quit
        self.status_fn = status_fn
        self.say = say

    def handle(self, text: str) -> list:
        """한 줄 처리 → 콘솔 출력 줄 리스트."""
        cmd = route(text, _champion_names(self.hub))
        fn = getattr(self, f"_do_{cmd.kind}", None)
        if fn is None:
            return [f"알 수 없는 명령: {cmd.arg} (/help)"]
        try:
            return fn(cmd.arg)
        except Exception as e:  # 명령 오류로 입력 스레드가 죽지 않게
            return [f"명령 처리 오류: {type(e).__name__}: {e}"]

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
            return ["LLM 코치가 꺼져 있습니다(--no-llm 또는 자격 증명 없음). /reco /timers /spells 는 사용 가능."]
        ok, why = self.agent.ask(arg)
        return [] if ok else [f"코치 질문 불가: {why}"]

    def _do_shop(self, arg):
        if self.agent is None:
            return self._do_reco(arg)
        ok, why = self.agent.request_shop_briefing()
        return [] if ok else [f"브리핑 불가: {why}"] + self._do_reco(arg)

    def _do_spell(self, arg):
        tr = getattr(self.hub, "spells", None)
        s = getattr(self.hub, "state", None)
        if tr is None or not hasattr(tr, "handle_command"):
            return ["주문 추적기가 없습니다."]
        if s is None:
            return ["게임 상태가 아직 없습니다."]
        res = tr.handle_command(arg, s)
        msg = getattr(res, "message", str(res))
        if getattr(res, "ok", False) and getattr(res, "action", None) == "used":
            pid, sp = getattr(res, "player", None), getattr(res, "spell", None)
            if pid and sp:
                self.hub._mark_log.append((pid, sp))
        if self.say and getattr(res, "ok", False):
            self.say(msg)
        return [msg]

    def _do_undo(self, arg):
        r = self.hub.mark_spell("", "", undo=True)
        st = r.get("status")
        if st == "undone":
            return [f"취소: {r.get('target')} {r.get('spell')}"]
        return ["취소할 주문 기록이 없습니다." if st == "nothing_to_undo" else f"취소 불가: {r.get('reason', st)}"]

    def _do_approve(self, arg):
        return [self.hub.approve(arg or None)]

    def _do_reject(self, arg):
        return [self.hub.reject(arg or None)]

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

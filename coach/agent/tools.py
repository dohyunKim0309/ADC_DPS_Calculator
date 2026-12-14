"""LLM 도구: 스키마(strict) + 디스패치 + 규칙 변경 제안 보관소.

DESIGN §6 도구 목록:
  recommend_items · get_timers · get_spell_status · mark_spell_used(유일한 상태 변경, 멱등·취소 가능)
  · estimate_kill · list_rules · propose_rule_change(검증된 diff + 리플레이 드라이런, **절대 쓰지 않음**)

**규칙 적용은 사용자만**: 모델이 쓸 수 있는 도구에는 "적용" 이 없다. ``propose_rule_change`` 는 제안을
``ProposalStore`` 에 넣고 id 를 돌려줄 뿐이고, 실제 ``apply`` 는 앱이 사용자 입력("승인", "/approve <id>",
승인 핫키)을 받았을 때 ``CoachHub.approve()`` 로만 호출된다.

다른 에이전트 모듈(spells/rules/reco/threat/vision)은 ``CoachHub`` 가 **덕 타이핑 어댑터**로 감싼다:
메서드 이름이 계약과 조금 달라도 후보 이름을 차례로 시도하고, 없으면 "미지원" 결과를 돌려준다
(도구 오류로 대화가 깨지지 않게). 테스트는 가짜 객체를 꽂아 오프라인으로 돈다.

스키마 규약(strict: true 호환): 모든 object 에 ``additionalProperties: false`` + 모든 속성 ``required``
(선택 값은 ``anyOf [..., null]``), 숫자·문자열 길이 제약 없음. 도구 목록은 **이름순 고정**(캐시 접두부).
"""
from __future__ import annotations

import copy
import itertools
import json
import logging
import threading
from dataclasses import asdict, is_dataclass
from typing import Any, Callable, Optional

from coach.agent import summary as _summary

log = logging.getLogger(__name__)

SPELL_MARK_DEDUPE_S = 15.0   # 같은 대상·주문 표시를 이 게임 시간(초) 안에 반복하면 멱등 처리


def _obj(props: dict) -> dict:
    """strict 호환 object 스키마(모든 속성 required, 추가 속성 금지)."""
    return {"type": "object", "properties": props, "required": sorted(props),
            "additionalProperties": False}


_RULE_BODY = _obj({
    "when": {"type": "string", "description": "규칙 조건식(미니 DSL, 예: \"dragon_spawn_in <= 60 and dragon_spawn_in > 45\")."},
    "say": {"type": "string", "description": "말할 한국어 문장(짧게)."},
    "priority": {"type": "integer", "description": "1=중요 … 3=정보. 0(긴급)은 제안할 수 없다."},
    "cooldown": {"type": "number", "description": "재발화 최소 간격(초)."},
    "enabled": {"type": "boolean", "description": "활성 여부."},
})

TOOL_SCHEMAS: list = sorted([
    {
        "name": "estimate_kill",
        "description": ("킬각 추정. 사용자가 '이거 잡을 수 있어?', '싸워도 돼?' 처럼 특정 적과의 교환/킬 가능성을 "
                        "물을 때 호출한다. 결과 숫자만 인용하고, [Experimental]/[근사] 태그를 그대로 전한다."),
        "input_schema": _obj({
            "target": {"type": "string",
                       "description": "적 챔피언 이름 또는 포지션(예: \"징크스\", \"적 원딜\", \"BOTTOM\")."},
        }),
    },
    {
        "name": "get_spell_status",
        "description": ("소환사 주문 쿨 상태 조회. 플래시/점화 등 주문이 있는지 물을 때, 또는 교전·딜교 조언 전에 호출."),
        "input_schema": _obj({
            "team": {"type": "string", "enum": ["enemy", "ally", "all"], "description": "조회할 팀."},
        }),
    },
    {
        "name": "get_timers",
        "description": ("오브젝트(용·바론·전령·유충·아타칸)와 웨이브/대포 타이머 조회. 귀환·오브젝트·라인 관리 "
                        "질문에 답하기 전에 호출한다. 요약에 없는 정확한 초 단위가 필요할 때 쓴다."),
        "input_schema": _obj({}),
    },
    {
        "name": "list_rules",
        "description": ("현재 알림 규칙(rules.yaml) 목록 조회. 사용자가 규칙·알림을 묻거나 바꾸자고 할 때 먼저 호출."),
        "input_schema": _obj({}),
    },
    {
        "name": "mark_spell_used",
        "description": ("사용자가 '적 원딜 플 빠졌어' 처럼 주문 사용을 알려줄 때만 호출해 쿨을 기록한다. "
                        "같은 표시를 반복해도 한 번만 기록된다(멱등). 잘못 기록했으면 undo=true 로 취소."),
        "input_schema": _obj({
            "target": {"type": "string", "description": "챔피언 이름 또는 '적 원딜'/'적 서폿' 같은 포지션 표현."},
            "spell": {"type": "string", "description": "주문 이름(예: \"플래시\", \"점화\", \"SummonerFlash\")."},
            "undo": {"type": "boolean", "description": "true 면 가장 최근 기록을 취소한다."},
        }),
    },
    {
        "name": "propose_rule_change",
        "description": ("알림 규칙 추가/수정/켜기/끄기/삭제를 **제안**한다. 파일은 바뀌지 않는다: 검증된 diff 와 "
                        "지난 리플레이 드라이런 결과, 제안 id 를 돌려준다. 사용자가 '승인' 이라고 말하거나 "
                        "/approve <id> 를 입력해야만 앱이 적용한다. 사용자와 의논한 뒤에만 호출."),
        "input_schema": _obj({
            "action": {"type": "string", "enum": ["add", "modify", "enable", "disable", "delete"]},
            "rule_id": {"type": "string", "description": "대상 규칙 id(새 규칙이면 새 id, 영문 snake_case)."},
            "rule": {"anyOf": [_RULE_BODY, {"type": "null"}],
                     "description": "add/modify 일 때 규칙 본문. enable/disable/delete 면 null."},
            "reason": {"type": "string", "description": "사용자와 합의한 변경 이유(한 문장)."},
        }),
    },
    {
        "name": "recommend_items",
        "description": ("아이템 구매 추천(엔진 계산: 즉시 mDPG + 미래 가치 score, 근거 포함). 무엇을 살지, 귀환 시 "
                        "구매, 빌드 순서를 물을 때 호출한다. 숫자·태그는 결과 그대로 인용."),
        "input_schema": _obj({
            "top_n": {"type": "integer", "description": "몇 개 후보를 받을지(1~5 권장)."},
        }),
    },
], key=lambda t: t["name"])

TOOL_NAMES = tuple(t["name"] for t in TOOL_SCHEMAS)


def api_tools(strict: bool = True) -> list:
    """API 에 보낼 도구 리스트(이름순, strict 플래그 포함). 매 호출 같은 바이트가 되도록 깊은 복사."""
    out = []
    for t in TOOL_SCHEMAS:
        d = copy.deepcopy(t)
        if strict:
            d["strict"] = True
        out.append(d)
    return out


def _jsonable(x: Any) -> Any:
    """dataclass/객체 → JSON 직렬화 가능한 값."""
    if is_dataclass(x) and not isinstance(x, type):
        return {k: _jsonable(v) for k, v in asdict(x).items()}
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [_jsonable(v) for v in x]
    if isinstance(x, float):
        return round(x, 2)
    if isinstance(x, (str, int, bool)) or x is None:
        return x
    for attr in ("to_dict", "as_dict"):
        f = getattr(x, attr, None)
        if callable(f):
            try:
                return _jsonable(f())
            except Exception:
                pass
    return str(x)


def to_json(x: Any) -> str:
    """도구 결과 직렬화(결정적)."""
    return json.dumps(_jsonable(x), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class NotAvailable(Exception):
    """의존 모듈이 없거나 해당 메서드가 없음."""


def _call(obj: Any, names: tuple, *args, **kw):
    """obj 에서 names 중 처음 있는 메서드를 호출. 하나도 없으면 NotAvailable."""
    if obj is None:
        raise NotAvailable("module not loaded")
    for n in names:
        f = getattr(obj, n, None)
        if callable(f):
            return f(*args, **kw)
    raise NotAvailable(f"{type(obj).__name__} has none of {names}")


# ─────────────────────────────── 제안 보관소 ───────────────────────────────
class ProposalStore:
    """``propose_rule_change`` 결과 보관. 승인/거절은 사용자 경로(앱)에서만."""

    def __init__(self):
        self._items: dict[str, dict] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def add(self, record: dict) -> str:
        """제안 기록을 넣고 id("r1", "r2" …)를 돌려준다."""
        with self._lock:
            pid = f"r{next(self._ids)}"
            self._items[pid] = dict(record, id=pid)
            return pid

    def get(self, pid: Optional[str] = None) -> Optional[dict]:
        """id 의 제안(없으면 가장 최근 제안, 그것도 없으면 None)."""
        with self._lock:
            if pid:
                return self._items.get(pid)
            if not self._items:
                return None
            return self._items[list(self._items)[-1]]

    def pop(self, pid: str) -> Optional[dict]:
        """제안 제거 후 반환."""
        with self._lock:
            return self._items.pop(pid, None)

    def pending(self) -> list:
        """대기 중 제안 목록(오래된 순)."""
        with self._lock:
            return list(self._items.values())


# ─────────────────────────────── 허브 ───────────────────────────────
class CoachHub:
    """에이전트·도구·명령 라우터가 공유하는 "현재 상태 + 모듈 핸들" 모음.

    모든 필드는 선택적이다. 앱이 모듈을 찾으면 꽂고, 못 찾으면 None 으로 둔다.

    Attributes
    ----------
    timers : ``GameTimers`` 같은 객체(``summary(state)`` / ``variables(state)``).
    spells : 주문 추적기(``status``/``mark_used``/``undo`` 계열).
    rules : 규칙 엔진(``list_rules``/``propose_change``/``apply_change`` 계열).
    reco_get : 최신 ``list[Recommendation]`` 을 돌려주는 함수(백그라운드 워커 캐시). 없으면 None.
    reco_request : 추천 재계산 요청 함수(선택).
    threat_fn : ``(state, target_player) -> dict`` 킬각 추정 함수(선택).
    threat_get : ``(state) -> dict|None`` 상태 요약용 위협 요약(가장 위험한 적 등, 선택, [Experimental]).
    vision_get : 최신 미니맵 결과 dict 를 돌려주는 함수(선택).
    dry_run_replay : 규칙 드라이런에 쓸 리플레이 경로(선택).
    """

    def __init__(self, *, timers=None, spells=None, rules=None, reco_get=None, reco_request=None,
                 threat_fn=None, threat_get=None, vision_get=None, static=None, dry_run_replay=None):
        self.timers = timers
        self.spells = spells
        self.rules = rules
        self.reco_get = reco_get
        self.reco_request = reco_request
        self.threat_fn = threat_fn
        self.threat_get = threat_get
        self.vision_get = vision_get
        self.static = static
        self.dry_run_replay = dry_run_replay
        self.proposals = ProposalStore()
        self.flags: dict = {}
        self._state = None
        self._lock = threading.RLock()
        self._recent_marks: dict = {}       # (target, spell) → game_time
        self._mark_log: list = []           # 멱등 판정·undo 용 기록

    # ── 상태 ──
    def set_state(self, state) -> None:
        """최신 GameState 갱신(폴링 루프에서)."""
        with self._lock:
            self._state = state

    @property
    def state(self):
        """최신 GameState(없으면 None)."""
        with self._lock:
            return self._state

    def game_time(self) -> float:
        """현재 게임 시간(상태 없으면 0)."""
        s = self.state
        return float(s.game_time) if s is not None else 0.0

    # ── 읽기 ──
    def timers_summary(self) -> Optional[dict]:
        """타이머 요약 dict(모듈 없거나 상태 없으면 None)."""
        s = self.state
        if s is None or self.timers is None:
            return None
        try:
            return _call(self.timers, ("summary", "variables"), s)
        except NotAvailable:
            return None

    def spells_status(self, team: str = "enemy", only_tracked: bool = False) -> Any:
        """주문 상태(JSON 가능 dict: {"적 원딜(징크스)": {"플래시": "ready"|"1:23"|"0:40~1:05"}}).

        ``SummonerSpellTracker``(coach.live.spells) 의 ``status(player, spell, now)`` 를 쓴다.
        only_tracked: True 면 기록된(쿨 도는) 주문만(상태 요약용 — 짧게).
        모듈·상태가 없으면 None.
        """
        s = self.state
        tr = self.spells
        if s is None or tr is None or not hasattr(tr, "status"):
            return None
        try:
            from coach.live.spells import SPELL_KO
        except Exception:
            SPELL_KO = {}
        if team == "enemy":
            players = s.enemies()
        elif team == "ally":
            players = s.allies()
        else:
            players = s.players
        now = s.game_time
        out: dict = {}
        for p in players:
            row = {}
            for sp in p.summoner_spells or ():
                if not sp:
                    continue
                try:
                    st = tr.status(p.riot_id, sp, now)
                except Exception:
                    continue
                if only_tracked and not getattr(st, "tracked", False):
                    continue
                if st.ready:
                    val = "ready" if st.tracked else "ready(기록없음)"
                elif st.remaining_min < st.remaining_max - 0.5:
                    val = f"{_summary.mmss(st.remaining_min)}~{_summary.mmss(st.remaining_max)}"
                else:
                    val = _summary.mmss(st.remaining)
                row[SPELL_KO.get(sp, sp)] = val
            if row:
                label = tr.label(p.riot_id) if hasattr(tr, "label") else p.champion
                out[label] = row
        return out

    def recos(self) -> list:
        """최신 추천 리스트(없으면 [])."""
        if self.reco_get is None:
            return []
        try:
            return list(self.reco_get() or [])
        except Exception:
            return []

    def vision(self) -> Optional[dict]:
        """최신 미니맵 결과(없으면 None)."""
        if self.vision_get is None:
            return None
        try:
            return self.vision_get()
        except Exception:
            return None

    def summary(self, max_tokens: int = _summary.DEFAULT_MAX_TOKENS) -> dict:
        """에이전트 사용자 턴에 붙일 상태 요약 dict."""
        spells = None
        try:
            spells = self.spells_status("enemy", only_tracked=True)
        except Exception:
            spells = None
        threat = None
        if self.threat_get is not None and self.state is not None:
            try:
                threat = self.threat_get(self.state)
            except Exception:
                threat = None
        return _summary.build_summary(self.state, timers=self.timers_summary(), spells=spells,
                                      recos=self.recos(), threat=threat, vision=self.vision(),
                                      extra=self.flags or None, max_tokens=max_tokens)

    # ── 대상 해석 ──
    _POS_WORDS = {
        "원딜": "BOTTOM", "바텀": "BOTTOM", "adc": "BOTTOM", "bot": "BOTTOM", "bottom": "BOTTOM",
        "서폿": "UTILITY", "서포터": "UTILITY", "support": "UTILITY", "utility": "UTILITY", "sup": "UTILITY",
        "미드": "MIDDLE", "mid": "MIDDLE", "middle": "MIDDLE",
        "탑": "TOP", "top": "TOP",
        "정글": "JUNGLE", "jungle": "JUNGLE", "jg": "JUNGLE",
    }

    def resolve_player(self, text: str, default_team: str = "enemy"):
        """'적 원딜', '징크스', 'BOTTOM' → PlayerState(없으면 None)."""
        s = self.state
        if s is None or not text:
            return None
        t = text.strip().lower()
        team = "ally" if ("아군" in t or "우리" in t or "ally" in t) else default_team
        for word, pos in self._POS_WORDS.items():
            if word in t:
                p = s.by_position(team, pos)
                if p is not None:
                    return p
        pool = s.enemies() if team == "enemy" else s.allies()
        for p in list(pool) + list(s.players):
            names = {p.champion.lower(), (p.champion_key or "").lower(), p.riot_id.split("#")[0].lower()}
            if any(n and (n in t or t in n) for n in names):
                return p
        return None

    # ── 쓰기(유일한 상태 변경: 주문 표시) ──
    def mark_spell(self, target: str, spell: str, undo: bool = False) -> dict:
        """주문 사용 기록(멱등) 또는 취소. 결과 dict.

        대상 해석은 ``resolve_player``('적 원딜', '징크스' …), 주문 이름 정규화는 coach.live.spells.normalize_spell.
        멱등: 같은 (플레이어, 주문) 을 ``SPELL_MARK_DEDUPE_S`` 게임초 안에 다시 표시하면 기록하지 않고
        ``already_marked`` 를 돌려준다(LLM 재시도·사용자 중복 입력 대비; 추적기 자체도 3초 멱등).
        기록은 추적기 ``record_use``(음성·클릭과 같은 경로): ? 구간이면 재사용으로 보고 통찰을 추론하며, 그때
        결과에 ``reused: True`` 와 추론된 ``cosmic`` 이 붙는다.
        undo=True: (target, spell) 의 마지막 기록을 취소. 해석 실패 시 이 허브가 마지막으로 기록한 것을 취소.
        재사용이 만든 기록이면 추적기 ``undo`` 가 재사용 전 상태(직전 기록·통찰)까지 되돌린다.
        """
        tr = self.spells
        s = self.state
        if tr is None or not hasattr(tr, "mark_used"):
            return {"status": "unavailable", "reason": "주문 추적기 미로드"}
        if s is None:
            return {"status": "unavailable", "reason": "게임 상태 없음"}
        try:
            from coach.live.spells import josa_iga, normalize_spell, SPELL_KO
        except Exception:
            normalize_spell, SPELL_KO = (lambda x: x), {}
            josa_iga = lambda w: f"{w}이(가)"  # noqa: E731 — 조사 도우미가 없으면 예전 문구 그대로
        now = s.game_time
        p = self.resolve_player(target)
        key = normalize_spell(spell) if spell else None
        with self._lock:
            if undo:
                if p is not None and key:
                    k = (p.riot_id, key)
                elif self._mark_log:
                    k = self._mark_log[-1]
                else:
                    return {"status": "nothing_to_undo"}
                ok = bool(tr.undo(*k))
                if k in self._mark_log:
                    self._mark_log.remove(k)
                self._recent_marks.pop(k, None)
                return {"status": "undone" if ok else "nothing_to_undo",
                        "target": tr.label(k[0]) if hasattr(tr, "label") else k[0],
                        "spell": SPELL_KO.get(k[1], k[1])}
            if p is None:
                return {"status": "error", "reason": f"대상 '{target}' 을 찾지 못함"}
            if not key:
                return {"status": "error", "reason": f"주문 '{spell}' 을 해석하지 못함"}
            if p.summoner_spells and any(p.summoner_spells) and key not in p.summoner_spells:
                return {"status": "error", "reason": f"{p.champion}에게는 {josa_iga(SPELL_KO.get(key, key))} 없음"}
            k = (p.riot_id, key)
            last = self._recent_marks.get(k)
            if last is not None and abs(now - last) < SPELL_MARK_DEDUPE_S:
                return {"status": "already_marked", "at": _summary.mmss(last)}
            # 음성·클릭과 같은 기록 경로: ? 구간이면 재사용으로 보고 통찰을 추론한다(스펙 §6.3).
            # record_use 가 없는 추적기(가짜 등)는 예전처럼 mark_used.
            if hasattr(tr, "record_use"):
                how = tr.record_use(p.riot_id, key, now, source="agent")
                st = tr.status(p.riot_id, key, now) if hasattr(tr, "status") else None
            else:
                how, st = "used", tr.mark_used(p.riot_id, key, now, source="agent")
            self._recent_marks[k] = now
            self._mark_log.append(k)
            out = {"status": "marked",
                   "target": tr.label(p.riot_id) if hasattr(tr, "label") else p.champion,
                   "spell": SPELL_KO.get(key, key), "at": _summary.mmss(now),
                   "back_in": _summary.mmss(getattr(st, "remaining", None))}
            if how == "reused":
                out["reused"] = True
                if hasattr(tr, "cosmic"):
                    out["cosmic"] = tr.cosmic(p.riot_id)
            return out

    def spell_click(self, player: str, spell: str) -> dict:
        """오버레이 적 주문 칸 클릭(스펙 §6.3 클릭 규칙) → ``{"status": ..., "label": ...}``.

        player: 오버레이 상태의 적 ``id``(riot_id). spell: 주문 키(변형 키도 정규화).
        status: ``"used"``(준비 상태에서 기록) | ``"reused"``(? 구간 — 직전 사용이 돌아와 있었다고 보고
        통찰을 추론한 뒤 새로 기록) | ``"cancelled"``(숫자 카운트다운 중 = 잘못 누름 → 취소) |
        ``"unavailable"``(추적기·게임 상태 없음, 모르는 플레이어, 그 플레이어에게 없는 주문).
        label: 받기 문장 몸통(한국어, 짧은 구어) — used/reused ``"케이틀린 노플"``, cancelled ``"케이틀린 플 취소"``,
        unavailable ``""``. 앱은 이것을 그대로 받기("오케이, …")에 쓴다.
        기록·취소는 ``mark_spell`` 과 같은 멱등·취소 장부(``_recent_marks``/``_mark_log``)에도 반영해
        /undo·LLM 중복 표시가 클릭과 어긋나지 않게 한다. 예외를 던지지 않는다(추적기 예외 → 경고 로그 + unavailable).
        """
        unavailable = {"status": "unavailable", "label": ""}
        tr = self.spells
        s = self.state
        if tr is None or s is None or not hasattr(tr, "click"):
            return unavailable
        try:
            from coach.live.spells import SPELL_SHORT_KO, normalize_spell
        except Exception:
            return unavailable
        player, spell = str(player or ""), str(spell or "")      # 웹 메시지 값이 이상해도 예외 없이
        key = normalize_spell(spell) if spell else None
        p = s.find_player(player) if player else None
        if p is None or not key:
            return unavailable
        if p.summoner_spells and any(p.summoner_spells) and key not in p.summoner_spells:
            return unavailable
        now = s.game_time
        k = (p.riot_id, key)
        with self._lock:
            try:
                if hasattr(tr, "update_state"):
                    tr.update_state(s)      # 아이템 가속·라벨 최신화(handle_command 와 같은 규약)
                status = tr.click(p.riot_id, key, now)
            except Exception:
                log.warning("spell_click(%s, %s) 실패 — 기록하지 않음", p.riot_id, key, exc_info=True)
                return unavailable
            if status == "cancelled":
                self._recent_marks.pop(k, None)
                if k in self._mark_log:
                    # 가장 최근 같은 기록 하나만 뺀다(그 앞의 기록은 기존 undo 장부 그대로)
                    del self._mark_log[len(self._mark_log) - 1 - self._mark_log[::-1].index(k)]
            else:
                self._recent_marks[k] = now
                self._mark_log.append(k)
        short = SPELL_SHORT_KO.get(key, key)
        if status == "cancelled":
            return {"status": status, "label": f"{p.champion} {short} 취소"}
        return {"status": status, "label": f"{p.champion} 노{short}"}

    # ── 규칙 ──
    def list_rules(self) -> Any:
        """규칙 목록(짧은 dict 리스트: id, enabled, when, say, priority, cooldown, 오류가 있으면 errors)."""
        try:
            raw = _call(self.rules, ("list_rules",))
        except NotAvailable as e:
            return {"status": "unavailable", "reason": str(e)}
        out = []
        for d in raw or []:
            if not isinstance(d, dict):
                continue
            item = {k: d.get(k) for k in ("id", "enabled", "when", "say", "priority", "cooldown") if k in d}
            if d.get("errors"):
                item["errors"] = d["errors"]
            out.append(item)
        return {"status": "ok", "rules": out}

    @staticmethod
    def _to_engine_change(action: str, rule_id: str, rule: Optional[dict]) -> dict:
        """도구 입력 → RuleEngine 변경 형식(coach.live.rules ``_apply_to_raw`` 규약).

        add → op add(전체 규칙), modify → op patch(주어진 필드만 덮어씀: description·tags 등 보존),
        enable/disable/delete → op 그대로. source="llm" 이면 엔진이 priority 0 을 거부한다.
        """
        if action == "add":
            return {"op": "add", "rule": dict(rule or {}, id=rule_id), "source": "llm"}
        if action == "modify":
            return {"op": "patch", "id": rule_id, "patch": dict(rule or {}), "source": "llm"}
        return {"op": action, "id": rule_id, "source": "llm"}

    @staticmethod
    def _compact_dry_run(dry: Any, rule_id: str) -> Any:
        """드라이런 {rule_id: [발화 시각…]} → 횟수 + 대상 규칙의 처음 몇 개 시각(m:ss)."""
        if not isinstance(dry, dict):
            return dry
        out = {"fires_per_rule": {k: len(v) for k, v in sorted(dry.items())}}
        if rule_id in dry:
            out["target_rule_first_fires"] = [_summary.mmss(t) for t in dry[rule_id][:6]]
        return out

    def propose_rule(self, action: str, rule_id: str, rule: Optional[dict], reason: str) -> dict:
        """규칙 변경 제안: 검증 + diff + 드라이런. **파일은 절대 쓰지 않는다**(엔진의 propose_change 는 저장 안 함).

        검증 실패(ok=False)면 제안을 저장하지 않고 오류를 돌려준다. 성공하면 ProposalStore 에 넣고 id 반환.
        """
        if action in ("add", "modify") and not rule:
            return {"status": "invalid", "reason": f"{action} 에는 rule 본문이 필요합니다."}
        if rule is not None and int(rule.get("priority", 1)) < 1:
            return {"status": "invalid", "reason": "priority 0(긴급)은 제안할 수 없습니다. 1~3 을 쓰세요."}
        if self.rules is None:
            return {"status": "unavailable", "reason": "규칙 엔진 미로드"}
        change = self._to_engine_change(action, rule_id, rule)
        try:
            try:
                res = _call(self.rules, ("propose_change",), change, replay=self.dry_run_replay)
            except TypeError:
                res = _call(self.rules, ("propose_change",), change)
        except NotAvailable as e:
            return {"status": "unavailable", "reason": str(e)}
        except Exception as e:
            return {"status": "invalid", "reason": f"{type(e).__name__}: {e}"}
        ok = bool(getattr(res, "ok", True))
        errors = list(getattr(res, "errors", []) or [])
        if not ok:
            return {"status": "invalid", "errors": errors}
        diff = str(getattr(res, "diff", "") or "")
        if len(diff) > 1500:
            diff = diff[:1500] + "\n…(생략)"
        dry = self._compact_dry_run(getattr(res, "dry_run", None), rule_id)
        pid = self.proposals.add({"change": change, "action": action, "rule_id": rule_id, "reason": reason,
                                  "diff": diff, "dry_run": dry})
        return {"status": "proposed", "proposal_id": pid, "diff": diff,
                "dry_run": dry if dry is not None else "리플레이 없음(드라이런 생략)",
                "note": f"아직 적용되지 않았습니다. 사용자가 '승인' 또는 /approve {pid} 를 입력해야 적용됩니다."}

    def approve(self, pid: Optional[str] = None) -> str:
        """**사용자 확인 경로 전용**: 제안 적용(규칙 파일 백업 후 저장). 결과 문장. 에이전트 도구에서는 부르지 않는다."""
        rec = self.proposals.get(pid)
        if rec is None:
            return "승인할 제안이 없습니다." if not pid else f"제안 {pid} 를 찾지 못했습니다."
        try:
            backup = _call(self.rules, ("apply_change",), rec["change"])
        except NotAvailable as e:
            return f"적용 불가: {e}"
        except Exception as e:
            return f"적용 실패({type(e).__name__}: {e}) — 규칙 파일은 바뀌지 않았습니다."
        self.proposals.pop(rec["id"])
        extra = f" (백업: {backup})" if backup else ""
        return f"규칙 변경 {rec['id']} 적용 완료: {rec['action']} {rec['rule_id']}{extra}"

    def reject(self, pid: Optional[str] = None) -> str:
        """제안 폐기(사용자 경로)."""
        rec = self.proposals.get(pid)
        if rec is None:
            return "거절할 제안이 없습니다."
        self.proposals.pop(rec["id"])
        return f"제안 {rec['id']} 를 폐기했습니다."

    # ── 킬각 ──
    def estimate_kill(self, target: str) -> dict:
        """킬각 추정(threat 모듈 위임). 모듈 없으면 unavailable."""
        if self.threat_fn is None:
            return {"status": "unavailable", "reason": "킬각 모듈 미로드"}
        p = self.resolve_player(target)
        if p is None:
            return {"status": "error", "reason": f"대상 '{target}' 을 찾지 못함"}
        try:
            return {"status": "ok", "target": p.champion, "result": _jsonable(self.threat_fn(self.state, p))}
        except Exception as e:
            return {"status": "error", "reason": f"{type(e).__name__}: {e}"}


# ─────────────────────────────── 디스패치 ───────────────────────────────
def _validate(name: str, args: Any) -> Optional[str]:
    """스키마 최소 검증(strict 가 서버에서 보장하지만 FakeClient·폴백 모델 대비). 오류 문장 또는 None."""
    schema = next((t["input_schema"] for t in TOOL_SCHEMAS if t["name"] == name), None)
    if schema is None:
        return f"unknown tool {name}"
    if not isinstance(args, dict):
        return "input must be an object"
    props = schema["properties"]
    extra = set(args) - set(props)
    if extra:
        return f"unexpected keys {sorted(extra)}"
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        return f"missing keys {missing}"
    for k, spec in props.items():
        v = args.get(k)
        typ = spec.get("type")
        if typ == "string" and not isinstance(v, str):
            return f"{k} must be string"
        if typ == "integer" and (not isinstance(v, int) or isinstance(v, bool)):
            return f"{k} must be integer"
        if typ == "boolean" and not isinstance(v, bool):
            return f"{k} must be boolean"
        if "enum" in spec and v not in spec["enum"]:
            return f"{k} must be one of {spec['enum']}"
    return None


def dispatch(hub: CoachHub, name: str, args: Any) -> tuple[str, bool]:
    """도구 하나 실행. ``(content_json, is_error)`` 반환. 예외를 밖으로 던지지 않는다."""
    err = _validate(name, args)
    if err:
        return to_json({"error": err}), True
    try:
        if name == "recommend_items":
            n = max(1, min(5, int(args["top_n"])))
            recs = hub.recos()[:n]
            if not recs:
                if hub.reco_request is not None:
                    try:
                        hub.reco_request()
                    except Exception:
                        pass
                return to_json({"status": "pending" if hub.reco_get else "unavailable",
                                "reason": "추천 계산 결과가 아직 없습니다."}), False
            return to_json({"status": "ok", "recommendations": [_summary._reco(r) for r in recs]}), False
        if name == "get_timers":
            t = hub.timers_summary()
            return to_json({"status": "ok", "timers": t} if t is not None
                           else {"status": "unavailable"}), False
        if name == "get_spell_status":
            st = hub.spells_status(args["team"])
            return to_json({"status": "ok", "spells": st} if st is not None
                           else {"status": "unavailable"}), False
        if name == "mark_spell_used":
            return to_json(hub.mark_spell(args["target"], args["spell"], bool(args["undo"]))), False
        if name == "estimate_kill":
            return to_json(hub.estimate_kill(args["target"])), False
        if name == "list_rules":
            return to_json(hub.list_rules()), False
        if name == "propose_rule_change":
            return to_json(hub.propose_rule(args["action"], args["rule_id"], args["rule"], args["reason"])), False
    except Exception as e:  # 도구 내부 오류는 모델에 오류 결과로 돌려준다
        return to_json({"error": f"{type(e).__name__}: {e}"}), True
    return to_json({"error": f"unknown tool {name}"}), True

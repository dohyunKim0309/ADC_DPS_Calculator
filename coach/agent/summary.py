"""상태 요약 빌더 — LLM 사용자 턴에 붙이는 압축 JSON(DESIGN §6: "~600 토큰, 도구가 아니라 주입").

입력은 전부 선택적이다(없으면 해당 섹션을 뺀다). 다른 모듈의 객체를 직접 받지 않고 **이미 꺼낸 dict/리스트**
또는 계약 객체(GameState, Recommendation)를 받는다 — 객체에서 dict 를 꺼내는 일은 ``tools.CoachHub`` 가 한다.

출력 규약:
  · 키는 짧은 영어, 값(챔피언·아이템 이름, 근거 문장)은 클라 언어(보통 한국어) 그대로.
  · ``json.dumps(sort_keys=True, ensure_ascii=False, separators=(",", ":"))`` — 같은 입력이면 같은 바이트.
  · 크기 상한 ``max_tokens``(기본 600, 추정치). 넘치면 덜 중요한 정보부터 잘라낸다(``_TRIM_STEPS``).
  · 숫자는 반올림한다(LLM 이 계산하지 않고 인용만 하도록 — 프롬프트 규칙과 짝).

토큰 추정은 [근사]: ASCII 3.5자 ≈ 1토큰, 비 ASCII(한글) 1자 ≈ 1.3토큰. 실측 토크나이저가 아니므로
상한에 여유를 둔 보수적 추정이다.
"""
from __future__ import annotations

import json
import math
from typing import Any, Iterable, Optional

DEFAULT_MAX_TOKENS = 600
TRINKET_SLOT = 6


def estimate_tokens(text: str) -> int:
    """보수적 토큰 추정([근사]). ASCII 3.5자/토큰, 그 외 1자당 1.3토큰."""
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    other = len(text) - ascii_n
    return int(math.ceil(ascii_n / 3.5 + other * 1.3))


def mmss(seconds: Optional[float]) -> Optional[str]:
    """초 → "m:ss"(None 은 None)."""
    if seconds is None:
        return None
    try:
        s = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return None
    return f"{s // 60}:{s % 60:02d}"


def _r(x: Any, nd: int = 0):
    """숫자 반올림(숫자가 아니면 그대로)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return x
    if nd == 0:
        return int(round(x))
    return round(float(x), nd)


def _items(player, limit: int = 6) -> list:
    """플레이어 아이템 이름(장신구 제외, 앞에서 limit 개)."""
    out = []
    for it in getattr(player, "items", ()) or ():
        if getattr(it, "slot", 0) == TRINKET_SLOT:
            continue
        name = getattr(it, "name", "") or str(getattr(it, "id", ""))
        cnt = getattr(it, "count", 1) or 1
        out.append(f"{name}x{cnt}" if cnt > 1 else name)
    return out[:limit]


def _player(p, with_items: bool = True, item_limit: int = 6) -> dict:
    """PlayerState → 짧은 dict."""
    d = {
        "champ": p.champion,
        "pos": p.position or None,
        "lv": p.level,
        "kda": f"{p.kills}/{p.deaths}/{p.assists}",
        "cs": p.cs,
    }
    if p.is_dead:
        d["dead"] = _r(p.respawn_timer)
    if with_items:
        d["items"] = _items(p, item_limit)
    return {k: v for k, v in d.items() if v is not None}


def _me(state) -> Optional[dict]:
    """내 정보(activePlayer + allPlayers 의 내 항목)."""
    me = getattr(state, "me", None)
    mp = state.me_player() if hasattr(state, "me_player") else None
    if me is None and mp is None:
        return None
    d: dict = {}
    if mp is not None:
        d.update(_player(mp))
    if me is not None:
        d["lv"] = me.level
        d["gold"] = _r(me.current_gold)
        hp = me.hp_pct if hasattr(me, "hp_pct") else None
        if hp is not None:
            d["hp%"] = _r(hp)
    return d


def _finite_or_none(x: Any) -> Any:
    """NaN·inf 실수는 None(키를 빼게), 나머지는 그대로."""
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def _reco(r) -> dict:
    """Recommendation(또는 같은 키의 dict) → 짧은 dict. 숫자는 추천기 값 그대로(반올림만).

    값이 없는 키는 뺀다. mdpg·score 가 NaN(통계 추천 [통계]·[미지원] — 계산하지 않음)이면 그 키도 뺀다 —
    NaN 이 LLM 요약·도구 결과·오버레이로 새지 않게(2026-12-15).
    """
    g = (r.get if isinstance(r, dict) else lambda k, default=None: getattr(r, k, default))
    d = {
        "target": g("target_name"),
        "buy_now": list(g("buy_now_names", None) or g("buy_now_ids", ()) or ()),
        "cost": g("buy_now_cost"),
        "mdpg": _r(_finite_or_none(g("mdpg_now")), 1),
        "score": _r(_finite_or_none(g("score")), 1),
        "tags": list(g("tags", ()) or ()),
        "why": g("reason"),
    }
    dps_now, dps_after = g("dps_now"), g("dps_after")
    if isinstance(dps_now, (int, float)) and isinstance(dps_after, (int, float)) and dps_now > 0:
        d["dps%"] = _r(100.0 * (dps_after - dps_now) / dps_now, 1)
    return {k: v for k, v in d.items() if v not in (None, [], "")}


def _compact_timers(timers: Optional[dict]) -> Optional[dict]:
    """타이머 dict(GameTimers.summary 또는 variables) → {이름: "m:ss" | 값}."""
    if not timers:
        return None
    out = {}
    for k, v in timers.items():
        if isinstance(v, dict) and "seconds" in v:
            v = v.get("mmss") if v.get("mmss") is not None else v.get("seconds")
        elif k.endswith("_in") and isinstance(v, (int, float)) and not isinstance(v, bool):
            v = mmss(v)
        if v is None:
            continue
        out[k.replace("_spawn_in", "").replace("_in", "")] = _r(v) if isinstance(v, float) else v
    return out or None


def build_summary(state, *, timers: Optional[dict] = None, spells: Optional[Any] = None,
                  recos: Optional[Iterable] = None, threat: Optional[Any] = None,
                  vision: Optional[Any] = None, extra: Optional[dict] = None,
                  max_tokens: int = DEFAULT_MAX_TOKENS) -> dict:
    """상태 요약 dict 를 만든다(크기 상한 적용 후).

    Parameters
    ----------
    state : GameState(None 이면 ``{"game": "none"}``).
    timers : ``GameTimers.summary(state)`` 또는 ``variables(state)`` dict.
    spells : 주문 추적기 상태(dict/list, JSON 직렬화 가능해야 함).
    recos : Recommendation 리스트(앞 2개만 씀).
    threat : 킬각 추정 결과(dict, JSON 직렬화 가능).
    vision : 미니맵 인식 결과(dict, 없으면 None — 선택 기능).
    extra : 기타 짧은 플래그(예 {"fight": True}).
    max_tokens : 추정 토큰 상한.
    """
    if state is None:
        return {"game": "none"}
    s: dict = {"t": mmss(state.game_time), "mode": state.game_mode or None}
    me = _me(state)
    if me:
        s["me"] = me
    allies = [p for p in state.allies() if not p.is_me]
    enemies = list(state.enemies())
    if allies:
        s["allies"] = [_player(p) for p in allies]
    if enemies:
        s["enemies"] = [_player(p) for p in enemies]
    t = _compact_timers(timers)
    if t:
        s["timers"] = t
    if spells:
        s["spells"] = spells
    rl = [_reco(r) for r in list(recos or [])[:2]]
    if rl:
        s["reco"] = rl
    if threat:
        s["threat"] = threat
    if vision:
        s["vision"] = vision
    if extra:
        s["flags"] = extra
    s = {k: v for k, v in s.items() if v is not None}
    return _fit(s, max_tokens)


def dumps(summary: dict) -> str:
    """결정적 직렬화(키 정렬, 한글 그대로, 공백 없음)."""
    return json.dumps(summary, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def summary_json(state, **kw) -> str:
    """``build_summary`` + ``dumps``."""
    return dumps(build_summary(state, **kw))


# ── 크기 맞추기 ──
def _drop_key(key):
    """섹션 하나를 지우는 축소 단계."""
    def f(s):
        s.pop(key, None)
    return f


def _strip_items(section: str, keep: int):
    """섹션의 각 플레이어 아이템을 keep 개로 줄이는(0 이면 삭제) 축소 단계."""
    def f(s):
        for p in s.get(section) or []:
            if keep <= 0:
                p.pop("items", None)
            elif "items" in p:
                p["items"] = p["items"][:keep]
    return f


def _reco_n(n: int):
    """추천을 n 개로 줄이고 score 를 빼는 축소 단계."""
    def f(s):
        if "reco" in s:
            s["reco"] = s["reco"][:n]
            for r in s["reco"]:
                r.pop("score", None)
    return f


# 덜 중요한 것부터. 적 정보와 내 상태는 끝까지 남긴다.
_TRIM_STEPS = (
    _strip_items("allies", 0),
    _drop_key("vision"),
    _reco_n(1),
    _strip_items("enemies", 3),
    _drop_key("threat"),
    _drop_key("allies"),
    _drop_key("spells"),
    _strip_items("enemies", 0),
    _drop_key("timers"),
    _drop_key("reco"),
)


def _fit(s: dict, max_tokens: int) -> dict:
    """추정 토큰이 상한 이하가 될 때까지 ``_TRIM_STEPS`` 를 차례로 적용."""
    if estimate_tokens(dumps(s)) <= max_tokens:
        return s
    for step in _TRIM_STEPS:
        step(s)
        if estimate_tokens(dumps(s)) <= max_tokens:
            s["trimmed"] = True
            return s
    s["trimmed"] = True
    return s

"""킬각 공개 API — LLM 도구(`estimate_kill`)·규칙 엔진 변수(`most_dangerous_enemy`, `enemy_combo_pct_max`).

    estimate_kill(state, target, direction="me_vs"|"vs_me"|"both", *, sd=None, my_spec=None,
                  target_hp=None, windows=(2.0, 4.0), n_autos=2) -> dict
    threat_summary(state, sd=None) -> dict          # 규칙 변수 + 적별 콤보 요약
    rule_variables(state, sd=None) -> dict          # rules.py extra 로 넘길 평평한 dict
    threat_fn(state, player) -> dict                # agent.tools.CoachHub(threat_fn=…) 용 어댑터

방향:
  * "me_vs"  내 버스트(adc_sim 엔진, v1 정식): 내가 대상(계산 스탯·현재체력)을 N초 안에 잡나.
  * "vs_me"  적 버스트 근사([Experimental]): 대상의 스킬+평타 콤보가 내 현재 체력의 몇 %인가.

모든 결과는 JSON 직렬화 가능한 dict 이고, 실패는 예외 대신 {"status": "unsupported"|"error", "reason"}.
숫자는 이 모듈이 계산한다(LLM 은 인용만 — DESIGN §6).
"""
from __future__ import annotations

from typing import Iterable

from coach.threat import enemy_burst, my_burst

_POS_ALIASES = {
    "top": "TOP", "탑": "TOP",
    "jungle": "JUNGLE", "jg": "JUNGLE", "정글": "JUNGLE",
    "mid": "MIDDLE", "middle": "MIDDLE", "미드": "MIDDLE",
    "bot": "BOTTOM", "bottom": "BOTTOM", "adc": "BOTTOM", "원딜": "BOTTOM", "바텀": "BOTTOM",
    "support": "UTILITY", "sup": "UTILITY", "utility": "UTILITY", "서폿": "UTILITY", "서포터": "UTILITY",
}

_SD_CACHE: dict = {}


def _static(sd=None):
    """StaticData — 인자 우선, 없으면 latest 를 한 번 로드해 캐시."""
    if sd is not None:
        return sd
    if "sd" not in _SD_CACHE:
        from coach.data.static import StaticData
        _SD_CACHE["sd"] = StaticData.load("latest")  # 커밋된 스냅샷 우선(네트워크는 폴백)
    return _SD_CACHE["sd"]


def _norm(text) -> str:
    try:
        from coach.data.static import normalize_name
        return normalize_name(text)
    except ImportError:  # pragma: no cover
        return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def resolve_enemy(state, target, sd=None):
    """대상 문자열/플레이어 → 적 PlayerState. 이름(riot_id·표시명·키·한글명) 또는 포지션.

    '적 원딜' 처럼 앞에 '적' 이 붙어도 된다. 못 찾으면 None.
    """
    if target is None:
        return None
    if hasattr(target, "champion") and hasattr(target, "level"):
        return target
    text = str(target).strip()
    for prefix in ("적 ", "상대 ", "enemy "):
        if text.lower().startswith(prefix):
            text = text[len(prefix):].strip()
    enemies = list(state.enemies())
    pos = _POS_ALIASES.get(text.lower()) or (text.upper() if text.upper() in
                                             ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY") else None)
    if pos:
        for p in enemies:
            if p.position == pos:
                return p
    key = _norm(text)
    for p in enemies:
        names = {_norm(p.riot_id), _norm(p.riot_id.split("#")[0]), _norm(p.champion),
                 _norm(p.champion_key or "")}
        if sd is not None:
            c = sd.champion(p.champion_key or p.champion)
            if c is not None:
                names |= {_norm(c.name_ko), _norm(c.name_en), _norm(c.key)}
        if key in names:
            return p
    return None


# ── 내 스펙(라이브 상태 → reco.adapter.LiveSimSpec) ───────────────────────
def my_spec_from_state(state, sd):
    """라이브 상태의 '나' → coach.reco.adapter.LiveSimSpec. 미지원 챔피언이면 UnsupportedChampion.

    아이템: sd.adc_key(id) 가 있으면 adc_sim ITEMS 키, 아니면 sd.catalog_name(id) 하위템/근사.
    키스톤: activePlayer.fullRunes.keystone 표시명/id(adapter.resolve_keystone 가 해석).
    """
    from coach.reco import adapter

    builder = getattr(adapter, "spec_from_state", None)
    if callable(builder):  # 어댑터가 공식 변환기를 제공하면 그것을 쓴다
        try:
            return builder(state, sd)
        except TypeError:
            pass
    me = state.me
    mp = state.me_player()
    if me is None or mp is None:
        raise ValueError("activePlayer 없음(관전/리플레이)")
    key = mp.champion_key or mp.champion
    model = adapter.champion_model(key)  # 미지원이면 UnsupportedChampion
    item_keys, comps = [], []
    for iid in mp.item_ids():
        k = sd.adc_key(iid)
        if k is not None:
            if k in ("yuntal", "yuntal25"):
                k = model.yuntal_key
            item_keys.append(k)
            continue
        name = sd.catalog_name(iid)
        if name is not None:
            comps.append(name)
    ks = (me.full_runes or {}).get("keystone") or {}
    keystone = ks.get("displayName") or ks.get("id") if isinstance(ks, dict) else None
    if keystone is not None and adapter.resolve_keystone(keystone) is None:
        keystone = None  # 모델 밖 키스톤 → 룬 없이(결과에 가정 표기)
    abilities = {k: int(v) for k, v in (me.abilities or {}).items() if k in ("Q", "W", "E", "R")}
    return adapter.LiveSimSpec(champion_key=adapter.resolve_champion(key), level=int(me.level),
                               ability_levels=abilities, keystone=keystone,
                               item_keys=tuple(item_keys), component_names=tuple(comps))


def _enemy_target(sd, player) -> dict:
    """적 PlayerState → {hp, armor, mr, bonus_hp, name}. coach.data.stats.target_from_enemy 우선."""
    try:
        from coach.data.stats import target_from_enemy
        t = dict(target_from_enemy(sd, player))
    except ImportError:
        st, _ = enemy_burst.enemy_stats(sd, player.champion_key or player.champion, player.level,
                                        player.item_ids())
        t = {"hp": st["hp"], "armor": st["armor"], "mr": st["mr"], "bonus_hp": None}
    t["name"] = player.champion
    return t


def _me_vs(state, player, sd, my_spec, target_hp, windows) -> dict:
    """내 버스트(엔진) 결과 dict."""
    try:
        spec = my_spec if my_spec is not None else my_spec_from_state(state, sd)
    except Exception as exc:
        return {"status": "unsupported", "reason": f"내 챔피언 시뮬 불가: {type(exc).__name__}: {exc}"}
    tgt = _enemy_target(sd, player)
    if target_hp is not None:
        tgt["current_hp"] = float(target_hp)
    res = my_burst.estimate_my_burst(spec, tgt, windows=windows)
    res["status"] = "ok"
    res["tags"] = ["[엔진]"]
    return res


def _vs_me(state, player, sd, n_autos, my_override) -> dict:
    """적 버스트 근사 결과 dict."""
    my = enemy_burst.my_defense_from_state(getattr(state, "me", None), my_override)
    if my["current_hp"] <= 0:
        return {"status": "error", "reason": "내 체력 정보 없음(activePlayer 필요 또는 my_override)"}
    res = enemy_burst.threat_from_player(player, sd, my, n_autos=n_autos)
    res["status"] = "ok" if res.get("combo_damage") is not None else "unsupported"
    res["tags"] = ["[Experimental]", "[근사]"]
    return res


def estimate_kill(state, target, direction: str = "me_vs", *, sd=None, my_spec=None,
                  target_hp: float | None = None, windows: Iterable[float] = my_burst.DEFAULT_WINDOWS,
                  n_autos: int = enemy_burst.DEFAULT_AUTOS, my_override: dict | None = None) -> dict:
    """킬각 추정 — 공개 진입점.

    state: GameState. target: 적 이름/포지션 문자열 또는 PlayerState.
    direction: "me_vs"(내가 잡나) | "vs_me"(적이 나를 잡나) | "both".
    my_spec: 내 시뮬 스펙(LiveSimSpec | champion factory | Champion). None 이면 상태에서 만든다.
    target_hp: 대상 현재 체력(화면 판독 등). None 이면 풀피 가정.
    my_override: 내 방어 스탯 덮어쓰기 {armor, mr, current_hp, max_hp}(테스트·관전용).
    """
    sd = _static(sd)
    player = resolve_enemy(state, target, sd)
    if player is None:
        return {"status": "error", "reason": f"대상 '{target}' 을 찾지 못함"}
    base = {"target": player.champion, "target_key": player.champion_key, "riot_id": player.riot_id,
            "target_level": player.level, "direction": direction}
    windows = tuple(windows)
    if direction == "me_vs":
        return {**base, **_me_vs(state, player, sd, my_spec, target_hp, windows)}
    if direction == "vs_me":
        return {**base, **_vs_me(state, player, sd, n_autos, my_override)}
    if direction == "both":
        return {**base, "status": "ok",
                "me_vs": _me_vs(state, player, sd, my_spec, target_hp, windows),
                "vs_me": _vs_me(state, player, sd, n_autos, my_override)}
    return {"status": "error", "reason": f"알 수 없는 direction: {direction}"}


def threat_summary(state, sd=None, *, n_autos: int = enemy_burst.DEFAULT_AUTOS,
                   my_override: dict | None = None) -> dict:
    """살아 있는 적 전원의 vs_me 콤보 → 가장 위험한 적·최대 비율. [Experimental]

    반환: {most_dangerous_enemy, most_dangerous_enemy_key, enemy_combo_pct_max, danger_count,
           per_enemy:[{champion, riot_id, pct_of_my_hp, verdict, confidence}…]}
    내 체력 정보가 없으면 값들이 None.
    """
    sd = _static(sd)
    my = enemy_burst.my_defense_from_state(getattr(state, "me", None), my_override)
    out = {"most_dangerous_enemy": None, "most_dangerous_enemy_key": None,
           "enemy_combo_pct_max": None, "danger_count": 0, "per_enemy": []}
    if my["current_hp"] <= 0:
        return out
    rows = []
    for p in state.enemies():
        if p.is_dead:
            continue
        r = enemy_burst.threat_from_player(p, sd, my, n_autos=n_autos)
        if r.get("pct_of_my_hp") is None:
            continue
        rows.append({"champion": p.champion, "champion_key": p.champion_key, "riot_id": p.riot_id,
                     "pct_of_my_hp": r["pct_of_my_hp"], "combo_damage": r["combo_damage"],
                     "verdict": r["verdict"], "confidence": r["confidence"],
                     "supported": r.get("supported", False)})
    rows.sort(key=lambda r: -r["pct_of_my_hp"])
    out["per_enemy"] = rows
    if rows:
        out["most_dangerous_enemy"] = rows[0]["champion"]
        out["most_dangerous_enemy_key"] = rows[0]["champion_key"]
        out["enemy_combo_pct_max"] = rows[0]["pct_of_my_hp"]
        out["danger_count"] = sum(1 for r in rows if r["verdict"] == "위험")
    return out


# 규칙 엔진(live/rules.py) extra 변수 — 이름·설명. rules.py 소유자가 KNOWN_VARIABLES 에 병합하면 된다.
RULE_VARIABLES = {
    "most_dangerous_enemy": "콤보 피해가 내 현재체력 대비 가장 큰 적(표시명) [Experimental]",
    "enemy_combo_pct_max": "그 적의 콤보/내 현재체력 %(100 이상 = 원콤 위험) [Experimental]",
    "enemy_danger_count": "콤보가 내 현재체력 이상인 살아있는 적 수 [Experimental]",
}


def rule_variables(state, sd=None) -> dict:
    """rules.py 의 extra 로 넘길 평평한 dict. 실패 시 None 값(규칙이 조용히 거짓이 되게)."""
    try:
        s = threat_summary(state, sd)
    except Exception:
        return {k: None for k in RULE_VARIABLES}
    return {"most_dangerous_enemy": s["most_dangerous_enemy"],
            "enemy_combo_pct_max": s["enemy_combo_pct_max"],
            "enemy_danger_count": s["danger_count"]}


def threat_fn(state, player, sd=None) -> dict:
    """agent.tools.CoachHub(threat_fn=…) 계약 `(state, target_player) -> dict` 어댑터.

    양방향을 한 번에 돌려준다(LLM 이 '잡을 수 있나/싸워도 되나' 둘 다 답할 수 있게).
    """
    return estimate_kill(state, player, "both", sd=sd)

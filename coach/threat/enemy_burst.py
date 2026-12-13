"""적 버스트 근사 — "이 적(또는 적 콤보)이 나를 죽일 수 있나". [Experimental]

DESIGN §8: 평타 DPS(계산 스탯) + **데이터로 수치를 확보한 스킬만** 근사. 확보 못 한 챔피언/스킬은
'미지원'으로 명시한다(조용히 0 으로 메우지 않는다 — 결과 `unsupported_spells`, `confidence` 로 드러냄).

콤보 정의(기본):  모든 피해 기본 스킬 1회 + 궁 1회(랭크≥1) + 평타 N회(+온힛) + 주문검 1회 + 점화(보유 시).
경감:  내 방어력/마저(라이브 activePlayer championStats) 에 적 관통(물리 관통력·%방관 / 고정·%마관) 적용,
       adc_sim.engine.calculate_mitigation 과 같은 식: eff = 저항×(1−%관통) − 고정관통 (0 하한).

수치 출처:
  * 스킬: coach/threat/spell_table.json (CDragon bin 계산식 → 선형 근사, build_spell_table.py 로 생성)
  * 적 스탯: coach.data.stats.champion_stats(있으면) → 없으면 아래 `_fallback_stats`(DDragon 기본+성장+아이템 합)
  * 온힛 아이템: `ONHIT_ITEMS` 근사표([근사], 스택·발동 조건 단순화)

알려진 한계([Hypothesis]): 적 스킬 랭크는 레벨로 추정(궁 6/11/16, 피해 큰 스킬 선마), 재시전·다단히트·
패시브(처형·스택)·스킬 증폭 아이템(대부분)·적 룬(감전·정복자 등)·내 방어막/회복은 미반영.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from coach.threat.spell_extract import compact_value

TABLE_PATH = Path(__file__).resolve().parent / "spell_table.json"

DEFAULT_AUTOS = 2
VERDICT_DANGER = 1.0     # 콤보 ≥ 내 현재 체력 100% → 위험
VERDICT_CAUTION = 0.6    # ≥ 60% → 주의
AS_CAP = 2.5             # [Hypothesis] 기본 공속 상한(예외 챔피언 무시)
EXPERIMENTAL_CEILING = 0.7  # 근사 모델 자체의 신뢰도 상한

# 온힛/주문검 근사표 — DDragon item id → 효과. [근사] 값은 adc_sim 동작 클래스·위키 기준 단순화.
#   per_hit: 평타마다 (type, const, {stat: coef}) / my_hp_pct: 내 현재체력 비례(몰왕) — 원거리/근접 분기
#   once: 콤보당 1회(주문검류).
ONHIT_ITEMS = {
    3153: {"name": "BotRK", "my_current_hp_pct": {"ranged": 0.06, "melee": 0.09}, "type": "physical"},
    3091: {"name": "Wit's End", "per_hit": ("magic", 45.0, {})},
    3115: {"name": "Nashor's Tooth", "per_hit": ("magic", 15.0, {"ap": 0.15})},
    3124: {"name": "Guinsoo's Rageblade", "per_hit": ("magic", 30.0, {})},
    3302: {"name": "Terminus", "per_hit": ("magic", 30.0, {})},
    6672: {"name": "Kraken Slayer", "per_hit": ("physical", 50.0, {})},  # 3타 발동 평균 [Hypothesis]
    1043: {"name": "Recurve Bow", "per_hit": ("physical", 15.0, {})},
    3078: {"name": "Trinity Force", "once": ("physical", 0.0, {"base_ad": 2.0})},
    3057: {"name": "Sheen", "once": ("physical", 0.0, {"base_ad": 1.0})},
    3508: {"name": "Essence Reaver", "once": ("physical", 0.0, {"base_ad": 1.0, "bonus_ad": 0.4})},
    3100: {"name": "Lich Bane", "once": ("magic", 0.0, {"base_ad": 0.75, "ap": 0.45})},
    2510: {"name": "Dusk and Dawn", "once": ("magic", 0.0, {"base_ad": 0.75, "ap": 0.10})},
}
RABADON_ID = 3089
SPELLBLADE_IDS = (3078, 3057, 3508, 3100, 2510)
IGNITE_KEYS = ("SummonerDot",)
# 다단히트·재시전 스킬의 '1회 시전 = 여러 타' 보정(최소 타수). 표 추출은 1타분만 잡으므로 유명 사례만
# 손으로 보정한다. [Hypothesis] 값은 위키 기억 기반 최소 타수(신드라 R 구체 3개, 아리 R 3회 돌진).
HIT_MULTIPLIERS = {
    ("Syndra", "R"): 3,
    ("Ahri", "R"): 3,
}
PER_ATTACK_MIN_CD = 2.0  # 평타당 효과는 쿨이 이 값 이상일 때만 '강화 평타 1회'로 콤보에 넣는다 [Hypothesis]


def _canonical_key(table: dict, champ_key: str | None) -> str | None:
    """표의 정식 키(대소문자 보정). 못 찾으면 입력 그대로."""
    champ = lookup_champion(table, champ_key)
    if champ is None:
        return champ_key
    for key, val in (table.get("champions") or {}).items():
        if val is champ:
            return key
    return champ_key


def lookup_champion(table: dict, champ_key: str | None) -> dict | None:
    """spell_table 에서 챔피언 항목 찾기 — DDragon 키 정확 일치 → 대소문자·구두점 무시 일치.

    라이브 파서가 rawChampionName 폴백으로 'Kaisa' 처럼 대소문자가 다른 키를 줄 수 있다.
    """
    champs = table.get("champions") or {}
    if not champ_key:
        return None
    if champ_key in champs:
        return champs[champ_key]
    want = "".join(ch for ch in str(champ_key).lower() if ch.isalnum())
    for key, val in champs.items():
        if "".join(ch for ch in key.lower() if ch.isalnum()) == want:
            return val
        if "".join(ch for ch in str(val.get("name", "")).lower() if ch.isalnum()) == want:
            return val
    return None


@lru_cache(maxsize=1)
def load_spell_table(path: str | None = None) -> dict:
    """spell_table.json 로드(캐시). 없으면 빈 표 — 모든 챔피언이 '미지원'이 된다."""
    p = Path(path) if path else TABLE_PATH
    if not p.exists():
        return {"meta": {}, "champions": {}}
    return json.loads(p.read_text(encoding="utf-8"))


# ── 스탯 ────────────────────────────────────────────────────────────────
_ALIASES = {
    "ad": ("ad", "total_ad", "attack_damage", "attackDamage"),
    "base_ad": ("base_ad",),
    "bonus_ad": ("bonus_ad",),
    "ap": ("ap", "total_ap", "ability_power", "abilityPower"),
    "armor": ("armor", "total_armor"),
    "mr": ("mr", "magic_resist", "total_mr", "magicResist"),
    "hp": ("hp", "max_hp", "total_hp", "maxHealth"),
    "bonus_hp": ("bonus_hp",),
    "bonus_armor": ("bonus_armor",),
    "bonus_mr": ("bonus_mr",),
    "attack_speed": ("attack_speed", "total_as", "attackSpeed", "as_total"),
    "crit": ("crit", "crit_chance", "critChance"),
    "crit_damage": ("crit_damage", "crit_damage_mult", "critDamage"),
    "lethality": ("lethality", "physicalLethality"),
    "armor_pen_percent": ("armor_pen_percent",),
    "magic_pen_flat": ("magic_pen_flat", "magicPenetrationFlat"),
    "magic_pen_percent": ("magic_pen_percent",),
    "attack_range": ("attack_range", "range", "attackRange"),
}


def normalize_stats(raw: dict) -> dict:
    """여러 출처(coach.data.stats / fallback / 테스트)의 스탯 dict 를 내부 키로 맞춘다.

    base_ad/bonus_ad 가 하나만 있으면 ad 로 나머지를 채운다. crit_damage 는 치명타 배수
    (adc_sim 규약 2.0 + add_crit_damage). 퍼센트 값이 1 초과(예 crit 25)면 /100 으로 본다.
    """
    out = {}
    for key, names in _ALIASES.items():
        for n in names:
            if n in raw and raw[n] is not None:
                out[key] = float(raw[n])
                break
    for k in ("crit", "armor_pen_percent", "magic_pen_percent"):
        if out.get(k, 0.0) > 1.0:
            out[k] /= 100.0
    if "ad" in out:
        if "base_ad" in out and "bonus_ad" not in out:
            out["bonus_ad"] = out["ad"] - out["base_ad"]
        elif "bonus_ad" in out and "base_ad" not in out:
            out["base_ad"] = out["ad"] - out["bonus_ad"]
    elif "base_ad" in out:
        out["ad"] = out["base_ad"] + out.get("bonus_ad", 0.0)
    out.setdefault("crit_damage", 2.0 + float(raw.get("add_crit_damage", 0.0) or 0.0))
    for k in ("ad", "base_ad", "bonus_ad", "ap", "armor", "mr", "hp", "bonus_hp", "crit",
              "lethality", "armor_pen_percent", "magic_pen_flat", "magic_pen_percent"):
        out.setdefault(k, 0.0)
    out.setdefault("attack_speed", 0.65)
    out.setdefault("attack_range", 500.0)
    return out


def _fallback_stats(sd, champ_key: str, level: int, item_ids) -> dict:
    """coach.data.stats 가 없을 때의 최소 계산: DDragon 기본+성장(adc_sim.growth) + 아이템 스탯 합.

    관통은 adc_sim add_item 과 같은 곱연산 합성. 공속 = 기본 + as_ratio×(성장+아이템), 상한 AS_CAP.
    """
    from adc_sim.growth import growth_at_level, stat_at_level

    c = sd.champion(champ_key)
    if c is None:
        raise KeyError(champ_key)
    tot = {"ad": 0.0, "ap": 0.0, "as": 0.0, "crit": 0.0, "add_crit_damage": 0.0, "lethality": 0.0,
           "hp": 0.0, "armor": 0.0, "mr": 0.0, "magic_pen_flat": 0.0}
    apen = mpen = 0.0
    rabadon = False
    for iid in item_ids or ():
        it = sd.get_item(iid)
        if it is None:
            continue
        rabadon = rabadon or iid == RABADON_ID
        for k in tot:
            tot[k] += float(it.stats.get(k, 0.0))
        apen = 1 - (1 - apen) * (1 - float(it.stats.get("armor_pen_percent", 0.0)))
        mpen = 1 - (1 - mpen) * (1 - float(it.stats.get("magic_pen_percent", 0.0)))
    base_ad = stat_at_level(c.ad, c.ad_growth, level)
    bonus_as = growth_at_level(c.as_growth / 100.0, level) + tot["as"]
    ap = tot["ap"] * (1.3 if rabadon else 1.0)  # [근사] 라바돈 패시브만 반영
    return {
        "base_ad": base_ad, "bonus_ad": tot["ad"], "ad": base_ad + tot["ad"], "ap": ap,
        "hp": stat_at_level(c.hp, c.hp_growth, level) + tot["hp"], "bonus_hp": tot["hp"],
        "armor": stat_at_level(c.armor, c.armor_growth, level) + tot["armor"],
        "mr": stat_at_level(c.mr, c.mr_growth, level) + tot["mr"],
        "attack_speed": min(AS_CAP, c.as_base + c.as_ratio * bonus_as),
        "crit": min(1.0, tot["crit"]), "crit_damage": 2.0 + tot["add_crit_damage"],
        "lethality": tot["lethality"], "armor_pen_percent": apen,
        "magic_pen_flat": tot["magic_pen_flat"], "magic_pen_percent": mpen,
        "attack_range": c.attack_range,
    }


def enemy_stats(sd, champ_key: str, level: int, item_ids) -> tuple[dict, str]:
    """적 스탯 계산 → (정규화 스탯, 출처). coach.data.stats.champion_stats 를 우선 사용."""
    try:
        from coach.data.stats import champion_stats  # 병렬 에이전트 소유(계약: totals dict)
    except ImportError:
        champion_stats = None
    if champion_stats is not None:
        try:
            raw = champion_stats(sd, champ_key, level, list(item_ids or ()))
            raw = raw if isinstance(raw, dict) else dict(getattr(raw, "__dict__", {}) or raw)
            stats = normalize_stats(raw)
            # data.stats 가 range 를 안 주면 StaticData 에서 보충
            if "attack_range" not in raw and "range" not in raw:
                c = sd.champion(champ_key)
                if c is not None:
                    stats["attack_range"] = c.attack_range
            return stats, "coach.data.stats"
        except Exception:  # 계약 불일치 시 폴백(결과에 출처 표기)
            pass
    return normalize_stats(_fallback_stats(sd, champ_key, level, item_ids)), "fallback"


# ── 스킬 랭크 추정 ───────────────────────────────────────────────────────
def estimate_ranks(level: int, priority: list[str], max_ranks: dict | None = None) -> dict:
    """레벨 → {Q,W,E,R} 랭크 추정. [Hypothesis]

    궁: 6/11/16 에 1/2/3. 기본기: 1~3레벨에 하나씩 찍고, 이후 priority 순서로 선마.
    기본기 랭크 상한 = min(5, (레벨+1)//2) (실제 레벨업 규칙).
    """
    max_ranks = max_ranks or {}
    level = max(1, min(18, int(level)))
    r = sum(1 for lv in (6, 11, 16) if level >= lv)
    r = min(r, max_ranks.get("R", 3))
    ranks = {"Q": 0, "W": 0, "E": 0, "R": r}
    points = level - r
    cap = min(5, (level + 1) // 2)
    basics = list(priority) + [s for s in ("Q", "W", "E") if s not in priority]
    for s in basics:  # 1~3레벨: 하나씩
        if points <= 0:
            break
        ranks[s] = 1
        points -= 1
    for s in basics:
        lim = min(cap, max_ranks.get(s, 5))
        add = max(0, min(points, lim - ranks[s]))
        ranks[s] += add
        points -= add
    return ranks


# ── 피해 계산 ────────────────────────────────────────────────────────────
def mitigate(raw: float, dtype: str, my: dict, enemy: dict) -> float:
    """원시 피해 → 내가 받는 피해. engine.calculate_mitigation 과 같은 관통·경감 식."""
    if dtype == "true" or raw <= 0:
        return max(0.0, raw)
    if dtype == "physical":
        eff = my["armor"] * (1 - enemy["armor_pen_percent"]) - enemy["lethality"]
    else:
        eff = my["mr"] * (1 - enemy["magic_pen_percent"]) - enemy["magic_pen_flat"]
    eff = max(0.0, eff)
    return raw * 100.0 / (100.0 + eff)


def _pct_basis(kind: str, my: dict) -> float:
    if kind == "max":
        return my["max_hp"]
    if kind == "current":
        return my["current_hp"]
    if kind == "missing":
        return max(0.0, my["max_hp"] - my["current_hp"])
    return 0.0


def spell_raw_damage(entry: dict, rank: int, stats: dict, level: int, my: dict) -> float:
    """spell_table 항목 1개 → 원시 피해(고정 성분 + 내 체력 비례 성분)."""
    if rank <= 0:
        return 0.0
    dmg = compact_value(entry, rank, stats, level)
    for p in entry.get("pct", []) or []:
        dmg += compact_value(p, rank, stats, level) * _pct_basis(p["kind"], my)
    return max(0.0, dmg)


def _lin(const: float, coefs: dict, stats: dict) -> float:
    return const + sum(c * stats.get(k, 0.0) for k, c in coefs.items())


def auto_attack_profile(stats: dict, item_ids, my: dict) -> dict:
    """평타 1회 원시 피해(치명타 기대값 + 온힛) 와 평타 DPS(경감 후)."""
    crit = min(1.0, stats["crit"])
    phys = stats["ad"] * (1 + crit * (stats["crit_damage"] - 1))
    magic = 0.0
    notes = []
    ranged = stats.get("attack_range", 500.0) >= 300.0
    for iid in item_ids or ():
        spec = ONHIT_ITEMS.get(int(iid))
        if not spec:
            continue
        if "per_hit" in spec:
            dtype, const, coefs = spec["per_hit"]
            v = _lin(const, coefs, stats)
            if dtype == "magic":
                magic += v
            else:
                phys += v
            notes.append(spec["name"])
        elif "my_current_hp_pct" in spec:
            phys += spec["my_current_hp_pct"]["ranged" if ranged else "melee"] * my["current_hp"]
            notes.append(spec["name"])
    per_hit = mitigate(phys, "physical", my, stats) + mitigate(magic, "magic", my, stats)
    return {"per_hit": per_hit, "dps": per_hit * stats["attack_speed"],
            "attack_speed": stats["attack_speed"], "onhit_items": notes}


def _spellblade(stats: dict, item_ids, my: dict) -> tuple[float, str | None]:
    """주문검류 중 가장 센 것 1개를 콤보당 1회(공유 쿨이라 중첩 안 함)."""
    best, name = 0.0, None
    for iid in item_ids or ():
        spec = ONHIT_ITEMS.get(int(iid))
        if not spec or "once" not in spec:
            continue
        dtype, const, coefs = spec["once"]
        v = mitigate(_lin(const, coefs, stats), dtype, my, stats)
        if v > best:
            best, name = v, spec["name"]
    return best, name


def my_defense_from_state(me, overrides: dict | None = None) -> dict:
    """ActivePlayerState(또는 dict) → {armor, mr, current_hp, max_hp}. 없으면 overrides 필수."""
    d = {}
    if me is not None:
        st = getattr(me, "stats", None) or (me.get("stats") if isinstance(me, dict) else {}) or {}
        d = {"armor": float(st.get("armor", 0.0)), "mr": float(st.get("magicResist", 0.0)),
             "current_hp": float(getattr(me, "current_health", 0.0) or st.get("currentHealth", 0.0)),
             "max_hp": float(getattr(me, "max_health", 0.0) or st.get("maxHealth", 0.0))}
    if overrides:
        d.update({k: float(v) for k, v in overrides.items() if v is not None})
    for k in ("armor", "mr", "current_hp", "max_hp"):
        d.setdefault(k, 0.0)
    if d["max_hp"] <= 0:
        d["max_hp"] = d["current_hp"]
    return d


def verdict_for(pct: float) -> str:
    """콤보 / 내 현재체력 비율 → '위험' | '주의' | '안전'."""
    if pct >= VERDICT_DANGER:
        return "위험"
    if pct >= VERDICT_CAUTION:
        return "주의"
    return "안전"


def estimate_enemy_combo(champ_key: str, level: int, stats: dict, my: dict, *,
                         item_ids=(), summoner_spells=(), n_autos: int = DEFAULT_AUTOS,
                         include_ult: bool = True, ranks: dict | None = None,
                         table: dict | None = None) -> dict:
    """적 1명의 콤보 피해 근사. [Experimental]

    stats: normalize_stats 형식 적 스탯. my: {armor, mr, current_hp, max_hp}.
    ranks: 알면 {Q,W,E,R} 직접, 없으면 estimate_ranks(피해 큰 기본기 선마).
    반환: {combo_damage, pct_of_my_hp, verdict, confidence, included:[…], unsupported_spells:[…], …}
    """
    table = table if table is not None else load_spell_table()
    champ = lookup_champion(table, champ_key)
    champ_key_canon = _canonical_key(table, champ_key)
    spells = (champ or {}).get("spells", [])
    ok = {s["slot"]: s for s in spells if s.get("status") == "ok"}
    unsupported = [f'{s["slot"]}({s.get("reason", s.get("status"))})' for s in spells
                   if s.get("status") == "unsupported"]
    damaging = [s for s in spells if s.get("status") in ("ok", "unsupported")]

    if ranks is None:
        prio = sorted((s for s in ("Q", "W", "E") if s in ok),
                      key=lambda s: -spell_raw_damage(ok[s], 5, stats, level, my))
        ranks = estimate_ranks(level, prio, {s["slot"]: s.get("ranks", 5) for s in spells if "ranks" in s})
        rank_note = "랭크 레벨 추정(피해 큰 기본기 선마, 궁 6/11/16)"
    else:
        rank_note = "랭크 입력값"

    included, excluded, total = [], [], 0.0
    by_type = {"physical": 0.0, "magic": 0.0, "true": 0.0}
    penalty = 1.0
    for slot in ("Q", "W", "E", "R"):
        s = ok.get(slot)
        if s is None:
            continue
        if slot == "R" and not include_ult:
            continue
        rank = int(ranks.get(slot, 0))
        flags = s.get("flags", [])
        if rank <= 0:
            continue
        if "per_second" in flags:
            excluded.append({"slot": slot, "reason": "지속 피해(초당) — 지속시간 미상"})
            continue
        if "per_attack" in flags and max(s.get("cooldown") or [0.0]) < PER_ATTACK_MIN_CD:
            # 쿨이 거의 없는 평타당 효과 = 토글/패시브(징크스 Q 로켓, 베인 W …) — 평타 성분이라 제외
            excluded.append({"slot": slot, "reason": "평타당 효과(토글/패시브)"})
            continue
        hits = HIT_MULTIPLIERS.get((champ_key_canon, slot), 1)
        raw = spell_raw_damage(s, rank, stats, level, my) * hits
        dmg = mitigate(raw, s["damage_type"], my, stats)
        if hits > 1:
            flags = list(flags) + [f"x{hits}_hits"]
        total += dmg
        by_type[s["damage_type"]] += dmg
        if "multi_span" in flags:
            penalty *= 0.95
        if "per_attack" in flags:
            penalty *= 0.9
        included.append({"slot": slot, "name": s.get("name"), "rank": rank,
                         "type": s["damage_type"], "damage": round(dmg, 1), "flags": flags})

    aa = auto_attack_profile(stats, item_ids, my)
    autos = aa["per_hit"] * max(0, int(n_autos))
    total += autos
    by_type["physical"] += autos  # 온힛 마법 포함 근사 — 유형 분해는 표시용
    sb, sb_name = _spellblade(stats, item_ids, my)
    total += sb
    ignite = 0.0
    if any(k in IGNITE_KEYS for k in (summoner_spells or ())):
        ignite = 70.0 + 20.0 * max(1, min(18, int(level)))  # 5초 전체 [Hypothesis]
        total += ignite
        by_type["true"] += ignite

    cur = max(my["current_hp"], 1e-9)
    pct = total / cur
    if champ is None:
        coverage = 0.0
    elif damaging:
        coverage = len([s for s in damaging if s["status"] == "ok"]) / len(damaging)
    else:
        coverage = 1.0
    confidence = round(EXPERIMENTAL_CEILING * coverage * penalty, 2)
    label = "중간" if confidence >= 0.5 else ("낮음" if confidence >= 0.25 else "매우 낮음")
    return {
        "champion": champ_key,
        "level": level,
        "combo_damage": round(total, 1),
        "pct_of_my_hp": round(pct * 100.0, 1),
        "verdict": verdict_for(pct),
        "confidence": confidence,
        "confidence_label": label,
        "included": included,
        "autos": {"count": int(n_autos), "damage": round(autos, 1), "per_hit": round(aa["per_hit"], 1),
                  "aa_dps": round(aa["dps"], 1), "onhit_items": aa["onhit_items"]},
        "spellblade": {"item": sb_name, "damage": round(sb, 1)} if sb_name else None,
        "ignite": round(ignite, 1) if ignite else None,
        "by_type": {k: round(v, 1) for k, v in by_type.items()},
        "ranks": ranks,
        "excluded_spells": excluded,
        "unsupported_spells": unsupported,
        "supported": champ is not None and bool(ok),
        "assumptions": [rank_note, "스킬 1회씩·전부 적중", "적 룬·스킬 증폭·내 방어막/회복 미반영",
                        "[Experimental] CDragon 계산식 자동 추출"],
    }


def threat_from_player(player, sd, my: dict, **kw) -> dict:
    """PlayerState(적) + StaticData + 내 방어 → estimate_enemy_combo 결과(+riot_id)."""
    key = getattr(player, "champion_key", None) or getattr(player, "champion", "")
    items = player.item_ids() if hasattr(player, "item_ids") else ()
    try:
        stats, src = enemy_stats(sd, key, player.level, items)
    except Exception as exc:  # 챔피언 해석 실패
        return {"champion": key, "riot_id": getattr(player, "riot_id", ""), "supported": False,
                "verdict": "미지원", "error": f"stats: {exc}", "combo_damage": None,
                "pct_of_my_hp": None, "confidence": 0.0}
    res = estimate_enemy_combo(key, player.level, stats, my, item_ids=items,
                               summoner_spells=getattr(player, "summoner_spells", ()), **kw)
    res["riot_id"] = getattr(player, "riot_id", "")
    res["stats_source"] = src
    if not res["supported"]:
        res["assumptions"].append("스킬 데이터 미지원 — 평타만 계산")
    return res


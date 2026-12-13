"""챔피언 총 스탯 계산(레벨 성장 + 아이템) 과 적 → adc_sim 타깃 dict 변환.

· 레벨 성장은 **반드시 `adc_sim.growth`** 를 거친다(라이엇 곡선 g×(n−1)×(0.7025+0.0175(n−1))).
· 아이템 스탯은 **현재 패치 스냅샷**(DDragon 설명문 스탯) 값을 쓴다 — adc_sim ITEMS 수치가 아니다.
  둘의 차이는 `coach.data.item_map.numeric_diffs` 로 본다.
· 합성 규칙은 adc_sim `Champion.add_item` 과 같다: 치명타 100% 캡, %방관·%마관은 곱연산 합성,
  공속 = 기본공속 + 공속계수 × (성장% + 아이템% + extra%).
· 모델 밖 기여(룬 파편, 과잉성장, 스택형 패시브, 용 영혼, 장로 등)는 계산하지 않는다.
  호출자가 `extra` 로 넣는다 — **[Hypothesis] 호출자가 추정한 값이며 이 모듈은 검증하지 않는다.**
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from adc_sim.growth import growth_at_level, stat_at_level
from adc_sim.simulations.target_archetypes import BONUS_HP_BASELINE

# adc_sim Champion.current_attack_speed 와 같은 상한(엔진 의도값 3.0 — CLAUDE.md Jinx 항목 참조).
# [Hypothesis] 실제 게임 기본 상한은 2.5(일부 챔피언·효과로 해제)라 표시용으로는 uncapped 도 같이 준다.
AS_CAP = 3.0

# extra 로 받을 수 있는 키(정규화 아이템 스탯 키와 동일 단위). 모르는 키는 그대로 무시하지 않고 오류.
EXTRA_KEYS = frozenset({
    "ad", "ap", "as", "crit", "add_crit_damage", "armor_pen_percent", "lethality",
    "magic_pen_flat", "magic_pen_percent", "cdr", "mana", "mr", "armor", "hp", "ms",
    "ms_percent", "lifesteal", "omnivamp",
})


def _slow_ms(raw: float) -> float:
    """이동 속도 소프트캡(라이엇 공식): 415 초과분 ×0.8, 490 초과분 ×0.5."""
    if raw > 490:
        return raw * 0.5 + 230
    if raw > 415:
        return raw * 0.8 + 83
    return raw


def _iter_item_ids(item_ids) -> list[int]:
    """item_ids 를 id 리스트로 펼친다. int / "id" / (.id, .count) 객체 / {"id","count"} dict 지원."""
    out: list[int] = []
    for x in item_ids or ():
        if isinstance(x, Mapping):
            out += [int(x.get("id", x.get("itemID")))] * int(x.get("count", 1) or 1)
        elif hasattr(x, "id"):
            out += [int(x.id)] * int(getattr(x, "count", 1) or 1)
        else:
            out.append(int(x))
    return out


def item_stat_totals(sd, item_ids) -> tuple[dict, list[int]]:
    """아이템 스탯 합(%관통은 곱연산 합성). 반환: (합계 dict, 스냅샷에 없는 id 목록)."""
    tot: dict[str, float] = {}
    unknown: list[int] = []
    for iid in _iter_item_ids(item_ids):
        it = sd.get_item(iid)
        if it is None:
            unknown.append(iid)
            continue
        for k, v in it.stats.items():
            if k in ("armor_pen_percent", "magic_pen_percent"):
                tot[k] = 1 - (1 - tot.get(k, 0.0)) * (1 - v)
            else:
                tot[k] = tot.get(k, 0.0) + v
    return tot, unknown


def champion_stats(sd, champ_key, level: int, item_ids: Iterable = (), *,
                   extra: Mapping[str, float] | None = None) -> dict:
    """챔피언 `champ_key`(키/이름/숫자 id) 의 레벨 `level` + 아이템 총 스탯.

    extra: 모델 밖 추가 스탯(룬 파편 등, EXTRA_KEYS 단위) — [Hypothesis] 호출자 추정치.
    반환 dict 키: level, hp, bonus_hp, armor, bonus_armor, mr, bonus_mr, ad, base_ad, bonus_ad, ap,
      attack_speed(AS_CAP 적용), attack_speed_uncapped, bonus_as(소수), crit, add_crit_damage,
      lethality, armor_pen_percent, magic_pen_flat, magic_pen_percent, ability_haste, ms, mana,
      lifesteal, omnivamp, attack_range, unknown_item_ids.
    """
    champ = sd.champion(champ_key)
    if champ is None:
        raise KeyError(f"알 수 없는 챔피언: {champ_key!r}")
    level = max(1, min(18, int(level)))
    extra = dict(extra or {})
    bad = set(extra) - EXTRA_KEYS
    if bad:
        raise ValueError(f"extra 에 모르는 키: {sorted(bad)} (가능: {sorted(EXTRA_KEYS)})")

    items, unknown = item_stat_totals(sd, item_ids)

    def add(k):
        """아이템 + extra 합산(관통 %는 곱연산)."""
        if k in ("armor_pen_percent", "magic_pen_percent"):
            return 1 - (1 - items.get(k, 0.0)) * (1 - extra.get(k, 0.0))
        return items.get(k, 0.0) + extra.get(k, 0.0)

    base_hp = stat_at_level(champ.hp, champ.hp_growth, level)
    base_armor = stat_at_level(champ.armor, champ.armor_growth, level)
    base_mr = stat_at_level(champ.mr, champ.mr_growth, level)
    base_ad = stat_at_level(champ.ad, champ.ad_growth, level)
    base_mana = stat_at_level(champ.mp, champ.mp_growth, level)
    # 레벨 성장 공속(%)도 같은 곡선 — adc_sim Champion.get_total_bonus_as_percent 와 동일.
    bonus_as = growth_at_level(champ.as_growth, level) / 100.0 + add("as")
    as_uncapped = champ.as_base + champ.as_ratio * bonus_as
    ms_raw = (champ.ms + add("ms")) * (1 + add("ms_percent"))

    return {
        "champion_key": champ.key,
        "level": level,
        "hp": base_hp + add("hp"),
        "bonus_hp": add("hp"),
        "armor": base_armor + add("armor"),
        "bonus_armor": add("armor"),
        "mr": base_mr + add("mr"),
        "bonus_mr": add("mr"),
        "ad": base_ad + add("ad"),
        "base_ad": base_ad,
        "bonus_ad": add("ad"),
        "ap": add("ap"),
        "attack_speed": min(as_uncapped, AS_CAP),
        "attack_speed_uncapped": as_uncapped,
        "bonus_as": bonus_as,
        "crit": min(1.0, add("crit")),
        "add_crit_damage": add("add_crit_damage"),
        "lethality": add("lethality"),
        "armor_pen_percent": add("armor_pen_percent"),
        "magic_pen_flat": add("magic_pen_flat"),
        "magic_pen_percent": add("magic_pen_percent"),
        "ability_haste": add("cdr"),
        "ms": _slow_ms(ms_raw),
        "mana": base_mana + add("mana"),
        "lifesteal": add("lifesteal"),
        "omnivamp": add("omnivamp"),
        "attack_range": champ.attack_range,
        "unknown_item_ids": unknown,
    }


def _field(obj, *names, default=None):
    """dataclass/객체 속성 또는 dict 키에서 첫 번째로 존재하는 값을 꺼낸다."""
    for n in names:
        if isinstance(obj, Mapping) and n in obj:
            return obj[n]
        if not isinstance(obj, Mapping) and hasattr(obj, n):
            return getattr(obj, n)
    return default


def target_from_enemy(sd, player_state_like, *, extra: Mapping[str, float] | None = None,
                      bonus_hp_rule: str = "adc_sim") -> dict:
    """적 PlayerState(또는 같은 필드의 dict) → adc_sim 타깃 dict `{hp, armor, mr, bonus_hp}`.

    adc_sim 시뮬의 `build_target_for_core` 가 `Target(hp, armor, magic_resist=mr, bonus_hp)` 로
    쓰는 모양과 같다(`target_archetypes.core_target_stats` 와 같은 키 + bonus_hp).
    필드: champion_key(없으면 champion 표시명으로 해석), level, items(ItemSlot 또는 id).

    bonus_hp_rule:
      "adc_sim"(기본) — 전 챔피언 공통 규약 `max(0, hp − 1600)`(사용자 확정 2026-08-31,
                        target_archetypes.BONUS_HP_BASELINE). 기존 시뮬 결과와 같은 잣대.
      "true"          — 실제 추가 체력(아이템+extra). 실 게임의 거인 학살자 판정에 더 가깝다.
    반환 dict 에는 참고용으로 level, champion_key, bonus_hp_true 도 들어 있다.
    """
    key = _field(player_state_like, "champion_key") or _field(player_state_like, "champion",
                                                              "championName")
    champ = sd.champion(key) if key else None
    if champ is None:
        raise KeyError(f"적 챔피언을 해석할 수 없음: {key!r}")
    level = int(_field(player_state_like, "level", default=1) or 1)
    items = _field(player_state_like, "items", default=()) or ()
    st = champion_stats(sd, champ.key, level, items, extra=extra)
    hp = st["hp"]
    if bonus_hp_rule == "adc_sim":
        bonus = max(0.0, hp - BONUS_HP_BASELINE)
    elif bonus_hp_rule == "true":
        bonus = st["bonus_hp"]
    else:
        raise ValueError(f"bonus_hp_rule 은 'adc_sim' | 'true': {bonus_hp_rule!r}")
    return {"hp": hp, "armor": st["armor"], "mr": st["mr"], "bonus_hp": bonus,
            "bonus_hp_true": st["bonus_hp"], "level": level, "champion_key": champ.key}

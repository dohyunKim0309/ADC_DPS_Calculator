# -*- coding: utf-8 -*-
"""트리스타나 전용 시뮬 — 1~5코어 receding-horizon(하프 코어 포함) + 메타 빌드 비교.

실행: `python -m adc_sim.simulations.tristana [target=dealer|bruiser|tank] [gamma]`
      (repo 루트, 표만 출력 — 헤드리스 안전)

규약은 유나라·카이사 탐색기와 같다(사용자 확정 2026-11-19):
  · 타깃 = `target_archetypes`(딜러/브루저/탱커), 하프 구간은 인접 코어 선형 보간.
  · **단일 대상만** — 적 수 축 없음(트리스타나는 1명만 의미 있다는 사용자 판단).
  · 시작 패키지 = `ADC_PACKAGES_VIABLE` 4종(피흡 소스 ≥1 → 광전사+도란활+민첩함 제외).
    op.gg 26.23 실전 1위는 그 제외된 조합이지만 프로젝트 규칙을 유지한다.
  · 룬 치명적 속도 + 체력차 극복, 파편 공속 10% + 적응형 AD 5.4.
  · 후보 풀은 AD 아이템만(AP 제외 — 사용자 확정).
  · 메타 빌드(컨트롤) 2종: 윤탈-나보리-무한-도미닉 / 크라켄-나보리-무한-도미닉.
  · W·R 미사용, E 패시브 미모델(`champion.Tristana` 독스트링).
"""
import sys

from adc_sim.champion import Tristana, Target
from adc_sim.data.items_data import ADC_PACKAGES_VIABLE, pen_rule_ok
from adc_sim.data.items_registry import create_item_from_key
from adc_sim.data.recipe_states import half_core_candidates
from adc_sim.engine import run_simulation
from adc_sim.runes import CutDown, LethalTempo
from adc_sim.settings import discount_gamma
from adc_sim.simulations import receding
from adc_sim.simulations.target_archetypes import (
    DEFAULT_ARCHETYPE, TARGET_ARCHETYPES, bonus_hp, core_target_stats, half_target_stats,
)

# ── 타깃 아키타입 (유나라와 같은 규약) ─────────────────────────────────────────
ACTIVE_ARCHETYPE = DEFAULT_ARCHETYPE
CORE_TARGET_STATS = core_target_stats(ACTIVE_ARCHETYPE)


def set_target_archetype(name):
    """활성 타깃 아키타입 교체 — 완성 코어·하프 구간이 함께 바뀐다."""
    global ACTIVE_ARCHETYPE
    stats = core_target_stats(name)
    ACTIVE_ARCHETYPE = name
    CORE_TARGET_STATS.clear()
    CORE_TARGET_STATS.update(stats)
    return ACTIVE_ARCHETYPE


def _target(stats):
    return Target(hp=stats["hp"], armor=stats["armor"], magic_resist=stats["mr"],
                  bonus_hp=bonus_hp(stats["hp"]))


# ── 레벨·스킬 레벨 ─────────────────────────────────────────────────────────
# [Hypothesis H-TRIST-SKILL] 스킬 오더 E 선마 → Q 차선마 → W, 궁 6/11/16 (op.gg 26.23 우선순위 E>Q>W).
#   E: 1·4·5·7·9 레벨, Q: 2·8·10·12·13 레벨 → E5 는 9레벨, Q5 는 13레벨.
E_LEVEL_UPS = (1, 4, 5, 7, 9)
Q_LEVEL_UPS = (2, 8, 10, 12, 13)


def skill_levels(level):
    """챔피언 레벨 → (q_level, e_level)."""
    q = sum(1 for lv in Q_LEVEL_UPS if lv <= level)
    e = sum(1 for lv in E_LEVEL_UPS if lv <= level)
    return max(1, q), max(1, e)


CORE_LEVELS = {1: 9, 2: 11, 3: 13, 4: 15, 5: 17}      # 완성 코어 (유나라·카이사와 같은 표)
HALF_TIER_LEVELS = {1: 8, 2: 10, 3: 12, 4: 14, 5: 16}  # 코어 k 직전 하프

SHARD_AS = 0.10
SHARD_AD = 5.4

PACKAGES = ADC_PACKAGES_VIABLE
DEFAULT_PACKAGE = PACKAGES[0]      # A = 도란검 + 광전사 + 핏빛길

# ── 후보 풀 ────────────────────────────────────────────────────────────────
# 유나라 풀의 AD 쪽 13종 + 나보리·징수의 총(트리 메타). 관통 배타는 pen_rule_ok.
CORE_POOL = [
    "kraken", "yuntal25", "navori", "ie", "ldr", "collector", "c44", "storm", "pd", "runaan",
    "guinsoo", "bot", "terminus", "statikk", "mortal",
]
YUNTAL_MAX_SLOT = 2
CORE1_EXCLUDED = frozenset({"ldr", "mortal"})   # 치확·공속 기반 없는 첫 칸엔 관통템 제외(유나라 규약)
GAMMA = discount_gamma("tristana")
HORIZON = 5
HALF_INCLUDE_LAST_SLOT = False


def _slot_candidates(slot):
    keys = [k for k in CORE_POOL if not (k == "yuntal25" and slot > YUNTAL_MAX_SLOT)]
    if slot == 1:
        keys = [k for k in keys if k not in CORE1_EXCLUDED]
    return keys


CANDIDATES_BY_SLOT = {slot: _slot_candidates(slot) for slot in range(1, HORIZON + 1)}

CONTROL_PATHS = {
    "윤탈-나보리-무한-도미닉": ("yuntal25", "navori", "ie", "ldr"),
    "크라켄-나보리-무한-도미닉": ("kraken", "navori", "ie", "ldr"),
}

ITEM_SHORT = {
    "kraken": "Krk", "yuntal25": "Yun", "navori": "Nav", "ie": "IE", "ldr": "LDR",
    "collector": "Col", "c44": "C44", "storm": "Storm", "pd": "PD", "runaan": "Runaan",
    "guinsoo": "Gui", "bot": "Bot", "terminus": "Term", "statikk": "Statikk", "mortal": "Mortal",
}


def _new_tristana(level):
    q, e = skill_levels(level)
    champ = Tristana(level=level, q_level=q, e_level=e)
    champ.set_rune(LethalTempo())
    champ.set_sub_rune(CutDown())
    return champ


def _equip(champ, items, package, shard_as, shard_ad):
    total = 0
    for item in items:
        total += item.cost
        champ.add_item(item)
    champ.bonus_as_percent += package.get("rune_as", 0.0) + shard_as
    champ.bonus_ad += shard_ad
    champ.rune_lifesteal = package.get("bloodline_lifesteal", 0.0)   # 핏빛길 — 회복 집계에만 쓰인다
    return total


def _start_items(package):
    return [create_item_from_key(package["doran"]), create_item_from_key(package["boots"])]


def simulate_tristana_core_path(core_keys, core_tier, package=DEFAULT_PACKAGE,
                                shard_as=SHARD_AS, shard_ad=SHARD_AD, return_sustain=False):
    """core_keys[:core_tier] 완성 시점 DPS·총 골드(K=2 지속딜).

    윤탈 치명타: 구매한 코어 0% → 다음 코어부터 25% (유나라·베인과 같은 가정).
    """
    keys = list(core_keys[:core_tier])
    champ = _new_tristana(CORE_LEVELS[core_tier])
    items = _start_items(package)
    for idx, key in enumerate(keys, start=1):
        if key == "yuntal25":
            items.append(create_item_from_key(key, yuntal_crit=0.0 if idx == len(keys) else 0.25))
        else:
            items.append(create_item_from_key(key))
    gold = _equip(champ, items, package, shard_as, shard_ad)
    _, dps, _ = run_simulation(champ, _target(CORE_TARGET_STATS[core_tier]),
                               verbose=False, respawn_to_full_kills=2)
    if return_sustain:
        return dps, gold, dict(champ.sustain_metrics)
    return dps, gold


def simulate_tristana_half_tier(done_keys, next_key, comp_names, package=DEFAULT_PACKAGE,
                                shard_as=SHARD_AS, shard_ad=SHARD_AD):
    """done_keys 완성 + next_key 하위템 comp_names 보유 구간의 DPS·총 골드.

    [H-HALF-2] 이미 완성된 윤탈은 25%. 레벨은 HALF_TIER_LEVELS, 타깃은 인접 코어 보간.
    """
    from adc_sim.data.items_registry import create_catalog_item
    k = min(HORIZON, len(done_keys) + 1)
    champ = _new_tristana(HALF_TIER_LEVELS[k])
    items = _start_items(package)
    for key in done_keys:
        items.append(create_item_from_key(key, yuntal_crit=0.25) if key == "yuntal25"
                     else create_item_from_key(key))
    for name in comp_names:
        items.append(create_catalog_item(name, allow_unsupported=True))
    gold = _equip(champ, items, package, shard_as, shard_ad)
    _, dps, _ = run_simulation(champ, _target(half_target_stats(k, ACTIVE_ARCHETYPE)),
                               verbose=False, respawn_to_full_kills=2)
    return dps, gold


class SimCache:
    """(아이템 집합, 윤탈 방금 샀나) 키로 DPS·골드·회복을 메모이즈 — receding 엔진 어댑터."""

    def __init__(self, package=DEFAULT_PACKAGE, shard_as=SHARD_AS, shard_ad=SHARD_AD):
        self.kw = {"package": package, "shard_as": shard_as, "shard_ad": shard_ad}
        self.cache = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _key(items_tuple):
        return tuple(sorted(items_tuple)), bool(items_tuple) and items_tuple[-1] == "yuntal25"

    def _run(self, items_tuple):
        key = self._key(items_tuple)
        if key in self.cache:
            self.hits += 1
            return self.cache[key]
        self.misses += 1
        dps, gold, sustain = simulate_tristana_core_path(
            list(items_tuple), len(items_tuple), return_sustain=True, **self.kw)
        result = (dps, gold, float(sustain.get("total_healing", 0.0)))
        self.cache[key] = result
        return result

    def sim(self, items_tuple):
        dps, gold, _ = self._run(items_tuple)
        return dps, gold

    def healing(self, items_tuple):
        return self._run(items_tuple)[2]

    def sim_half(self, done_tuple, next_key, comp_names):
        return simulate_tristana_half_tier(list(done_tuple), next_key, comp_names, **self.kw)


def _half_component_options(next_key):
    return tuple(names for _cost, names in half_core_candidates(next_key))


def build_spec(gamma=None):
    """공통 receding 엔진용 설정."""
    return receding.RecedingSpec(
        title="Tristana · 하프 티어 포함",
        candidates_by_slot=CANDIDATES_BY_SLOT,
        pen_rule_ok=pen_rule_ok,
        half_options=_half_component_options,
        gamma=GAMMA if gamma is None else gamma,
        item_short=ITEM_SHORT,
        horizon=HORIZON,
        include_last_half=HALF_INCLUDE_LAST_SLOT,
    )


def print_controls(cache, label):
    """메타 빌드 2종의 코어별 DPS·DPG 표."""
    print(f"\n  [메타 빌드 · {label}]")
    for name, path in CONTROL_PATHS.items():
        cells = []
        for tier in range(1, len(path) + 1):
            d, g = cache.sim(path[:tier])
            cells.append(f"{tier}C {d:7.1f}/{g}G DPG {d / (g / 1000):5.1f}")
        print(f"   {name:<16} " + " | ".join(cells))


def main(gamma=None):
    """패키지 4종 각각 receding-horizon 궤적 + 메타 빌드 표."""
    spec = build_spec(gamma)
    print(f"[target] {TARGET_ARCHETYPES[ACTIVE_ARCHETYPE]['label']}({ACTIVE_ARCHETYPE})  γ={spec.gamma}")
    for package in PACKAGES:
        cache = SimCache(package)
        out = receding.solve(spec, cache)
        receding.print_scenario(spec, package["label"], out)
        print_controls(cache, package["label"])


def run_cli(args=None):
    """`target=<아키타입>` 과 γ 숫자를 받는다."""
    cli = list(sys.argv[1:] if args is None else args)
    gamma = None
    for arg in cli:
        if arg.startswith("target="):
            set_target_archetype(arg.split("=", 1)[1])
        else:
            gamma = float(arg)
    main(gamma)


if __name__ == "__main__":
    run_cli()

# -*- coding: utf-8 -*-
"""진 전용 시뮬 — 1~5코어 receding-horizon(하프 코어 포함) + 메타 빌드 비교.

실행: `python -m adc_sim.simulations.jhin [target=dealer|bruiser|tank] [rune=lt|pta] [gamma]`
      (repo 루트, 표만 출력 — 헤드리스 안전)

규약은 트리스타나 탐색기(`adc_sim/simulations/tristana.py`)를 그대로 본뜬다(스펙 2026-12-15):
  · 타깃 = `target_archetypes`(딜러/브루저/탱커), 하프 구간은 인접 코어 선형 보간.
  · 단일 대상만 — 적 수 축 없음.
  · 시작 패키지 = `ADC_PACKAGES_VIABLE`(피흡 소스 ≥1).
  · 키스톤 치명적 속도(기본) 또는 집중 공격(`rune=pta`) + 보조 체력차 극복, 파편 공속 10% + 적응형 AD 5.4.
    진은 아이템·룬·파편 공속이 공격 횟수를 못 늘리고 패시브로 AD 가 된다(`champion.Jhin` 독스트링).
  · γ = `discount_gamma("jhin")` — 단일 출처 `adc_sim/settings.py`.
  · 후보 풀 = 트리스타나 AD 풀 15종 + 오만. 관통 배타는 `pen_rule_ok`.
  · 메타 빌드(컨트롤) 1종: 오만-유무-무한-징수-도미닉.
  · E(덫)·R(커튼 콜) 미모델(사용자 결정 2026-12-15).

가설:
  [H-JHIN-SKILL] 스킬 오더 Q 선마 → W 차선마 → E, 궁 6/11/16. Q: 1·4·5·7·9 레벨, W: 2·8·10·12·13 레벨.
  [H-HUBRIS-STATS-ONLY] 오만의 처치 스택 패시브는 모델 밖 — 스탯만 반영(`items_data.ITEMS["hubris"]`).
  주의: 진의 DPS 는 코어 사이에서 크게 뛴다. 주원인은 탄창·재장전 경계다 — 체력바 하나가 4발 탄창 하나 안에
  죽으면 2.5초 재장전이 처치 시간에서 빠진다(예: 브루저·패키지 A 컨트롤 4C→5C, 도미닉 추가로 DPS 460→920,
  K=1 처치 7.11초·6발 → 3.34초·4발). 그래서 순위는 타깃 체력·방어력(아키타입)에 민감하다.
  발수(재장전 횟수)가 같은 후보끼리는 처치 시각이 같아 순위가 K=2 오버킬(처치타의 초과분 — 4번째 탄의 확정 치명타와
  잃은 체력 비례 피해가 처치타일 때 큼)로 갈린다. 예: 브루저·패키지 A 궤적의 4코어 C44·5코어 오만. 그런 칸의 선택은
  약한 근거다(`docs/champions/jhin.md` 결론 '읽는 법').
  엔진 규약은 그대로 둔다.
"""
import sys

from adc_sim.champion import Jhin, Target
from adc_sim.data.items_data import ADC_PACKAGES_VIABLE, pen_rule_ok
from adc_sim.data.items_registry import create_item_from_key
from adc_sim.data.recipe_states import half_core_candidates
from adc_sim.engine import run_simulation
from adc_sim.runes import CutDown, LethalTempo, PressTheAttack
from adc_sim.settings import discount_gamma
from adc_sim.simulations import receding
from adc_sim.simulations.target_archetypes import (
    DEFAULT_ARCHETYPE, TARGET_ARCHETYPES, bonus_hp, core_target_stats, half_target_stats,
)

# ── 타깃 아키타입 (트리스타나·유나라와 같은 규약) ───────────────────────────────
ACTIVE_ARCHETYPE = DEFAULT_ARCHETYPE
CORE_TARGET_STATS = core_target_stats(ACTIVE_ARCHETYPE)


def set_target_archetype(name):
    """활성 타깃 아키타입 교체 — 완성 코어·하프 구간이 함께 바뀐다. 반환: 새 아키타입 이름."""
    global ACTIVE_ARCHETYPE
    stats = core_target_stats(name)
    ACTIVE_ARCHETYPE = name
    CORE_TARGET_STATS.clear()
    CORE_TARGET_STATS.update(stats)
    return ACTIVE_ARCHETYPE


def _target(stats):
    """타깃 스탯 dict(hp·armor·mr) → 더미 Target(추가 체력 = max(0, HP − 1600))."""
    return Target(hp=stats["hp"], armor=stats["armor"], magic_resist=stats["mr"],
                  bonus_hp=bonus_hp(stats["hp"]))


# ── 레벨·스킬 레벨 ─────────────────────────────────────────────────────────
# [Hypothesis H-JHIN-SKILL] 스킬 오더 Q>W>E, 궁 6/11/16.
#   Q: 1·4·5·7·9 레벨, W: 2·8·10·12·13 레벨 → Q5 는 9레벨, W5 는 13레벨.
Q_LEVEL_UPS = (1, 4, 5, 7, 9)
W_LEVEL_UPS = (2, 8, 10, 12, 13)


def skill_levels(level):
    """챔피언 레벨 → (q_level, w_level). 아직 안 찍은 스킬도 1 로 바닥 처리(생성자 색인용)."""
    q = sum(1 for lv in Q_LEVEL_UPS if lv <= level)
    w = sum(1 for lv in W_LEVEL_UPS if lv <= level)
    return max(1, q), max(1, w)


CORE_LEVELS = {1: 9, 2: 11, 3: 13, 4: 15, 5: 17}      # 완성 코어 (트리스타나·유나라·카이사와 같은 표)
HALF_TIER_LEVELS = {1: 8, 2: 10, 3: 12, 4: 14, 5: 16}  # 코어 k 직전 하프

SHARD_AS = 0.10
SHARD_AD = 5.4

PACKAGES = ADC_PACKAGES_VIABLE
DEFAULT_PACKAGE = PACKAGES[0]      # A = 도란검 + 광전사 + 핏빛길

# 키스톤 선택지(CLI `rune=`). 보조 룬은 둘 다 체력차 극복.
RUNES = {"lt": LethalTempo, "pta": PressTheAttack}
RUNE_LABELS = {LethalTempo: "치명적 속도", PressTheAttack: "집중 공격"}

# ── 후보 풀 ────────────────────────────────────────────────────────────────
# 트리스타나 AD 풀 15종 + 오만(진 메타 1코어). 관통 배타는 pen_rule_ok.
CORE_POOL = [
    "kraken", "yuntal25", "navori", "ie", "ldr", "collector", "c44", "storm", "pd", "runaan",
    "guinsoo", "bot", "terminus", "statikk", "mortal", "hubris",
]
YUNTAL_MAX_SLOT = 2
CORE1_EXCLUDED = frozenset({"ldr", "mortal"})   # 첫 칸엔 관통템 제외(유나라·트리스타나 규약)
GAMMA = discount_gamma("jhin")
HORIZON = 5
HALF_INCLUDE_LAST_SLOT = False


def _slot_candidates(slot):
    """슬롯별 후보 키 — 윤탈은 YUNTAL_MAX_SLOT 까지, 1슬롯은 CORE1_EXCLUDED 제외."""
    keys = [k for k in CORE_POOL if not (k == "yuntal25" and slot > YUNTAL_MAX_SLOT)]
    if slot == 1:
        keys = [k for k in keys if k not in CORE1_EXCLUDED]
    return keys


CANDIDATES_BY_SLOT = {slot: _slot_candidates(slot) for slot in range(1, HORIZON + 1)}

CONTROL_PATHS = {
    "오만-유무-무한-징수-도미닉": ("hubris", "pd", "ie", "collector", "ldr"),
}

ITEM_SHORT = {
    "kraken": "Krk", "yuntal25": "Yun", "navori": "Nav", "ie": "IE", "ldr": "LDR",
    "collector": "Col", "c44": "C44", "storm": "Storm", "pd": "PD", "runaan": "Runaan",
    "guinsoo": "Gui", "bot": "Bot", "terminus": "Term", "statikk": "Statikk", "mortal": "Mortal",
    "hubris": "Hub",
}


def _new_jhin(level, rune_cls=LethalTempo):
    """레벨에 맞는 스킬 레벨로 진을 만들고 키스톤(rune_cls)·보조 룬(체력차 극복)을 단다."""
    q, w = skill_levels(level)
    champ = Jhin(level=level, q_level=q, w_level=w)
    champ.set_rune(rune_cls())
    champ.set_sub_rune(CutDown())
    return champ


def _equip(champ, items, package, shard_as, shard_ad):
    """아이템·패키지 룬 공속·파편을 적용하고 총 골드를 반환한다(트리스타나와 같은 규약)."""
    total = 0
    for item in items:
        total += item.cost
        champ.add_item(item)
    champ.bonus_as_percent += package.get("rune_as", 0.0) + shard_as
    champ.bonus_ad += shard_ad
    champ.rune_lifesteal = package.get("bloodline_lifesteal", 0.0)   # 핏빛길 — 회복 집계에만 쓰인다
    return total


def _start_items(package):
    """패키지의 도란 + 신발 인스턴스."""
    return [create_item_from_key(package["doran"]), create_item_from_key(package["boots"])]


def simulate_jhin_core_path(core_keys, core_tier, package=DEFAULT_PACKAGE, rune_cls=LethalTempo,
                            shard_as=SHARD_AS, shard_ad=SHARD_AD, return_sustain=False):
    """core_keys[:core_tier] 완성 시점 DPS·총 골드(K=2 지속딜).

    rune_cls: 키스톤 클래스(LethalTempo | PressTheAttack). 윤탈 치명타: 구매한 코어 0% → 다음 코어부터 25%
    (유나라·베인·트리스타나와 같은 가정). 반환: (dps, gold) 또는 return_sustain 이면 (dps, gold, sustain dict).
    """
    keys = list(core_keys[:core_tier])
    champ = _new_jhin(CORE_LEVELS[core_tier], rune_cls)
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


def simulate_jhin_half_tier(done_keys, next_key, comp_names, package=DEFAULT_PACKAGE, rune_cls=LethalTempo,
                            shard_as=SHARD_AS, shard_ad=SHARD_AD):
    """done_keys 완성 + next_key 하위템 comp_names 보유 구간의 DPS·총 골드.

    [H-HALF-2] 이미 완성된 윤탈은 25%. 레벨은 HALF_TIER_LEVELS, 타깃은 인접 코어 보간.
    next_key 는 receding 엔진 인터페이스 맞춤용(구간 정의는 comp_names 가 한다).
    """
    from adc_sim.data.items_registry import create_catalog_item
    k = min(HORIZON, len(done_keys) + 1)
    champ = _new_jhin(HALF_TIER_LEVELS[k], rune_cls)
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
    """(아이템 집합, 윤탈 방금 샀나) 키로 DPS·골드·회복을 메모이즈 — receding 엔진 어댑터.

    package·rune_cls·파편은 캐시 하나에 고정이다(조합마다 새 캐시를 만든다).
    """

    def __init__(self, package=DEFAULT_PACKAGE, rune_cls=LethalTempo, shard_as=SHARD_AS, shard_ad=SHARD_AD):
        """시뮬 고정 인자를 받아 빈 캐시를 만든다."""
        self.kw = {"package": package, "rune_cls": rune_cls, "shard_as": shard_as, "shard_ad": shard_ad}
        self.cache = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _key(items_tuple):
        """순서 무관 아이템 집합 + 마지막 구매가 윤탈인지(윤탈 치명타 가정이 갈린다)."""
        return tuple(sorted(items_tuple)), bool(items_tuple) and items_tuple[-1] == "yuntal25"

    def _run(self, items_tuple):
        """캐시 조회, 없으면 완성 코어 시뮬. 반환: (dps, gold, 총 회복량)."""
        key = self._key(items_tuple)
        if key in self.cache:
            self.hits += 1
            return self.cache[key]
        self.misses += 1
        dps, gold, sustain = simulate_jhin_core_path(
            list(items_tuple), len(items_tuple), return_sustain=True, **self.kw)
        result = (dps, gold, float(sustain.get("total_healing", 0.0)))
        self.cache[key] = result
        return result

    def sim(self, items_tuple):
        """완성 코어 (dps, gold)."""
        dps, gold, _ = self._run(items_tuple)
        return dps, gold

    def healing(self, items_tuple):
        """완성 코어 시점 총 회복량(K=2 전투)."""
        return self._run(items_tuple)[2]

    def sim_half(self, done_tuple, next_key, comp_names):
        """하프 구간 (dps, gold) — 캐시하지 않는다(receding.select_half 가 후보마다 한 번 부른다)."""
        return simulate_jhin_half_tier(list(done_tuple), next_key, comp_names, **self.kw)


def _half_component_options(next_key):
    """아이템 키 → 하프 코어 하위템 조합 후보 튜플."""
    return tuple(names for _cost, names in half_core_candidates(next_key))


def build_spec(gamma=None):
    """공통 receding 엔진용 설정. gamma=None 이면 discount_gamma("jhin")."""
    return receding.RecedingSpec(
        title="Jhin · 하프 티어 포함",
        candidates_by_slot=CANDIDATES_BY_SLOT,
        pen_rule_ok=pen_rule_ok,
        half_options=_half_component_options,
        gamma=GAMMA if gamma is None else gamma,
        item_short=ITEM_SHORT,
        horizon=HORIZON,
        include_last_half=HALF_INCLUDE_LAST_SLOT,
    )


def print_controls(cache, label):
    """메타 빌드의 코어별 DPS·DPG 표."""
    print(f"\n  [메타 빌드 · {label}]")
    for name, path in CONTROL_PATHS.items():
        cells = []
        for tier in range(1, len(path) + 1):
            d, g = cache.sim(path[:tier])
            cells.append(f"{tier}C {d:7.1f}/{g}G DPG {d / (g / 1000):5.1f}")
        print(f"   {name:<16} " + " | ".join(cells))


def main(gamma=None, rune_cls=LethalTempo):
    """패키지마다 receding-horizon 궤적 + 메타 빌드 표(키스톤 rune_cls)."""
    spec = build_spec(gamma)
    print(f"[target] {TARGET_ARCHETYPES[ACTIVE_ARCHETYPE]['label']}({ACTIVE_ARCHETYPE})  γ={spec.gamma}"
          f"  [rune] {RUNE_LABELS.get(rune_cls, rune_cls.__name__)} + 체력차 극복")
    for package in PACKAGES:
        cache = SimCache(package, rune_cls=rune_cls)
        out = receding.solve(spec, cache)
        receding.print_scenario(spec, package["label"], out)
        print_controls(cache, package["label"])


def run_cli(args=None):
    """`target=<아키타입>` · `rune=lt|pta`(기본 lt) · γ 숫자를 받는다. 모르는 룬이면 ValueError."""
    cli = list(sys.argv[1:] if args is None else args)
    gamma = None
    rune_cls = LethalTempo
    for arg in cli:
        if arg.startswith("target="):
            set_target_archetype(arg.split("=", 1)[1])
        elif arg.startswith("rune="):
            name = arg.split("=", 1)[1].lower()
            if name not in RUNES:
                raise ValueError(f"rune 은 {sorted(RUNES)} 중 하나: {name!r}")
            rune_cls = RUNES[name]
        else:
            gamma = float(arg)
    main(gamma=gamma, rune_cls=rune_cls)


if __name__ == "__main__":
    run_cli()

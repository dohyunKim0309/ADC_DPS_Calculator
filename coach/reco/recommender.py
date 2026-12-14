"""실시간 구매 추천 — DESIGN §4.

흐름 (`recommend_detailed`):
1. 대표 타깃(targets.collapse_targets, 적 정보 없으면 저장소 아키타입) → D(S) = Σ w·DPS.
2. 후보 x = 챔피언 저장소 풀(simulations/<champ>.CANDIDATES_BY_SLOT[현재 슬롯]) − 보유 − 순수 방어템,
   pen_rule_ok(+보유 하위템의 관통 배타) 와 칸 제한(6칸, 도란 판매 허용) 통과분.
3. mDPG_now(x) = (D(S+x) − D(S)) / (x 완성까지 실제 낼 골드/1000)  ← "mdpg" 규칙의 1차 순위.
4. score(x) = max_(y,z) receding.score_combo(spec, cache, 보유, (x,y,z), …)
   = h(x) + √γ·m_full(x) + γ·V(S+x)  (h = x 하프 스텝, V = 완성템 2개 앞까지 증분 할인합).
   **저장소 함수를 그대로 호출**한다 — 라이브 상태를 `LiveCache` 로 감싸 sim/sim_half 를 제공.
   "mdpg" 규칙이면 mDPG 상위 score_top(+동률) 에만 계산(그 밖은 순위에 영향 없음), "score" 규칙이면
   전부 계산. 예산 초과면 [partial].
5. 순위 규칙(resolve_rank_by: reco.rank_by > settings.RANKING_RULE_OVERRIDES > 기본 "mdpg"):
   "mdpg" = 1차 mDPG, 최고치 대비 tie_pct(0.5%) 안이면 score / "score" = score 만(현재 유나라).
6. 지금 살 것: recipe_states.partial_states(x) 중 보유 하위템을 전부 흡수하고(경로 위),
   지금 골드로 살 수 있는 상태의 스텝 mDPG 최대. 없으면 저축(빈 튜플).
7. 방어 열: ΔEHP → Δ생존시간(초)/1000g. 점수와 합치지 않는다.

[가정]/[근사] 목록은 모듈 끝 `ASSUMPTIONS` 참조.
"""
from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field, replace
from typing import Callable, Mapping, Sequence

from adc_sim.data.items_data import (
    ARMOR_PEN_EXCLUSIVE, DEFENSIVE_KEYS, ITEM_CATALOG, ITEMS, MAGIC_PEN_EXCLUSIVE, pen_rule_ok)
from adc_sim.data.recipe_states import (
    COMPONENT_ARMOR_PEN_EXCLUSIVE, COMPONENT_MAGIC_PEN_EXCLUSIVE, half_core_candidates,
    partial_states)
from adc_sim.settings import (
    DEFAULT_DISCOUNT_GAMMA, DEFAULT_RANKING_RULE, RANKING_GAMMA_OVERRIDES, RANKING_RULE_OVERRIDES)
from adc_sim.simulations import receding

from coach.reco import adapter as A
from coach.reco.targets import (
    TargetMixConfig, archetype_targets, collapse_targets, damage_split_from_gold)
from coach.reco.types import (
    TAG_APPROX, TAG_ASSUME, TAG_PARTIAL, TAG_UNSUPPORTED, RecoInput, Recommendation, TargetSpec)

DORAN_KEYS = frozenset({"doranblade", "doranbow", "doranring"})
BOOTS_KEYS = frozenset({"plated", "berserker", "glutton", "sorcerer", "spellslinger", "ionian",
                        "crimson", "gunmetal", "swift", "swiftmarch"})
# 공격 순위에서 뺄 순수 방어템(DPS 목적이 없는 것). 경계·피바라기·철갑궁·칠흑은 딜이 있어 남긴다.
OFFENSE_EXCLUDE = frozenset({"ga", "mercurial", "maw", "zhonya", "banshee"})
# 저장소 내부 변형/중복 키 — 후보로 직접 내지 않는다.
VARIANT_KEYS = frozenset({"bot_as18", "seraph", "muramana"})
ALIASES = ({"bot", "botrk"}, {"yuntal", "yuntal25"})
MAX_SLOTS = 6                   # 일반 아이템 칸(RecoConfig.max_slots 로 변경 가능)
QUEST_AUTO_AFTER_S = 900.0      # [가정] quest_boots_slot="auto" 일 때 이 시각부터 퀘스트 완료로 본다
DORAN_SELL_RATIO = 0.4          # [가정] 도란 판매 환급률 40%
YUNTAL_FULL_CRIT = 0.25
YUNTAL_RAMP_S = 300.0           # [가정] 구매 후 이 시간(초)에 걸쳐 25% 까지 선형 누적


@dataclass(frozen=True)
class RecoConfig:
    """추천기 설정(coach/config default.yaml 의 reco 섹션과 같은 이름).

    gamma:        None 이면 settings.RANKING_GAMMA_OVERRIDES → DEFAULT_DISCOUNT_GAMMA.
    rank_by:      "mdpg"(1차 mDPG, tie_pct 안 동률이면 score) | "score"(score 단일).
                  None 이면 settings.RANKING_RULE_OVERRIDES → DEFAULT_RANKING_RULE(resolve_rank_by).
    lookahead:    x 뒤로 볼 완성템 수(DESIGN: 2).
    k:            엔진 respawn_to_full_kills (프로젝트 표준 2).
    budget_s:     시간 예산. 넘으면 남은 후보의 score 생략 + [partial].
    score_top:    score 를 계산할 mDPG 상위 후보 수(동률 묶음은 항상 포함). None = 전부.
                  순위 규칙이 "score" 면 무시하고 전부 계산한다(mDPG 로 자르면 score 상위가 가려진다).
    lookahead_pool: y·z 후보를 단일 스텝 mDPG 상위 L 개로 제한(None = 제한 없음).
    projection:   "static"(미래 상태도 현재 레벨·타깃) | callable(n_completed, half)->Context.
    """

    gamma: float | None = None
    rank_by: str | None = None
    tie_pct: float = 0.5
    top_n: int = 5
    lookahead: int = 2
    k: int = 2
    budget_s: float = 3.0
    score_top: int | None = 5
    lookahead_pool: int | None = None
    include_last_half: bool = False
    quantize: bool = True
    target_mix: TargetMixConfig = field(default_factory=TargetMixConfig)
    archetype_fallback: str | None = None
    yuntal_ramp_s: float = YUNTAL_RAMP_S
    # 칸 제한: 일반 max_slots 칸. 26.1 원딜 역할 퀘스트 완료 시 신발이 퀘스트 칸으로 빠져
    # 사실상 7칸(docs/coach/research.md). quest_boots_slot: True|False|"auto"(시각 추정 [가정]).
    max_slots: int = MAX_SLOTS
    quest_boots_slot: object = "auto"
    quest_auto_after_s: float = QUEST_AUTO_AFTER_S

    @classmethod
    def from_mapping(cls, mapping: Mapping | None) -> "RecoConfig":
        """설정 dict(yaml reco 섹션) → RecoConfig. 모르는 키는 무시."""
        if not mapping:
            return cls()
        names = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in dict(mapping).items() if k in names})


@dataclass(frozen=True)
class Context:
    """한 상태의 시뮬 맥락 — 레벨, 스킬, 대표 타깃, extras 덮어쓰기."""

    level: int
    abilities: Mapping[str, int] | None
    targets: tuple[TargetSpec, ...]
    extras: Mapping = field(default_factory=dict)


@dataclass
class RecoResult:
    """recommend_detailed 반환값."""

    recommendations: list[Recommendation]
    defense: list[Recommendation]
    targets: list[TargetSpec]
    dps_now: float
    gamma: float
    sims: int
    seconds: float
    partial: bool
    rows: list[dict]


def resolve_gamma(champion_key: str, config_gamma: float | None = None) -> float:
    """γ 우선순위: reco.gamma > settings.RANKING_GAMMA_OVERRIDES[챔프] > DEFAULT_DISCOUNT_GAMMA."""
    if config_gamma is not None:
        return float(config_gamma)
    model = A.champion_model(champion_key)
    for name in (model.sim_module, A.resolve_champion(champion_key).lower()):
        if name in RANKING_GAMMA_OVERRIDES:
            return float(RANKING_GAMMA_OVERRIDES[name])
    return float(DEFAULT_DISCOUNT_GAMMA)


def resolve_rank_by(champion_key: str, config_rank_by: str | None = None) -> str:
    """순위 규칙("mdpg" | "score") — resolve_gamma 와 같은 우선순위.

    reco.rank_by(명시값) > settings.RANKING_RULE_OVERRIDES[챔프] > settings.DEFAULT_RANKING_RULE.
    """
    if config_rank_by is not None:
        return str(config_rank_by)
    model = A.champion_model(champion_key)
    for name in (model.sim_module, A.resolve_champion(champion_key).lower()):
        if name in RANKING_RULE_OVERRIDES:
            return str(RANKING_RULE_OVERRIDES[name])
    return str(DEFAULT_RANKING_RULE)


# ── 후보 풀 ────────────────────────────────────────────────────────────────
_POOL_CACHE: dict = {}


def _all_dps_items() -> list[str]:
    """저장소 풀이 없을 때의 대체: 모델된 ITEMS 중 신발·도란·변형·순수방어 제외 전부."""
    return [k for k in ITEMS if k not in BOOTS_KEYS | DORAN_KEYS | VARIANT_KEYS | OFFENSE_EXCLUDE
            and k not in ("botrk", "yuntal")]


def repo_pool_by_slot(champion_key: str) -> dict[int, list[str]]:
    """챔피언 저장소 시뮬의 CANDIDATES_BY_SLOT(슬롯 1~5). 없으면 전 DPS 아이템.

    simulations 모듈 다수가 matplotlib.pyplot 을 import 하므로 백엔드를 Agg 로 고정한다
    (MPLBACKEND 가 이미 있으면 존중).
    """
    model = A.champion_model(champion_key)
    if model.sim_module in _POOL_CACHE:
        return _POOL_CACHE[model.sim_module]
    pools = None
    try:
        os.environ.setdefault("MPLBACKEND", "Agg")
        import importlib
        mod = importlib.import_module(f"adc_sim.simulations.{model.sim_module}")
        raw = getattr(mod, "CANDIDATES_BY_SLOT", None)
        if raw:
            pools = {int(s): list(v) for s, v in raw.items()}
    except Exception:   # pragma: no cover - 저장소 모듈 import 실패 시 대체 풀
        pools = None
    if not pools:
        pools = {s: _all_dps_items() for s in range(1, 6)}
    _POOL_CACHE[model.sim_module] = pools
    return pools


def slot_pool(champion_key: str, slot: int) -> list[str]:
    """슬롯 s 의 공격 후보(순수 방어템 제외). 슬롯 5 초과는 마지막 슬롯 풀."""
    pools = repo_pool_by_slot(champion_key)
    s = min(max(pools), max(1, slot))
    return [k for k in pools[s] if k not in OFFENSE_EXCLUDE]


def normalize_key(champion_key: str, key: str) -> str:
    """별칭 키(bot/botrk, yuntal/yuntal25)를 그 챔피언 풀이 쓰는 쪽으로 맞춘다."""
    pools = repo_pool_by_slot(champion_key)
    used = set().union(*pools.values())
    for group in ALIASES:
        if key in group and key not in used:
            for alt in group:
                if alt in used:
                    return alt
    return key


# ── 조합 트리 흡수 ─────────────────────────────────────────────────────────
def _children(node: str) -> tuple:
    """ITEMS 키 → recipe, 카탈로그 이름 → builds_from."""
    if node in ITEMS:
        return tuple(ITEMS[node].get("recipe") or ())
    entry = ITEM_CATALOG.get(node)
    return tuple(entry["builds_from"]) if entry else ()


def _absorb_into(node: str, pool: list[str], taken: list[str], is_root: bool) -> None:
    """node 아래(루트면 자식부터)에서 pool 의 보유 하위템을 깊이 우선으로 흡수한다."""
    if not is_root and node in pool:
        pool.remove(node)
        taken.append(node)
        return
    for child in _children(node):
        _absorb_into(child, pool, taken, False)


def absorb(owned: Sequence[str], targets: Sequence[str], targets_are_roots=True):
    """owned(하위템 멀티셋) 중 targets 의 조합 트리에 들어가는 것을 흡수.

    targets_are_roots=True: targets 는 완성템(자기 자신은 보유 대상이 아님).
    False: targets 는 부분 상태의 재료 이름들(그 이름 자체도 보유분으로 흡수 가능).
    반환: (흡수된 목록, 남은 목록).
    """
    pool = list(owned)
    taken: list[str] = []
    for t in targets:
        _absorb_into(t, pool, taken, targets_are_roots)
    return taken, pool


def _cost(names: Sequence[str]) -> int:
    """카탈로그 이름/ITEMS 키 목록의 총 가격."""
    return sum(ITEMS[n]["cost"] if n in ITEMS else ITEM_CATALOG[n]["cost"] for n in names)


# ── 라이브 캐시 (receding 의 cache 인터페이스) ─────────────────────────────
class LiveCache:
    """receding.score_combo/select_half 가 요구하는 sim/sim_half 를 라이브 상태로 제공한다.

    items_tuple 은 **보유 완성템(prefix) + 미래 완성템** 순서 튜플이다. 미래 완성템은 보유 하위템을
    앞에서부터 흡수하고, 남은 하위템은 인벤토리에 그대로 남는다(DPS·골드에 포함).
    반환 (dps, gold): dps = 대표 타깃 가중합, gold = 인벤토리 총 가치.
    """

    def __init__(self, inp: RecoInput, champion_key: str, context_fn: Callable,
                 owned_yuntal_crit: float | None, k: int, quantize: bool, memo: A.DpsMemo):
        self.inp = inp
        self.champion_key = champion_key
        self.model = A.champion_model(champion_key)
        self.context_fn = context_fn
        self.owned_prefix = tuple(inp.completed)
        self.owned_yuntal_crit = owned_yuntal_crit
        self.k = k
        self.quantize = quantize
        self.memo = memo
        self._full: dict = {}
        self._half: dict = {}
        self.base_keys = tuple(k_ for k_ in (inp.doran_key, inp.boots_key) if k_)

    # 윤탈 치확 — 저장소 규약: 방금 산 코어 = 챔피언별 구매 치확, 이후 25%.
    def _yuntal_crit(self, completed: tuple, half: bool) -> float | None:
        ykey = next((k for k in completed if k in ("yuntal", "yuntal25")), None)
        if ykey is None:
            return None
        if half:
            return YUNTAL_FULL_CRIT          # [H-HALF-2] 하프 시점은 25%
        is_last = completed[-1] == ykey
        owned = ykey in self.owned_prefix
        if owned and self.owned_yuntal_crit is not None:
            return self.owned_yuntal_crit if is_last else YUNTAL_FULL_CRIT
        return self.model.yuntal_purchase_crit if is_last else YUNTAL_FULL_CRIT

    def _components_for(self, completed: tuple) -> tuple:
        """completed 의 미래 아이템이 보유 하위템을 흡수하고 남은 하위템."""
        future = completed[len(self.owned_prefix):] if completed[:len(self.owned_prefix)] == \
            self.owned_prefix else tuple(k for k in completed if k not in self.owned_prefix)
        _taken, left = absorb(self.inp.components, future)
        return tuple(left)

    def _value(self, completed: tuple, comps: tuple, half: bool) -> tuple[float, int]:
        ctx = self.context_fn(len(completed) + (1 if half else 0), half)
        spec = A.LiveSimSpec(
            champion_key=self.champion_key, level=ctx.level,
            ability_levels=dict(ctx.abilities or {}),
            keystone=self.inp.keystone, item_keys=self.base_keys + tuple(completed),
            component_names=tuple(comps), yuntal_crit=self._yuntal_crit(completed, half),
            extras={**dict(self.inp.extras), **({"sub_rune": self.inp.sub_rune}),
                    **dict(ctx.extras)})
        total = 0.0
        for t in ctx.targets:
            total += t.weight * A.dps(spec, t, k=self.k, quantize=self.quantize, memo=self.memo)
        return total, A.item_cost(spec)

    def key(self, items_tuple) -> tuple:
        """메모 키 — 집합 + 윤탈이 마지막인지(저장소 SimCache._key 규약)."""
        items_tuple = tuple(items_tuple)
        y_last = bool(items_tuple) and items_tuple[-1] in ("yuntal", "yuntal25")
        return tuple(sorted(items_tuple)), y_last

    def sim(self, items_tuple) -> tuple[float, int]:
        """완성 상태 DPS·골드."""
        items_tuple = tuple(items_tuple)
        key = self.key(items_tuple)
        if key not in self._full:
            self._full[key] = self._value(items_tuple, self._components_for(items_tuple), False)
        return self._full[key]

    def sim_half(self, done_tuple, next_key, comp_names) -> tuple[float, int]:
        """done 완성 + next_key 하위템 comp_names 보유 상태 DPS·골드(보유 하위템은 흡수)."""
        done = tuple(done_tuple)
        key = (self.key(done), next_key, tuple(sorted(comp_names)))
        if key not in self._half:
            left = self._components_for(done)
            _taken, rest = absorb(left, comp_names, targets_are_roots=False)
            self._half[key] = self._value(done, tuple(rest) + tuple(comp_names), True)
        return self._half[key]

    def sim_state(self, completed: tuple, comps: tuple, drop_doran=False) -> tuple[float, int]:
        """임의 상태(buy-now 평가용) — 하위템을 직접 지정. 현재 맥락(half=False, n=len)."""
        base = self.base_keys
        if drop_doran:
            self.base_keys = tuple(k for k in base if k not in DORAN_KEYS)
        try:
            return self._value(tuple(completed), tuple(comps), False)
        finally:
            self.base_keys = base


# ── 메인 ───────────────────────────────────────────────────────────────────
def _static_context_fn(inp: RecoInput, targets: list[TargetSpec]):
    """미래 상태도 현재 레벨·스킬·타깃으로 본다 [가정](라이브 타깃이 계속 바뀌므로)."""
    ctx = Context(level=inp.level, abilities=inp.abilities, targets=tuple(targets))
    return lambda n_completed, half: ctx


def _owned_yuntal_crit(inp: RecoInput, model: A.ChampionModel, ramp_s: float):
    """보유 윤탈 치확 — 구매 시각이 있으면 선형 누적 [가정], 없으면 None(저장소 규약)."""
    ykey = next((k for k in inp.completed if k in ("yuntal", "yuntal25")), None)
    if ykey is None or not inp.purchase_times or ykey not in inp.purchase_times:
        return None
    elapsed = max(0.0, inp.game_time - float(inp.purchase_times[ykey]))
    start = model.yuntal_purchase_crit
    return min(YUNTAL_FULL_CRIT, start + (YUNTAL_FULL_CRIT - start) * elapsed / max(1.0, ramp_s))


def boots_in_quest_slot(inp: RecoInput, cfg: "RecoConfig") -> bool:
    """신발이 일반 칸 밖(역할 퀘스트 칸)에 있는지. 입력 > 설정 > auto(시각) 순."""
    if inp.quest_boots_slot is not None:
        return bool(inp.quest_boots_slot)
    if cfg.quest_boots_slot == "auto":
        return bool(inp.boots_key) and inp.game_time >= cfg.quest_auto_after_s
    return bool(cfg.quest_boots_slot)


def _slots_used(inp: RecoInput, cfg: "RecoConfig") -> int:
    """일반 칸 사용 수(퀘스트 칸의 신발은 제외)."""
    boots = 1 if inp.boots_key and not boots_in_quest_slot(inp, cfg) else 0
    return (len(inp.completed) + len(inp.components) + inp.other_slots
            + (1 if inp.doran_key else 0) + boots)


def _pen_ok_with_components(keys: Sequence[str], leftover_comps: Sequence[str]) -> bool:
    """pen_rule_ok + 남은 하위템(최후의 속삭임/역병의 보석)의 관통 배타 슬롯."""
    if not pen_rule_ok(keys):
        return False
    armor = sum(1 for k in keys if k in ARMOR_PEN_EXCLUSIVE)
    magic = sum(1 for k in keys if k in MAGIC_PEN_EXCLUSIVE)
    armor += sum(1 for n in leftover_comps if n in COMPONENT_ARMOR_PEN_EXCLUSIVE)
    magic += sum(1 for n in leftover_comps if n in COMPONENT_MAGIC_PEN_EXCLUSIVE)
    return armor <= 1 and magic <= 1


def _order(rows: list[dict], rank_by: str, tie_pct: float) -> list[dict]:
    """후보 행 정렬. rank_by 는 resolve_rank_by 로 정한 값.

    "score": score 하나(score 없음 = 맨 뒤, 동점이면 mDPG) — 유나라 리포트 v2 규약(2026-12-14).
    "mdpg":  1차 mDPG, 최고치 대비 tie_pct% 안 동률 묶음만 score — tools/kaisa_explorer_data._order_rows
             규약(유나라판은 _to_delete/yunara_explorer_data.py 로 이동).
    """
    if not rows:
        return rows
    def sc(r):
        return r["score"] if r["score"] is not None else -math.inf
    if rank_by == "score":
        return sorted(rows, key=lambda r: (-sc(r), -r["mdpg"]))
    best = max(r["mdpg"] for r in rows)
    if best <= 0:
        return sorted(rows, key=lambda r: (-sc(r), -r["mdpg"]))
    cut = best * (1.0 - tie_pct / 100.0)
    tied = sorted((r for r in rows if r["mdpg"] >= cut), key=lambda r: (-sc(r), -r["mdpg"]))
    rest = sorted((r for r in rows if r["mdpg"] < cut), key=lambda r: -r["mdpg"])
    return tied + rest


def recommend(inp: RecoInput, config: RecoConfig | None = None, sd=None,
              threat: Callable[[], Mapping[str, float]] | None = None,
              memo: A.DpsMemo | None = None) -> list[Recommendation]:
    """상위 N 추천(DESIGN §4 계약). 상세(타이밍·방어 후보 등)는 recommend_detailed."""
    return recommend_detailed(inp, config, sd=sd, threat=threat, memo=memo).recommendations


def recommend_detailed(inp: RecoInput, config: RecoConfig | None = None, sd=None,
                       threat: Callable[[], Mapping[str, float]] | None = None,
                       memo: A.DpsMemo | None = None, targets: list[TargetSpec] | None = None,
                       context_fn: Callable | None = None) -> RecoResult:
    """추천 계산 본체.

    sd:         StaticData(있으면 DDragon id 채움, 없으면 -1).
    threat:     () -> {"physical": dps, "magic": dps, "true": dps} 받는 원시 피해/초.
                없으면 적 AD/AP 골드 비율로 1000 DPS 를 나눈 명목 위협 [근사].
    targets:    대표 타깃을 직접 지정(없으면 inp.enemies 압축 → 없으면 아키타입).
    context_fn: (n_completed, half) -> Context. 미래 상태의 레벨·타깃 투영(기본 static).
    UnsupportedChampion 은 그대로 올린다(호출자가 [미지원] 표시).
    """
    cfg = config or RecoConfig()
    t0 = time.perf_counter()
    memo = A.DEFAULT_MEMO if memo is None else memo
    sims0 = memo.sims
    champ = A.resolve_champion(inp.champion_key)
    model = A.champion_model(champ)
    gamma = resolve_gamma(champ, cfg.gamma)
    rank_by = resolve_rank_by(champ, cfg.rank_by)
    inp = replace(inp, completed=tuple(normalize_key(champ, k) for k in inp.completed))

    base_tags: list[str] = []
    if targets is None:
        targets = collapse_targets(inp.enemies, model.phys_share, inp.game_time, cfg.target_mix)
        if not targets:
            n = min(5, len(inp.completed) + 1)
            targets = archetype_targets(n, cfg.archetype_fallback)
            base_tags.append(TAG_ASSUME)
    if context_fn is None:
        context_fn = _static_context_fn(inp, targets)
        if inp.abilities is None or inp.level < 6:
            base_tags.append(TAG_ASSUME)
    if A.resolve_keystone(inp.keystone) is None and inp.keystone is not None:
        base_tags.append(TAG_APPROX)
    if any(ITEM_CATALOG.get(n, {}).get("effect_status") == "unsupported" for n in inp.components):
        base_tags.append(TAG_APPROX)

    owned_y = _owned_yuntal_crit(inp, model, cfg.yuntal_ramp_s)
    cache = LiveCache(inp, champ, context_fn, owned_y, cfg.k, cfg.quantize, memo)
    fixed = tuple(inp.completed)
    from_slot = len(fixed) + 1
    boots_slot = 1 if inp.boots_key and not boots_in_quest_slot(inp, cfg) else 0
    max_completed = cfg.max_slots - boots_slot
    if len(fixed) >= max_completed:
        return RecoResult([], [], targets, cache.sim(fixed)[0], gamma, memo.sims - sims0,
                          time.perf_counter() - t0, False, [])
    horizon = min(from_slot + cfg.lookahead, max_completed)
    dps_now, gold_now = cache.sim(fixed)

    owned_set = set(fixed)
    def legal(key, slot):
        return key not in owned_set and key not in VARIANT_KEYS and key in ITEMS

    # 1) mDPG_now — 슬롯 후보 전부.
    rows = []
    for x in dict.fromkeys(slot_pool(champ, from_slot)):
        if not legal(x, from_slot):
            continue
        absorbed, leftover = absorb(inp.components, (x,))
        if not _pen_ok_with_components(fixed + (x,), leftover):
            continue
        d_x, g_x = cache.sim(fixed + (x,))
        pay = g_x - gold_now
        if pay <= 0:
            continue
        rows.append({"item": x, "mdpg": (d_x - dps_now) / (pay / 1000.0), "dps_x": d_x,
                     "pay": pay, "absorbed": tuple(absorbed), "score": None})

    # 2) score — receding.score_combo 를 라이브 캐시로 그대로 호출.
    cand_by_slot = {s: [k for k in dict.fromkeys(slot_pool(champ, s)) if legal(k, s)]
                    for s in range(from_slot, horizon + 1)}
    if cfg.lookahead_pool:
        top_l = [r["item"] for r in sorted(rows, key=lambda r: -r["mdpg"])][:cfg.lookahead_pool]
        for s in range(from_slot + 1, horizon + 1):
            cand_by_slot[s] = [k for k in cand_by_slot[s] if k in top_l]
    owned_comps = tuple(inp.components)

    def half_options(key):
        absorbed, _ = absorb(owned_comps, (key,))
        opts = []
        for _cost_, names in half_core_candidates(key):
            took, _left = absorb(absorbed, names, targets_are_roots=False)
            if len(took) == len(absorbed):          # 보유 하위템을 전부 포함하는 상태만
                opts.append(names)
        return tuple(opts)

    spec = receding.RecedingSpec(
        title=f"live:{champ}", candidates_by_slot=cand_by_slot,
        pen_rule_ok=lambda keys: _pen_ok_with_components(
            keys, absorb(owned_comps, tuple(k for k in keys if k not in owned_set))[1]),
        half_options=half_options, gamma=gamma, horizon=horizon,
        include_last_half=cfg.include_last_half)

    ordered = sorted(rows, key=lambda r: -r["mdpg"])
    # score 단일 규칙이면 mDPG 로 자르지 않는다 — 잘린 후보는 score 가 높아도 순위에 못 들어온다.
    if rank_by == "score" or cfg.score_top is None:
        to_score = [r["item"] for r in ordered]
    else:
        best = ordered[0]["mdpg"] if ordered else 0.0
        cut = best * (1.0 - cfg.tie_pct / 100.0) if best > 0 else math.inf
        to_score = [r["item"] for i, r in enumerate(ordered)
                    if i < max(cfg.score_top, cfg.top_n) or r["mdpg"] >= cut]
    partial = False
    by_item = {r["item"]: r for r in rows}
    for x in to_score:
        if time.perf_counter() - t0 > cfg.budget_s:
            partial = True
            break
        best_v, best_path = None, None
        for combo in receding.enumerate_future_combos(spec, fixed, from_slot, horizon):
            if combo[0] != x:
                continue
            v = receding.score_combo(spec, cache, fixed, combo, from_slot, dps_now, gold_now,
                                     horizon)
            if best_v is None or v > best_v:
                best_v, best_path = v, combo
        by_item[x]["score"] = best_v
        by_item[x]["path"] = best_path
        # 첫 스텝(x 하프) 마지널 DPG — γ=0 이면 score 가 정확히 이 값이 된다(score_combo 규약).
        h_dps, h_gold, h_comps = receding.select_half(spec, cache, fixed, x)
        dg = h_gold - gold_now
        by_item[x]["half_comps"] = h_comps
        by_item[x]["half_mdpg"] = (h_dps - dps_now) / (dg / 1000.0) if dg > 0 else 0.0

    ranked = _order(rows, rank_by, cfg.tie_pct)
    if partial:
        base_tags.append(TAG_PARTIAL)

    resolver = ItemIdResolver(sd)
    threat_fn = threat or _gold_split_threat(inp.enemies)
    defense_basis = "threat" if threat else "gold_split"
    # 위협 콜백이 없을 때의 [근사] 는 방어 열(defense["basis"]="gold_split")에만 해당 —
    # 공격 추천 태그에는 넣지 않는다.
    base_tags_def = ()
    me_ctx = context_fn(len(fixed), False)
    snap_now = _survival(cache, inp, champ, me_ctx, fixed, inp.components, threat_fn)

    recs = []
    for r in ranked[:cfg.top_n]:
        recs.append(_make_rec(r, inp, cache, champ, targets, me_ctx, dps_now, gold_now, snap_now,
                              threat_fn, defense_basis, base_tags + list(base_tags_def), resolver,
                              model, cfg))

    defense = _defense_options(inp, cache, champ, me_ctx, fixed, dps_now, gold_now, snap_now,
                               threat_fn, defense_basis, base_tags, resolver, model, owned_set)
    return RecoResult(recs, defense, list(targets), dps_now, gamma, memo.sims - sims0,
                      time.perf_counter() - t0, partial, ranked)


# ── buy-now ────────────────────────────────────────────────────────────────
PRICE_DIFF_TOLERANCE = 50       # 시뮬 가격과 현재 패치 상점 가격 차가 이보다 크면 [근사]


def _sim_price(name: str) -> int:
    """adc_sim 가격(ITEMS 키 또는 카탈로그 이름) — mDPG/score 분모용."""
    return ITEMS[name]["cost"] if name in ITEMS else ITEM_CATALOG[name]["cost"]


class ShopPricer:
    """현재 패치 상점 가격(StaticData). 지불액·구매 가능 여부·남는 골드는 이것만 쓴다.

    sd 가 없거나 id 를 못 찾으면 adc_sim 가격으로 대체한다(그때는 가격 차를 알 수 없다).
    """

    def __init__(self, sd=None):
        self.sd = sd
        self.resolver = ItemIdResolver(sd)

    def item_id(self, name: str) -> int:
        return self.resolver.id_for_name(name)

    def price(self, name: str) -> int:
        """단품 총가(현재 패치)."""
        iid = self.item_id(name)
        if self.sd is not None and iid > 0:
            try:
                return int(self.sd.item(iid).gold_total)
            except Exception:
                pass
        return _sim_price(name)

    def price_diffs(self, names) -> dict[str, tuple[int, int]]:
        """가격 차 > PRICE_DIFF_TOLERANCE 인 항목 {이름: (시뮬가, 상점가)}."""
        out = {}
        for n in dict.fromkeys(names):
            sim, shop = _sim_price(n), self.price(n)
            if abs(sim - shop) > PRICE_DIFF_TOLERANCE:
                out[n] = (sim, shop)
        return out

    def purchase(self, names, owned) -> int:
        """owned(하위템 멀티셋)를 가진 상태에서 names 를 사는 실제 지불액.

        names 원소가 이미 보유분이면 그대로 둔다(0G). 아니면 sd.recipe_purchase 로 조합
        할인을 받고 소비된 보유분을 뺀다. sd 가 없으면 adc_sim 트리 흡수로 계산.
        """
        pool = list(owned)
        total = 0
        for n in names:
            if n in pool:
                pool.remove(n)
                continue
            iid = self.item_id(n)
            if self.sd is not None and iid > 0:
                ids = [self.item_id(o) for o in pool]
                try:
                    gold, consumed = self.sd.recipe_purchase(iid, [i for i in ids if i > 0])
                    for cid in consumed:
                        cname = self.sd.catalog_name(cid)
                        if cname in pool:
                            pool.remove(cname)
                    total += int(gold)
                    continue
                except Exception:
                    pass
            took, pool = absorb(pool, (n,), targets_are_roots=True)
            total += _sim_price(n) - _cost(took)
        return total


def buy_now_options(inp: RecoInput, cache: LiveCache, x: str, dps_now: float, gold_now: float,
                    cfg: RecoConfig | None = None, pricer: ShopPricer | None = None):
    """x 경로 위(보유 하위템을 전부 흡수)이면서 지금 살 수 있는 상태들.

    반환: [{names, pay, pay_sim, refund, step_mdpg, dps, sell_doran, complete, price_diffs}]
    (완성 x 포함, 저축 미포함).
    - pay: **현재 패치 상점 지불액**(ShopPricer — sd.recipe_purchase / gold_total). 구매 가능
      여부·남는 골드 계산은 이것만 쓴다.
    - pay_sim: adc_sim 가격 기준 지불액 — step_mdpg 분모(점수 규약·골든 정합 유지).
    - price_diffs: 관련 아이템 중 두 가격 차 > 50G 인 것 {이름: (시뮬가, 상점가)}.
    칸이 넘치면 도란 판매(현재 패치 가격 40% 환급) 후에만 합법. 남는 골드 = gold − pay + refund.
    """
    pricer = pricer or ShopPricer(None)
    fixed = tuple(inp.completed)
    absorbed, leftover = absorb(inp.components, (x,))
    absorbed_cost = _cost(absorbed)
    cfg = cfg or RecoConfig()
    max_slots = cfg.max_slots
    used = _slots_used(inp, cfg)
    doran_refund = int(pricer.price(inp.doran_key) * DORAN_SELL_RATIO) if inp.doran_key else 0
    states = [(names, False) for _c, names in partial_states(x)] + [((x,), True)]
    out = []
    for names, complete in states:
        if complete:
            pay_sim = ITEMS[x]["cost"] - absorbed_cost
            new_slots = used - len(absorbed) + 1
        else:
            took, _left = absorb(absorbed, names, targets_are_roots=False)
            if len(took) != len(absorbed):
                continue                      # 보유 하위템을 버리는 상태 = 경로 밖
            pay_sim = _cost(names) - absorbed_cost
            new_slots = used - len(absorbed) + len(names)
        if pay_sim <= 0:
            continue
        pay = pricer.purchase(names, absorbed)
        if pay <= 0:
            continue
        sell = False
        refund = 0
        if new_slots > max_slots:
            if inp.doran_key and new_slots - 1 <= max_slots:
                sell, refund = True, doran_refund     # 도란 판매는 칸이 찼을 때만
            else:
                continue
        if pay > inp.gold + refund:
            continue
        if complete:
            d, _g = cache.sim_state(fixed + (x,), tuple(leftover), drop_doran=sell)
        else:
            d, _g = cache.sim_state(fixed, tuple(leftover) + tuple(names), drop_doran=sell)
        involved = list(names)
        out.append({"names": tuple(names), "pay": int(pay), "pay_sim": int(pay_sim),
                    "refund": refund, "dps": d,
                    "step_mdpg": (d - dps_now) / (pay_sim / 1000.0), "sell_doran": sell,
                    "complete": complete, "price_diffs": pricer.price_diffs(involved)})
    return out


def _gold_split_threat(enemies) -> Callable[[], Mapping[str, float]]:
    """명목 위협: 원시 1000 DPS 를 적 AD/AP 골드 비율로 물리/마법에 나눈다 [근사]."""
    share = damage_split_from_gold(enemies)
    return lambda: {"physical": 1000.0 * share, "magic": 1000.0 * (1.0 - share), "true": 0.0}


def _survival(cache: LiveCache, inp, champ, ctx, completed, comps, threat_fn, drop_doran=False):
    """생존 시간(초) = 1 / Σ(받는 원시 DPS_축 / EHP_축) 과 EHP 들."""
    base = tuple(k for k in cache.base_keys if not (drop_doran and k in DORAN_KEYS))
    spec = A.LiveSimSpec(champ, ctx.level, dict(ctx.abilities or {}), inp.keystone,
                         base + tuple(completed), tuple(comps),
                         yuntal_crit=cache._yuntal_crit(tuple(completed), False),
                         extras={**dict(inp.extras), "sub_rune": inp.sub_rune})
    me, _ = A.champion_snapshot(spec)
    ehp = me.effective_hp_all()
    threat = threat_fn() or {}
    rate = sum(float(threat.get(axis, 0.0)) / ehp[axis] for axis in ("physical", "magic", "true")
               if ehp[axis] > 0)
    return {"ehp_physical": ehp["physical"], "ehp_magic": ehp["magic"],
            "survival_s": (1.0 / rate) if rate > 0 else math.inf}


def _defense_dict(before, after, pay, basis):
    """방어 열: Δ생존시간(초)/1000g 와 ΔEHP/1000g."""
    k = pay / 1000.0 if pay > 0 else math.nan
    return {
        "d_survival_s_per_1000g": (after["survival_s"] - before["survival_s"]) / k,
        "d_ehp_physical_per_1000g": (after["ehp_physical"] - before["ehp_physical"]) / k,
        "d_ehp_magic_per_1000g": (after["ehp_magic"] - before["ehp_magic"]) / k,
        "survival_s_after": after["survival_s"],
        "basis": basis,
    }


def _make_rec(r, inp, cache, champ, targets, ctx, dps_now, gold_now, snap_now, threat_fn,
              basis, tags, resolver, model, cfg=None) -> Recommendation:
    """후보 행 → Recommendation(buy-now·방어·근거 포함)."""
    x = r["item"]
    pricer = ShopPricer(resolver.sd)
    opts = buy_now_options(inp, cache, x, dps_now, gold_now, cfg, pricer)
    # 지금 살 것 = 골드 안에서 **DPS 증가량(절대값) 최대**, 동률이면 싼 쪽.
    # 상점에 들른 순간 남는 골드는 다음 귀환까지 가치를 내지 못하므로, 비율(step mDPG) 최대로 고르면
    # 1850G 를 들고 단검 250G 만 사라는 식의 과소 지출이 나온다(통합 리플레이에서 발견, 2026-12-13).
    # step_mdpg 는 표시·점수용으로 그대로 계산한다.
    best = max(opts, key=lambda o: (round(o["dps"], 9), -o["pay"])) if opts else None
    if best is not None and best["step_mdpg"] <= 0:
        best = None
    tags = list(tags)
    if x in ("yuntal", "yuntal25"):
        tags.append(TAG_ASSUME)
    # 대표 타깃별 ΔDPS% (x 완성 기준)
    per_target = {}
    _absorbed, leftover = absorb(inp.components, (x,))
    for t in targets:
        one = (lambda n, h, t=t: Context(ctx.level, ctx.abilities, (replace(t, weight=1.0),),
                                         ctx.extras))
        sub = LiveCache(inp, champ, one, cache.owned_yuntal_crit, cache.k, cache.quantize,
                        cache.memo)
        before, _ = sub.sim(tuple(inp.completed))
        after, _ = sub.sim(tuple(inp.completed) + (x,))
        per_target[t.label] = 100.0 * (after - before) / before if before > 0 else 0.0
    after_x = _survival(cache, inp, champ, ctx, tuple(inp.completed) + (x,), leftover, threat_fn)
    defense = _defense_dict(snap_now, after_x, r["pay"], basis)
    name = _item_name(x)
    if best is None:
        buy_names, buy_cost, gold_after, dps_after, step, sell = (), 0, int(inp.gold), dps_now, 0.0, False
        buy_text = f"지금은 저축(완성까지 {pricer.purchase((x,), _absorbed)}G)"
    else:
        buy_names = best["names"]
        buy_cost, sell = best["pay"], best["sell_doran"]
        gold_after = int(inp.gold - best["pay"] + best["refund"])
        dps_after, step = best["dps"], best["step_mdpg"]
        what = name if best["complete"] else "+".join(buy_names)
        buy_text = f"지금 {what} {buy_cost}G(스텝 mDPG {step:.1f})" + (", 도란 판매" if sell else "")
    gain = 100.0 * (r["dps_x"] - dps_now) / dps_now if dps_now > 0 else 0.0
    score_txt = f", 미래점수 {r['score']:.0f}" if r["score"] is not None else ""
    reason = f"{name}: 완성 시 DPS +{gain:.1f}% (mDPG {r['mdpg']:.1f}{score_txt}) — {buy_text}"
    # 시뮬(adc_sim) 가격과 현재 패치 상점 가격이 50G 넘게 다르면 [근사] + 근거에 명시.
    diffs = pricer.price_diffs([x] + list(buy_names))
    if diffs:
        tags.append(TAG_APPROX)
        reason += " (가격 차: " + ", ".join(
            f"{_item_name(n) if n in ITEMS else n} 시뮬 {a}G/상점 {b}G" for n, (a, b) in diffs.items()
        ) + " — 지불액은 상점가, 효율은 시뮬가 기준)"
    stale = [t.champion or t.label for t in targets if t.stale]
    if stale:
        reason += f" (적 {', '.join(stale)} 아이템은 오래된 관측값일 수 있음)"
    return Recommendation(
        target_item_id=resolver.id_for_key(x), target_name=name,
        buy_now_ids=tuple(resolver.id_for_name(n) for n in buy_names),
        buy_now_cost=int(buy_cost), gold_after=gold_after,
        mdpg_now=float(r["mdpg"]), score=float(r["score"]) if r["score"] is not None else math.nan,
        dps_now=float(dps_now), dps_after=float(dps_after), per_target=per_target,
        defense=defense, tags=tuple(dict.fromkeys(tags)), reason=reason, target_key=x,
        buy_now_names=tuple(buy_names),
        sell_ids=(resolver.id_for_key(inp.doran_key),) if sell else (), step_mdpg=float(step))


def _defense_options(inp, cache, champ, ctx, fixed, dps_now, gold_now, snap_now, threat_fn,
                     basis, tags, resolver, model, owned_set) -> list[Recommendation]:
    """방어템 후보(DEFENSIVE_KEYS) — Δ생존시간/1000g 순. 공격 점수와 합치지 않는다."""
    out = []
    for x in sorted(DEFENSIVE_KEYS):
        if x in owned_set or x not in ITEMS:
            continue
        absorbed, leftover = absorb(inp.components, (x,))
        if not _pen_ok_with_components(fixed + (x,), leftover):
            continue
        pay = ITEMS[x]["cost"] - _cost(absorbed)
        if pay <= 0:
            continue
        d_x, _ = cache.sim(fixed + (x,))
        after = _survival(cache, inp, champ, ctx, fixed + (x,), leftover, threat_fn)
        dd = _defense_dict(snap_now, after, pay, basis)
        mdpg = (d_x - dps_now) / (pay / 1000.0)
        out.append(Recommendation(
            target_item_id=resolver.id_for_key(x), target_name=_item_name(x), buy_now_ids=(),
            buy_now_cost=0, gold_after=int(inp.gold), mdpg_now=mdpg, score=math.nan,
            dps_now=dps_now, dps_after=dps_now, per_target={}, defense=dd,
            tags=tuple(dict.fromkeys(list(tags) + ([TAG_APPROX] if basis != "threat" else []))),
            reason=(f"{_item_name(x)}: 생존 +{dd['d_survival_s_per_1000g']:.2f}초/1000G "
                    f"(공격 mDPG {mdpg:.1f})"),
            target_key=x))
    out.sort(key=lambda rec: -rec.defense["d_survival_s_per_1000g"])
    return out


def _item_name(key: str) -> str:
    """표시명 — 한국어 카탈로그 이름 우선."""
    from adc_sim.data.items_data import ITEM_CATALOG_NAMES
    return ITEM_CATALOG_NAMES.get(key) or ITEMS.get(key, {}).get("name", key)


class ItemIdResolver:
    """adc_sim 키/카탈로그 이름 → DDragon id(StaticData.item_id_for_adc_key /
    item_id_for_catalog_name). sd 가 없거나 못 찾으면 -1."""

    def __init__(self, sd=None):
        self.sd = sd

    def _call(self, fn_name, arg):
        fn = getattr(self.sd, fn_name, None) if self.sd is not None else None
        if fn is None:
            return None
        try:
            return fn(arg)
        except Exception:
            return None

    def id_for_key(self, key: str | None) -> int:
        if not key:
            return -1
        for k in [key] + [a for g in ALIASES if key in g for a in g if a != key]:
            iid = self._call("item_id_for_adc_key", k)
            if iid is not None:
                return int(iid)
        return -1

    def id_for_name(self, name: str) -> int:
        if name in ITEMS:
            return self.id_for_key(name)
        iid = self._call("item_id_for_catalog_name", name)
        return int(iid) if iid is not None else -1


# ── GameState → RecoInput ──────────────────────────────────────────────────
def input_from_state(state, sd, purchase_times: Mapping[str, float] | None = None,
                     extras: Mapping | None = None, tracker=None,
                     quest_boots_slot: bool | None = None) -> RecoInput:
    """라이브 GameState(§2) → RecoInput. StaticData 로 아이템 id 를 키/카탈로그명에 매핑.

    - sd.adc_key(id): 모델된 완성템(도란·신발 분리). 별칭은 챔피언 풀 키로 정규화.
    - 그 외 sd.catalog_name(id): 하위템/모델 밖 완성템 → components(스탯 근사).
    - 둘 다 없음(물약·와드 등): other_slots. 장신구 칸(slot 6)은 제외.
    UnsupportedChampion 은 그대로 올린다.
    """
    from coach.reco.targets import enemies_from_state
    me_p = state.me_player()
    if state.me is None or me_p is None:
        raise ValueError("관전/리플레이: 내 챔피언(me)이 없다")
    champ_key = me_p.champion_key or me_p.champion
    champ = A.resolve_champion(champ_key)
    completed, comps = [], []
    doran = boots = None
    other = 0
    for slot in sorted(me_p.items, key=lambda s: s.slot):
        if slot.slot >= 6:
            continue
        key = sd.adc_key(slot.id)
        if key:
            key = normalize_key(champ, key)
            if key in DORAN_KEYS:
                doran = key
            elif key in BOOTS_KEYS:
                boots = key
            else:
                completed.append(key)
            continue
        name = sd.catalog_name(slot.id)
        if name and name in ITEM_CATALOG and ITEM_CATALOG[name]["tier"] != "consumable":
            # 같은 칸에 여러 개(겹침)는 없지만 count 를 존중한다. 시작템(도란 외)도 스탯 근사.
            comps.extend([name] * max(1, int(getattr(slot, "count", 1) or 1)))
            continue
        other += 1
    if purchase_times:
        completed.sort(key=lambda k: purchase_times.get(k, -1.0))
    return RecoInput(
        champion_key=champ, level=int(state.me.level), gold=float(state.me.current_gold),
        game_time=float(state.game_time), completed=tuple(completed), components=tuple(comps),
        doran_key=doran, boots_key=boots, other_slots=other,
        abilities=dict(state.me.abilities) if state.me.abilities else None,
        keystone=me_p.keystone, purchase_times=dict(purchase_times or {}),
        enemies=tuple(enemies_from_state(state, sd, tracker)), extras=dict(extras or {}),
        quest_boots_slot=quest_boots_slot)


def unsupported_recommendation(champion_key: str) -> Recommendation:
    """미지원 챔피언 표시용 한 줄([미지원])."""
    return Recommendation(-1, "", (), 0, 0, math.nan, math.nan, 0.0, 0.0, {}, None,
                          (TAG_UNSUPPORTED,), f"{champion_key}: adc_sim 미지원 챔피언 — 추천 없음")


# 이 모듈이 기대는 가정/근사(리포트·DESIGN 갱신용).
ASSUMPTIONS = (
    "[가정] 미래 상태(룩어헤드)도 현재 레벨·스킬·대표 타깃 그대로(context_fn 으로 교체 가능).",
    "[가정] 스킬 레벨 미제공 시 표준 오더(1~3레벨 한 개씩, R 6/11/16, max_order 순 마스터).",
    "[가정] R 미습득(레벨<6)·0랭크 스킬은 1랭크로 바닥 처리(생성자 색인 보호).",
    "[가정] 보조 룬 기본 CutDown(저장소 관례). 모델 밖 키스톤은 룬 없음 + [근사].",
    "[가정] 윤탈: 구매 시각 있으면 챔피언별 구매 치확→25% 를 300초 선형, 없으면 저장소 규약.",
    "[가정] 도란 판매 환급 40%, 판매는 칸이 넘칠 때만.",
    "[가정] 일반 6칸 + 26.1 원딜 퀘스트 완료 시 신발 별도 칸; auto 는 15:00 이후 완료로 추정.",
    "[미확인] 안개 속 적 아이템은 마지막 관측값일 수 있음 — 계산은 그대로, 근거에 표시만.",
    "[근사] 하위템·모델 밖 완성템은 ITEM_CATALOG 정적 스탯만(create_catalog_item allow_unsupported).",
    "[근사] 타깃 EHP 정렬은 물리비중 혼합 저항(챔피언별 phys_share).",
    "[근사] 위협 콜백이 없으면 원시 1000 DPS 를 적 AD/AP 골드 비로 나눈 명목 위협.",
    "[근사] 룩어헤드 하프 후보는 보유 하위템 상위집합만 — y 하프에도 같은 필터(공유 재료 과제약 가능).",
)

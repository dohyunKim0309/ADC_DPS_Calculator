"""adc_sim 어댑터 — (챔피언, 레벨, 스킬, 룬, 아이템, 타깃) → DPS.

DESIGN §4: 챔피언별 `simulate_*_core_path` 는 레벨·타깃·룬이 하드코딩돼 있어 쓰지 않는다.
대신 그 함수들이 하는 일을 **같은 순서로** 재현한다:

    챔피언 서브클래스(레벨, 스킬 레벨) → set_rune(키스톤) → set_sub_rune(보조)
    → [set_target_count] → add_item(도란, 신발, 완성템…, 하위템…)
    → bonus_as_percent += 룬 공속 + 파편 공속, bonus_ad += 파편 AD
    → engine.run_simulation(champion, Target, skill_plan=챔피언별, respawn_to_full_kills=K)

챔피언별 skill_plan·생성자 옵션은 저장소 시뮬(simulations/<champ>.py)의 값을 그대로 옮겼다
(골든 테스트 `tests/coach/test_reco_adapter.py` 가 Yunara·KaiSa·Jhin 을 1e-6 상대오차로 대조한다).

메모이즈 키 = (챔피언, 레벨, 스킬, 정렬된 아이템 멀티셋(+윤탈 치확), 정렬된 하위템, 룬,
extras, 양자화 타깃(HP 100 / 저항 5 단위), K). 양자화를 켜면 **양자화된 타깃으로 시뮬**한다
(키와 값이 어긋나지 않도록).

`adc_sim/` 은 읽기 전용 — 이 모듈은 import 만 한다.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Mapping

from adc_sim import champion as _champ
from adc_sim import runes as _runes
from adc_sim.data.items_data import ITEM_CATALOG, ITEMS
from adc_sim.data.items_registry import create_catalog_item, create_item_from_key
from adc_sim.engine import run_simulation

from coach.reco.types import TAG_APPROX, TAG_ASSUME, TargetSpec

# 거인 학살자 판정 추가체력 기준선 — target_archetypes.BONUS_HP_BASELINE 과 같은 규약.
BONUS_HP_BASELINE = 1600


class UnsupportedChampion(ValueError):
    """adc_sim 에 모델이 없는 챔피언. 조용히 다른 챔피언으로 대체하지 않는다(DESIGN §4)."""


# ── 챔피언 테이블 ───────────────────────────────────────────────────────────
# skill_plan / 생성자 옵션은 각 simulate_*_core_path 와 동일(출처 주석).
_KAISA_PLAN = {  # simulations/kaisa.py simulate_kaisa_core_path
    "manual_casts": [(0.0, "e"), (0.0, "q"), (0.0, "w")],
    "auto_cast": {"q": True, "w": True, "e": True, "r": False},
    "auto_order": ["q", "w", "e", "r"],
}
_CORKI_PLAN = {  # simulations/corki.py include_w=True(기본)
    "manual_casts": [(0.0, "e"), (0.0, "q"), (0.0, "w"), (1.5, "r")],
    "auto_cast": {"e": True, "q": True, "w": True, "r": True},
    "auto_order": ["e", "q", "w", "r"],
}
_EZREAL_PLAN = {  # simulations/ezreal.py include_we=True(기본)
    "manual_casts": [(0.0, "q"), (0.0, "w"), (0.0, "e")],
    "auto_cast": {"q": True, "w": True, "e": True},
    "auto_order": ["q", "w", "e"],
}
_COGMAW_PLAN = {  # simulations/cogmaw.py
    "manual_casts": [(0.0, "w")],
    "auto_cast": {"q": True, "w": True, "e": True, "r": True},
    "auto_order": ["w", "q", "e", "r"],
}
_VAYNE_PLAN = {  # simulations/vayne.py
    "manual_casts": [(0.0, "r")],
    "auto_cast": {"q": True, "r": False},
    "auto_order": ["q"],
}
_AZIR_PLAN = {  # simulations/azir.py
    "manual_casts": [(0.0, "belt")],
    "auto_cast": {"q": True, "w": True, "e": True, "r": True},
    "auto_order": ["w", "e", "r", "q"],
}
_JINX_PLAN = {"auto_cast": {"w": True}}  # simulations/jinx.py


@dataclass(frozen=True)
class ChampionModel:
    """챔피언 하나의 어댑터 설정.

    skills:     생성자가 받는 스킬 인자 이름(소문자) — 이 순서로 ability_levels 에서 꺼낸다.
    max_order:  기본 스킬 오더(라이브 스킬 레벨이 없을 때) [가정].
    yuntal_key: 저장소 풀이 쓰는 윤탈 키("yuntal25" 또는 "yuntal").
    yuntal_purchase_crit: 저장소의 "구매 코어 시점" 윤탈 치확 가정(이후 25%).
    default_extras: 저장소 시뮬의 기본 extras(예: 유나라 파편 공속 10% + AD 5.4).
    phys_share: 내 피해 중 물리 비중 근사(타깃 EHP 정렬용) [가정].
    sim_module:  후보 풀(CANDIDATES_BY_SLOT)을 가진 simulations 모듈 이름.
    """

    cls_name: str
    skills: tuple[str, ...]
    max_order: str
    skill_plan: Mapping | None = None
    ctor_kwargs: Mapping = field(default_factory=dict)
    yuntal_key: str = "yuntal25"
    yuntal_purchase_crit: float = 0.0
    default_extras: Mapping = field(default_factory=dict)
    phys_share: float = 0.85
    sim_module: str = ""


CHAMPIONS: dict[str, ChampionModel] = {
    "Ashe": ChampionModel("Ashe", ("q",), "QWE", None, yuntal_purchase_crit=0.10,
                          sim_module="ashe"),
    # 징크스: jinx.py 랭킹 기본 = 로켓(fishbones) 모드, 미니건 스택 0.
    "Jinx": ChampionModel("Jinx", ("q", "w"), "QWE", _JINX_PLAN,
                          ctor_kwargs={"minigun_stacks": 0, "q_mode": "fishbones"},
                          yuntal_purchase_crit=0.10, sim_module="jinx"),
    "Yunara": ChampionModel("Yunara", ("q", "w", "r"), "QWE", None,
                            yuntal_purchase_crit=0.0,
                            default_extras={"shard_as": 0.10, "shard_ad": 5.4},
                            sim_module="yunara"),
    "KaiSa": ChampionModel("KaiSa", ("q", "w", "e", "r"), "QEW", _KAISA_PLAN,
                           yuntal_key="yuntal", yuntal_purchase_crit=0.10, sim_module="kaisa"),
    "Corki": ChampionModel("Corki", ("q", "e", "r", "w"), "QEW", _CORKI_PLAN,
                           yuntal_key="yuntal", yuntal_purchase_crit=0.05, sim_module="corki"),
    "Ezreal": ChampionModel("Ezreal", ("q", "w", "e", "r"), "QWE", _EZREAL_PLAN,
                            yuntal_key="yuntal", yuntal_purchase_crit=0.05, sim_module="ezreal"),
    "KogMaw": ChampionModel("CogMaw", ("q", "w", "e", "r"), "WQE", _COGMAW_PLAN,
                            yuntal_key="yuntal", yuntal_purchase_crit=0.25,  # cogmaw: 구분 없음
                            phys_share=0.5, sim_module="cogmaw"),
    "Vayne": ChampionModel("Vayne", ("q", "w", "e", "r"), "QWE", _VAYNE_PLAN,
                           ctor_kwargs={"q_first_wall_reset_only": True},
                           yuntal_purchase_crit=0.0, sim_module="vayne"),
    "Azir": ChampionModel("Azir", ("q", "w", "e", "r"), "WQE", _AZIR_PLAN,
                          phys_share=0.1, sim_module="azir"),
    # 진: simulations/jhin.py simulate_jhin_core_path — 생성자 Jhin(level, q_level, w_level),
    # skill_plan 없음(Q·W 시전 자리는 챔피언이 정한다), 윤탈 구매 코어 0% → 이후 25%,
    # 파편 공속 10% + AD 5.4. 기본 오더 QWE 는 [H-JHIN-SKILL] 표(Q 1·4·5·7·9, W 2·8·10·12·13)와
    # 1~18레벨 모두 같다(테스트). E·R 미모델이라 피해는 전부 물리(phys_share 1.0).
    "Jhin": ChampionModel("Jhin", ("q", "w"), "QWE", None, yuntal_purchase_crit=0.0,
                          default_extras={"shard_as": 0.10, "shard_ad": 5.4},
                          phys_share=1.0, sim_module="jhin"),
}
# 표시명/별칭 → DDragon 키.
_CHAMP_ALIASES = {
    "cogmaw": "KogMaw", "kogmaw": "KogMaw", "kog'maw": "KogMaw", "코그모": "KogMaw",
    "kaisa": "KaiSa", "kai'sa": "KaiSa", "카이사": "KaiSa", "ashe": "Ashe", "애쉬": "Ashe",
    "jinx": "Jinx", "징크스": "Jinx", "yunara": "Yunara", "유나라": "Yunara",
    "corki": "Corki", "코르키": "Corki", "ezreal": "Ezreal", "이즈리얼": "Ezreal",
    "vayne": "Vayne", "베인": "Vayne", "azir": "Azir", "아지르": "Azir",
    "jhin": "Jhin", "진": "Jhin",
}


def resolve_champion(champion_key: str) -> str:
    """DDragon 키/표시명 → CHAMPIONS 키. 모델 밖이면 UnsupportedChampion."""
    if champion_key in CHAMPIONS:
        return champion_key
    alias = _CHAMP_ALIASES.get(str(champion_key).strip().lower())
    if alias is None:
        alias = _CHAMP_ALIASES.get(str(champion_key).strip())
    if alias is None:
        raise UnsupportedChampion(f"adc_sim 미지원 챔피언: {champion_key}")
    return alias


def champion_model(champion_key: str) -> ChampionModel:
    """챔피언 키의 어댑터 설정."""
    return CHAMPIONS[resolve_champion(champion_key)]


# ── 룬 매핑 ────────────────────────────────────────────────────────────────
# 라이브 키스톤(ko/en 표시명 또는 perk id 문자열) → adc_sim 룬 클래스 이름.
_KEYSTONES = {
    "lethaltempo": "LethalTempo", "lethal tempo": "LethalTempo", "치명적 속도": "LethalTempo",
    "8008": "LethalTempo",
    "presstheattack": "PressTheAttack", "press the attack": "PressTheAttack",
    "집중 공격": "PressTheAttack", "8005": "PressTheAttack",
    "conqueror": "Conqueror", "정복자": "Conqueror", "8010": "Conqueror",
}
_SUB_RUNES = {"CutDown", "CoupDeGrace"}


def resolve_keystone(name) -> str | None:
    """라이브 키스톤 → 룬 클래스 이름. 모델 밖이면 None(호출자가 [근사] 태그)."""
    if name is None:
        return None
    if isinstance(name, int):
        name = str(name)
    if name in ("LethalTempo", "PressTheAttack", "Conqueror"):
        return name
    return _KEYSTONES.get(str(name).strip().lower()) or _KEYSTONES.get(str(name).strip())


# ── 스킬 레벨 ──────────────────────────────────────────────────────────────
def default_ability_levels(champion_key: str, level: int) -> dict[str, int]:
    """라이브 스킬 레벨이 없을 때 쓰는 표준 오더 [가정].

    R 6/11/16, 1~3레벨에 기본 스킬 하나씩, 이후 max_order 순서로 마스터.
    스킬 랭크 상한 (레벨+1)//2 를 지킨다. 9/11레벨에서 베인 저장소 표(q5/w2, q5/w3)와 일치.
    """
    model = champion_model(champion_key)
    level = max(1, min(18, int(level)))
    r = 3 if level >= 16 else 2 if level >= 11 else 1 if level >= 6 else 0
    points = level - r
    ranks = {s: 0 for s in "QWE"}
    order = model.max_order
    cap = min(5, (level + 1) // 2)
    for skill in order[:min(3, points)]:
        ranks[skill] += 1
    remaining = points - min(3, points)
    for skill in order:
        add = min(remaining, cap - ranks[skill])
        if add > 0:
            ranks[skill] += add
            remaining -= add
    ranks["R"] = r
    return ranks


# ── 시뮬 스펙 ──────────────────────────────────────────────────────────────
def _freeze(mapping) -> tuple:
    """dict → 정렬된 (키, 값) 튜플(해시 가능)."""
    if not mapping:
        return ()
    if isinstance(mapping, tuple):
        return tuple(sorted(mapping))
    return tuple(sorted((str(k), v) for k, v in dict(mapping).items()))


@dataclass(frozen=True)
class LiveSimSpec:
    """한 번의 DPS 시뮬 설정.

    item_keys:       ITEMS 키(도란·신발 포함). 순서는 add_item 순서(저장소: 도란→신발→코어).
    component_names: ITEM_CATALOG 이름(하위템 / 모델 밖 완성템 — 스탯 근사).
    ability_levels:  {"Q":..,"W":..,"E":..,"R":..} 또는 그 튜플. 비면 기본 오더 [가정].
    keystone:        "LethalTempo"|"PressTheAttack"|"Conqueror"|라이브 이름|None.
    yuntal_crit:     윤탈 치확 오버라이드(None = 데이터 기본 25%).
    extras:          sub_rune("CutDown"/"CoupDeGrace"/None, 기본 CutDown), shard_as, shard_ad,
                     rune_as_bonus, target_count, quest_complete(아지르), rune_lifesteal.
                     챔피언 default_extras 위에 덮어쓴다.
    """

    champion_key: str
    level: int
    ability_levels: tuple = ()
    keystone: str | None = "LethalTempo"
    item_keys: tuple[str, ...] = ()
    component_names: tuple[str, ...] = ()
    yuntal_crit: float | None = None
    extras: tuple = ()

    def __post_init__(self):
        """dict 로 들어온 인자를 해시 가능한 튜플로 정규화한다."""
        object.__setattr__(self, "ability_levels", _freeze(self.ability_levels))
        object.__setattr__(self, "extras", _freeze(self.extras))
        object.__setattr__(self, "item_keys", tuple(self.item_keys))
        object.__setattr__(self, "component_names", tuple(self.component_names))

    def extras_dict(self) -> dict:
        """챔피언 기본 extras + 스펙 extras."""
        merged = dict(champion_model(self.champion_key).default_extras)
        merged.update(dict(self.extras))
        return merged

    def abilities(self) -> dict[str, int]:
        """스킬 레벨(대문자 키). 비어 있으면 기본 오더."""
        if self.ability_levels:
            return {str(k).upper(): int(v) for k, v in self.ability_levels}
        return default_ability_levels(self.champion_key, self.level)


def spec_tags(spec: LiveSimSpec) -> tuple[str, ...]:
    """스펙이 근사/가정에 기대는지 표시 태그로 반환한다."""
    tags = []
    if any(ITEM_CATALOG.get(n, {}).get("effect_status") == "unsupported"
           for n in spec.component_names):
        tags.append(TAG_APPROX)
    if spec.keystone is not None and resolve_keystone(spec.keystone) is None:
        tags.append(TAG_APPROX)
    if not spec.ability_levels or spec.level < 6:
        tags.append(TAG_ASSUME)
    return tuple(dict.fromkeys(tags))


# ── 타깃 ────────────────────────────────────────────────────────────────────
def quantize_target(hp, armor, mr, bonus_hp=None):
    """메모이즈용 양자화 — HP 100 단위, 저항 5 단위(반올림)."""
    q_hp = int(round(hp / 100.0)) * 100
    q_ar = int(round(armor / 5.0)) * 5
    q_mr = int(round(mr / 5.0)) * 5
    q_bonus = None if bonus_hp is None else int(round(bonus_hp / 100.0)) * 100
    return max(100, q_hp), q_ar, q_mr, q_bonus


def make_target(hp, armor, mr, bonus_hp=None):
    """저장소 규약으로 엔진 Target 생성(bonus_hp 없으면 max(0, hp−1600))."""
    if bonus_hp is None:
        bonus_hp = max(0, hp - BONUS_HP_BASELINE)
    return _champ.Target(hp=hp, armor=armor, magic_resist=mr, bonus_hp=bonus_hp)


def _target_tuple(target, quantize):
    """TargetSpec/Target/dict/튜플 → (hp, armor, mr, bonus_hp)."""
    if isinstance(target, TargetSpec):
        t = (target.hp, target.armor, target.mr, target.bonus_hp)
    elif isinstance(target, _champ.Target):
        t = (target.max_hp, target.armor, target.magic_resist, target.bonus_hp)
    elif isinstance(target, Mapping):
        t = (target["hp"], target["armor"], target.get("mr", target.get("magic_resist")),
             target.get("bonus_hp"))
    else:
        t = tuple(target) + (None,) * (4 - len(tuple(target)))
    return quantize_target(*t) if quantize else t


# ── 챔피언 생성 ────────────────────────────────────────────────────────────
def build_champion(spec: LiveSimSpec):
    """스펙대로 챔피언 인스턴스(아이템·룬 장착, 전투 전)를 만든다.

    반환: (champion, total_cost). 룬 인스턴스는 상태(스택)를 가지므로 매번 새로 만든다.
    """
    model = champion_model(spec.champion_key)
    cls = getattr(_champ, model.cls_name)
    ab = spec.abilities()
    extras = spec.extras_dict()
    kwargs = {"level": int(spec.level)}
    for skill in model.skills:
        # 0 랭크(미습득)는 생성자 배열 색인이 깨지므로 1로 바닥 처리 [가정].
        kwargs[f"{skill}_level"] = max(1, min(5 if skill != "r" else 3, int(ab.get(skill.upper(), 1))))
    kwargs.update(model.ctor_kwargs)
    if model.cls_name == "Azir":
        # [가정] 미드 퀘스트 완료 = 11레벨 이상(azir.py 는 코어 ≥2 = 11레벨부터).
        kwargs["quest_complete"] = bool(extras.get("quest_complete", spec.level >= 11))
    champ = cls(**kwargs)

    keystone = resolve_keystone(spec.keystone) if spec.keystone is not None else None
    if keystone is not None:
        champ.set_rune(getattr(_runes, keystone)())
    sub = extras.get("sub_rune", "CutDown")
    if sub:
        if sub not in _SUB_RUNES:
            raise ValueError(f"Unknown sub rune: {sub}")
        champ.set_sub_rune(getattr(_runes, sub)())
    target_count = int(extras.get("target_count", 1))
    if target_count != 1:
        champ.set_target_count(target_count)

    items = []
    for key in spec.item_keys:
        if key in ("yuntal", "yuntal25"):
            items.append(create_item_from_key(key, yuntal_crit=spec.yuntal_crit))
        elif key in ITEMS:
            items.append(create_item_from_key(key))
        else:
            raise ValueError(f"Unknown ITEMS key: {key}")
    for name in spec.component_names:
        items.append(create_catalog_item(name, allow_unsupported=True))
    total_cost = 0
    for item in items:
        total_cost += item.cost
        champ.add_item(item)
    champ.bonus_as_percent += float(extras.get("rune_as_bonus", 0.0))
    champ.bonus_as_percent += float(extras.get("shard_as", 0.0))
    champ.bonus_ad += float(extras.get("shard_ad", 0.0))
    if "rune_lifesteal" in extras:
        champ.rune_lifesteal = float(extras["rune_lifesteal"])
    return champ, total_cost


def item_cost(spec: LiveSimSpec) -> int:
    """스펙 아이템 총 가치(골드) — 시뮬 없이 데이터만."""
    return (sum(ITEMS[k]["cost"] for k in spec.item_keys)
            + sum(ITEM_CATALOG[n]["cost"] for n in spec.component_names))


# ── DPS + 메모 ─────────────────────────────────────────────────────────────
class DpsMemo:
    """스레드 안전 LRU 메모. `sims` 는 실제 엔진 호출 수(측정용)."""

    def __init__(self, maxsize=200_000):
        self.maxsize = maxsize
        self._data: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.sims = 0
        self.hits = 0

    def get(self, key):
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return self._data[key]
        return None

    def put(self, key, value):
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            if len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def clear(self):
        with self._lock:
            self._data.clear()
            self.sims = 0
            self.hits = 0

    def __len__(self):
        return len(self._data)


DEFAULT_MEMO = DpsMemo()


def memo_key(spec: LiveSimSpec, target, k=2, quantize=True):
    """메모 키 — 아이템은 멀티셋(정렬), 타깃은 양자화(옵션)."""
    model_key = resolve_champion(spec.champion_key)
    yuntal = spec.yuntal_crit if any(k_ in ("yuntal", "yuntal25") for k_ in spec.item_keys) else None
    return (model_key, int(spec.level), spec.ability_levels or tuple(
                sorted(spec.abilities().items())),
            resolve_keystone(spec.keystone) if spec.keystone is not None else None,
            tuple(sorted(spec.item_keys)), yuntal, tuple(sorted(spec.component_names)),
            spec.extras, _target_tuple(target, quantize), int(k), bool(quantize))


def dps(spec: LiveSimSpec, target, k: int = 2, quantize: bool = True, memo: DpsMemo | None = None):
    """스펙 vs 타깃 DPS(엔진 run_simulation, respawn_to_full_kills=k). 메모이즈.

    target: TargetSpec | adc_sim Target | {"hp","armor","mr","bonus_hp"} | (hp, armor, mr[, bonus]).
    quantize=True 면 HP 100·저항 5 단위로 반올림한 타깃으로 시뮬한다(키와 일치).
    """
    memo = DEFAULT_MEMO if memo is None else memo
    key = memo_key(spec, target, k, quantize)
    cached = memo.get(key)
    if cached is not None:
        return cached
    hp, armor, mr, bonus = _target_tuple(target, quantize)
    champ, _cost = build_champion(spec)
    model = champion_model(spec.champion_key)
    plan = None if model.skill_plan is None else _copy_plan(model.skill_plan)
    _, value, _ = run_simulation(champ, make_target(hp, armor, mr, bonus), verbose=False,
                                 skill_plan=plan, respawn_to_full_kills=int(k))
    memo.sims += 1
    memo.put(key, value)
    return value


def _copy_plan(plan):
    """skill_plan 은 엔진이 리스트를 소비할 수 있으므로 호출마다 복사한다."""
    return {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v)
            for k, v in plan.items()}


def champion_snapshot(spec: LiveSimSpec):
    """전투 없이 스탯만 반영한 챔피언(EHP 계산용). 경계 빛 스택은 풀스택 [H-EHP-TERMINUS-1]."""
    champ, cost = build_champion(spec)
    for item in champ.inventory:
        applier = getattr(item, "apply_full_light_stacks", None)
        if applier is not None:
            applier(champ, stacks=3)
    return champ, cost

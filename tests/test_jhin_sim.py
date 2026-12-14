# -*- coding: utf-8 -*-
"""오만(Hubris) 아이템 데이터 + 진 1~5코어 탐색 시뮬(`adc_sim.simulations.jhin`) 검증."""
import pytest

from adc_sim.data.items_data import ITEM_CATALOG_NAMES, ITEMS, pen_rule_ok
from adc_sim.data.items_registry import create_item_from_key
from adc_sim.data.recipe_states import half_core_candidates
from adc_sim.item_base import Item
from adc_sim.runes import LethalTempo, PressTheAttack
from adc_sim.simulations import jhin as J


def test_hubris_item():
    """DDragon 16.24.1(6697)·CDragon bin·Wiki: 2800골드, AD 55, 물리 관통 18, 스킬 가속 10."""
    spec = ITEMS["hubris"]
    assert spec["cost"] == 2800
    assert spec["stats"] == {"ad": 55, "lethality": 18, "cdr": 10}
    assert spec["recipe"] == ("톱날 단검", "콜필드의 전투 망치")
    item = create_item_from_key("hubris")
    assert item.cost == 2800
    assert (item.stats["ad"], item.stats["lethality"], item.stats["cdr"]) == (55, 18, 10)
    assert item.stats["crit"] == 0 and item.stats["as"] == 0
    assert ITEM_CATALOG_NAMES["hubris"] == "오만"


def test_hubris_is_stat_only_and_independent_per_instance():
    """[H-HUBRIS-STATS-ONLY] 처치 스택 패시브는 모델 밖 — 온힛·증폭 훅은 기본(0)이다."""
    a, b = create_item_from_key("hubris"), create_item_from_key("hubris")
    assert type(a) is Item
    assert a is not b and a.stats is not b.stats
    assert a.name == "Hubris"


def test_hubris_has_half_core_states():
    """조합식(톱날 단검 + 콜필드)이 있어 하프 코어 후보가 나온다."""
    assert half_core_candidates("hubris")


def test_hubris_maps_from_ddragon():
    from coach.data.static import StaticData
    assert StaticData.load(allow_fetch=False).adc_key(6697) == "hubris"


def test_skill_levels():
    """[H-JHIN-SKILL] Q 1·4·5·7·9, W 2·8·10·12·13 레벨."""
    assert J.skill_levels(9) == (5, 2)
    assert J.skill_levels(11) == (5, 3)
    assert J.skill_levels(13) == (5, 5)
    assert J.skill_levels(1) == (1, 1)


def test_pool_and_slot_rules():
    """풀 = 트리스타나 15종(2026-12-15 시점) + 오만. 1슬롯엔 관통템(도미닉·필멸자) 없음, 윤탈은 2슬롯까지."""
    assert J.CORE_POOL == [
        "kraken", "yuntal25", "navori", "ie", "ldr", "collector", "c44", "storm", "pd", "runaan",
        "guinsoo", "bot", "terminus", "statikk", "mortal", "hubris",
    ]
    assert "hubris" in J.CANDIDATES_BY_SLOT[1]
    assert not {"ldr", "mortal"} & set(J.CANDIDATES_BY_SLOT[1])
    assert "yuntal25" in J.CANDIDATES_BY_SLOT[2] and "yuntal25" not in J.CANDIDATES_BY_SLOT[3]
    assert set(J.ITEM_SHORT) >= set(J.CORE_POOL)


def test_control_path_legal_and_in_pool():
    assert J.CONTROL_PATHS == {"오만-유무-무한-징수-도미닉": ("hubris", "pd", "ie", "collector", "ldr")}
    for path in J.CONTROL_PATHS.values():
        assert pen_rule_ok(path)
        for slot, key in enumerate(path, start=1):
            assert key in J.CANDIDATES_BY_SLOT[slot]


def test_core_path_runs_and_gold():
    dps, gold = J.simulate_jhin_core_path(("hubris", "pd", "ie"), 3)
    pkg = J.DEFAULT_PACKAGE
    start = ITEMS[pkg["doran"]]["cost"] + ITEMS[pkg["boots"]]["cost"]
    assert dps > 0
    assert gold == start + 2800 + 2650 + 3500


def test_pta_rune_differs():
    path = ("hubris", "pd", "ie")
    lt, _ = J.simulate_jhin_core_path(path, 3, rune_cls=LethalTempo)
    pta, _ = J.simulate_jhin_core_path(path, 3, rune_cls=PressTheAttack)
    assert pta != pytest.approx(lt, rel=1e-9)
    assert J.RUNES == {"lt": LethalTempo, "pta": PressTheAttack}


def test_half_tier_runs_and_gold():
    """오만 완성 + 유령 무희 하위템 보유 구간: 골드 = 시작템 + 2800 + 하위템 합."""
    cost, comps = half_core_candidates("pd")[0]
    dps, gold = J.simulate_jhin_half_tier(("hubris",), "pd", comps)
    pkg = J.DEFAULT_PACKAGE
    start = ITEMS[pkg["doran"]]["cost"] + ITEMS[pkg["boots"]]["cost"]
    assert dps > 0
    assert gold == start + 2800 + cost


def test_sim_cache_passes_rune():
    """SimCache 가 룬 종류를 시뮬에 넘긴다(LT·PtA 결과가 갈린다)."""
    path = ("hubris", "pd")
    lt = J.SimCache(rune_cls=LethalTempo).sim(path)
    pta = J.SimCache(rune_cls=PressTheAttack).sim(path)
    assert lt == J.simulate_jhin_core_path(path, 2, rune_cls=LethalTempo)
    assert pta == J.simulate_jhin_core_path(path, 2, rune_cls=PressTheAttack)
    assert lt[0] != pytest.approx(pta[0], rel=1e-9)


def test_run_cli_parses_target_rune_gamma(monkeypatch):
    """`target=` · `rune=` · γ 숫자를 받아 main 에 넘긴다(아키타입은 끝나면 되돌린다)."""
    seen = {}
    monkeypatch.setattr(J, "main", lambda gamma=None, rune_cls=LethalTempo: seen.update(g=gamma, r=rune_cls))
    try:
        J.run_cli(["target=tank", "rune=pta", "0.7"])
        assert seen == {"g": 0.7, "r": PressTheAttack}
        assert J.ACTIVE_ARCHETYPE == "tank"
        J.run_cli([])
        assert seen == {"g": None, "r": LethalTempo}
        with pytest.raises(ValueError):
            J.run_cli(["rune=conq"])
    finally:
        J.set_target_archetype(J.DEFAULT_ARCHETYPE)

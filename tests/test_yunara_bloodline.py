# -*- coding: utf-8 -*-
"""핏빛길(생명력 흡수 6.75%)이 유나라 시뮬의 회복량에만 들어가고 DPS 는 그대로인지."""
import pytest

from adc_sim.data.items_data import ADC_PACKAGES_VIABLE, BLOODLINE_LIFESTEAL
from adc_sim.simulations.yunara import (
    SHARD_SCENARIOS, SimCache, simulate_yunara_core_path, simulate_yunara_half_tier,
)

KW = dict(doran_key="doranbow", boots_key="berserker", rune_as_bonus=0.0, return_sustain=True)
PATH = ["kraken", "runaan"]


def test_bloodline_raises_healing_not_dps():
    dps0, gold0, sus0 = simulate_yunara_core_path(PATH, 2, **KW)
    dps1, gold1, sus1 = simulate_yunara_core_path(PATH, 2, rune_lifesteal=BLOODLINE_LIFESTEAL, **KW)
    assert dps1 == pytest.approx(dps0)
    assert gold1 == gold0
    assert sus1["total_healing"] > sus0["total_healing"] * 1.5


def test_half_tier_accepts_bloodline_without_changing_dps():
    kw = dict(doran_key="doranbow", boots_key="berserker")
    base = simulate_yunara_half_tier(["kraken"], "runaan", ("열정의 검",), **kw)
    with_rune = simulate_yunara_half_tier(["kraken"], "runaan", ("열정의 검",),
                                          rune_lifesteal=BLOODLINE_LIFESTEAL, **kw)
    assert with_rune == pytest.approx(base)


def test_simcache_passes_package_bloodline():
    shard = SHARD_SCENARIOS["AS10%+AD5.4"]
    by_label = {p["label"]: p for p in ADC_PACKAGES_VIABLE}
    zerk = SimCache(by_label["Bow+Zerk"], 1, shard)
    glut = SimCache(by_label["Bow+Glut"], 1, shard)
    assert zerk.kw["rune_lifesteal"] == BLOODLINE_LIFESTEAL
    assert glut.kw["rune_lifesteal"] == 0.0
    assert zerk.healing(("kraken",)) > 0.0

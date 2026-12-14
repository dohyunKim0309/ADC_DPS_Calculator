# -*- coding: utf-8 -*-
"""핏빛길(생명력 흡수 6.75%)이 애쉬·베인 시뮬의 회복량에만 들어가고 DPS 는 그대로인지.

사용자 승인 2026-12-15. 그 전에는 핏빛길 시나리오·패키지가 공속 0 만 반영하고 `rune_lifesteal` 을
넘기지 않아 회복·생존성 열이 낮게 나왔다(DPS 는 무관). 유나라 시뮬(`tests/test_yunara_bloodline.py`)과 같은 규약.
"""
from adc_sim.data.items_data import ADC_PACKAGES, BLOODLINE_LIFESTEAL
from adc_sim.runes import CutDown, PressTheAttack
from adc_sim.simulations import ashe, vayne


def _ashe_run(**extra):
    return ashe.simulate_ashe_core_path(["kraken", "pd", "ie"], 3, doran_key="doranblade",
                                        boots_key="berserker", rune_as_bonus=0.0,
                                        return_sustain=True, **extra)


def _vayne_run(**extra):
    return vayne.simulate_vayne_core_path(["botrk", "guinsoo", "terminus"], 3, doran_key="doranbow",
                                          boots_key="glutton", rune_as_bonus=0.0,
                                          keystone_cls=PressTheAttack, sub_rune_cls=CutDown,
                                          return_sustain=True, **extra)


def test_ashe_bloodline_raises_healing_not_dps():
    dps0, gold0, sus0 = _ashe_run()
    dps1, gold1, sus1 = _ashe_run(rune_lifesteal=BLOODLINE_LIFESTEAL)
    assert dps1 == dps0                     # 비트 단위로 같다 — 회복은 전투에 되먹임되지 않는다
    assert gold1 == gold0
    assert sus1["lifesteal_rate"] == sus0["lifesteal_rate"] + BLOODLINE_LIFESTEAL
    assert sus1["total_healing"] > sus0["total_healing"]


def test_vayne_bloodline_raises_healing_not_dps():
    dps0, gold0, sus0 = _vayne_run()
    dps1, gold1, sus1 = _vayne_run(rune_lifesteal=BLOODLINE_LIFESTEAL)
    assert dps1 == dps0
    assert gold1 == gold0
    assert sus1["lifesteal_rate"] == sus0["lifesteal_rate"] + BLOODLINE_LIFESTEAL
    assert sus1["total_healing"] > sus0["total_healing"]


def test_ashe_main_passes_package_bloodline(monkeypatch):
    """애쉬 기본 탐색은 패키지 A(핏빛길)에만 피흡을 넘긴다 — 캐시와 회복 표 둘 다."""
    caches, printed = [], []
    monkeypatch.setattr(ashe, "solve_greedy", lambda cache, gamma: caches.append(cache) or {"steps": []})
    monkeypatch.setattr(ashe, "print_scenario", lambda *a, **kw: printed.append(kw))

    ashe.main(gamma=0.8)

    expected = [pkg["bloodline_lifesteal"] for pkg in ADC_PACKAGES]
    assert expected == [BLOODLINE_LIFESTEAL, 0.0]
    assert [c.kw["rune_lifesteal"] for c in caches] == expected
    assert [kw["rune_lifesteal"] for kw in printed] == expected


def test_ashe_print_scenario_simulates_healing_with_bloodline(monkeypatch):
    """회복 열을 만드는 재시뮬에 rune_lifesteal 이 그대로 들어간다."""
    seen = []
    real = ashe.simulate_ashe_core_path

    def spy(*args, **kwargs):
        seen.append(kwargs.get("rune_lifesteal"))
        return real(*args, **kwargs)

    monkeypatch.setattr(ashe, "simulate_ashe_core_path", spy)
    step = {"slot": 1, "item": "kraken", "score": 0.0, "dps": 0.0, "gold": 0.0,
            "marginal_dpg": 0.0, "alternatives": []}
    cache = ashe.SimCache("doranblade", "berserker", 0.0, rune_lifesteal=BLOODLINE_LIFESTEAL)
    ashe.print_scenario("A", {"trajectory": ["kraken"], "steps": [step]}, cache,
                        rune_lifesteal=BLOODLINE_LIFESTEAL)
    assert seen == [BLOODLINE_LIFESTEAL]


def test_vayne_scenarios_pass_bloodline_only_for_bloodline_runes(monkeypatch):
    """베인 8시나리오는 핏빛길(공속 0)에만 피흡을 넘기고, 민첩함(공속 18%)은 0 이다."""
    captured = []
    monkeypatch.setattr(vayne, "_run_scenarios", lambda scenarios, gamma: captured.extend(scenarios))
    vayne.main(gamma=0.8)
    vayne.main_pta_alacrity_sub_runes(gamma=0.8)

    assert len(captured) == 10
    for label, _ks, _sub, rune_as, rune_lifesteal in captured:
        if "핏빛길" in label:
            assert (rune_as, rune_lifesteal) == (0.0, BLOODLINE_LIFESTEAL), label
        else:
            assert "민첩함" in label
            assert (rune_as, rune_lifesteal) == (0.18, 0.0), label


def test_vayne_run_scenarios_wires_bloodline_to_cache_and_table(monkeypatch):
    caches, printed = [], []
    monkeypatch.setattr(vayne, "solve_greedy", lambda cache, gamma: caches.append(cache) or {"steps": []})
    monkeypatch.setattr(vayne, "print_scenario", lambda *a, **kw: printed.append(kw))

    vayne._run_scenarios([("핏빛길", PressTheAttack, CutDown, 0.0, BLOODLINE_LIFESTEAL),
                          ("민첩함", PressTheAttack, CutDown, 0.18, 0.0)], gamma=0.8)

    assert [c.kw["rune_lifesteal"] for c in caches] == [BLOODLINE_LIFESTEAL, 0.0]
    assert [kw["rune_lifesteal"] for kw in printed] == [BLOODLINE_LIFESTEAL, 0.0]

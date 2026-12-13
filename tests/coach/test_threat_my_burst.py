"""threat.my_burst — 엔진 무수정 훅(시간창 피해·TTK)이 엔진 원래 결과와 일치하는지."""
import pytest

from adc_sim import engine
from adc_sim.champion import Ashe, Champion, Target
from adc_sim.data.items_registry import create_item_from_key
from adc_sim.runes import LethalTempo
from coach.threat.my_burst import estimate_my_burst, simulate_burst


def _ashe():
    a = Ashe(level=11)
    for k in ("kraken", "ie"):
        a.add_item(create_item_from_key(k))
    a.set_rune(LethalTempo())
    return a


def test_ttk_matches_plain_engine_single_kill():
    """훅을 단 시뮬의 처치 시각·DPS 가 순정 엔진(K=1, 같은 대상)과 같아야 한다."""
    _, dps, kill_time = engine.run_simulation(_ashe(), Target(1500, 60, 40, bonus_hp=0),
                                              verbose=False, respawn_to_full_kills=1)
    res = simulate_burst(_ashe(), 1500, 60, 40, bonus_hp=0)
    assert res["killed"] and res["ttk_s"] == pytest.approx(kill_time, abs=1e-3)
    assert res["dps"] == pytest.approx(dps, rel=1e-3)


def test_window_damage_and_kill_flags_consistent():
    res = estimate_my_burst(_ashe, {"hp": 1500, "armor": 60, "mr": 40})
    ttk = res["ttk_s"]
    assert res["kill_within"][4.0] == (ttk <= 4.0)
    assert res["kill_within"][2.0] == (ttk <= 2.0)
    assert res["damage_in_window"][2.0] <= res["damage_in_window"][4.0]
    if res["kill_within"][4.0]:
        assert res["damage_in_window"][4.0] >= 1500
    assert "대상 체력 미상 → 풀피 가정" in res["assumptions"]


def test_lower_current_hp_kills_faster():
    full = estimate_my_burst(_ashe, {"hp": 1500, "armor": 60, "mr": 40})
    low = estimate_my_burst(_ashe, {"hp": 1500, "armor": 60, "mr": 40, "current_hp": 400})
    assert low["ttk_s"] < full["ttk_s"]
    assert low["target_hp_start"] == 400


def test_unkillable_target_stops_at_max_time():
    res = estimate_my_burst(_ashe, {"hp": 1e7, "armor": 60, "mr": 40}, max_time=5.0)
    assert res["ttk_s"] is None and not res["killed"]
    assert res["kill_within"] == {2.0: False, 4.0: False}
    assert res["damage_in_window"][4.0] > 0


def test_instance_hook_removed_and_class_untouched():
    champ = _ashe()
    simulate_burst(champ, 1500, 60, 40)
    assert "advance_combat_time" not in vars(champ)
    assert Ashe.advance_combat_time is not None
    assert Champion.advance_combat_time.__qualname__ == "Champion.advance_combat_time"


def test_accepts_champion_instance_via_deepcopy():
    proto = _ashe()
    r1 = estimate_my_burst(proto, {"hp": 1500, "armor": 60, "mr": 40})
    r2 = estimate_my_burst(proto, {"hp": 1500, "armor": 60, "mr": 40})
    assert r1["ttk_s"] == r2["ttk_s"]  # 원본이 오염되지 않음

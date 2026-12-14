# -*- coding: utf-8 -*-
"""트리스타나 메커니즘 검증 — 수치(bin·Wiki 26.23)와 E 스택/폭발·Q 공속·나보리 쿨감."""
import pytest

from adc_sim.champion import Target, Tristana
from adc_sim.data.items_data import pen_rule_ok
from adc_sim.data.items_registry import create_item_from_key
from adc_sim.engine import run_simulation
from adc_sim.simulations import tristana as T


def _target():
    return Target(hp=3000, armor=100, magic_resist=50, bonus_hp=0)


def _trist(items=(), **kw):
    champ = Tristana(level=kw.pop("level", 18), **kw)
    for key in items:
        champ.add_item(create_item_from_key(key))
    return champ


def test_base_stats_match_sources():
    """bin CharacterRecord · Wiki: AD 60(+3.4), AS 0.656 / ratio 0.694 / +1.5%, 사거리 550."""
    t = _trist(level=1)
    assert t.base_ad == 60 and t.ad_growth == 3.4
    assert (t.base_as, t.as_ratio, t.as_growth) == (0.656, 0.694, 1.5)
    assert t.range == 550
    assert t.current_attack_speed == pytest.approx(0.656, abs=1e-3)
    assert (t.base_mana, t.mana_growth, t.base_mp5, t.mp5_growth) == (300.0, 32.0, 7.2, 0.45)


def test_skill_order_e_then_q():
    """E 9레벨 5랭크, Q 13레벨 5랭크 (E>Q>W 가정)."""
    assert T.skill_levels(8) == (2, 4)
    assert T.skill_levels(9) == (2, 5)
    assert T.skill_levels(11) == (3, 5)
    assert T.skill_levels(13) == (5, 5)


def test_e_damage_formula_full_stack_with_crit():
    """풀스택 = 최소 피해 ×2, 치확 100%·무한(치피 230%)이면 ×(1+0.4×1.3)=×1.52."""
    t = _trist(["ie", "pd", "navori", "c44"], e_level=5)   # 치확 100%
    assert t.crit_chance == pytest.approx(1.0)
    bonus_ad = t.total_ad - t.base_attack_ad
    base = 160 + 0.8 * bonus_ad
    assert t.e_raw_damage(4) == pytest.approx(base * 2.0 * 1.52)
    assert t.e_raw_damage(0) == pytest.approx(base * 1.52)
    no_crit = _trist(e_level=1)
    assert no_crit.e_raw_damage(2) == pytest.approx((60 + 0.8 * (no_crit.total_ad - no_crit.base_attack_ad)) * 1.5)


def test_e_detonates_on_fourth_onhit_application():
    """평타 1회 = 1스택 → 4번째 평타에 폭발. 구인수 팬텀히트(풀스택 후 3타마다 온힛 2회)는 2스택."""
    tgt = _target()
    t = _trist()
    t.init_combat_state()
    t.e_active, t.e_stacks, t.e_expire_time = True, 0, 99.0
    for i in range(3):
        t.get_one_hit_damage(tgt, time=0.1 * i)
        assert t.e_active and t.e_stacks == i + 1
    t.get_one_hit_damage(tgt, time=0.4)
    assert not t.e_active and t.e_detonations == 1

    g = _trist(["guinsoo"])
    g.init_combat_state()
    gui = g.inventory[0]
    gui.stack, gui.full_stack_attack_counter = 4, 2        # 다음 평타가 팬텀히트
    g.e_active, g.e_stacks, g.e_expire_time = True, 0, 99.0
    g.get_one_hit_damage(tgt, time=0.0)
    assert g.e_stacks == 2


def test_q_bonus_attack_speed_only_while_active():
    t = _trist(q_level=5)
    t.init_combat_state()
    base_as = t.current_attack_speed
    t.q_end_time = 7.0
    t._combat_time = 3.0
    boosted = t.current_attack_speed
    assert boosted == pytest.approx(min(3.0, base_as + 0.694 * 1.20), abs=2e-3)
    t._combat_time = 7.5
    assert t.current_attack_speed == pytest.approx(base_as)


def test_navori_cuts_remaining_q_e_cooldown_per_attack():
    t = _trist(["navori"])
    t.init_combat_state()
    t.cooldowns_remaining["e"] = 10.0
    t.cooldowns_remaining["q"] = 8.0
    t.on_basic_attack(0.0)
    assert t.cooldowns_remaining["e"] == pytest.approx(8.5)
    assert t.cooldowns_remaining["q"] == pytest.approx(6.8)


def test_skills_add_damage_in_full_fight():
    """Q·E 를 켜면 같은 빌드의 DPS 가 오른다(마나·쿨 게이트 포함 전체 루프 스모크)."""
    def dps(**kw):
        t = _trist(["yuntal", "navori", "ie", "ldr"], level=15, **kw)
        return run_simulation(t, Target(hp=3000, armor=150, magic_resist=95, bonus_hp=1400),
                              verbose=False, respawn_to_full_kills=2)[1]
    off = dps(q_enabled=False, e_enabled=False)
    only_e = dps(q_enabled=False)
    both = dps()
    assert off < only_e < both


def test_control_paths_are_legal_and_in_pool():
    for path in T.CONTROL_PATHS.values():
        assert pen_rule_ok(path)
        for slot, key in enumerate(path, start=1):
            assert key in T.CANDIDATES_BY_SLOT[slot]

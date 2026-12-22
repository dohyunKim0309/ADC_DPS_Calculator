"""코르키 모델 수정 4건(사용자 승인 2026-12-15) — 라이브 16.24 데이터와 맞춘다.
Run: .venv/bin/python -m pytest tests/test_corki_model_fixes.py -q

1. R 재충전 단축 = CDReductionOnHit(2) × (1 + 2.0 × 치명타 확률) = 2~6초
   (CDragon corki bin `MissileBarrage.AttackRefund`, stat 8 = 치명타 확률. LoL Wiki V26.14 "2 – 6").
2. 구인수 팬텀 히트(on_hit 두 번째 호출)가 주문검 피해 기록을 지워 패시브 20% 몫이 빠지던 문제.
3. E 방어력·마저 감소: 틱마다 갱신되는 2초 중첩이 4초 분사 내내 유지 → 시전부터 약 6초.
4. 스킬 마나 비용을 랭크별로(CDragon `mana` 배열은 1랭크부터).
"""
import pytest

from adc_sim.champion import Corki, Target
from adc_sim.data.items_registry import create_item_from_key


def _target():
    return Target(hp=3000, armor=100, magic_resist=55)


# ---------------------------------------------------------------------------
# 1. R 재충전 단축 — 치명타 확률 기반 2~6초
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("crit, expected", [(0.0, 2.0), (0.25, 3.0), (0.5, 4.0), (1.0, 6.0)])
def test_r_refund_scales_with_crit_chance(crit, expected):
    c = Corki(level=11)
    c.init_combat_state()
    c.crit_chance = crit
    c.r_charges = 1
    c.r_charge_remaining = 30.0  # 단축 후에도 충전이 생기지 않도록 넉넉히
    c.get_one_hit_damage(_target(), 1.0)
    assert abs((30.0 - c.r_charge_remaining) - expected) < 1e-9


def test_r_refund_ignores_crit_damage_modifier():
    """무한의 대검류 치명타 피해 증가는 단축량에 영향이 없다(옛 식은 치명타 피해 배수를 읽었다)."""
    c = Corki(level=11)
    c.init_combat_state()
    c.crit_chance = 0.0
    c.crit_damage_modifier = 2.4
    c.r_charges = 1
    c.r_charge_remaining = 30.0
    c.get_one_hit_damage(_target(), 1.0)
    assert abs((30.0 - c.r_charge_remaining) - 2.0) < 1e-9


# ---------------------------------------------------------------------------
# 2. 주문검 몫이 구인수 팬텀 히트에서도 살아남는다(이중 계산 없이)
# ---------------------------------------------------------------------------
def _spellblade_hit(sb_key, phantom):
    """주문검을 장전한 코르키의 평타 1회. phantom=True 면 구인수 온힛 2회 적용 평타."""
    c = Corki(level=13)
    sb = create_item_from_key(sb_key)
    gui = create_item_from_key("guinsoo")
    c.add_item(sb)
    c.add_item(gui)
    c.init_combat_state()
    gui.stack = 4                                   # 풀스택
    gui.full_stack_attack_counter = 2 if phantom else 0   # 다음 평타가 3번째 → 2회 적용
    c.cast_spell(0.0)                               # 주문검 장전
    p_base, _, _, _, pt_base, _ = c.get_one_hit_damage(_target(), 1.0)
    return c, p_base, pt_base


@pytest.mark.parametrize("sb_key", ["trinity", "essence", "dawn", "lichbane"])
def test_spellblade_share_survives_guinsoo_phantom_hit(sb_key):
    _, p_plain, pt_plain = _spellblade_hit(sb_key, phantom=False)
    _, p_phantom, pt_phantom = _spellblade_hit(sb_key, phantom=True)
    assert abs(p_plain - p_phantom) < 1e-9
    # 팬텀 히트가 있어도 주문검 몫이 남고, 두 번 더해지지도 않는다
    assert pt_plain > 0.2 * p_plain + 1.0
    assert abs(pt_phantom - pt_plain) < 1e-9


def test_trinity_spellblade_share_value_with_phantom_hit():
    c, p_base, pt_base = _spellblade_hit("trinity", phantom=True)
    spellblade = c.base_attack_ad * 2.0             # 삼위일체 주문검 = 기본 AD 200%
    assert abs(pt_base - 0.2 * (p_base + spellblade)) < 1e-9


def test_spellblade_share_not_carried_to_next_attack():
    """주문검이 터진 다음 평타(재장전 없음)에는 주문검 몫이 없다 — 기록이 남아 다시 더해지지 않는다."""
    c, _, _ = _spellblade_hit("trinity", phantom=True)
    p_base, _, _, _, pt_base, _ = c.get_one_hit_damage(_target(), 2.0)
    assert abs(pt_base - 0.2 * p_base) < 1e-9


# ---------------------------------------------------------------------------
# 3. E 감소 지속 — 분사 4초 + 중첩 2초 = 시전부터 6초
# ---------------------------------------------------------------------------
def test_e_shred_lasts_spray_plus_shred_duration():
    c = Corki(level=11, e_level=5)
    c.init_combat_state()
    tgt = _target()
    c._cast_e(0.0, tgt)
    shred = c.e_shred[4]
    assert tgt.armor == 100 - shred and tgt.magic_resist == 55 - shred
    assert abs(c.get_time_to_next_state_event(0.0) - 6.0) < 1e-9

    c.advance_combat_time(5.9, 5.9, tgt)
    assert tgt.armor == 100 - shred and tgt.magic_resist == 55 - shred
    c.advance_combat_time(0.1, 6.0, tgt)
    assert tgt.armor == 100 and tgt.magic_resist == 55


def test_e_recast_refreshes_without_double_shred():
    c = Corki(level=11, e_level=3)
    c.init_combat_state()
    tgt = _target()
    shred = c.e_shred[2]
    c._cast_e(0.0, tgt)
    c.advance_combat_time(3.0, 3.0, tgt)
    c._cast_e(3.0, tgt)
    assert tgt.armor == 100 - shred                 # 중첩 상한 — 두 번 깎지 않는다
    c.advance_combat_time(5.9, 8.9, tgt)
    assert tgt.armor == 100 - shred
    c.advance_combat_time(0.1, 9.0, tgt)
    assert tgt.armor == 100


# ---------------------------------------------------------------------------
# 4. 스킬 마나 비용 — 랭크별
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("rank, q, w, e", [(1, 60.0, 80.0, 50.0), (3, 70.0, 90.0, 60.0), (5, 80.0, 100.0, 70.0)])
def test_mana_cost_per_rank(rank, q, w, e):
    c = Corki(level=11, q_level=rank, w_level=rank, e_level=rank, r_level=min(rank, 3))
    assert c.mana_cost == {"q": q, "w": w, "e": e, "r": 35.0}


# ── 스킬 레벨표: 한 가지 합법 순서(Q > E > W, R 6/11/16) — 사용자 승인 2026-12-22 ─────────────
def test_corki_skill_table_spends_exactly_the_points_of_each_level():
    """옛 표(Q/E/R 3/1/1 …)는 9레벨에 포인트 5개만 쓰고 W 는 항상 5레벨이었다."""
    from adc_sim.simulations.corki import CORE_LEVELS, CORKI_SKILL_LEVELS
    for tier, cfg in CORKI_SKILL_LEVELS.items():
        level = CORE_LEVELS[tier]["level"]
        assert cfg["q"] + cfg["w"] + cfg["e"] + cfg["r"] == level, tier
        assert cfg["r"] == (3 if level >= 16 else 2 if level >= 11 else 1), tier
        assert max(cfg["q"], cfg["w"], cfg["e"]) <= min(5, (level + 1) // 2), tier


def test_corki_skill_table_is_q_then_e_then_w():
    from adc_sim.simulations.corki import CORKI_SKILL_LEVELS
    assert CORKI_SKILL_LEVELS == {
        1: {"q": 5, "e": 2, "w": 1, "r": 1},
        2: {"q": 5, "e": 3, "w": 1, "r": 2},
        3: {"q": 5, "e": 5, "w": 1, "r": 2},
        4: {"q": 5, "e": 5, "w": 3, "r": 2},
        5: {"q": 5, "e": 5, "w": 4, "r": 3},
    }


def test_corki_skill_table_matches_coach_default_order():
    """코치의 표준 오더(max_order "QEW")와 시뮬 표가 같은 레벨에서 같은 랭크를 낸다."""
    from adc_sim.simulations.corki import CORE_LEVELS, CORKI_SKILL_LEVELS
    from coach.reco.adapter import default_ability_levels
    for tier, cfg in CORKI_SKILL_LEVELS.items():
        ranks = default_ability_levels("Corki", CORE_LEVELS[tier]["level"])
        assert {k.lower(): v for k, v in ranks.items()} == cfg, tier


def test_corki_sim_passes_w_level_from_the_table(monkeypatch):
    """시뮬이 W 랭크를 표에서 넘긴다 — 이전에는 생성자 기본값 5 가 그대로 쓰였다."""
    import adc_sim.simulations.corki as K
    seen = {}
    real = K.Corki

    class Spy(real):
        def __init__(self, *args, **kwargs):
            seen.update(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(K, "Corki", Spy)
    K.simulate_corki_core_path(["trinity", "muramana", "collector", "ldr"], "plated", "conq", 1)
    assert seen["w_level"] == 1 and seen["q_level"] == 5 and seen["e_level"] == 2 and seen["r_level"] == 1

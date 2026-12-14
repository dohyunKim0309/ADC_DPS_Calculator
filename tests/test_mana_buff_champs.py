"""Ashe/Yunara Q activation is mana-gated. Run: .venv/bin/python -m tests.test_mana_buff_champs"""
from adc_sim.champion import Ashe, Yunara, Target


def test_ashe_q_blocked_when_oom():
    a = Ashe(level=11, q_level=5)
    a.q_mana_cost = 50.0
    a.init_combat_state()
    a.current_mana = 0.0          # force OOM
    a.q_stacks = 4                # activation condition met (origin/main: q_stacks>=4, not hit_count)
    a.get_one_hit_damage(Target(hp=2000, armor=60, magic_resist=40), time=1.0)
    assert a.q_active is False, "Q must not activate while OOM"


def test_ashe_q_activates_and_spends_when_affordable():
    a = Ashe(level=11, q_level=5)
    a.q_mana_cost = 50.0
    a.init_combat_state()
    a.current_mana = 500.0
    a.q_stacks = 4
    a.get_one_hit_damage(Target(hp=2000, armor=60, magic_resist=40), time=1.0)
    assert a.q_active is True
    assert a.current_mana <= 500.0 - 50.0 + 1e-9, a.current_mana


def test_yunara_q_blocked_when_oom():
    # init_combat_state now auto-activates Q (bugfix). Test mid-combat re-activation gating.
    y = Yunara(level=11, q_level=5)
    y.q_mana_cost = 50.0
    y.init_combat_state()
    y._ult_pending = False         # R 은 이미 썼다 — 2026-12-15 부터 R 이 켜는 Q 는 무료라 마나 게이트 대상이 아니다
    y.deactivate_q()               # simulate Q expiry mid-fight
    y.current_mana = 0.0           # force OOM
    y.q_stacks = 8                 # re-activation condition met
    y.get_one_hit_damage(Target(hp=2000, armor=60, magic_resist=40), time=1.0)
    assert y.q_active is False, "Yunara Q must not re-activate while OOM"


def test_yunara_q_activates_and_spends_when_affordable():
    # init_combat_state now auto-activates Q (bugfix). Test mid-combat re-activation spending.
    y = Yunara(level=11, q_level=5)
    y.q_mana_cost = 50.0
    y.init_combat_state()
    y.deactivate_q()               # simulate Q expiry mid-fight
    y.current_mana = 500.0
    y.q_stacks = 8
    y.get_one_hit_damage(Target(hp=2000, armor=60, magic_resist=40), time=1.0)
    assert y.q_active is True
    assert y.current_mana <= 500.0 - 50.0 + 1e-9, y.current_mana


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); print(f"PASS {name}")
    print("ALL PASS")

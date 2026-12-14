"""카이사 스킬 수치·훅 회귀 테스트 (사용자 승인 2026-12-15).

근거(라이브 16.24):
- E 평타당 쿨감 0.5초 — DDragon 16.24.1 `KaisaE` 툴팁 e4 = 0.5, CDragon bin `KaisaE.mEffectAmount[3]` = 0.5.
- W 쿨 20/18.5/17/15.5/14 — CDragon bin `KaisaW.Cooldown.values[1..5]`(옛 필드 `cooldownTime` 은 22~14 로 낡았다),
  DDragon 16.24.1 `cooldown`, 위키 V26.13.
- W 마나 55/60/65/70/75 — CDragon bin `KaisaW.mana[0..4]`(마나 배열은 1랭크부터 시작한다), DDragon 16.24.1 `cost`.
- W 플라즈마 적용에도 패시브 피해가 붙는다 — 위키: 평타·공허추적자로 쌓인 중첩은 피해를 준다.

Run: .venv/bin/python -m pytest tests/test_kaisa_skills.py -q
"""
from adc_sim.champion import KaiSa, Target
from adc_sim.data.items_registry import create_item_from_key


def _target():
    return Target(hp=3000, armor=100, magic_resist=50)


def _one_basic_attack(k, target, time):
    """엔진(`engine.run_simulation`)의 평타 한 번과 같은 순서로 두 훅을 부른다."""
    k.get_one_hit_damage(target, time)   # engine.py 평타 피해
    k.on_basic_attack(time)              # engine.py 평타당 1회 훅


def test_basic_attack_cuts_e_cooldown_by_half_second():
    """평타 한 번 = E 남은 쿨 −0.5초(옛 모델은 두 훅이 각각 깎아 −1.0초)."""
    k = KaiSa(level=13, e_level=5)
    k.init_combat_state({})
    k.cooldowns_remaining["e"] = 10.0
    _one_basic_attack(k, _target(), 1.0)
    assert abs(k.cooldowns_remaining["e"] - 9.5) < 1e-9, k.cooldowns_remaining["e"]


def test_guinsoo_phantom_hit_does_not_multiply_e_cut():
    """구인수 팬텀 히트가 있어도 쿨감은 평타당 한 번이다(on_hit 이 아니라 평타 훅)."""
    k = KaiSa(level=13, e_level=5)
    k.add_item(create_item_from_key("guinsoo"))
    k.init_combat_state({})
    k.cooldowns_remaining["e"] = 10.0
    _one_basic_attack(k, _target(), 1.0)
    assert abs(k.cooldowns_remaining["e"] - 9.5) < 1e-9, k.cooldowns_remaining["e"]


def test_get_one_hit_damage_still_stamps_combat_time_for_plasma():
    """E 쿨감을 뺀 뒤에도 `get_one_hit_damage` 는 전투 시각을 남겨야 한다 — 플라즈마 만료가 그 값을 읽는다."""
    k = KaiSa(level=13)
    k.init_combat_state({})
    t = _target()
    k.get_one_hit_damage(t, 3.0)
    assert k._combat_time == 3.0
    stacks, expire = k._get_plasma(t, 3.0)
    assert stacks == 1 and abs(expire - 7.0) < 1e-9, (stacks, expire)


def test_w_cooldown_is_live_value():
    """W 쿨 = CDragon `Cooldown.values` · DDragon 16.24.1 (옛 22/20/18/16/14 는 낡은 `cooldownTime`)."""
    assert KaiSa().w_cd == [20, 18.5, 17, 15.5, 14]


def test_w_mana_is_live_value_per_rank():
    """W 마나 = 55/60/65/70/75 (마나 배열은 1랭크부터 — 옛 60~85 는 한 칸 밀린 값)."""
    for rank, mana in zip(range(1, 6), [55.0, 60.0, 65.0, 70.0, 75.0]):
        assert KaiSa(w_level=rank).mana_cost["w"] == mana, (rank, KaiSa(w_level=rank).mana_cost["w"])


def test_w_plasma_applications_deal_passive_damage():
    """W 의 플라즈마 2회 적용에도 패시브 피해(기본 + 현재 중첩 × 중첩당)가 붙는다.

    코드가 이미 이렇게 동작한다(`include_passive_damage=True`). 독스트링이 반대로 적혀 있던 것을
    바로잡으면서, 누가 독스트링을 믿고 코드를 "고치지" 않도록 고정한다.
    """
    k = KaiSa(level=13, w_level=5)
    k.init_combat_state({})
    t = _target()
    assert not k.has_w_evolved()   # 아이템 없음 → AP 0 → 진화 전(2회 적용)
    w_body = k.w_base[4] + 1.3 * k.total_ad + 0.45 * k.total_ap
    base = k._get_plasma_base_damage()
    per_stack = k._get_plasma_per_stack_damage()
    expected_plasma = (base + per_stack * 0) + (base + per_stack * 1)
    _, magic = k._cast_w(t, 0.0)
    assert abs(magic - (w_body + expected_plasma)) < 1e-9, (magic, w_body, expected_plasma)
    assert k._get_plasma(t, 0.0)[0] == 2


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); print(f"PASS {name}")

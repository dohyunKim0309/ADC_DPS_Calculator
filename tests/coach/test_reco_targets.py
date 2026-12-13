"""coach.reco.targets 테스트 — 대표 타깃 압축, 라인전 가중, 오래된 관측."""
import pytest

from coach.reco import targets as T

ENEMIES = [
    dict(champion="Ornn", role="TOP", hp=2600, armor=140, mr=80),
    dict(champion="LeeSin", role="JUNGLE", hp=2100, armor=90, mr=50),
    dict(champion="Ahri", role="MIDDLE", hp=1700, armor=60, mr=40),
    dict(champion="Jhin", role="BOTTOM", hp=1650, armor=55, mr=35),
    dict(champion="Nautilus", role="UTILITY", hp=2300, armor=110, mr=60),
]


def test_collapse_after_lane_phase_tank_median_squishy():
    """14:00 이후: EHP 순 최단단/중간/최무른 = 0.5/0.3/0.2."""
    out = T.collapse_targets(ENEMIES, phys_share=1.0, game_time=20 * 60)
    assert [t.champion for t in out] == ["Ornn", "LeeSin", "Jhin"]
    assert [t.weight for t in out] == pytest.approx([0.5, 0.3, 0.2])
    assert len(out) <= 3


def test_collapse_uses_damage_type():
    """마법 피해 위주면 마저로 정렬한다."""
    enemies = [dict(champion="A", hp=2000, armor=200, mr=30),
               dict(champion="B", hp=2000, armor=30, mr=150),
               dict(champion="C", hp=1000, armor=30, mr=30)]
    phys = T.collapse_targets(enemies, 1.0, 3000)
    magic = T.collapse_targets(enemies, 0.0, 3000)
    assert phys[0].champion == "A" and magic[0].champion == "B"


def test_lane_phase_shifts_to_bot_lane():
    """14:00 전: 적 원딜/서폿 + 나머지 최단단."""
    out = T.collapse_targets(ENEMIES, 1.0, game_time=8 * 60)
    assert [t.champion for t in out] == ["Jhin", "Nautilus", "Ornn"]
    assert sum(t.weight for t in out) == pytest.approx(1.0)
    assert out[0].weight > out[1].weight


def test_lane_phase_configurable_and_fallbacks():
    """설정으로 라인전 끝 시각·가중 변경, 적 수가 적으면 재정규화, 없으면 빈 목록."""
    cfg = T.TargetMixConfig(lane_phase_end_s=0, ehp_weights=(1.0, 0.0, 0.0))
    out = T.collapse_targets(ENEMIES, 1.0, 100, cfg)
    assert out[0].champion == "Ornn" and out[0].weight == pytest.approx(1.0)
    two = T.collapse_targets(ENEMIES[:2], 1.0, 3000)
    assert len(two) == 2 and sum(t.weight for t in two) == pytest.approx(1.0)
    assert T.collapse_targets([], 1.0, 0) == []


def test_stale_flag_propagates_and_tracker():
    """오래 안 바뀐 적 아이템 → stale 표시(계산엔 영향 없음)."""
    e = [dict(ENEMIES[0], stale=True)] + ENEMIES[1:]
    out = T.collapse_targets(e, 1.0, 3000)
    assert out[0].stale and not out[1].stale
    tr = T.EnemyItemTracker(stale_after_s=60)
    assert not tr.is_stale("x", [1, 2], 0)
    assert not tr.is_stale("x", [2, 1], 30)
    assert tr.is_stale("x", [1, 2], 61)
    assert not tr.is_stale("x", [1, 2, 3], 62)      # 바뀌면 리셋


def test_damage_split_from_gold():
    assert T.damage_split_from_gold([dict(ad_gold=3000, ap_gold=1000)]) == pytest.approx(0.75)
    assert T.damage_split_from_gold([{}]) == pytest.approx(0.5)


def test_archetype_fallback():
    t = T.archetype_targets(3, "bruiser")[0]
    assert (t.hp, t.armor, t.mr, t.bonus_hp) == (2650, 125, 50, 1050)

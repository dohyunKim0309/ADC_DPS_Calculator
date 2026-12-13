"""coach.data.stats 테스트 — 손계산 값과 비교(16.24.1 스냅샷, 오프라인)."""

from dataclasses import dataclass

import pytest

from adc_sim.growth import level_growth_factor
from coach.data.static import StaticData
from coach.data.stats import champion_stats, target_from_enemy


@pytest.fixture(scope="module")
def sd():
    """16.24.1 스냅샷."""
    return StaticData.load("16.24.1", allow_fetch=False)


def test_ashe_level1_and_18(sd):
    """애쉬(CDragon bin): HP 610+101, AD 59+3.0, 방어 26+4.6, 마저 33+1.1, 공속 0.658(계수 0.658, +3%)."""
    s1 = champion_stats(sd, "Ashe", 1, [])
    assert (s1["hp"], s1["ad"], s1["armor"], s1["mr"]) == (610, 59, 26, 33)
    assert s1["attack_speed"] == pytest.approx(0.658)
    s18 = champion_stats(sd, "Ashe", 18, [])
    assert s18["hp"] == pytest.approx(610 + 101 * 17)          # 2327
    assert s18["ad"] == pytest.approx(59 + 3.0 * 17)           # 110
    assert s18["armor"] == pytest.approx(26 + 4.6 * 17)        # 104.2
    assert s18["mr"] == pytest.approx(33 + 1.1 * 17)           # 51.7
    assert s18["attack_speed"] == pytest.approx(0.658 * (1 + 0.51))  # 0.99358


def test_kaisa_level1_9_18(sd):
    """카이사: HP 640+102, AD 59+2.6, 공속 0.644(+1.8%). 9레벨은 라이엇 곡선(성장치 6.74개분)."""
    assert champion_stats(sd, "카이사", 1)["hp"] == 640
    assert level_growth_factor(9) == pytest.approx(6.74)
    assert champion_stats(sd, "Kai'Sa", 9)["hp"] == pytest.approx(640 + 102 * 6.74)
    s18 = champion_stats(sd, 145, 18)
    assert s18["hp"] == pytest.approx(2374)
    assert s18["ad"] == pytest.approx(59 + 2.6 * 17)
    assert s18["attack_speed"] == pytest.approx(0.644 * (1 + 0.306))


def test_items_and_extra(sd):
    """애쉬 18 + 무한(AD75·치확25%) + 광전사(공속30%·이속45) + 파편 extra(공속10%, AD5.4)."""
    s = champion_stats(sd, "Ashe", 18, [3031, 3006], extra={"as": 0.10, "ad": 5.4})
    assert s["ad"] == pytest.approx(110 + 75 + 5.4)
    assert s["bonus_ad"] == pytest.approx(80.4)
    assert s["crit"] == pytest.approx(0.25)
    assert s["add_crit_damage"] == pytest.approx(0.30)
    assert s["attack_speed"] == pytest.approx(0.658 * (1 + 0.51 + 0.30 + 0.10))
    assert s["ms"] == pytest.approx(325 + 45)


def test_crit_cap_and_pen_multiplicative(sd):
    """치명타 100% 캡, %방관 곱연산 합성(adc_sim add_item 과 동일)."""
    s = champion_stats(sd, "Ashe", 18, [3031] * 5)
    assert s["crit"] == 1.0
    s = champion_stats(sd, "Ashe", 18, [3036], extra={"armor_pen_percent": 0.1})
    assert s["armor_pen_percent"] == pytest.approx(1 - 0.65 * 0.9)


def test_extra_unknown_key_rejected(sd):
    """모르는 extra 키는 조용히 무시하지 않는다."""
    with pytest.raises(ValueError):
        champion_stats(sd, "Ashe", 1, extra={"dragon_soul": 1})


@dataclass(frozen=True)
class _Slot:
    id: int
    count: int = 1


@dataclass(frozen=True)
class _Enemy:
    champion: str
    champion_key: str | None
    level: int
    items: tuple


def test_target_from_enemy(sd):
    """적 PlayerState 모양 → adc_sim 타깃 dict. 가시 갑옷(3075) 들고 있는 18레벨 애쉬."""
    armor_item = sd.item(3075).stats
    enemy = _Enemy("애쉬", None, 18, (_Slot(3075),))
    t = target_from_enemy(sd, enemy)
    assert set(t) >= {"hp", "armor", "mr", "bonus_hp"}
    assert t["hp"] == pytest.approx(2327 + armor_item.get("hp", 0))
    assert t["armor"] == pytest.approx(104.2 + armor_item["armor"])
    assert t["bonus_hp"] == pytest.approx(max(0, t["hp"] - 1600))     # adc_sim 공통 규약
    t2 = target_from_enemy(sd, {"champion_key": "Ashe", "level": 18, "items": [3075]},
                           bonus_hp_rule="true")
    assert t2["bonus_hp"] == pytest.approx(armor_item.get("hp", 0))


def test_target_dict_builds_adc_sim_target(sd):
    """반환 dict 를 adc_sim Target 에 그대로 넣을 수 있다."""
    from adc_sim.champion import Target
    t = target_from_enemy(sd, {"champion": "Jinx", "level": 11, "items": []})
    tgt = Target(hp=t["hp"], armor=t["armor"], magic_resist=t["mr"], bonus_hp=t["bonus_hp"])
    assert tgt.max_hp == pytest.approx(t["hp"])

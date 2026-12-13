"""coach.vision 좌표 변환·구역 판정 테스트 (오프라인, 네트워크 불필요)."""

import random

import pytest

from coach.vision.coords import MAP_MAX, map_to_px, px_to_map
from coach.vision.zones import ABS_ZONES, abs_zone_of, zone_label, zone_of, zone_of_ko, zone_side


# ── 좌표 ────────────────────────────────────────────────
def test_px_to_map_corners_and_y_flip():
    """미니맵 왼쪽 아래 = 맵 원점(블루 기지), 오른쪽 위 = (MAX, MAX). y 축은 뒤집힌다."""
    assert px_to_map(0, 300, 300) == pytest.approx((0.0, 0.0))
    assert px_to_map(300, 0, 300) == pytest.approx((MAP_MAX, MAP_MAX))
    x, y = px_to_map(150, 75, 300)
    assert x == pytest.approx(MAP_MAX / 2)
    assert y == pytest.approx(MAP_MAX * 0.75)  # 위쪽 1/4 지점 → y 큼


def test_map_px_roundtrip_nonsquare():
    for px, py in [(10.5, 20.25), (199.0, 3.0), (0.0, 0.0)]:
        x, y = px_to_map(px, py, 200, 180)
        assert map_to_px(x, y, 200, 180) == pytest.approx((px, py))


# ── 구역 ────────────────────────────────────────────────
ORDER_CASES = [
    ((500, 500), "ally_base"),
    ((14300, 14300), "enemy_base"),
    ((9866, 4414), "dragon_pit"),
    ((5007, 10471), "baron_pit"),
    ((7435, 7435), "mid_lane_center"),
    ((5000, 5200), "mid_lane_ally"),
    ((9800, 9700), "mid_lane_enemy"),
    ((7000, 1000), "bot_lane_ally"),
    ((13500, 1500), "bot_lane_center"),
    ((13800, 7000), "bot_lane_enemy"),
    ((1000, 7000), "top_lane_ally"),
    ((1500, 13500), "top_lane_center"),
    ((7000, 13800), "top_lane_enemy"),
    ((9000, 5500), "river_bot"),
    ((5500, 9000), "river_top"),
    ((8000, 3000), "ally_jungle_bot"),
    ((3800, 7900), "ally_jungle_top"),
    ((7000, 10500), "enemy_jungle_top"),
    ((11000, 7000), "enemy_jungle_bot"),
]


@pytest.mark.parametrize("pt,expected", ORDER_CASES)
def test_zone_of_order_perspective(pt, expected):
    assert zone_of(*pt, "ORDER") == expected


def test_zone_of_chaos_perspective_swaps_sides():
    """레드(CHAOS) 시점에선 블루 쪽이 '적'이 된다. 강·둥지·라인 중앙은 중립 그대로."""
    assert zone_of(500, 500, "CHAOS") == "enemy_base"
    assert zone_of(3800, 7900, "CHAOS") == "enemy_jungle_top"
    assert zone_of(13800, 7000, "CHAOS") == "bot_lane_ally"
    assert zone_of(9000, 5500, "CHAOS") == "river_bot"
    assert zone_of(500, 500) == "blue_base"  # my_team 없으면 절대 id


def test_korean_labels():
    assert zone_label("river_bot") == "봇 강가"
    assert zone_label("ally_jungle_top") == "아군 윗정글"
    assert zone_of_ko(8000, 3000, "ORDER") == "아군 아랫정글"
    assert zone_of_ko(13800, 7000, "ORDER") == "봇 라인(적 쪽)"
    # 모든 상대 id 에 라벨이 있다
    for zid, _ in ABS_ZONES:
        for team in ("ORDER", "CHAOS", None):
            rel = zone_of(*_centroid(zid), team)
            assert zone_label(rel) != rel, rel


def _centroid(zid):
    poly = dict(ABS_ZONES)[zid]
    return sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)


def test_zone_side():
    assert zone_side("ally_jungle_top") == "ally"
    assert zone_side("bot_lane_enemy") == "enemy"
    assert zone_side("river_bot") == "neutral"


def test_point_symmetry():
    """협곡 점대칭: p 의 ORDER 구역 == mirror(p) 의 CHAOS 구역(탑↔봇, 용↔바론 이름 치환)."""
    swap = {"top": "bot", "bot": "top", "dragon": "baron", "baron": "dragon"}
    rnd = random.Random(0)
    for _ in range(2000):
        x, y = rnd.uniform(0, MAP_MAX), rnd.uniform(0, MAP_MAX)
        a = zone_of(x, y, "ORDER")
        b = zone_of(MAP_MAX - x, MAP_MAX - y, "CHAOS")
        assert "_".join(swap.get(p, p) for p in a.split("_")) == b, (x, y, a, b)


def test_every_point_has_a_zone():
    rnd = random.Random(1)
    for _ in range(2000):
        assert abs_zone_of(rnd.uniform(0, MAP_MAX), rnd.uniform(0, MAP_MAX)) != "unknown"
    assert abs_zone_of(-5000, 100) == "unknown"

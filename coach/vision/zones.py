"""소환사의 협곡 구역 판정 — 맵 좌표(0~14870, 원점 블루 기지 왼쪽 아래) → 구역 이름.

구역은 **절대 진영**(blue=ORDER 왼쪽 아래 / red=CHAOS 오른쪽 위) 다각형으로 정의하고,
`zone_of(x, y, my_team)` 가 내 팀 기준(ally/enemy)으로 이름을 바꿔 돌려준다.
red 쪽 다각형은 블루 쪽을 맵 중심 점대칭(x, y) → (14870−x, 14870−y) 으로 만든다(협곡은 거의 점대칭).

판정 우선순위: 기지 → 용/바론 둥지 → 미드 라인 → 탑/봇 라인 → 강 → 정글.

[Hypothesis] 경계 수치는 협곡 레이아웃(포탑 좌표: 블루 억제기 포탑 ≈ (1170,4290)/(3650,3700)/(4280,1250),
용 ≈ (9866,4414), 바론 ≈ (5007,10471))을 기준으로 손으로 잡은 근사다. 라인 폭·강 폭·라인 3분할 경계
(아군 쪽/중앙/적 쪽)는 코칭 용도로 충분한 수준이며, 실제 게임 좌표로 검증되지 않았다.
"""

from __future__ import annotations

import math

X = 14870.0

Poly = list[tuple[float, float]]


def _mirror(poly: Poly) -> Poly:
    return [(X - x, X - y) for x, y in poly]


def _rect(x0, y0, x1, y1) -> Poly:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _octagon(cx, cy, r) -> Poly:
    return [(cx + r * math.cos(k * math.pi / 4 + math.pi / 8), cy + r * math.sin(k * math.pi / 4 + math.pi / 8))
            for k in range(8)]


def _mid_segment(t0, t1, half=650.0) -> Poly:
    """미드 라인(y≈x) 구간 다각형. t=(x+y)/2 범위 [t0,t1], 대각 반폭 half(|y−x| ≤ 2·half)."""
    return [(t0 + half, t0 - half), (t1 + half, t1 - half), (t1 - half, t1 + half), (t0 - half, t0 + half)]


RIVER_HALF = 1500.0  # |x + y − 14870| ≤ RIVER_HALF

_BLUE_BASE = [(0, 0), (4700, 0), (4700, 1700), (3900, 3900), (1700, 4700), (0, 4700)]
_BOT_BLUE = _rect(4700, 0, 10400, 2200)
_BOT_CENTER = [(10400, 0), (X, 0), (X, 4500), (12670, 4500), (12670, 2200), (10400, 2200)]
_BOT_RED = _rect(12670, 4500, X, 10170)

# (절대 id, 다각형) — 우선순위 순서
ABS_ZONES: list[tuple[str, Poly]] = [
    ("blue_base", _BLUE_BASE),
    ("red_base", _mirror(_BLUE_BASE)),
    ("dragon_pit", _octagon(9866, 4414, 700)),
    ("baron_pit", _octagon(5007, 10471, 700)),
    ("mid_lane_blue", _mid_segment(3800, 6600)),
    ("mid_lane_center", _mid_segment(6600, 8270)),
    ("mid_lane_red", _mid_segment(8270, 11070)),
    ("bot_lane_blue", _BOT_BLUE),
    ("bot_lane_center", _BOT_CENTER),
    ("bot_lane_red", _BOT_RED),
    ("top_lane_red", _mirror(_BOT_BLUE)),
    ("top_lane_center", _mirror(_BOT_CENTER)),
    ("top_lane_blue", _mirror(_BOT_RED)),
    ("river_top", [(0, X - RIVER_HALF), (X / 2 - RIVER_HALF / 2, X / 2 - RIVER_HALF / 2),
                   (X / 2 + RIVER_HALF / 2, X / 2 + RIVER_HALF / 2), (RIVER_HALF, X), (0, X)]),
    ("river_bot", [(X - RIVER_HALF, 0), (X, 0), (X, RIVER_HALF),
                   (X / 2 + RIVER_HALF / 2, X / 2 + RIVER_HALF / 2), (X / 2 - RIVER_HALF / 2, X / 2 - RIVER_HALF / 2)]),
    ("blue_jungle_top", [(0, 0), (X / 2 - RIVER_HALF / 2, X / 2 - RIVER_HALF / 2), (0, X - RIVER_HALF)]),
    ("blue_jungle_bot", [(0, 0), (X - RIVER_HALF, 0), (X / 2 - RIVER_HALF / 2, X / 2 - RIVER_HALF / 2)]),
    ("red_jungle_top", [(X, X), (RIVER_HALF, X), (X / 2 + RIVER_HALF / 2, X / 2 + RIVER_HALF / 2)]),
    ("red_jungle_bot", [(X, X), (X / 2 + RIVER_HALF / 2, X / 2 + RIVER_HALF / 2), (X, RIVER_HALF)]),
]

UNKNOWN = "unknown"

# 상대 id → 한국어 라벨
LABELS_KO = {
    "ally_base": "아군 기지", "enemy_base": "적 기지",
    "blue_base": "블루 기지", "red_base": "레드 기지",
    "dragon_pit": "용 둥지", "baron_pit": "바론 둥지",
    "river_top": "탑 강가", "river_bot": "봇 강가",
    "ally_jungle_top": "아군 윗정글", "ally_jungle_bot": "아군 아랫정글",
    "enemy_jungle_top": "적 윗정글", "enemy_jungle_bot": "적 아랫정글",
    "blue_jungle_top": "블루 윗정글", "blue_jungle_bot": "블루 아랫정글",
    "red_jungle_top": "레드 윗정글", "red_jungle_bot": "레드 아랫정글",
    UNKNOWN: "알 수 없음",
}
for _lane, _ko in (("top", "탑"), ("mid", "미드"), ("bot", "봇")):
    LABELS_KO[f"{_lane}_lane_center"] = f"{_ko} 라인(중앙)"
    for _s, _sko in (("ally", "아군 쪽"), ("enemy", "적 쪽"), ("blue", "블루 쪽"), ("red", "레드 쪽")):
        LABELS_KO[f"{_lane}_lane_{_s}"] = f"{_ko} 라인({_sko})"


def point_in_polygon(x: float, y: float, poly: Poly) -> bool:
    """레이 캐스팅 포함 판정(경계 위 점은 어느 쪽이든 될 수 있음)."""
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y):
            xc = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < xc:
                inside = not inside
        j = i
    return inside


def abs_zone_of(x: float, y: float) -> str:
    """맵 좌표 → 절대 구역 id(blue/red 표기). 맵 밖이면 'unknown'."""
    if not (-200 <= x <= X + 200 and -200 <= y <= X + 200):
        return UNKNOWN
    x = min(max(x, 0.0), X)
    y = min(max(y, 0.0), X)
    for zid, poly in ABS_ZONES:
        if point_in_polygon(x, y, poly):
            return zid
    return UNKNOWN


def relativize(abs_id: str, my_team: str | None) -> str:
    """절대 id 의 blue/red 를 내 팀 기준 ally/enemy 로 치환. my_team 없으면 그대로."""
    if my_team not in ("ORDER", "CHAOS"):
        return abs_id
    mine, theirs = ("blue", "red") if my_team == "ORDER" else ("red", "blue")
    parts = abs_id.split("_")
    parts = ["ally" if p == mine else "enemy" if p == theirs else p for p in parts]
    return "_".join(parts)


def zone_of(x: float, y: float, my_team: str | None = None) -> str:
    """맵 좌표 → 구역 id(내 팀 기준). 예: (12000, 3000, "ORDER") → "bot_lane_center".

    Args:
        my_team: "ORDER"(블루, 왼쪽 아래) | "CHAOS"(레드, 오른쪽 위) | None(절대 id 반환).
    """
    return relativize(abs_zone_of(x, y), my_team)


def zone_label(zone_id: str) -> str:
    """구역 id → 한국어 라벨(예: "river_bot" → "봇 강가"). 모르는 id 는 그대로."""
    return LABELS_KO.get(zone_id, zone_id)


def zone_of_ko(x: float, y: float, my_team: str | None = None) -> str:
    """`zone_of` 의 한국어 라벨 버전."""
    return zone_label(zone_of(x, y, my_team))


def zone_side(zone_id: str) -> str:
    """구역이 누구 쪽인가: "ally" | "enemy" | "neutral"(강·둥지·라인 중앙·미상)."""
    if "ally" in zone_id.split("_"):
        return "ally"
    if "enemy" in zone_id.split("_"):
        return "enemy"
    return "neutral"


def bot_lane_anchor(my_team: str | None) -> tuple[float, float]:
    """원딜 기준 '봇' 접근 판정용 기준점(봇 라인 중앙 약간 안쪽). 진영과 무관하게 봇 코너."""
    return (12300.0, 2600.0)

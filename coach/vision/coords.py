"""미니맵 픽셀 좌표 ↔ 소환사의 협곡 맵(월드) 좌표 변환.

규약
- 맵 좌표: 원점 = 블루(ORDER) 기지가 있는 **왼쪽 아래**, x 오른쪽(+), y 위(+), 범위 [MAP_MIN, MAP_MAX].
- 미니맵 픽셀: 원점 = 이미지 왼쪽 위, px 오른쪽(+), py 아래(+) → **y 축 반전** 필요.
- 미니맵 이미지는 맵 전체 정사각형을 그대로 축소해 보여 준다고 가정한다.

[Hypothesis] 협곡 월드 경계를 0~14870 으로 둔다(DESIGN.md §7). 실제 미니맵 텍스처가 덮는
월드 범위는 약간 다를 수 있다(문헌상 -120~14980 등 수백 유닛 오차 가능) — 실측 스크린샷과
Live Client 이벤트 좌표로 보정해야 한다. 오차는 ±1% 수준이라 구역 판정엔 영향이 작다.
"""

from __future__ import annotations

MAP_MIN = 0.0
MAP_MAX = 14870.0
MAP_SPAN = MAP_MAX - MAP_MIN


def px_to_map(px: float, py: float, width: int, height: int | None = None) -> tuple[float, float]:
    """미니맵 픽셀 (px, py) → 맵 좌표 (x, y).

    Args:
        px, py: 미니맵 이미지 안의 픽셀 좌표(서브픽셀 허용). 픽셀 중심 규약: 픽셀 i 의 중심 = i+0.5.
        width, height: 미니맵 이미지 크기(정사각형이면 height 생략).
    Returns:
        (x_map, y_map) — y 는 위쪽이 + 가 되도록 반전.
    """
    h = width if height is None else height
    x = MAP_MIN + (px / width) * MAP_SPAN
    y = MAP_MIN + (1.0 - py / h) * MAP_SPAN
    return x, y


def map_to_px(x: float, y: float, width: int, height: int | None = None) -> tuple[float, float]:
    """맵 좌표 (x, y) → 미니맵 픽셀 (px, py). `px_to_map` 의 역함수."""
    h = width if height is None else height
    px = (x - MAP_MIN) / MAP_SPAN * width
    py = (1.0 - (y - MAP_MIN) / MAP_SPAN) * h
    return px, py


def map_units_per_px(width: int) -> float:
    """미니맵 1 픽셀이 몇 맵 유닛인지(예: 300px 미니맵 → 약 49.6 유닛/px)."""
    return MAP_SPAN / width

"""합성 미니맵 생성기 — 테스트·벤치마크용 정답(ground truth) 포함.

미니맵 배경(CDragon) 위에 챔피언 원형 아이콘 + 팀 색 링을 그린다. 선택적으로 겹침, 미니언 점,
와드, 핑 링, 카메라 박스, 안개(어둡게), 블러, 노이즈를 넣는다.

[Experimental] 합성 이미지는 실제 미니맵의 근사다. 실제 화면에는 이 밖에도 정글 캠프·포탑·
오브젝트 아이콘, 스킬 미니맵 표시, 안개 경계 그라디언트, HUD 감마 차이, 카메라 박스 아래로 아이콘이
반쯤 가려지는 현상 등이 있다. 합성 정확도는 **상한**으로 읽을 것.

좌표 규약: 아이콘 중심은 연속 좌표(픽셀 i 가 [i, i+1] 구간)로 기록 → `coords.px_to_map` 과 일치.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import VisionConfig
from .coords import px_to_map

# 합성 링 색(BGR). HSV 로 각각 H≈110(파랑) / 0(빨강) / 24(노랑) — config 기본 범위 안.
RING_BGR = {"ally": (240, 100, 30), "enemy": (40, 40, 225), "self": (40, 200, 240)}
SS = 4  # 아이콘 패치 슈퍼샘플링 배율(앤티에일리어싱)


@dataclass
class SynthTruth:
    """합성 아이콘 하나의 정답."""

    champion: str
    team: str          # "ally" | "enemy" | "self"
    px: float          # 미니맵 연속 픽셀 중심
    py: float
    radius: float      # 외경 반지름(px)
    x_map: float
    y_map: float
    occluded_by: list[str] = field(default_factory=list)  # 위에 그려진(가리는) 챔피언


def render_icon_patch(icon_bgra: np.ndarray, diameter: int, ring_bgr, ring_width_ratio: float):
    """링 포함 아이콘 패치(BGR float, alpha float 0~1) 를 지름 diameter 로 렌더."""
    import cv2

    D = diameter * SS
    patch = np.zeros((D, D, 3), np.float32)
    c = (D - 1) / 2.0
    yy, xx = np.mgrid[0:D, 0:D]
    rr = np.sqrt((xx - c) ** 2 + (yy - c) ** 2)
    R = D / 2.0
    ring_w = max(SS * 1.6, R * ring_width_ratio)  # 최소 1.6px 두께
    inner = R - ring_w
    alpha = (rr <= R).astype(np.float32)
    patch[:] = ring_bgr
    d_in = int(round(2 * inner))
    h = icon_bgra.shape[0]
    crop = int(round(h * 0.04))
    src = icon_bgra[crop:h - crop, crop:h - crop, :3]
    portrait = cv2.resize(src, (d_in, d_in), interpolation=cv2.INTER_AREA).astype(np.float32)
    off = int(round(c - (d_in - 1) / 2.0))
    sub = patch[off:off + d_in, off:off + d_in]
    m = (rr[off:off + d_in, off:off + d_in] <= inner)[..., None]
    patch[off:off + d_in, off:off + d_in] = np.where(m, portrait[: sub.shape[0], : sub.shape[1]], sub)
    patch = cv2.resize(patch, (diameter, diameter), interpolation=cv2.INTER_AREA)
    alpha = cv2.resize(alpha, (diameter, diameter), interpolation=cv2.INTER_AREA)
    return patch, alpha


def _blend(img: np.ndarray, patch: np.ndarray, alpha: np.ndarray, x0: int, y0: int) -> None:
    """img(float) 의 (x0, y0) 에 patch 를 알파 합성(경계 클립)."""
    H, W = img.shape[:2]
    d = patch.shape[0]
    xa, ya = max(0, x0), max(0, y0)
    xb, yb = min(W, x0 + d), min(H, y0 + d)
    if xa >= xb or ya >= yb:
        return
    p = patch[ya - y0: yb - y0, xa - x0: xb - x0]
    a = alpha[ya - y0: yb - y0, xa - x0: xb - x0][..., None]
    img[ya:yb, xa:xb] = img[ya:yb, xa:xb] * (1 - a) + p * a


class MinimapSynth:
    """합성 미니맵 생성기.

    Args:
        background: 미니맵 배경 BGR(아무 크기; 생성 시 리사이즈).
        icons: {champion_key: BGRA 원형 아이콘}.
        config: VisionConfig(아이콘 크기 비율·링 두께 공유).
        seed: 난수 시드.
    """

    def __init__(self, background: np.ndarray, icons: dict[str, np.ndarray],
                 config: VisionConfig | None = None, seed: int = 0):
        self.background = background
        self.icons = icons
        self.cfg = config or VisionConfig()
        self.rng = np.random.default_rng(seed)

    def generate(self, size: int, allies: list[str], enemies: list[str], me: str | None,
                 *, positions: dict[str, tuple[float, float]] | None = None,
                 overlap_prob: float = 0.3, visible_prob: float = 0.85,
                 size_jitter: float = 0.04, clutter: bool = True, fog: bool = True,
                 blur: float = 0.0, noise: float = 3.0, ring_color_jitter: int = 12):
        """합성 미니맵 1장.

        Args:
            size: 미니맵 한 변(px).
            allies/enemies: 챔피언 키(나 제외/적). me: 내 챔피언 키(링 노랑).
            positions: {key: (x_map, y_map)} 고정 위치(없으면 무작위).
            overlap_prob: 무작위 배치 시 직전 아이콘 근처에 겹치게 둘 확률.
            visible_prob: 적 아이콘이 보일 확률(안개 속 적은 미니맵에 없다).
            size_jitter: 아이콘 지름 상대 흔들림(보정 오차 모사).
        Returns:
            (bgr uint8 이미지, list[SynthTruth])
        """
        import cv2

        rng = self.rng
        img = cv2.resize(self.background, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32)
        if fog:
            # 안개: 무작위 반평면을 어둡게 (실제 안개 경계는 더 복잡하다)
            yy, xx = np.mgrid[0:size, 0:size]
            th = rng.uniform(0, 2 * np.pi)
            dist = (xx - size / 2) * np.cos(th) + (yy - size / 2) * np.sin(th) - rng.uniform(-0.2, 0.2) * size
            fogm = np.clip(dist / (0.05 * size), 0, 1)[..., None]
            img = img * (1 - 0.45 * fogm)
        if clutter:
            self._draw_clutter(img, size, under=True)

        R0 = self.cfg.icon_radius_px(size)
        roster = [(k, "ally") for k in allies] + [(k, "enemy") for k in enemies]
        if me:
            roster.append((me, "self"))
        truths: list[SynthTruth] = []
        placed: list[tuple[float, float]] = []
        for key, team in roster:
            if team == "enemy" and positions is None and rng.random() > visible_prob:
                continue
            d = int(round(2 * R0 * (1 + rng.uniform(-size_jitter, size_jitter))))
            d = max(d, 8)
            if positions and key in positions:
                cx, cy = map_to_px_tuple(positions[key], size)
            elif placed and rng.random() < overlap_prob:
                bx, by = placed[rng.integers(len(placed))]
                ang = rng.uniform(0, 2 * np.pi)
                dd = rng.uniform(0.55, 1.1) * d  # 중심 거리 0.55~1.1 지름 → 부분 겹침
                cx, cy = bx + dd * np.cos(ang), by + dd * np.sin(ang)
            else:
                cx, cy = rng.uniform(d * 0.6, size - d * 0.6, size=2)
            cx = float(np.clip(cx, d / 2, size - d / 2))
            cy = float(np.clip(cy, d / 2, size - d / 2))
            x0, y0 = int(round(cx - d / 2)), int(round(cy - d / 2))
            ccx, ccy = x0 + d / 2.0, y0 + d / 2.0
            ring = np.array(RING_BGR[team], np.float32) + rng.integers(-ring_color_jitter, ring_color_jitter + 1, 3)
            patch, alpha = render_icon_patch(self.icons[key], d, np.clip(ring, 0, 255), self.cfg.ring_width_ratio)
            _blend(img, patch, alpha, x0, y0)
            for t in truths:  # 새 아이콘이 위에 그려짐 → 기존 아이콘을 가릴 수 있다
                if np.hypot(t.px - ccx, t.py - ccy) < t.radius + d / 2:
                    t.occluded_by.append(key)
            xm, ym = px_to_map(ccx, ccy, size)
            truths.append(SynthTruth(key, team, ccx, ccy, d / 2.0, xm, ym))
            placed.append((ccx, ccy))
        if clutter:
            self._draw_clutter(img, size, under=False)
        if blur > 0:
            img = cv2.GaussianBlur(img, (0, 0), blur)
        if noise > 0:
            img = img + rng.normal(0, noise, img.shape)
        return np.clip(img, 0, 255).astype(np.uint8), truths

    def _draw_clutter(self, img: np.ndarray, size: int, under: bool) -> None:
        """미니언 점·와드·핑 링·카메라 박스 등 방해 요소를 그린다."""
        import cv2

        rng = self.rng
        s = size / 300.0
        if under:
            for _ in range(int(rng.integers(10, 40))):  # 미니언 점(팀 색, 작음)
                col = RING_BGR["ally"] if rng.random() < 0.5 else RING_BGR["enemy"]
                c = tuple(int(v) for v in rng.uniform(0, size, 2))
                cv2.circle(img, c, max(1, int(round(1.6 * s))), col, -1, cv2.LINE_AA)
            for _ in range(int(rng.integers(0, 6))):  # 와드(작은 마름모, 노랑/빨강)
                col = RING_BGR["self"] if rng.random() < 0.5 else RING_BGR["enemy"]
                x, y = rng.uniform(0, size, 2)
                r = 3 * s
                pts = np.array([[x, y - r], [x + r, y], [x, y + r], [x - r, y]], np.int32)
                cv2.fillPoly(img, [pts], col, cv2.LINE_AA)
        else:
            if rng.random() < 0.8:  # 카메라 박스(흰 사각형 테두리)
                w, h = 0.22 * size, 0.13 * size
                x, y = rng.uniform(0, size - w), rng.uniform(0, size - h)
                cv2.rectangle(img, (int(x), int(y)), (int(x + w), int(y + h)), (235, 235, 235), 1, cv2.LINE_AA)
            for _ in range(int(rng.integers(0, 3))):  # 핑 링(큰 원 외곽선)
                col = RING_BGR["enemy"] if rng.random() < 0.5 else RING_BGR["self"]
                c = tuple(int(v) for v in rng.uniform(0, size, 2))
                cv2.circle(img, c, int(rng.uniform(1.4, 2.6) * self.cfg.icon_radius_px(size)), col,
                           max(1, int(round(1.5 * s))), cv2.LINE_AA)


def map_to_px_tuple(xy: tuple[float, float], size: int) -> tuple[float, float]:
    """(x_map, y_map) → (px, py) 편의 함수."""
    from .coords import map_to_px

    return map_to_px(xy[0], xy[1], size)

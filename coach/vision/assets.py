"""미니맵 배경·챔피언 아이콘 다운로드/캐시와 템플릿 생성.

출처
- 미니맵 배경: CDragon ``latest/game/assets/maps/info/map11/2dlevelminimap_base_baron1.png``
  (512×512 RGBA. 벽 영역은 알파 0 — 인게임에서는 어두운 지형이 비친다 → 어두운 색으로 합성).
  폴백: DDragon ``/cdn/6.8.1/img/map/map11.png`` (옛 맵, 512×512).
- 인게임 원형 아이콘: CDragon ``latest/game/assets/characters/<key 소문자>/hud/<key>_circle[_<skin>].png``
  (128×128 RGBA). 파일명이 챔피언마다 ``_circle.png`` / ``_circle_0.png`` 로 다르다(실측 2026-12-13).
- 폴백: DDragon 정사각 초상화 ``/cdn/<ver>/img/champion/<Key>.png`` 를 원형 마스킹.

캐시 위치: ``$LOLCOACH_DATA_DIR/vision/`` 또는 ``<repo>/coach_data/vision/``.
테스트는 ``tests/coach/fixtures/vision/`` 를 ``extra_dirs`` 로 넘겨 **오프라인** 동작한다.

[Hypothesis] 미니맵 챔피언 아이콘 = ``*_circle_<skinId>.png`` 와 같은 그림. 스킨을 쓰면 아이콘이
바뀌므로 Live Client API 의 ``skinID`` 를 받아 해당 스킨 아이콘을 받아야 정확하다(DESIGN 계약 변경 제안).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CDRAGON = "https://raw.communitydragon.org/latest"
DDRAGON = "https://ddragon.leagueoflegends.com"
DEFAULT_DDRAGON_VERSION = "16.24.1"
MINIMAP_PATH = "game/assets/maps/info/map11/2dlevelminimap_base_baron1.png"
DDRAGON_OLD_MAP = "/cdn/6.8.1/img/map/map11.png"
# 알파 0(벽) 영역을 채울 어두운 지형색(BGR). [Hypothesis] 인게임 벽 텍스처 평균색 근사.
WALL_FILL_BGR = (28, 38, 30)

REPO_ROOT = Path(__file__).resolve().parents[2]


class AssetUnavailable(RuntimeError):
    """캐시에도 없고 (오프라인이라) 내려받을 수도 없는 에셋."""


def default_cache_dir() -> Path:
    """캐시 루트: 환경변수 LOLCOACH_DATA_DIR/vision, 없으면 <repo>/coach_data/vision."""
    env = os.environ.get("LOLCOACH_DATA_DIR")
    return (Path(env) / "vision") if env else (REPO_ROOT / "coach_data" / "vision")


def _cv2():
    import cv2  # 지연 import — 이 모듈 import 만으로 OpenCV 를 강제하지 않는다

    return cv2


def circle_mask(d: int, inset: float = 0.0) -> np.ndarray:
    """지름 d 정사각형 안의 원 마스크(bool). inset: 가장자리에서 깎을 픽셀."""
    yy, xx = np.mgrid[0:d, 0:d]
    c = (d - 1) / 2.0
    return (xx - c) ** 2 + (yy - c) ** 2 <= (d / 2.0 - inset) ** 2


@dataclass
class Template:
    """챔피언 식별 템플릿.

    Attributes:
        key: DDragon 챔피언 id(예 "KaiSa").
        bgr: (d, d, 3) float32 초상화(링 안쪽 부분만).
        mask: (d, d) bool 원 마스크.
    """

    key: str
    bgr: np.ndarray
    mask: np.ndarray


class AssetStore:
    """에셋 다운로드·캐시 관리자.

    Args:
        cache_dir: 내려받은 파일을 저장할 디렉터리(기본 `default_cache_dir()`).
        offline: True 면 네트워크를 쓰지 않는다(캐시/extra_dirs 에 없으면 AssetUnavailable).
        extra_dirs: 읽기 전용 추가 검색 경로(테스트 픽스처 등). 파일명 규칙은 캐시와 같다.
        ddragon_version: 정사각 초상화 폴백용 DDragon 버전.
    """

    def __init__(self, cache_dir: str | Path | None = None, offline: bool = False,
                 extra_dirs: list[str | Path] | None = None,
                 ddragon_version: str = DEFAULT_DDRAGON_VERSION, timeout: float = 10.0):
        self.cache_dir = Path(cache_dir) if cache_dir else default_cache_dir()
        self.offline = offline
        self.extra_dirs = [Path(p) for p in (extra_dirs or [])]
        self.ddragon_version = ddragon_version
        self.timeout = timeout

    # ── 저수준 ─────────────────────────────────────────────
    def _find_local(self, name: str) -> Path | None:
        for d in [self.cache_dir, *self.extra_dirs]:
            p = d / name
            if p.is_file() and p.stat().st_size > 0:
                return p
        return None

    def _download(self, url: str, name: str) -> Path | None:
        """url → cache_dir/name. 404 등 실패 시 None (오프라인이면 항상 None)."""
        if self.offline:
            return None
        import requests  # 지연 import

        try:
            r = requests.get(url, timeout=self.timeout)
        except requests.RequestException:
            return None
        if r.status_code != 200 or not r.content:
            return None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        p = self.cache_dir / name
        p.write_bytes(r.content)
        return p

    def _get(self, name: str, urls: list[str]) -> Path:
        p = self._find_local(name)
        if p:
            return p
        for u in urls:
            p = self._download(u, name)
            if p:
                return p
        raise AssetUnavailable(f"asset {name!r} not cached and not downloadable (offline={self.offline})")

    @staticmethod
    def _imread(path: Path) -> np.ndarray:
        cv2 = _cv2()
        img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if img is None:
            raise AssetUnavailable(f"cannot decode image {path}")
        return img

    # ── 미니맵 배경 ─────────────────────────────────────────
    def minimap_background(self, size: int | None = None) -> np.ndarray:
        """미니맵 배경 BGR(uint8). 알파 0 영역은 WALL_FILL_BGR 로 합성. size 지정 시 리사이즈."""
        cv2 = _cv2()
        try:
            img = self._imread(self._get("minimap_map11.png", [f"{CDRAGON}/{MINIMAP_PATH}"]))
        except AssetUnavailable:
            img = self._imread(self._get("minimap_map11_old.png", [f"{DDRAGON}{DDRAGON_OLD_MAP}"]))
        if img.ndim == 3 and img.shape[2] == 4:
            a = img[:, :, 3:4].astype(np.float32) / 255.0
            fill = np.empty_like(img[:, :, :3], dtype=np.float32)
            fill[:] = WALL_FILL_BGR
            img = (img[:, :, :3].astype(np.float32) * a + fill * (1 - a)).astype(np.uint8)
        elif img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        if size:
            img = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
        return img

    # ── 챔피언 아이콘 ───────────────────────────────────────
    def champion_icon(self, key: str, skin_id: int | None = None) -> np.ndarray:
        """챔피언 원형 아이콘 BGRA(uint8, 원 밖 알파 0).

        탐색 순서: CDragon ``<k>_circle_<skin>.png`` → ``<k>_circle.png`` → ``<k>_circle_0.png``
        → DDragon 정사각 초상화 원형 마스킹.
        """
        cv2 = _cv2()
        k = key.lower()
        base = f"{CDRAGON}/game/assets/characters/{k}/hud"
        names = []
        if skin_id:
            names.append(f"{k}_circle_{int(skin_id)}.png")
        names += [f"{k}_circle.png", f"{k}_circle_0.png"]
        for n in names:
            try:
                img = self._imread(self._get(f"icon_{n}", [f"{base}/{n}"]))
                break
            except AssetUnavailable:
                continue
        else:
            sq = self._imread(self._get(
                f"square_{key}.png",
                [f"{DDRAGON}/cdn/{self.ddragon_version}/img/champion/{key}.png"]))
            if sq.ndim == 2:
                sq = cv2.cvtColor(sq, cv2.COLOR_GRAY2BGR)
            sq = sq[:, :, :3]
            d = min(sq.shape[:2])
            sq = sq[:d, :d]
            a = (circle_mask(d) * 255).astype(np.uint8)
            return np.dstack([sq, a])
        if img.ndim == 3 and img.shape[2] == 3:
            d = min(img.shape[:2])
            img = np.dstack([img[:d, :d], (circle_mask(d) * 255).astype(np.uint8)])
        return img

    def build_templates(self, keys: list[str], inner_diameter: int,
                        skins: dict[str, int] | None = None) -> dict[str, Template]:
        """미니맵 위 예상 크기(링 안쪽 지름, px)로 축소한 식별 템플릿.

        Args:
            keys: DDragon 챔피언 id 목록.
            inner_diameter: 링 안쪽 초상화 지름(px). 보통 외경 × (1 − ring_width_ratio).
            skins: {key: skinId} (선택).
        """
        out = {}
        for k in keys:
            icon = self.champion_icon(k, (skins or {}).get(k))
            out[k] = make_template(k, icon, inner_diameter)
        return out


def make_template(key: str, icon_bgra: np.ndarray, inner_diameter: int) -> Template:
    """BGRA 원형 아이콘 → 지름 inner_diameter 의 Template. INTER_AREA 로 축소(미니맵 렌더와 유사)."""
    cv2 = _cv2()
    d = max(4, int(round(inner_diameter)))
    # 128px 원형 아이콘의 바깥 몇 px 는 자체 테두리/앤티에일리어싱 → 살짝 잘라낸다
    h = icon_bgra.shape[0]
    crop = int(round(h * 0.04))
    src = icon_bgra[crop:h - crop, crop:h - crop, :3]
    bgr = cv2.resize(src, (d, d), interpolation=cv2.INTER_AREA).astype(np.float32)
    return Template(key=key, bgr=bgr, mask=circle_mask(d, inset=0.5))

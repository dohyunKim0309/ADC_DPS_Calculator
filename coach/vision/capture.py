"""화면 캡처와 미니맵 ROI.

- 런타임(Windows): ``dxcam``(Desktop Duplication, 빠름) 우선, 없으면 ``mss``. 게임 창
  ("League of Legends (TM) Client") 의 클라이언트 영역을 ctypes/user32 로 찾는다(pywin32 불필요).
- ROI: (1) 저장된 보정 파일 → (2) `calibrate_from_screenshot` 자동 보정 → (3) game.cfg 의
  MinimapScale/FlipMiniMap 기반 추정식 순으로 쓴다.
- 테스트: `ImageFileSource(paths)` — 이미지 파일을 프레임으로 재생.

Windows 전용 import 는 전부 함수 안에서 지연 실행된다. Linux 에서 이 모듈은 import 되고,
실제 캡처를 시도할 때만 `CaptureUnavailable` 을 던진다.

[Hypothesis] 미니맵 크기 추정식(`estimate_minimap_rect`)은 docs/coach/research.md §3.3 의 타 프로젝트
실측 근사식(Amberstone, 2560×1440 실측 4점)이다: side = (0.0764·clamp(MinimapScale,0,3) + 0.1651)·H
(0.15H~0.45H 클램프), 오른쪽 여백 0.0039·W, 아래 여백 0.0069·H, FlipMiniMap=1 이면 왼쪽 아래.
GlobalScale 영향·다른 해상도는 미확인 → 실제 사용은 보정(스크린샷 1장)으로 덮어쓸 것.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Protocol, runtime_checkable

import numpy as np

LOL_WINDOW_TITLE = "League of Legends (TM) Client"
# [Hypothesis] research.md §3.3 근사식 계수(타 프로젝트 실측, 미검증)
MINIMAP_BASE_RATIO = 0.1651
MINIMAP_SLOPE_RATIO = 0.0764
MINIMAP_MARGIN_R_RATIO = 0.0039   # × 화면 너비
MINIMAP_MARGIN_B_RATIO = 0.0069   # × 화면 높이
CALIBRATION_FILE = "minimap_calibration.json"
GAME_CFG_CANDIDATES = (
    r"C:\Riot Games\League of Legends\Config\game.cfg",
    r"C:\Riot Games\League of Legends\Game\Config\game.cfg",
)


class CaptureUnavailable(RuntimeError):
    """이 플랫폼/환경에서 화면 캡처를 할 수 없음(Windows 아님, 백엔드 미설치, 창 없음)."""


@dataclass
class MinimapRect:
    """화면(또는 창 클라이언트) 좌표계의 미니맵 정사각형."""

    x: int
    y: int
    side: int
    flip: bool = False      # 미니맵이 왼쪽에 있는가
    score: float = 0.0      # 보정 매칭 점수(ZNCC)
    screen_w: int = 0
    screen_h: int = 0

    def crop(self, frame: np.ndarray) -> np.ndarray:
        """프레임에서 미니맵 ROI 잘라내기."""
        return frame[self.y:self.y + self.side, self.x:self.x + self.side]


# ── 프레임 소스 ────────────────────────────────────────────
@runtime_checkable
class FrameSource(Protocol):
    """미니맵 프레임 공급자. `grab()` 은 BGR uint8 미니맵 이미지(없으면 None)."""

    def grab(self) -> np.ndarray | None: ...

    def close(self) -> None: ...


class ImageFileSource:
    """이미지 파일 목록을 순서대로 내주는 FrameSource(테스트·리플레이용).

    Args:
        paths: 이미지 경로들(또는 이미 로드한 ndarray).
        rect: 주면 전체 스크린샷에서 미니맵만 잘라 준다.
        loop: 끝나면 처음부터 반복.
    """

    def __init__(self, paths: Iterable, rect: MinimapRect | None = None, loop: bool = False):
        self.items = list(paths)
        self.rect = rect
        self.loop = loop
        self.i = 0

    def grab(self) -> np.ndarray | None:
        import cv2

        if self.i >= len(self.items):
            if not self.loop or not self.items:
                return None
            self.i = 0
        it = self.items[self.i]
        self.i += 1
        img = it if isinstance(it, np.ndarray) else cv2.imread(str(it), cv2.IMREAD_COLOR)
        if img is None:
            return None
        return self.rect.crop(img) if self.rect else img

    def close(self) -> None:
        pass


class ScreenMinimapSource:
    """실시간 화면 캡처 FrameSource (Windows 전용).

    Args:
        rect: 게임 창 클라이언트 기준 미니맵 사각형(보정 결과).
        backend: "auto" | "dxcam" | "mss".
        window_title: 게임 창 제목.
    """

    def __init__(self, rect: MinimapRect, backend: str = "auto", window_title: str = LOL_WINDOW_TITLE):
        _require_windows()
        self.rect = rect
        self.window_title = window_title
        self.backend, self._grabber = _make_grabber(backend)

    def grab(self) -> np.ndarray | None:
        win = find_game_window(self.window_title)
        if win is None:
            return None
        left, top, _, _ = win
        r = self.rect
        return self._grabber(left + r.x, top + r.y, r.side, r.side)

    def close(self) -> None:
        self._grabber = None


def grab_screen(region: tuple[int, int, int, int] | None = None, backend: str = "auto") -> np.ndarray:
    """전체 화면 또는 region=(left, top, w, h) 캡처(BGR). 보정용 스크린샷 1장에 쓴다."""
    _require_windows()
    _, grabber = _make_grabber(backend)
    if region is None:
        import ctypes

        u = ctypes.windll.user32
        region = (0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1))
    img = grabber(*region)
    if img is None:
        raise CaptureUnavailable("screen grab returned no frame")
    return img


def _require_windows() -> None:
    if sys.platform != "win32":
        raise CaptureUnavailable(
            f"screen capture is Windows-only (platform={sys.platform}); use ImageFileSource for tests")


def _make_grabber(backend: str):
    """(backend 이름, grab(left, top, w, h)->BGR|None) 반환. dxcam 우선, 실패 시 mss."""
    errors = []
    if backend in ("auto", "dxcam"):
        try:
            import dxcam  # type: ignore

            cam = dxcam.create(output_color="BGR")

            def g(left, top, w, h):
                f = cam.grab(region=(left, top, left + w, top + h))
                return None if f is None else np.ascontiguousarray(f)
            return "dxcam", g
        except Exception as e:  # noqa: BLE001 — 백엔드 없음/초기화 실패는 다음 후보로
            errors.append(f"dxcam: {e}")
    if backend in ("auto", "mss"):
        try:
            import mss  # type: ignore

            sct = mss.mss()

            def g(left, top, w, h):
                shot = np.asarray(sct.grab({"left": left, "top": top, "width": w, "height": h}))
                return np.ascontiguousarray(shot[:, :, :3])  # BGRA → BGR
            return "mss", g
        except Exception as e:  # noqa: BLE001
            errors.append(f"mss: {e}")
    raise CaptureUnavailable("no capture backend available (pip install dxcam or mss): " + "; ".join(errors))


def find_game_window(title: str = LOL_WINDOW_TITLE) -> tuple[int, int, int, int] | None:
    """게임 창 클라이언트 영역 (left, top, width, height) — 화면 좌표. 없으면 None (Windows 전용)."""
    _require_windows()
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    try:  # DPI 배율 때문에 좌표가 어긋나지 않도록 per-monitor DPI aware
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        try:
            user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        return None
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, rect.right - rect.left, rect.bottom - rect.top


# ── game.cfg ─────────────────────────────────────────────
def read_game_cfg(path: str | Path | None = None) -> dict[str, dict[str, str]]:
    """game.cfg(INI 형식) → {section: {key: value}}. path 없으면 기본 설치 경로 탐색, 못 찾으면 {}."""
    paths = [Path(path)] if path else [Path(p) for p in GAME_CFG_CANDIDATES]
    for p in paths:
        if p.is_file():
            return parse_game_cfg(p.read_text(encoding="utf-8", errors="replace"))
    return {}


def parse_game_cfg(text: str) -> dict[str, dict[str, str]]:
    """INI 텍스트 파서(대소문자 유지, 중복 키는 마지막 값)."""
    out: dict[str, dict[str, str]] = {}
    sec = ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            sec = line[1:-1]
            out.setdefault(sec, {})
        elif "=" in line:
            k, v = line.split("=", 1)
            out.setdefault(sec, {})[k.strip()] = v.strip()
    return out


def minimap_settings(cfg: dict[str, dict[str, str]]) -> dict:
    """game.cfg dict → {scale, flip, width, height} (없는 값은 기본/None)."""
    hud = cfg.get("HUD", {})
    gen = cfg.get("General", {})

    def f(v, d):
        try:
            return float(v)
        except (TypeError, ValueError):
            return d
    return {
        "scale": f(hud.get("MinimapScale"), 1.0),
        "flip": str(hud.get("FlipMiniMap", "0")).strip().lower() in ("1", "true"),
        "width": int(f(gen.get("Width"), 0)) or None,
        "height": int(f(gen.get("Height"), 0)) or None,
    }


def estimate_minimap_rect(width: int, height: int, scale: float = 1.0, flip: bool = False) -> MinimapRect:
    """해상도 + MinimapScale(+FlipMiniMap) → 미니맵 사각형 추정 [Hypothesis — research.md §3.3 근사식].

    side = (0.0764·clamp(scale,0,3) + 0.1651)·H (0.15H~0.45H 클램프), 오른쪽/아래 여백 0.0039·W / 0.0069·H.
    """
    s = min(max(scale, 0.0), 3.0)
    side = (MINIMAP_SLOPE_RATIO * s + MINIMAP_BASE_RATIO) * height
    side = int(round(min(max(side, 0.15 * height), 0.45 * height)))
    mr = int(round(MINIMAP_MARGIN_R_RATIO * width))
    mb = int(round(MINIMAP_MARGIN_B_RATIO * height))
    x = mr if flip else width - mr - side
    return MinimapRect(x, height - mb - side, side, flip, 0.0, width, height)


# ── 보정 ─────────────────────────────────────────────────
def calibrate_from_screenshot(img: np.ndarray, reference: np.ndarray, *, min_frac: float = 0.12,
                              max_frac: float = 0.5, max_margin_frac: float = 0.04,
                              ref_size: int = 64, corners: tuple[str, ...] = ("right", "left")) -> MinimapRect:
    """게임 스크린샷 1장에서 미니맵 정사각형을 찾는다 [Experimental].

    방법: 아래쪽 구석(오른쪽, 왼쪽)마다 후보 한 변 s 를 바꿔 가며, 구석 영역을 64/s 로 축소한 뒤
    미니맵 배경(reference, 64×64 회색조)과 `TM_CCOEFF_NORMED` 매칭 → 최고 점수 위치·크기.
    이후 s 를 1px 단위로 미세 탐색한다. 미니맵 배경 무늬(강·라인·정글 벽)가 독특해 안개·아이콘이
    있어도 대체로 최고점이 유지된다고 가정한다(합성 테스트로만 확인).

    Args:
        img: 전체 화면(또는 게임 창) BGR 스크린샷.
        reference: 미니맵 배경 BGR(`AssetStore.minimap_background()`).
    Returns:
        MinimapRect (score = ZNCC 최고값; 0.5 미만이면 신뢰하지 말 것).
    """
    import cv2

    H, W = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    ref_gray = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)

    def make_ref(n: int) -> np.ndarray:
        return cv2.resize(ref_gray, (n, n), interpolation=cv2.INTER_AREA).astype(np.float32)

    max_margin = int(round(max_margin_frac * H))

    def score_side(s: int, corner: str, ref: np.ndarray):
        ref_size = ref.shape[0]
        reg = s + max_margin
        y0 = max(0, H - reg)
        if corner == "right":
            x0 = max(0, W - reg)
            region = gray[y0:H, x0:W]
        else:
            x0 = 0
            region = gray[y0:H, 0:min(W, reg)]
        f = ref_size / s
        small = cv2.resize(region, (max(ref_size, int(round(region.shape[1] * f))),
                                    max(ref_size, int(round(region.shape[0] * f)))),
                           interpolation=cv2.INTER_AREA)
        res = cv2.matchTemplate(small, ref, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        x = x0 + int(round(loc[0] / f))
        y = y0 + int(round(loc[1] / f))
        return float(mx), x, y

    coarse = make_ref(ref_size)
    best = (-2.0, 0, 0, 0, "right")
    lo, hi = int(min_frac * H), int(max_frac * H)
    for corner in corners:
        for s in range(lo, hi + 1, 4):
            sc, x, y = score_side(s, corner, coarse)
            if sc > best[0]:
                best = (sc, x, y, s, corner)
    # 미세 탐색: 해상도 높은 기준(최대 192px, 후보 한 변 이하)으로 ±5px 를 1px 단위
    _, _, _, s0, corner = best
    fine = make_ref(int(min(192, max(ref_size, s0 - 6))))
    best = (-2.0, 0, 0, 0, corner)
    for s in range(max(lo, s0 - 5), min(hi, s0 + 5) + 1):
        sc, x, y = score_side(s, corner, fine)
        if sc > best[0]:
            best = (sc, x, y, s, corner)
    sc, x, y, s, corner = best
    return MinimapRect(int(x), int(y), int(s), corner == "left", float(sc), W, H)


def save_calibration(rect: MinimapRect, path: str | Path | None = None) -> Path:
    """보정 결과 저장(JSON). 기본 위치: assets.default_cache_dir()/minimap_calibration.json.

    여러 해상도를 키 ``"<W>x<H>"`` 로 함께 보관한다.
    """
    from .assets import default_cache_dir

    p = Path(path) if path else default_cache_dir() / CALIBRATION_FILE
    data = {}
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            data = {}
    d = asdict(rect)
    d["saved_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    data[f"{rect.screen_w}x{rect.screen_h}"] = d
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return p


def load_calibration(width: int, height: int, path: str | Path | None = None) -> MinimapRect | None:
    """해상도에 맞는 저장된 보정값. 없으면 None."""
    from .assets import default_cache_dir

    p = Path(path) if path else default_cache_dir() / CALIBRATION_FILE
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8")).get(f"{width}x{height}")
    except ValueError:
        return None
    if not d:
        return None
    d.pop("saved_at", None)
    return MinimapRect(**d)


def resolve_minimap_rect(width: int, height: int, *, screenshot: np.ndarray | None = None,
                         reference: np.ndarray | None = None, cfg: dict | None = None,
                         calib_path: str | Path | None = None, min_score: float = 0.5) -> MinimapRect:
    """ROI 결정 순서: 저장된 보정 → 스크린샷 자동 보정(점수 ≥ min_score 면 저장) → game.cfg 추정식."""
    r = load_calibration(width, height, calib_path)
    if r is not None:
        return r
    if screenshot is not None and reference is not None:
        r = calibrate_from_screenshot(screenshot, reference)
        if r.score >= min_score:
            save_calibration(r, calib_path)
            return r
    s = minimap_settings(cfg if cfg is not None else read_game_cfg())
    return estimate_minimap_rect(width, height, s["scale"], s["flip"])

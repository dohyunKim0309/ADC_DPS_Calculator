"""화면 캡처와 미니맵 ROI.

- 런타임(Windows): ``dxcam``(Desktop Duplication, 빠름) 우선, 없으면 ``mss``. 게임 창
  ("League of Legends (TM) Client") 의 클라이언트 영역을 ctypes/user32 로 찾는다(pywin32 불필요).
- 런타임(macOS): 게임 창을 Quartz ``CGWindowListCopyWindowInfo`` 로 찾고(pyobjc-framework-Quartz),
  ``mss`` 로 캡처한다. 화면 기록 권한이 필요하다(`SCREEN_RECORDING_HELP`).
  **좌표 규약**: 이 모듈의 창 좌표·ROI(`MinimapRect`)는 플랫폼과 무관하게 **캡처 프레임의 픽셀** 이다.
  Quartz 창 경계는 포인트(pt) 단위라 Retina 배율(`mac_backing_scale`, 보통 2.0)을 곱해 픽셀로 바꾸고,
  mss 에 넘길 때만 다시 포인트로 나눈다(`pixels_to_points`). 그래서 보정 스크린샷·추정식·실시간 ROI 가
  같은 픽셀 공간을 쓴다.
  [Hypothesis] macOS 게임 창의 소유자/제목(``"League of Legends"`` / ``"League of Legends (TM) Client"``)은
  미확인 — 정규화 부분 일치로 관대하게 찾고(`pick_mac_game_window`), 무엇을 찾았는지 로그로 남긴다.
  진단: ``python -m coach.vision.capture`` (창 목록·배율·권한·game.cfg 위치 출력).
- ROI: (1) 저장된 보정 파일 → (2) `calibrate_from_screenshot` 자동 보정 → (3) game.cfg 의
  MinimapScale/FlipMiniMap 기반 추정식 순으로 쓴다.
- 테스트: `ImageFileSource(paths)` — 이미지 파일을 프레임으로 재생.

플랫폼 전용 import(ctypes.windll / Quartz / mss / dxcam)는 전부 함수 안에서 지연 실행된다. Linux 에서
이 모듈은 import 되고, 실제 캡처를 시도할 때만 `CaptureUnavailable` 을 던진다.

[Hypothesis] 미니맵 크기 추정식(`estimate_minimap_rect`)은 docs/coach/research.md §3.3 의 타 프로젝트
실측 근사식(Amberstone, 2560×1440 실측 4점)이다: side = (0.0764·clamp(MinimapScale,0,3) + 0.1651)·H
(0.15H~0.45H 클램프), 오른쪽 여백 0.0039·W, 아래 여백 0.0069·H, FlipMiniMap=1 이면 왼쪽 아래.
GlobalScale 영향·다른 해상도는 미확인 → 실제 사용은 보정(스크린샷 1장)으로 덮어쓸 것.
"""

from __future__ import annotations

import json
import logging
import os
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
WIN_CONFIG_DIRS = (
    r"C:\Riot Games\League of Legends\Config",
    r"C:\Riot Games\League of Legends\Game\Config",
)
# [Hypothesis] macOS 설치 위치: Riot 클라이언트가 "League of Legends.app" 을 /Applications 에 설치하고,
# 설정은 번들 안 Contents/LoL/Config 에 둔다고 알려져 있다(실기 미확인). ~/Applications 설치도 후보로 둔다.
MAC_LOL_APP_DIRS = (
    "/Applications/League of Legends.app",
    "~/Applications/League of Legends.app",
)
MAC_CONFIG_SUBDIRS = (
    "Contents/LoL/Config",
    "Contents/LoL/Game/Config",
)
SUPPORTED_CAPTURE_PLATFORMS = ("win32", "darwin")
# [Hypothesis] macOS 게임 창 식별: 소유자(프로세스) 또는 제목을 소문자·영숫자만 남겨 비교한다.
# 로비/런처(LeagueClientUx, Riot Client)는 같은 이름을 써도 게임 화면이 아니라 제외한다.
MAC_GAME_HINTS = ("leagueoflegends",)
MAC_EXCLUDE_OWNER_HINTS = ("leagueclient", "riotclient")
MAC_MIN_WINDOW_PT = 200          # 이보다 작은 창(알림·툴팁)은 후보에서 뺀다
BLANK_FRAME_MAX = 8              # 모든 화소가 이 값 미만이면 "검은 프레임"으로 본다
BLANK_FRAMES_BEFORE_WARN = 10    # 실시간 캡처에서 연속 검은 프레임이 이만큼이면 권한 경고 1회

SCREEN_RECORDING_HELP = (
    "macOS 화면 기록 권한이 없어 게임 화면을 캡처할 수 없습니다. "
    "시스템 설정 → 개인정보 보호 및 보안 → 화면 기록에서 코치를 실행한 앱(터미널, iTerm, PyCharm 등)을 켠 뒤, "
    "그 앱을 완전히 종료했다가 다시 실행하세요."
)

log = logging.getLogger("coach.vision.capture")


class CaptureUnavailable(RuntimeError):
    """이 플랫폼/환경에서 화면 캡처를 할 수 없음(미지원 플랫폼, 백엔드 미설치, 권한 없음, 창 없음)."""


class ScreenRecordingPermissionMissing(CaptureUnavailable):
    """macOS 화면 기록 권한이 없음. 메시지는 `SCREEN_RECORDING_HELP`(한국어 안내)."""

    def __init__(self, detail: str = ""):
        super().__init__(SCREEN_RECORDING_HELP + (f" ({detail})" if detail else ""))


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
    """실시간 화면 캡처 FrameSource (Windows / macOS).

    Args:
        rect: 게임 창(클라이언트) 기준 미니맵 사각형(보정 결과) — **캡처 프레임 픽셀** 좌표.
        backend: "auto" | "dxcam" | "mss". macOS 는 mss 만 쓴다.
        window_title: 게임 창 제목(macOS 에서는 부분 일치 힌트).
    """

    def __init__(self, rect: MinimapRect, backend: str = "auto", window_title: str = LOL_WINDOW_TITLE):
        _require_capture_platform()
        self.rect = rect
        self.window_title = window_title
        self._blank_run = 0
        self._warned_blank = False
        if sys.platform == "darwin":
            _require_mac_screen_recording()
            self.backend, self._mac_grabber = _make_mac_grabber()
            self._grabber = None
        else:
            self.backend, self._grabber = _make_grabber(backend)

    def grab(self) -> np.ndarray | None:
        """미니맵 ROI 한 장(BGR). 게임 창이 없으면 None."""
        r = self.rect
        if sys.platform == "darwin":
            geo = _find_mac_game_window_geometry(self.window_title)
            if geo is None:
                return None
            (left, top, _, _), scale = geo
            img = self._mac_grabber(left + r.x, top + r.y, r.side, r.side, scale)
            self._check_blank(img)
            return img
        win = find_game_window(self.window_title)
        if win is None:
            return None
        left, top, _, _ = win
        return self._grabber(left + r.x, top + r.y, r.side, r.side)

    def _check_blank(self, img: np.ndarray | None) -> None:
        """macOS: 연속 검은 프레임이 이어지면 화면 기록 권한 안내를 한 번 로그로 남긴다 [Hypothesis].

        권한이 없을 때 mss(CGWindowListCreateImage)는 다른 앱 창을 빼고 그린다 — 전체화면 게임이면
        검은 화면, 창 모드면 바탕화면이 나올 수 있다. 검은 프레임만 잡아낼 수 있으므로 보조 신호로만 쓴다.
        """
        if img is not None and frame_looks_blank(img):
            self._blank_run += 1
            if self._blank_run >= BLANK_FRAMES_BEFORE_WARN and not self._warned_blank:
                self._warned_blank = True
                log.warning("미니맵 캡처가 %d프레임 연속 검은 화면입니다. %s", self._blank_run, SCREEN_RECORDING_HELP)
        else:
            self._blank_run = 0

    def close(self) -> None:
        self._grabber = None
        self._mac_grabber = None


def grab_screen(region: tuple[int, int, int, int] | None = None, backend: str = "auto") -> np.ndarray:
    """전체 화면 또는 region=(left, top, w, h) 캡처(BGR). 보정용 스크린샷 1장에 쓴다.

    macOS: region 은 픽셀 좌표. region 이 없으면 게임 창이 있으면 **게임 창**을, 없으면 주 화면 전체를
    잡는다(보정 결과가 실시간 캡처와 같은 창 기준 좌표가 되도록). 검은 프레임이면 화면 기록 권한 오류.
    """
    _require_capture_platform()
    if sys.platform == "darwin":
        _require_mac_screen_recording()
        _, grabber = _make_mac_grabber()
        if region is None:
            geo = _find_mac_game_window_geometry(LOL_WINDOW_TITLE)
            if geo is None:
                geo = _mac_main_display_geometry()
        else:
            geo = (region, mac_backing_scale())
        (left, top, w, h), scale = geo
        img = grabber(left, top, w, h, scale)
        if img is None:
            raise CaptureUnavailable("screen grab returned no frame")
        if frame_looks_blank(img):
            raise ScreenRecordingPermissionMissing("캡처 결과가 검은 화면")
        return img
    _, grabber = _make_grabber(backend)
    if region is None:
        import ctypes

        u = ctypes.windll.user32
        region = (0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1))
    img = grabber(*region)
    if img is None:
        raise CaptureUnavailable("screen grab returned no frame")
    return img


def _require_capture_platform() -> None:
    """화면 캡처 지원 플랫폼(Windows/macOS)이 아니면 CaptureUnavailable."""
    if sys.platform not in SUPPORTED_CAPTURE_PLATFORMS:
        raise CaptureUnavailable(
            f"screen capture supports Windows/macOS only (platform={sys.platform}); "
            "use ImageFileSource for tests")


def capture_support() -> tuple[bool, str]:
    """(실시간 캡처 가능?, 사유 한 줄) — 앱 자기 점검용. 실제 캡처는 하지 않는다.

    macOS 는 Quartz·mss import 와 화면 기록 권한(preflight)까지 본다.
    """
    if sys.platform == "win32":
        return True, "Windows(dxcam/mss)"
    if sys.platform != "darwin":
        return False, f"화면 캡처는 Windows/macOS 전용(platform={sys.platform})"
    try:
        _quartz()
    except CaptureUnavailable as e:
        return False, str(e)
    try:
        import mss  # type: ignore  # noqa: F401
    except Exception as e:  # noqa: BLE001
        return False, f"mss 없음({type(e).__name__}) — `pip install mss`"
    try:
        _require_mac_screen_recording()
    except ScreenRecordingPermissionMissing as e:
        return False, str(e)
    return True, "macOS(Quartz+mss)"


def frame_looks_blank(img: np.ndarray, max_value: int = BLANK_FRAME_MAX) -> bool:
    """모든 화소가 max_value 미만이면 True(권한 없음·창 가림 의심). 빈 배열도 True."""
    return img is None or img.size == 0 or int(img.max()) < max_value


# ── macOS(Quartz + mss) ─────────────────────────────────────
@dataclass
class MacWindow:
    """Quartz 창 정보 한 건. 좌표는 **포인트(pt)**, 전역 화면 좌표(주 화면 왼쪽 위 원점)."""

    owner: str
    name: str
    left: float
    top: float
    width: float
    height: float
    layer: int = 0
    pid: int = 0
    window_id: int = 0


def _quartz():
    """Quartz 모듈 지연 import(pyobjc-framework-Quartz). 없으면 CaptureUnavailable."""
    try:
        import Quartz  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise CaptureUnavailable(
            f"Quartz 없음({type(e).__name__}) — `pip install pyobjc-framework-Quartz`") from e
    return Quartz


def list_mac_windows(quartz=None) -> list[MacWindow]:
    """화면에 보이는 창 목록(Quartz `CGWindowListCopyWindowInfo`) → MacWindow 리스트.

    화면 기록 권한이 없으면 다른 앱 창의 ``kCGWindowName`` 이 빠진다(소유자 이름은 남는다) — 이름은 "" 로 둔다.
    """
    q = quartz or _quartz()
    opts = q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements
    infos = q.CGWindowListCopyWindowInfo(opts, q.kCGNullWindowID) or []
    out = []
    for d in infos:
        b = d.get("kCGWindowBounds") or {}
        try:
            out.append(MacWindow(
                owner=str(d.get("kCGWindowOwnerName") or ""), name=str(d.get("kCGWindowName") or ""),
                left=float(b.get("X", 0)), top=float(b.get("Y", 0)),
                width=float(b.get("Width", 0)), height=float(b.get("Height", 0)),
                layer=int(d.get("kCGWindowLayer", 0) or 0), pid=int(d.get("kCGWindowOwnerPID", 0) or 0),
                window_id=int(d.get("kCGWindowNumber", 0) or 0)))
        except (TypeError, ValueError):
            continue
    return out


def _norm(s: str) -> str:
    """비교용 정규화: 소문자 영숫자만."""
    return "".join(ch for ch in s.lower() if ch.isalnum())


def pick_mac_game_window(windows: Iterable[MacWindow], title: str = LOL_WINDOW_TITLE) -> MacWindow | None:
    """창 목록에서 게임 창 하나를 고른다 [Hypothesis — mac 창 이름 미확인].

    후보: 일반 창 레이어(0), 한 변 ≥ MAC_MIN_WINDOW_PT, 소유자/제목에 title 또는 "leagueoflegends" 포함,
    소유자가 로비/런처(LeagueClient*, Riot Client)가 아님. 우선순위: 제목이 title 과 정확히 일치 →
    제목에 title 포함 → 넓이 큰 것.
    """
    t = _norm(title or "")
    best, best_key = None, None
    for w in windows:
        if w.layer != 0 or w.width < MAC_MIN_WINDOW_PT or w.height < MAC_MIN_WINDOW_PT:
            continue
        on, nn = _norm(w.owner), _norm(w.name)
        if any(h in on for h in MAC_EXCLUDE_OWNER_HINTS):
            continue
        hit = (t and (t in nn or t in on)) or any(h in on or h in nn for h in MAC_GAME_HINTS)
        if not hit:
            continue
        key = (bool(t) and nn == t, bool(t) and t in nn, w.width * w.height)
        if best_key is None or key > best_key:
            best, best_key = w, key
    return best


def points_to_pixels(rect: tuple[float, float, float, float], scale: float) -> tuple[int, int, int, int]:
    """(left, top, w, h) 포인트 → 픽셀(반올림). Retina 면 scale=2.0."""
    return tuple(int(round(v * scale)) for v in rect)  # type: ignore[return-value]


def pixels_to_points(rect: tuple[float, float, float, float], scale: float) -> tuple[float, float, float, float]:
    """(left, top, w, h) 픽셀 → 포인트(mss/Quartz 입력용). scale ≤ 0 이면 1 로 본다."""
    s = scale if scale and scale > 0 else 1.0
    return tuple(v / s for v in rect)  # type: ignore[return-value]


def mac_backing_scale(quartz=None, rect_pt: tuple[float, float, float, float] | None = None) -> float:
    """창(또는 주 화면)이 있는 디스플레이의 포인트→픽셀 배율. Retina 2.0, 일반 1.0.

    1순위 Quartz 디스플레이 모드(`CGDisplayModeGetPixelWidth / CGDisplayModeGetWidth`), 2순위
    AppKit `NSScreen.mainScreen().backingScaleFactor()`, 둘 다 실패하면 1.0.
    [Hypothesis] "더 많은 공간" 같은 배율 해상도에서도 모드 픽셀/포인트 비가 mss 결과와 같다고 가정 —
    실시간 캡처는 결과를 요청 픽셀 크기로 다시 맞추므로(`_make_mac_grabber`) 어긋나도 ROI 크기는 유지된다.
    """
    try:
        q = quartz or _quartz()
        display = q.CGMainDisplayID()
        if rect_pt is not None and hasattr(q, "CGGetDisplaysWithRect"):
            try:
                err, ids, count = q.CGGetDisplaysWithRect(q.CGRectMake(*rect_pt), 1, None, None)
                if not err and count and ids:
                    display = ids[0]
            except Exception:  # noqa: BLE001
                pass
        mode = q.CGDisplayCopyDisplayMode(display)
        pw, w = q.CGDisplayModeGetPixelWidth(mode), q.CGDisplayModeGetWidth(mode)
        if pw and w:
            return float(pw) / float(w)
    except Exception:  # noqa: BLE001
        pass
    try:
        import AppKit  # type: ignore

        return float(AppKit.NSScreen.mainScreen().backingScaleFactor())
    except Exception:  # noqa: BLE001
        return 1.0


def mac_screen_recording_allowed(quartz=None, windows: list[MacWindow] | None = None) -> bool | None:
    """화면 기록 권한 여부. True/False, 판단 불가면 None.

    1순위 `CGPreflightScreenCaptureAccess()`(macOS 10.15+, 묻지 않고 확인만). 없으면 휴리스틱:
    이 프로세스가 아닌 일반 창이 있는데 전부 제목이 비어 있으면 권한 없음으로 본다 [Hypothesis].
    """
    q = quartz or _quartz()
    f = getattr(q, "CGPreflightScreenCaptureAccess", None)
    if f is not None:
        try:
            return bool(f())
        except Exception:  # noqa: BLE001
            pass
    wins = windows if windows is not None else list_mac_windows(q)
    me = os.getpid()
    others = [w for w in wins if w.pid != me and w.layer == 0]
    if others and all(not w.name for w in others):
        return False
    return True if any(w.name for w in others) else None


SCREEN_RECORDING_REQUESTED = (
    "화면 기록 권한을 요청했습니다 — 대화상자에서 허용하거나 시스템 설정 → 개인정보 보호 및 보안 → 화면 기록에서 "
    "LoLCoach(앱 묶음이 아니면 터미널)를 켠 뒤 코치를 다시 켜세요"
)


def request_mac_screen_recording(quartz=None) -> tuple[bool, str]:
    """시작 때 화면 기록 권한 확인 → 없으면 **한 번** 요청 → ``(권한 있음, 자기 점검 문구)``. 예외를 던지지 않는다.

    목적(최종 리뷰): 채팅 읽기 캡처는 게임 중(롤이 맨 앞)에만 돈다. 확인만 하고 묻지 않으면 권한 대화상자가 게임 중
    첫 캡처에 뜨거나 아예 안 뜬다(목록에 앱이 없어 손으로 추가해야 함). 그래서 시작할 때
    ``CGPreflightScreenCaptureAccess()`` 가 False 면 ``CGRequestScreenCaptureAccess()`` 를 한 번 불러 대화상자를 게임 전에
    띄운다(오버레이 모드면 LoLCoach 이름으로). macOS 는 허용해도 **앱을 다시 켜야** 캡처가 된다.

    반환: 이미 있음 → (True, "화면 기록 권한 있음"). 요청 → 요청이 곧바로 True 면 (True, …), 아니면
    (False, ``SCREEN_RECORDING_REQUESTED``). macOS 아님·Quartz 없음·확인 함수 없음(10.15 미만)·요청 함수 없음 → (False, 사유).
    quartz : 테스트용 Quartz 대체(None 이면 지연 import).
    [Hypothesis] 이전에 거부한 앱에는 macOS 가 대화상자를 다시 띄우지 않는다 — 문구가 시스템 설정 경로도 함께 안내한다.
    """
    if sys.platform != "darwin":
        return False, f"화면 기록 권한 요청은 macOS 전용(platform={sys.platform})"
    try:
        q = quartz or _quartz()
    except CaptureUnavailable as e:
        return False, str(e)
    preflight = getattr(q, "CGPreflightScreenCaptureAccess", None)
    if preflight is None:
        return False, "화면 기록 권한 확인 함수 없음(macOS 10.15 이상 필요)"
    try:
        if bool(preflight()):
            return True, "화면 기록 권한 있음"
    except Exception as e:  # noqa: BLE001
        return False, f"화면 기록 권한 확인 실패({type(e).__name__})"
    request = getattr(q, "CGRequestScreenCaptureAccess", None)
    if request is None:
        return False, "화면 기록 권한 없음 — " + SCREEN_RECORDING_HELP
    try:
        granted = bool(request())
    except Exception as e:  # noqa: BLE001
        return False, f"화면 기록 권한 요청 실패({type(e).__name__}) — " + SCREEN_RECORDING_HELP
    if granted:
        return True, "화면 기록 권한 있음(방금 허용)"
    return False, SCREEN_RECORDING_REQUESTED


def _require_mac_screen_recording(quartz=None) -> None:
    """권한이 확실히 없을 때만 ScreenRecordingPermissionMissing(판단 불가는 통과)."""
    if mac_screen_recording_allowed(quartz) is False:
        log.warning(SCREEN_RECORDING_HELP)
        raise ScreenRecordingPermissionMissing()


_LAST_MAC_LOG: list = [None]   # 같은 내용 로그를 프레임마다 반복하지 않기 위한 마지막 메시지


def _log_once(level: int, msg: str, *args) -> None:
    text = msg % args if args else msg
    if _LAST_MAC_LOG[0] != text:
        _LAST_MAC_LOG[0] = text
        log.log(level, text)


def _find_mac_game_window_geometry(title: str = LOL_WINDOW_TITLE, quartz=None):
    """macOS 게임 창 → ((left, top, w, h) 픽셀, scale). 없으면 None. 찾은/못 찾은 결과를 로그로 남긴다."""
    q = quartz or _quartz()
    wins = list_mac_windows(q)
    w = pick_mac_game_window(wins, title)
    if w is None:
        league = [f"{x.owner!r}/{x.name!r}" for x in wins if "league" in _norm(x.owner + x.name)
                  or "riot" in _norm(x.owner)]
        _log_once(logging.WARNING, "게임 창을 찾지 못했습니다(창 %d개 중 League/Riot 관련: %s)",
                  len(wins), ", ".join(league) or "없음")
        return None
    rect_pt = (w.left, w.top, w.width, w.height)
    scale = mac_backing_scale(q, rect_pt)
    px = points_to_pixels(rect_pt, scale)
    _log_once(logging.INFO, "게임 창: owner=%r name=%r %gx%gpt ×%g → %dx%dpx",
              w.owner, w.name, w.width, w.height, scale, px[2], px[3])
    return px, scale


def _mac_main_display_geometry(quartz=None):
    """주 화면 전체 → ((0, 0, w, h) 픽셀, scale)."""
    q = quartz or _quartz()
    b = q.CGDisplayBounds(q.CGMainDisplayID())
    rect_pt = (float(b.origin.x), float(b.origin.y), float(b.size.width), float(b.size.height))
    scale = mac_backing_scale(q, rect_pt)
    return points_to_pixels(rect_pt, scale), scale


def _make_mac_grabber():
    """macOS mss 캡처 함수 → ("mss", grab(left, top, w, h, scale)->BGR|None).

    입력은 **픽셀**. mss 에는 포인트로 넘기고(pixels_to_points), 돌아온 이미지가 요청 픽셀 크기와
    다르면(배율 추정 오차) 그 크기로 다시 맞춘다 — 출력 프레임은 항상 (h, w) 픽셀이다.
    """
    try:
        import mss  # type: ignore

        sct = mss.mss()
    except Exception as e:  # noqa: BLE001
        raise CaptureUnavailable(f"mss 없음({type(e).__name__}: {e}) — `pip install mss`") from e

    def g(left, top, w, h, scale=1.0):
        lp, tp, wp, hp = pixels_to_points((left, top, w, h), scale)
        mon = {"left": int(round(lp)), "top": int(round(tp)),
               "width": max(1, int(round(wp))), "height": max(1, int(round(hp)))}
        shot = np.asarray(sct.grab(mon))
        if shot.size == 0:
            return None
        img = np.ascontiguousarray(shot[:, :, :3])  # BGRA → BGR
        if img.shape[0] != h or img.shape[1] != w:
            import cv2

            img = cv2.resize(img, (int(w), int(h)), interpolation=cv2.INTER_AREA)
        return img
    return "mss", g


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
    """게임 창 (클라이언트) 영역 (left, top, width, height) — **픽셀** 화면 좌표. 없으면 None.

    Windows: user32 FindWindowW(정확한 제목) + 클라이언트 영역(per-monitor DPI aware → 물리 픽셀).
    macOS: Quartz 창 목록에서 관대하게 고른 창의 경계(포인트) × Retina 배율. 창 모드면 제목 표시줄이
    포함된다 [Hypothesis] — 테두리 없는 창/전체 화면을 권한다(보정 스크린샷도 같은 영역이라 ROI 는 일관).
    """
    _require_capture_platform()
    if sys.platform == "darwin":
        geo = _find_mac_game_window_geometry(title)
        return None if geo is None else geo[0]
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
def config_dirs(platform: str | None = None) -> list[Path]:
    """플랫폼별 LoL Config 디렉터리 후보(존재 여부 무관, 우선순위 순).

    Windows: C:\\Riot Games\\League of Legends\\{Config, Game\\Config}.
    macOS [Hypothesis]: {/Applications, ~/Applications}/League of Legends.app/{Contents/LoL/Config,
    Contents/LoL/Game/Config}. 그 외 플랫폼: 빈 리스트.
    """
    plat = platform or sys.platform
    if plat == "win32":
        return [Path(p) for p in WIN_CONFIG_DIRS]
    if plat == "darwin":
        return [Path(os.path.expanduser(app)) / sub for app in MAC_LOL_APP_DIRS for sub in MAC_CONFIG_SUBDIRS]
    return []


def game_cfg_candidates(platform: str | None = None) -> list[Path]:
    """game.cfg 경로 후보. Windows 는 기존 `GAME_CFG_CANDIDATES` 그대로."""
    plat = platform or sys.platform
    if plat == "win32":
        return [Path(p) for p in GAME_CFG_CANDIDATES]
    return [d / "game.cfg" for d in config_dirs(plat)]


def persisted_settings_candidates(platform: str | None = None) -> list[Path]:
    """PersistedSettings.json 경로 후보(game.cfg 와 같은 디렉터리)."""
    return [d / "PersistedSettings.json" for d in config_dirs(platform)]


def read_game_cfg(path: str | Path | None = None) -> dict[str, dict[str, str]]:
    """game.cfg(INI 형식) → {section: {key: value}}. 못 찾으면 {}.

    path 가 없으면 현재 플랫폼의 game.cfg 후보를 보고, 없으면 같은 폴더의 PersistedSettings.json 에서
    Game.cfg 부분을 읽는다(`parse_persisted_settings`). path 가 .json 이면 PersistedSettings 로 읽는다.
    """
    if path:
        p = Path(path)
        if not p.is_file():
            return {}
        text = p.read_text(encoding="utf-8", errors="replace")
        return parse_persisted_settings(text) if p.suffix.lower() == ".json" else parse_game_cfg(text)
    for p in game_cfg_candidates():
        if p.is_file():
            return parse_game_cfg(p.read_text(encoding="utf-8", errors="replace"))
    for p in persisted_settings_candidates():
        if p.is_file():
            out = parse_persisted_settings(p.read_text(encoding="utf-8", errors="replace"))
            if out:
                return out
    return {}


def parse_persisted_settings(text: str) -> dict[str, dict[str, str]]:
    """PersistedSettings.json → game.cfg 와 같은 {section: {key: value}} (Game.cfg 파일 부분만).

    [Hypothesis] 형식: {"files": [{"name": "Game.cfg", "sections": [{"name": "HUD", "settings":
    [{"name": "MinimapScale", "value": "1.0"}]}]}]} — 공개 커뮤니티 자료 기준, 실제 파일로 미검증.
    읽을 수 없으면 {}.
    """
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    out: dict[str, dict[str, str]] = {}
    for f in (data.get("files") or []) if isinstance(data, dict) else []:
        if str(f.get("name", "")).lower() != "game.cfg":
            continue
        for sec in f.get("sections") or []:
            d = out.setdefault(str(sec.get("name", "")), {})
            for st in sec.get("settings") or []:
                if "name" in st:
                    d[str(st["name"])] = str(st.get("value", ""))
    return out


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


# ── 진단 CLI ─────────────────────────────────────────────
def probe_lines() -> list[str]:
    """첫 실행 점검용 진단 줄: 캡처 지원·창 목록·배율·권한·game.cfg 위치. 캡처는 하지 않는다."""
    ok, why = capture_support()
    lines = [f"플랫폼 {sys.platform}: 캡처 {'가능' if ok else '불가'} — {why}"]
    if sys.platform == "darwin":
        try:
            q = _quartz()
            wins = list_mac_windows(q)
            lines.append(f"화면 기록 권한: {mac_screen_recording_allowed(q, wins)} (None = 판단 불가)")
            lines.append(f"주 화면 배율: {mac_backing_scale(q)}")
            for w in wins:
                if w.layer == 0:
                    lines.append(f"  창 owner={w.owner!r} name={w.name!r} {w.width:g}x{w.height:g}pt @({w.left:g},{w.top:g})")
            g = pick_mac_game_window(wins)
            lines.append("게임 창: " + (f"owner={g.owner!r} name={g.name!r}" if g else "못 찾음(게임 실행 중인지 확인)"))
        except CaptureUnavailable as e:
            lines.append(f"Quartz 점검 불가: {e}")
    found = [p for p in game_cfg_candidates() + persisted_settings_candidates() if p.is_file()]
    lines.append("설정 파일: " + (", ".join(map(str, found)) if found else
                             "못 찾음(후보: " + ", ".join(map(str, game_cfg_candidates())) + ")"))
    if found:
        lines.append(f"미니맵 설정: {minimap_settings(read_game_cfg())}")
    return lines


if __name__ == "__main__":
    for _line in probe_lines():
        print(_line)

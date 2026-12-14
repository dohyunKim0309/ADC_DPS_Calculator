"""오버레이 패널 위치·접힘 상태 저장(`~/.lolcoach/overlay.json`).

좌표 규약(이 모듈과 `OverlayHost` 가 공유): **전역 좌상단 원점 포인트** — 주 화면(메뉴 막대 화면)의
좌상단이 (0, 0), x 는 오른쪽, y 는 아래로 증가한다(Quartz `CGDisplayBounds` 와 같은 공간).
패널 위치 (x, y) 는 패널의 **좌상단 모서리**다. 높이가 바뀌어도(접기·내용 변화) 위쪽 가장자리가 그대로라
저장값이 흔들리지 않는다. Cocoa(좌하단 원점) 변환은 호스트가 한다.

화면 목록 `screens` 는 같은 공간의 `(x, y, w, h)` 들이고, 첫 번째가 주 화면이다(기본 위치 기준).
저장된 위치의 머리줄 잡는 점이 어느 화면에도 없으면(외장 모니터를 뺐을 때 등) 그 패널만 기본 위치로 되돌린다.
GUI 의존성이 없는 순수 모듈이다.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Iterable, Optional, Sequence

log = logging.getLogger("coach.overlay")

PANELS = ("coach", "spells")
DEFAULT_PATH = "~/.lolcoach/overlay.json"
HEADER_H = 26                 # 머리줄 높이(공유 계약, 고정)
DEFAULT_MARGIN_X = 36         # 기본 위치: 주 화면 왼쪽에서
DEFAULT_MARGIN_TOP = 16       # 기본 위치: 주 화면 위쪽에서
DEFAULT_GAP = 10              # 주문 패널은 코치 패널 아래 이만큼
# 기본 주문 패널 y 를 정할 때만 쓰는 코치 패널 높이(시안 정보 패널 256px). 실제 높이는 내용에 따라 바뀐다.
DEFAULT_COACH_HEIGHT = 256
# 머리줄에서 "잡을 수 있는 점": 좌상단에서 (GRAB_INSET, HEADER_H/2). 이 점이 화면 안이면 끌어올 수 있다.
GRAB_INSET = 20

Screen = Sequence[float]      # (x, y, w, h) 좌상단 원점 포인트


def default_positions(screens: Optional[Sequence[Screen]] = None) -> dict[str, dict]:
    """주 화면(screens[0], 없으면 원점) 기준 기본 위치. 코치 (36, 상단 16), 주문 패널은 그 아래 10px.

    Returns:
        {"coach": {"x","y","minimized"}, "spells": {...}} — 새 dict.
    """
    sx, sy = (float(screens[0][0]), float(screens[0][1])) if screens else (0.0, 0.0)
    x = int(round(sx + DEFAULT_MARGIN_X))
    y = int(round(sy + DEFAULT_MARGIN_TOP))
    return {
        "coach": {"x": x, "y": y, "minimized": False},
        "spells": {"x": x, "y": y + DEFAULT_COACH_HEIGHT + DEFAULT_GAP, "minimized": False},
    }


def grab_point_on_screen(x: float, y: float, screens: Iterable[Screen]) -> bool:
    """패널 좌상단 (x, y) 의 머리줄 잡는 점이 어느 화면 안에 있는가(경계 포함, 오른쪽·아래 경계 제외)."""
    px, py = x + GRAB_INSET, y + HEADER_H / 2.0
    for s in screens:
        sx, sy, sw, sh = (float(v) for v in s[:4])
        if sx <= px < sx + sw and sy <= py < sy + sh:
            return True
    return False


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


class PanelLayout:
    """두 패널(`coach`, `spells`)의 위치·접힘 상태. `load` 로 만들고 `set` 후 `save`.

    스레드 안전하지 않다 — 오버레이 호스트(메인 스레드)에서만 쓴다.
    """

    def __init__(self, path: Path, screens: Optional[Sequence[Screen]], panels: dict[str, dict]):
        self.path = Path(path)
        self.screens: list[tuple] = [tuple(s) for s in (screens or [])]
        self._panels = panels

    # ── 읽기·쓰기 ─────────────────────────────────────────
    @classmethod
    def load(cls, path: Optional[os.PathLike | str] = None,
             screens: Optional[Sequence[Screen]] = None) -> "PanelLayout":
        """저장 파일을 읽어 만든다. 파일이 없거나 깨졌으면 기본값(예외 없음).

        Args:
            path: 저장 파일(기본 `~/.lolcoach/overlay.json`).
            screens: 현재 화면들(좌상단 원점 `(x, y, w, h)`, 첫 번째가 주 화면). None/빈 목록이면
                화면을 모르는 것으로 보고 저장 위치를 검사하지 않는다(헤드리스·조회 실패).
        """
        p = Path(path if path is not None else DEFAULT_PATH).expanduser()
        panels = default_positions(screens)
        raw = None
        try:
            if p.is_file():
                raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            log.warning("[overlay] 패널 위치 파일을 읽지 못해 기본 위치를 씁니다: %s (%s)", p, e)
        saved = raw.get("panels") if isinstance(raw, dict) else None
        if isinstance(saved, dict):
            for name in PANELS:
                ent = saved.get(name)
                if (isinstance(ent, dict) and _is_num(ent.get("x")) and _is_num(ent.get("y"))
                        and isinstance(ent.get("minimized", False), bool)):
                    panels[name] = {"x": int(round(ent["x"])), "y": int(round(ent["y"])),
                                    "minimized": bool(ent.get("minimized", False))}
        lay = cls(p, screens, panels)
        lay.fit(screens)
        return lay

    def save(self) -> bool:
        """원자적으로 저장(임시 파일 → 교체). 실패하면 로그만 남기고 False — 오버레이 오류로 코치가 죽지 않게."""
        data = {"v": 1, "panels": {n: dict(self._panels[n]) for n in PANELS}}
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError as e:
            log.warning("[overlay] 패널 위치를 저장하지 못했습니다: %s (%s)", self.path, e)
            return False

    # ── 조회·변경 ─────────────────────────────────────────
    def get(self, panel: str) -> dict:
        """`{"x", "y", "minimized"}` 사본. 모르는 패널이면 KeyError."""
        return dict(self._panels[panel])

    def set(self, panel: str, **kw) -> None:
        """x, y(좌상단 원점, 반올림해 정수로), minimized 중 준 것만 바꾼다. 저장은 `save()`.

        Raises:
            KeyError: 모르는 패널. TypeError: 모르는 키.
        """
        ent = self._panels[panel]
        bad = set(kw) - {"x", "y", "minimized"}
        if bad:
            raise TypeError(f"모르는 패널 속성: {sorted(bad)}")
        for k in ("x", "y"):
            if k in kw:
                ent[k] = int(round(float(kw[k])))
        if "minimized" in kw:
            ent["minimized"] = bool(kw["minimized"])

    def fit(self, screens: Optional[Sequence[Screen]]) -> list[str]:
        """잡는 점이 어느 화면에도 없는 패널을 기본 위치로 되돌린다(접힘 상태는 유지).

        Args:
            screens: 현재 화면들. None/빈 목록이면 아무것도 하지 않는다.
        Returns:
            되돌린 패널 이름 목록(순서 = PANELS).
        """
        if not screens:
            return []
        self.screens = [tuple(s) for s in screens]
        defaults = default_positions(screens)
        moved = []
        for name in PANELS:
            ent = self._panels[name]
            if not grab_point_on_screen(ent["x"], ent["y"], screens):
                ent["x"], ent["y"] = defaults[name]["x"], defaults[name]["y"]
                moved.append(name)
        if moved:
            log.info("[overlay] 화면 밖 패널을 기본 위치로: %s", ", ".join(moved))
        return moved

"""Live Client API 폴 결과 녹화/로드 — 타임스탬프 JSONL(선택적 gzip).

한 줄 = 한 스냅샷::

    {"v": 1, "wall_time": <time.time()>, "game_time": <gameData.gameTime>, "data": {...allgamedata...}}

``wall_time`` 과 ``game_time`` 을 둘 다 남겨 ``ReplaySource`` 가 ×N 속도로 재생할 수 있다.
경로가 ``.gz`` 로 끝나면 gzip 으로 읽고 쓴다(Windows/Linux 동일, 표준 라이브러리만).
"""
from __future__ import annotations

import gzip
import io
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

FORMAT_VERSION = 1


@dataclass(frozen=True)
class Snapshot:
    """녹화된 한 폴. data 는 allgamedata 원본 dict."""
    wall_time: float
    game_time: float
    data: dict


def _open(path: Path, mode: str):
    """확장자(.gz)에 따라 텍스트 모드 파일 핸들을 연다(UTF-8)."""
    if path.suffix == ".gz":
        return io.TextIOWrapper(gzip.open(path, mode.replace("t", "") + "b"), encoding="utf-8")
    return path.open(mode, encoding="utf-8")


def game_time_of(data: dict) -> Optional[float]:
    """allgamedata 의 gameData.gameTime(없으면 None)."""
    try:
        return float((data.get("gameData") or {}).get("gameTime"))
    except (TypeError, ValueError, AttributeError):
        return None


class Recorder:
    """스냅샷을 JSONL(.gz)로 append 하는 녹화기. ``with Recorder(p) as r: r.record(d)``.

    dedupe=True 면 game_time 이 직전과 같은(게임 일시정지/로딩) 스냅샷은 건너뛴다.
    """

    def __init__(self, path, dedupe: bool = True, append: bool = False):
        """path: 출력 파일(부모 폴더 자동 생성). append: 기존 파일 뒤에 이어 쓰기."""
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.dedupe = dedupe
        self._fh = _open(self.path, "at" if append else "wt")
        self._last_gt: Optional[float] = None
        self.count = 0

    def record(self, data: dict, wall_time: Optional[float] = None) -> bool:
        """한 스냅샷 기록. 기록했으면 True(중복 건너뛰면 False). data None 은 무시."""
        if not data:
            return False
        gt = game_time_of(data)
        if self.dedupe and gt is not None and gt == self._last_gt:
            return False
        self._last_gt = gt
        line = {"v": FORMAT_VERSION, "wall_time": time.time() if wall_time is None else float(wall_time),
                "game_time": gt, "data": data}
        self._fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        self._fh.flush()
        self.count += 1
        return True

    def close(self) -> None:
        """파일 닫기."""
        if self._fh and not self._fh.closed:
            self._fh.close()

    def __enter__(self) -> "Recorder":
        """컨텍스트 진입."""
        return self

    def __exit__(self, *exc) -> None:
        """컨텍스트 종료 시 닫기."""
        self.close()


def iter_recording(path) -> Iterator[Snapshot]:
    """녹화 파일을 스냅샷 단위로 순회. 깨진 줄/데이터 없는 줄은 건너뛴다.

    순수 allgamedata dict 한 줄씩인 JSONL(wall_time 없음)도 받는다 — game_time 을 wall_time 대용으로 쓴다.
    """
    p = Path(path).expanduser()
    with _open(p, "rt") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            data = obj.get("data") if "data" in obj else (obj if "gameData" in obj else None)
            if not isinstance(data, dict):
                continue
            gt = obj.get("game_time")
            gt = game_time_of(data) if gt is None else float(gt)
            if gt is None:
                continue
            wt = obj.get("wall_time")
            yield Snapshot(float(gt if wt is None else wt), float(gt), data)


def load_recording(path) -> list:
    """녹화 파일 전체를 Snapshot 리스트로 로드(파일 순서 유지 — 여러 게임이 섞여도 정렬하지 않는다)."""
    return list(iter_recording(path))

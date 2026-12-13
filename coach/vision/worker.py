"""vision 비동기 생산자(DESIGN v0.2: 폴링 루프를 막지 않는다).

`VisionWorker` 는 자기 스레드에서 캡처 → 검출 → 추적을 돌리고, 알림 dict 와 최신 스냅샷을
큐에 넣는다. 메인 루프는 `set_state(state)` 로 로스터·게임 시간을 넘겨 주기만 하면 된다.
vision 이 꺼져 있거나 실패해도 소비자는 `latest()` 가 None 인 상태로 계속 동작한다.

검증: tests/coach/test_vision_tracker.py::test_worker_runs_on_image_source.
"""

from __future__ import annotations

import queue
import threading
import time


class VisionWorker:
    """캡처·검출·추적 스레드.

    Args:
        source: FrameSource(`capture.ImageFileSource` / `ScreenMinimapSource`).
        detector: `minimap.MinimapDetector`.
        tracker: `tracker.MinimapTracker`.
        out_queue: 결과를 넣을 큐. 항목 = {"type": "alert", "alert": dict} 또는
            {"type": "snapshot", "snapshot": dict, "detections": list}.
        interval: 프레임 간격(초). 0.2 = 5 fps (점멸 판정 0.25s 창 안에 들도록).
    """

    def __init__(self, source, detector, tracker, out_queue: queue.Queue | None = None,
                 interval: float = 0.2):
        self.source = source
        self.detector = detector
        self.tracker = tracker
        self.queue = out_queue if out_queue is not None else queue.Queue(maxsize=256)
        self.interval = interval
        self._state = None
        self._state_wall = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest: dict | None = None
        self.errors = 0
        self.last_error: str | None = None

    def set_state(self, state) -> None:
        """최신 GameState 전달(로스터 갱신 + 게임 시간 기준점)."""
        with self._lock:
            if self._state is None or _roster_sig(state) != _roster_sig(self._state):
                self.tracker.set_roster_from_state(state)
            self._state = state
            self._state_wall = time.monotonic()

    def game_time(self) -> float | None:
        """마지막 GameState 의 game_time + 그 후 경과(벽시계). 상태가 없으면 None."""
        with self._lock:
            if self._state is None:
                return None
            return float(getattr(self._state, "game_time", 0.0)) + (time.monotonic() - self._state_wall)

    def latest(self) -> dict | None:
        """최근 스냅샷(`tracker.snapshot`) — 아직 없으면 None."""
        return self._latest

    def step(self) -> bool:
        """프레임 1개 처리. 프레임/상태가 없으면 False."""
        t = self.game_time()
        if t is None:
            return False
        frame = self.source.grab()
        if frame is None:
            return False
        with self._lock:
            state = self._state
        dets = self.detector.detect_state(frame, state)
        alerts = self.tracker.update(dets, t)
        for a in alerts:
            self._put({"type": "alert", "alert": a})
        self._latest = self.tracker.snapshot(t)
        self._put({"type": "snapshot", "snapshot": self._latest, "detections": dets})
        return True

    def _put(self, item: dict) -> None:
        try:
            self.queue.put_nowait(item)
        except queue.Full:  # 소비자가 느리면 오래된 것 버림
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(item)
            except (queue.Empty, queue.Full):
                pass

    def _run(self) -> None:
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                self.step()
            except Exception as e:  # noqa: BLE001 — 선택 기능: 실패해도 앱을 죽이지 않는다
                self.errors += 1
                self.last_error = repr(e)
            self._stop.wait(max(0.0, self.interval - (time.monotonic() - t0)))

    def start(self) -> "VisionWorker":
        """데몬 스레드 시작."""
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="vision", daemon=True)
            self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        """스레드 정지 + 소스 닫기."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
        try:
            self.source.close()
        except Exception:  # noqa: BLE001
            pass


def _roster_sig(state) -> tuple:
    return tuple((getattr(p, "champion_key", None) or getattr(p, "champion", ""),
                  getattr(p, "is_ally", False), getattr(p, "is_me", False), getattr(p, "position", ""))
                 for p in getattr(state, "players", ()))

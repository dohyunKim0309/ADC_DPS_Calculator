"""추천 백그라운드 생산자 — DESIGN §2(비동기 생산자) / §4(선계산, 상점 열 때는 조회만).

- 별도 **프로세스**(multiprocessing spawn 컨텍스트 — Windows·macOS 기본과 같은 방식이라 리눅스
  테스트에서도 같은 경로를 탄다), 시작 시 우선순위를 낮춘다(Windows BELOW_NORMAL, POSIX nice+10).
- 재계산 조건: `state_digest` 가 바뀔 때만 — 골드 100 단위 버킷, 내 아이템, 내 레벨, 적 아이템.
  같은 digest 가 다시 오면 아무 것도 안 한다. 계산 중 새 요청이 쌓이면 **가장 최근 것만** 계산.
- `latest()` / `lookup(digest)` 는 메인 스레드에서 블로킹 없이 결과를 돌려준다(상점 조회 = 조회만).

메인 루프 쪽 사용 예::

    w = RecoWorker(config={"budget_s": 3.0}); w.start()
    w.submit(reco_input)            # 상태 스냅샷마다 호출해도 된다(digest 같으면 무시)
    res = w.latest()                # WorkerResult | None
    w.stop()

`InlineRecoWorker` 는 같은 API 를 동기 실행으로 제공한다(테스트·디버그용).
"""
from __future__ import annotations

import multiprocessing as mp
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass, field

from coach.reco.types import RecoInput, Recommendation

GOLD_BUCKET = 100


def state_digest(inp: RecoInput, gold_bucket: int = GOLD_BUCKET) -> tuple:
    """재계산 키 — (챔피언, 골드 버킷, 내 아이템, 레벨, 적 아이템/스탯).

    적은 계산 스탯(hp/방어/마저, 아이템 반영)과 이름으로 비교한다 — 적 아이템이 바뀌면 스탯이 바뀐다.
    """
    enemies = tuple(sorted(
        (str(e.get("champion", "")), round(float(e.get("hp", 0))), round(float(e.get("armor", 0))),
         round(float(e.get("mr", 0))), round(float(e.get("ad_gold", 0) or 0)),
         round(float(e.get("ap_gold", 0) or 0)), tuple(e.get("item_ids", ()) or ()))
        for e in inp.enemies))
    return (inp.champion_key, int(inp.gold // gold_bucket), tuple(inp.completed),
            tuple(sorted(inp.components)), inp.doran_key, inp.boots_key, inp.other_slots,
            int(inp.level), enemies)


@dataclass
class WorkerResult:
    """워커 결과 한 건."""

    digest: tuple
    recommendations: list[Recommendation]
    defense: list[Recommendation] = field(default_factory=list)
    seconds: float = 0.0
    sims: int = 0
    partial: bool = False
    error: str | None = None
    produced_at: float = 0.0


def lower_priority() -> None:
    """현재 프로세스 우선순위를 낮춘다(게임 FPS 보호). 실패는 무시."""
    try:
        if sys.platform == "win32":
            import ctypes
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
        else:
            os.nice(10)
    except Exception:
        pass


_SD = None


def _static_data():
    """워커 프로세스 안에서 쓸 StaticData(커밋된 스냅샷, 네트워크 없음). 한 번만 읽는다.

    없으면 None — 추천은 되지만 아이템 id 가 -1 이고 지불액은 시뮬 가격이 된다. 앱의 규칙 변수
    (완성 판정 등)가 id 에 의존하므로 반드시 넘겨야 한다(통합 리플레이에서 발견, 2026-12-13).
    """
    global _SD
    if _SD is None:
        try:
            from coach.data.static import StaticData
            _SD = StaticData.load(allow_fetch=False)
        except Exception:
            _SD = False
    return _SD or None


def _compute(inp: RecoInput, config: dict | None, digest: tuple) -> WorkerResult:
    """한 입력을 계산한다(프로세스·인라인 공통). 미지원 챔피언은 [미지원] 한 줄."""
    from coach.reco import adapter, recommender
    t0 = time.perf_counter()
    try:
        res = recommender.recommend_detailed(inp, recommender.RecoConfig.from_mapping(config),
                                             sd=_static_data())
        return WorkerResult(digest, res.recommendations, res.defense, res.seconds, res.sims,
                            res.partial, None, time.time())
    except adapter.UnsupportedChampion:
        return WorkerResult(digest, [recommender.unsupported_recommendation(inp.champion_key)],
                            [], time.perf_counter() - t0, 0, False, None, time.time())
    except Exception as exc:   # 워커는 죽지 않는다 — 오류를 결과로 돌려준다
        return WorkerResult(digest, [], [], time.perf_counter() - t0, 0, False,
                            f"{type(exc).__name__}: {exc}", time.time())


def _worker_main(in_q, out_q, config) -> None:
    """워커 프로세스 진입점(모듈 최상위 — spawn 피클 가능)."""
    lower_priority()
    os.environ.setdefault("MPLBACKEND", "Agg")
    while True:
        msg = in_q.get()
        if msg is None:
            return
        # 쌓인 요청 중 가장 최근 것만 계산한다.
        try:
            while True:
                nxt = in_q.get_nowait()
                if nxt is None:
                    return
                msg = nxt
        except queue.Empty:
            pass
        digest, inp = msg
        out_q.put(_compute(inp, config, digest))


class RecoWorker:
    """백그라운드 추천 프로세스 래퍼(메인 쪽 API)."""

    def __init__(self, config: dict | None = None, gold_bucket: int = GOLD_BUCKET,
                 max_cached: int = 32):
        self.config = dict(config or {})
        self.gold_bucket = gold_bucket
        self.max_cached = max_cached
        self._ctx = mp.get_context("spawn")
        self._in = self._ctx.Queue()
        self._out = self._ctx.Queue()
        self._proc = None
        self._results: dict[tuple, WorkerResult] = {}
        self._order: list[tuple] = []
        self._last_submitted: tuple | None = None
        self._latest: WorkerResult | None = None
        self._lock = threading.Lock()

    def start(self) -> "RecoWorker":
        """워커 프로세스 시작(데몬)."""
        if self._proc is None or not self._proc.is_alive():
            self._proc = self._ctx.Process(target=_worker_main, args=(self._in, self._out,
                                                                       self.config),
                                           name="coach-reco", daemon=True)
            self._proc.start()
        return self

    def submit(self, inp: RecoInput) -> bool:
        """상태 제출. digest 가 직전 제출과 같거나 이미 결과가 있으면 무시(False)."""
        digest = state_digest(inp, self.gold_bucket)
        with self._lock:
            if digest == self._last_submitted or digest in self._results:
                if digest in self._results:
                    self._latest = self._results[digest]
                self._last_submitted = digest
                return False
            self._last_submitted = digest
        self._in.put((digest, inp))
        return True

    def _drain(self) -> None:
        """완료된 결과를 비블로킹으로 거둬 캐시에 넣는다."""
        while True:
            try:
                res = self._out.get_nowait()
            except queue.Empty:
                return
            with self._lock:
                self._results[res.digest] = res
                self._order.append(res.digest)
                while len(self._order) > self.max_cached:
                    self._results.pop(self._order.pop(0), None)
                if res.digest == self._last_submitted or self._latest is None:
                    self._latest = res

    def latest(self) -> WorkerResult | None:
        """가장 최근 제출에 대한(없으면 마지막으로 나온) 결과. 블로킹 없음."""
        self._drain()
        with self._lock:
            return self._latest

    def lookup(self, inp_or_digest) -> WorkerResult | None:
        """특정 상태의 결과(상점 열 때 조회). 없으면 None."""
        self._drain()
        digest = (inp_or_digest if isinstance(inp_or_digest, tuple)
                  else state_digest(inp_or_digest, self.gold_bucket))
        with self._lock:
            return self._results.get(digest)

    def wait(self, inp: RecoInput, timeout: float = 10.0) -> WorkerResult | None:
        """테스트용: 해당 상태 결과가 나올 때까지 대기."""
        end = time.time() + timeout
        while time.time() < end:
            res = self.lookup(inp)
            if res is not None:
                return res
            time.sleep(0.02)
        return None

    def stop(self, timeout: float = 2.0) -> None:
        """워커 종료."""
        if self._proc is not None:
            try:
                self._in.put(None)
                self._proc.join(timeout)
            finally:
                if self._proc.is_alive():
                    self._proc.terminate()
                self._proc = None


class InlineRecoWorker(RecoWorker):
    """같은 API, 동기 계산(프로세스 없음) — 테스트·디버그용."""

    def __init__(self, config: dict | None = None, gold_bucket: int = GOLD_BUCKET,
                 max_cached: int = 32):
        self.config = dict(config or {})
        self.gold_bucket = gold_bucket
        self.max_cached = max_cached
        self._results = {}
        self._order = []
        self._last_submitted = None
        self._latest = None
        self._lock = threading.Lock()
        self.computed = 0

    def start(self):
        return self

    def submit(self, inp: RecoInput) -> bool:
        digest = state_digest(inp, self.gold_bucket)
        with self._lock:
            if digest == self._last_submitted or digest in self._results:
                self._last_submitted = digest
                if digest in self._results:
                    self._latest = self._results[digest]
                return False
            self._last_submitted = digest
        res = _compute(inp, self.config, digest)
        self.computed += 1
        with self._lock:
            self._results[digest] = res
            self._order.append(digest)
            while len(self._order) > self.max_cached:
                self._results.pop(self._order.pop(0), None)
            self._latest = res
        return True

    def _drain(self):
        return None

    def stop(self, timeout: float = 2.0):
        return None

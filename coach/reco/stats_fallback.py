"""엔진 미지원 챔피언의 통계 추천 — OP.GG 빌드 순서로 다음 목표와 "지금 살 것"을 고른다(스펙 2026-12-15 §3).

엔진(adc_sim) 추천과 별개의 구현이다. 목표 아이템이 adc_sim 에 없을 수 있어 DPS 를 계산하지 않고, 조합식만
정적 스냅샷(`StaticData`)의 레시피(`from_ids`)와 현재 패치 상점가로 따진다. 그래서 mDPG·score 는 없다(NaN,
기존 `[미지원]` 과 같은 표기 — 화면·LLM 요약은 NaN 을 걸러 null/키 없음으로 보낸다).

- 순서 = [코어1, 통계 1순위 신발, 코어2, 코어3, 그다음 4·5·6번째 순번마다 "아직 없고 앞에서 고르지 않은 첫 후보"].
  [Hypothesis] 신발은 코어 1개 뒤에 넣는다(스펙 §3 — OP.GG 통계에는 신발의 구매 순번이 없다).
- 목표 = 순서에서 처음으로 아직 없는 항목. 신발은 그 id 를 갖고 있거나, 장화(1001)로 만든 다른 신발(2단·3단)을
  가지면 완료로 본다.
- 지금 살 것 = 목표의 남은 지불액 ≤ 골드면 목표 자체. 아니면 목표 조합 트리에서 보유품으로 아직 채워지지 않은
  노드 중 지금 골드로 살 수 있는 가장 비싼 것. 없으면 저축(빈 튜플, 0).
- `StatsReco` 는 OP.GG 로드(`opgg.load_build` — 서버가 멈추면 최악 ~32초)를 백그라운드 스레드에서 한다.
  실패하면 `RETRY_DELAY_S`(60초) 뒤 다시, `RETRY_MAX`(3)번까지 받는다(게임 루프가 `retry_if_due` 로 몬다).
  게임 루프·오버레이는 `recommendations()` 로 조회만 한다(블로킹 없음). 앱은 판마다 새 StatsReco 를 만든다.
- 빈 목록은 "아직 받는 중"일 때만이다. 데이터 없음·빌드를 다 갖춤은 [미지원] 한 줄과 이유로 낸다(오버레이
  source "none", 즉답이 이유를 말한다).
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import Counter
from typing import Callable, Optional, Sequence

from coach.reco.opgg import BuildStats, load_build
from coach.reco.types import TAG_STATS, TAG_UNSUPPORTED, Recommendation

log = logging.getLogger(__name__)

BASIC_BOOTS_ID = 1001          # 장화 — 모든 2단 신발의 재료
SR_MAP_NUMBER = 11             # 소환사의 협곡
# Live Client gameMode 중 통계 추천을 하는 모드: 일반 협곡(랭크·일반 = CLASSIC), 신속 대전, 연습 모드.
# [Hypothesis] 신속 대전의 gameMode 표기는 "SWIFTPLAY" 로 본다(실게임 미확인).
SR_GAME_MODES = frozenset({"CLASSIC", "SWIFTPLAY", "PRACTICETOOL"})
NO_DATA_REASON = "이 챔피언은 추천 데이터가 없어요"
BUILD_DONE_REASON = "통계 빌드를 다 갖췄어요"
START_FAILED_REASON = "통계 추천을 시작하지 못했어요"
STALE_NOTE = "(지난 패치 자료)"
RETRY_DELAY_S = 60.0           # 로드 실패 뒤 다시 받기까지(벽시계 초)
RETRY_MAX = 3                  # 첫 시도 뒤 다시 받는 최대 횟수


def mode_off_reason(game_mode: str) -> str:
    """통계 추천을 하지 않는 모드(칼바람 등)에서 엔진 미지원 챔피언에게 보일 이유 문장. gameMode 문자열은 그대로."""
    return f"이 모드는 통계 추천을 하지 않아요 ({game_mode or '?'})"


def is_sr_mode(game_mode: str, map_number: int | None) -> bool:
    """통계 추천을 하는 판인가 — 맵 11(소환사의 협곡)이고 gameMode 가 CLASSIC·SWIFTPLAY·PRACTICETOOL 일 때만 참.

    칼바람(ARAM, 맵 12)·URF 같은 이벤트 모드는 빌드가 달라 OP.GG 랭크 통계를 쓰지 않는다(스펙 §3).
    """
    try:
        m = int(map_number) if map_number is not None else None
    except (TypeError, ValueError):
        return False
    return m == SR_MAP_NUMBER and str(game_mode or "").strip().upper() in SR_GAME_MODES


def _made_from_boots(item_id: int, sd) -> bool:
    """장화(1001)로 만든 신발인가(2단·3단). 장화 자체와 스냅샷에 없는 id 는 False."""
    if int(item_id) == BASIC_BOOTS_ID or sd.get_item(item_id) is None:
        return False
    return BASIC_BOOTS_ID in sd.components_closure(item_id)


def _build_order(build: BuildStats, has: Callable[[int], bool]) -> list[int]:
    """통계 빌드 순서 = [코어1, 신발 1순위, 코어2, 코어3, 4·5·6번째 순번마다 아직 없고 앞에서 고르지 않은 첫 후보].

    has: 이미 가진 것으로 볼지(신발 완료 규칙 포함). 코어·신발은 가졌어도 순서에 남기고(목표 고를 때 건너뜀),
    4번째 이후 순번은 가진 후보를 건너뛰어 그 순번의 다음 후보를 고른다. 순번에 고를 후보가 없으면 그 순번은 빈다.
    """
    order: list[int] = []
    core = list(build.core)
    head = core[:1] + list(build.boots[:1]) + core[1:]
    for iid in head:
        if iid not in order:
            order.append(iid)
    for slot in build.later:
        pick = next((c for c in slot if c not in order and not has(c)), None)
        if pick is not None:
            order.append(pick)
    return order


def _open_nodes(target_id: int, owned_ids: Sequence[int], sd) -> list[int]:
    """목표 조합 트리의 노드(목표 자신 제외) 중 보유품으로 아직 채워지지 않은 것(깊이 우선, 레시피 순서).

    보유품 배정은 `StaticData.recipe_purchase` 와 같은 규칙이다 — 위에서부터 내려가며 직계 재료를 가졌으면 그
    재료(와 그 하위 트리)를 통째로 채운 것으로 보고, 없으면 그 하위 트리로 내려간다. 보유품은 멀티셋(한 번씩만 쓴다).
    """
    pool = Counter(int(x) for x in owned_ids)
    out: list[int] = []

    def walk(node_id: int, top: bool) -> None:
        """한 노드: 보유로 채워졌으면 멈추고, 아니면 후보로 넣고 재료로 내려간다."""
        if not top and pool[node_id] > 0:
            pool[node_id] -= 1
            return
        it = sd.get_item(node_id)
        if it is None:
            return
        if not top:
            out.append(node_id)
        for child in it.from_ids:
            walk(int(child), False)

    walk(int(target_id), True)
    return out


def _buy_now(target_id: int, owned_ids: Sequence[int], gold: float, sd) -> tuple[tuple[int, ...], int]:
    """지금 살 것 (아이템 id 튜플, 지불액). 목표를 다 살 수 있으면 목표, 아니면 살 수 있는 가장 비싼 빈 노드, 없으면 ((), 0).

    지불액은 `sd.recipe_cost(노드, 보유)`(현재 패치 상점가, 보유 하위템 반영). 같은 값이면 트리에서 먼저 나온 것.
    """
    total = int(sd.recipe_cost(target_id, owned_ids))
    if total <= gold:
        return (int(target_id),), total
    best: Optional[tuple[int, int]] = None
    for node in _open_nodes(target_id, owned_ids, sd):
        cost = int(sd.recipe_cost(node, owned_ids))
        if cost <= gold and (best is None or cost > best[1]):
            best = (node, cost)
    return ((best[0],), best[1]) if best is not None else ((), 0)


def stats_reason(build: BuildStats, champion_name: str = "") -> str:
    """근거 한 줄 — "미스 포츈: 엔진 미지원 — 통계 추천(OP.GG 16.24, adc, 표본 180,746판, 승률 50%)",
    낡은 캐시면 뒤에 "(지난 패치 자료)". champion_name 이 비면 빌드의 챔피언 키(DDragon)를 쓴다."""
    who = champion_name or build.champion_key
    reason = (f"{who}: 엔진 미지원 — 통계 추천(OP.GG {build.version}, {build.position}, "
              f"표본 {build.sample:,}판, 승률 {build.win_rate:.0%})")
    return f"{reason} {STALE_NOTE}" if build.stale else reason


def recommend_from_build(build: BuildStats, owned_ids: Sequence[int], gold: float, sd) -> Recommendation | None:
    """OP.GG 빌드 통계 + 지금 보유 아이템·골드 → 통계 추천 한 줄. 순서의 모든 항목을 가졌으면 None.

    owned_ids: 지금 가진 아이템 id(멀티셋 — 롱소드 2개면 두 번). gold: 지금 골드. sd: StaticData.
    반환 Recommendation: mdpg_now·score = NaN(계산 안 함), dps_* = 0, tags = (TAG_STATS,), reason = `stats_reason`
    (챔피언 이름은 스냅샷의 한국어 이름, 없으면 키), stale = build.stale(지난 패치 캐시 — 오버레이 buy.stale 로 표시).
    """
    owned = [int(i) for i in owned_ids]
    owned_set = set(owned)
    boots_done = any(_made_from_boots(i, sd) for i in owned_set)

    def has(iid: int) -> bool:
        """가진 것으로 볼지 — 그 id 를 가졌거나, 신발이고 이미 다른 신발을 가졌다."""
        if iid in owned_set:
            return True
        return boots_done and (iid == BASIC_BOOTS_ID or _made_from_boots(iid, sd))

    target = next((i for i in _build_order(build, has) if not has(i)), None)
    if target is None or sd.get_item(target) is None:
        return None
    g = float(gold or 0.0)
    now_ids, cost = _buy_now(target, owned, g, sd)
    lookup = getattr(sd, "champion", None)          # 근거 문장의 챔피언 이름(스냅샷에 없으면 키)
    champ = lookup(build.champion_key) if callable(lookup) and build.champion_key else None
    return Recommendation(
        target_item_id=int(target), target_name=sd.item(target).name, buy_now_ids=now_ids, buy_now_cost=int(cost),
        gold_after=int(g - cost), mdpg_now=math.nan, score=math.nan, dps_now=0.0, dps_after=0.0, per_target={},
        defense=None, tags=(TAG_STATS,),
        reason=stats_reason(build, getattr(champ, "name_ko", "") or getattr(champ, "name", "") or ""),
        buy_now_names=tuple(sd.item(i).name for i in now_ids), stale=bool(build.stale))


def no_data_recommendation(reason: str = NO_DATA_REASON) -> Recommendation:
    """살 것을 내지 못할 때의 [미지원] 한 줄(NaN 표기는 기존 [미지원] 과 같다). reason 이 오버레이·즉답에 그대로 나간다.

    reason: 기본 "이 챔피언은 추천 데이터가 없어요"(통계도 못 받음). 그 밖에 `BUILD_DONE_REASON`(빌드를 다 갖춤),
    `mode_off_reason(...)`(통계 추천을 안 하는 모드), `START_FAILED_REASON`(통계 추천기를 시작하지 못함).
    """
    return Recommendation(-1, "", (), 0, 0, math.nan, math.nan, 0.0, 0.0, {}, None, (TAG_UNSUPPORTED,), reason)


class StatsReco:
    """엔진 미지원 챔피언 한 명(한 판)의 통계 추천기. OP.GG 로드는 백그라운드 스레드에서, 조회는 블로킹 없이.

    sd: StaticData. client·cache_root: `load_build` 에 그대로 넘긴다(기본 새 OpggClient, ``~/.lolcoach/cache/builds``).
    loader: `load_build` 와 같은 서명의 함수(테스트용 대역). clock: 다시 받기 간격을 재는 시계(기본
    ``time.monotonic``, 테스트는 주입). status: 사람이 읽는 상태 한 줄(자기 점검·로그용, 챔피언 키 포함).
    로드가 실패하면(None·예외 — 타임아웃·5xx·늦게 붙은 와이파이) `retry_if_due` 가 `RETRY_DELAY_S` 뒤 다시,
    `RETRY_MAX` 번까지 받는다. 그동안 조회는 "데이터가 없어요" 한 줄이다.
    """

    def __init__(self, sd, *, client=None, cache_root=None, loader: Callable = load_build,
                 clock: Callable[[], float] = time.monotonic):
        self.sd = sd
        self.client = client
        self.cache_root = cache_root
        self.loader = loader
        self.clock = clock
        self.status = "대기 — 아직 로드 안 함"
        self._lock = threading.Lock()
        self._started = False
        self._done = threading.Event()
        self._build: Optional[BuildStats] = None
        self._failed = False
        self._args: Optional[tuple[str, str]] = None    # 첫 ensure 의 (챔피언 키, 포지션) — 다시 받을 때 그대로
        self._loading = False
        self._retries = 0                                 # 첫 시도 뒤 다시 받은 횟수
        self._failed_at: Optional[float] = None           # 마지막 실패 시각(clock)

    def ensure(self, champion_key: str, live_position: str, game_mode: str, map_number: int | None) -> bool:
        """처음 한 번 OP.GG 로드를 백그라운드 스레드로 시작한다. 시작(또는 다시 받기 시작)했으면 True.

        소환사의 협곡(일반·신속·연습)이 아니면 아무것도 하지 않는다(False). 이미 시작했으면 `retry_if_due` 와 같다
        (실패 뒤 간격이 지났을 때만 첫 인자로 다시 받는다 — 다른 챔피언 인자는 무시, 판마다 새 객체를 쓴다).
        live_position 은 Live Client 포지션 그대로 넘긴다 — 빈 값(연습 모드)이면 로더가 최다 포지션을 고른다.
        """
        if not is_sr_mode(game_mode, map_number):
            with self._lock:
                if not self._started:
                    self.status = f"통계 추천 안 함 — 소환사의 협곡 일반·연습 모드가 아님({game_mode or '?'}, 맵 {map_number})"
            return False
        with self._lock:
            if self._started:
                args = self._retry_args_locked()
            else:
                self._started = True
                self._loading = True
                self._args = args = (champion_key, live_position)
                self.status = f"OP.GG 빌드 통계 받는 중({champion_key})"
        if args is None:
            return False
        self._spawn(*args)
        return True

    def retry_if_due(self) -> bool:
        """로드가 실패했고 마지막 실패에서 `RETRY_DELAY_S` 가 지났고 다시 받은 횟수가 `RETRY_MAX` 미만이면 다시
        받기를 백그라운드로 시작한다(True). 그 밖에는 아무것도 하지 않는다(False). 게임 루프가 매 상태 부른다 — 가볍다."""
        with self._lock:
            args = self._retry_args_locked() if self._started else None
        if args is None:
            return False
        self._spawn(*args)
        return True

    def _retry_args_locked(self) -> Optional[tuple[str, str]]:
        """(잠금 안에서) 다시 받을 때면 상태를 '받는 중'으로 바꾸고 로더 인자를 돌려준다. 아니면 None."""
        if (not self._failed or self._loading or self._args is None or self._retries >= RETRY_MAX
                or self._failed_at is None or self.clock() - self._failed_at < RETRY_DELAY_S):
            return None
        self._retries += 1
        self._loading = True
        self._done.clear()
        self.status = f"OP.GG 빌드 통계 다시 받는 중({self._args[0]}, {self._retries}/{RETRY_MAX})"
        return self._args

    def _spawn(self, champion_key: str, live_position: str) -> None:
        """로드 스레드(데몬 ``coach-stats-reco``)를 띄운다."""
        threading.Thread(target=self._load, args=(champion_key, live_position), name="coach-stats-reco",
                         daemon=True).start()

    def _load(self, champion_key: str, live_position: str) -> None:
        """백그라운드 스레드 본체: 로더를 부르고 결과(없으면 실패 표시·시각)를 저장한다. 예외는 삼킨다."""
        build = None
        try:
            build = self.loader(champion_key, live_position, self.sd, client=self.client, cache_root=self.cache_root)
        except Exception as e:  # noqa: BLE001 — 로더 대역이 던져도 실패로만 처리
            log.warning("통계 추천 로드 실패(%s): %s: %s", champion_key, type(e).__name__, e)
        with self._lock:
            self._loading = False
            if build is not None:
                self._build = build
                self._failed = False
                self.status = (f"{champion_key}: OP.GG {build.version} {build.position}, 표본 {build.sample:,}판"
                               + (f" {STALE_NOTE}" if build.stale else ""))
            else:
                self._failed = True
                self._failed_at = self.clock()
                left = RETRY_MAX - self._retries
                self.status = (f"{champion_key}: {NO_DATA_REASON}"
                               + (f" — {RETRY_DELAY_S:.0f}초 뒤 다시 받음(남은 {left}번)" if left > 0 else ""))
        self._done.set()

    def wait(self, timeout: float | None = None) -> bool:
        """로드가 끝날 때까지 기다린다(테스트·진단용, 게임 루프에서는 부르지 않는다). 끝났으면 True."""
        return self._done.wait(timeout)

    def recommendations(self, owned_ids: Sequence[int], gold: float) -> list[Recommendation]:
        """지금 보유 아이템·골드로 고른 통계 추천(최대 한 줄). 블로킹 없음.

        로드 전(또는 협곡이 아님) = [], 로드 실패(다시 받는 중 포함) = [미지원] 한 줄 `NO_DATA_REASON`,
        순서를 다 가졌으면 [미지원] 한 줄 `BUILD_DONE_REASON`(빈 목록이면 화면이 "추천 대기 중"이 된다).
        """
        with self._lock:
            build, failed = self._build, self._failed
        if build is None:
            return [no_data_recommendation()] if failed else []
        try:
            rec = recommend_from_build(build, owned_ids, gold, self.sd)
        except Exception as e:  # noqa: BLE001 — 조회는 게임 루프·오버레이에서 불린다
            log.warning("통계 추천 계산 실패: %s: %s", type(e).__name__, e)
            return []
        return [rec] if rec is not None else [no_data_recommendation(BUILD_DONE_REASON)]

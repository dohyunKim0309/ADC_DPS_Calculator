"""coach.reco.stats_fallback — 엔진 미지원 챔피언의 OP.GG 통계 추천(스펙 2026-12-15 §3).

빌드는 OP.GG 픽스처(`fixtures/opgg/jhin_adc_ko.json`, 진 adc)의 통계를 champion_key="MissFortune" 으로 바꿔 쓴다.
픽스처 값: core (6697 오만, 3046 유령 무희, 3031 무한의 대검), boots (3009 신속의 장화,),
later ((3036, 3094, 3031), (3094, 3026, 3036), (3026, 3072, 3095)), 표본 180746, 승률 0.5, 버전 "16.24".
조합식(16.24.1): 오만 6697 = 750 + 톱날 단검 3134(1000 = 300 + 롱소드 1036 ×2)
+ 콜필드의 전투 망치 3133(1050 = 100 + 1036 + 빛나는 티끌 2022(250) + 1036).
"""
import dataclasses
import json
import math
import threading
import time
from pathlib import Path

import pytest

from coach.data.static import StaticData
from coach.reco.opgg import build_stats_from_analysis, parse_compact
from coach.reco.stats_fallback import (BUILD_DONE_REASON, NO_DATA_REASON, RETRY_DELAY_S, RETRY_MAX, StatsReco,
                                       is_sr_mode, recommend_from_build)
from coach.reco.types import TAG_STATS, TAG_UNSUPPORTED

FIX = Path(__file__).parent / "fixtures" / "opgg" / "jhin_adc_ko.json"


@pytest.fixture(scope="module")
def sd():
    """커밋된 스냅샷(오프라인)."""
    return StaticData.load(allow_fetch=False)


@pytest.fixture(scope="module")
def build(sd):
    """픽스처의 진 adc 통계를 미스 포츈 것으로 바꿔 쓴다."""
    text = json.loads(FIX.read_text(encoding="utf-8"))["result"]["content"][0]["text"]
    b = build_stats_from_analysis(parse_compact(text), "Jhin", "adc", sd, fetched_at=0.0)
    return dataclasses.replace(b, champion_key="MissFortune")


def test_fixture_build_values(build):
    """테스트가 기대는 픽스처 값(과제 5 보고서와 같음)."""
    assert build.core == (6697, 3046, 3031) and build.boots[0] == 3009
    assert build.later == ((3036, 3094, 3031), (3094, 3026, 3036), (3026, 3072, 3095))


# ── 지금 살 것 ────────────────────────────────────────────────────────────
def test_buy_most_expensive_affordable_component(build, sd):
    """보유 없음·골드 900 → 오만의 하위템 중 살 수 있는 가장 비싼 것 = 롱소드 350."""
    r = recommend_from_build(build, [], 900, sd)
    assert r.target_item_id == 6697
    assert r.buy_now_ids == (1036,) and r.buy_now_cost == 350
    assert r.gold_after == 550


def test_buy_component_1000(build, sd):
    """골드 1000 → 톱날 단검(1000)."""
    r = recommend_from_build(build, [], 1000, sd)
    assert r.buy_now_ids == (3134,) and r.buy_now_cost == 1000


def test_buy_next_component_with_partial(build, sd):
    """톱날 단검 보유·골드 1100 → 콜필드의 전투 망치(1050). 이미 가진 단검을 또 권하지 않는다."""
    r = recommend_from_build(build, [3134], 1100, sd)
    assert r.target_item_id == 6697
    assert r.buy_now_ids == (3133,) and r.buy_now_cost == 1050


def test_owned_component_never_recommended_again(build, sd):
    """톱날 단검 보유·골드 1000 → 단검(1000)이 아니라 비어 있는 망치 쪽 하위템(롱소드 350)."""
    r = recommend_from_build(build, [3134], 1000, sd)
    assert r.buy_now_ids == (1036,) and r.buy_now_cost == 350


def test_owned_long_sword_discounts_component(build, sd):
    """단검 + 롱소드 보유·골드 800 → 망치를 700(롱소드 반영)에."""
    r = recommend_from_build(build, [3134, 1036], 800, sd)
    assert r.buy_now_ids == (3133,) and r.buy_now_cost == 700


def test_buy_target_when_affordable(build, sd):
    """단검 보유·골드 1800 → 오만 자체(남은 지불액 1800)."""
    r = recommend_from_build(build, [3134], 1800, sd)
    assert r.buy_now_ids == (6697,) and r.buy_now_cost == 1800 and r.gold_after == 0


def test_save_when_nothing_affordable(build, sd):
    """골드 200 → 살 수 있는 노드가 없다 → 저축(빈 튜플, 0)."""
    r = recommend_from_build(build, [], 200, sd)
    assert r.target_item_id == 6697
    assert r.buy_now_ids == () and r.buy_now_cost == 0 and r.gold_after == 200


# ── 순서(코어1 → 신발 → 코어2·3 → 4~6번째) ─────────────────────────────────
def test_boots_after_first_core(build, sd):
    """오만 보유 → 다음 목표는 통계 1순위 신발(신속의 장화)."""
    r = recommend_from_build(build, [6697], 2000, sd)
    assert r.target_item_id == 3009
    assert r.buy_now_ids == (3009,) and r.buy_now_cost == 1000


def test_basic_boots_alone_is_not_done(build, sd):
    """장화(1001)만 있으면 신발 미완료 → 신속의 장화를 장화 반영 700 에."""
    r = recommend_from_build(build, [6697, 1001], 2000, sd)
    assert r.target_item_id == 3009 and r.buy_now_cost == 700


@pytest.mark.parametrize("boots", [3006, 3170])   # 다른 2단 신발(광전사), 3단 신발(신속행진 ← 신속의 장화)
def test_other_boots_count_as_done(build, sd, boots):
    """장화로 만든 다른 신발(3단 포함)을 가지면 신발 완료 → 코어2(유령 무희)."""
    r = recommend_from_build(build, [6697, boots], 4000, sd)
    assert r.target_item_id == 3046


def test_later_items_after_core(build, sd):
    """코어·신발 다 보유 → 4번째 순번의 첫 미보유 후보 = 도미닉 경의 인사(3036)."""
    r = recommend_from_build(build, [6697, 3009, 3046, 3031], 0, sd)
    assert r.target_item_id == 3036
    assert r.buy_now_ids == ()


def test_later_skips_owned_and_already_chosen(build, sd):
    """4번째 후보 3036 을 이미 가짐 → 그 순번의 다음 후보(고속 연사포 3094). 코어(3031)는 다시 고르지 않는다."""
    r = recommend_from_build(build, [6697, 3009, 3046, 3031, 3036], 0, sd)
    assert r.target_item_id == 3094


def test_all_done_returns_none(build, sd):
    """순서의 모든 항목을 가졌으면 None."""
    b = dataclasses.replace(build, later=())
    assert recommend_from_build(b, [6697, 3009, 3046, 3031], 5000, sd) is None


def test_stats_rec_fields(build, sd):
    """태그 [통계], 근거에 OP.GG·포지션·표본·승률, mDPG·score 는 NaN, DPS 0."""
    r = recommend_from_build(build, [], 900, sd)
    assert r.tags == ("[통계]",) == (TAG_STATS,)
    assert r.reason == "미스 포츈: 엔진 미지원 — 통계 추천(OP.GG 16.24, adc, 표본 180,746판, 승률 50%)"   # 챔피언 이름 포함
    assert math.isnan(r.mdpg_now) and math.isnan(r.score)
    assert r.dps_now == 0 and r.dps_after == 0
    assert r.target_name == sd.item(6697).name and r.buy_now_names == (sd.item(1036).name,)
    assert r.stale is False
    stale = recommend_from_build(dataclasses.replace(build, stale=True), [], 900, sd)
    assert stale.reason.endswith("(지난 패치 자료)") and "OP.GG" in stale.reason
    assert stale.stale is True                                          # 오버레이 buy.stale 로 간다


# ── 모드 ──────────────────────────────────────────────────────────────────
def test_is_sr_mode():
    """소환사의 협곡(맵 11)의 일반·신속·연습만."""
    assert is_sr_mode("CLASSIC", 11) and is_sr_mode("PRACTICETOOL", 11) and is_sr_mode("SWIFTPLAY", 11)
    assert not is_sr_mode("ARAM", 12)
    assert not is_sr_mode("URF", 11)
    assert not is_sr_mode("CLASSIC", None) and not is_sr_mode("", 11)


# ── StatsReco(백그라운드 로드) ──────────────────────────────────────────────
class FakeLoader:
    """load_build 대역. 받은 인자를 기록하고 정해진 빌드를 돌려준다(gate 가 있으면 열릴 때까지 기다린다)."""

    def __init__(self, result=None, gate: threading.Event | None = None, error: Exception | None = None):
        self.result = result
        self.gate = gate
        self.error = error
        self.calls = []

    def __call__(self, champion_key, live_position, sd, *, client=None, cache_root=None):
        self.calls.append({"champion_key": champion_key, "live_position": live_position, "client": client,
                           "cache_root": cache_root})
        if self.gate is not None:
            self.gate.wait(3.0)
        if self.error is not None:
            raise self.error
        return self.result


def test_practice_tool_starts_loading(build, sd, tmp_path):
    """연습 모드(포지션 빈 값) → 로더가 live_position="" 로 한 번 불린다(최다 포지션은 로더가 고른다).

    두 번째 ensure 는 다시 부르지 않는다. 칼바람(맵 12)은 로더를 부르지 않는다.
    """
    client = object()
    fake = FakeLoader(build)
    sr = StatsReco(sd, client=client, cache_root=tmp_path, loader=fake)
    assert sr.ensure("MissFortune", "", "PRACTICETOOL", 11) is True
    assert sr.wait(2.0)
    assert sr.ensure("MissFortune", "", "PRACTICETOOL", 11) is False
    assert fake.calls == [{"champion_key": "MissFortune", "live_position": "", "client": client,
                           "cache_root": tmp_path}]
    recs = sr.recommendations([], 900)
    assert len(recs) == 1 and recs[0].tags == (TAG_STATS,) and recs[0].buy_now_ids == (1036,)
    assert "OP.GG" in sr.status and "MissFortune" in sr.status      # 어느 챔피언 자료인지 상태에 남긴다

    aram = FakeLoader(build)
    sr2 = StatsReco(sd, loader=aram)
    assert sr2.ensure("MissFortune", "", "ARAM", 12) is False
    time.sleep(0.05)
    assert aram.calls == [] and sr2.recommendations([], 900) == []
    assert sr2.status


def test_stats_reco_never_blocks(build, sd):
    """3초 걸리는 로더 → ensure·recommendations 가 0.1초 안에 돌아오고 로드 전에는 []."""
    gate = threading.Event()
    slow = FakeLoader(build, gate=gate)
    sr = StatsReco(sd, loader=slow)
    try:
        t0 = time.perf_counter()
        sr.ensure("MissFortune", "BOTTOM", "CLASSIC", 11)
        recs = sr.recommendations([], 900)
        assert time.perf_counter() - t0 < 0.1
        assert recs == []
    finally:
        gate.set()
    assert sr.wait(2.0)
    assert sr.recommendations([], 900)[0].tags == (TAG_STATS,)


@pytest.mark.parametrize("fake", [FakeLoader(None), FakeLoader(error=RuntimeError("boom"))])
def test_stats_reco_failure_says_no_data(sd, fake):
    """로드 실패(None·예외) → [미지원] 한 줄 "이 챔피언은 추천 데이터가 없어요"(NaN 표기는 기존 [미지원] 과 같다)."""
    sr = StatsReco(sd, loader=fake)
    sr.ensure("MissFortune", "BOTTOM", "CLASSIC", 11)
    assert sr.wait(2.0)
    recs = sr.recommendations([], 900)
    assert len(recs) == 1
    assert recs[0].tags == (TAG_UNSUPPORTED,) and recs[0].reason == NO_DATA_REASON == "이 챔피언은 추천 데이터가 없어요"
    assert recs[0].buy_now_ids == ()


def test_stats_reco_build_complete_says_so(build, sd):
    """순서를 다 가졌으면 빈 목록 대신 [미지원] 한 줄 "통계 빌드를 다 갖췄어요"(오버레이·즉답이 "대기 중"이 되지 않게)."""
    sr = StatsReco(sd, loader=FakeLoader(dataclasses.replace(build, later=())))
    sr.ensure("MissFortune", "BOTTOM", "CLASSIC", 11)
    assert sr.wait(2.0)
    recs = sr.recommendations([6697, 3009, 3046, 3031], 5000)
    assert len(recs) == 1 and recs[0].tags == (TAG_UNSUPPORTED,)
    assert recs[0].reason == BUILD_DONE_REASON == "통계 빌드를 다 갖췄어요" and recs[0].buy_now_ids == ()


class SeqLoader(FakeLoader):
    """차례로 결과를 돌려주는 로더 대역(None·예외 = 실패). 다 쓰면 마지막 것을 되풀이."""

    def __init__(self, results):
        super().__init__()
        self.results = list(results)

    def __call__(self, champion_key, live_position, sd, *, client=None, cache_root=None):
        self.calls.append({"champion_key": champion_key, "live_position": live_position})
        r = self.results[min(len(self.calls), len(self.results)) - 1]
        if isinstance(r, Exception):
            raise r
        return r


class FakeClock:
    """주입 시계(잠들지 않는다)."""

    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_stats_reco_retries_after_failure(build, sd):
    """한 번 실패(타임아웃·5xx·늦은 와이파이) → 60초 뒤 다시 받는다. 그 전에는 다시 부르지 않는다."""
    clock = FakeClock()
    loader = SeqLoader([TimeoutError("8s"), build])
    sr = StatsReco(sd, loader=loader, clock=clock)
    assert sr.ensure("MissFortune", "BOTTOM", "CLASSIC", 11) is True
    assert sr.wait(2.0)
    assert sr.recommendations([], 900)[0].reason == NO_DATA_REASON
    assert "MissFortune" in sr.status
    clock.t += RETRY_DELAY_S - 1
    assert sr.retry_if_due() is False and len(loader.calls) == 1
    assert sr.ensure("MissFortune", "BOTTOM", "CLASSIC", 11) is False     # 다시 ensure 해도 간격 전이면 안 부른다
    clock.t += 2
    assert sr.retry_if_due() is True
    assert sr.wait(2.0)
    assert [c["champion_key"] for c in loader.calls] == ["MissFortune", "MissFortune"]
    recs = sr.recommendations([], 900)
    assert recs[0].tags == (TAG_STATS,) and recs[0].buy_now_ids == (1036,)
    clock.t += 10 * RETRY_DELAY_S
    assert sr.retry_if_due() is False                                     # 받았으면 더 부르지 않는다


def test_stats_reco_retry_gives_up(sd):
    """계속 실패하면 60초 간격으로 RETRY_MAX(3)번까지만 다시 받고 그 뒤에는 "데이터가 없어요" 로 둔다."""
    clock = FakeClock()
    loader = SeqLoader([None])
    sr = StatsReco(sd, loader=loader, clock=clock)
    sr.ensure("MissFortune", "BOTTOM", "CLASSIC", 11)
    assert sr.wait(2.0)
    for _ in range(RETRY_MAX):
        clock.t += RETRY_DELAY_S
        assert sr.retry_if_due() is True
        assert sr.wait(2.0)
    clock.t += RETRY_DELAY_S
    assert sr.retry_if_due() is False
    assert len(loader.calls) == 1 + RETRY_MAX == 4
    assert sr.recommendations([], 900)[0].reason == NO_DATA_REASON


def test_stats_reco_retry_before_ensure_does_nothing(sd):
    """ensure 전(또는 협곡이 아님)에는 retry_if_due 가 아무것도 하지 않는다."""
    loader = SeqLoader([None])
    sr = StatsReco(sd, loader=loader, clock=FakeClock())
    assert sr.retry_if_due() is False
    assert sr.ensure("MissFortune", "", "ARAM", 12) is False
    assert sr.retry_if_due() is False and loader.calls == []

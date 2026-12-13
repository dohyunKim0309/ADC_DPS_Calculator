"""coach.live.timers — 웨이브/대포/오브젝트 타이머 테스트(2026 규칙: 첫 웨이브 0:30, 14:00 25초, 30:00 20초)."""
import json
from pathlib import Path

import pytest

from coach.config import load_timings
from coach.live.state import parse_allgamedata
from coach.live.timers import TIMER_VARIABLES, GameTimers, WaveSchedule, fmt_mmss

FIX = Path(__file__).parent / "fixtures" / "live"
RESEARCH = Path(__file__).parent / "fixtures" / "research_assets"


def state(name, base=FIX):
    """픽스처 → GameState."""
    return parse_allgamedata(json.loads((base / name).read_text(encoding="utf-8")))


@pytest.fixture
def ws():
    """timings.yaml 기본 스케줄(앵커 없음: 첫 웨이브 30초)."""
    return WaveSchedule.from_timings(load_timings())


def test_wave_spawn_basics(ws):
    """스폰 시각과 다음 웨이브 번호."""
    assert ws.spawn_time(1) == 30 and ws.spawn_time(3) == 90
    assert ws.next_wave_number(0) == 1
    assert ws.next_wave_number(30.0) == 2       # 정확히 스폰 시각이면 그 웨이브는 이미 나옴
    assert ws.next_wave_number(29.9) == 1
    assert ws.next_wave_in(100.0) == pytest.approx(20.0)


def test_interval_brackets(ws):
    """14:00(840) 부터 25초, 30:00(1800) 부터 20초 간격."""
    assert ws.spawn_time(28) == 840.0
    assert ws.spawn_time(29) - ws.spawn_time(28) == 25.0
    assert ws.spawn_time(27) - ws.spawn_time(26) == 30.0
    assert ws.spawn_time(66) == 1790.0 and ws.spawn_time(67) == 1815.0 and ws.spawn_time(68) == 1835.0
    assert ws.next_wave_in(850.0) == pytest.approx(15.0)
    fixed = WaveSchedule(65.0, 30.0)               # 고정 간격 모드(구 규칙 재현)
    assert fixed.spawn_time(3) == 125.0 and fixed.next_wave_in(210.5) == pytest.approx(4.5)


def test_cannon_first_bracket(ws):
    """15:00 전: 3웨이브마다(3, 6, 9 …)."""
    assert [k for k in range(1, 13) if ws.is_cannon(k)] == [3, 6, 9, 12]
    assert ws.next_cannon_wave(95.0) == (6, 180.0)
    assert ws.waves_until_cannon(95.0) == 2      # 4, 5 다음 6


def test_cannon_across_brackets(ws):
    """경계: 30번(890, <900) 3주기 대포, 31번(915) 2주기 홀수 일반, 32번 대포; 25:00 이후 매 웨이브."""
    assert not ws.is_cannon(28) and not ws.is_cannon(29) and ws.is_cannon(30)
    assert [ws.is_cannon(k) for k in (31, 32, 33, 34)] == [False, True, False, True]
    assert ws.waves_until_cannon(860.0) == 1     # 다음 29(865) 일반 → 30 대포
    assert ws.spawn_time(55) == 1515.0 and ws.is_cannon(55) and ws.is_cannon(57)
    assert ws.waves_until_cannon(1495.0) == 0


def test_lane_arrival(ws):
    """라인 도착 = 스폰 + 오프셋(사이드 32, 미드 22); 직전 도착 경과."""
    assert ws.next_arrival(100.0, "bot") == (3, 122.0)
    assert ws.last_arrival_ago(100.0, "bot") == pytest.approx(8.0)
    assert ws.last_arrival_ago(50.0, "bot") is None
    assert ws.next_cannon_arrival(100.0, "bot") == (3, 122.0)
    assert ws.next_arrival(100.0, "mid") == (3, 112.0)


def test_anchor_on_minions_spawning_event():
    """MinionsSpawning 이벤트 시각으로 첫 웨이브 앵커링."""
    st = parse_allgamedata({"gameData": {"gameTime": 80.0},
                            "events": {"Events": [{"EventID": 1, "EventName": "MinionsSpawning", "EventTime": 65.0}]}})
    assert GameTimers().wave_schedule(st).first == 65.0


def test_early_variables():
    """3:30 스냅샷(앵커 30.02)."""
    v = GameTimers().variables(state("allgamedata_early_0330.json"))
    assert set(TIMER_VARIABLES) == set(v)
    assert v["next_wave_in"] == pytest.approx(240.02 - 210.5)
    assert v["cannon_wave_next"] is False and v["waves_until_cannon"] == 1
    assert v["next_cannon_wave_in"] == pytest.approx(270.02 - 210.5)
    assert v["dragon_spawn_in"] == pytest.approx(300 - 210.5) and not v["dragon_alive"]
    assert v["dragon_epoch"] == 0 and v["baron_spawn_in"] == pytest.approx(1200 - 210.5)
    assert v["grubs_remaining"] == 3 and v["grubs_spawn_in"] == pytest.approx(480 - 210.5)
    assert v["herald_spawn_in"] == pytest.approx(900 - 210.5)
    assert v["atakhan_spawn_in"] is None and v["atakhan_alive"] is False   # 26.1 제거


def test_mid_dragon_respawn_and_grubs_cleared():
    """14:00: 마지막 용 720.4 → 5분 뒤 재스폰, 유충 3마리 처치 → None."""
    v = GameTimers().variables(state("allgamedata_mid_1400.json"))
    assert v["dragon_spawn_in"] == pytest.approx(720.4 + 300 - 840.2)
    assert v["dragons_ally"] == 1 and v["dragons_enemy"] == 1 and v["dragon_epoch"] == 2
    assert v["grubs_spawn_in"] is None and v["grubs_remaining"] == 0
    assert v["soul_team"] is None and not v["dragon_is_elder"]
    assert v["herald_spawn_in"] == pytest.approx(900 - 840.2)


def test_spectator_soul_elder_and_baron():
    """적 4용 영혼 → 6분 뒤 장로, 바론 처치 후 6분, 전령 처치 → None."""
    v = GameTimers().variables(state("allgamedata_spectator_2800.json"))
    assert v["soul_team"] == "enemy" and v["dragon_is_elder"]
    assert v["dragon_spawn_in"] == pytest.approx(1625 + 360 - 1680)
    assert v["baron_spawn_in"] == pytest.approx(1520 + 360 - 1680) and v["baron_epoch"] == 1
    assert v["herald_spawn_in"] is None


def test_atakhan_can_be_reenabled():
    """설정으로 아타칸 되살리기."""
    t = load_timings()
    t["objectives"]["atakhan"]["enabled"] = True
    v = GameTimers(t).variables(state("allgamedata_early_0330.json"))
    assert v["atakhan_spawn_in"] == pytest.approx(1200 - 210.5)


def test_research_sample_real_events():
    """실제(익명화) 2024 랭크 샘플: MinionsSpawning 65.06 앵커, 용 처치 이벤트로 재스폰 계산."""
    raw = json.loads((RESEARCH / "allgamedata_example.json").read_text(encoding="utf-8"))
    st = parse_allgamedata(raw)
    gt = GameTimers()
    assert gt.wave_schedule(st).first == pytest.approx(65.0576, abs=1e-3)
    kills = st.events_named("DragonKill")
    v = gt.variables(st)
    assert v["dragon_epoch"] == len(kills)
    if v["soul_team"] is None:
        assert v["dragon_spawn_in"] == pytest.approx(max(0.0, kills[-1].time + 300 - st.game_time))
    assert v["grubs_remaining"] == 0             # 이 샘플은 구 규칙(6마리) — 전부 처치


def test_timings_metadata_and_summary():
    """timings.yaml 은 patch_verified 필드를 가진다."""
    t = load_timings()
    assert "patch_verified" in t
    s = GameTimers(t).summary(state("allgamedata_early_0330.json"))
    assert s["dragon_spawn_in"]["mmss"] == "1:30"
    assert fmt_mmss(None) is None and fmt_mmss(65) == "1:05"

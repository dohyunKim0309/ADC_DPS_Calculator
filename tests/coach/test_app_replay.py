"""앱 리플레이 스모크 — 짧은 녹화를 끝까지 돌린다(네트워크·게임·TTS 없이).

픽스처 ``fixtures/app/mini_replay.jsonl.gz``: research_assets/allgamedata_example.json 을 바탕으로 만든 7개 스냅샷
(게임 9:00~10:00, 10초 간격). 나 = ORDER 원딜(징크스로 치환), 9:15 무렵 체력 급감 → 9:18 사망 → 9:50 부활.
"""
from pathlib import Path

import pytest

from coach.agent.coach_agent import FakeClient, FakeResponse
from coach.app import AppOptions, CoachApp, FightDetector, main

FIX = Path(__file__).parent / "fixtures" / "app" / "mini_replay.jsonl.gz"


def _opts(lines, **kw):
    base = dict(mode="replay", replay_path=str(FIX), speed=0.0, text_only=True, no_input=True,
                no_vision=True, threaded_speech=False, print_fn=lines.append)
    base.update(kw)
    return AppOptions(**base)


def test_replay_smoke_no_llm():
    lines = []
    app = CoachApp(_opts(lines, no_llm=True))
    status = app.build()
    assert status[0] == "코치 자기 점검:"
    joined = "\n".join(status)
    assert "LLM 코치: --no-llm" in joined and "상태 소스" in joined
    n = app.run()
    app.shutdown()
    assert n == 7
    assert app.hub.state.game_time == 600.0
    assert not any("error" in l.lower() for l in lines), lines


def test_replay_with_fake_agent_death_briefing():
    lines = []
    client = FakeClient([FakeResponse(text="부활하면 바텀 웨이브부터 받으세요. 구매는 BF 대검이 좋아요.")] * 3)
    app = CoachApp(_opts(lines, agent_client=client))
    app.build()
    assert app.agent is not None and app.agent.enabled
    app.run()
    app.shutdown(drain_s=3.0)
    assert len(client.calls) >= 1
    reqs = [c["messages"][-1]["content"] for c in client.calls]
    death = [r for r in reqs if "[부활 대기]" in r[1]["text"]]
    assert death and '"dead"' in death[0][0]["text"]
    assert any("부활하면 바텀 웨이브부터 받으세요." in l for l in lines), lines


def test_fight_detector_on_fixture():
    """빠른 체력 하락은 교전, 죽어 있는 동안은 교전이 아니다(부활 대기 = 상점·브리핑 시간).

    픽스처 스냅샷은 10초 간격이라(체력 하락 창 3초보다 넓음) 0.5초 간격 폴링을 흉내 낸 사본을 만든다.
    """
    import copy
    from coach.live.client import ReplaySource
    from coach.live.state import parse_allgamedata
    snaps = [s.data for s in ReplaySource(str(FIX), speed=0)]
    base = snaps[0]
    fd = FightDetector()

    def at(t, hp_frac, dead=False):
        d = copy.deepcopy(base)
        cs = d["activePlayer"]["championStats"]
        cs["currentHealth"] = cs["maxHealth"] * hp_frac
        d["gameData"]["gameTime"] = t
        if dead:
            for p in d["allPlayers"]:
                if p.get("riotId") == d["activePlayer"].get("riotId"):
                    p["isDead"] = True
        return parse_allgamedata(d)

    t0 = base["gameData"]["gameTime"]
    assert fd.update(at(t0, 1.0)) is False
    assert fd.update(at(t0 + 0.5, 0.8)) is True          # 0.5초에 20% 하락
    assert fd.update(at(t0 + 1.0, 0.0, dead=True)) is False  # 사망 → 교전 아님


def test_main_cli_replay(capsys):
    rc = main(["--replay", str(FIX), "--speed", "0", "--no-llm", "--text-only", "--no-input", "--no-vision"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "코치 자기 점검" in out and "종료(상태 7개 처리" in out


def test_voice_answers_get_priority_1_and_speech_wait_log_goes_to_session_log():
    """음성 질문의 답은 priority 1(규칙 알림·콘솔 답·자동 브리핑보다 먼저). LLM 은 여전히 0 을 못 낸다.
    발화 큐의 기다림 진단은 세션 로그에 ``[speech]`` 로 남는다."""
    from coach.agent.coach_agent import Trigger
    lines = []
    client = FakeClient([FakeResponse(text="네.")])
    app = CoachApp(_opts(lines, agent_client=client))
    app.build()
    app.run()
    app._agent_say("음성 답이에요.", Trigger("voice", "여보세요?"))
    app._agent_say("콘솔 답이에요.", Trigger("user", "라인전?"))
    app._agent_say("브리핑이에요.", Trigger("death", "[부활 대기] x"))
    pri = {a.text: a.priority for a in app.speech.spoken}
    assert pri["음성 답이에요."] == 1 and pri["콘솔 답이에요."] == 2 and pri["브리핑이에요."] == 3
    app.speech.log("테스트 진단")
    assert any(l == "[speech] 테스트 진단" for l in lines)
    app.shutdown()


def test_voice_answer_spoken_in_fight_auto_briefing_held():
    from coach.agent.coach_agent import Trigger
    lines = []
    app = CoachApp(_opts(lines, agent_client=FakeClient([FakeResponse(text="네.")])))
    app.build()
    app.run()
    app.speech.set_in_fight(True)
    app._agent_say("교전 중 음성 답.", Trigger("voice", "여보세요?"))
    app._agent_say("교전 중 브리핑.", Trigger("death", "[부활 대기] x"))
    said = [a.text for a in app.speech.spoken]
    assert "교전 중 음성 답." in said and "교전 중 브리핑." not in said
    app.shutdown()


LIVE_MID = Path(__file__).parent / "fixtures" / "live" / "allgamedata_mid_1400.json"


class FakeStatsReco:
    """StatsReco 대역: ensure 인자와 recommendations 요청을 기록하고 [통계] 한 줄을 돌려준다(네트워크 없음)."""

    status = "가짜 통계"

    def __init__(self):
        self.ensured = []
        self.asked = []

    def ensure(self, champion_key, live_position, game_mode, map_number):
        self.ensured.append((champion_key, live_position, game_mode, map_number))
        return True

    def recommendations(self, owned_ids, gold):
        from tests.coach.test_agent_summary import stats_reco
        self.asked.append((tuple(owned_ids), gold))
        return [stats_reco()]


def _mid_state_as(champion_name, raw_key, game_mode="CLASSIC", map_number=11):
    """mid_1400 픽스처의 '나'(카이사)를 다른 챔피언으로 바꾼 GameState."""
    import json
    from coach.live.state import parse_allgamedata
    raw = json.loads(LIVE_MID.read_text(encoding="utf-8"))
    raw["gameData"].update(gameMode=game_mode, mapNumber=map_number)
    me = next(p for p in raw["allPlayers"] if p["riotId"] == raw["activePlayer"]["riotId"])
    me["championName"], me["rawChampionName"] = champion_name, f"game_character_displayname_{raw_key}"
    return parse_allgamedata(raw)


def test_unsupported_champion_switches_to_stats():
    """엔진 미지원 챔피언(미스 포츈) → 엔진 추천을 끄고 통계 추천으로. 허브(오버레이·요약·즉답)와 규칙 변수가
    같은 추천 접근자를 거치고, 자기 점검에 "통계 추천(OP.GG)" 줄이 생긴다."""
    lines = []
    fake = FakeStatsReco()
    app = CoachApp(_opts(lines, no_llm=True, stats_reco=fake))
    app.build()
    st = _mid_state_as("미스 포츈", "MissFortune")
    app.on_state(st)
    app.on_state(st)                                                     # 두 번째 상태에도 ensure 는 한 번
    assert fake.ensured == [("MissFortune", "BOTTOM", "CLASSIC", 11)]
    recs = app.hub.recos()
    assert recs and recs[0].tags == ("[통계]",)
    assert app.recommendations()[0].tags == ("[통계]",)
    assert fake.asked[-1] == ((6672, 3006, 1055, 3340), st.me.current_gold)   # 지금 보유 아이템·골드로 고른다
    assert app._rule_extra(st, None)["reco_target_name"] == "오만"         # 규칙 변수도 같은 접근자
    assert any("통계 추천(OP.GG)" in f.detail for f in app.features)
    assert "미스 포츈: 엔진 미지원 — 통계 추천(OP.GG)" in "\n".join(app.status_lines())
    app.shutdown()


def test_unsupported_champion_outside_sr_has_no_stats():
    """칼바람(맵 12)이면 통계 추천을 켜지 않는다(로더를 부르지 않고 추천은 비어 있다)."""
    lines = []
    fake = FakeStatsReco()
    app = CoachApp(_opts(lines, no_llm=True, stats_reco=fake))
    app.build()
    app.on_state(_mid_state_as("미스 포츈", "MissFortune", game_mode="ARAM", map_number=12))
    assert fake.ensured == [] and app.hub.recos() == []
    assert not any("통계 추천(OP.GG)" in f.detail for f in app.features)
    assert any("엔진 미지원" in f.detail for f in app.features)
    app.shutdown()


def test_supported_champion_keeps_engine_reco():
    """엔진이 아는 챔피언(카이사)은 통계로 바꾸지 않는다(사용자 결정 A)."""
    lines = []
    fake = FakeStatsReco()
    app = CoachApp(_opts(lines, no_llm=True, stats_reco=fake))
    app.build()
    app.on_state(_mid_state_as("카이사", "Kaisa"))
    assert fake.ensured == [] and fake.asked == []
    assert any("엔진 지원" in f.detail for f in app.features)
    app.shutdown()


def _stats_build(stale):
    """작은 통계 빌드(코어 오만·유령 무희·무한의 대검, 신발 신속의 장화)."""
    from coach.reco.opgg import BuildStats
    return BuildStats(champion_key="MissFortune", position="adc", version="16.23" if stale else "16.24",
                      core=(6697, 3046, 3031), boots=(3009,), starter=(), later=(), sample=1000, win_rate=0.5,
                      fetched_at=0.0, stale=stale)


@pytest.mark.parametrize("result,source,stale", [(None, "none", False), ("stale", "stats", True),
                                                  ("fresh", "stats", False)])
def test_stats_outcome_reaches_overlay(result, source, stale):
    """실제 StatsReco(로더만 대역) → 앱 접근자 → 오버레이 buy. 데이터 없음은 source "none" + 이유 문장(즉답도 같은 문장),
    지난 패치 캐시는 stale true."""
    from coach.overlay.state import overlay_state
    from coach.reco.stats_fallback import NO_DATA_REASON, StatsReco

    build = None if result is None else _stats_build(result == "stale")
    lines = []
    app = CoachApp(_opts(lines, no_llm=True))
    app.build()
    sr = StatsReco(app.sd, loader=lambda champion_key, live_position, sd, **kw: build)
    app.opts.stats_reco = sr
    app.on_state(_mid_state_as("미스 포츈", "MissFortune"))
    assert sr.wait(2.0)
    b = overlay_state(app.hub)["buy"]
    assert b["source"] == source and b["stale"] is stale and b["mdpg"] is None
    if source == "none":
        assert b["reason"] == NO_DATA_REASON and b["now"] == []
        assert app.commands.handle("지금 뭐 사?") == [NO_DATA_REASON + "."]
    else:
        assert b["target"]["id"] == 6697 and b["reason"] == ""
    app.shutdown()

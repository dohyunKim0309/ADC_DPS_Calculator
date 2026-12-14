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
    assert fake.ensured == []
    recs = app.hub.recos()                                   # 빈 목록("추천 대기 중") 대신 이유 한 줄(2026-12-15)
    assert [(r.tags, r.reason) for r in recs] == [(("[미지원]",), "이 모드는 통계 추천을 하지 않아요 (ARAM)")]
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


# ── 판이 바뀌면 추천 상태를 처음부터(최종 리뷰 C1·I1·I2, 2026-12-15) ─────────────────────────────
def _later(state, t):
    """같은 앱이 받은 다음 판 상태 — 게임 시간을 t 로 되감는다."""
    import dataclasses
    return dataclasses.replace(state, game_time=t)


@pytest.mark.parametrize("name,key,engine", [("진", "Jhin", True), ("카이사", "Kaisa", True),
                                             ("케이틀린", "Caitlyn", False)])
def test_new_game_resets_stats_mode(name, key, engine):
    """1판 미스 포츈(통계, 연습 모드) → 같은 앱의 2판: 엔진 지원 챔피언이면 엔진 경로로 돌아오고, 엔진 미지원이면
    그 챔피언으로 ensure 를 다시 한다. 자기 점검 '챔피언' 줄도 새 챔피언 하나만 남는다(리뷰 재현 sticky.py)."""
    lines = []
    fake = FakeStatsReco()
    app = CoachApp(_opts(lines, no_llm=True, stats_reco=fake))
    app.build()
    app.on_state(_mid_state_as("미스 포츈", "MissFortune", game_mode="PRACTICETOOL"))
    assert app.recommendations()[0].tags == ("[통계]",)
    submitted = []
    app.reco_worker.submit = lambda inp: submitted.append(inp) or True    # 엔진 워커에 무엇이 가는지만 본다
    asked = len(fake.asked)
    g2 = _later(_mid_state_as(name, key, game_mode="PRACTICETOOL"), 30.0)
    app.on_state(g2)
    app.on_state(g2)
    details = [f.detail for f in app.features if f.name == "챔피언"]
    if engine:
        assert app._stats_mode is False and app._reco_disabled is False
        assert submitted and submitted[-1].champion_key.lower() == key.lower()   # 어댑터 키(KaiSa)
        app.recommendations()
        assert len(fake.asked) == asked                                  # 통계 추천기를 더는 읽지 않는다
        assert fake.ensured == [("MissFortune", "BOTTOM", "PRACTICETOOL", 11)]
        assert details == [f"{name} 엔진 지원"]
    else:
        assert fake.ensured == [("MissFortune", "BOTTOM", "PRACTICETOOL", 11), (key, "BOTTOM", "PRACTICETOOL", 11)]
        assert submitted == []
        assert details == [f"{name}: 엔진 미지원 — 통계 추천(OP.GG)"]
    app.shutdown()


def _champ_build(champion_key):
    """챔피언마다 다른 작은 통계 빌드: 미스 포츈 = 오만부터, 케이틀린 = 무한의 대검부터."""
    from coach.reco.opgg import BuildStats
    core = (6697, 3046, 3031) if champion_key == "MissFortune" else (3031, 3094, 3036)
    return BuildStats(champion_key=champion_key, position="adc", version="16.24", core=core, boots=(3009,),
                      starter=(), later=(), sample=1000, win_rate=0.5, fetched_at=0.0)


def test_new_game_makes_new_stats_reco(monkeypatch):
    """실제 StatsReco(로더만 대역) — 판마다 새 객체: 미스 포츈 → 케이틀린(챔피언이 바뀜)이면 케이틀린 빌드로,
    같은 챔피언이라도 게임 시간이 30초 넘게 되감기면(새 게임) 다시 받는다. 근거 문장에 챔피언 이름이 있다."""
    from coach.reco import stats_fallback as SF
    calls, made = [], []
    real = SF.StatsReco

    def loader(champion_key, live_position, sd, **kw):
        """챔피언별 빌드를 돌려주는 로더 대역."""
        calls.append(champion_key)
        return _champ_build(champion_key)

    def factory(sd, **kw):
        """앱이 만드는 StatsReco 를 기록한다."""
        made.append(real(sd, loader=loader))
        return made[-1]

    monkeypatch.setattr(SF, "StatsReco", factory)
    lines = []
    app = CoachApp(_opts(lines, no_llm=True))
    app.build()
    app.on_state(_mid_state_as("미스 포츈", "MissFortune", game_mode="PRACTICETOOL"))
    assert len(made) == 1 and made[0].wait(2.0)
    assert app.recommendations()[0].target_item_id == 6697
    g2 = _mid_state_as("케이틀린", "Caitlyn", game_mode="PRACTICETOOL")     # 게임 시간은 같고 챔피언만 바뀜
    app.on_state(g2)
    assert len(made) == 2 and made[1].wait(2.0)
    assert calls == ["MissFortune", "Caitlyn"]
    rec = app.recommendations()[0]
    assert rec.target_item_id == 3031 and rec.reason.startswith("케이틀린: ")
    assert "Caitlyn" in made[1].status
    app.on_state(_later(g2, 30.0))                                          # 같은 챔피언, 새 게임
    assert len(made) == 3 and made[2].wait(2.0) and calls == ["MissFortune", "Caitlyn", "Caitlyn"]
    app.on_state(_later(g2, 40.0))                                          # 같은 판이 흘러가면 그대로
    assert len(made) == 3
    app.shutdown()


def _full_build():
    """mid_1400 의 '나'가 이미 다 가진 통계 빌드(크라켄 6672·광전사 3006, 나머지 순번 없음)."""
    from coach.reco.opgg import BuildStats
    return BuildStats(champion_key="MissFortune", position="adc", version="16.24", core=(6672,), boots=(3006,),
                      starter=(), later=(), sample=1000, win_rate=0.5, fetched_at=0.0)


@pytest.mark.parametrize("case", ["mode", "done"])
def test_empty_reco_paths_say_why(case):
    """빈 추천 목록이던 두 길 — (a) 통계 추천을 안 하는 모드(칼바람)의 엔진 미지원 챔피언, (b) 통계 빌드를 다 갖춤 —
    이 [미지원] 한 줄과 이유로 나간다: 오버레이 buy source "none" + 이유, 즉답이 이유를 말하고,
    recommend_items 도구는 "대기 중(pending)"이라고 하지 않는다."""
    import json
    from coach.agent import tools as T
    from coach.overlay.state import overlay_state
    from coach.reco.stats_fallback import BUILD_DONE_REASON, StatsReco

    lines = []
    app = CoachApp(_opts(lines, no_llm=True))
    app.build()
    if case == "mode":
        st = _mid_state_as("미스 포츈", "MissFortune", game_mode="ARAM", map_number=12)
        reason = "이 모드는 통계 추천을 하지 않아요 (ARAM)"
    else:
        app.opts.stats_reco = StatsReco(app.sd, loader=lambda champion_key, live_position, sd, **kw: _full_build())
        st = _mid_state_as("미스 포츈", "MissFortune")
        reason = BUILD_DONE_REASON
    app.on_state(st)
    if case == "done":
        assert app.stats_reco.wait(2.0)
    recs = app.recommendations()
    assert [(r.tags, r.reason) for r in recs] == [(("[미지원]",), reason)]
    b = overlay_state(app.hub)["buy"]
    assert b["source"] == "none" and b["reason"] == reason and b["now"] == []
    assert app.commands.handle("지금 뭐 사?") == [reason + "."]
    out, err = T.dispatch(app.hub, "recommend_items", {"top_n": 3})
    d = json.loads(out)
    assert not err and d["status"] == "ok" and "추천 계산 결과가 아직 없습니다" not in out
    assert d["recommendations"][0]["why"] == reason
    app.shutdown()


def test_stats_start_failure_is_reported():
    """통계 추천을 시작하지 못하면(ensure 예외) 자기 점검 줄이 "통계 추천(OP.GG)" 이라고 하지 않고, 추천은
    빈 목록 대신 이유 한 줄이다."""
    class Boom(FakeStatsReco):
        """ensure 가 던지는 대역."""

        def ensure(self, champion_key, live_position, game_mode, map_number):
            raise RuntimeError("boom")

    lines = []
    app = CoachApp(_opts(lines, no_llm=True, stats_reco=Boom()))
    app.build()
    app.on_state(_mid_state_as("미스 포츈", "MissFortune"))
    details = [f.detail for f in app.features if f.name == "챔피언"]
    assert details == ["미스 포츈: 엔진 미지원 — 통계 추천 시작 실패(RuntimeError)"]
    assert "통계 추천(OP.GG)" not in "\n".join(app.status_lines())
    recs = app.recommendations()
    assert [(r.tags, r.reason) for r in recs] == [(("[미지원]",), "통계 추천을 시작하지 못했어요")]
    app.shutdown()


def test_stats_retry_driven_by_on_state():
    """OP.GG 첫 로드가 실패해도 게임 루프(on_state)가 60초 뒤 다시 받게 한다(주입 시계, 잠들지 않음)."""
    from coach.reco.stats_fallback import NO_DATA_REASON, RETRY_DELAY_S, StatsReco
    clock = [1000.0]
    calls = []

    def loader(champion_key, live_position, sd, **kw):
        """첫 번째는 실패(None), 그다음은 빌드."""
        calls.append(champion_key)
        return None if len(calls) == 1 else _stats_build(False)

    lines = []
    app = CoachApp(_opts(lines, no_llm=True))
    app.build()
    sr = StatsReco(app.sd, loader=loader, clock=lambda: clock[0])
    app.opts.stats_reco = sr
    st = _mid_state_as("미스 포츈", "MissFortune")
    app.on_state(st)
    assert sr.wait(2.0)
    assert app.recommendations()[0].reason == NO_DATA_REASON
    clock[0] += RETRY_DELAY_S - 1
    app.on_state(st)
    assert calls == ["MissFortune"]
    clock[0] += 2
    app.on_state(st)
    assert sr.wait(2.0)
    assert calls == ["MissFortune", "MissFortune"]
    assert app.recommendations()[0].tags == ("[통계]",)
    app.shutdown()

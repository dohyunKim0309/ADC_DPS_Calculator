"""coach.live.state — allgamedata 파서 테스트(픽스처 기반, 게임 불필요)."""
import json
from pathlib import Path

import pytest

from coach.live.state import (Alert, GameState, champion_key_from_raw, parse_allgamedata, team_of_name)

FIX = Path(__file__).parent / "fixtures" / "live"


def load(name):
    """픽스처 JSON 로드."""
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_parse_early_identifies_me_and_teams():
    """나 식별(riotId 매칭), 아군/적 구분, 포지션 조회."""
    st = parse_allgamedata(load("allgamedata_early_0330.json"))
    assert isinstance(st, GameState) and st.schema_version == 1
    assert st.game_time == pytest.approx(210.5)
    assert st.game_mode == "CLASSIC" and st.map_number == 11
    assert st.me is not None and st.me.riot_id == "나원딜#KR1"
    assert st.me.current_gold == pytest.approx(412.0)
    assert st.me.abilities == {"Q": 2, "W": 1, "E": 0, "R": 0}
    assert st.me.current_health == 380.0 and st.me.max_health == 690.0
    assert st.me.hp_pct == pytest.approx(100 * 380 / 690)
    me = st.me_player()
    assert me.champion == "카이사" and me.champion_key == "Kaisa" and me.is_me and me.is_ally
    assert len(st.allies()) == 5 and len(st.enemies()) == 5
    assert st.by_position("enemy", "BOTTOM").champion == "징크스"
    assert st.by_position("ally", "utility").champion == "노틸러스"
    assert st.by_position("CHAOS", "TOP").champion == "다리우스"


def test_summoner_spells_stable_keys_and_names():
    """rawDisplayName → 안정 키, displayName 보존, 강타 변형 접기."""
    st = parse_allgamedata(load("allgamedata_early_0330.json"))
    me = st.me_player()
    assert me.summoner_spells == ("SummonerFlash", "SummonerHeal")
    assert me.summoner_spell_names == ("점멸", "회복")
    jg = st.by_position("ally", "JUNGLE")
    assert jg.summoner_spells == ("SummonerFlash", "SummonerSmite")


def test_spell_key_fallback_from_display_name():
    """rawDisplayName 이 없으면 표시명(한/영)으로 매핑."""
    d = {"gameData": {"gameTime": 10.0}, "allPlayers": [
        {"riotId": "a#1", "team": "ORDER", "summonerSpells": {
            "summonerSpellOne": {"displayName": "Flash"}, "summonerSpellTwo": {"displayName": "순간이동"}}}]}
    p = parse_allgamedata(d).players[0]
    assert p.summoner_spells == ("SummonerFlash", "SummonerTeleport")


def test_events_parsed_sorted():
    """이벤트 파싱 + 추가 키는 data 로."""
    st = parse_allgamedata(load("allgamedata_mid_1400.json"))
    dk = st.events_named("DragonKill")
    assert [e.data["DragonType"] for e in dk] == ["Fire", "Water"]
    assert team_of_name(st, dk[0].data["KillerName"]) == "ORDER"
    assert team_of_name(st, "Minion_T200") is None
    assert [e.time for e in st.events] == sorted(e.time for e in st.events)


def test_spectator_has_no_me():
    """관전/리플레이: activePlayer 없음 → me None, is_ally 는 perspective_team 기준."""
    st = parse_allgamedata(load("allgamedata_spectator_2800.json"))
    assert st.me is None and st.me_player() is None
    assert all(p.is_ally == (p.team == "ORDER") for p in st.players)
    st2 = parse_allgamedata(load("allgamedata_spectator_2800.json"), perspective_team="CHAOS")
    assert all(p.is_ally == (p.team == "CHAOS") for p in st2.players)


def test_minimal_and_garbage_inputs_do_not_raise():
    """필드 누락/이상값에 관대."""
    st = parse_allgamedata(load("allgamedata_minimal.json"))
    assert st.players == () and st.events == () and st.me is None
    st = parse_allgamedata({"activePlayer": {"error": "Spectator mode doesn't currently support this feature"},
                            "allPlayers": [None, {"team": "CHAOS", "level": "x"}], "events": None,
                            "gameData": {"gameTime": "abc"}})
    assert st.me is None and st.game_time == 0.0 and st.players[0].level == 0
    assert parse_allgamedata({}).game_time == 0.0


def test_champion_resolver_injection():
    """StaticData resolver 주입 우선, 실패 시 rawChampionName 대체."""
    d = load("allgamedata_early_0330.json")
    st = parse_allgamedata(d, champion_resolver=lambda n: "KaiSa" if n == "카이사" else None)
    assert st.me_player().champion_key == "KaiSa"
    assert st.by_position("enemy", "BOTTOM").champion_key == "Jinx"

    def boom(_):
        raise RuntimeError("x")
    assert parse_allgamedata(d, champion_resolver=boom).me_player().champion_key == "Kaisa"
    assert champion_key_from_raw("weird") is None


def test_alert_contract():
    """Alert v0.2 필드/기본값, frozen."""
    a = Alert(key="k", text="t", priority=1, created_at=12.0)
    assert a.ttl == 5.0 and a.interruptible and a.dedupe_window == 30.0 and a.source == ""
    with pytest.raises(Exception):
        a.text = "x"


RESEARCH = Path(__file__).parent / "fixtures" / "research_assets"


def test_research_riotid_sample():
    """최신 riotId 형식 실샘플(사용자 정의 게임): 나 식별, 포지션 빈 문자열, 강화 순간이동 아닌 텔 키, 스킨 id."""
    st = parse_allgamedata(json.loads((RESEARCH / "allgamedata_example_riotid_custom.json").read_text("utf-8")))
    mp = st.me_player()
    assert st.me is not None and mp is not None and mp.champion_key == "Gangplank"
    assert mp.summoner_spells == ("SummonerTeleport", "SummonerFlash")
    assert mp.position == "" and mp.skin_id == 14
    assert (8400, "Resolve") in mp.rune_trees


def test_research_ranked_sample_unleashed_tp_and_stolen_string():
    """2024 랭크 실샘플: 강화 순간이동 raw 키 접기, 이벤트 Stolen 은 문자열 그대로 보존."""
    st = parse_allgamedata(json.loads((RESEARCH / "allgamedata_example.json").read_text("utf-8")))
    assert st.players[0].summoner_spells == ("SummonerTeleport", "SummonerFlash")
    assert st.players[0].summoner_spell_names[0] == "Unleashed Teleport"
    hk = st.events_named("HordeKill")
    assert {e.data["Stolen"] for e in hk} <= {"True", "False"}
    # 익명화로 activePlayer(Player1) 가 allPlayers 에 없음 → me 는 있지만 me_player 는 None, 아군=ORDER 가정
    assert st.me is not None and st.me_player() is None
    assert len(st.allies()) == 5


def test_research_spectate_sample():
    """관전 실샘플: activePlayer 가 에러 객체 → me None."""
    st = parse_allgamedata(json.loads((RESEARCH / "allgamedata_spectate_example.json").read_text("utf-8")))
    assert st.me is None and len(st.players) == 10
    assert all(p.summoner_spells[1] for p in st.players)

"""threat.api — 녹화된 allgamedata(14:00) + 커밋된 StaticData 스냅샷으로 오프라인 검증."""
import json
from pathlib import Path

import pytest

from coach.data.static import StaticData
from coach.live.state import parse_allgamedata
from coach.threat import api

FIX = Path(__file__).parent / "fixtures" / "threat"


@pytest.fixture(scope="module")
def sd():
    return StaticData.load("16.24.1", allow_fetch=False)


@pytest.fixture(scope="module")
def state():
    data = json.loads((FIX / "allgamedata_mid_1400.json").read_text(encoding="utf-8"))
    return parse_allgamedata(data)


def test_resolve_enemy_by_position_and_names(state, sd):
    assert api.resolve_enemy(state, "적 원딜", sd).champion_key == "Jinx"
    assert api.resolve_enemy(state, "BOTTOM", sd).champion_key == "Jinx"
    assert api.resolve_enemy(state, "징크스", sd).champion_key == "Jinx"
    assert api.resolve_enemy(state, "jinx", sd).champion_key == "Jinx"
    assert api.resolve_enemy(state, "제드", sd).champion_key == "Zed"
    assert api.resolve_enemy(state, "가렌", sd) is None  # 아군은 대상 아님


def test_me_vs_runs_engine(state, sd):
    res = api.estimate_kill(state, "징크스", "me_vs", sd=sd)
    assert res["status"] == "ok", res
    assert res["champion"] == "Kai'Sa"
    assert set(res["kill_within"]) == {2.0, 4.0}
    low = api.estimate_kill(state, "징크스", "me_vs", sd=sd, target_hp=300)
    assert low["kill_within"][2.0] and low["ttk_s"] < (res["ttk_s"] or 99)


def test_vs_me_uses_my_live_defense(state, sd):
    res = api.estimate_kill(state, "징크스", "vs_me", sd=sd)
    assert res["status"] == "ok"
    assert res["pct_of_my_hp"] == pytest.approx(100 * res["combo_damage"] / state.me.current_health,
                                                abs=0.1)
    assert res["verdict"] in ("위험", "주의", "안전")
    assert "[Experimental]" in res["tags"]


def test_unknown_target_and_direction(state, sd):
    assert api.estimate_kill(state, "티모", sd=sd)["status"] == "error"
    assert api.estimate_kill(state, "징크스", "sideways", sd=sd)["status"] == "error"


def test_threat_summary_skips_dead_and_sorts(state, sd):
    s = api.threat_summary(state, sd)
    dead = {p.champion_key for p in state.enemies() if p.is_dead}
    keys = [r["champion_key"] for r in s["per_enemy"]]
    assert not dead & set(keys)
    pcts = [r["pct_of_my_hp"] for r in s["per_enemy"]]
    assert pcts == sorted(pcts, reverse=True)
    assert s["enemy_combo_pct_max"] == pcts[0]
    rv = api.rule_variables(state, sd)
    assert set(rv) == set(api.RULE_VARIABLES)


def test_threat_fn_contract_for_agent_hub(state, sd):
    jinx = api.resolve_enemy(state, "징크스", sd)
    out = api.threat_fn(state, jinx, sd=sd)
    assert out["status"] == "ok" and "me_vs" in out and "vs_me" in out
    json.dumps(out, ensure_ascii=False, default=str)  # 직렬화 가능


def test_unsupported_my_champion_reports(state, sd):
    from dataclasses import replace
    me_player = state.me_player()
    players = tuple(replace(p, champion_key="Garen", champion="가렌") if p.is_me else p
                    for p in state.players)
    st2 = replace(state, players=players)
    res = api.estimate_kill(st2, "징크스", "me_vs", sd=sd)
    assert res["status"] == "unsupported" and me_player is not None

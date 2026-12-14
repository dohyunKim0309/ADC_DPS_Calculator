"""coach.overlay.state — 오버레이 상태 JSON(공유 계약 v1) 모양·빈 상태·이상한 적 데이터·드래곤 속성·예시 픽스처.

계약 정본: docs/superpowers/plans/2026-12-14-coach-voice-overlay.md "공유 계약". 아래 CONTRACT 는 그 예시를 그대로 옮긴 것.
예시 픽스처(tests/coach/fixtures/overlay/state_example.json)는 ``write_example()`` 로 다시 만든다:
    .venv/bin/python -c "from tests.coach.test_overlay_state import write_example; write_example()"
"""
import json
from pathlib import Path

import pytest

from coach.agent.tools import CoachHub
from coach.live.spells import SummonerSpellTracker
from coach.live.state import Alert, parse_allgamedata
from coach.live.timers import GameTimers
from coach.overlay.state import overlay_state
from coach.reco.types import Recommendation

FIX = Path(__file__).parent / "fixtures"
EXAMPLE = FIX / "overlay" / "state_example.json"

CONTRACT = json.loads("""
{
  "v": 1,
  "mode": "live",
  "game_time": 872.5,
  "icon_base": "file:///Users/<u>/.lolcoach/icons/16.24.1/",
  "buy": {"target": {"id": 6672, "name": "크라켄 학살자"},
          "now": [{"id": 1043}, {"id": 1042}], "cost": 950, "gold": 1240,
          "affordable": true, "to_complete": 1760, "mdpg": 78.2, "source": "engine", "stale": false, "reason": ""},
  "timers": [{"key": "cannon", "label": "대포 웨이브", "seconds": 42.0},
             {"key": "dragon", "label": "드래곤 · 화염", "seconds": 95.0},
             {"key": "grubs",  "label": "공허 유충", "seconds": null},
             {"key": "baron",  "label": "내셔 남작", "seconds": 328.0}],
  "alert": {"text": "대포 웨이브 20초 전", "at": 860.0},
  "enemies": [{"id": "riot#id", "champion": "Caitlyn", "name": "케이틀린", "position": "원딜",
               "spells": [{"key": "SummonerFlash", "phase": "cooldown", "remaining": 128.0, "total": 254.2},
                          {"key": "SummonerHeal",  "phase": "ready",    "remaining": 0.0,   "total": 0.0}]}]
}
""")
TIMER_KEYS = {"cannon", "dragon", "grubs", "herald", "baron"}
PHASES = {"ready", "cooldown", "maybe"}


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def check_contract(s: dict) -> None:
    """공유 계약의 키 집합·타입을 검사한다(값은 검사하지 않음)."""
    assert set(s) == set(CONTRACT)
    assert s["v"] == 1 and isinstance(s["mode"], str) and _num(s["game_time"]) and isinstance(s["icon_base"], str)
    b = s["buy"]
    if b is not None:
        assert set(b) == set(CONTRACT["buy"])
        assert set(b["target"]) == {"id", "name"} and isinstance(b["target"]["id"], int)
        assert isinstance(b["target"]["name"], str)
        assert all(set(n) == {"id"} and isinstance(n["id"], int) for n in b["now"])
        assert isinstance(b["cost"], int) and isinstance(b["gold"], int) and isinstance(b["affordable"], bool)
        assert b["to_complete"] is None or isinstance(b["to_complete"], int)
        assert b["mdpg"] is None or _num(b["mdpg"])
        assert b["source"] in ("engine", "stats", "none")              # 2026-12-15 추가: 추천 출처
        assert isinstance(b["stale"], bool) and isinstance(b["reason"], str)
        if b["source"] != "engine":
            assert b["mdpg"] is None                                    # 통계 추천·데이터 없음은 mDPG 가 없다
        if b["source"] == "none":                                       # 데이터 없음 = 살 것 없음 + 이유 문장
            assert b["now"] == [] and b["affordable"] is False and b["reason"]
        if b["stale"]:
            assert b["source"] == "stats"
    assert isinstance(s["timers"], list)
    for t in s["timers"]:
        assert set(t) == set(CONTRACT["timers"][0])
        assert t["key"] in TIMER_KEYS and isinstance(t["label"], str) and t["label"]
        assert t["seconds"] is None or (_num(t["seconds"]) and t["seconds"] >= 0)
    a = s["alert"]
    assert a is None or (set(a) == set(CONTRACT["alert"]) and isinstance(a["text"], str) and _num(a["at"]))
    assert isinstance(s["enemies"], list)
    for e in s["enemies"]:
        assert set(e) == set(CONTRACT["enemies"][0])
        assert all(isinstance(e[k], str) for k in ("id", "champion", "name", "position"))
        for sp in e["spells"]:
            assert set(sp) == set(CONTRACT["enemies"][0]["spells"][0])
            assert isinstance(sp["key"], str) and sp["phase"] in PHASES
            assert _num(sp["remaining"]) and _num(sp["total"]) and sp["remaining"] >= 0 and sp["total"] >= 0
            if sp["phase"] == "ready":
                assert sp["remaining"] == 0 and sp["total"] == 0
    json.dumps(s, allow_nan=False)                     # 웹으로 보낼 수 있어야 한다(NaN 금지)


def _raw(name="allgamedata_mid_1400.json"):
    return json.loads((FIX / "live" / name).read_text(encoding="utf-8"))


def _example_reco():
    """구매 예시: 카이사(크라켄·광전사 보유) → 목표 구인수, 지금 곡궁."""
    return Recommendation(
        target_item_id=3124, target_name="구인수의 격노검", buy_now_ids=(1043,), buy_now_cost=700, gold_after=480,
        mdpg_now=78.24, score=512.3, dps_now=410.0, dps_after=436.0, per_target={}, defense=None, tags=(),
        reason="예시", target_key="guinsoo", buy_now_names=("곡궁",))


def example_hub(game_time=872.5, terrain="Infernal"):
    """계약 예시와 비슷한 허브: 실제 타이머·주문 추적기·정적 데이터 + 예시 추천 1개."""
    from coach.data.static import StaticData

    raw = _raw()
    raw["gameData"] = {**raw["gameData"], "gameTime": game_time, "mapTerrain": terrain}
    st = parse_allgamedata(raw)
    tr = SummonerSpellTracker()
    tr.update_state(st)
    tr.mark_used(st.by_position("enemy", "BOTTOM").riot_id, "SummonerFlash", game_time - 100)   # cooldown(통찰 없음 확정)
    tr.mark_used(st.by_position("enemy", "TOP").riot_id, "SummonerFlash", game_time - 270)      # maybe(통찰 모름)
    tr.mark_used(st.by_position("enemy", "UTILITY").riot_id, "SummonerExhaust", game_time - 30)  # cooldown(장화+통찰 모름)
    reco = _example_reco()
    hub = CoachHub(timers=GameTimers(), spells=tr, reco_get=lambda: [reco],
                   static=StaticData.load("16.24.1", allow_fetch=False))
    hub.set_state(st)
    return hub


def example_state():
    """예시 허브의 실제 overlay_state 출력."""
    alert = Alert(key="rule:cannon", text="대포 웨이브 20초 전", priority=2, created_at=860.0)
    return overlay_state(example_hub(), last_alert=alert, mode="live",
                         icon_base="file:///Users/<u>/.lolcoach/icons/16.24.1/")


def anonymize(s: dict) -> dict:
    """적 riot id 를 PlayerN#TEST 로 바꾼다(저장소 공개 — 다른 플레이어 이름 금지)."""
    out = json.loads(json.dumps(s))
    for i, e in enumerate(out["enemies"], 1):
        e["id"] = f"Player{i}#TEST"
    return out


def write_example(path: Path = EXAMPLE) -> None:
    """예시 픽스처를 실제 출력으로 다시 만든다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(anonymize(example_state()), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ───────────────────────── 테스트 ─────────────────────────
def test_state_matches_contract():
    """mid_1400 허브 → 계약 키·타입 그대로, 적 5명(포지션 순), 구매·타이머·알림·주문 3상태 값."""
    s = example_state()
    check_contract(s)
    assert s["mode"] == "live" and s["game_time"] == 872.5
    assert s["icon_base"] == "file:///Users/<u>/.lolcoach/icons/16.24.1/"
    assert len(s["enemies"]) == 5
    assert [e["position"] for e in s["enemies"]] == ["탑", "정글", "미드", "원딜", "서폿"]
    jinx = s["enemies"][3]
    assert (jinx["champion"], jinx["name"]) == ("Jinx", "징크스")
    assert jinx["spells"][0] == {"key": "SummonerFlash", "phase": "cooldown", "remaining": 200.0, "total": 300.0}
    assert jinx["spells"][1] == {"key": "SummonerBarrier", "phase": "ready", "remaining": 0.0, "total": 0.0}
    darius_flash = s["enemies"][0]["spells"][0]
    assert darius_flash["phase"] == "maybe"
    assert darius_flash["remaining"] == pytest.approx(30.0, abs=0.05)
    assert darius_flash["total"] == pytest.approx(45.8, abs=0.05)
    assert s["enemies"][1]["spells"][1]["key"] == "SummonerSmite"           # S5_SummonerSmitePlayerGanker 접기
    # to_complete = max(0, 구인수 남은 조합 비용 3000(하위템 없음) − 보유 1180) = 1820
    assert s["buy"] == {"target": {"id": 3124, "name": "구인수의 격노검"}, "now": [{"id": 1043}], "cost": 700,
                        "gold": 1180, "affordable": True, "to_complete": 1820, "mdpg": 78.2, "source": "engine",
                        "stale": False, "reason": ""}
    assert [t["key"] for t in s["timers"]] == ["cannon", "dragon", "herald", "baron"]   # 유충 3마리 처치됨(HordeKill ×3)
    assert s["timers"][1]["label"] == "드래곤 · 화염"
    assert s["timers"][2]["seconds"] == pytest.approx(900 - 872.5)
    assert s["timers"][3]["seconds"] == pytest.approx(1200 - 872.5)
    assert s["alert"] == {"text": "대포 웨이브 20초 전", "at": 860.0}


def test_state_without_game():
    """상태 없는 허브 → 빈 계약 dict(예외 없음). 모듈 없는 허브·상태만 있는 허브도."""
    s = overlay_state(CoachHub())
    check_contract(s)
    assert s == {"v": 1, "mode": "live", "game_time": 0.0, "icon_base": "", "buy": None, "timers": [],
                 "alert": None, "enemies": []}
    # 추천이 있어도 게임 상태가 없으면 구매는 null
    hub = CoachHub(reco_get=lambda: [_example_reco()], timers=GameTimers(), spells=SummonerSpellTracker())
    s = overlay_state(hub, mode="replay")
    check_contract(s)
    assert s["buy"] is None and s["timers"] == [] and s["enemies"] == [] and s["mode"] == "replay"
    # 상태만 있고 모듈이 하나도 없는 허브
    hub = CoachHub()
    hub.set_state(parse_allgamedata(_raw("allgamedata_minimal.json")))
    check_contract(overlay_state(hub))
    hub.set_state(parse_allgamedata({}))
    check_contract(overlay_state(hub))


def test_state_odd_enemies():
    """신속 대전(포지션 NONE)·변형 주문 키·모르는 챔피언 → 예외 없음, 강타 든 적이 첫 번째, 라벨 ""."""
    raw = _raw()
    players = raw["allPlayers"]
    for p in players:
        p["position"] = "NONE"
    enemies = [p for p in players if p["team"] == "CHAOS"]
    noct = next(p for p in enemies if "Nocturne" in p["rawChampionName"])
    players.remove(noct)
    players.append(noct)                                      # 강타 든 적을 API 순서 맨 뒤로
    dar = next(p for p in enemies if "Darius" in p["rawChampionName"])
    dar["summonerSpells"]["summonerSpellTwo"]["rawDisplayName"] = \
        "GeneratedTip_SummonerSpell_S12_SummonerTeleportUpgrade_DisplayName"
    zed = next(p for p in enemies if "Zed" in p["rawChampionName"])
    zed["championName"], zed["rawChampionName"] = "새챔피언", ""   # 모르는 챔피언
    zed["summonerSpells"] = {}                                   # 주문 정보 없음
    st = parse_allgamedata(raw)
    tr = SummonerSpellTracker()
    tr.update_state(st)
    hub = CoachHub(timers=GameTimers(), spells=tr)
    hub.set_state(st)
    s = overlay_state(hub)
    check_contract(s)
    assert len(s["enemies"]) == 5
    assert s["enemies"][0]["name"] == "녹턴"
    assert [sp["key"] for sp in s["enemies"][0]["spells"]] == ["SummonerFlash", "SummonerSmite"]
    assert all(e["position"] == "" for e in s["enemies"])
    assert [e["name"] for e in s["enemies"][1:]] == ["다리우스", "새챔피언", "징크스", "쓰레쉬"]   # 나머지는 API 순서
    assert [sp["key"] for sp in s["enemies"][1]["spells"]] == ["SummonerFlash", "SummonerTeleport"]  # Upgrade 접기
    unknown = s["enemies"][2]
    assert unknown["champion"] == "" and unknown["name"] == "새챔피언"
    assert all(sp["phase"] == "ready" for sp in unknown["spells"])


def test_state_tolerates_broken_modules():
    """모듈이 예외를 던지거나 이상한 값을 줘도 상태는 만들어진다(해당 칸만 비움)."""
    class Boom:
        def summary(self, state):
            raise RuntimeError("timers down")

        def phase(self, player, spell, now):
            raise RuntimeError("spells down")

    def bad_recos():
        raise RuntimeError("reco down")

    class NanReco:
        target_item_id = 3124
        target_name = "구인수의 격노검"
        buy_now_ids = ()
        buy_now_cost = 0
        mdpg_now = float("nan")

    st = parse_allgamedata(_raw())
    hub = CoachHub(timers=Boom(), spells=Boom(), reco_get=bad_recos)
    hub.set_state(st)
    s = overlay_state(hub, last_alert=None)
    check_contract(s)
    assert s["timers"] == [] and s["buy"] is None and len(s["enemies"]) == 5
    assert all(sp["phase"] == "ready" for e in s["enemies"] for sp in e["spells"])
    hub = CoachHub(reco_get=lambda: [NanReco()])                # 저축 추천 + NaN mDPG, 정적 데이터 없음
    hub.set_state(st)
    s = overlay_state(hub)
    check_contract(s)
    assert s["buy"]["now"] == [] and s["buy"]["affordable"] is False
    assert s["buy"]["mdpg"] is None and s["buy"]["to_complete"] is None


@pytest.mark.parametrize("owned,gold,target,now,expected", [
    ((), 1240, 6672, (1043, 1042), 1760),        # 계약 예시: 크라켄 3000, 보유 하위템 없음 → 3000 − 1240
    ((), 3500, 6672, (6672,), 0),                # 보유 골드가 남은 비용 이상 → 0
    ((1043,), 1000, 6672, (3051,), 1300),        # 보유 곡궁(700) 반영 → 2300 − 1000
    ((1043,), 1000, 3124, (1037,), 1300),        # 구인수 3000, 곡궁 보유 → 2300 − 1000
])
def test_to_complete_is_shortfall_after_gold(owned, gold, target, now, expected):
    """to_complete = max(0, 목표의 남은 조합 비용(보유 하위템 반영) − 보유 골드) — 공유 계약(컨트롤러 결정)."""
    from coach.data.static import StaticData

    raw = _raw()
    raw["activePlayer"]["currentGold"] = gold
    me = next(p for p in raw["allPlayers"] if p["riotId"] == raw["activePlayer"]["riotId"])
    me["items"] = [{"itemID": i, "displayName": str(i), "count": 1, "slot": n} for n, i in enumerate(owned)]
    reco = Recommendation(
        target_item_id=target, target_name="목표", buy_now_ids=now, buy_now_cost=0, gold_after=0, mdpg_now=50.0,
        score=1.0, dps_now=1.0, dps_after=1.0, per_target={}, defense=None, tags=(), reason="")
    hub = CoachHub(reco_get=lambda: [reco], static=StaticData.load("16.24.1", allow_fetch=False))
    hub.set_state(parse_allgamedata(raw))
    b = overlay_state(hub)["buy"]
    assert b["gold"] == gold and b["to_complete"] == expected


@pytest.mark.parametrize("terrain,label", [("Default", "드래곤"), ("", "드래곤"), ("Infernal", "드래곤 · 화염"),
                                           ("Chemtech", "드래곤 · 화학공학"), ("Weird", "드래곤")])
def test_map_terrain_and_dragon_label(terrain, label):
    """gameData.mapTerrain → GameState.map_terrain, 드래곤 라벨 속성은 Default/"" 가 아닐 때만."""
    raw = _raw()
    raw["gameData"]["mapTerrain"] = terrain
    st = parse_allgamedata(raw)
    assert st.map_terrain == terrain
    hub = CoachHub(timers=GameTimers())
    hub.set_state(st)
    dragon = next(t for t in overlay_state(hub)["timers"] if t["key"] == "dragon")
    assert dragon["label"] == label


def test_map_terrain_missing_defaults_empty():
    """mapTerrain 이 없으면 ""."""
    raw = _raw()
    raw["gameData"].pop("mapTerrain")
    assert parse_allgamedata(raw).map_terrain == ""


def test_herald_replaces_grubs_after_they_are_gone():
    """유충이 끝나면(소멸 14:45) 같은 칸에 전령, 전령도 끝나면 전령 null."""
    for t, key, secs in ((890.0, "herald", 10.0), (1190.0, "herald", None)):
        raw = _raw()
        raw["gameData"]["gameTime"] = t
        hub = CoachHub(timers=GameTimers())
        hub.set_state(parse_allgamedata(raw))
        slot = overlay_state(hub)["timers"][2]
        assert slot["key"] == key and slot["seconds"] == (pytest.approx(secs) if secs is not None else None)
        assert slot["label"] == "협곡의 전령"


def test_example_fixture_is_current_contract():
    """공유 픽스처는 계약 모양이고, 다른 플레이어 이름이 없으며, 지금 코드의 출력과 같다."""
    s = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    check_contract(s)
    assert [e["id"] for e in s["enemies"]] == [f"Player{i}#TEST" for i in range(1, 6)]
    assert {sp["phase"] for e in s["enemies"] for sp in e["spells"]} == PHASES
    assert s == anonymize(example_state())


def test_mixed_positions_clear_all_labels():
    """한 명이라도 포지션을 모르면 다섯 라벨을 모두 비운다(섞지 않음). 강타 든 적 먼저 + API 순서는 그대로."""
    raw = _raw()
    for p in raw["allPlayers"]:
        if "Zed" in p["rawChampionName"]:
            p["position"] = "NONE"
        if "Thresh" in p["rawChampionName"]:
            p["position"] = ""
    hub = CoachHub()
    hub.set_state(parse_allgamedata(raw))
    s = overlay_state(hub)
    check_contract(s)
    assert [e["position"] for e in s["enemies"]] == [""] * 5
    assert [e["name"] for e in s["enemies"]] == ["녹턴", "다리우스", "제드", "징크스", "쓰레쉬"]


def test_safe_warns_once_per_section(monkeypatch, caplog):
    """칸 실패는 칸마다 처음 한 번만 warning, 반복은 debug."""
    import coach.overlay.state as S

    monkeypatch.setattr(S, "_WARNED", set())

    class Boom:
        def summary(self, state):
            raise RuntimeError("timers down")

    hub = CoachHub(timers=Boom())
    hub.set_state(parse_allgamedata(_raw()))
    with caplog.at_level("DEBUG", logger="coach.overlay.state"):
        overlay_state(hub)
        overlay_state(hub)
        overlay_state(hub)
    timer_recs = [r for r in caplog.records if "timers" in r.getMessage()]
    assert [r.levelname for r in timer_recs] == ["WARNING", "DEBUG", "DEBUG"]


def test_overlay_buy_stats_source_has_null_mdpg():
    """통계 추천([통계], mDPG·score NaN) → buy.source "stats", mdpg null, JSON 에 NaN 없음(스펙 2026-12-15 §3)."""
    from coach.data.static import StaticData
    from coach.reco.types import TAG_STATS

    rec = Recommendation(
        target_item_id=6697, target_name="오만", buy_now_ids=(1036,), buy_now_cost=350, gold_after=830,
        mdpg_now=float("nan"), score=float("nan"), dps_now=0.0, dps_after=0.0, per_target={}, defense=None,
        tags=(TAG_STATS,), reason="엔진 미지원 — 통계 추천(OP.GG 16.24, adc, 표본 180,746판, 승률 50%)",
        buy_now_names=("롱소드",))
    hub = CoachHub(reco_get=lambda: [rec], static=StaticData.load("16.24.1", allow_fetch=False))
    hub.set_state(parse_allgamedata(_raw()))
    s = overlay_state(hub)
    check_contract(s)
    b = s["buy"]
    assert b["source"] == "stats" and b["mdpg"] is None
    assert b["target"] == {"id": 6697, "name": "오만"} and b["now"] == [{"id": 1036}] and b["cost"] == 350
    json.dumps(s, allow_nan=False)
    assert example_state()["buy"]["source"] == "engine"                 # 엔진 추천은 그대로


def test_overlay_buy_no_data_is_source_none():
    """추천 데이터 없음([미지원] — OP.GG 도 캐시도 없음) → buy.source "none" + 이유 문장, 살 것·목표 id 없음.

    빈 목표에 "골드 모으기"를 지어내지 않게 웹이 구분할 수 있어야 한다(검토 지적 2026-12-15).
    """
    from coach.reco.stats_fallback import NO_DATA_REASON, no_data_recommendation

    hub = CoachHub(reco_get=lambda: [no_data_recommendation()])
    hub.set_state(parse_allgamedata(_raw()))
    s = overlay_state(hub)
    check_contract(s)
    assert s["buy"] == {"target": {"id": -1, "name": ""}, "now": [], "cost": 0, "gold": 1180, "affordable": False,
                        "to_complete": None, "mdpg": None, "source": "none", "stale": False,
                        "reason": NO_DATA_REASON}
    json.dumps(s, allow_nan=False)


def test_overlay_buy_stale_stats():
    """지난 패치 캐시로 만든 통계 추천 → buy.stale true(오버레이 메타에 '지난 패치' 표시, 스펙 §3 실패 시)."""
    from coach.reco.types import TAG_STATS

    rec = Recommendation(
        target_item_id=6697, target_name="오만", buy_now_ids=(), buy_now_cost=0, gold_after=0,
        mdpg_now=float("nan"), score=float("nan"), dps_now=0.0, dps_after=0.0, per_target={}, defense=None,
        tags=(TAG_STATS,), reason="엔진 미지원 — 통계 추천(OP.GG 16.23, adc, 표본 1,000판, 승률 50%) (지난 패치 자료)",
        stale=True)
    hub = CoachHub(reco_get=lambda: [rec])
    hub.set_state(parse_allgamedata(_raw()))
    s = overlay_state(hub)
    check_contract(s)
    assert s["buy"]["source"] == "stats" and s["buy"]["stale"] is True and s["buy"]["mdpg"] is None

"""threat.enemy_burst — 손계산 대조, 판정 경계, 미지원 처리, 커밋된 표 커버리지."""
import json
from pathlib import Path

import pytest

from coach.threat import enemy_burst as eb
from coach.threat.spell_extract import extract_champion

FIX = Path(__file__).parent / "fixtures" / "threat"
MY = {"armor": 60.0, "mr": 40.0, "current_hp": 1600.0, "max_hp": 1800.0}


def _fixture_table(*names):
    champs = {}
    for n in names:
        f = json.loads((FIX / f"{n}_excerpt.json").read_text(encoding="utf-8"))
        res = extract_champion(f["bin"], f["ddragon"])
        champs[res["key"]] = {"name": res["name"], "spells": res["spells"]}
    return {"meta": {}, "champions": champs}


def test_mitigation_matches_engine_formula():
    enemy = eb.normalize_stats({"ad": 100, "lethality": 10, "armor_pen_percent": 0.3})
    # eff = 60*(1-0.3) - 10 = 32 → 100 * 100/132
    assert eb.mitigate(100, "physical", MY, enemy) == pytest.approx(100 * 100 / 132)
    assert eb.mitigate(100, "true", MY, enemy) == 100


def test_zed_combo_hand_computed():
    """제드 11레벨, 총 AD 180(기본 100+추가 80), 치명 0, 랭크 Q5 E3 R2 — 손계산과 일치."""
    table = _fixture_table("zed")
    stats = eb.normalize_stats({"ad": 180, "base_ad": 100, "lethality": 18, "attack_speed": 0.8})
    res = eb.estimate_enemy_combo("Zed", 11, stats, MY, ranks={"Q": 5, "W": 1, "E": 3, "R": 2},
                                  n_autos=2, table=table)
    mit = 100 / (100 + (60 - 18))
    q = (240 + 80) * mit
    e = (115 + 0.7 * 80) * mit
    r = 180 * mit
    autos = 2 * 180 * mit
    assert res["combo_damage"] == pytest.approx(q + e + r + autos, abs=0.2)
    assert {i["slot"] for i in res["included"]} == {"Q", "E", "R"}
    assert res["verdict"] == eb.verdict_for((q + e + r + autos) / 1600)


def test_jinx_rocket_excluded_and_r_missing_hp_used():
    table = _fixture_table("jinx")
    stats = eb.normalize_stats({"ad": 200, "base_ad": 95})
    res = eb.estimate_enemy_combo("Jinx", 16, stats, MY, ranks={"Q": 5, "W": 5, "E": 5, "R": 3},
                                  n_autos=0, table=table)
    assert any(x["slot"] == "Q" for x in res["excluded_spells"])
    r = next(i for i in res["included"] if i["slot"] == "R")
    raw = 500 + 1.2 * 105 + 0.35 * (1800 - 1600)
    assert r["damage"] == pytest.approx(raw * 100 / 160, abs=0.2)


def test_unsupported_spell_lowers_confidence():
    table = _fixture_table("caitlyn", "zed")
    stats = eb.normalize_stats({"ad": 150, "base_ad": 90})
    cait = eb.estimate_enemy_combo("Caitlyn", 11, stats, MY, table=table)
    zed = eb.estimate_enemy_combo("Zed", 11, stats, MY, table=table)
    assert cait["unsupported_spells"] and cait["unsupported_spells"][0].startswith("R")
    assert cait["confidence"] < zed["confidence"]


def test_unknown_champion_is_not_silently_supported():
    res = eb.estimate_enemy_combo("NotAChamp", 10, eb.normalize_stats({"ad": 100}), MY,
                                  table={"champions": {}})
    assert res["supported"] is False and res["confidence"] == 0.0
    assert res["included"] == [] and res["autos"]["damage"] > 0  # 평타만


def test_verdict_thresholds():
    assert eb.verdict_for(1.0) == "위험"
    assert eb.verdict_for(0.6) == "주의"
    assert eb.verdict_for(0.59) == "안전"


def test_onhit_and_ignite():
    stats = eb.normalize_stats({"ad": 100, "base_ad": 100, "attack_range": 550})
    res = eb.estimate_enemy_combo("NotAChamp", 10, stats, MY, item_ids=(3153, 3078),
                                  summoner_spells=("SummonerFlash", "SummonerDot"),
                                  n_autos=1, table={"champions": {}})
    assert "BotRK" in res["autos"]["onhit_items"]
    assert res["spellblade"]["item"] == "Trinity Force"
    assert res["ignite"] == 70 + 20 * 10


def test_key_lookup_case_insensitive():
    table = _fixture_table("zed")
    assert eb.lookup_champion(table, "zed") is table["champions"]["Zed"]


def test_committed_table_matches_fixture_and_has_coverage():
    """커밋된 spell_table.json 이 같은 추출기로 만든 값과 같고, 커버리지가 보고서와 맞는다."""
    table = eb.load_spell_table()
    assert len(table["champions"]) >= 160
    fx = _fixture_table("zed")["champions"]["Zed"]["spells"]
    tb = table["champions"]["Zed"]["spells"]
    for a, b in zip(fx, tb):
        assert a["status"] == b["status"] and a.get("base") == b.get("base")
    cov = json.loads((Path(eb.__file__).parent / "spell_coverage.json").read_text(encoding="utf-8"))
    s = cov["summary"]
    assert s["spells"]["ok"] / s["damaging_spells"] > 0.85


def test_my_defense_from_state_dict():
    me = {"stats": {"armor": 50, "magicResist": 35, "currentHealth": 900, "maxHealth": 1500}}
    d = eb.my_defense_from_state(me)
    assert d == {"armor": 50.0, "mr": 35.0, "current_hp": 900.0, "max_hp": 1500.0}

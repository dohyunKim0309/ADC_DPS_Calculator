"""threat.spell_extract — CDragon bin 발췌 + DDragon 툴팁 픽스처로 오프라인 검증."""
import json
from pathlib import Path

import pytest

from coach.threat.spell_extract import (
    Lin, SpellContext, Unsupported, compact_value, eval_calc, extract_champion, fnv1a32,
    parse_damage_spans)
from coach.threat.enemy_burst import estimate_ranks

FIX = Path(__file__).parent / "fixtures" / "threat"


def _load(name):
    f = json.loads((FIX / f"{name}_excerpt.json").read_text(encoding="utf-8"))
    return extract_champion(f["bin"], f["ddragon"])


def _slot(res, slot):
    return next(s for s in res["spells"] if s["slot"] == slot)


def test_fnv1a_is_lowercase_insensitive():
    assert fnv1a32("TotalDamage") == fnv1a32("totaldamage")
    assert fnv1a32("") == "{811c9dc5}"  # FNV-1a 32 offset basis


def test_lin_products_and_nonlinear():
    a = Lin(10.0, None, {"ap": 0.5})
    assert a.mul(Lin(2.0)).const == 20.0 and a.mul(Lin(2.0)).coefs == {"ap": 1.0}
    with pytest.raises(Unsupported):
        a.mul(Lin(0.0, None, {"ad": 1.0}))


def test_zed_q_bonus_ad_and_r_total_ad():
    z = _load("zed")
    q = _slot(z, "Q")
    assert q["status"] == "ok" and q["damage_type"] == "physical"
    assert q["base"] == [80.0, 120.0, 160.0, 200.0, 240.0]
    assert q["ratios"] == {"bonus_ad": 1.0}
    assert _slot(z, "W")["status"] == "no_damage"
    assert _slot(z, "R")["ratios"] == {"ad": 1.0}
    # 평가: 5랭크 + 추가AD 100 → 340
    assert compact_value(q, 5, {"bonus_ad": 100.0}, 11) == pytest.approx(340.0)


def test_jinx_r_takes_max_and_missing_health_pct():
    r = _slot(_load("jinx"), "R")
    assert r["calc"].lower() == "damagemax"
    assert r["base"] == [200.0, 350.0, 500.0]
    assert r["pct"][0]["kind"] == "missing" and r["pct"][0]["base"] == pytest.approx([0.25, 0.3, 0.35])
    q = _slot(_load("jinx"), "Q")
    assert "per_attack" in q["flags"]  # 로켓 = 평타당 효과
    w = _slot(_load("jinx"), "W")
    assert w["ratios"] == {"ad": 1.4}  # bin: mStat=2, mStatFormula 생략 = 총 AD


def test_caitlyn_r_crit_scaling_is_unsupported_with_reason():
    r = _slot(_load("caitlyn"), "R")
    assert r["status"] == "unsupported"
    # bin 승수 = 1 + mStat 8(치명타 확률) × 0.3 × (mStat 9(치명타 피해 배수) − 1).
    # 9 는 매핑하지 않으므로 거기서 멈춘다(매핑해도 확률×배수 곱이라 선형 환원 불가).
    assert "stat 9" in r["reason"]
    q = _slot(_load("caitlyn"), "Q")
    assert q["ratios"]["ad"] == pytest.approx([1.25, 1.45, 1.65, 1.85, 2.05])


# mStat 열거값 대조 — CDragon 16.24 bin(latest = 16.24.8469498) 발췌를 그대로 옮겼다(2026-12-15 확인).
#  · 코르키 MissileBarrage `AttackRefund` = (1 + mStat 8 × 2.0) × CDReductionOnHit(2.0).
#    8 = 치명타 확률: 같은 값을 트리스타나 E `CritChanceModifier`·신 짜오 W `CritChanceAmp` 가 쓰고,
#    진 패시브 TotalADPercent 의 mStat 8 × 0.35 는 위키 '치명타 확률 1%당 +0.35%'(jhin-research §2-2)와 맞는다.
#  · 야스오 패시브 `CurrentCritDamage` = mStat 9 × 1.0, 야스오 Q `TotalDamageCrit` = AD × (mStat 9 × ADRatio),
#    코르키 `CriticalStrikeTOOLTIP` = 평타 × mStat 9 → 9 = 치명타 피해 배수(확률 아님).
_CORKI_ATTACK_REFUND = {
    "DataValues": [{"name": "CDReductionOnHit", "values": [2.0] * 7}],
    "mSpellCalculations": {"AttackRefund": {
        "__type": "GameCalculation",
        "mMultiplier": {"mDataValue": "CDReductionOnHit", "__type": "NamedDataValueCalculationPart"},
        "mFormulaParts": [
            {"mNumber": 1.0, "__type": "NumberCalculationPart"},
            {"mStat": 8, "mCoefficient": 2.0, "__type": "StatByCoefficientCalculationPart"}]}}}
_YASUO_CURRENT_CRIT_DAMAGE = {
    "mSpellCalculations": {"CurrentCritDamage": {
        "__type": "GameCalculation", "mDisplayAsPercent": True,
        "mFormulaParts": [{"mStat": 9, "mCoefficient": 1.0, "__type": "StatByCoefficientCalculationPart"}]}}}


def test_mstat8_is_crit_chance():
    lin = eval_calc(SpellContext(_CORKI_ATTACK_REFUND), "AttackRefund", 1)
    assert lin.const == pytest.approx(2.0)
    assert lin.coefs == {"crit": pytest.approx(4.0)}


def test_mstat9_crit_damage_is_not_read_as_crit_chance():
    with pytest.raises(Unsupported, match="stat 9"):
        eval_calc(SpellContext(_YASUO_CURRENT_CRIT_DAMAGE), "CurrentCritDamage", 1)


def test_garen_r_true_damage_with_missing_hp():
    r = _slot(_load("garen"), "R")
    assert r["damage_type"] == "true"
    assert r["pct"][0]["kind"] == "missing"


def test_parse_spans_flags():
    tt = ("Jinx's Attacks deal <physicalDamage>{{ rocketdamage }} physical damage</physicalDamage>. "
          "Then <magicDamage>{{ a }} to {{ b }} plus {{ c }}% max Health magic damage</magicDamage>"
          " per second.")
    spans = parse_damage_spans(tt)
    assert spans[0]["per_attack"] and not spans[1]["per_attack"]
    assert spans[1]["flat"] == ["a", "b"] and spans[1]["pct"] == [("c", "max", False)]
    assert spans[1]["per_second"]


def test_datavalue_rank_indexing():
    ctx = SpellContext({"DataValues": [{"name": "Base", "values": [0, 10, 20, 30, 40, 50, 60]}],
                        "mSpellCalculations": {"Dmg": {"__type": "GameCalculation", "mFormulaParts": [
                            {"__type": "NamedDataValueCalculationPart", "mDataValue": "Base"},
                            {"__type": "StatByCoefficientCalculationPart", "mCoefficient": 0.5}]}}})
    lin = eval_calc(ctx, "dmg", 1)  # 대소문자 무시 + rank 1 = values[1]
    assert lin.const == 10 and lin.coefs == {"ap": 0.5}


def test_estimate_ranks():
    assert estimate_ranks(1, ["Q", "E", "W"]) == {"Q": 1, "W": 0, "E": 0, "R": 0}
    r11 = estimate_ranks(11, ["Q", "E", "W"])
    assert r11["R"] == 2 and r11["Q"] == 5 and sum(r11.values()) == 11
    r18 = estimate_ranks(18, ["E", "Q", "W"])
    assert r18 == {"Q": 5, "W": 5, "E": 5, "R": 3}
    assert estimate_ranks(5, ["Q", "W", "E"])["Q"] == 3  # (레벨+1)//2 상한

"""coach.reco.adapter 테스트 — 저장소 시뮬과의 골든 동치, 메모, 미지원 챔피언.

골든: 같은 레벨·스킬·룬·아이템·타깃이면 adapter.dps 가 simulate_yunara_core_path /
simulate_kaisa_core_path / simulate_yunara_half_tier / simulate_jhin_core_path 와 상대오차 1e-6 안에서
같아야 한다.
"""
import pytest

from adc_sim.runes import CoupDeGrace, LethalTempo, PressTheAttack
from adc_sim.simulations import jhin as J
from adc_sim.simulations import kaisa as K
from adc_sim.simulations import yunara as Y
from coach.reco import adapter as A


def _close(a, b, rel=1e-6):
    return abs(a - b) <= rel * max(1.0, abs(b))


def _yunara_spec(tier, keys, doran="doranblade", boots="berserker", tc=1, half=False,
                 comps=(), yuntal_crit=None, extras=None):
    if half:
        lvl = Y.HALF_TIER_LEVELS[tier]
        cfg = Y.CORE_YUNARA_LEVELS[tier]
        r_guard = 1 if lvl < 11 else (2 if lvl < 16 else 3)
        ab = {"Q": cfg["q_level"], "W": cfg["w_level"], "R": min(cfg["r_level"], r_guard)}
    else:
        cfg = Y.CORE_YUNARA_LEVELS[tier]
        lvl = cfg["level"]
        ab = {"Q": cfg["q_level"], "W": cfg["w_level"], "R": cfg["r_level"]}
    items = tuple(k for k in (doran, boots) if k) + tuple(keys)
    ex = {"target_count": tc}
    ex.update(extras or {})
    return A.LiveSimSpec("Yunara", lvl, ab, "LethalTempo", items, tuple(comps),
                         yuntal_crit=yuntal_crit, extras=ex)


@pytest.mark.parametrize("path,tier,tc,doran,boots", [
    (("kraken",), 1, 1, "doranblade", "berserker"),
    (("yuntal25", "kraken"), 2, 1, "doranblade", "berserker"),
    (("yuntal25", "kraken", "runaan"), 3, 3, "doranbow", "glutton"),
    (("kraken", "guinsoo", "terminus", "pd", "ie"), 5, 2, "doranblade", "berserker"),
])
def test_golden_yunara_core(path, tier, tc, doran, boots):
    """유나라 완성 코어 — 저장소 simulate_yunara_core_path 와 1e-6 일치."""
    rune_as = 0.18 if boots == "glutton" else 0.0
    ref, ref_gold = Y.simulate_yunara_core_path(list(path), tier, doran_key=doran,
                                                boots_key=boots, rune_as_bonus=rune_as,
                                                target_count=tc)
    # 저장소 윤탈 규약: 구매 코어(마지막) 0%, 이후 25%.
    crit = None
    if "yuntal25" in path:
        crit = 0.0 if path[tier - 1] == "yuntal25" else 0.25
    spec = _yunara_spec(tier, path[:tier], doran, boots, tc, yuntal_crit=crit,
                        extras={"rune_as_bonus": rune_as})
    got = A.dps(spec, Y.build_target_for_core(tier), quantize=False, memo=A.DpsMemo())
    assert _close(got, ref), (got, ref)
    assert A.item_cost(spec) == ref_gold


def test_golden_yunara_half_tier():
    """유나라 하프 티어(하위템 보유) — simulate_yunara_half_tier 와 1e-6 일치."""
    done, nxt, comps = ["kraken"], "guinsoo", ("곡괭이", "곡궁")
    ref, gold = Y.simulate_yunara_half_tier(done, nxt, comps, doran_key="doranblade")
    spec = _yunara_spec(2, done, half=True, comps=comps)
    got = A.dps(spec, Y._half_tier_target(2), quantize=False, memo=A.DpsMemo())
    assert _close(got, ref), (got, ref)
    assert A.item_cost(spec) == gold


@pytest.mark.parametrize("path,tier,keystone,sub", [
    (("kraken",), 1, "LethalTempo", "CutDown"),
    (("yuntal", "kraken"), 2, "PressTheAttack", "CutDown"),
    (("kraken", "guinsoo", "terminus", "pd"), 4, "LethalTempo", "CoupDeGrace"),
])
def test_golden_kaisa_core(path, tier, keystone, sub):
    """카이사 완성 코어 — simulate_kaisa_core_path(skill_plan·E 레벨·룬 교체 포함)와 1e-6 일치."""
    ks = {"LethalTempo": None, "PressTheAttack": PressTheAttack}[keystone]
    kw = {"doran_key": "doranblade", "boots_key": "berserker"}
    if ks:
        kw["keystone_cls"] = ks
    if sub == "CoupDeGrace":
        kw["sub_rune_cls"] = CoupDeGrace
    ref, ref_gold, _ = K.simulate_kaisa_core_path(list(path), tier, **kw)
    crit = None
    if "yuntal" in path:
        crit = K.get_yuntal_crit_for_tier(path.index("yuntal") + 1, tier)
    spec = A.LiveSimSpec("KaiSa", K.CORE_LEVELS[tier]["level"],
                         {"Q": 5, "W": 5, "E": K.get_e_level_for_core(tier), "R": 3},
                         keystone, ("doranblade", "berserker") + path[:tier], (),
                         yuntal_crit=crit, extras={"sub_rune": sub})
    got = A.dps(spec, K.build_target_for_core(tier), quantize=False, memo=A.DpsMemo())
    assert _close(got, ref), (got, ref)
    assert A.item_cost(spec) == ref_gold


def _jhin_spec(tier, keys, keystone="LethalTempo", package=J.DEFAULT_PACKAGE, yuntal_crit=None):
    """저장소 simulate_jhin_core_path 와 같은 설정의 어댑터 스펙.

    레벨 = CORE_LEVELS, 스킬 = skill_levels(레벨), 아이템 = 패키지 도란·신발 + 코어,
    extras = 패키지 룬 공속(rune_as) + 핏빛길 피흡(rune_lifesteal). 파편은 챔피언 default_extras.
    """
    lvl = J.CORE_LEVELS[tier]
    q, w = J.skill_levels(lvl)
    items = (package["doran"], package["boots"]) + tuple(keys)
    ex = {"rune_as_bonus": package.get("rune_as", 0.0),
          "rune_lifesteal": package.get("bloodline_lifesteal", 0.0)}
    return A.LiveSimSpec("Jhin", lvl, {"Q": q, "W": w}, keystone, items, (),
                         yuntal_crit=yuntal_crit, extras=ex)


@pytest.mark.parametrize("path,tier,keystone", [
    (("hubris",), 1, "LethalTempo"),
    (("hubris", "pd", "ie"), 3, "LethalTempo"),
    (("yuntal25", "hubris"), 2, "LethalTempo"),          # 윤탈 1코어 구매 → 2코어 시점 25%
    (("hubris", "pd", "ie", "collector", "ldr"), 5, "LethalTempo"),   # 컨트롤 경로
    (("hubris", "yuntal25"), 2, "PressTheAttack"),       # PtA + 윤탈 구매 코어 0%
])
def test_golden_jhin_core(path, tier, keystone):
    """진 완성 코어 — simulate_jhin_core_path(패키지 A, 파편, 룬 교체 포함)와 1e-6 일치, 골드 동일."""
    rune_cls = {"LethalTempo": LethalTempo, "PressTheAttack": PressTheAttack}[keystone]
    ref, ref_gold = J.simulate_jhin_core_path(list(path), tier, rune_cls=rune_cls)
    # 저장소 윤탈 규약: 구매 코어(마지막) 0%, 이후 25%.
    crit = None
    if "yuntal25" in path[:tier]:
        crit = 0.0 if path[tier - 1] == "yuntal25" else 0.25
    spec = _jhin_spec(tier, path[:tier], keystone, yuntal_crit=crit)
    got = A.dps(spec, J._target(J.CORE_TARGET_STATS[tier]), quantize=False, memo=A.DpsMemo())
    assert _close(got, ref), (got, ref)
    assert A.item_cost(spec) == ref_gold


def test_jhin_model_and_aliases():
    """진 어댑터 설정 — 윤탈 구매 코어 0%(저장소 규약), 파편 기본값, 물리 비중 1, 별칭."""
    model = A.champion_model("Jhin")
    assert model.skills == ("q", "w")
    assert model.yuntal_key == "yuntal25"
    assert model.yuntal_purchase_crit == 0.0
    assert dict(model.default_extras) == {"shard_as": J.SHARD_AS, "shard_ad": J.SHARD_AD}
    assert model.phys_share == 1.0
    assert model.sim_module == "jhin"
    assert A.resolve_champion("진") == "Jhin"
    assert A.resolve_champion("jhin") == "Jhin"
    assert A.resolve_champion("Jhin") == "Jhin"


def test_jhin_default_skill_order_matches_repo():
    """라이브 스킬 레벨이 없을 때의 기본 오더(QWE)가 저장소 skill_levels 표와 1~18레벨 모두 같다."""
    for lvl in range(1, 19):
        d = A.default_ability_levels("Jhin", lvl)
        assert (max(1, d["Q"]), max(1, d["W"])) == J.skill_levels(lvl), lvl


def test_jhin_recommender_uses_repo_pool():
    """sim_module="jhin" → 추천기가 저장소 CANDIDATES_BY_SLOT(오만 포함)을 후보 풀로 쓴다."""
    from coach.reco import recommender as R
    pools = R.repo_pool_by_slot("진")
    assert pools == {s: list(v) for s, v in J.CANDIDATES_BY_SLOT.items()}
    assert "hubris" in pools[1]


def test_memo_hits_and_order_independence():
    """같은 아이템 멀티셋(순서만 다름)·같은 양자화 타깃이면 재시뮬하지 않는다."""
    memo = A.DpsMemo()
    s1 = A.LiveSimSpec("Ashe", 11, {"Q": 4}, "LethalTempo", ("berserker", "kraken", "ie"))
    s2 = A.LiveSimSpec("Ashe", 11, {"Q": 4}, "LethalTempo", ("ie", "kraken", "berserker"))
    v1 = A.dps(s1, (2010, 81, 41), memo=memo)
    v2 = A.dps(s2, (1990, 79, 39), memo=memo)   # 양자화 후 (2000, 80, 40) 으로 같다
    assert v1 == v2
    assert memo.sims == 1 and memo.hits == 1
    # 다른 타깃 버킷·다른 K 는 새 시뮬
    A.dps(s1, (2200, 80, 40), memo=memo)
    A.dps(s1, (2010, 81, 41), k=1, memo=memo)
    assert memo.sims == 3


def test_memo_value_equals_unmemoized_quantized():
    """메모된 값 = 양자화 타깃으로 직접 시뮬한 값(키와 값이 어긋나지 않는다)."""
    spec = A.LiveSimSpec("Vayne", 13, None, "PressTheAttack", ("doranblade", "berserker",
                                                                "botrk", "guinsoo"))
    got = A.dps(spec, (2349, 97, 52), memo=A.DpsMemo())
    ref = A.dps(spec, (2300, 95, 50), quantize=False, memo=A.DpsMemo())
    assert got == ref


@pytest.mark.parametrize("champ", ["Ashe", "Jinx", "Yunara", "KaiSa", "Corki", "Ezreal",
                                   "KogMaw", "Vayne", "Azir"])
def test_all_nine_champions_run(champ):
    """9종 모두 기본 스킬 오더·라이브 키스톤 이름으로 양수 DPS."""
    doran = "doranring" if champ == "Azir" else "doranblade"
    item = "nashor" if champ == "Azir" else "kraken"
    spec = A.LiveSimSpec(champ, 9, None, "치명적 속도", (doran, "berserker", item))
    assert A.dps(spec, (1900, 70, 30), memo=A.DpsMemo()) > 0


def test_unsupported_champion_raises():
    """모델 밖 챔피언은 조용히 대체하지 않고 UnsupportedChampion."""
    with pytest.raises(A.UnsupportedChampion):
        A.resolve_champion("Caitlyn")
    with pytest.raises(A.UnsupportedChampion):
        A.dps(A.LiveSimSpec("Caitlyn", 9, None, None, ("kraken",)), (1900, 70, 30))


def test_component_catalog_items_and_tags():
    """하위템은 create_catalog_item(allow_unsupported) 스탯 근사 + [근사] 태그."""
    spec = A.LiveSimSpec("Ashe", 9, {"Q": 2}, "LethalTempo", ("berserker",),
                         ("정찰병의 새총",))   # effect_status = unsupported
    assert A.dps(spec, (1900, 70, 30), memo=A.DpsMemo()) > 0
    assert "[근사]" in A.spec_tags(spec)
    assert A.item_cost(spec) == 1100 + 600


def test_keystone_resolution():
    """라이브 키스톤 이름/ID → 룬 클래스, 모델 밖은 None."""
    assert A.resolve_keystone("치명적 속도") == "LethalTempo"
    assert A.resolve_keystone("Press the Attack") == "PressTheAttack"
    assert A.resolve_keystone(8010) == "Conqueror"
    assert A.resolve_keystone("기민한 발놀림") is None


def test_default_skill_order_matches_repo_vayne_table():
    """기본 오더가 베인 저장소 표(코어1 q5/w2/e1/r1, 코어2 q5/w3/e1/r2)와 일치."""
    assert A.default_ability_levels("Vayne", 9) == {"Q": 5, "W": 2, "E": 1, "R": 1}
    assert A.default_ability_levels("Vayne", 11) == {"Q": 5, "W": 3, "E": 1, "R": 2}
    lv18 = A.default_ability_levels("KogMaw", 18)
    assert lv18 == {"W": 5, "Q": 5, "E": 5, "R": 3}

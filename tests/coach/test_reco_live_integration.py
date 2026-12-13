"""GameState 픽스처(라이브 녹화) + StaticData 스냅샷 → input_from_state → 추천."""
import json
from pathlib import Path

import pytest

from coach.reco import adapter as A
from coach.reco import recommender as R

FIX = Path(__file__).parent / "fixtures" / "live"


@pytest.fixture(scope="module")
def sd():
    from coach.data.static import StaticData
    return StaticData.load("16.24.1", allow_fetch=False)


def _state(name):
    from coach.live.state import parse_allgamedata
    return parse_allgamedata(json.loads((FIX / name).read_text(encoding="utf-8")))


def test_input_from_state_mid(sd):
    """카이사 14:00 픽스처: 크라켄(완성)·광전사·도란검 분류, 와드 칸 제외, 적 5명 계산 스탯."""
    inp = R.input_from_state(_state("allgamedata_mid_1400.json"), sd)
    assert inp.champion_key == "KaiSa"
    assert inp.completed == ("kraken",)
    assert inp.boots_key == "berserker" and inp.doran_key == "doranblade"
    assert inp.other_slots == 0 and inp.components == ()
    assert len(inp.enemies) == 5 and all(e["hp"] > 0 for e in inp.enemies)
    assert inp.abilities["Q"] == 5


def test_recommend_from_live_state_has_ddragon_ids(sd):
    """라이브 상태 추천: DDragon id 가 채워지고 buy_now 비용 ≤ 골드."""
    inp = R.input_from_state(_state("allgamedata_mid_1400.json"), sd)
    res = R.recommend_detailed(inp, R.RecoConfig(), sd=sd, memo=A.DpsMemo())
    assert res.recommendations
    for rec in res.recommendations:
        assert rec.target_item_id > 0
        assert all(i > 0 for i in rec.buy_now_ids)
        assert rec.buy_now_cost <= inp.gold
    print(f"\n[live mid] sims={res.sims} s={res.seconds:.2f} top={res.recommendations[0].reason}")


def test_early_state_level3_potion_slot(sd):
    """3레벨(R 미습득): 물약은 기타 칸, 스킬 0랭크는 1로 바닥 처리돼도 돈다."""
    inp = R.input_from_state(_state("allgamedata_early_0330.json"), sd)
    assert inp.other_slots == 1 and inp.completed == ()
    recs = R.recommend(inp, R.RecoConfig(top_n=3), sd=sd, memo=A.DpsMemo())
    assert recs and all(r.buy_now_cost <= inp.gold for r in recs)


@pytest.mark.parametrize("key,owned", [
    ("guinsoo", ["곡궁"]), ("kraken", ["롱소드", "곡궁"]), ("ie", ["B.F. 대검", "곡괭이"]),
    ("ldr", ["최후의 속삭임"]), ("kraken", ["롱소드", "롱소드", "롱소드"]),
])
def test_absorb_matches_static_recipe_purchase(sd, key, owned):
    """reco 의 카탈로그 트리 흡수 = StaticData.recipe_purchase(실제 상점 규칙) 지불액·소비."""
    from adc_sim.data.items_data import ITEMS
    ids = [sd.item_id_for_catalog_name(n) for n in owned]
    gold, consumed = sd.recipe_purchase(sd.item_id_for_adc_key(key), ids)
    absorbed, _ = R.absorb(owned, (key,))
    assert ITEMS[key]["cost"] - R._cost(absorbed) == gold
    assert sorted(absorbed) == sorted(sd.catalog_name(c) for c in consumed)


def test_buy_now_uses_current_patch_price_bloodletter(sd, monkeypatch):
    """지불액·구매 가능·남는 골드는 현재 패치 상점가, mDPG 분모는 시뮬가.

    16.24 갱신(사용자 승인 2026-12-13)으로 핏빛 저주 시뮬가가 상점가(2900)와 같아져 실데이터에는
    더 이상 가격 차가 없다(ITEMS 전체에서 cost 차이 0건). 그래서 16.24 이전 시뮬가 2500 을
    ITEMS 에 주입해 '시뮬 2500 / 상점 2900' 상황을 재현한다 — 가격 차 > 50G 라 [근사] 태그와
    근거 문구가 붙어야 한다. 주입을 걷으면(실데이터) [근사] 가 붙지 않아야 한다.
    """
    from adc_sim.data.items_data import ITEMS
    from coach.reco.types import RecoInput
    shop = sd.item(sd.item_id_for_adc_key("bloodletter")).gold_total
    assert shop == ITEMS["bloodletter"]["cost"] == 2900          # 실데이터: 시뮬가 = 상점가
    base = dict(champion_key="Azir", level=13, completed=("nashor",), doran_key="doranring",
                boots_key="sorcerer", keystone="LethalTempo", quest_boots_slot=False,
                enemies=(dict(champion="Ornn", role="TOP", hp=2600, armor=140, mr=80),))
    cfg = R.RecoConfig(top_n=60, score_top=0, tie_pct=0.0)

    def blood(gold):
        res = R.recommend_detailed(RecoInput(gold=gold, **base), cfg, sd=sd, memo=A.DpsMemo())
        return next(r for r in res.recommendations if r.target_key == "bloodletter")

    real = blood(3000)                 # 가격이 같으면 [근사] 없음
    assert real.buy_now_cost == shop and "[근사]" not in real.tags

    monkeypatch.setitem(ITEMS["bloodletter"], "cost", 2500)    # 가격 차 주입(16.24 이전 시뮬가)
    assert shop - ITEMS["bloodletter"]["cost"] > R.PRICE_DIFF_TOLERANCE
    poor = blood(2700)                 # 시뮬가로는 살 수 있지만 상점가로는 못 산다
    assert poor.buy_now_ids == () and poor.gold_after == 2700
    rich = blood(3000)
    assert rich.buy_now_cost == shop and rich.gold_after == 3000 - shop
    assert rich.buy_now_ids == (sd.item_id_for_adc_key("bloodletter"),)
    assert "[근사]" in rich.tags and "상점 2900G" in rich.reason and "시뮬 2500G" in rich.reason
    # 효율 지표는 시뮬가 분모: step_mdpg = (dps_after − dps_now)/(2500/1000)
    assert rich.step_mdpg == pytest.approx((rich.dps_after - rich.dps_now) / 2.5)


def test_buy_now_component_price_matches_shop(sd):
    """하위템 구매도 상점 지불액(recipe_purchase) — 가격이 같은 아이템엔 [근사] 가 안 붙는다."""
    from coach.reco.types import RecoInput
    inp = RecoInput("KaiSa", 11, 1000, game_time=600, completed=("kraken",),
                    components=("곡궁",), doran_key="doranblade", boots_key="berserker",
                    keystone="LethalTempo", abilities={"Q": 5, "W": 3, "E": 2, "R": 1},
                    enemies=(dict(champion="Jhin", role="BOTTOM", hp=1650, armor=55, mr=35),))
    recs = R.recommend(inp, R.RecoConfig(top_n=5), sd=sd, memo=A.DpsMemo())
    gui = next(r for r in recs if r.target_key == "guinsoo")
    owned = [sd.item_id_for_catalog_name("곡궁")]
    expect = 0
    pool = list(owned)
    for iid in gui.buy_now_ids:
        if iid in pool:
            pool.remove(iid)
            continue
        g, cons = sd.recipe_purchase(iid, pool)
        for c in cons:
            pool.remove(c)
        expect += g
    assert gui.buy_now_cost == expect and gui.gold_after == 1000 - expect

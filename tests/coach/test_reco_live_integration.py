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

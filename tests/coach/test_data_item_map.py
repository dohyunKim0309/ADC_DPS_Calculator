"""coach.data.item_map 테스트 — adc_sim ITEMS/ITEM_CATALOG ↔ DDragon 16.24.1 매핑(오프라인)."""

import pytest

from adc_sim.data.items_data import ITEM_CATALOG, ITEMS
from coach.data import item_map
from coach.data.static import StaticData


@pytest.fixture(scope="module")
def sd():
    """16.24.1 스냅샷."""
    return StaticData.load("16.24.1", allow_fetch=False)


def test_every_items_key_maps_to_exactly_one_id(sd):
    """모든 adc_sim ITEMS 키가 정확히 하나의 DDragon id 로 간다(예외는 사유 있는 허용 목록뿐).
    실패 = 패치로 이름이 바뀌었거나 아이템이 삭제됨 → ADC_NAME_OVERRIDES 또는 허용 목록 갱신."""
    m = sd._mapping()
    missing = [k for k in ITEMS if k not in m.key_to_id and k not in item_map.ALLOWED_UNMATCHED_KEYS]
    assert not missing, f"DDragon 매칭 없는 ITEMS 키: {missing}"
    for k, iid in m.key_to_id.items():
        assert isinstance(iid, int) and sd.get_item(iid) is not None, k


def test_every_catalog_name_maps_to_exactly_one_id(sd):
    """모든 ITEM_CATALOG 이름(한국어)도 정확히 하나의 id."""
    m = sd._mapping()
    missing = [n for n in ITEM_CATALOG
               if n not in m.catalog_to_id and n not in item_map.ALLOWED_UNMATCHED_CATALOG]
    assert not missing, f"DDragon 매칭 없는 ITEM_CATALOG 이름: {missing}"


def test_allowlists_are_not_stale(sd):
    """허용 목록에 있는 항목은 실제로 미매칭이어야 하고 사유가 있어야 한다."""
    m = sd._mapping()
    for k, why in item_map.ALLOWED_UNMATCHED_KEYS.items():
        assert why and k not in m.key_to_id, k
    for n, why in item_map.ALLOWED_UNMATCHED_CATALOG.items():
        assert why and n not in m.catalog_to_id, n


@pytest.mark.parametrize("key,iid", [
    ("kraken", 6672), ("guinsoo", 3124), ("ie", 3031), ("runaan", 3085), ("terminus", 3302),
    ("ldr", 3036), ("botrk", 3153), ("bot", 3153), ("bot_as18", 3153), ("c44", 2523),
    ("yuntal", 3032), ("yuntal25", 3032), ("pd", 3046), ("bt", 3072), ("ga", 3026),
    ("maw", 3156), ("mortal", 3033), ("rfc", 3094), ("navori", 6675), ("storm", 3095),
    ("manamune", 3004), ("muramana", 3042), ("archangel", 3003), ("seraph", 3040),
    ("berserker", 3006), ("doranblade", 1055), ("doranbow", 1086),
])
def test_core_adc_items(sd, key, iid):
    """원딜 핵심 아이템 + 변형/변신 키."""
    assert sd.item_id_for_adc_key(key) == iid
    assert key in sd.adc_keys(iid)


def test_canonical_keys(sd):
    """한 id 에 키가 여럿이면 대표 키."""
    assert sd.adc_key(3153) == "botrk"
    assert sd.adc_key(3032) == "yuntal"
    assert sd.adc_key(3031) == "ie"
    assert sd.adc_key(1036) is None          # 롱소드는 완성템 키 없음


def test_catalog_names(sd):
    """하위템 ↔ ITEM_CATALOG 이름."""
    assert sd.catalog_name(1036) == "롱소드"
    assert sd.catalog_name(3035) == "최후의 속삭임"
    assert sd.item_id_for_catalog_name("B.F. 대검") == 1038
    assert sd.catalog_name(3031) is None


def test_coverage_report(sd):
    """커버리지 리포트 형태 + 미모델 완성템에 모델된 템이 섞이지 않음."""
    cov = item_map.coverage_report(sd)
    assert cov.unmatched_keys == [] and cov.unmatched_catalog == []
    unmodeled = {iid for iid, _, _ in cov.unmodeled_legendaries}
    assert 3142 in unmodeled            # 요우무 — adc_sim 미모델
    assert not unmodeled & {6672, 3031, 3036, 3153}


def test_numeric_diffs_and_staleness(sd):
    """adc_sim 수치 vs 16.24.1: 알려진 차이(도란의 활 AD 8→7)를 잡고, 의도적 변형은 표시."""
    diffs = item_map.numeric_diffs(sd)
    assert any(d.name == "doranbow" and d.field == "ad" and d.patch_value == 7 for d in diffs)
    b18 = [d for d in diffs if d.name == "bot_as18"]
    assert b18 and all(d.intentional for d in b18)
    rep = sd.staleness()
    assert rep.adc_patch is None          # items_data.py 에 패치 표기 없음
    assert rep.is_stale and "16.24.1" in rep.message
    with pytest.warns(UserWarning):
        assert sd.warn_if_stale()

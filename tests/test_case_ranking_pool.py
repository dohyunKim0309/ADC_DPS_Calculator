# -*- coding: utf-8 -*-
"""애쉬 케이스 랭킹 DPS 후보 풀(`case_ranking.dps_pool`)이 다시 썩지 않는지.

2026-12-14 조사: `NON_DPS_KEYS` 손 목록이 아지르용 AP 아이템·신발·도란의 반지·존야·밴시를 몰라서
풀이 54종으로 불었다(def@4 한 케이스 오프닝 141,512개, 전체 약 17.6분). 사용자 승인(2026-12-15)으로
아래 25종을 뺐고, 같은 일이 반복되지 않도록 제외를 규칙으로 바꿨다.
"""
from adc_sim import utility_items
from adc_sim.data.items_data import ITEMS
from adc_sim.simulations import case_ranking as cr
from adc_sim.simulations import sim_settings as ss

# 사용자 승인 2026-12-15 — 애쉬 케이스 풀에서 뺀 25종.
APPROVED_EXCLUSIONS_2026_12_15 = {
    "zhonya", "banshee",                                                   # AP 방어템
    "sorcerer", "spellslinger", "ionian", "crimson", "gunmetal", "swift", "swiftmarch",  # 신발 7
    "doranring", "seraph",                                                 # 시작템 · 대천사 진화형
    "liandry", "lichbane", "cryptbloom", "bloodletter", "stormsurge", "ludens", "blackfire",
    "malignance", "archangel", "rylai", "belt", "horizon", "cosmic", "riftmaker",  # 아지르 전용 AP 14
}

# 위 25종을 뺀 뒤에도 풀에 남아야 하는 아이템(조사 때 29종 + 2026-12-15 진 작업으로 들어온 오만).
EXPECTED_DPS_ITEMS = {
    "kraken", "storm", "statikk", "c44", "bot", "pd", "runaan", "terminus", "guinsoo", "ie", "ldr",
    "mortal", "bt", "nashor", "rabadon", "shadowflame", "void", "shieldbow", "trinity", "essence",
    "dawn", "wit", "navori", "collector", "umbral", "hubris", "rfc", "manamune", "yuntal25", "cleaver",
}

MIN_CORE_ITEM_COST = 2000   # 신발·시작템은 1200골드 이하, 전설 아이템은 2600골드 이상(2026-12-15 데이터)


def test_approved_exclusions_are_not_in_pool():
    assert APPROVED_EXCLUSIONS_2026_12_15 <= set(ITEMS)          # 키 오타 방지
    assert not APPROVED_EXCLUSIONS_2026_12_15 & set(cr.dps_pool())


def test_dps_items_and_case_requirements_stay_in_pool():
    pool = set(cr.dps_pool())
    assert EXPECTED_DPS_ITEMS <= pool
    assert set(ss.CONTROL_OPENING) <= pool                        # 컨트롤 오프닝
    assert ss.HEAL_CUT_ITEM in pool                               # hc 케이스 강제 아이템
    assert set(ss.ZEAL_ITEMS) <= pool                             # zealreq 케이스
    assert set(ss.SLOT_RESTRICTED_ITEMS) <= pool
    assert not set(ss.DEFENSIVE_ITEMS) & pool                     # 방어 슬롯에 따로 넣는다


def test_pool_has_no_boots_or_starters():
    """새 신발·시작템이 ITEMS 에 들어와도 풀에 섞이면 실패한다."""
    for key in cr.dps_pool():
        assert ITEMS[key]["cost"] >= MIN_CORE_ITEM_COST, key
        assert not hasattr(utility_items, ITEMS[key]["behavior"]), key


def test_pool_items_feed_the_attack_model():
    """새 AP 전용·방어 전용 아이템이 풀에 섞이면 실패한다(공격 스탯이 없는데 유지 목록에도 없으면)."""
    for key in cr.dps_pool():
        stats = ITEMS[key]["stats"]
        has_attack = any(stats.get(s, 0) for s in ss.POOL_ATTACK_STATS)
        assert has_attack or key in ss.POOL_AP_ITEMS_KEPT, key


def test_new_items_are_classified_without_touching_the_lists(monkeypatch):
    """제외가 손 목록이 아니라 규칙이라, 새 아이템을 넣기만 해도 알맞게 갈린다."""
    monkeypatch.setitem(ITEMS, "_fake_boots", {
        "name": "Fake Boots", "cost": 1100, "behavior": "GunmetalGreaves", "stats": {"as": 0.45}})
    monkeypatch.setitem(ITEMS, "_fake_mage", {
        "name": "Fake Mage Item", "cost": 3000, "behavior": "StatOnly", "stats": {"ap": 90, "hp": 300}})
    monkeypatch.setitem(ITEMS, "_fake_tank", {
        "name": "Fake Tank Item", "cost": 3000, "behavior": "StatOnly", "stats": {"hp": 500, "armor": 50},
        "tags": ("defense",)})
    monkeypatch.setitem(ITEMS, "_fake_ad", {
        "name": "Fake AD Item", "cost": 3000, "behavior": "StatOnly", "stats": {"ad": 60, "lethality": 18}})
    pool = set(cr.dps_pool())
    assert "_fake_ad" in pool
    assert not {"_fake_boots", "_fake_mage", "_fake_tank"} & pool

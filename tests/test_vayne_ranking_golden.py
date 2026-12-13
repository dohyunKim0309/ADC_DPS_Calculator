"""베인 러너 이관 동작 보존 골든 — weighted 4:4:3:3 고정.
값 출처: 2026-08-16 성장 곡선 정정(`adc_sim/growth.py`, 선형 → 실 LoL 곡선) 이후 재캡처(2026-09-15).
코어 티어 레벨이 전부 18 미만이라 전 챔프 스탯이 내려갔고 컨트롤 weighted_dpg 도 97.94 → 67.53 으로
하락했다(RelDPG 는 컨트롤 대비 비율이라 재정규화). 중복 정의돼 있던 GOLDEN_CTRL_WDPG 한 줄도 제거.
2026-12-13: 16.24 갱신(사용자 승인 2026-12-13 — 베인 공속계수 0.658→0.67·공속성장 3.3→2.8, 은화살 %·floor
하향, Q 총AD 85~125% + AP 0.5, 도란의 활 AD 8→7, 탐식의 신발 1000→1100G) 이후 재캡처. 컨트롤 weighted_dpg
67.528109 → 67.386843(-0.21%; Q AP 계수를 0 으로 두면 66.9355(-0.88%) — 구인수 AP 30 이 Q AP 0.5 를 받는 몫),
크리 빌드 -1.2~-2.7%.
순위는 불변. 생성: `_rank_rows(PATHS, weights_raw=[4.0, 4.0, 3.0, 3.0])` 결과를 그대로 옮김.
값 변경 = 동작 변화 신호."""
from adc_sim.simulations.vayne import _rank_rows, CONTROL_PATH

PATHS = [CONTROL_PATH, ("kraken", "pd", "ie", "ldr"), ("yuntal25", "c44", "ie", "ldr"),
         ("guinsoo", "botrk", "terminus", "pd"), ("kraken", "guinsoo", "ie", "pd")]

GOLDEN = {
    # (path 튜플): (rel_dpg_score, weighted_dpg)
    ("yuntal25", "c44", "ie", "ldr"): (118.012577, 79.563948),
    ("kraken", "pd", "ie", "ldr"): (107.561106, 72.083171),
    ("kraken", "guinsoo", "ie", "pd"): (105.041061, 70.135607),
    ("botrk", "guinsoo", "terminus", "pd"): (100.0, 67.386843),
}
GOLDEN_N_ROWS = 4
GOLDEN_CTRL_WDPG = 67.386843


def test_vayne_rank_rows_golden():
    rows, ctrl = _rank_rows(PATHS, weights_raw=[4.0, 4.0, 3.0, 3.0])
    assert len(rows) == GOLDEN_N_ROWS
    assert abs(ctrl["weighted_dpg"] - GOLDEN_CTRL_WDPG) < 1e-6
    for r in rows:
        key = tuple(r["path"])
        assert key in GOLDEN, f"unexpected row {key}"
        exp_rel, exp_wdpg = GOLDEN[key]
        assert abs(r["rel_dpg_score"] - exp_rel) < 1e-6
        assert abs(r["weighted_dpg"] - exp_wdpg) < 1e-6

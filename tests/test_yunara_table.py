# -*- coding: utf-8 -*-
"""상태표 도구(`tools/yunara_state_table.py`) — 인코딩 왕복, 기준 DP, 기준선.

시뮬 없이 손으로 만든 합성 표로 검사한다. 마지막 테스트만 배포 JSON 을 읽는다(없으면 skip).
"""
import json
from pathlib import Path

import pytest

from tools import yunara_state_table as T

# 아이템 0·1·2, 최대 2코어. 상태 = (mask, ylast): (완성 DPS, 누적 골드, 생존성).
RAW = {
    "states": {(0, 0): (0.0, 0, 1000.0),
               (1, 0): (100.0, 1000, 1100.0), (2, 0): (90.0, 800, 1300.0), (4, 0): (60.0, 1000, 1500.0),
               (3, 0): (260.0, 2000, 1400.0), (5, 0): (200.0, 2000, 1600.0), (6, 0): (240.0, 1800, 1800.0)},
    # (상태, 아이템) -> (하프 DPS, 하프 골드, 하위템 구성). 마지막 칸은 하프가 없어 None.
    "trans": {((0, 0), 0): (40.0, 500, ("a",)), ((0, 0), 1): (50.0, 400, ("b",)), ((0, 0), 2): (20.0, 500, ("c",)),
              ((1, 0), 1): None, ((1, 0), 2): None, ((2, 0), 0): None, ((2, 0), 2): None,
              ((4, 0), 0): None, ((4, 0), 1): None},
}
KEYS = ["a", "b", "c"]


def test_encode_decode_roundtrip():
    model = T.decode(T.encode(RAW))
    assert model.horizon == 2
    assert len(model.states) == 7
    s = model.index[(2, 0)]
    assert (model.dps[s], model.gold[s], model.surv[s]) == (90.0, 800, 1300)
    assert [t.item for t in model.trans[model.index[(0, 0)]]] == [0, 1, 2]


def test_encode_records_half_components_once():
    comps = []
    table = T.encode(RAW, comps)
    assert comps == [["a"], ["b"], ["c"]]
    assert table["tc"][:3] == [0, 1, 2] and table["th"][:3] == [400, 500, 200]
    assert table["th"][3:] == [-1] * 6          # 마지막 칸: 하프 없음


def test_solve_matches_hand_calculation():
    model = T.decode(T.encode(RAW))
    g = 0.5
    out = T.solve(model, g, item_keys=KEYS)
    # 마지막 칸은 하프가 없어 완성 항(√γ 가중)만 남는다: V = √γ · max(f).
    # 아이템 b 먼저: h = 50/0.4 = 125, f = (90-50)/0.4 = 100, 그 뒤 최선 = max(a, c)
    v_after_b = g ** 0.5 * max((260 - 90) / 1.2, (240 - 90) / 1.0)
    assert out["root"]["b"] == pytest.approx(125 + g ** 0.5 * 100 + g * v_after_b)
    # 아이템 a 먼저: h = 40/0.5 = 80, f = (100-40)/0.5 = 120, 그 뒤 최선 = max(b, c)
    v_after_a = g ** 0.5 * max((260 - 100) / 1.0, (200 - 100) / 1.0)
    assert out["root"]["a"] == pytest.approx(80 + g ** 0.5 * 120 + g * v_after_a)
    assert out["path"] == ["b", "c"]


def test_gamma_ends_are_finite():
    model = T.decode(T.encode(RAW))
    for g in (0.30, 1.00):
        out = T.solve(model, g, item_keys=KEYS)
        assert all(v == v and abs(v) < 1e9 for v in out["root"].values())
        assert len(out["path"]) == 2


def test_baseline_picks_max_dps_per_size():
    base = T.baseline(T.decode(T.encode(RAW)), item_keys=KEYS)
    assert [(b["dps"], b["gold"], b["set"]) for b in base] == [
        (100.0, 1000, ["a"]), (260.0, 2000, ["a", "b"])]


def test_baseline_tie_prefers_cheaper_set():
    raw = {"states": dict(RAW["states"]), "trans": RAW["trans"]}
    raw["states"][(2, 0)] = (100.0, 800, 1300.0)        # b 가 a 와 같은 DPS, 더 싸다
    base = T.baseline(T.decode(T.encode(raw)), item_keys=KEYS)
    assert (base[0]["set"], base[0]["gold"]) == (["b"], 800)


DEPLOYED = Path(__file__).resolve().parent.parent / "docs" / "reports" / "yunara_table.json"


def test_deployed_check_block_reproduces():
    """배포 JSON 의 check 가 같은 JSON 의 표에서 다시 계산한 값과 같은지."""
    if not DEPLOYED.exists():
        pytest.skip("yunara_table.json 없음 — python -m tools.yunara_state_table 을 먼저 돌릴 것")
    data = json.loads(DEPLOYED.read_text(encoding="utf-8"))
    keys = [it["key"] for it in data["items"]]
    assert len(data["tables"]) == 24
    for name, table in data["tables"].items():
        model = T.decode(table)
        chk = data["check"][name]
        for g in ("0.3", "0.7", "0.9"):
            out = T.solve(model, float(g), item_keys=keys)
            assert out["path"] == chk[g]["path"], (name, g)
            for item, score in chk[g]["root"].items():
                assert out["root"][item] == pytest.approx(score, abs=1e-6), (name, g, item)
        assert T.baseline(model, item_keys=keys) == chk["baseline"], name


def test_report_item_names_match_the_item_they_label():
    """`mortal` 은 필멸자의 운명이다 — 한때 "징수의총"(collector)으로 잘못 붙어 리포트에 그대로 나갔다.

    약칭은 트리스타나 도구와 같은 "필멸자" 로 통일한다.
    """
    from tools import kaisa_explorer_data as K
    from tools import tristana_explorer_data as TR
    assert T.ITEM_KO["mortal"] == K.ITEM_KO["mortal"] == TR.ITEM_KO["mortal"] == "필멸자"
    for labels in (T.ITEM_KO, K.ITEM_KO, TR.ITEM_KO):
        assert not [k for k, name in labels.items() if "징수" in name and k != "collector"]
    assert "징수" not in json.dumps(T.COPY, ensure_ascii=False)        # 유나라 풀에 징수의 총은 없다

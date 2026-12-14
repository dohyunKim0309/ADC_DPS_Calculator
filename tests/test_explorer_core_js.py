# -*- coding: utf-8 -*-
"""JS 계산부(`docs/reports/explorer_core.js`)가 파이썬 기준 DP 와 같은 값을 내는지.

node 로 실행한다(없으면 skip). 식의 정본은 `tools/yunara_state_table.py` 의 `solve`·`baseline` 이다.
"""
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from tools import yunara_state_table as T

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "docs" / "reports" / "explorer_core.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node 없음")

RUNNER = r"""
const C = require(process.argv[1]);
const inp = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = inp.jobs.map(j => {
  const m = C.decode(j.table), s = C.solve(m, j.gamma);
  const path = C.bestPath(m, s, 0), states = C.walk(m, path);
  return {root: C.rows(m, s, 0).map(r => [r.item, r.score, r.now + r.later]),
          order: C.rows(m, s, 0).map(r => r.score),
          path: path, walked: states, illegal: C.walk(m, [path[0], path[0]]),
          baseline: C.baseline(m).map(b => [b.dps, b.gold, b.items]),
          leaf: C.rows(m, s, m.n - 1).length, leafPath: C.bestPath(m, s, m.n - 1).length,
          points: C.points(m, path).map(p => [p.step, p.gold, p.dps, p.half]),
          horizon: m.horizon};
});
process.stdout.write(JSON.stringify(out));
"""


def _node(jobs):
    res = subprocess.run([NODE, "-e", RUNNER, str(CORE)], input=json.dumps({"jobs": jobs}),
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _random_raw(seed, n_items=5, horizon=3):
    """합법 전이가 전부 열린 무작위 표. 아이템 1 을 '윤탈'로 써서 ylast 변형도 만든다."""
    rng = random.Random(seed)
    yuntal = 1
    states, trans = {(0, 0): (0.0, 0, 1000.0)}, {}
    frontier = [(0, 0)]
    for _ in range(horizon):
        nxt = []
        for (mask, yl) in frontier:
            d, g, v = states[(mask, yl)]
            for it in range(n_items):
                if mask >> it & 1:
                    continue
                key = (mask | 1 << it, 1 if it == yuntal else 0)
                if key not in states:
                    states[key] = (round(d + rng.uniform(50, 300), 1), g + rng.choice([2650, 3000, 3200]),
                                   float(round(v + rng.uniform(0, 400))))
                    nxt.append(key)
                size = bin(mask).count("1")
                trans[((mask, yl), it)] = None if size == horizon - 1 else (
                    round(d + rng.uniform(5, 40), 1), g + rng.choice([1300, 1500]), ("c%d" % it,))
        frontier = nxt
    return {"states": states, "trans": trans, "yuntal": yuntal}


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("gamma", [0.30, 0.7, 1.00])
def test_js_matches_python_on_random_tables(seed, gamma):
    table = T.encode(_random_raw(seed))
    model = T.decode(table)
    py = T.solve(model, gamma)
    js = _node([{"table": table, "gamma": gamma}])[0]
    assert js["horizon"] == 3
    assert js["path"] == py["path"]
    assert len(js["root"]) == len(py["root"]) == 5
    for item, score, parts in js["root"]:
        assert score == pytest.approx(py["root"][item], abs=1e-9)
        assert parts == pytest.approx(score, abs=1e-9)          # 이 칸 몫 + 뒤 칸 몫 = score
    assert js["order"] == sorted(js["order"], reverse=True)
    assert [(b[0], b[1], b[2]) for b in js["baseline"]] == [
        (b["dps"], b["gold"], b["set"]) for b in T.baseline(model)]


def test_js_edges_do_not_throw():
    table = T.encode(_random_raw(7))
    js = _node([{"table": table, "gamma": 0.7}])[0]
    assert js["leaf"] == 0 and js["leafPath"] == 0      # 끝 상태: 후보 없음 → 빈 목록
    assert js["illegal"] is None                        # 같은 아이템 두 번 = 불법 경로
    assert len(js["walked"]) == 3
    steps = [p[0] for p in js["points"]]
    assert steps == ["1C-half", "1C", "2C-half", "2C", "3C"]   # 마지막 칸은 하프 없음
    golds = [p[1] for p in js["points"]]
    assert golds == sorted(golds)


def test_deployed_self_check_is_clean():
    deployed = ROOT / "docs" / "reports" / "yunara_table.json"
    if not deployed.exists():
        pytest.skip("yunara_table.json 없음")
    script = ("const C=require(process.argv[1]);"
              "const d=JSON.parse(require('fs').readFileSync(process.argv[2],'utf8'));"
              "process.stdout.write(JSON.stringify(C.selfCheck(d)));")
    res = subprocess.run([NODE, "-e", script, str(CORE), str(deployed)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == []


def test_self_check_reports_a_corrupted_table():
    deployed = ROOT / "docs" / "reports" / "yunara_table.json"
    if not deployed.exists():
        pytest.skip("yunara_table.json 없음")
    script = ("const C=require(process.argv[1]);"
              "const d=JSON.parse(require('fs').readFileSync(process.argv[2],'utf8'));"
              "const k=Object.keys(d.tables)[0];d.tables[k].d[1]+=500;"
              "process.stdout.write(JSON.stringify(C.selfCheck(d)));")
    res = subprocess.run([NODE, "-e", script, str(CORE), str(deployed)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert len(json.loads(res.stdout)) >= 1


FLAG_RUNNER = r"""
const C = require(process.argv[1]);
const inp = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const m = C.decode(inp.table);
const out = {};
for (let i = 0; i < m.n; i++) out[m.key[i]] = C.flagOf(m, i);
process.stdout.write(JSON.stringify({flags: out, none: C.flagOf(C.decode(inp.plain), 1),
  missing: C.selfCheck({items: [], tables: {a: inp.table}}),
  partial: C.selfCheck({items: [], tables: {a: inp.table, b: inp.table}, check: {a: {baseline: []}}})}));
"""


def test_flag_of_tells_whether_the_flag_item_was_bought_last_or_earlier():
    """같은 집합이라도 '윤탈을 방금 샀나 / 먼저 샀나'로 DPS 가 갈린다 — 화면이 그 차이를 표시해야 한다."""
    raw = _random_raw(5)                                    # 아이템 1 이 플래그 아이템
    plain = dict(raw); plain = {"states": raw["states"], "trans": raw["trans"]}
    # 플래그 없는 표: ylast=1 상태를 빼야 하므로 별도 작은 표를 만든다
    plain = {"states": {(0, 0): (0.0, 0, 1.0), (1, 0): (10.0, 100, 2.0)}, "trans": {((0, 0), 0): None}}
    res = subprocess.run([NODE, "-e", FLAG_RUNNER, str(CORE)],
                         input=json.dumps({"table": T.encode(raw), "plain": T.encode(plain)}),
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    flags = {int(k): v for k, v in out["flags"].items()}
    assert flags[0] is None                                 # 루트
    assert flags[(1 << 1) * 2 + 1] == "last"                # 윤탈만, 방금 삼
    assert flags[(1 << 0) * 2] is None                      # 윤탈이 없는 집합
    assert flags[((1 << 1) | (1 << 0)) * 2] == "early"      # 윤탈 먼저, 그 뒤 다른 아이템
    assert flags[((1 << 1) | (1 << 0)) * 2 + 1] == "last"   # 다른 아이템 먼저, 윤탈을 방금
    assert out["none"] is None                              # 플래그 아이템이 없는 표
    assert out["missing"] and "check" in out["missing"][0]  # 검산값이 아예 없으면 통과로 치지 않는다
    assert any(m.startswith("b:") for m in out["partial"])  # 표는 있는데 검산값이 없는 상황도 알린다

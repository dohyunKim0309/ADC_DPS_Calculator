/* 코어 결정 탐색기 — 계산부. DOM 을 건드리지 않는다(node 에서도 그대로 돈다).
 *
 * 식의 정본은 tools/yunara_state_table.py 의 solve · baseline 이다. 이 파일은 같은 식을
 * 브라우저에서 돌려 독자가 γ 를 바꿀 수 있게 한다. tests/test_explorer_core_js.py 가 node 로
 * 둘을 대조하고, 페이지도 로드 시 selfCheck 로 데이터의 check 블록과 비교한다.
 *
 * 표 형식(상황 하나): 상태는 (크기, 키) 오름차순.
 *   y  윤탈 아이템 번호(-1 = 없음)      m  상태 키 = mask*2 + ylast
 *   d  완성 DPS×10   g 누적 골드   v 생존성   n 상태별 전이 수
 *   ti 다음 아이템   th 하프 DPS×10(-1 = 하프 없음)   tg 하프 골드   tc 하위템 구성 번호
 *
 * 점수: h = 하프 구간 마지널 DPG, f = 완성 구간 마지널 DPG,
 *       score = h + √γ·f + γ·V(다음),  V(상태) = max score (전이 없으면 0).
 */
var ExplorerCore = (function () {
  "use strict";

  function popcount(x) { var c = 0; while (x) { x &= x - 1; c++; } return c; }

  /* 열 형식 → 계산용 모델. h·f 는 γ 와 무관하므로 여기서 한 번만 계산한다. */
  function decode(table) {
    var n = table.m.length, T = table.ti.length, y = table.y === undefined ? -1 : table.y;
    var m = {n: n, y: y, key: table.m, size: new Uint8Array(n), dps: new Float64Array(n),
             gold: table.g, surv: table.v, idx: new Map(), first: new Int32Array(n + 1),
             ti: table.ti, th: new Float64Array(T), tg: table.tg, tc: table.tc,
             to: new Int32Array(T), H: new Float64Array(T), F: new Float64Array(T), horizon: 0};
    var i, t, pos = 0;
    for (i = 0; i < n; i++) {
      m.size[i] = popcount(table.m[i] >> 1);
      if (m.size[i] > m.horizon) m.horizon = m.size[i];
      m.dps[i] = table.d[i] / 10.0;
      m.idx.set(table.m[i], i);
      m.first[i] = pos;
      pos += table.n[i];
    }
    m.first[n] = pos;
    for (i = 0; i < n; i++) {
      var mask = table.m[i] >> 1;
      for (t = m.first[i]; t < m.first[i + 1]; t++) {
        var item = table.ti[t];
        m.to[t] = m.idx.get(((mask | (1 << item)) * 2) + (item === y ? 1 : 0));
        var d = m.dps[i], g = m.gold[i], h = 0;
        if (table.th[t] >= 0) {
          var hd = table.th[t] / 10.0, hg = table.tg[t];
          m.th[t] = hd;
          if (hg - g > 0) h = (hd - d) / ((hg - g) / 1000.0);
          d = Math.max(d, hd); g = Math.max(g, hg);
        } else {
          m.th[t] = NaN;
        }
        var to = m.to[t], dg = m.gold[to] - g;
        m.H[t] = h;
        m.F[t] = dg > 0 ? (m.dps[to] - d) / (dg / 1000.0) : 0;
      }
    }
    return m;
  }

  /* 벨만 역방향 한 번. q = 전이별 score, now = 그중 이 칸 몫(h + √γ·f). */
  function solve(model, gamma) {
    var T = model.ti.length, rg = Math.sqrt(gamma);
    var V = new Float64Array(model.n), q = new Float64Array(T), now = new Float64Array(T);
    var best = new Int32Array(model.n).fill(-1);
    for (var s = model.n - 1; s >= 0; s--) {
      for (var t = model.first[s]; t < model.first[s + 1]; t++) {
        now[t] = model.H[t] + rg * model.F[t];
        q[t] = now[t] + gamma * V[model.to[t]];
        if (best[s] < 0 || q[t] > V[s]) { V[s] = q[t]; best[s] = t; }
      }
    }
    return {gamma: gamma, V: V, q: q, now: now, best: best};
  }

  /* 상태의 다음 칸 후보 전부 — score 내림차순(동점이면 아이템 번호 오름차순). */
  function rows(model, sol, state) {
    var out = [];
    for (var t = model.first[state]; t < model.first[state + 1]; t++) {
      var to = model.to[t], half = !isNaN(model.th[t]);
      out.push({item: model.ti[t], to: to, t: t, score: sol.q[t], now: sol.now[t],
                later: sol.q[t] - sol.now[t], dps: model.dps[to], gold: model.gold[to],
                surv: model.surv[to], dsurv: model.surv[to] - model.surv[state],
                halfDps: half ? model.th[t] : null, halfGold: half ? model.tg[t] : null,
                comps: half ? model.tc[t] : null});
    }
    out.sort(function (a, b) { return b.score - a.score || a.item - b.item; });
    return out;
  }

  /* 그 상태에서 끝까지 매 칸 score 1위를 따라간 아이템 목록. */
  function bestPath(model, sol, state) {
    var out = [], s = state;
    while (sol.best[s] >= 0) { out.push(model.ti[sol.best[s]]); s = model.to[sol.best[s]]; }
    return out;
  }

  function findTrans(model, state, item) {
    for (var t = model.first[state]; t < model.first[state + 1]; t++)
      if (model.ti[t] === item) return t;
    return -1;
  }

  /* 루트에서 아이템 목록을 따라간 상태 번호들. 살 수 없는 순서면 null. */
  function walk(model, items) {
    var out = [], s = 0;
    for (var i = 0; i < items.length; i++) {
      var t = findTrans(model, s, items[i]);
      if (t < 0) return null;
      s = model.to[t];
      out.push(s);
    }
    return out;
  }

  function itemsOf(model, state) {
    var mask = model.key[state] >> 1, out = [];
    for (var b = 0; mask >> b; b++) if (mask >> b & 1) out.push(b);
    return out;
  }

  /* 상태에 플래그 아이템(y)이 들어 있을 때 그것을 방금 샀는지("last") 먼저 샀는지("early").
   * 같은 집합이라도 이 차이로 DPS 가 갈리므로 화면이 구분해 보여 준다. 해당 없으면 null. */
  function flagOf(model, state) {
    if (model.y < 0 || !((model.key[state] >> 1) >> model.y & 1)) return null;
    return (model.key[state] & 1) ? "last" : "early";
  }

  /* N코어 시점 최강 조합(N = 1..horizon) — DPS 최대, 동점이면 골드가 적은 쪽. */
  function baseline(model) {
    var best = [];
    for (var i = 0; i < model.n; i++) {
      var n = model.size[i];
      if (!n) continue;
      var cur = best[n - 1];
      if (cur === undefined || model.dps[i] > model.dps[cur] ||
          (model.dps[i] === model.dps[cur] && model.gold[i] < model.gold[cur]))
        best[n - 1] = i;
    }
    return best.map(function (s) {
      return {state: s, dps: model.dps[s], gold: model.gold[s], items: itemsOf(model, s)};
    });
  }

  /* 곡선용 점 — 하프(하위템 구간)와 완성 시점을 번갈아. 불법 경로면 빈 배열. */
  function points(model, items) {
    var out = [], s = 0;
    for (var i = 0; i < items.length; i++) {
      var t = findTrans(model, s, items[i]);
      if (t < 0) return [];
      if (!isNaN(model.th[t]))
        out.push({step: (i + 1) + "C-half", tier: i + 0.5, gold: model.tg[t], dps: model.th[t],
                  half: true, item: items[i], comps: model.tc[t]});
      s = model.to[t];
      out.push({step: (i + 1) + "C", tier: i + 1, gold: model.gold[s], dps: model.dps[s],
                half: false, item: items[i], comps: null});
    }
    return out;
  }

  /* 데이터의 check 블록(파이썬이 같은 표로 계산한 값)과 다시 계산한 값의 차이 목록. */
  function selfCheck(data) {
    var msgs = [], keys = data.items.map(function (it) { return it.key; }), TOL = 1e-6;
    // 검산값이 없으면 "일치"가 아니라 "확인 못 함"이다 — 통과로 치지 않는다.
    if (!data.check || !Object.keys(data.check).length) return ["check 블록이 없다 — 계산을 확인할 수 없다"];
    Object.keys(data.tables || {}).forEach(function (name) {
      if (!data.check[name]) msgs.push(name + ": 검산값이 없다");
    });
    Object.keys(data.check).forEach(function (name) {
      var table = data.tables[name], chk = data.check[name];
      if (!table) { msgs.push(name + ": 표가 없다"); return; }
      var model = decode(table);
      Object.keys(chk).forEach(function (g) {
        if (g === "baseline") return;
        var sol = solve(model, parseFloat(g));
        var path = bestPath(model, sol, 0).map(function (i) { return keys[i]; });
        if (path.join("-") !== chk[g].path.join("-"))
          msgs.push(name + " γ" + g + ": 추천 경로 " + path.join("-") + " ≠ " + chk[g].path.join("-"));
        rows(model, sol, 0).forEach(function (r) {
          var want = chk[g].root[keys[r.item]];
          if (want === undefined || Math.abs(r.score - want) > TOL)
            msgs.push(name + " γ" + g + ": " + keys[r.item] + " score " + r.score + " ≠ " + want);
        });
      });
      var base = baseline(model);
      (chk.baseline || []).forEach(function (b, i) {
        var mine = base[i];
        var set = mine ? mine.items.map(function (k) { return keys[k]; }).join("+") : "";
        if (!mine || Math.abs(mine.dps - b.dps) > TOL || mine.gold !== b.gold || set !== b.set.join("+"))
          msgs.push(name + ": " + (i + 1) + "코어 기준선 " + set + " ≠ " + b.set.join("+"));
      });
    });
    return msgs;
  }

  return {decode: decode, solve: solve, rows: rows, bestPath: bestPath, walk: walk,
          itemsOf: itemsOf, flagOf: flagOf, baseline: baseline, points: points, selfCheck: selfCheck};
})();
if (typeof module !== "undefined") module.exports = ExplorerCore;

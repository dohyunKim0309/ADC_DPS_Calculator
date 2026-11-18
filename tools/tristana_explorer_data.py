# -*- coding: utf-8 -*-
"""트리스타나 타이밍별 결정 탐색기 데이터 — `docs/reports/tristana_explorer.json`.

실행: `python -m tools.tristana_explorer_data [출력경로]`  (repo 루트)
      `python -m tools.tristana_explorer_data --verify`  (DP 점수 == receding greedy 검사)

유나라 탐색기(`tools/yunara_explorer_data.py`)와 같은 점수식·전개 규칙을 쓴다:
  · score = γ-할인 마지널 DPG 합(하프 √γ, 코어 γ) — 집합 단위 DP 로 계산.
  · 순위 1차 mDPG, 0.5% 동률이면 score.
  · 전개 = mDPG·score·m생존 각 상위 3 ∪ 슬롯 고정(PINNED_BY_SLOT) ∪ **메타 빌드 경로**.
다른 점:
  · 시나리오 축 = **시작 패키지 4종**(ADC_PACKAGES_VIABLE). 트리스타나는 단일 대상만 본다
    (사용자 확정 2026-11-19 — 적 수 축 없음).
  · 메타 빌드 2종(윤탈/크라켄-나보리-무한-도미닉)은 순위와 무관하게 경로 전체를 전개해
    탐색기에서 끝까지 눌러 볼 수 있게 한다(FORCED_PATHS).
"""
import json
import sys
from math import sqrt

from adc_sim.champion import Tristana
from adc_sim.data.items_data import pen_rule_ok
from adc_sim.simulations import ehp as EHP, receding, tristana as T
from adc_sim.simulations.target_archetypes import TARGET_ARCHETYPES

SPEC = T.build_spec()
GAMMA = T.GAMMA
HORIZON = T.HORIZON
MAIN_TOP_N = 3
MDPG_TIE_PCT = 0.5
SURV_AXES = ("physical", "magic", "true")

# 시나리오 = 패키지. 키는 리포트 스위치 id.
SCENARIOS = [("A", T.PACKAGES[0]), ("B", T.PACKAGES[1]), ("C", T.PACKAGES[2]), ("D", T.PACKAGES[3])]

# 슬롯 고정 전개 — 유나라·카이사 공통 목록에서 루난(단일 대상이라 무의미)만 뺐다.
PINNED_BY_SLOT = {
    1: ("c44",),
    3: ("terminus", "ldr"),
    4: ("terminus", "ldr"),
    5: ("terminus", "ldr"),
}
FORCED_PATHS = tuple(T.CONTROL_PATHS.values())

ITEM_KO = {
    "kraken": "크라켄", "yuntal25": "윤탈", "navori": "나보리", "ie": "무한", "ldr": "도미닉",
    "collector": "징수의총", "c44": "C44", "storm": "폭풍갈퀴", "pd": "유령무희", "runaan": "루난",
    "guinsoo": "구인수", "bot": "몰왕검", "terminus": "경계", "statikk": "스태틱", "mortal": "필멸자",
}

COPY = {
    "champion": "트리스타나",
    "title": "트리스타나 코어 결정 탐색기",
    "lede": "지금까지 산 코어에서 다음 한 칸으로 뭘 올릴지, 상대 타깃과 시작 패키지별로 후보 전부의 점수를 비교한다.",
    "scenario_label": "시작 패키지",
    "scenarios": {
        "A": {"label": "도란검·광전사·핏빛길", "note": "피흡은 룬, 공속은 신발."},
        "B": {"label": "도란활·탐욕·민첩함", "note": "피흡은 신발, 공속은 도란활과 룬(18%)."},
        "C": {"label": "도란활·탐욕·핏빛길", "note": "피흡을 신발과 룬 양쪽에서 — 공속 룬이 없다."},
        "D": {"label": "도란검·판금·핏빛길", "note": "방어 신발. 공속은 아이템에서만 나온다."},
    },
    "target_note": "여기 적힌 레벨·스탯은 상대 기준이다. 트리스타나 자신의 레벨은 아래 \"측정 방식\" 에 있다.",
    "method": [
        "트리스타나 레벨은 하프 8/10/12/14/16 · 완성 9/11/13/15/17, 스킬은 E 선마 → Q 차선마. "
        "DPS 는 같은 체력바를 2회 처치하는 지속딜(K=2), <b>단일 대상</b>. 룬은 치명적 속도 + 체력차 극복, "
        "파편은 공속 10% + 적응형 AD 5.4.",
        "Q(속사)는 쿨마다 켜고 E(폭발 화약)는 쿨마다 던진다. 평타 온힛마다 1스택, 4스택이면 즉시 폭발"
        "(구인수 팬텀히트는 2스택). <b>W·R 은 쓰지 않는다</b> — 이동기·마무리기로 본다.",
        "후보 풀은 AD 아이템 15종이며 관통 배타(방관·마관 각 1개)를 지킨다. 윤탈은 1~2코어에서만, "
        "1코어에는 도미닉·필멸자가 빠진다. 메타 빌드 두 경로(윤탈/크라켄-나보리-무한-도미닉)는 순위와 무관하게 "
        "끝까지 눌러 볼 수 있다.",
    ],
    "half_note": "<b>5코어 직전 하프는 재지 않는다</b>(유나라와 같은 규약).",
    "caveats": [
        "op.gg 실전 1위 시작(도란활·광전사·민첩함)은 피흡 소스가 없어 프로젝트 규칙상 빠졌다.",
        "전투가 몇 초라 Q 는 사실상 상시, E 는 한두 번 터진다. 나보리의 쿨감 가치는 긴 교전일수록 커지는데 이 모델은 그걸 덜 본다.",
        "징수의 총 처형(5%)은 미모델이라 저평가된다. 윤탈 치명타는 <b>구매 코어 0% → 다음 코어 25%</b> 가정이다.",
    ],
}


def _survivability(cache, items_tuple, tier):
    """세 축 (EHP + 피흡 환산) 평균 — 유나라 탐색기와 같은 정의."""
    level = T.CORE_LEVELS[max(1, min(5, tier))]
    pkg = cache.kw["package"]
    keys = [pkg["doran"], pkg["boots"]] + list(items_tuple)

    def factory(level):
        q, e = T.skill_levels(level)
        return Tristana(level=level, q_level=q, e_level=e)

    ehp_all = EHP.core_timing_ehp(factory, level, keys, yuntal_crit=0.25)
    surv = EHP.survivability(ehp_all, cache.healing(items_tuple))
    axes = {a: surv[a] for a in SURV_AXES}
    axes["mean"] = sum(axes.values()) / len(SURV_AXES)
    return axes


def _order_rows(rows):
    """1차 mDPG, 동률(0.5% 이내)일 때만 score."""
    if not rows:
        return rows
    best = max(r["mdpg"] for r in rows)
    if best <= 0:
        return sorted(rows, key=lambda r: -r["score"])
    cut = best * (1.0 - MDPG_TIE_PCT / 100.0)
    tied = sorted((r for r in rows if r["mdpg"] >= cut), key=lambda r: -r["score"])
    rest = sorted((r for r in rows if r["mdpg"] < cut), key=lambda r: -r["mdpg"])
    return tied + rest


def _main_items(rows, prefix):
    """전개 집합 = 세 지표 상위 N ∪ 슬롯 고정 ∪ 메타 경로의 다음 칸."""
    slot = len(prefix) + 1
    by_m = sorted(rows, key=lambda r: -r["mdpg"])[:MAIN_TOP_N]
    by_s = sorted(rows, key=lambda r: -r["score"])[:MAIN_TOP_N]
    by_v = sorted(rows, key=lambda r: -r["msurv"])[:MAIN_TOP_N]
    here = {r["item"] for r in rows}
    pinned = {k for k in PINNED_BY_SLOT.get(slot, ()) if k in here}
    forced = {p[len(prefix)] for p in FORCED_PATHS
              if len(p) > len(prefix) and tuple(p[:len(prefix)]) == tuple(prefix) and p[len(prefix)] in here}
    return ({r["item"] for r in by_m} | {r["item"] for r in by_s}
            | {r["item"] for r in by_v} | pinned | forced)


def _legal_next(prefix):
    slot = len(prefix) + 1
    if slot > HORIZON:
        return []
    return [k for k in T.CANDIDATES_BY_SLOT[slot]
            if k not in prefix and pen_rule_ok(tuple(prefix) + (k,))]


def _marginal(cache, prefix, item):
    """(하프 항, 완성 항, 완성 dps/gold, 하프 dps/gold) — 직전 상태 대비 마지널 DPG."""
    depth = len(prefix)
    d_prev, g_prev = cache.sim(tuple(prefix)) if prefix else (0.0, 0.0)
    half_dps = half_gold = None
    h_term = 0.0
    if receding.half_enabled_for_slot(SPEC, depth + 1):
        half_dps, half_gold, _ = receding.select_half(SPEC, cache, tuple(prefix), item)
        d_gold = half_gold - g_prev
        if d_gold > 0:
            h_term = (half_dps - d_prev) / (d_gold / 1000.0)
        d_prev, g_prev = max(d_prev, half_dps), max(g_prev, half_gold)
    full_dps, full_gold = cache.sim(tuple(prefix) + (item,))
    d_gold = full_gold - g_prev
    f_term = (full_dps - d_prev) / (d_gold / 1000.0) if d_gold > 0 else 0.0
    return h_term, f_term, full_dps, full_gold, half_dps, half_gold


class Explorer:
    """노드별 후보 점수를 만드는 집합 단위 DP (유나라 탐색기와 같은 식)."""

    def __init__(self, cache, gamma=GAMMA):
        self.cache = cache
        self.gamma = gamma
        self.root_gamma = sqrt(gamma)
        self._v = {}
        self._cand = {}

    @staticmethod
    def _key(prefix):
        return tuple(sorted(prefix)), bool(prefix) and prefix[-1] == "yuntal25"

    def candidates(self, prefix):
        key = self._key(prefix)
        if key in self._cand:
            return self._cand[key]
        prev_dps, prev_gold = self.cache.sim(tuple(prefix)) if prefix else (0.0, 0.0)
        prev_surv = _survivability(self.cache, tuple(prefix), len(prefix))["mean"] if prefix else 0.0
        rows = []
        for item in _legal_next(prefix):
            h, f, dps, gold, h_dps, h_gold = _marginal(self.cache, prefix, item)
            score = h + self.root_gamma * f + self.gamma * self.value(tuple(prefix) + (item,))
            cost, ddps = gold - prev_gold, dps - prev_dps
            surv = _survivability(self.cache, tuple(prefix) + (item,), len(prefix) + 1)
            dsurv = surv["mean"] - prev_surv
            rows.append({
                "surv": surv["mean"], "surv_p": surv["physical"], "surv_m": surv["magic"],
                "surv_t": surv["true"], "dsurv": dsurv,
                "msurv": (dsurv / (cost / 1000.0)) if cost > 0 else 0.0,
                "item": item, "score": score, "gold": gold, "dps": dps,
                "cost": cost, "ddps": ddps,
                "mdpg": (ddps / (cost / 1000.0)) if cost > 0 else 0.0,
                "half_dps": h_dps, "half_gold": h_gold,
            })
        rows = _order_rows(rows)
        self._cand[key] = rows
        return rows

    def value(self, prefix):
        if len(prefix) >= HORIZON:
            return 0.0
        key = self._key(prefix)
        if key in self._v:
            return self._v[key]
        self._v[key] = 0.0
        best = 0.0
        for item in _legal_next(prefix):
            h, f, _d, _g, _hd, _hg = _marginal(self.cache, prefix, item)
            best = max(best, h + self.root_gamma * f + self.gamma * self.value(tuple(prefix) + (item,)))
        self._v[key] = best
        return best

    def walk(self, prefix=(), out=None):
        out = {} if out is None else out
        node_id = "-".join(prefix)
        if node_id in out:
            return out
        rows = self.candidates(prefix)
        if not rows:
            return out
        best_m = max(r["mdpg"] for r in rows) or 0.0
        main = _main_items(rows, prefix)
        out[node_id] = {
            r["item"]: {
                "score": round(r["score"], 2), "gold": r["gold"], "dps": round(r["dps"], 1),
                "cost": r["cost"], "ddps": round(r["ddps"], 1), "mdpg": round(r["mdpg"], 1),
                "surv": round(r["surv"], 1), "surv_p": round(r["surv_p"], 1),
                "surv_m": round(r["surv_m"], 1), "msurv": round(r["msurv"], 1),
                "half_dps": round(r["half_dps"], 1) if r["half_dps"] else None,
                "half_gold": int(r["half_gold"]) if r["half_gold"] else None,
                "rel": round(100.0 * (r["mdpg"] / best_m - 1.0), 1) if best_m else 0.0,
                "tier": "main" if r["item"] in main else "minor",
            }
            for r in rows
        }
        for r in rows:
            if r["item"] in main:
                self.walk(tuple(prefix) + (r["item"],), out)
        return out


def verify(archetype="bruiser", scen="A"):
    """receding greedy(순열 전수)와 1코어 후보 score 가 같은지."""
    T.set_target_archetype(archetype)
    cache = T.SimCache(dict(SCENARIOS)[scen])
    ref = receding.solve(SPEC, cache)
    ref_alts = {a["item"]: a["score"] for a in ref["steps"][0]["alternatives"]}
    mine = {r["item"]: r["score"] for r in Explorer(cache).candidates(())}
    ok = True
    for item, score in sorted(ref_alts.items(), key=lambda kv: -kv[1]):
        delta = mine[item] - score
        ok &= abs(delta) < 1e-6
        print(f"   {'OK ' if abs(delta) < 1e-6 else 'DIFF'} {item:<10} greedy {score:9.3f}  dp {mine[item]:9.3f}")
    print("[verify]", "일치" if ok else "불일치")
    return ok


def build():
    out = {
        "meta": {
            "gamma": GAMMA, "horizon": HORIZON, "main_top_n": MAIN_TOP_N,
            "package": "시나리오 스위치(4종)",
            "shard": "공속10% + 적응형AD 5.4",
            "rune": "치명적 속도 + 체력차 극복",
            "order": f"1차 mDPG, 차이 {MDPG_TIE_PCT}% 안쪽이면 동률로 보고 score 로 세운다.",
            "expand": f"전개 = mDPG·score·생존성 각 상위 {MAIN_TOP_N} 의 합집합 ∪ 고정 ∪ 메타 빌드 경로",
            "surv": "생존성 = (물리 EHP + 마법 EHP + 체력)/3, 피흡은 축별 (100+저항)/100 배로 환산해 가산.",
            "pinned": {str(k): list(v) for k, v in PINNED_BY_SLOT.items()},
            "forced_paths": [list(p) for p in FORCED_PATHS],
            "mdpg_tie_pct": MDPG_TIE_PCT,
            "score": "γ-할인 마지널 DPG 합(하프 √γ, 코어 γ). 미래 코어까지 본 값. 하프는 점수에만 반영.",
            "mdpg": "이 한 칸의 마지널 DPG — (늘어난 DPS) / (이 칸에 쓴 골드/1000). 미래를 보지 않는 즉시 효율.",
        },
        "copy": COPY,
        "items": ITEM_KO,
        "archetypes": [{"id": k, "label": v["label"], "desc": v["desc"],
                        "tiers": {str(t): list(s) for t, s in v["tiers"].items()}}
                       for k, v in TARGET_ARCHETYPES.items()],
        "scenarios": [s for s, _ in SCENARIOS],
        "nodes": {},
    }
    for arch in TARGET_ARCHETYPES:
        T.set_target_archetype(arch)
        for scen, pkg in SCENARIOS:
            nodes = Explorer(T.SimCache(pkg)).walk()
            out["nodes"][f"{arch}|{scen}"] = nodes
            print(f"  done {arch}/{scen}: 노드 {len(nodes)}", flush=True)
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--verify" in args:
        raise SystemExit(0 if verify() else 1)
    dest = args[0] if args else "docs/reports/tristana_explorer.json"
    data = build()
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print(f"saved -> {dest}  (상황 {len(data['nodes'])} · 노드 {sum(len(v) for v in data['nodes'].values())})")

# -*- coding: utf-8 -*-
"""유나라 탐색기 v2 데이터 — 전체 상태표. `docs/reports/yunara_table.json`.

실행(repo 루트):
    python -m tools.yunara_state_table [출력경로]      # 24상황 표 생성(수 분)
    python -m tools.yunara_state_table --verify        # 점수식이 원본 엔진과 같은지 검사

옛 도구(`_to_delete/yunara_explorer_data.py`)는 "상위 몇 개만 전개한 노드 표"를 냈다. 이 도구는
**합법 구매 순서로 도달 가능한 상태 전부**(상황당 10,261개 — 2026-12-15 존야 추가 전 7,496개)의 DPS·골드·생존성과, 전이마다
하프(하위템 구간) 값을 통째로 낸다. score·추천 경로·기준선·곡선은 전부 이 표에서 계산된다 —
리포트 페이지(`docs/reports/explorer_core.js`)가 같은 식을 브라우저에서 돌리므로 독자가 γ 를
바꿀 수 있고, 모든 후보를 5코어까지 눌러 볼 수 있다.

── 상태와 전이 ───────────────────────────────────────────────────────────────
· 상태 = (아이템 비트마스크, ylast). ylast = "마지막에 산 코어가 윤탈인가" — 윤탈은 구매 코어와
  그 뒤 코어의 치명타 가정이 달라 같은 집합이라도 DPS 가 갈린다(`SimCache._key` 와 같은 규약).
· 루트(아무것도 안 산 상태)의 DPS·골드는 0 이다. 점수식이 1코어에서 (0, 0) 에서 출발하는
  기존 규약 그대로다(시작 아이템 값은 1코어 쪽 골드에 들어 있다).
· 전이 = 상태 → 다음 아이템. 하프가 있으면 (하프 DPS, 하프 누적 골드, 하위템 구성)을 싣는다.

── 점수식 (`receding.score_combo` 와 동일, `--verify` 가 대조) ────────────────
    prev = (d, g)
    h = (hd − d) / ((hg − g)/1000)            # 하프가 있고 분모 > 0 일 때, 아니면 0
    prev = (max(d, hd), max(g, hg))           # 하프가 있을 때
    f = (d' − prev.d) / ((g' − prev.g)/1000)  # 분모 > 0 일 때, 아니면 0
    score(S, x) = h + √γ·f + γ·V(S+x),   V(S) = max_x score(S, x)   (전이 없으면 0)

── 기준선 ────────────────────────────────────────────────────────────────────
기준선(N) = 크기 N 인 상태 중 DPS 최대(동점이면 골드가 적은 쪽). "N코어 시점에 가능한 가장 센
N개 조합"이다. γ 와 무관하고 골드를 보지 않는다(사용자 확정 2026-12-14).

── 파이썬 ↔ JS 일치 ─────────────────────────────────────────────────────────
`check` 블록에 **내보낸(반올림된) 표로 다시 계산한** 1코어 score·추천 경로·기준선을 싣는다.
`tests/test_yunara_table.py` 가 파이썬으로, `tests/test_explorer_core_js.py` 가 node 로 대조하고,
페이지도 로드 시 같은 비교를 한다.
"""
import json
import sys
from collections import namedtuple
from datetime import datetime, timezone
from math import sqrt

from adc_sim.champion import Yunara
from adc_sim.data import items_data
from adc_sim.data.items_data import ADC_PACKAGES_VIABLE, pen_rule_ok
from adc_sim.simulations import ehp as EHP, receding, yunara as Y
from adc_sim.simulations.target_archetypes import TARGET_ARCHETYPES
from adc_sim.simulations.yunara import (
    CANDIDATES_BY_SLOT, CORE_POOL, GAMMA, HORIZON, MixedSimCache, SHARD_SCENARIOS, SimCache,
    build_spec,
)

from tools.build_explorer_report import source_fingerprint

SPEC = build_spec()

# 아이템 번호 = 이 목록의 인덱스. 비트마스크 = 1 << 번호.
ITEM_KEYS = list(CORE_POOL)
YUNTAL = ITEM_KEYS.index("yuntal25")
ITEM_KO = {
    "kraken": "크라켄", "yuntal25": "윤탈", "runaan": "루난", "ie": "무한", "ldr": "도미닉",
    "c44": "C44", "pd": "유령무희", "guinsoo": "구인수", "terminus": "경계", "bot": "몰왕검",
    "storm": "폭풍갈퀴", "statikk": "스태틱", "nashor": "내셔", "shadowflame": "그림자불꽃",
    "rabadon": "라바돈", "void": "공허", "mortal": "필멸자", "zhonya": "존야",
}

_BY_LABEL = {p["label"]: p for p in ADC_PACKAGES_VIABLE}
# 리포트의 시작 패키지 스위치 — 사용자 확정 2026-12-14.
PACKAGES = [
    {"id": "B", "label": "도란활 + 탐욕의 군화 + 민첩함", "short": "탐욕의 군화 · 민첩함", "pkg": _BY_LABEL["Bow+Glut"]},
    {"id": "E", "label": "도란활 + 광전사 + 핏빛길", "short": "광전사 · 핏빛길", "pkg": _BY_LABEL["Bow+Zerk"]},
]
SHARD = SHARD_SCENARIOS["AS10%+AD5.4"]
SCENARIOS = [("tc1", 1), ("tc2", 2), ("tc3", 3), ("mix", None)]   # None = 적 1:2:3 = 1:1:1 혼합
CHECK_GAMMAS = ("0.3", "0.7", "0.9")
SURV_AXES = ("physical", "magic", "true")      # 물리 : 마법 : 체력 = 1:1:1 (사용자 확정 2026-09-28)

GAMMA_MIN, GAMMA_MAX, GAMMA_STEP = 0.30, 1.00, 0.05
TIE_PCT = 1.0             # score 가 1위와 이 % 안쪽이면 "동률권" 표시(K=2 잡음 ±2%p 감안)

# 곡선 비교용 고정 경로 — 추천과 나란히 놓고 볼 "기존 메타" 두 개.
REFERENCE_BUILDS = [
    {"id": "meta_krk", "label": "기존 메타", "path": ["kraken", "runaan", "ie", "ldr", "c44"]},
    {"id": "meta_yun", "label": "기존 메타", "path": ["yuntal25", "runaan", "ie", "ldr", "c44"]},
]

# 공용 템플릿이 그대로 쓰는 챔피언별 문구 — 템플릿에는 챔피언 이름이 없다.
COPY = {
    "champion": "유나라",
    "title": "유나라 코어 결정 탐색기",
    "lede": "상대 타깃·교전 적 수·시작 패키지·γ 를 고르면, 추천 경로와 각 코어 시점 최강 조합 대비 손해를 보여 준다.",
    "scenario_label": "교전 적 수",
    "package_label": "시작 패키지 — 도란활 +",
    "scenarios": {
        "tc1": {"label": "적 1명", "note": "순수 단일 대상. 솔로킬·사이드 구도."},
        "tc2": {"label": "적 2명", "note": "둘이 붙은 교전. 크라켄 처형 가속과 루난 확산이 살아난다."},
        "tc3": {"label": "적 3명", "note": "루난 서브타겟 캡(2명)이 꽉 차는 한타 전제."},
        "mix": {"label": "혼합 1:1:1", "note": "적 1·2·3명을 같은 비중으로 섞은 통합 지표."},
    },
    "target_note": "여기 적힌 레벨·스탯은 상대 기준이다. 유나라 자신의 레벨은 아래 \"측정 방식\" 에 있다.",
    "method": [
        "유나라 레벨은 하프 8/10/12/14/16 · 완성 9/11/13/15/17. DPS 는 같은 체력바를 2회 처치하는 지속딜(K=2). "
        "시작 아이템은 위 스위치의 두 패키지, 룬은 치명적 속도 + 체력차 극복, 파편은 공속 10% + 적응형 AD 5.4.",
        "후보 풀은 18종이며 관통 배타(방관·마관 각 1개)를 지킨다. 윤탈은 1~2코어에서만 살 수 있고, "
        "1코어에는 라바돈·존야·그림자불꽃·공허·도미닉·필멸자가 빠져 12종만 뜬다.",
    ],
    "half_note": "<b>5코어 직전 하프는 재지 않는다</b>(아이템 칸이 모자라 계획대로 사기 어렵고 가중도 가장 낮다).",
    # 상태 플래그(ylast = 윤탈을 방금 산 코어) 칸에 붙는 표식과 그 설명 — 템플릿은 이름을 모른다.
    "flag_label": "윤탈 가정",
    "flag_note": "윤탈 구매 코어 치확 0% 가정 — 다음 코어부터 25%",
    "flag_early": "윤탈 먼저",
    "flag_early_note": "윤탈을 앞 코어에서 먼저 산 순서 — 치확 25% 가 적용된 값",
    "caveats": [
        "적 2·3 값은 <b>메인 타깃에 꽂히는 DPS</b>다. 루난 볼트가 서브 타깃에 준 피해는 집계하지 않고, "
        "Q 확산이 메인으로 되돌린 분량만 더한다.",
        "윤탈 치명타는 <b>구매 코어 0% → 다음 코어 25%</b> 가정이다. 윤탈을 산 직후 칸의 손해는 이 가정에서 나온다.",
        "기준선은 <b>그 시점 DPS 만</b> 본다. 비싼 조합이 유리하므로 누적 골드를 같이 볼 것.",
    ],
}

Trans = namedtuple("Trans", "item to half_dps half_gold comps")


class Model:
    """계산용 상태표 — 상태는 (크기, 키) 오름차순이라 뒤에서 앞으로 한 번 훑으면 DP 가 끝난다."""

    def __init__(self, states, trans, yuntal):
        self.states = sorted(states, key=lambda s: (_size(s[0]), s[0] * 2 + s[1]))
        self.index = {s: i for i, s in enumerate(self.states)}
        self.dps = [states[s][0] for s in self.states]
        self.gold = [states[s][1] for s in self.states]
        self.surv = [states[s][2] for s in self.states]
        self.yuntal = yuntal
        self.horizon = max(_size(s[0]) for s in self.states)
        self.trans = [[] for _ in self.states]
        for (state, item) in sorted(trans, key=lambda k: (self.index[k[0]], k[1])):
            half = trans[(state, item)]
            to = self.index[(state[0] | (1 << item), 1 if item == yuntal else 0)]
            hd, hg, comps = half if half else (None, None, None)
            self.trans[self.index[state]].append(Trans(item, to, hd, hg, comps))


def _size(mask):
    return bin(mask).count("1")


def encode(raw, comps=None):
    """원시 표 → 열 형식(정수 배열). DPS 는 ×10 정수로 반올림한다.

    raw: {"states": {(mask, ylast): (dps, gold, surv)},
          "trans": {((mask, ylast), item): (half_dps, half_gold, 구성) | None},
          "yuntal": 윤탈 아이템 번호(없으면 생략)}.
    comps: 하위템 구성 공유 목록 — 여러 상황이 같은 번호를 쓰게 밖에서 넘긴다.
    """
    comps = [] if comps is None else comps
    model = Model(raw["states"], raw["trans"], raw.get("yuntal", -1))
    out = {"y": model.yuntal, "m": [], "d": [], "g": [], "v": [], "n": [],
           "ti": [], "th": [], "tg": [], "tc": []}
    for i, (mask, ylast) in enumerate(model.states):
        out["m"].append(mask * 2 + ylast)
        out["d"].append(int(round(model.dps[i] * 10)))
        out["g"].append(int(round(model.gold[i])))
        out["v"].append(int(round(model.surv[i])))
        out["n"].append(len(model.trans[i]))
        for t in model.trans[i]:
            out["ti"].append(t.item)
            if t.half_dps is None:
                out["th"].append(-1); out["tg"].append(-1); out["tc"].append(-1)
                continue
            names = list(t.comps)
            if names not in comps:
                comps.append(names)
            out["th"].append(int(round(t.half_dps * 10)))
            out["tg"].append(int(round(t.half_gold)))
            out["tc"].append(comps.index(names))
    return out


def decode(table):
    """열 형식 → Model. 값은 내보낸 그대로(반올림된) 것이라 JS 와 같은 수를 본다."""
    states, trans, pos = {}, {}, 0
    keys = [(m // 2, m % 2) for m in table["m"]]
    for i, key in enumerate(keys):
        states[key] = (table["d"][i] / 10.0, table["g"][i], table["v"][i])
        for _ in range(table["n"][i]):
            half = None
            if table["th"][pos] >= 0:
                half = (table["th"][pos] / 10.0, table["tg"][pos], table["tc"][pos])
            trans[(key, table["ti"][pos])] = half
            pos += 1
    return Model(states, trans, table.get("y", -1))


def _terms(model, state, t):
    """전이 하나의 (하프 항 h, 완성 항 f) — 직전 상태 대비 마지널 DPG."""
    d, g = model.dps[state], model.gold[state]
    h = 0.0
    if t.half_dps is not None:
        if t.half_gold - g > 0:
            h = (t.half_dps - d) / ((t.half_gold - g) / 1000.0)
        d, g = max(d, t.half_dps), max(g, t.half_gold)
    dg = model.gold[t.to] - g
    f = (model.dps[t.to] - d) / (dg / 1000.0) if dg > 0 else 0.0
    return h, f


def solve(model, gamma, item_keys=None):
    """벨만 역방향 한 번. 반환 {"V", "root": {아이템: score}, "path": [아이템, …]}.

    추천 경로는 루트에서 매 칸 score 최대(동점이면 아이템 번호가 작은 쪽)를 따라간다.
    """
    name = (lambda i: item_keys[i]) if item_keys else (lambda i: i)
    root_g = sqrt(gamma)
    V = [0.0] * len(model.states)
    best = [None] * len(model.states)
    q = [None] * len(model.states)
    for s in range(len(model.states) - 1, -1, -1):
        scores = []
        for t in model.trans[s]:
            h, f = _terms(model, s, t)
            scores.append(h + root_g * f + gamma * V[t.to])
        q[s] = scores
        for t, score in zip(model.trans[s], scores):
            if best[s] is None or score > V[s]:
                V[s], best[s] = score, t
    path, s = [], 0
    while best[s] is not None:
        path.append(name(best[s].item))
        s = best[s].to
    return {"V": V, "root": {name(t.item): sc for t, sc in zip(model.trans[0], q[0])}, "path": path}


def baseline(model, item_keys=None):
    """N코어 시점 최강 조합(N = 1..horizon) — DPS 최대, 동점이면 골드가 적은 쪽."""
    name = (lambda i: item_keys[i]) if item_keys else (lambda i: i)
    out = []
    for n in range(1, model.horizon + 1):
        cand = [i for i, (mask, _y) in enumerate(model.states) if _size(mask) == n]
        i = min(cand, key=lambda k: (-model.dps[k], model.gold[k], k))
        mask = model.states[i][0]
        out.append({"dps": model.dps[i], "gold": model.gold[i],
                    "set": [name(b) for b in range(mask.bit_length()) if mask >> b & 1]})
    return out


# ── 시뮬에서 표 모으기 ───────────────────────────────────────────────────────

def _legal_next(prefix):
    """다음 칸에서 살 수 있는 아이템 — 슬롯 제약 + 미보유 + 관통 배타."""
    slot = len(prefix) + 1
    if slot > HORIZON:
        return []
    return [k for k in CANDIDATES_BY_SLOT[slot]
            if k not in prefix and pen_rule_ok(tuple(prefix) + (k,))]


def _survivability(cache, package, prefix):
    """생존성 = 세 축 (EHP + 피흡 환산)의 평균 — 옛 탐색기 도구와 같은 정의.

    루트(prefix 가 빈 상태)는 시작 아이템만 든 1코어 레벨 스냅샷의 EHP 이고 회복은 0 으로 본다.
    경계의 빛 스택은 ehp 모듈 기본값대로 풀스택 [H-EHP-TERMINUS-1].
    """
    cfg = Y.CORE_YUNARA_LEVELS[max(1, min(5, len(prefix)))]
    keys = [k for k in (package["doran"], package["boots"]) if k] + list(prefix)
    ehp_all = EHP.core_timing_ehp(
        lambda level: Yunara(level=level, q_level=cfg["q_level"],
                             w_level=cfg["w_level"], r_level=cfg["r_level"]),
        cfg["level"], keys, yuntal_crit=0.25)
    surv = EHP.survivability(ehp_all, cache.healing(tuple(prefix)) if prefix else 0.0)
    return sum(surv[a] for a in SURV_AXES) / len(SURV_AXES)


def collect(cache, package):
    """캐시(=한 상황)에서 도달 가능한 상태 전부와 전이를 모은다 — 반올림 전 원시 표."""
    states, trans = {}, {}

    def visit(prefix):
        mask = sum(1 << ITEM_KEYS.index(k) for k in prefix)
        key = (mask, 1 if prefix and prefix[-1] == "yuntal25" else 0)
        if key in states:
            return key
        dps, gold = cache.sim(tuple(prefix)) if prefix else (0.0, 0)
        states[key] = (dps, gold, _survivability(cache, package, prefix))
        for item in _legal_next(prefix):
            half = None
            if receding.half_enabled_for_slot(SPEC, len(prefix) + 1):
                hd, hg, comps = receding.select_half(SPEC, cache, tuple(prefix), item)
                if comps:                       # 하위템 후보가 없으면 하프 없는 전이로 둔다
                    half = (hd, hg, tuple(comps))
            trans[(key, ITEM_KEYS.index(item))] = half
            visit(tuple(prefix) + (item,))
        return key

    visit(())
    return {"states": states, "trans": trans, "yuntal": YUNTAL}


def _memoize_half(sim_cache):
    """SimCache.sim_half 를 인스턴스 단위로 메모한다.

    혼합 상황은 적 수별 하프를 다시 부르는데 SimCache 는 하프를 캐시하지 않는다. 클래스는
    고치지 않고 이 도구 안에서만 감싼다(값은 그대로, 중복 시뮬만 줄인다).
    """
    inner, store = sim_cache.sim_half, {}

    def sim_half(done, nxt, comps):
        k = (tuple(sorted(done)), nxt, tuple(comps))
        if k not in store:
            store[k] = inner(done, nxt, comps)
        return store[k]

    sim_cache.sim_half = sim_half
    return sim_cache


def _caches(package):
    """적 1·2·3 캐시와, 그 셋을 재사용하는 혼합 캐시 — {시나리오: 캐시}."""
    by_tc = {tc: _memoize_half(SimCache(package, tc, SHARD)) for tc in (1, 2, 3)}
    out = {name: by_tc[tc] for name, tc in SCENARIOS if tc is not None}
    out["mix"] = MixedSimCache(package, shards=SHARD, caches=by_tc)
    return out


def _check(table):
    """내보낸(반올림된) 표로 다시 계산한 검산값 — 파이썬·JS 가 이 값과 대조된다."""
    model = decode(table)
    out = {}
    for g in CHECK_GAMMAS:
        sol = solve(model, float(g), item_keys=ITEM_KEYS)
        out[g] = {"root": sol["root"], "path": sol["path"]}
    out["baseline"] = baseline(model, item_keys=ITEM_KEYS)
    return out


def build():
    """24상황(패키지 2 × 타깃 3 × 적 수 4) 전체 JSON."""
    comps = []
    out = {
        "meta": {
            "patch": items_data.PATCH, "gamma": GAMMA, "gamma_min": GAMMA_MIN,
            "gamma_max": GAMMA_MAX, "gamma_step": GAMMA_STEP, "horizon": HORIZON,
            "tie_pct": TIE_PCT,
            "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "shard": "공속10% + 적응형AD 5.4", "rune": "치명적 속도 + 체력차 극복",
            # 이 데이터를 만든 시뮬 소스의 지문 — 빌드가 지금 코드와 비교해 낡은 데이터를 막는다.
            "source": source_fingerprint(("tools/yunara_state_table.py",)),
        },
        "copy": COPY,
        "items": [{"key": k, "ko": ITEM_KO[k]} for k in ITEM_KEYS],
        "archetypes": [{"id": k, "label": v["label"], "desc": v["desc"],
                        "tiers": {str(t): list(s) for t, s in v["tiers"].items()}}
                       for k, v in TARGET_ARCHETYPES.items()],
        "scenarios": [s for s, _ in SCENARIOS],
        "packages": [{"id": p["id"], "label": p["label"], "short": p["short"]} for p in PACKAGES],
        "reference_builds": REFERENCE_BUILDS,
        "comps": comps,
        "tables": {},
        "check": {},
    }
    for arch in TARGET_ARCHETYPES:
        Y.set_target_archetype(arch)
        for pack in PACKAGES:
            for scen, cache in _caches(pack["pkg"]).items():
                name = f"{pack['id']}|{arch}|{scen}"
                table = encode(collect(cache, pack["pkg"]), comps)
                out["tables"][name] = table
                out["check"][name] = _check(table)
                print(f"  done {name}: 상태 {len(table['m'])} · 전이 {len(table['ti'])}", flush=True)
    return out


def verify(archetype="bruiser", tc=2):
    """반올림 전 표의 DP 가 원본 엔진(`receding.solve`, 순열 전수)과 1코어 score 가 같은지."""
    Y.set_target_archetype(archetype)
    package = PACKAGES[0]["pkg"]
    cache = SimCache(package, tc, SHARD)
    raw = collect(cache, package)
    mine = solve(Model(raw["states"], raw["trans"], raw["yuntal"]), SPEC.gamma,
                 item_keys=ITEM_KEYS)["root"]
    ref = receding.solve(SPEC, cache)
    ref_alts = {a["item"]: a["score"] for a in ref["steps"][0]["alternatives"]}
    print(f"[verify] {archetype}/tc{tc} γ={SPEC.gamma} — 원본 1코어 {ref['trajectory'][0]}")
    ok = bool(ref_alts)
    for item, score in sorted(ref_alts.items(), key=lambda kv: -kv[1]):
        delta = mine[item] - score
        ok &= abs(delta) < 1e-6
        print(f"   {'OK  ' if abs(delta) < 1e-6 else 'DIFF'} {item:<10} 원본 {score:9.3f}  표 {mine[item]:9.3f}  Δ{delta:+.6f}")
    print("[verify]", "일치" if ok else "불일치 — 점수식 재확인 필요")
    return ok


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--verify" in args:
        raise SystemExit(0 if verify() else 1)
    dest = args[0] if args else "docs/reports/yunara_table.json"
    data = build()
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
    with open(dest, "w", encoding="utf-8") as f:
        f.write(text)
    states = sum(len(t["m"]) for t in data["tables"].values())
    print(f"saved -> {dest}  (상황 {len(data['tables'])} · 상태 {states} · {len(text.encode('utf-8')) / 1e6:.1f}MB)")

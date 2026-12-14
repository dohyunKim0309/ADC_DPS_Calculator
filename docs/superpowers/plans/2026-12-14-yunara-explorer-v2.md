# 유나라 코어 결정 탐색기 v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 유나라 리포트를 "score 단일 지표 + γ 슬라이더 + 시점별 최강 조합 기준선 + 갈래가 보이는 트리"로 다시 만들고, 루난 0.60 수치로 재생성해 기존 Artifact URL 에 올린다.

**Architecture:** 파이썬 도구가 상황마다 합법 상태 전부(약 7,496개)의 DPS·골드·생존성과 전이별 하프 값을 표로 내보낸다. 페이지는 그 표 위에서 같은 벨만 식을 JS 로 돌려 score·추천 경로·기준선·곡선을 즉석 계산한다. 계산부는 DOM 없는 독립 JS 파일이라 node 로 파이썬 기준값과 대조한다.

**Tech Stack:** Python 3.10(`.venv/bin/python`, 표준 라이브러리만), 바닐라 JS(ES2017, 라이브러리 없음), node(테스트 전용), pytest.

**Spec:** `docs/superpowers/specs/2026-12-14-yunara-explorer-v2-design.md`

## Global Constraints

- 실행은 항상 repo 루트에서 `.venv/bin/python -m …`. 시스템 `python3` 금지.
- **Add Before Replace**: `tools/yunara_explorer_data.py`, `tools/yunara_report_data.py`, `docs/reports/explorer.template.html`, `docs/reports/yunara_curves.json`, `tests/test_explorer_pins.py` 는 수정·삭제하지 않는다(카이사가 계속 쓴다).
- `adc_sim/engine.py`, `adc_sim/simulations/receding.py` 는 건드리지 않는다.
- 템플릿에 챔피언 이름·문구를 넣지 않는다. 전부 데이터의 `copy` 블록에서 온다.
- 새·수정 함수에는 목적을 적은 docstring 또는 주석(AGENTS.md §5-7). 가설은 `[Hypothesis]` 표기.
- 기본 γ = 0.7, γ 슬라이더 0.30~1.00(0.05 단위), 동률권 폭 1.0%.
- 배포 HTML ≤ 8MB. 데이터는 gzip + base64 로 임베드한다.
- 커밋 메시지에 `Co-Authored-By` 등 attribution 을 넣지 않는다. **커밋·푸시는 사용자가 요청할 때만** 한다 — 실행 중에는 작업 브랜치 `feat/yunara-explorer-v2` 에 변경만 쌓는다.
- `.idea/` 를 추적하던 옛 커밋으로 `git checkout` 하지 않는다.

## Review Focus

1. **데이터가 없거나 낡은 채로 빌드** — `yunara_table.json` 이 없으면 빌드가 "먼저 `python -m tools.yunara_state_table` 을 돌릴 것"이라는 메시지로 끝나야 한다(트레이스백 금지). → Task 5.
2. **파이썬과 JS 의 점수가 어긋남** — 페이지가 로드 시 `check` 와 비교해 상단 경고를 띄우고, node 테스트가 같은 비교를 한다. → Task 4.
3. **후보가 하나도 없는 상태(5코어 도달, 관통 배타로 막힌 칸)** — 트리·후보 표가 빈 목록을 "다섯 코어를 다 채웠다" 로 보여야 하고 JS 가 예외를 내지 않아야 한다. → Task 4(코어), Task 6(화면).
4. **γ 를 끝값(0.30, 1.00)으로 옮김** — 고른 경로는 유지되고 추천 경로·score 만 바뀐다. NaN·빈 화면 없음. → Task 4.
5. **`DecompressionStream` 이 없는 브라우저** — 빈 화면 대신 "이 브라우저는 압축 해제를 지원하지 않는다" 안내가 보인다. → Task 5.

---

## 파일 구조

| 파일 | 역할 | 상태 |
|---|---|---|
| `adc_sim/champion.py` | `RUNAAN_BOLT_AD_RATIO` | 수정(상수 1줄 + 주석) |
| `adc_sim/settings.py` | `RANKING_GAMMA_OVERRIDES` | 수정 |
| `adc_sim/data/items_data.py` | 패키지 E | 수정 |
| `adc_sim/simulations/yunara.py` | 핏빛길 피흡 인자 | 수정 |
| `tools/yunara_state_table.py` | 상태표 수집·인코딩·기준 DP·검산값 | 생성 |
| `docs/reports/explorer_core.js` | 순수 계산부(decode·solve·baseline·경로 점) | 생성 |
| `docs/reports/explorer_v2.template.html` | 화면(조건 바·결론·전체표·트리·곡선) | 생성 |
| `tools/build_explorer_report.py` | 챔피언별 템플릿 선택 + 코어 JS·gzip 임베드 | 수정 |
| `tests/test_yunara_table.py` | 도구 단위 테스트 + 배포 JSON 검산 | 생성 |
| `tests/test_explorer_core_js.py` | node 로 JS ↔ 파이썬 대조 | 생성 |
| `docs/reports/yunara_table.json` | 생성물(git 제외) | 생성물 |

---

### Task 1: 모델 상수 3건 (루난 0.60 · γ 0.7 · 패키지 E)

**Files:**
- Modify: `adc_sim/champion.py:18`, `adc_sim/settings.py:63-68`, `adc_sim/data/items_data.py:79-84`
- Modify: `tests/test_target_archetypes.py:99-103`, `tests/coach/test_reco_recommender.py:108-118`, `tests/test_ranking_scoring.py`
- Modify(재캡처): `tests/_baseline_dps.json` 및 깨지는 골든 값

**Interfaces:**
- Produces: `adc_sim.champion.RUNAAN_BOLT_AD_RATIO == 0.60`; `settings.discount_gamma("yunara") == 0.7`; `ADC_PACKAGES_VIABLE` 의 5번째 항목 `{"key": "E", "label": "Bow+Zerk", "doran": "doranbow", "boots": "berserker", "rune_as": 0.0, "bloodline_lifesteal": BLOODLINE_LIFESTEAL}`.

- [ ] **Step 1: 작업 브랜치** — `git switch -c feat/yunara-explorer-v2`

- [ ] **Step 2: 실패하는 테스트로 바꾼다**

`tests/test_target_archetypes.py::test_runaan_return_multipliers`:
```python
    assert RUNAAN_BOLT_AD_RATIO == 0.60        # 26.20 너프(0.65→0.60). CDragon 16.24 Items/3085 BoltDamage
    ...
    # 서브 1명 기준 기본딜 반환 = 18%
    assert RUNAAN_BOLT_AD_RATIO * YUNARA_Q_SPLASH_BASE_RETURN == pytest.approx(0.18)
```

`tests/test_ranking_scoring.py` 에 추가:
```python
def test_yunara_gamma_override_is_0_7():
    """유나라만 γ 0.7(사용자 확정 2026-12-14, score 단일 지표 전환). 나머지는 기본 0.8."""
    from adc_sim.settings import DEFAULT_DISCOUNT_GAMMA
    assert discount_gamma("yunara") == 0.7
    assert discount_gamma("kaisa") == DEFAULT_DISCOUNT_GAMMA == 0.8


def test_bow_zerk_package_is_viable():
    from adc_sim.data.items_data import ADC_PACKAGES_VIABLE, BLOODLINE_LIFESTEAL
    pkg = [p for p in ADC_PACKAGES_VIABLE if p["label"] == "Bow+Zerk"]
    assert pkg == [{"key": "E", "label": "Bow+Zerk", "doran": "doranbow", "boots": "berserker",
                    "rune_as": 0.0, "bloodline_lifesteal": BLOODLINE_LIFESTEAL}]
```

`tests/coach/test_reco_recommender.py::test_gamma_precedence`: 오버라이드 경로 검사는 `"kaisa"` 키에 0.6 을 임시로 넣어 하도록 바꾼다(유나라는 이제 상시 0.7 이라 구분이 안 된다). docstring 의 "지금 설정엔 예외가 없으므로" 문장을 현행에 맞게 고친다.

- [ ] **Step 3: 실패 확인** — `.venv/bin/python -m pytest tests/test_target_archetypes.py tests/test_ranking_scoring.py -q` → 위 세 테스트 FAIL.

- [ ] **Step 4: 상수 변경**
  - `champion.py`: `RUNAAN_BOLT_AD_RATIO = 0.60` + 주석 "26.20 너프 0.65→0.60, CDragon 16.24 `Items/3085` `BoltDamage` 확인 2026-12-14(사용자 확정)".
  - `settings.py`: `RANKING_GAMMA_OVERRIDES = {"yunara": 0.7}`. 기존 "지금은 예외 없음" 주석을 지우고, 근거 한 문단(스윕 결과: 시점별 최강 대비 평균 부족분 mDPG 1차 −6.8% / γ0.8 −4.1% / γ0.7 −2.9%; 순위 지표를 score 단일로 통합하면서 γ 가 다시 1차 손잡이가 됐다)을 적는다.
  - `items_data.py`: `ADC_PACKAGES_VIABLE` 끝에 E 항목 추가, 위 주석 "(4조합)" → "(5조합)".
  - `yunara.py:384` 주석("유나라만 0.7")은 이제 사실이라 그대로 둔다.

- [ ] **Step 5: 전체 테스트를 돌려 깨진 곳을 본다** — `.venv/bin/python -m pytest tests -q -x --deselect tests/test_explorer_pins.py`
  깨지는 것이 **루난 볼트 계수 또는 유나라 γ·패키지 수에서 온 값 변화**인지 하나씩 확인한 뒤에만 기대값을 재캡처한다(`.venv/bin/python -m tests.regression_snapshot --write` 는 `_baseline_dps.json` 전용). 원인이 다른 실패는 고치지 말고 멈춰서 보고한다.

- [ ] **Step 6: 통과 확인** — `.venv/bin/python -m pytest tests -q` → 전부 PASS(데이터 파일 없어서 skip 되는 것은 허용).

---

### Task 2: 핏빛길 피흡을 유나라 시뮬에 적용

**Files:**
- Modify: `adc_sim/simulations/yunara.py` (`simulate_yunara_core_path` 166행~, `simulate_yunara_half_tier` 561행~, `SimCache.__init__` 430행~)
- Test: `tests/test_yunara_bloodline.py` (생성)

**Interfaces:**
- Produces: `simulate_yunara_core_path(..., rune_lifesteal=0.0)`, `simulate_yunara_half_tier(..., rune_lifesteal=0.0)`. `SimCache(package, target_count, shards)` 가 `package.get("bloodline_lifesteal", 0.0)` 을 `rune_lifesteal` 로 넘긴다.

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_yunara_bloodline.py
"""핏빛길(생명력 흡수 6.75%)이 유나라 시뮬의 회복량에만 들어가고 DPS 는 그대로인지."""
import pytest
from adc_sim.data.items_data import ADC_PACKAGES_VIABLE, BLOODLINE_LIFESTEAL
from adc_sim.simulations.yunara import SHARD_SCENARIOS, SimCache, simulate_yunara_core_path

KW = dict(doran_key="doranbow", boots_key="berserker", rune_as_bonus=0.0, return_sustain=True)
PATH = ["kraken", "runaan"]


def test_bloodline_raises_healing_not_dps():
    dps0, gold0, sus0 = simulate_yunara_core_path(PATH, 2, **KW)
    dps1, gold1, sus1 = simulate_yunara_core_path(PATH, 2, rune_lifesteal=BLOODLINE_LIFESTEAL, **KW)
    assert dps1 == pytest.approx(dps0)
    assert gold1 == gold0
    assert sus1["total_healing"] > sus0["total_healing"] * 1.5


def test_simcache_passes_package_bloodline():
    shard = SHARD_SCENARIOS["AS10%+AD5.4"]
    by_label = {p["label"]: p for p in ADC_PACKAGES_VIABLE}
    zerk = SimCache(by_label["Bow+Zerk"], 1, shard)
    glut = SimCache(by_label["Bow+Glut"], 1, shard)
    assert zerk.kw["rune_lifesteal"] == BLOODLINE_LIFESTEAL
    assert glut.kw["rune_lifesteal"] == 0.0
    assert zerk.healing(("kraken",)) > 0.0
```

- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_yunara_bloodline.py -q` → `TypeError: unexpected keyword argument 'rune_lifesteal'`.

- [ ] **Step 3: 구현** — 두 시뮬 함수에 `rune_lifesteal=0.0` 인자를 더하고 챔피언 생성 직후 `yunara.rune_lifesteal = rune_lifesteal` 을 넣는다(`kaisa.py:168` 과 같은 규약; `engine.py:57` 이 읽는다). `SimCache.__init__` 의 `self.kw` 에 `"rune_lifesteal": package.get("bloodline_lifesteal", 0.0)` 추가. docstring 에 인자 설명.

- [ ] **Step 4: 통과 + 회귀 확인** — `.venv/bin/python -m pytest tests -q` → PASS. 민첩함 패키지(기본값 0)의 DPS 기준선은 움직이지 않아야 한다.

---

### Task 3: 상태표 도구 `tools/yunara_state_table.py`

**Files:**
- Create: `tools/yunara_state_table.py`
- Test: `tests/test_yunara_table.py`
- Modify: `.gitignore` (`docs/reports/*_table.json` 추가, 옛 "약 20분" 주석 옆에 새 도구 한 줄)

**Interfaces:**
- Consumes: Task 1·2 의 패키지 E, `SimCache`, `MixedSimCache`, `receding.select_half`, `receding.half_enabled_for_slot`, `yunara.build_spec`, `tools.yunara_explorer_data._survivability` 의 정의(같은 식을 이 파일에 옮겨 적되 패키지를 인자로 받게 한다 — 옛 도구는 import 하지 않는다. 옛 도구는 패키지가 모듈 상수로 박혀 있다).
- Produces (파이썬):
  - `ITEM_KEYS: list[str]` — `yunara.CORE_POOL` 순서 그대로. 아이템 번호 = 이 목록의 인덱스, 비트마스크 = `1 << 번호`.
  - `PACKAGES = [{"id": "B", "label": "도란활 + 탐욕의 군화 + 민첩함", "pkg": <Bow+Glut>}, {"id": "E", "label": "도란활 + 광전사 + 핏빛길", "pkg": <Bow+Zerk>}]`
  - `collect(cache, package) -> dict` — 반올림 전 원시 표 `{"states": [...], "trans": [...]}`.
  - `encode(raw) -> dict` — 아래 열 형식.
  - `decode(table) -> Model` — 열 형식 → 계산용 구조(반올림된 값).
  - `solve(model, gamma) -> dict` — `{"V": [...], "root": {item_key: score}, "path": [item_key, ...]}`.
  - `baseline(model) -> list[dict]` — 길이 5, 각 `{"dps": float, "gold": int, "set": [item_key, ...]}`.
  - `build() -> dict` — 전체 JSON. CLI: `python -m tools.yunara_state_table [출력경로] [--verify]`.
- Produces (JSON, Task 4·5·6 이 읽는다):

```
{
 "meta": {"patch": items_data.PATCH, "gamma": 0.7, "gamma_min": 0.30, "gamma_max": 1.00,
          "gamma_step": 0.05, "horizon": 5, "tie_pct": 1.0, "generated": "<UTC ISO>",
          "shard": "공속10% + 적응형AD 5.4", "rune": "치명적 속도 + 체력차 극복"},
 "copy": {...},                       # 아래 Step 5
 "items": [{"key": "kraken", "ko": "크라켄"}, ...],          # ITEM_KEYS 순서
 "archetypes": [{"id","label","desc","tiers"}, ...],        # 옛 도구와 같은 모양
 "scenarios": ["tc1","tc2","tc3","mix"],
 "packages": [{"id": "B", "label": "..."}, {"id": "E", "label": "..."}],
 "reference_builds": [{"id": "meta_krk", "label": "기존 메타", "path": ["kraken","runaan","ie","ldr","c44"]},
                      {"id": "meta_yun", "label": "기존 메타", "path": ["yuntal25","runaan","ie","ldr","c44"]}],
 "comps": [["B.F. 대검","단검"], ...],                       # 하프 하위템 구성(중복 제거)
 "tables": {"<pkg>|<arch>|<scen>": {
     "m": [int],   # 상태 키 = mask*2 + ylast. 0번은 루트(0). (크기, 키) 오름차순
     "d": [int],   # 완성 시점 DPS × 10 (반올림). 루트 0
     "g": [int],   # 누적 골드. 루트 0
     "v": [int],   # 생존성(반올림)
     "n": [int],   # 상태별 전이 개수
     "ti": [int],  # 전이: 다음 아이템 번호 (상태 순, 상태 안에서는 번호 오름차순)
     "th": [int],  # 전이: 하프 DPS × 10. 하프 없는 칸(5코어)은 -1
     "tg": [int],  # 전이: 하프 누적 골드. 없으면 -1
     "tc": [int]   # 전이: comps 번호. 없으면 -1
 }},
 "check": {"<pkg>|<arch>|<scen>": {
     "0.3": {"root": {"kraken": 512.34, ...}, "path": [...]},
     "0.7": {...}, "0.9": {...},
     "baseline": [{"dps": 351.8, "gold": 4500, "set": ["kraken"]}, ...]}}
}
```

규약(Task 4 의 JS 도 똑같이 따른다):
- `ylast` = 그 상태의 마지막 구매가 `yuntal25` 인가. 전이 후 상태 키 = `(mask | bit) * 2 + (item == yuntal25 ? 1 : 0)`.
- 루트의 DPS·골드는 0 (점수식이 1코어에서 (0, 0) 에서 출발하는 기존 규약). 루트의 `v` = 시작 아이템만 든 1코어 레벨 스냅샷의 EHP 세 축 평균(회복 0).
- 전이 마지널: `prev=(d,g)` → 하프가 있으면 `h = (hd−d)/((hg−g)/1000)`(분모 ≤0 이면 0), 이어서 `prev=(max(d,hd), max(g,hg))` → `f = (d'−prev.d)/((g'−prev.g)/1000)`(분모 ≤0 이면 0).
- `score = h + sqrt(γ)·f + γ·V(다음)`, `V(상태) = max(score)`(전이 없으면 0).
- 추천 경로 = 루트에서 매 칸 score 최대(동점이면 아이템 번호가 작은 쪽).
- 기준선(N) = 크기 N 상태 중 DPS 최대(동점이면 골드가 적은 쪽, 그다음 키가 작은 쪽).

- [ ] **Step 1: 합성 표로 쓰는 실패 테스트**

```python
# tests/test_yunara_table.py
"""상태표 도구 — 인코딩 왕복, 기준 DP, 기준선. 시뮬 없이 합성 표로 검사한다."""
import json
from pathlib import Path

import pytest

from tools import yunara_state_table as T

# 아이템 0·1·2, 최대 2코어. 상태 = (mask, ylast): 완성 DPS·골드·생존.
RAW = {
    "horizon": 2,
    "states": {(0, 0): (0.0, 0, 1000.0),
               (1, 0): (100.0, 1000, 1100.0), (2, 0): (90.0, 800, 1300.0), (4, 0): (60.0, 1000, 1500.0),
               (3, 0): (260.0, 2000, 1400.0), (5, 0): (200.0, 2000, 1600.0), (6, 0): (240.0, 1800, 1800.0)},
    # (상태, 아이템) -> (하프 DPS, 하프 골드, 구성)  /  마지막 칸은 하프 없음
    "trans": {((0, 0), 0): (40.0, 500, ("a",)), ((0, 0), 1): (50.0, 400, ("b",)), ((0, 0), 2): (20.0, 500, ("c",)),
              ((1, 0), 1): None, ((1, 0), 2): None, ((2, 0), 0): None, ((2, 0), 2): None,
              ((4, 0), 0): None, ((4, 0), 1): None},
}


def test_encode_decode_roundtrip():
    model = T.decode(T.encode(RAW))
    assert model.horizon == 2
    assert len(model.states) == 7
    s = model.index[(2, 0)]
    assert (model.dps[s], model.gold[s], model.surv[s]) == (90.0, 800, 1300)
    assert [t.item for t in model.trans[model.index[(0, 0)]]] == [0, 1, 2]


def test_solve_matches_hand_calculation():
    model = T.decode(T.encode(RAW))
    g = 0.5
    out = T.solve(model, g, item_keys=["a", "b", "c"])
    # 아이템 1 먼저: h = 50/0.4 = 125, f = (90-50)/0.4 = 100, 다음 최선 = (260-90)/1.2
    v_after_1 = max((260 - 90) / 1.2, (240 - 90) / 1.0)
    assert out["root"]["b"] == pytest.approx(125 + g ** 0.5 * 100 + g * v_after_1)
    assert out["path"][0] in ("a", "b", "c") and len(out["path"]) == 2


def test_gamma_one_and_floor_are_finite():
    model = T.decode(T.encode(RAW))
    for g in (0.30, 1.00):
        out = T.solve(model, g, item_keys=["a", "b", "c"])
        assert all(v == v and abs(v) < 1e9 for v in out["root"].values())


def test_baseline_picks_max_dps_per_size():
    base = T.baseline(T.decode(T.encode(RAW)), item_keys=["a", "b", "c"])
    assert [(b["dps"], b["gold"], b["set"]) for b in base] == [
        (100.0, 1000, ["a"]), (260.0, 2000, ["a", "b"])]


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
```

`RAW` 는 테스트용 축약 입력이다 — `encode` 는 `collect` 가 내는 원시 표와 이 모양을 둘 다 받는다(같은 모양으로 `collect` 를 짠다: `{"horizon", "states": {(mask, ylast): (dps, gold, surv)}, "trans": {((mask, ylast), item): (half_dps, half_gold, comps) | None}}`).

- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_yunara_table.py -q` → `ModuleNotFoundError: tools.yunara_state_table`.

- [ ] **Step 3: `encode` / `decode` / `solve` / `baseline` 구현** — 위 규약대로. `Model` 은 `horizon, states(키 목록), index(dict), dps, gold, surv, trans(상태별 리스트; 각 원소에 item, to, half_dps, half_gold, comps)` 를 가진 단순 객체. `solve`·`baseline` 은 `item_keys` 를 받아 키 이름으로 돌려준다. `encode` 가 `comps` 목록을 함께 만들어야 하므로 반환은 `{"table": {...}, "comps": [...]}` 가 아니라, 공유 `comps` 리스트를 인자로 받아 채우는 `encode(raw, comps=None)` 로 한다(생략 시 로컬 리스트).

- [ ] **Step 4: 통과 확인** — 합성 표 테스트 4개 PASS, 배포 테스트는 skip.

- [ ] **Step 5: `collect` / `build` / CLI 구현**
  - `collect(cache, package)`: 루트에서 합법 전이(`CANDIDATES_BY_SLOT[slot]`, 미보유, `pen_rule_ok`)를 따라 모든 상태를 한 번씩 방문한다. 상태값은 `cache.sim(prefix)`, 생존성은 옛 `_survivability` 와 같은 식(`EHP.core_timing_ehp` + `EHP.survivability(…, cache.healing(prefix))` 세 축 평균)에 패키지의 도란·신발을 넣어 계산. 하프는 `receding.select_half(SPEC, cache, prefix, item)`(슬롯이 `half_enabled_for_slot` 일 때만).
  - `SimCache.sim_half` 는 메모가 없어 혼합 상황이 적 수별 하프를 다시 돌린다. 이 도구 안에서만 `(sorted(done), next, comps)` 키로 감싸 메모한다(클래스는 고치지 않는다 — 래퍼 객체 또는 인스턴스 속성).
  - `build()`: 패키지 2 × `TARGET_ARCHETYPES` 3 × 시나리오 4. 아키타입마다 `Y.set_target_archetype(arch)` 후 `SimCache` 3개(적 1·2·3)와 그것을 재사용하는 `MixedSimCache(pkg, shards=SHARD, caches=…)`. 상황이 끝날 때마다 `done B/bruiser/mix: 상태 7496` 한 줄 출력.
  - `check`: **`decode(encode(raw))` 로 만든 모델에서** `solve`(γ 0.3·0.7·0.9)·`baseline` 을 계산해 싣는다(반올림된 값 기준).
  - `copy`: 옛 `tools/yunara_explorer_data.COPY` 를 옮겨 적고 다음만 고친다 — `lede`: "상대 타깃·교전 적 수·시작 패키지·γ 를 고르면, 추천 경로와 각 코어 시점 최강 조합 대비 손해를 보여 준다."; `method[0]` 의 시작·룬 문장은 패키지 스위치로 옮겼으므로 "시작 아이템은 위 스위치의 두 패키지, 룬은 치명적 속도 + 체력차 극복, 파편은 공속 10% + 적응형 AD 5.4." 로; `caveats` 에 "기준선은 그 시점 DPS 만 본다. 비싼 조합이 유리하므로 누적 골드를 같이 볼 것." 추가; `package_label`: "시작 패키지" 추가.
  - CLI: 인자 없으면 `docs/reports/yunara_table.json` 에 `separators=(",", ":")` 로 저장하고 `saved -> … (상황 24 · 상태 N · x.xMB)` 출력.

- [ ] **Step 6: `--verify` 구현** — 브루저·적2·패키지 B 에서 **반올림 전** 표로 같은 DP 를 돌려 `receding.solve(SPEC, cache)["steps"][0]["alternatives"]` 의 1코어 후보 score 와 비교, 전부 `|Δ| < 1e-6` 이면 종료코드 0. (`SPEC = build_spec()` 의 γ 는 Task 1 로 0.7 이다 — 같은 γ 를 쓴다.)

- [ ] **Step 7: 실제 생성과 검증**
  - `.venv/bin/python -m tools.yunara_state_table --verify` → `[verify] 일치`.
  - `.venv/bin/python -m tools.yunara_state_table` → 24상황, 각 `상태 7496`, 파일 16MB 미만.
  - `.venv/bin/python -m pytest tests/test_yunara_table.py -q` → 5개 PASS.
  - 스펙 §9.3 대조: `check["B|bruiser|mix"]["0.7"]["path"] == ["kraken","yuntal25","runaan","ldr","ie"]`, `baseline` DPS = 352 / 592 / 960 / 1440 / 1988(반올림 ±1). 다르면 멈추고 원인을 찾는다.

---

### Task 4: 계산부 `docs/reports/explorer_core.js`

**Files:**
- Create: `docs/reports/explorer_core.js`
- Test: `tests/test_explorer_core_js.py`

**Interfaces:**
- Consumes: Task 3 의 JSON 형식과 규약.
- Produces: 전역 `ExplorerCore`(브라우저) / `module.exports`(node). DOM·`window` 접근 없음.
  - `decode(table, horizon) -> model` — `{n, key[], size[], dps[], gold[], surv[], idx: Map<key, i>, first[], ti[], th[], tg[], tc[], to[], horizon}` (`first[i]..first[i+1]` 이 상태 i 의 전이 구간).
  - `solve(model, gamma) -> sol` — `{gamma, V: Float64Array, q: Float64Array(전이별 score), now: Float64Array(전이별 h + √γ·f)}`.
  - `rows(model, sol, state) -> [{item, to, score, now, later, dps, gold, dsurv, halfDps, halfGold, comps}]` — score 내림차순(동점이면 item 오름차순). 전이가 없으면 `[]`.
  - `bestPath(model, sol, state) -> [item, ...]` — 그 상태에서 끝까지.
  - `walk(model, items) -> [state, ...] | null` — 루트에서 아이템 번호 목록을 따라간 상태 번호들. 불법 경로면 `null`.
  - `baseline(model) -> [{state, dps, gold, items: [item, ...]}]` — 길이 `horizon`.
  - `points(model, items) -> [{step, tier, gold, dps, half, comps}]` — 곡선용(하프 포함).
  - `selfCheck(data) -> [string]` — `data.check` 와 다시 계산한 값의 차이를 사람이 읽는 문장 목록으로(없으면 `[]`). score 허용오차 1e-6.

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_explorer_core_js.py
"""JS 계산부가 파이썬 기준 DP 와 같은 값을 내는지 — node 로 실행한다."""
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
const C = require(process.argv[2]);
const inp = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = inp.jobs.map(j => {
  const m = C.decode(j.table, j.horizon), s = C.solve(m, j.gamma);
  return {root: C.rows(m, s, 0).map(r => [r.item, r.score]), path: C.bestPath(m, s, 0),
          baseline: C.baseline(m).map(b => [b.dps, b.gold, b.items]),
          leaf: C.rows(m, s, m.n - 1).length};
});
process.stdout.write(JSON.stringify(out));
"""


def _node(jobs):
    res = subprocess.run([NODE, "-e", RUNNER, str(CORE)], input=json.dumps({"jobs": jobs}),
                         capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def _random_raw(seed, n_items=5, horizon=3):
    """합법 전이가 전부 열린 무작위 표 — 값은 단조 증가만 지킨다."""
    rng = random.Random(seed)
    states, trans = {(0, 0): (0.0, 0, 1000.0)}, {}
    frontier = [(0, 0)]
    for _ in range(horizon):
        nxt = []
        for (mask, yl) in frontier:
            d, g, v = states[(mask, yl)]
            for it in range(n_items):
                if mask >> it & 1:
                    continue
                key = (mask | 1 << it, 0)
                if key not in states:
                    states[key] = (round(d + rng.uniform(50, 300), 1), g + rng.choice([2650, 3000, 3200]),
                                   round(v + rng.uniform(0, 400)))
                    nxt.append(key)
                size = bin(mask).count("1")
                trans[((mask, yl), it)] = None if size == horizon - 1 else (
                    round(d + rng.uniform(5, 40), 1), g + rng.choice([1300, 1500]), ("c%d" % it,))
        frontier = nxt
    return {"horizon": horizon, "states": states, "trans": trans}


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("gamma", [0.30, 0.7, 1.00])
def test_js_matches_python_on_random_tables(seed, gamma):
    table = T.encode(_random_raw(seed))
    keys = ["i%d" % i for i in range(5)]
    py = T.solve(T.decode(table), gamma, item_keys=keys)
    js = _node([{"table": table, "horizon": 3, "gamma": gamma}])[0]
    assert ["i%d" % i for i in js["path"]] == py["path"]
    for item, score in js["root"]:
        assert score == pytest.approx(py["root"]["i%d" % item], abs=1e-9)
    assert [b[0] for b in js["baseline"]] == [b["dps"] for b in T.baseline(T.decode(table), item_keys=keys)]
    assert js["leaf"] == 0            # 끝 상태: 후보 없음 → 빈 목록(예외 없음)


def test_deployed_self_check_is_clean():
    deployed = ROOT / "docs" / "reports" / "yunara_table.json"
    if not deployed.exists():
        pytest.skip("yunara_table.json 없음")
    script = ("const C=require(process.argv[2]);const d=JSON.parse(require('fs').readFileSync(process.argv[3],'utf8'));"
              "process.stdout.write(JSON.stringify(C.selfCheck(d)));")
    res = subprocess.run([NODE, "-e", script, str(CORE), str(deployed)],
                         capture_output=True, text=True, check=True)
    assert json.loads(res.stdout) == []
```

- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_explorer_core_js.py -q` → node 가 `Cannot find module` 로 실패.

- [ ] **Step 3: `explorer_core.js` 구현** — Task 3 규약을 그대로. 파일 머리에 "이 식의 정본은 `tools/yunara_state_table.py` 의 `solve` 이고 `tests/test_explorer_core_js.py` 가 둘을 대조한다"는 주석. 끝에 `if (typeof module !== "undefined") module.exports = ExplorerCore;`. 상태는 크기 오름차순이라 `solve` 는 뒤에서 앞으로 한 번 훑으면 된다(재귀 불필요).

- [ ] **Step 4: 통과 확인** — `.venv/bin/python -m pytest tests/test_explorer_core_js.py tests/test_yunara_table.py -q` → 전부 PASS(Task 3 에서 만든 배포 JSON 이 있으므로 skip 없음).

---

### Task 5: 빌드 도구 — 챔피언별 템플릿, 코어 JS·gzip 임베드

**Files:**
- Modify: `tools/build_explorer_report.py`
- Create: `docs/reports/explorer_v2.template.html` (이 태스크에서는 뼈대만: 문서 머리, 데이터 로더, 자기검산 경고, `<div id="app">`)
- Test: `tests/test_build_explorer_report.py` (생성)

**Interfaces:**
- Consumes: `docs/reports/yunara_table.json`, `docs/reports/explorer_core.js`.
- Produces:
  - `REPORTS["yunara"] = {"template": "explorer_v2.template.html", "data": "yunara_table.json", "out": "yunara_report.html", "v2": True}`; `REPORTS["kaisa"]` 는 기존 값을 같은 dict 모양으로(`"template": "explorer.template.html", "explorer": "kaisa_explorer.json", "curves": None, "v2": False`). 카이사 빌드 결과는 바이트 단위로 이전과 같아야 한다.
  - v2 자리표시자: `__TITLE__`, `__CORE_JS__`, `__DATA_GZ_B64__`.
  - 페이지 전역: 템플릿 스크립트가 데이터를 풀어 `boot(DATA)` 를 한 번 부른다(Task 6 이 `boot` 를 채운다).

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_build_explorer_report.py
"""빌드 도구 — v2 임베드와 데이터 누락 처리."""
import base64
import gzip
import json

import pytest

from tools import build_explorer_report as B


def test_missing_data_exits_with_instruction(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "REPORTS_DIR", tmp_path)
    (tmp_path / "explorer_v2.template.html").write_text(
        "<title>__TITLE__</title><script>__CORE_JS__</script><script id=d>__DATA_GZ_B64__</script>", encoding="utf-8")
    (tmp_path / "explorer_core.js").write_text("var ExplorerCore={};", encoding="utf-8")
    with pytest.raises(SystemExit) as err:
        B.build("yunara")
    assert "tools.yunara_state_table" in str(err.value)


def test_v2_embeds_core_and_gzipped_data(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "REPORTS_DIR", tmp_path)
    (tmp_path / "explorer_v2.template.html").write_text(
        "<title>__TITLE__</title><script>__CORE_JS__</script><script id=d>__DATA_GZ_B64__</script>", encoding="utf-8")
    (tmp_path / "explorer_core.js").write_text("var ExplorerCore={v:1};", encoding="utf-8")
    data = {"copy": {"title": "시험 제목"}, "tables": {}}
    (tmp_path / "yunara_table.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    html = B.build("yunara").read_text(encoding="utf-8")
    assert html.lstrip().lower().startswith("<!doctype html>")
    assert "<title>시험 제목</title>" in html and "var ExplorerCore={v:1};" in html
    blob = html.split("<script id=d>")[1].split("</script>")[0]
    assert json.loads(gzip.decompress(base64.b64decode(blob)).decode("utf-8")) == data
```

- [ ] **Step 2: 실패 확인** — 두 테스트 FAIL.

- [ ] **Step 3: 빌드 도구 구현** — `REPORTS` 를 dict 모양으로 바꾸고 `build()` 를 v2 / 기존 두 갈래로. v2 갈래: 데이터 파일이 없으면 `SystemExit("yunara_table.json 이 없다 — 먼저 `python -m tools.yunara_state_table` 을 돌릴 것")`; JSON 을 `separators=(",", ":")` 로 다시 직렬화 → `gzip.compress(…, mtime=0)` → base64; `_wrap_document` 는 v2 템플릿이 이미 완전한 문서(`<!DOCTYPE html>` 로 시작)이므로 그대로 통과. 모듈 docstring 을 v2 설명으로 갱신.

- [ ] **Step 4: v2 템플릿 뼈대** — 완전한 HTML 문서: `<!DOCTYPE html>`, `lang="ko"`, charset, viewport, `<title>__TITLE__</title>`, 바로 뒤 `<meta name="claude:search" …>`(옛 템플릿 문장을 v2 내용에 맞게: 조건을 고르면 추천 경로와 시점별 최강 조합 대비 손해를 보여 주는 트리형 빌드 탐색기), Google Fonts 링크(옛 템플릿과 같은 세 글꼴), 옛 템플릿의 `:root` 토큰 블록 3벌(라이트 / `prefers-color-scheme` 다크 / `[data-theme="dark"]`)을 그대로 옮기고 다크 두 블록에 `color-scheme: dark`. 본문: `<noscript>` 안내, `<div id="warn" hidden>`, `<div id="app">`. 스크립트 3개: ① `__CORE_JS__` ② `<script type="application/octet-stream" id="data">__DATA_GZ_B64__</script>` ③ 로더 — base64 → `Uint8Array` → `new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).text()` → `JSON.parse` → `ExplorerCore.selfCheck(DATA)` 가 비어 있지 않으면 `#warn` 에 "데이터와 계산이 어긋난다 — 수치를 믿지 말 것" + 첫 3줄 → `boot(DATA)`. `DecompressionStream` 이 없으면 `#app` 에 "이 브라우저는 압축 해제(DecompressionStream)를 지원하지 않는다. 최신 Chrome·Safari·Firefox 로 열 것." 을 보이고 끝낸다. 임시 `boot` 는 상황 수와 기본 조건의 추천 경로 한 줄만 그린다.

- [ ] **Step 5: 통과 + 실물 확인**
  - `.venv/bin/python -m pytest tests/test_build_explorer_report.py -q` → PASS.
  - `.venv/bin/python -m tools.build_explorer_report yunara` → `built yunara -> …` 크기 8MB 이하.
  - `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --disable-gpu --screenshot=<scratch>/v2_boot.png --window-size=1200,900 --virtual-time-budget=8000 "file://$PWD/docs/reports/yunara_report.html"` → 스크린샷에 추천 경로 한 줄이 보이고 경고 띠가 없다.
  - 카이사 데이터가 있으면 `git stash` 없이 비교: 변경 전 빌드 산출물의 해시를 이 태스크 시작 시 `shasum docs/reports/kaisa_report.html` 로 적어 두고, `python -m tools.build_explorer_report kaisa` 후 같은지 확인.

---

### Task 6: 화면 — 조건 바 · 결론 · 상황 전체표

**Files:**
- Modify: `docs/reports/explorer_v2.template.html`

**Interfaces:**
- Consumes: `ExplorerCore` 전부, `DATA` (Task 3 형식).
- Produces (템플릿 스크립트 안, Task 7 이 쓴다):
  - `state = {pkg, arch, scen, gamma, path: [item, ...], open: Set<상태 번호>}` — `path` 는 고른 경로(비면 추천 경로를 따른다).
  - `ctx()` → `{model, sol, base}` — 현재 조건의 모델·해·기준선. 모델은 `"pkg|arch|scen"` 별로 한 번만 `decode` 해 캐시, `sol` 은 (키, γ) 가 바뀔 때만 다시 푼다.
  - `shownPath()` → 고른 경로를 추천으로 끝까지 이은 아이템 목록. `render()` → 전체 다시 그리기.
  - `nm(item)` 한글 이름, `pctCell(v)` 손해 칸(색 농도 = `min(1, |v|/20)`, 0 은 무색).

- [ ] **Step 1: 조건 바** — 스위치 3개(상대 타깃 `DATA.archetypes`, `copy.scenario_label` `DATA.scenarios`, `copy.package_label` `DATA.packages`)와 γ 슬라이더(`<input type="range" id="gamma">`, `meta.gamma_min/max/step`, 좌우 라벨 "당장"·"미래", 현재값 표시, "기본값" 버튼). `position: sticky; top: 0`. 기본 조건: 브루저 · 혼합(없으면 첫 시나리오) · 패키지 B · `meta.gamma`. 타깃·적 수·패키지를 바꾸면 `state.path = []`, γ 만 바꾸면 `path` 유지. 슬라이더는 `input` 이벤트마다 `requestAnimationFrame` 으로 한 번만 다시 그린다.

- [ ] **Step 2: 결론 카드** — 스펙 §8-② 의 표 그대로: 머리줄(조건 요약), 경로 칩 5개, 행 = 내 경로 DPS · 기준선(빌드 + DPS + 골드) · 차이 % · 2위 후보(그 칸 `rows` 의 2번째와 score 차 %, `meta.tie_pct` 이내면 "≈ 동률권"). 그 칸의 상태가 `ylast` 면 차이 칸에 `윤탈 가정` 표식(title: "윤탈 구매 코어 치확 0% 가정 — 다음 코어부터 25%"). 고른 경로가 추천과 다르면 제목이 "고른 경로"로 바뀌고 추천 경로의 시점별 DPS 를 한 줄 더.

- [ ] **Step 3: 상황 전체표** — 현재 패키지·γ 에서 타깃 × 적 수 12행. 탭 두 개(`role="tablist"`): "추천 경로와 손해"(기본) / "시점별 최강 조합". 현재 조건 행 강조, 행 클릭 → 조건 바 변경. 12개 모델을 푸는 비용이 크면(각 7,496 상태) 첫 렌더 뒤 `setTimeout` 으로 한 행씩 채운다. 표는 `overflow-x: auto` 컨테이너 안.

- [ ] **Step 4: 확인** — 빌드 후 Chrome 헤드리스 스크린샷(1200×1400). 눈으로 확인할 것: 결론 카드의 브루저·혼합·B·γ0.7 값이 `크라켄 → 윤탈 → 루난 → 도미닉 → 무한`, 차이 0 / −10 / −2 / 0 / 0 (±1), 2코어 칸에 `윤탈 가정` 표식. 전체표 12행이 스펙 대화의 표(딜러·적1 `윤탈-무한-C44-도미닉-구인수` 등)와 일치.

---

### Task 7: 화면 — 트리 탐색기 · 후보 표 · 곡선 · 접힌 섹션

**Files:**
- Modify: `docs/reports/explorer_v2.template.html`

**Interfaces:**
- Consumes: Task 6 의 `state`, `ctx()`, `shownPath()`, `render()`, `nm()`, `pctCell()`.

- [ ] **Step 1: 트리** — 열 = 시작 + 1~5코어. 그릴 노드: 루트, `state.open` 에 든 상태마다 그 자식 상위 3개(`rows` 앞 3개) + 고른 경로·추천 경로 위의 자식(3위 밖이어도). 처음 `open` = 추천 경로의 상태 전부. 노드 카드: 이름, score, 1위 대비 막대, 기준선 대비 손해. 노드 클릭 → `state.path` = 루트부터 그 노드까지, 그 노드를 `open` 에 추가(다른 `open` 은 유지). 이미 열린 노드의 접기 버튼(▾)은 그 노드와 자손을 `open` 에서 뺀다. 고른 경로 = 굵은 강조색 선, 추천 경로 = 점선, 나머지 = 흐린 선(SVG `<path>`, 노드는 HTML — 위치는 열 × 행 격자로 계산). "추천 경로만" 버튼 = `path = []`, `open` 초기화. 컨테이너 `overflow: auto; max-height: 70vh`. 760px 이하에서는 같은 노드 집합을 들여쓰기 목록(`<ul>` 중첩)으로 그린다.

- [ ] **Step 2: 후보 표** — 고른 노드(없으면 루트)의 `rows` 전부. 열: 아이템(+동률권 배지) · score(값 + 두 색 막대: `now` / `later`, 폭은 그 표의 최대 score 대비) · 1위 대비 % · DPS · 누적 골드 · 기준선 대비 · 생존 `+dsurv`. 행 클릭 = 그 후보를 경로에 붙이고 트리에 편다. `rows` 가 비면 "다섯 코어를 다 채웠다. 트리의 노드를 눌러 되돌아갈 수 있다." 막대 색 범례를 표 머리에 둔다("이 칸 몫" / "뒤 칸 몫").

- [ ] **Step 3: 경로 비교 곡선** — 옛 템플릿의 `drawLines` · `niceTicks` · 툴팁 로직을 옮겨 쓴다(파일 복사가 아니라 함수 이식, 터치 핸들러 포함). 선: 고른 경로(= `shownPath()`), 추천 경로(다를 때만), `DATA.reference_builds`(현재 표에서 `walk` 가 `null` 이면 그 선은 뺀다). DPS·DPG 두 그림. DPS 그림에 기준선 5점을 속 빈 마름모로 얹고 범례에 "그 시점 최강". 직접 라벨(선 끝 이름), 좁으면 범례만.

- [ ] **Step 4: 접힌 섹션(`<details>`)** — ① 수치 표: 곡선에 그린 경로들의 구간별(하프 포함) DPS / DPG. ② 읽는 법: score 식 한 줄 + "γ 는 계획이 다음 코어까지 이어질 확률로 읽는다. 1 에 가까우면 5코어까지를 똑같이 치고, 낮추면 당장의 효율을 더 친다." + 기준선·손해·생존성 정의 + "이 칸 몫 / 뒤 칸 몫" 설명. ③ 측정 조건과 한계: 조건 칩(패치 `meta.patch`, 패키지, 룬, 파편, K=2), 타깃 스탯 칩(`archetypes[].tiers`), `copy.method`, `copy.caveats`, 공통 캐비엇("K=2 처치 타이밍 양자화로 ±2%p 잡음이 있다. score 차 1% 안쪽은 동률권으로 본다.", "라인 클리어·사거리 가치는 모델 밖이다."). `beforeprint` 에서 전부 펼친다.

- [ ] **Step 5: 확인** — 빌드 후 헤드리스 스크린샷 3장: 데스크톱 1280 폭 라이트, 같은 폭 다크(`--force-dark-mode`), 모바일 400 폭. 확인할 것: 트리에 추천 줄기 + 칸마다 가지 2개가 보이고 선이 노드와 어긋나지 않는다; 곡선 라벨이 겹치지 않는다; 본문이 가로로 스크롤되지 않는다; 다크에서 글자가 읽힌다; 경고 띠 없음. 한 번 고치고 다시 한 번만 찍는다.

---

### Task 8: 재생성 · 배포 · 문서

**Files:**
- Modify: `docs/reports/README.md`, `CLAUDE.md`, `.gitignore`

- [ ] **Step 1: 최종 재생성·빌드·테스트**
  - `.venv/bin/python -m tools.yunara_state_table --verify && .venv/bin/python -m tools.yunara_state_table`
  - `.venv/bin/python -m tools.build_explorer_report yunara`
  - `.venv/bin/python -m pytest tests -q` → 전부 PASS.

- [ ] **Step 2: 결론표 뽑기** — `yunara_table.json` 의 `check[...]["0.7"]["path"]` 24개(패키지 2 × 12상황)와 각 상황 기준선 대비 손해 5칸을 표로 출력하는 한 번짜리 스크립트를 스크래치패드에서 돌린다(저장소에 넣지 않는다).

- [ ] **Step 3: Artifact 배포** — `mcp__claude-artifacts__get_artifact` 로 slug `5cfbe02f-0aa2-4443-81d6-823ba99caaf7` 의 현재 version·read 값을 읽고, `publish_files` 로 `docs/reports/yunara_report.html` 을 `index.html` 로 같은 slug 에 올린다(`base_version` = 읽은 값, read 가 owner 가 아니면 `shared_live` 전달, 제목 유지).

- [ ] **Step 4: `docs/reports/README.md`** — 구성 표에 v2 세 파일(`explorer_v2.template.html`, `explorer_core.js`, `yunara_table.json`)과 "유나라 = v2, 카이사 = 기존" 을 적는다. 지표 절을 score 단일·γ·기준선·생존 증가분으로 고쳐 쓴다(카이사의 세 지표 설명은 "기존 템플릿" 소제목 아래 유지). 재생성 명령을 새 도구로. 파일 크기 안내 갱신.

- [ ] **Step 5: `CLAUDE.md`** — 사실이 바뀐 줄만:
  - 실행 절의 유나라 리포트 안내(`tools.yunara_report_data` → `tools.yunara_state_table`).
  - 아키텍처 트리의 `tools/`·`docs/reports/` 설명에 새 파일 3개.
  - §Yunara: 순위 기준 문단(score 단일 · γ 0.7 · 2026-12-14 확정, mDPG 1차는 폐기 이력으로 한 줄), γ 문단(`RANKING_GAMMA_OVERRIDES = {"yunara": 0.7}`), 루난 문단(0.65 → **0.60**, 서브당 +18%, "상수 내리지 말 것" 경고는 "55% 덤프로 내리지 말 것" 으로 유지하되 현재값 0.60 명시), 패키지 문단(E 추가, 5조합, 유나라 시뮬이 핏빛길 피흡을 적용), 결론 템트리 표를 Step 2 의 값으로 교체(옛 표는 "2026-12-13, 루난 0.65·mDPG 1차" 이력 한 줄로 축약).
  - "남은 불일치" 한 줄: 실시간 코치는 유나라도 mDPG 1차 그대로.

- [ ] **Step 6: `.gitignore`** — `docs/reports/*_table.json` 규칙과 생성 명령 주석.

- [ ] **Step 7: 사용자 보고** — 배포 URL, 결론표, 검증 결과(테스트 수, `--verify`, 자기검산), 남은 결정 4건(커밋 여부, 옛 유나라 도구·곡선 JSON 의 `_to_delete/` 이동, 패키지 A 전역 정의, 코치 순위 규칙)을 전한다.

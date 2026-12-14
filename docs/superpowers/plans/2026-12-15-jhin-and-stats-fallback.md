# 진 엔진 추가 + 엔진 미지원 챔피언 통계 추천 — 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 진을 adc_sim 에 넣어 코치가 진 아이템을 시뮬로 추천하게 하고, 엔진이 모르는 챔피언은 OP.GG 통계 빌드로 "지금 살 것"을 추천한다.

**Architecture:** 두 갈래로 나눈다. 갈래 A(과제 1~4)는 `adc_sim` 의 `Jhin` 클래스·시뮬·문서와 코치 어댑터 연결이다.
갈래 B(과제 5~8)는 코치 쪽 OP.GG 클라이언트·캐시, 통계 추천 규칙과 앱 연결, 작은 음성 수정, 코치 문서다.
두 갈래는 파일이 겹치지 않아 동시에 진행한다. 갈래 안에서는 순서대로 한다.

**Tech Stack:** Python 3.10(`.venv`), pytest, 표준 라이브러리 `urllib`(새 의존성 없음), OP.GG MCP(Streamable HTTP JSON-RPC).

**Spec:** `docs/superpowers/specs/2026-12-15-jhin-and-stats-fallback-design.md` (조사 원본 `docs/superpowers/specs/2026-12-15-jhin-research.md`)

## Global Constraints

- 운영 규칙은 `AGENTS.md`. 기존 클래스·아이템 수치는 바꾸지 않는다(진 클래스와 오만 키는 **추가**만).
- `adc_sim/` 를 고치기 전에 `adc_sim/CLAUDE.md` 를 읽는다. 코치를 고치기 전에 `coach/CLAUDE.md` 를 읽는다.
- 가설은 `[Hypothesis]` 또는 `[H-JHIN-…]` 태그로 코드 주석과 문서에 남긴다. 새·바뀐 함수에는 독스트링을 단다.
- 반환 튜플 규약: `get_one_hit_damage` 6개, 스킬 이벤트 `(name, raw_phys, raw_magic, is_skill_hit)`.
- 수치는 스펙 §1·조사 문서 부록 그대로 쓴다. 추정하지 않는다.
- 커밋 메시지에 `Co-Authored-By` 같은 서명 줄을 넣지 않는다. 한국어 한 줄 요약 + 필요하면 본문.
- **다른 갈래가 같은 작업 트리에서 동시에 일한다.** 커밋은 자기 파일만: `git add <파일들> && git commit -m "…" -- <파일들>`.
  `git add -A`·`git commit -a`·`git stash`·`git checkout`·`git reset` 금지. 남의 파일은 읽기만 한다.
- 테스트는 **자기 과제의 파일만** 돌린다(명령은 각 과제에). 내가 안 건드린 파일의 테스트가 깨지면 1분 뒤 한 번 다시 돌리고,
  그래도 깨지면 고치지 말고 보고서에 적는다. 전체 테스트는 마지막에 컨트롤러가 돌린다.
- OP.GG 에 보내는 것은 챔피언·포지션·모드·언어·필드 목록·`client_app`(`"lolcoach/1.0"`)뿐이다. Riot ID·소환사 도구는 쓰지 않는다.
- 캐시·로그는 `~/.lolcoach/` 아래에만 쓴다. 저장소에는 OP.GG 응답 픽스처만 넣는다(다른 플레이어 이름 없음).

## Review Focus

1. **연습 모드**(Live Client `gameMode` = `PRACTICETOOL`, 포지션 빈 값): 사용자가 실제로 시험하는 환경이다. 통계 추천이
   꺼지지 않고 최다 포지션으로 나와야 한다 → 과제 5 `test_load_build_empty_position_uses_lane_meta`,
   과제 6 `test_practice_tool_starts_loading`.
2. **NaN 이 화면·LLM 으로 새지 않는다**: 통계 추천은 mDPG·score 가 없다. 오버레이 JSON 의 `mdpg` 는 `null`, 요약에는 키가
   없어야 한다 → 과제 6 `test_overlay_buy_stats_source_has_null_mdpg`, `test_summary_stats_reco_has_no_nan`.
3. **네트워크가 안 될 때 게임 루프가 멈추지 않는다**: OP.GG 호출은 백그라운드 스레드, 타임아웃 8초. 실패하면 이전 패치 캐시 →
   없으면 "추천 데이터가 없어요" → 과제 5 `test_stale_cache_on_network_error`, 과제 6 `test_stats_reco_never_blocks`.
4. **4번째 탄 직후 W 를 쓰지 않는다·재장전 중 Q 만 쓴다**: 시전 위치가 틀리면 DPS 가 조용히 부풀거나 줄어든다 →
   과제 1 `test_w_waits_for_shot_after_reload`, `test_q_cast_at_reload_start`.
5. **4번째 탄의 패시브 AD 는 실제 치명타 확률로 계산한다**: 확정 치명타 처리로 `crit_chance` 를 1.0 으로 바꾸면 패시브 AD 가
   부푼다 → 과제 1 `test_fourth_shot_does_not_inflate_passive_ad`.

---

## 갈래 A — 진 엔진

### Task 1: `Jhin` 챔피언 클래스

**Files:**
- Modify: `adc_sim/champion.py` (파일 끝, `Tristana` 뒤에 `class Jhin(Champion)` 추가. 다른 클래스 무수정)
- Create: `tests/test_jhin.py`

**Interfaces:**
- Produces: `Jhin(level=1, q_level=5, w_level=5, q_enabled=True, w_enabled=True)`.
  검증용 속성 `q_cast_times: list[float]`, `w_cast_times: list[float]`, `ammo: int`.
  클래스 상수 `LEVEL_AD_PCT`(18칸), `Q_BASE`, `Q_AD_RATIO`, `Q_CD`, `Q_MANA`, `W_BASE`, `W_AD_RATIO`, `W_CD`, `W_MANA`,
  `W_CAST`, `W_RECOVERY`, `RELOAD`, `MAX_AMMO`, `CRIT_DMG_FACTOR`, `WINDUP_FRACTION`.
- 이 클래스는 `simulations/jhin.py`(과제 2)와 코치 어댑터(과제 4)가 쓴다.

수치(스펙 §1, 조사 부록):
- 기본: AD 61 / +4.4, 공속 0.625, 공속 성장 3%/레벨(표준 곡선 `growth_at_level`), 사거리 550, 체력 655/+107,
  방어력 24/+4.7, 마저 33/+1.1, 마나 300/+50, mp5 6/+0.8.
- `LEVEL_AD_PCT = (0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.14, 0.16, 0.20, 0.24, 0.28, 0.32, 0.36, 0.40, 0.44)`
- Q 1~5랭크: 기본 44/69/94/119/144, 총 AD 계수 0.44/0.515/0.59/0.665/0.74, AP 0.6, 쿨 7/6.5/6/5.5/5, 마나 40/45/50/55/60.
- W 1~5랭크: 기본 70/105/140/175/210 + 총 AD 0.5, 쿨 12, 마나 50/55/60/65/70, `W_CAST = 0.75`, `W_RECOVERY = 0.25` `[H-JHIN-W-RECOVERY]`.
- `RELOAD = 2.5`, `MAX_AMMO = 4`, `CRIT_DMG_FACTOR = 0.75`, `WINDUP_FRACTION = 0.15625`(0.25 / 1.6).
- 4번째 탄 잃은 체력 %: 1~5레벨 0.15, 6~10레벨 0.20, 11레벨 이상 0.25.

규칙(스펙 §2):
- **공속** = `round(0.625 × (1 + growth_at_level(3.0, level)/100), 3)`. 아이템·룬 공속은 공격 횟수에 쓰지 않는다.
- **총 AD** = 베이스 `total_ad` × (1 + `LEVEL_AD_PCT[level]` + 0.35 × 치명타 확률 + 0.30 × 추가 공속).
  추가 공속 = 베이스 `get_total_bonus_as_percent()` − 레벨 성장분(아이템 + 파편·패키지 공속 + 룬 공속).
  `[H-JHIN-AS-GROWTH]` 레벨 성장분은 넣지 않는다(18레벨 무템 195.6 이 그 결과. 216.3 이면 가설 기각).
- **치명타**: 1~3번째 탄 기대 피해 = 총 AD × (1 + c × (0.75·M − 1)), M = `crit_damage_modifier`.
  4번째 탄 = 확정 치명타(총 AD × 0.75·M) + `exec% × (max_hp − current_hp)` 물리 피해(치명타·C44 미적용, 대미지 증폭은 적용 —
  `_last_damage_amp` 를 곱한다) `[H-JHIN-EXEC-NOCRIT]`. 패시브 AD 의 치명타 항은 **실제 치명타 확률**을 쓴다.
- **탄창**: 시작 4발. 4번째 탄을 쏜 시각 t 에 `cast_lockout_until = t + 2.5`(흡수형), 탄창은 4로 다시 채운다.
- **Q**: 쿨·마나가 되면 **재장전 구간 안**(now < 재장전 끝)에서만 쓴다. 구간이 시작될 때 이미 준비돼 있으면 그 시각에 쓴다.
  피해 = (Q_BASE + Q_AD_RATIO × 총 AD + 0.6 × AP) × 스킬 증폭(트리스타나 `_damage_amp` 와 같은 규약, C44 제외), 물리.
- **W**: 쿨·마나가 되면 **1~3번째 탄을 쏜 직후**(쏜 뒤 탄이 1발 이상 남음)에 같은 시각 스킬 이벤트로 쓴다.
  재장전 중이거나 4번째 탄 직후에는 쓰지 않고, 재장전 뒤 첫 탄을 쏜 직후까지 기다린다.
  `cast_lockout_until = max(기존, t + W_CAST + W_RECOVERY + WINDUP_FRACTION / 공속)`. 피해 = (W_BASE + 0.5 × 총 AD) × 스킬 증폭, 물리, 시전 시각.
- Q·W 시전은 `cast_spell` 을 부르고(주문검), `spend_mana`·`apply_haste_to_cooldown` 을 거친다. 나보리 쿨감은 트리스타나처럼 `on_basic_attack` 에서.

- [ ] **Step 1: 실패하는 테스트를 쓴다** (`tests/test_jhin.py`). 타깃은 방어력 0, 룬 없음이 기본이다.
  - `test_base_stats`: `Jhin(level=1)` 공속 0.625, `Jhin(level=18)` 공속 0.944. 마나·체력·방어 수치가 위와 같다.
  - `test_level_ad_pct_table`: `Jhin.LEVEL_AD_PCT` 가 위 18칸과 같다.
  - `test_passive_ad_no_items`: 1레벨 총 AD == approx(61 × 1.04, abs=0.01), 18레벨 == approx(195.55, abs=0.05).
  - `test_item_as_converts_to_ad_not_speed`: 18레벨 + `pd`: 공속 0.944 그대로, 총 AD == approx(135.80 × (1 + 0.44 + 0.35×0.25 + 0.30×0.65), abs=0.05).
  - `test_crit_multiplier_is_075`: 18레벨 + `ie` + `pd`, 첫 탄 `phys_base` == approx(총 AD × (1 + 0.5 × (0.75 × 2.3 − 1)), rel=1e-9).
  - `test_fourth_shot_crit_and_missing_hp`: 11레벨 무템, 타깃 체력 3000 중 1500. 4번째 탄 `phys_base + phys_onhit` == approx(총AD × 1.5 + 0.25 × 1500).
  - `test_fourth_shot_does_not_inflate_passive_ad`: `crit` 0.25 아이템 상태에서 4번째 탄 직전·직후 `total_ad` 가 같다.
  - `test_exec_pct_by_level`: 5→0.15, 6→0.20, 10→0.20, 11→0.25.
  - `test_reload_timing`: 1레벨, Q·W 끔, 타깃 체력 100000, K=1. `history[1:10]` 시각 == [0, 1.6, 3.2, 4.8, 7.3, 8.9, 10.5, 12.1, 14.6].
  - `test_q_cast_at_reload_start`: 1레벨, Q 켬(q_level=1, 쿨 7초), W 끔. `q_cast_times[:2]` == approx([4.8, 12.1]), 발사 시각은 위와 같다.
  - `test_w_lockout_after_shot`: 18레벨, W 켬, Q 끔. `w_cast_times[0]` == 0.0, 두 번째 발사 시각 == approx(1.0 + 0.15625/0.944, abs=1e-3).
  - `test_w_waits_for_shot_after_reload`: W 쿨이 4번째 탄 시각과 재장전 사이에 돌아오는 경우(쿨을 테스트에서 조작), W 는 재장전 뒤 첫 발사 시각에 쓰인다.
  - `test_q_w_damage_formula`: 이벤트의 raw 물리값이 위 식과 같다(18레벨, q_level=5, w_level=5).
  - `test_skills_wait_for_mana`: 마나 0 으로 시작하면 쿨이 돌아와도 Q·W 를 쓰지 않는다(트리스타나 테스트와 같은 방식).
- [ ] **Step 2: 실패를 확인한다** — `.venv/bin/python -m pytest tests/test_jhin.py -q` → `ImportError: cannot import name 'Jhin'`.
- [ ] **Step 3: `class Jhin(Champion)` 을 구현한다.** 트리스타나 클래스(`adc_sim/champion.py`)의 구조를 따른다.
  공속은 `current_attack_speed` 프로퍼티 재정의, 총 AD 는 `total_ad` 재정의. 4번째 탄의 확정 치명타와 0.75 배율은
  `get_one_hit_damage` 안에서 처리하되 패시브 AD 가 바뀌지 않게 한다. 독스트링에 출처(bin 필드·위키)와 가설 태그를 적는다.
- [ ] **Step 4: 통과를 확인한다** — `.venv/bin/python -m pytest tests/test_jhin.py tests/test_tristana.py -q` → 전부 PASS.
- [ ] **Step 5: 커밋** — `git add adc_sim/champion.py tests/test_jhin.py && git commit -m "feat(jhin): 진 챔피언 클래스(패시브·탄창·Q·W)" -- adc_sim/champion.py tests/test_jhin.py`

### Task 2: 오만 아이템 + 진 시뮬 모듈

**Files:**
- Modify: `adc_sim/data/items_data.py` (`ITEMS["hubris"]` 추가, `ITEM_CATALOG_NAMES["hubris"] = "오만"`)
- Modify(필요할 때만): `adc_sim/data/items_registry.py` (스탯 전용 동작이 없을 때)
- Create: `adc_sim/simulations/jhin.py`
- Test: `tests/test_jhin.py` (추가), `tests/test_jhin_sim.py`

**Interfaces:**
- Consumes: `Jhin(level, q_level, w_level)`(과제 1).
- Produces(`adc_sim/simulations/jhin.py`): `skill_levels(level) -> (q_level, w_level)`, `CORE_LEVELS`, `HALF_TIER_LEVELS`,
  `SHARD_AS = 0.10`, `SHARD_AD = 5.4`, `PACKAGES`, `DEFAULT_PACKAGE`, `CORE_POOL`, `CANDIDATES_BY_SLOT`, `CONTROL_PATHS`,
  `RUNES = {"lt": LethalTempo, "pta": PressTheAttack}`,
  `simulate_jhin_core_path(core_keys, core_tier, package=DEFAULT_PACKAGE, rune_cls=LethalTempo, shard_as=SHARD_AS, shard_ad=SHARD_AD, return_sustain=False) -> (dps, gold[, sustain])`,
  `simulate_jhin_half_tier(done_keys, next_key, comp_names, package=…, rune_cls=…, …) -> (dps, gold)`,
  `SimCache`, `build_spec(gamma=None)`, `main(gamma=None)`, `run_cli(args=None)`.
  과제 4 골든 테스트가 `simulate_jhin_core_path` 와 `_target(CORE_TARGET_STATS[tier])` 를 쓴다.

정할 것:
- 오만(DDragon 6697, 16.24.1): 2800골드, AD 55, 물리 관통 18, 스킬 가속 10, 조합 ("톱날 단검", "콜필드의 전투 망치").
  CDragon `items.cdtb.bin.json`·위키와 대조해 주석에 출처를 남긴다. 처치 스택 패시브는 모델 밖 `[H-HUBRIS-STATS-ONLY]`.
- 시뮬은 `adc_sim/simulations/tristana.py` 를 본뜬다: 아키타입 타깃·하프 코어 receding(γ = `discount_gamma("jhin")`)·단일 대상·
  `ADC_PACKAGES_VIABLE`·파편 공속 10% + AD 5.4. 보조 룬 CutDown.
- `CORE_POOL` = 트리스타나 풀 15종 + `"hubris"`. `CORE1_EXCLUDED = {"ldr", "mortal"}`, 윤탈은 2슬롯까지.
- `CONTROL_PATHS = {"오만-유무-무한-징수-도미닉": ("hubris", "pd", "ie", "collector", "ldr")}`.
- 스킬 오더 `[H-JHIN-SKILL]` Q>W>E: Q 1·4·5·7·9, W 2·8·10·12·13 레벨.
- CLI: `target=<아키타입>`, `rune=lt|pta`(기본 lt), γ 숫자.

- [ ] **Step 1: 실패하는 테스트**
  - `tests/test_jhin_sim.py::test_hubris_item`: `ITEMS["hubris"]` 가격 2800, stats `{"ad": 55, "lethality": 18, "cdr": 10}`,
    `create_item_from_key("hubris").cost == 2800`, `ITEM_CATALOG_NAMES["hubris"] == "오만"`.
  - `test_hubris_maps_from_ddragon`: `StaticData.load(allow_fetch=False).adc_key(6697) == "hubris"`.
  - `test_skill_levels`: `skill_levels(9) == (5, 2)`, `(11) == (5, 3)`, `(13) == (5, 5)`, `(1) == (1, 1)`.
  - `test_control_path_legal_and_in_pool`: 각 슬롯 키가 `CANDIDATES_BY_SLOT[slot]` 에 있고 `pen_rule_ok` 통과.
  - `test_core_path_runs_and_gold`: `simulate_jhin_core_path(("hubris","pd","ie"), 3)` 의 dps > 0, gold == 패키지 A 시작템 + 2800 + 2650 + 3500.
  - `test_pta_rune_differs`: 같은 경로에서 `rune_cls=PressTheAttack` 의 dps 가 LT 와 다르다.
- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_jhin_sim.py -q`.
- [ ] **Step 3: 구현** — `items_data` 키 추가, `simulations/jhin.py` 작성(헤드리스 안전: 표만 출력).
- [ ] **Step 4: 통과 확인** — `.venv/bin/python -m pytest tests/test_jhin.py tests/test_jhin_sim.py tests/test_tristana.py tests/coach/test_data_item_map.py -q`
  (마지막 파일 이름이 다르면 `ls tests/coach | grep item_map` 으로 찾는다). 그리고 `.venv/bin/python -m adc_sim.simulations.jhin` 이 끝까지 표를 낸다.
- [ ] **Step 5: 커밋** — `feat(jhin): 오만 아이템 + 진 1~5코어 탐색 시뮬` (자기 파일만).

### Task 3: 진 문서와 결과 기록

**Files:**
- Create: `docs/champions/jhin.md`
- Modify: `docs/champions/README.md`(표), `CLAUDE.md`(챔피언 표 한 줄), `tests/test_docs_structure.py`(`CHAMPIONS` 에 `"jhin"`),
  `docs/unmodeled.md`, `docs/architecture.md`(변경 기록)

정할 것:
- 문서는 `docs/champions/README.md` 의 일곱 절 틀. 모델·가설 표에 `[H-JHIN-AS-GROWTH]` `[H-JHIN-EXEC-NOCRIT]` `[H-JHIN-W-RECOVERY]`
  `[H-JHIN-SKILL]` `[H-HUBRIS-STATS-ONLY]` 와 4번째 탄 % 오르는 레벨(B·W 6·11 vs 나무위키 7·13, 다수 채택)을 적는다.
  연습 모드 확인법(18레벨 무템 AD 195.6 vs 216.3, W 뒤 다음 평타까지 시간)을 함정에 적는다.
- 결론: `python -m adc_sim.simulations.jhin`(브루저, LT)과 `rune=pta` 를 돌려 패키지 A 의 1~5코어 궤적과 컨트롤 대비를 표로 남긴다.
  `target=dealer` 도 한 번 돌려 다르면 한 줄 남긴다. 날짜 2026-12-15, 패치 26.24.
- `docs/unmodeled.md`: 진 E·R, Q 튕김, W 투사체 시간, 오만 처치 스택.
- `docs/architecture.md`: 새 파일 두 개(`adc_sim/simulations/jhin.py`, `docs/champions/jhin.md`)와 사유·승인(스펙 2026-12-15).

- [ ] **Step 1**: 문서를 쓴다. **Step 2**: `.venv/bin/python -m pytest tests/test_docs_structure.py -q` PASS.
- [ ] **Step 3: 커밋** — `docs(jhin): 진 챔피언 문서·결론·미모델 목록` (자기 파일만).

### Task 4: 코치 어댑터에 진 연결

**Files:**
- Modify: `coach/reco/adapter.py` (`CHAMPIONS["Jhin"]`, `_CHAMP_ALIASES` 에 `"jhin"`·`"진"`)
- Test: `tests/coach/test_reco_adapter.py` (골든 추가)

**Interfaces:**
- Consumes: `simulate_jhin_core_path`, `skill_levels`, `CORE_LEVELS`, `CORE_TARGET_STATS`, `_target`(과제 2).
- Produces: `ChampionModel("Jhin", ("q", "w"), "QWE", None, yuntal_purchase_crit=0.0,
  default_extras={"shard_as": 0.10, "shard_ad": 5.4}, phys_share=1.0, sim_module="jhin")`.

- [ ] **Step 1: 실패하는 테스트** — `test_golden_jhin_core` 를 경로 `("hubris",)`·1, `("hubris","pd","ie")`·3,
  `("yuntal25","hubris")`·2(윤탈 구매 코어 0% 규약), `("hubris","pd","ie","collector","ldr")`·5 로, 그리고 PtA 한 건.
  패키지 A(도란검·광전사·핏빛길 → `rune_lifesteal`), 상대오차 1e-6, `item_cost == gold`. `resolve_champion("진") == "Jhin"`.
- [ ] **Step 2**: `.venv/bin/python -m pytest tests/coach/test_reco_adapter.py -q` 실패 확인.
- [ ] **Step 3**: 테이블에 추가. 생성자 인자(`q_level`·`w_level`)가 어댑터 `build_champion` 의 스킬 루프와 맞는지 확인한다.
- [ ] **Step 4**: 같은 명령 PASS + `tests/coach/test_reco_recommender.py -q` PASS.
- [ ] **Step 5: 커밋** — `feat(coach): 진 엔진 추천 연결(어댑터 골든)` (자기 파일만).

---

## 갈래 B — 통계 추천과 코치 수정

### Task 5: OP.GG 클라이언트 · 응답 해석 · 캐시

**Files:**
- Create: `coach/reco/opgg.py`
- Create: `tests/coach/fixtures/opgg/jhin_adc_ko.json`(받아 둔 응답 원문), `tests/coach/fixtures/opgg/lane_meta_all.json`(한 번 받아 저장)
- Test: `tests/coach/test_reco_opgg.py`

**Interfaces (Produces):**
- `parse_compact(text: str) -> dict` — OP.GG 압축 텍스트(`class X: a,b` 헤더 + `X(...)` 본문)를 중첩 dict 로.
- `@dataclass(frozen=True) class BuildStats`: `champion_key: str`, `position: str`, `version: str`(OP.GG 데이터 패치 "16.24"),
  `core: tuple[int, ...]`, `boots: tuple[int, ...]`, `starter: tuple[int, ...]`,
  `later: tuple[tuple[int, ...], ...]`(4·5·6번째 순번마다 후보 아이템 id 를 응답 순서대로 — 픽스처면
  `((3036, 3094, 3031), (3094, 3026, 3036), (3026, 3072, 3095))` — 헤더 필드 순서상 [3031, 6697, 6676] 은 `last_items` 다), `sample: int`, `win_rate: float`,
  `fetched_at: float`, `stale: bool = False`.
- `opgg_champion_name(name_en: str) -> str` — `"Miss Fortune"`→`"MISS_FORTUNE"`, `"Kai'Sa"`→`"KAISA"`, `"Jhin"`→`"JHIN"`.
- `opgg_position(live_position: str) -> str | None` — BOTTOM→adc, UTILITY→support, MIDDLE→mid, JUNGLE→jungle, TOP→top, 그 외 None.
- `class OpggClient(url="https://mcp-api.op.gg/mcp", client_app="lolcoach/1.0", timeout=8.0, transport=None)`:
  `champion_analysis(champion: str, position: str) -> dict`, `lane_meta() -> dict`.
  `transport(payload: dict, headers: dict) -> (status: int, headers: dict, body: str)` 를 주입할 수 있다(테스트용).
- `load_build(champion_key, live_position, sd, *, client=None, cache_root=None, now=None) -> BuildStats | None`.
  캐시 경로 `<cache_root 기본 ~/.lolcoach/cache/builds>/<sd 패치 "16.24">/<CHAMP>_<position>.json`, 레인 메타는 같은 폴더 `_lane_meta.json`.

정할 것:
- 프로토콜: POST JSON, 헤더 `Content-Type: application/json`, `Accept: application/json, text/event-stream`.
  `initialize`(protocolVersion "2025-06-18", clientInfo {name "lolcoach", version "1.0"}) → 응답 헤더 `mcp-session-id` 를
  이후 요청에 `Mcp-Session-Id` 로 → `notifications/initialized` → `tools/call`. 본문은 JSON 이거나 SSE(`data: {…}` 줄)일 수 있다.
- 분석 호출 인자: `game_mode "ranked"`, `lang "ko_KR"`, `tier "emerald_plus"`(op.gg 사이트 기본과 같게 — 내 결정),
  `desired_output_fields` 는 픽스처 요청과 같은 목록(`champion`, `position`, `data.summary.average_stats.{…}`, `data.core_items…`,
  `data.boots…`, `data.starter_items…`, `data.fourth_items[]…`, `data.{fifth_items,sixth_items}`, `data.trends.pick.{…}`).
- 레인 메타: `lol_list_lane_meta_champions`, `position "all"`, 필드 `data.positions.<lane>[].{champion,play,role_rate}`.
  최다 포지션 = 그 챔피언의 `play` 가 가장 큰 레인. 레인 메타 응답의 `champion` 표기는 실제 응답으로 확인한다.
- 받은 아이템 id 중 `sd.item(id)` 가 없는 것은 버린다. 패치(`sd.version` 의 앞 두 자리)마다 챔피언·포지션당 한 번만 받는다.
- 네트워크·파싱 실패: 예외를 밖으로 내지 않는다. 더 낮은 패치 폴더의 같은 파일이 있으면 `stale=True` 로 돌려주고, 없으면 None.
- 픽스처 원문: `.superpowers/sdd/2026-12-15-jhin-and-stats-fallback/fixtures/opgg_jhin_call.body`(컨트롤러가 복사해 둔다).
  레인 메타 픽스처는 실제로 한 번 받아 저장한다(챔피언 통계뿐이라 공개 저장소에 넣어도 된다).
  같은 실호출로 `"MISS_FORTUNE"`·`"KAISA"` 가 분석 도구에서 통하는지 확인해 보고서에 적는다.

- [ ] **Step 1: 실패하는 테스트**
  - `test_parse_compact_jhin`: 픽스처 → `["champion"] == "진"`, `["data"]["core_items"]["ids"] == [6697, 3046, 3031]`,
    `["data"]["boots"]["ids"] == [3009]`, `["data"]["fourth_items"][0]["ids"] == [3036]`, `["data"]["trends"]["pick"]["version"] == "16.24"`,
    `["data"]["summary"]["average_stats"]["play"] == 180746`.
  - `test_build_stats_from_fixture`: core (6697, 3046, 3031), boots (3009,), later[0] == (3036, 3094, 3031), sample 180746, version "16.24".
  - `test_opgg_names_and_positions`: 위 이름 셋과 포지션 다섯 + `""`·`"NONE"` → None.
  - `test_client_session_flow`: 가짜 transport 가 받은 메서드 순서 == ["initialize", "notifications/initialized", "tools/call"],
    두 번째부터 `Mcp-Session-Id` 헤더가 있다. SSE 본문도 같은 결과로 해석된다.
  - `test_request_arguments_are_minimal`: tools/call 인자 키 집합 ⊆ {game_mode, champion, position, lang, tier, desired_output_fields, client_app}.
  - `test_cache_roundtrip`(tmp_path): 첫 호출은 transport 를 부르고 파일을 쓰며, 두 번째는 부르지 않는다.
  - `test_stale_cache_on_network_error`: "16.23" 폴더에만 캐시가 있고 transport 가 예외 → `stale is True`, core 동일.
  - `test_unknown_ids_dropped`: 응답에 없는 id 99999 를 끼우면 결과에서 빠진다.
  - `test_most_played_position_from_lane_meta`: 레인 메타 픽스처로 진 → "adc".
  - `test_load_build_empty_position_uses_lane_meta`: `load_build("Jhin", "", sd, client=가짜)` 가 분석 도구를 `position="adc"` 로 부른다.
- [ ] **Step 2**: `.venv/bin/python -m pytest tests/coach/test_reco_opgg.py -q` 실패 확인.
- [ ] **Step 3**: 구현(`urllib.request`, 새 의존성 없음).
- [ ] **Step 4**: 같은 명령 PASS.
- [ ] **Step 5: 커밋** — `feat(coach): OP.GG 빌드 통계 클라이언트·캐시` (자기 파일만).

### Task 6: 통계 추천 규칙 + 앱·오버레이·요약 연결

**Files:**
- Create: `coach/reco/stats_fallback.py`
- Modify: `coach/reco/types.py`(`TAG_STATS = "[통계]"`), `coach/app.py`(통계 모드 전환·추천 읽기 경로 하나로),
  `coach/overlay/state.py`(`buy.source`), `coach/overlay/web/overlay.js`(출처 표시), `coach/agent/prompts.py`(태그 설명),
  `coach/io/commands.py`(즉답 문구)
- Test: `tests/coach/test_reco_stats_fallback.py`, 기존 `tests/coach/test_overlay_state.py`·`test_agent_summary.py`·`test_io_commands.py`·`test_app_replay.py` 에 추가

**Interfaces:**
- Consumes: `BuildStats`, `load_build`, `opgg_position`(과제 5), `StaticData.recipe_purchase/recipe_cost/item`.
- Produces:
  - `recommend_from_build(build: BuildStats, owned_ids: Sequence[int], gold: float, sd) -> Recommendation | None`
  - `is_sr_mode(game_mode: str, map_number: int | None) -> bool` — 맵 11 이고 `CLASSIC`·`SWIFTPLAY`·`PRACTICETOOL` 일 때만 참
    (`SWIFTPLAY` 표기는 `[Hypothesis]`).
  - `class StatsReco(sd, *, client=None, cache_root=None, loader=load_build)`: `ensure(champion_key, live_position, game_mode, map_number)`
    (처음 한 번 백그라운드 스레드로 로드 시작, SR 이 아니면 아무것도 안 함), `recommendations(owned_ids, gold) -> list[Recommendation]`
    (로드 전 `[]`, 실패하면 `[미지원]` 한 줄 "이 챔피언은 추천 데이터가 없어요"), `status: str`.

규칙(스펙 §3):
- 순서 = [코어1, 통계 1순위 신발, 코어2, 코어3, 그다음 later 의 순번마다 "아직 없고 앞에서 고르지 않은 첫 후보"].
  이미 가진 것은 건너뛴다. 신발은 그 id 를 갖고 있거나 `from_ids` 에 1001(장화)이 든 아이템을 가지면 완료다. 첫 미보유 항목이 "목표".
- 지금 살 것: 목표 전체 지불액(`sd.recipe_cost(목표, 보유)`) ≤ 골드면 목표 자체. 아니면 목표 조합 트리의 노드 중
  보유품으로 이미 채워진 것을 빼고, `sd.recipe_cost(노드, 보유)` ≤ 골드인 것 가운데 지불액이 가장 큰 것. 없으면 저축(빈 튜플, 0).
- `Recommendation`: `mdpg_now`·`score` 는 `math.nan`(기존 `[미지원]` 과 같은 표기), `dps_*` 0, `tags = (TAG_STATS,)`,
  `reason = "엔진 미지원 — 통계 추천(OP.GG {version}, {position}, 표본 {sample:,}판, 승률 {win:.0%})"`, 낡은 캐시면 `"(지난 패치 자료)"` 를 붙인다.
- 앱: `input_from_state` 가 `UnsupportedChampion` 을 내면 엔진 추천을 끄고 `StatsReco` 로 바꾼다. 오버레이·규칙 변수·LLM 요약·
  "지금 뭐 사?" 가 읽는 추천은 모두 한 함수(`CoachApp` 의 추천 접근자 — `_probe_reco` 의 `get` 과 `_rule_extra` 가 지금 따로 읽는다)를 거친다.
  자기 점검 줄: `"{챔피언}: 엔진 미지원 — 통계 추천(OP.GG)"`.
- 오버레이 `buy` 에 `"source": "engine" | "stats"`. `stats` 면 `mdpg` 는 `null`, 메타 줄의 mDPG 자리에 "통계 · OP.GG".
- 요약(`coach/agent/summary._reco`)에 NaN 이 들어가지 않는다(이미 걸러지면 테스트만 추가). 프롬프트에 `[통계]` 뜻:
  "엔진이 모르는 챔피언이라 OP.GG 빌드 순서로 고른 추천. DPS 계산 아님".
- 즉답: 태그에 `[통계]` 가 있으면 "통계로는 …" 으로 시작한다.

- [ ] **Step 1: 실패하는 테스트** (`StaticData.load(allow_fetch=False)` 사용, 빌드는 픽스처의 진 통계를 `champion_key="MissFortune"` 로 바꿔 쓴다)
  - `test_buy_most_expensive_affordable_component`: 보유 없음·골드 900 → 지금 살 것 (1036,) 지불 350, 목표 6697.
  - `test_buy_component_1000`: 골드 1000 → (3134,) 1000.
  - `test_buy_next_component_with_partial`: 보유 [3134]·골드 1100 → (3133,) 1050.
  - `test_owned_long_sword_discounts_component`: 보유 [3134, 1036]·골드 800 → (3133,) 700.
  - `test_buy_target_when_affordable`: 보유 [3134]·골드 1800 → (6697,) 1800.
  - `test_boots_after_first_core`: 보유 [6697]·골드 2000 → 목표 3009.
  - `test_later_items_after_core`: 보유 [6697, 3009, 3046, 3031] → 목표 3036(4번째 순번의 첫 미보유, 도미닉 경의 인사).
  - `test_stats_rec_fields`: 태그 `("[통계]",)`, reason 에 "OP.GG", mdpg NaN.
  - `test_is_sr_mode`: (CLASSIC, 11)·(PRACTICETOOL, 11) 참, (ARAM, 12)·(URF, 11) 거짓.
  - `test_practice_tool_starts_loading`: `ensure("MissFortune", "", "PRACTICETOOL", 11)` → 가짜 loader 가 `live_position=""` 로 한 번 불린다.
    `ensure(..., "ARAM", 12)` 는 loader 를 부르지 않는다.
  - `test_stats_reco_never_blocks`: 3초 자는 가짜 loader 로 `ensure` → `recommendations` 가 0.1초 안에 `[]`.
  - `test_overlay_buy_stats_source_has_null_mdpg`(`test_overlay_state.py`): `source == "stats"`, `mdpg is None`, `json.dumps(..., allow_nan=False)` 성공.
  - `test_summary_stats_reco_has_no_nan`(`test_agent_summary.py`): `_reco(rec)` 에 mdpg·score 키 없음, tags 에 "[통계]".
  - `test_quick_buy_stats_prefix`(`test_io_commands.py`): 즉답이 "통계로는" 으로 시작.
  - `test_unsupported_champion_switches_to_stats`(`test_app_replay.py` 또는 새 파일): 엔진 미지원 챔피언 상태 + 가짜 `StatsReco` →
    허브 추천 1순위 태그가 "[통계]", `features` 에 "통계 추천(OP.GG)".
- [ ] **Step 2**: `.venv/bin/python -m pytest tests/coach/test_reco_stats_fallback.py tests/coach/test_overlay_state.py tests/coach/test_agent_summary.py tests/coach/test_io_commands.py tests/coach/test_app_replay.py -q` 실패 확인.
- [ ] **Step 3**: 구현. 오버레이 JS 는 기존 메타 줄 구성(`coachBuy`)에 출처만 더한다.
- [ ] **Step 4**: 같은 명령 PASS, 그리고 `.venv/bin/python -m pytest tests/coach -q -k "not reco_adapter"` PASS.
- [ ] **Step 5: 커밋** — `feat(coach): 엔진 미지원 챔피언의 OP.GG 통계 추천` (자기 파일만).

### Task 7: 작은 음성·문구 수정

**Files:**
- Modify: `coach/agent/coach_agent.py`(`VOICE_HINT`), `coach/live/spells.py`(조사), `coach/agent/tools.py:422`(조사)
- Test: `tests/coach/test_agent_loop.py` 또는 `test_agent_prompts.py`, `tests/coach/test_live_spells.py`

정할 것:
- 음성 힌트: 교전 중(`hub.flags.get("fight")` 참)이면 `"(음성 질문입니다. 교전 중이니 한 문장으로 짧게 답하세요.)"`,
  아니면 `"(음성 질문입니다. 2~3문장으로 답하세요.)"`. 캐시 접두부는 건드리지 않는다(사용자 턴 안의 문구만).
- 조사: `"…이(가)"` → 받침에 따라 "이"/"가"(`"점멸이"`, `"정화가"`). 도우미 `josa_iga(word) -> str` 는 `coach/live/spells.py` 에 두고
  `tools.py` 는 그것을 import 한다. 한글이 아니면 "이(가)" 그대로.

- [ ] **Step 1: 실패하는 테스트** — `test_voice_hint_depends_on_fight`(두 경우의 사용자 턴 문구), `test_josa_iga`("점멸"→"점멸이",
  "정화"→"정화가", "Flash"→"Flash이(가)"), 주문 돌아옴 알림 문구에 "이(가)" 가 없다.
- [ ] **Step 2~4**: `.venv/bin/python -m pytest tests/coach/test_agent_loop.py tests/coach/test_agent_prompts.py tests/coach/test_live_spells.py tests/coach/test_agent_tools.py -q` 실패 → 구현 → PASS.
- [ ] **Step 5: 커밋** — `fix(coach): 음성 답 길이는 교전 중에만 한 문장 + 주문 알림 조사` (자기 파일만).

### Task 8: 코치 문서

**Files:**
- Modify: `docs/coach/DESIGN.md`(§4 에 통계 추천 계약·`[통계]` 태그·`buy.source`), `docs/coach/README.md`(OP.GG 사용·캐시 위치·끄는 법),
  `docs/coach/NEXT.md`(실게임 확인 항목: 진 추천, 미스 포츈 통계 추천, W 후딜 연습 모드 확인, 18레벨 AD), `coach/CLAUDE.md`(지원 챔피언에 진, 통계 대체 한 줄)

- [ ] **Step 1**: 문서를 고친다(파일 경로는 루트 기준 백틱). **Step 2**: `.venv/bin/python -m pytest tests/test_docs_structure.py -q` PASS.
- [ ] **Step 3: 커밋** — `docs(coach): 통계 추천·진 지원 반영` (자기 파일만).

---

## 마무리(컨트롤러)

- 전체 테스트 `.venv/bin/python -m pytest tests -q`, 번들 점검 `bundle_changes()` 가 `[]`.
- 전 브랜치 최종 리뷰(Fable 조언자) 후 한 번의 수정 묶음.

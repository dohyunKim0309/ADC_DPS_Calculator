# 코그모 — W 최대 체력 비례 온힛과 Q 공속으로 싸우는 마법·온힛 평타 캐리

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `CogMaw` in `adc_sim/champion.py` · 탐색 `adc_sim/simulations/cogmaw.py` |
| | 순차 DP 파일럿 `adc_sim/simulations/cogmaw_sequential.py` |
| 실행 | `python -m adc_sim.simulations.cogmaw [gamma]` — 기본. 1~5코어 receding-horizon, 표만 출력 |
| | `python -m adc_sim.simulations.cogmaw legacy-ranking` — 4코어 전수 랭킹 + 패키지 비교 + 그래프. `plt.show()` 로 멈춘다 |
| | `python -m adc_sim.simulations.cogmaw_sequential` — 순차 DP 파일럿, 표만 출력, 약 18초(2026-12-14 측정) |
| 컨트롤 빌드 | `guinsoo-navori-terminus-wit` — 실전 메타(`CONTROL_PATH`). 표시 전용 크리 레퍼런스 `c44-pd-ldr-ie`(`CONTROL2_PATH`) |
| 룬·패키지 | 키스톤 치명적 속도(LT)·집중 공격(PtA) 두 가지, 보조 CutDown 고정. 시작 패키지 `ADC_PACKAGES` A·B |
| γ·순위 규칙 | γ 0.8(`DEFAULT_DISCOUNT_GAMMA`, 예외 없음). 기본 탐색은 score 최대, legacy 는 rel_dpg_score |
| 타깃 | 옛 단일 고정 표의 모듈 사본(`CORE_TARGET_STATS`) — 아키타입 미적용. 값은 `adc_sim/CLAUDE.md` 의 타깃 아키타입 절 |
| 수치 기준 | 4소스 교차검증(LoL Wiki · DDragon 16.13.1 · Meraki · 나무위키 2026-06-26) 위에 16.24 갱신(2026-12-13) |
| 테스트 | `tests/test_cogmaw_basic.py` · `tests/test_cogmaw_w.py` · `tests/test_cogmaw_qe.py` · `tests/test_cogmaw_r.py` |
| | `tests/test_cogmaw_sim.py` · `tests/test_cogmaw_ranking.py` · `tests/test_cogmaw_pkg_compare.py` |
| | `tests/test_cogmaw_sequential.py` |
| | `tests/test_dusk_dawn.py` · `tests/test_navori_witend.py` · `tests/test_c44_range.py` |

## 모델

데미지 모델·마나 모델·스킬 시전 채널은 공통이다 — `adc_sim/CLAUDE.md`. 여기에는 코그모 고유의 것만 둔다.
코그모는 시전형이라 스킬마다 `mana_cost` 로 막는다(R 만 `_cost` 가 스택으로 계산).

- **기본 스탯**: AD 61(성장 3.1), 공속 0.665(계수 0.665, 성장 2.65%), 사거리 500, 마나 325(+40), MP5 8.75(+0.7).
  체력·방어 스탯은 EHP 전용이다.
- **시전 흐름**: t=0 에 W 를 수동 시전하고, 이후 W → Q → E → R 순으로 쿨·마나가 되는 대로 자동 시전한다.
- **스킬 피해에는 증폭·그림자불꽃이 붙지 않는다.** Q·E·R 은 엔진 스킬 경로라 경감만 받는다.
  아이템 `on_skill_hit`(마나무네류)만 더해진다. 아지르와 규약이 다르다 — 함정 참조.

### W — 버프형 온힛 [H-KOG-2]

- 쿨 관리형 버프다. 지속 8초(`W_DURATION`), 쿨 17초(`W_CD`, 스킬 가속 적용), 마나 40. 켜져 있는 동안 재시전하지 않는다.
- 켜져 있는 동안 평타 온힛 = 대상 최대 체력 × (`W_PCT` 3 / 3.75 / 4.5 / 5.25 / 6% + 0.00015 × AP) 마법 피해.
  AP 100 당 +1.5%p 다.
- `get_champion_onhit` 경로라 베이스가 구인수 2회, 황혼과 새벽 +1회, 대미지 증폭, 그림자불꽃을 그대로 적용한다.
- **C44 확대 증폭이 W 온힛에도 붙는다** [H-C44-KOGW-BUG-1]. 인게임 일시 버그를 재현한 것이다.
  C44 확대 = min(1, 사거리 ÷ 500) × 10% 라 사거리 500 인 코그모는 늘 10% 다(`HextechScopeC44.get_damage_modifier`).

### Q — 패시브 공속 + 액티브 감소 [H-KOG-3] [H-KOG-4]

- 패시브: 추가 공속 5 / 10 / 15 / 20 / 25% 를 상수로 더한다. 생성 시 1회 반영하고 시전 시 해제는 무시한다.
- 액티브: 마법 80~260 + 0.9 AP. 대상 방어력·마저를 그 시점 값의 16~32% 만큼 4초 깎는다.
  다시 걸면 이전 감소를 되돌린 뒤 새로 깎는다(중첩 없음). 감소가 관통보다 먼저다. 쿨 7초(전 랭크), 마나 40.

### E — 마법 피해 [H-KOG-4]

- 마법 70~230 + 0.65 AP. 쿨 12초, 마나 40 / 55 / 70 / 85 / 100.

### R — 잃은 체력 비례 포격 [H-KOG-5]

- 마법 `(100/140/180 + 0.75 × 추가 AD + 0.35/0.40/0.45 × AP) × 잃은 체력 배율`. 추가 AD = `total_ad − base_attack_ad`.
- 배율: 대상 체력 40% 이하면 ×2, 그 위는 1 + (5/6) × 잃은 체력 비율(40% 에서 ×1.5 에 닿는다).
- 쿨 2 / 1.5 / 1초. 마나 = 40 + 40 × 스택(최대 9스택 = 400). 마지막 시전 8초 뒤 스택이 0 으로 돌아간다.
  마나 램프가 R 연타를 자연스럽게 막는다.

### 황혼과 새벽 (`dawn`) [H-DAWN-1]

- 3100골드, AP 60 · 공속 20% · 스킬 가속 20 · 체력 300. 체력은 생존·EHP 지표 전용이고 DPS 에 영향이 없다.
- 주문검: 스킬을 쓰면 다음 평타에 (기본 AD 75% + AP 10%) 마법 버스트를 한 번 더한다(`DuskAndDawn.on_hit`, 1회 소비).
- 같은 강화 평타에 **온힛 1회 추가**. `get_extra_onhit_applications` 가 가산이라 구인수 2회와 합쳐 3회가 된다.
  버스트는 첫 적용에서만 나온다. 코그모 W 최대 체력 피해·내셔 온힛과 맞물리는 지점이다.
- 내부 쿨 2초, 장전 시각 기준(정수 약탈자와 같은 방식). 회복 효과는 무시한다.
- 코그모는 W·Q·E·R 모두 `cast_spell` 을 불러 장전한다.

### 나보리 명멸검 (`navori`) [H-NAVORI-1]

- 2650골드, 공속 40% · 치명타 25%. 이속 4% 는 모델하지 않는다.
- 패시브: 평타마다 Q·W·E 의 남은 쿨 ×0.85. R 은 제외, 치명타와 무관하다.
- 아이템은 플래그(`is_navori`)와 계수(`ability_cdr_per_attack`)만 들고 있다. 쿨감은 엔진이 평타당 1회 부르는
  `on_basic_attack` 에서 한다 — `on_hit` 에 두면 구인수 적용 횟수만큼 곱해지기 때문이다.
- 이 훅을 구현한 챔피언만 효과를 받는다: 코그모(Q·W·E)와 트리스타나(Q·E). 다른 챔피언은 스탯만 받는다.

### 마법사의 최후 (`wit`)

- 2800골드, 공속 50% · 마저 45(EHP 전용) · 강인함 20%(모델하지 않음).
- 온힛 45 마법(`WitsEnd.on_hit`). 구인수 2회와 황혼 가산을 그대로 받는다.

### 모델하지 않은 것

- 스킬 레벨 튜닝(코어별 레벨표가 단순화돼 있다 — 탐색 설정 참조). `docs/unmodeled.md` §3 의 todo 다.
- Q 패시브 공속의 시전 시 해제, 스킬 피해의 증폭·그림자불꽃.
- 고속 연사포(`rfc`)·스태틱의 단검(`statikk`)의 온힛 — 0 을 돌려준다(`docs/unmodeled.md` §2). 둘 다 후보 풀에 있다.

## 가정과 가설

수치·가설의 원본 레지스터는 `docs/superpowers/specs/2026-06-29-mana-resource-overhaul.md` §4.4 와
구현 계획 `docs/superpowers/plans/2026-06-30-cogmaw-phase1.md` 다.

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| [H-KOG-1] | AD 성장 — 지금 코드 값 3.1 | 가설, 값은 16.24 로 갱신 | spec §4.4 · 16.24 갱신 2026-12-13 |
| [H-KOG-2] | W = 쿨 관리형 버프(8초·17초·마나 40), 온힛 (pct + 0.00015·AP) × 최대 체력 | 가설 | spec §4.4 |
| [H-KOG-3] | Q 패시브 공속 상수(시전 시 해제 무시) | 가설 | spec §4.4 |
| [H-KOG-4] | Q 방어력·마저 % 감소(감소 → 관통 순), Q·E·R 쿨마다 시전 | 가설 | spec §4.4 |
| [H-KOG-5] | R 추가 AD 정의, 잃은 체력 연속 배율, 마나 램프 | 가설 | spec §4.4 |
| [H-KOG-6] | 빌드 풀·컨트롤·룬. 윤탈은 위치 구분 없이 치명타 25%, 정렬 집합으로 dedup | 가설 | spec §4.3·§4.4, `get_cogmaw_4core_top1_build` |
| [H-C44-KOGW-BUG-1] | C44 확대가 W 온힛에도 붙는 인게임 버그 재현 | 사용자 확인 | 2026-07-06. 라이엇이 고치면 제거 |
| [H-DAWN-1] | 황혼과 새벽 수치·주문검·온힛 +1 가산 | 가설(3소스 교차검증) | 나무위키 · LoL Wiki V26.09 · CDragon id2510 |
| [H-NAVORI-1] | 나보리 평타당 쿨 ×0.85, 평타 훅에서 처리 | 가설(교차검증) | LoL Wiki · CDragon |
| — | 코어별 스킬 레벨: W 선마 → Q, 코어가 오를수록 단순 증가 | 가정, 튜닝 미완 | `_skill_levels_for_core` |
| — | 5코어 후보 = 1~4코어 후보 합집합 | 가정(승인된 규칙, 조정 지점) | `CORE5_CANDIDATES` 주석 |
| — | 마나 수치 | 확정 | DDragon 16.13.1, 2026-06-29. E 마나만 16.24 갱신 |

## 탐색 설정

- **레벨**: 코어 1~5 = 9 / 11 / 13 / 15 / 17(`CORE_COGMAW_LEVELS`).
- **스킬 레벨** Q / W / E / R: 1코어 1/2/1/1 · 2코어 2/3/1/2 · 3코어 3/4/2/2 · 4코어 4/5/3/2 · 5코어 5/5/4/3.
- **시작**: 패키지 A(도란검 + 광전사 + 핏빛길) 또는 B(도란활 + 탐욕의 군화 + 민첩함). K=2.

### 후보 풀 `COGMAW_CORE_CANDIDATES`

기본 탐색·legacy·power_compare top1 이 같은 풀을 쓴다.

| 슬롯 | 아이템 |
|---|---|
| 1~4코어 전부 | guinsoo · kraken · nashor · terminus · bot · pd · ie · shadowflame · dawn · navori · wit · c44 |
| 1~2코어만 | statikk · storm · yuntal |
| 1~3코어 | rfc |
| 2~4코어 | void |
| 3~4코어 | ldr · rabadon |
| 4코어만 | mortal |
| 5코어 | 위 20종 합집합(`CORE5_CANDIDATES`) |

- 제약: 같은 아이템 중복 금지, 관통 배타 `pen_rule_ok`.

### 기본 탐색 (`main`)

- 시나리오 = 키스톤 LT·PtA × 패키지 A·B = 4개. 시나리오마다 1~5코어 궤적, 슬롯별 대안 상위 3을 출력한다.
- 매 슬롯에서 남은 슬롯의 합법 조합을 전부 열거해 `_score_combo` 가 가장 큰 조합의 첫 아이템을 확정한다(greedy).
- `_score_combo` = Σ γ^k × ΔDPS ÷ (Δ골드 ÷ 1000). Δ 는 그 코어 값에서 결정 직전 상태 값을 뺀 것이다.
  기준이 결정 직전 상태에 고정된 **앵커 누적식**이고 하프 코어는 없다. 증분식 score 와는 다른 식이다(`adc_sim/CLAUDE.md`).
- 시뮬 메모 `SimCache` 의 키는 정렬된 아이템 집합이다(윤탈 위치 구분 없음).

### legacy 4코어 전수 랭킹 (`main_legacy_ranking`)

- 1~4코어 전수 경로 × 패키지 A·B 를 시뮬하고, 정렬 집합별로 가중 DPG 가 가장 높은 순서 하나만 남긴다.
- 컨트롤은 `CONTROL_PATH` 순서로 고정해 넣는다. 룬별 표 2개(LT, PtA) — 상위 30 + [CTRL]·[CTRL2].
- 표 뒤에 패키지 A/B rel_dpg 비교표(상위 10 + 컨트롤 두 줄)를 룬별로 낸다. 그래프는 LT 기준 1장.
- **power_compare**: `get_cogmaw_powercompare_builds` — best = LT·PtA 각 top1 중 절대 가중 DPG 가 높은 쪽,
  basic(meta) = 컨트롤 + LT 랭킹의 최적 패키지. 룬별 rel_dpg 는 기준선이 달라 절대 파워로 고른다.

### 순차 최적 빌드 탐색 파일럿 (`cogmaw_sequential`)

- 기존 가중 랭킹과 **병행**하는 파일럿이다(대체 아님). 설계 `docs/superpowers/specs/2026-07-06-cogmaw-sequential-ranking-design.md`.
- 가치 함수 `W(S) = max_x γ·(power(S∪x) + W(S∪x))`, 5코어에서 0. power 는 그 집합을 다 산 시점의 DPS 또는 DPG 로,
  마지널이 아니라 **절대값**이다. 1코어 항부터 γ 가 한 번 곱해진다.
- 후보는 `COGMAW_CORE_CANDIDATES` 1~4 + 5코어 합집합, 제약은 같다. 후보가 바닥나면 그 자리에서 끝난다.
- 시나리오 = LT·PtA × 패키지 A·B × 지표 DPG·DPS = 8표. 표마다 궤적, 분기점 대안 상위 3, [CTRL]·[CTRL2] 의 같은 척도 할인합.
  컨트롤은 4아이템이라 5코어는 최적 연속을 붙여 잰다(`evaluate_fixed_path`).
- 시뮬은 `simulate_cogmaw_core_path` 를 정렬 집합으로 부른다(`PowerCache`, DPS·DPG 가 캐시 공유).
- `--with-top1` 인자는 파싱만 하고 동작은 없다.

## 결론

해당 없음 — 현재 결론표가 기록돼 있지 않다. 위 실행 명령으로 만든다.

## 함정

- 컨트롤 `guinsoo-navori-terminus-wit` 의 키가 풀에서 빠지면 `RuntimeError` 다. [CTRL2] 는 빠져도 조용히 생략된다.
- 코그모 Q·E·R 은 증폭·그림자불꽃을 안 받지만 아지르 스킬은 받는다 [H-AZIR-8]. 두 챔피언의 스킬 딜을 비교할 때 감안한다.
- 윤탈은 구매 코어에도 치명타 25% 다 — 다른 챔피언의 구매 코어 할인 가정과 다르다 [H-KOG-6].
- 기본 탐색 점수는 앵커 누적식이라 유나라·카이사·아지르의 score 와 크기를 나란히 비교하지 않는다.
- γ 는 모듈이 `DEFAULT_DISCOUNT_GAMMA` 를 직접 읽는다. `RANKING_GAMMA_OVERRIDES` 에 코그모를 넣으면 반영되지 않고
  `tests/test_ranking_scoring.py` 가 실패한다.
- legacy-ranking 은 끝에 `plt.show()` 로 멈춘다. 기본 탐색과 `cogmaw_sequential` 은 표만 출력한다.
- [H-C44-KOGW-BUG-1] 이 인게임에서 고쳐지면 `CogMaw.get_champion_onhit` 의 C44 블록을 지운다.

## 이력

- 2026-06-26~30: 4소스 교차검증 수치와 Phase 1 구현(W·Q·E·R, 마나 하드 바운드).
- 2026-06-30: 황혼과 새벽 추가. 나보리·마법사의 최후 추가, 키스톤 2종(LT·PtA) 랭킹.
- 2026-07-01: 컨트롤을 실전 메타 `guinsoo-navori-terminus-wit` 로 바꿨다.
- 2026-07-05: C44 를 풀에 넣었다(26.13 버프). 패키지 A/B 비교표와 [CTRL2] `c44-pd-ldr-ie` 고정 표시.
  설계 `docs/superpowers/specs/2026-07-05-cogmaw-c44-pkgcompare-design.md`.
- 2026-07-06: C44 증폭을 평타 물리 기본 피해로 되돌리고 W 온힛 버그만 따로 모델했다 [H-C44-KOGW-BUG-1]. 순차 DP 파일럿 추가.
- 2026-08-08: 기본 CLI 가 1~5코어 receding-horizon 으로 바뀌고 4코어 전수 랭킹은 `legacy-ranking` 으로 남았다.
- 2026-08-31: 타깃 표 마저 일괄 +5(25/30/50/70/90 → 30/35/55/75/95, 사용자 확정). 코드 반영은 2026-09-15.
- 2026-12-13: 패치 16.24 — AD 성장 3.11 → 3.1, E 마나 40~100 → 55~110.
- 옛 문서의 "4코어 rabadon/shadowflame"은 틀렸다 — 라바돈은 3~4코어, 그림자불꽃은 1~4코어다(2026-12-14 코드 대조).
- 옛 문서의 "나보리는 CogMaw 만 적용"은 트리스타나 추가(2026-11-19)로 낡았다.
- 2026-12-15: E 마나 40~100 으로 되돌림 — 12-13 반영 때 bin 의 mana 배열을 한 칸 밀어 읽었다(DDragon 16.24.1 cost 로 확인). 골든 테스트는 불변이지만, 컨트롤이 아닌 빌드의 1코어 DPS 는 −4.7~+3.8% 움직인다(E 를 쓸 마나가 일찍 생긴다).

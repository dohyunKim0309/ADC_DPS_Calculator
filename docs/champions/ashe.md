# 애쉬 — Q 버프로 공속과 평타를 키우는 치명타 원딜, 공유 크리 풀과 케이스 랭킹의 기준 챔피언

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `Ashe` 는 `adc_sim/champion.py`, 탐색은 `adc_sim/simulations/ashe.py` |
| 케이스 랭킹 | `adc_sim/simulations/case_ranking.py`(엔진) + `adc_sim/simulations/sim_settings.py`(모델 설정 데이터) — 지금은 애쉬 전용 |
| 기본 실행 | `python -m adc_sim.simulations.ashe [gamma]` — 1~5코어 receding-horizon, `ADC_PACKAGES` A/B 별 궤적 + 회복·생존성. 표만 출력, 수 초 |
| 옛 랭킹 | `python -m adc_sim.simulations.ashe legacy-ranking` — 4코어 전수 + 1~3코어 보조 랭킹 + 징크스·유나라 비교선 + 그래프 2장. `plt.show` 가 블로킹 |
| 케이스 실행 | `python -m adc_sim.simulations.case_ranking ["케이스필터"]` — 케이스별 1~5코어 전수, 표만 출력. 지금 풀로는 매우 오래 걸린다(함정) |
| 컨트롤 빌드 | `kraken-pd-ie-ldr` 집합. 케이스 랭킹은 `CONTROL_OPENING`(kraken-pd-ie) + 케이스 구조 |
| 기본 룬·패키지 | 치속 + 체력차 극복 고정, `ADC_PACKAGES` A/B. 케이스 랭킹은 패키지의 공속 룬 대신 `SELECTED_RUNES` |
| γ·순위 규칙 | receding-horizon 은 γ 0.8(`DEFAULT_DISCOUNT_GAMMA`), horizon 5. 4코어 랭킹은 rel_dpg_score. 케이스 랭킹은 `early_heavy` 가중 상대 DPG |
| DPS 측정 | K=2 |
| 수치 기준 패치 | 16.24(사용자 승인 2026-12-13). 타깃은 옛 단일 표 |

공통 규약(데미지 모델 순서·지표·마나·시전 시간·시작 패키지)은 `adc_sim/CLAUDE.md` 에 있다.

## 모델

**기본 스탯**(16.24): AD 59(+3.0) · 공속 0.658(계수 0.658, 성장 3%) · 사거리 600 · 체력 610(+101) ·
방어력 26(+4.6) · 마저 33(+1.1) · 마나 280(+35) · mp5 7(+0.65). 방어 스탯은 생존성 지표에만 쓴다.

**Q(Ranger's Focus)** — `Ashe.get_one_hit_damage` 안에서 켜고 끄는 버프
- 전용 스택 `q_stacks` 를 평타로 쌓는다. 시작값 2, 4 이상이면 그 평타에서 켠다 → 평-평-Q평.
  켜면 0 으로 되돌리고 켜져 있는 동안은 안 쌓인다 — 끝난 뒤 평타 4번을 다시 쌓아야 한다.
- 켤 때 마나 30 을 쓴다. 모자라면 켜기만 미루고 다음 평타에서 다시 본다 [H-MANA-3].
- 켜져 있으면 공속 +20/30/40/50/60%, 평타 물리 기본 피해(치명타 기대값·증폭·C44 포함) × 1.10/1.15/1.20/1.25/1.30.
  온힛은 키우지 않는다. 6초가 지난 뒤 첫 평타에서 끈다.
- 켠 직후 다음 평타 간격을 `ANIM_CANCEL_CLIP` 0.33초로 자른다 — 평타 캔슬 가정. 유나라는 이 클립을 쓰지 않는다.
- 켤 때마다 `cast_spell`(주문검 장전)과 `cast_ultimate`(궁 훅 — 악마사냥꾼 석궁 같은 아이템용)를 부른다. 궁 자체 피해는 없다.
- 마나 모델에서 애쉬는 버프형이다: 게이트가 `activate_q` 에 있다.

**스킬 레벨**: Q 레벨만 쓴다. 코어 1~5 = 2/4/5/5/5(`CORE_ASHE_LEVELS`).

**모델하지 않은 것**: W(`cast_w` 는 있지만 엔진이 부르지 않는다), E, R 피해, 패시브(서리 화살).
치명타는 다른 챔피언과 같은 베이스 기대값 식을 쓴다.

## 가정과 가설

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| [H-MANA-3] | 버프형 Q 는 켜는 순간에만 마나 게이트, 버프 효과는 그대로. Q 마나 50 → 30 정정 | 가설 | `docs/superpowers/specs/2026-06-29-mana-resource-overhaul.md` §3.4 |
| 없음 | Q 수치: 공속 20~60%, 피해 계수 1.10~1.30(옛 1.10~1.40) | 확정 | 사용자 확정 2026-08-02 |
| 없음 | Q 켠 직후 평타 캔슬 — 다음 간격 0.33초 상한 | 가정 | `ANIM_CANCEL_CLIP` |
| [Hypothesis] | 윤탈 치명타: 구매 코어 10%, 다음 코어부터 25% | 가설 | `simulate_ashe_core_path` 주석. 2026-06-29 유나라와 통일, 구매 차수별 0/12/5% 폐기 |
| 없음 | 4코어는 실전에서 보통 방어템(수호천사·멜모셔스) — 1~3코어 보조 랭킹과 케이스 랭킹의 근거 | 사용자 판단 | 2026-06-30, 1~3코어 랭킹 도입 때 |
| 없음 | 타깃 마저 일괄 +5 — 30/35/55/75/95 | 확정 | 사용자 확정 2026-08-31 |
| 없음 | 케이스 랭킹 룬: 적응형 +9 = AD 5.4. 피흡·체력·이속·강인함은 DPS 0 이라 빈 값 | 확정 | 사용자 재확인 2026-08-31, `sim_settings.RUNE_OPTIONS` |
| 없음 | 스택 아이템: 구매 코어는 약, 다음 코어부터 풀. 윤탈 10% → 25%, 마나무네 100 마나 → 무라마나 | 가설 | `sim_settings.STACK_ITEMS` |

## 탐색 설정

**타깃·레벨** — 옛 단일 표. 베인·징크스 등 아키타입을 안 쓰는 챔피언이 이 표를 복사하거나 import 한다.

| 코어 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| 체력/방어력/마저 | 1700/50/30 | 1900/70/35 | 2400/100/55 | 2600/120/75 | 3000/150/95 |
| 애쉬 레벨 / Q 레벨 | 9 / 2 | 11 / 4 | 13 / 5 | 15 / 5 | 17 / 5 |

추가 체력은 `max(0, HP − 1600)`. 함수는 `build_target_for_core`.

**후보 풀** — 징크스도 그대로 쓴다. 중복 금지, 관통 배타는 `pen_rule_ok`.

| 코어 | 후보 |
|---|---|
| 1 | kraken yuntal25 storm c44 bot guinsoo terminus |
| 2 | kraken yuntal25 storm c44 bot pd runaan terminus guinsoo |
| 3 | ie ldr guinsoo terminus |
| 4 | ie ldr storm c44 pd runaan kraken statikk guinsoo terminus |
| 5 | bt bot c44 kraken pd ga mercurial — receding-horizon 과 옛 랭킹의 5코어 확장에서만 |

**receding-horizon**(기본): `SimCache` 가 순서 무관 집합 + 윤탈이 막 산 코어인지를 키로 메모이즈한다.
점수는 결정 시점 상태에 앵커한 마지널 DPG 의 γ 할인합(`_score_combo`)이다 — 유나라식 스텝별 갱신과 다르다.

**4코어 전수**(`_build_ashe_4core_all_paths`, 옛 랭킹과 power_compare)
- 1~4코어 후보의 곱 + 윤탈·크라켄의 1·2코어 두 순서를 강제로 넣어 1,264 경로. 경로마다 A/B 를 다 돌린다.
- 같은 집합은 순서 × 패키지 중 최고 1행만 남긴다. 컨트롤도 집합 단위라 순서·패키지가 점수로 골라진다.
- 1~3코어 보조 랭킹(`rel_dpg_score_3c`): 가중은 `CORE_WEIGHTS_RAW[:3]`, 앞 3아이템 집합별 1행,
  기준선은 컨트롤의 최적 1~3 오프닝. 메인 1~4 표와 따로 출력한다.
- 5코어 확장: 4코어 1위 곡선에 5코어 후보를 같은 패키지로 이어 붙여 그래프에 그린다.
- power_compare: top1 은 4코어 RelDPG 1위(`get_ashe_4core_top1_build`), basic 은 `kraken-pd-ie-ldr`(최적 패키지).

**케이스 랭킹**(`adc_sim/simulations/case_ranking.py` · `adc_sim/simulations/sim_settings.py`)
- 케이스 = 축의 조건부 곱(`build_ranking_cases`): 방어 타이밍 {def@4, def@5, alldps} × 방어 타이밍일 때만
  방어템 {maw, ga, mercurial} × 치유 감소 {nohc, hc} × zeal {zealfree, zealreq} = **28케이스**. 축에 항목을 넣으면 자동으로 늘어난다.
- 출력은 `settings.CASE_RANKING_OUTPUT` 이 정한다. `exclude`(이름 부분 일치, 지금 alldps·mercurial)로 **16케이스**만 찍는다 —
  엔진과 케이스 정의는 그대로다. `top_n` 10, `opening_prune_top_k` None(전수). 인자는 케이스 이름 부분 일치 필터(예: "alldps/nohc").
- 풀: `ITEMS` 에서 `NON_DPS_KEYS`(방어템 3·신발 3·도란 2·중복 키)만 뺀 전부 — 지금 55종(함정 참조).
- 슬롯 제약 `SLOT_RESTRICTED_ITEMS`: 윤탈·마나무네 1~2코어, 스태틱 1~3코어. 방어템은 케이스 슬롯(4 또는 5)에 고정.
- hc 는 빌드에 `mortal`(`HEAL_CUT_ITEM`)을 강제한다. zealreq 는 오프닝(1~3코어)에 `ZEAL_ITEMS`(pd·runaan·rfc)를 1개 이상
  요구한다 — 윤탈·스태틱은 zeal 로 치지 않는다.
- 점수: 1~5코어 DPG 를 컨트롤 대비 비율로 `WEIGHT_PROFILES` 가중합·정규화 ×100. 기본 `early_heavy` = 0.8^i(1 · 0.8 · 0.64 · 0.512 · 0.4096).
  표에는 DPG 점수(랭킹 지표)와 DPS 점수(절대 파워)를 둘 다 보인다.
- 컨트롤: `CONTROL_OPENING`(kraken-pd-ie)에 같은 케이스 구조를 입히고, 연계는 raw 가중 DPG 최대로 고른다.
- 오프닝마다 최적 연계 × 패키지 1빌드를 평가하고, 같은 DPS 아이템 집합은 하나로 줄인다.
- 메모이즈: DPS 는 장착 집합에만 의존하므로 (집합, 패키지)당 1회 시뮬. 오프닝의 1~3코어 값은 오프닝당 1회 계산해 재사용한다.
- 스택 아이템은 resolved-key 로 구매 코어·이후 상태를 인코딩한다(`resolve_key`). 슬롯 1~2 한정이라 3코어 시점엔 항상 풀이다.
- 룬: 패키지의 `rune_as` 는 무시하고 `SELECTED_RUNES`(민첩함 + 공속 파편 + 적응형 + 체력 65 → AD 5.4 · 공속 28%)를 더한다.
  키스톤은 치속 + CutDown. 모델 설정은 전부 설정 모듈의 데이터이고 하드코딩 가중치는 없다.

## 결론

2026-12-14 재현 — 16.24 · 치속 + 체력차 극복 · γ 0.8 · 옛 단일 타깃 표.

- 4코어 전수: RelDPG 1위와 가중 DPS 1위가 같다. `윤탈-C44-LDR-무한` [B 도란활+탐욕+민첩함], RelDPG 117.4.
  이때 컨트롤 행은 `크라켄-PD-LDR-무한` [B] 순서가 골라졌다. 징크스 1위와 같은 크리 코어다.
- receding-horizon: A·B 모두 `윤탈-C44-LDR-무한-크라켄`.
- 케이스 랭킹: 기록된 결론이 없다. 지금 풀로는 실행 시간이 길어 재현하지 않았다.

## 함정

- **케이스 랭킹 풀이 55종으로 커졌다**(2026-12-15 오만 포함). 아지르용 AP 아이템과 신발(sorcerer·swift·swiftmarch·ionian·crimson·gunmetal),
  doranring·zhonya 까지 `NON_DPS_KEYS` 에 안 걸려 들어간다. def@4 한 케이스의 오프닝만 141,512개(2026-12-14 계산)라
  예전의 "전체 ~45초"는 더 이상 맞지 않는다 — 실제 소요 [미확인]. 풀을 바꾸는 것은 모델 변경이라 사전 승인을 받는다.
- **`adc_sim/simulations/ashe.py` 는 공유 인프라다.** 징크스(풀·`CORE_JINX_LEVELS`·타깃), 베인(`build_ashe_like_core_report_meta`),
  케이스 랭킹(`CORE_ASHE_LEVELS`·타깃), power_compare 가 import 한다. 풀·레벨·타깃을 바꾸면 이들이 함께 바뀐다.
- 컨트롤 집합 kraken·pd·ie·ldr 이 경로에 없으면 `RuntimeError` 다. 후보 풀·키 이름을 바꿀 때 빼지 않는다.
- 4코어 RelDPG 1위를 실전 추천으로 바로 읽지 않는다 — 4코어는 실전상 방어템이라 1~3코어 보조 랭킹이나 케이스 랭킹을 같이 본다.
- 패키지 A 의 핏빛길 피흡은 시뮬에 안 넘긴다(`rune_lifesteal` 미설정). 회복·생존성 열만 낮게 나오고 DPS 는 무관하다.
- 옛 랭킹의 `simulate_jinx_reference_path` 는 비교선일 뿐이다. 징크스 랭킹·비교의 정본은 `adc_sim/simulations/jinx.py` 다.
- `q_attack_reset_pending` 옆 주석의 "0.2초"는 낡았다 — 값은 `ANIM_CANCEL_CLIP` 0.33초다.
- `get_1core_item_set`~`get_5core_item_set`(수동 세트, 몰락한 왕의 검 공속 +18% 변형 등)은 어디서도 부르지 않는다(2026-12-14 검색).
- 타깃이 옛 단일 표라 아키타입을 쓰는 챔피언(유나라·카이사·트리스타나)과 절대 DPS 를 나란히 놓지 않는다.

## 이력

- 2026-06-19 도란·정배 패키지 축을 표·그래프에 넣었다.
- 2026-06-29 윤탈 구매 코어 치명타를 10% 로 통일했다(구매 차수별 0/12/5% 폐기, 유나라와 같은 가정).
- 2026-06-29 Q 재사용이 전역 `hit_count` 를 쓰던 즉시 재활성 버그를 전용 스택 `q_stacks` 로 고치고, 0.33초 평캔 클립을 넣었다.
- 2026-06-30 마나 자원 모델: Q 를 켤 때 마나 30 게이트 [H-MANA-3]. 소싱에서 Q 마나 50 → 30 으로 정정.
- 2026-06-30 1~3코어 보조 랭킹(`rel_dpg_score_3c`)과 케이스 기반 랭킹을 추가했다. 당시 케이스 풀 27종, 전체 약 45초.
- 2026-08-02 Q 너프 반영: 공속 20~60%, 피해 계수 1.10/1.175/1.25/1.325/1.40 → 1.10~1.30.
- 2026-08-08 기본 CLI 를 1~5코어 receding-horizon 으로 바꾸고 옛 4코어 랭킹은 `legacy-ranking` 으로 남겼다.
- 2026-08-16 표에 회복·생존성 3축을 넣었다.
- 2026-08-31 타깃 마저 일괄 +5, 케이스 랭킹 룬 적응형 AD 5.4 재확인.
- 2026-08-16~09-15 방어·AP 아이템(존야, 아지르 풀)이 `ITEMS` 에 들어오며 케이스 랭킹 풀이 54종이 됐다 — `NON_DPS_KEYS` 는 그대로였다.
- 2026-12-13 16.24 갱신: AD 성장 3.5 → 3.0, 공속 성장 3.33 → 3.0.
- 2026-12-14 문서 재구성: 기본 CLI 설명을 "4코어 랭킹"에서 receding-horizon 으로 고쳤다. 케이스 수 "14"를 코드 기준 28(출력 16)으로,
  윤탈 가정을 애쉬 코드 기준 10%/25% 로 고쳤다. 4코어·receding-horizon 결론을 처음 기록했다.
- 2026-12-15 오만(`hubris`, 진 작업으로 `ITEMS` 에 새로 든 키)이 `case_ranking.dps_pool()` 에 저절로 들어가 풀이 55종이 됐다.
  같은 2800골드의 그림자 검(`umbral`)이 AD·가속이 더 높아(60·15 vs 55·10, 물리 관통 18 같음) 순위는 바뀌지 않을 것으로 본다
  — 케이스 랭킹을 다시 돌리지 않았다 [미확인].

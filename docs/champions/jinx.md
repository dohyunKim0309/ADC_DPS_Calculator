# 징크스 — 로켓 평타와 W(Zap!) 넛지로 모델한 치명타 원딜, 처치 패시브가 빠져 저평가된다

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `Jinx` 는 `adc_sim/champion.py`, 탐색은 `adc_sim/simulations/jinx.py` |
| 기본 실행 | `python -m adc_sim.simulations.jinx [gamma]` — 1~5코어 receding-horizon, `ADC_PACKAGES` A/B 별 궤적. 표만 출력, 수 초 |
| 옛 랭킹 | `python -m adc_sim.simulations.jinx legacy-ranking` — 4코어 전수, **가중 DPS 순**(RelDPG 는 참고 열) + 그래프. `plt.show` 가 블로킹 |
| 컨트롤 빌드 | `kraken-pd-ie-ldr`(`CONTROL_PATH`, 순서 고정) |
| Q 무기 모드 | 로켓(Fishbones) 고정 — `JINX_RANKING_Q_MODE = "fishbones"`. 미니건은 `q_mode="minigun"` 으로 비교용 |
| 기본 룬·패키지 | 치속 + 체력차 극복 고정, `ADC_PACKAGES` A/B |
| γ·순위 규칙 | γ 0.8(`DEFAULT_DISCOUNT_GAMMA`), horizon 5, 마지널 DPG 할인합 최대. 옛 랭킹·power_compare 는 가중 DPS |
| DPS 측정 | K=2. W 는 쿨마다 자동(마나 게이트) |
| 수치 기준 패치 | 16.24(사용자 승인 2026-12-13). 타깃은 애쉬의 옛 단일 표 |

공통 규약(데미지 모델 순서·지표·마나·공속 상한 3.0)은 `adc_sim/CLAUDE.md` 에 있다.

## 모델

**기본 스탯**(16.24): AD 59(+3.0) · 공속 0.625(계수 0.625, 성장 1%) · 사거리 525 · 체력 610(+105) ·
방어력 26(+4.2) · 마저 33(+1.1) · 마나 260(+50) · mp5 6.7(+1.0). 방어 스탯은 생존성 지표에만 쓴다.

**Q 스위쳐루** — 무기 모드는 전투 내내 고정, 전환하지 않는다
- 로켓(`fishbones`, 기본): 평타 물리 기본 피해 ×1.10, 추가 공속 ×0.90, 미니건 스택 없음.
- 미니건(`minigun`): 평타마다 스택 +1, 최대 3, 마지막 적중 뒤 2.5초 유지.
  추가 공속 = 3스택 기준 30/55/80/105/130% × 스택/3.
- 미니건 모드의 생성자 `minigun_stacks` 는 첫 평타에서 0 으로 초기화된다 — 마지막 적중 시각이 −999 라서다.
  그래서 "풀스택으로 시작"이 아니라 0 에서 쌓아 올린다(2026-12-14 코드 실행으로 확인).
- 로켓의 발당 마나 20, 광역 피해, 사거리 이점은 모델 밖이다.

**W(Zap!)** — 엔진 스킬 이벤트, 이즈리얼과 같은 구조
- 물리 피해 `W_BASE` 10/60/110/160/210 + 1.40 × **총** AD [Hypothesis].
- 크리·평타 온힛은 안 붙는다. `get_on_skill_hit_damage` 를 오버라이드하지 않아 마나무네류 스킬 훅만 베이스가 처리한다.
- 쿨 8/7/6/5/4초에 스킬 가속 적용, 마나 40/45/50/55/60. 쿨이 돌고 마나가 있으면 바로 쓴다. 시전 때 `cast_spell` 로 주문검을 장전한다.
  현행 시뮬에서는 마나가 W 를 막는 일이 없다 — W 마나를 40~60 과 45~65 로 바꿔 돌려도 DPS 가 같다(2026-12-15 확인).

**스킬 레벨**: Q 5 고정, W 2/3/5/5/5(코어 1~5, `_jinx_skill_levels_for_core`). 함수 주석의 선마 순서는 R>Q>W>E.

**모델하지 않은 것**: Get Excited!(처치 시 공속·이속 — 더미 시뮬에는 처치 조건이 안 뜬다), E, R, 로켓 광역·마나.
그래서 **징크스는 저평가로 읽는다** — 리셋·광역·궁 강점이 모델 밖이다. 베인의 짧은 사거리 주의와 거울상이다.
전체 미반영 목록은 `docs/unmodeled.md`.

## 가정과 가설

수치는 패치 16.13 에서 CDragon raw · LoL Wiki V26.04 · Meraki 3소스로 교차검증했고 16.24 로 갱신했다.

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| [Hypothesis] | W 의 140% 는 총 AD — bin `ADRatio` 에 스탯 식이 없어 총 AD 로 읽었다. 옛 모델은 추가 AD | 가설 | 16.24 갱신 2026-12-13, `tests/test_jinx.py` |
| 없음 | Get Excited! 미모델(OFF) — 처치 조건, 다른 챔피언의 조건부 효과와 일관 | 확정 | 사용자 합의 2026-07 |
| 없음 | 전용 랭킹과 챔피언 비교는 로켓 고정 | 확정 | 사용자 합의 2026-07(모듈 docstring), 코드 반영 2026-08-08 |
| [H-MANA-3] | Q 는 마나 게이트 없음. 로켓 발당 마나 20 은 평타 무비용 원칙으로 미모델 | 확정 | 사용자 결정, 마나 스펙 §3.4~3.5 |
| [Hypothesis] | 윤탈 치명타: 구매 코어 10%, 다음 코어부터 25% — 애쉬 관례 | 가설 | `simulate_jinx_core_path` |
| 없음 | 엔진 공속 상한 3.0(실제 2.5). 징크스는 기본 0.625 라 현실 빌드에서 2.5 근처 | 의도된 값 | `adc_sim/simulations/jinx.py` docstring |

## 탐색 설정

- **타깃·레벨**: 애쉬의 `build_target_for_core`(옛 단일 표)와 `CORE_JINX_LEVELS`(레벨 9/11/13/15/17, 애쉬와 같음).
  `CORE_JINX_LEVELS` 의 `q_level` 3/4/5/5/5 는 징크스 시뮬이 쓰지 않는다 — 애쉬 파일의 옛 비교선만 쓴다.
- **후보 풀**: 애쉬와 공유한다. 슬롯별 리스트는 `docs/champions/ashe.md` 탐색 설정에 있다.
  - receding-horizon 은 애쉬의 `CORE1_CANDIDATES`~`CORE5_CANDIDATES`. 5코어 후보에 방어템(ga·mercurial)도 들어 있다.
  - 4코어 전수는 `_build_ashe_4core_all_paths()` 1,264 경로 + 컨트롤(없으면 추가).
- **패키지**: `ADC_PACKAGES` A/B. 전수 랭킹은 경로마다 두 패키지를 돌리고, 같은 집합은 `dedupe_by` 지표 최고 1행만 남긴다.
  옛 랭킹·power_compare 는 `dedupe_by="dps"`.
- **receding-horizon**: `SimCache` 는 순서 무관 집합 + 윤탈이 막 산 코어인지를 키로 메모이즈한다.
- **power_compare**: best 는 로켓 기준 가중 DPS 1위(`get_jinx_powercompare_builds`), meta 는 같은 조건의 컨트롤(DPS 최적 패키지).

## 결론

2026-12-14 재현 — 16.24 · 로켓 · 치속 + 체력차 극복 · γ 0.8 · 옛 단일 타깃 표.

- 4코어 전수: 가중 DPS 1위와 RelDPG 1위가 같다. `윤탈-C44-LDR-무한` [B 도란활+탐욕+민첩함], RelDPG 115.8.
  애쉬 1위와 같은 크리 코어다.
- receding-horizon: A `윤탈-C44-무한-LDR-크라켄`, B `윤탈-C44-LDR-무한-크라켄`.
- 참고: 미니건 모드면 4코어 1위가 `윤탈-크라켄-LDR-무한` 이다.

## 함정

- **기본 Q 모드는 로켓이다.** "미니건 고정"이라는 옛 설명은 낡았다. `simulate_jinx_core_path` 의 `q_mode` 기본값이 로켓이다.
- **옛 랭킹·power_compare 는 RelDPG 가 아니라 가중 DPS 로 정렬·dedup 한다.** 다른 챔피언의 RelDPG 순위와 나란히 놓지 않는다.
- `adc_sim/simulations/ashe.py` 의 `simulate_jinx_reference_path` 는 애쉬 옛 랭킹의 비교선일 뿐이다.
  빌드 `c44-pd-ie-ldr`, 도란 없이 광전사만, Q 레벨은 `CORE_JINX_LEVELS`, W 는 5랭크 고정, 미니건 스택 0 시작과 로켓 두 줄.
  징크스 랭킹·비교의 정본은 `adc_sim/simulations/jinx.py` 다.
- 징크스가 순위 아래에 있어도 모델 밖 강점 때문일 수 있다 — 결론을 말할 때 저평가 주의를 붙인다.
- 공속 상한 3.0 은 의도된 값이다. 고치지 않는다.
- 후보 풀이 애쉬 파일에 있으므로 애쉬 풀을 바꾸면 징크스 결과도 바뀐다. 컨트롤 집합이 빠지면 `RuntimeError`.

## 이력

- V26.01 공속 성장 너프(+1%/레벨) 반영.

- 2026-06-30 마나 데이터 확정(260/+50, mp5 6.7/+1.0). Q 는 게이트 없음, 로켓 마나 20 은 미모델 [H-MANA-3].
  마나 스펙은 `docs/superpowers/specs/2026-06-29-mana-resource-overhaul.md`.
- 2026-07-03 전용 시뮬 추가: 미니건 고정 + W, Get Excited OFF, 애쉬 크리 풀·컨트롤 재사용, power_compare 7번째 챔피언.
  당시 power_compare best 는 RelDPG 1위였고 Top1 은 `윤탈-C44-LDR-무한` 이었다(미니건 기준).
- 2026-08-08 기본 Q 모드를 로켓으로, 기본 CLI 를 1~5코어 receding-horizon 으로 바꿨다.
  옛 4코어 랭킹은 `legacy-ranking` 으로 남기고 가중 DPS 순으로 바꿨다. power_compare 도 가중 DPS 1위를 쓴다.
- 2026-12-13 16.24 갱신: AD 성장 3.25 → 3.0, 체력 630 → 610, W 마나 40~60 → 45~65, W 계수 추가 AD → 총 AD [Hypothesis].
- 2026-12-14 문서 재구성 때 재현: 로켓 기준 4코어 1위는 여전히 `윤탈-C44-LDR-무한`. 미니건 기준은 `윤탈-크라켄-LDR-무한`.
- 2026-12-15 W 마나 45~65 → 40~60 으로 되돌림(사용자 승인). 12-13 갱신 때 CDragon bin `mana` 배열을 쿨다운처럼
  0랭크부터로 읽어 한 칸 밀렸다 — `mana` 배열은 1랭크부터 시작한다. 근거: DDragon 16.24.1 `JinxW.cost` 40/45/50/55/60,
  bin `JinxW.mana` = [40, 45, 50, 55, 60, 65]. 마나가 W 를 막지 않아 DPS·결론은 그대로다.
  같은 날 `_cast_w` docstring 을 총 AD [Hypothesis] 로 고치고 쓰이지 않던 `bonus_ad` 지역 변수를 지웠다.

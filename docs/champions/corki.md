# 코르키 — 평타 고정 피해 패시브와 Q·E·R 스킬을 섞는 AD 원딜

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `Corki` in `adc_sim/champion.py` · 탐색 `adc_sim/simulations/corki.py`. 전용 테스트 파일은 없다 |
| 실행 | `python -m adc_sim.simulations.corki [gamma]` — 기본. 1~5코어 receding-horizon, 표만 출력 |
| | `python -m adc_sim.simulations.corki legacy-ranking` — 4코어 전수 랭킹 + 그래프. `plt.show()` 로 멈춘다 |
| 컨트롤 빌드 | `trinity-muramana-collector-ldr` + 판금 장화 + 정복자(legacy 와 power_compare top1 의 기준) |
| 룬·패키지 | 키스톤 정복자·치명적 속도(LT), 보조 CutDown. 신발 판금 장화 고정(`CORKI_FORCED_SHOE`) |
| | 전설 룬 핏빛길 고정(`CORKI_FORCED_LEGEND_RUNE`, 피흡 6.75% — 지속력 지표만). 도란 검·활은 자유(`DORAN_OPTIONS`) |
| γ·순위 규칙 | γ 0.8(`DEFAULT_DISCOUNT_GAMMA`). 기본 탐색은 score 최대, legacy 는 컨트롤 대비 ΔDPG% 가중 평균 |
| 타깃 | 옛 단일 고정 표의 모듈 사본(`CORE_TARGET_STATS`) — 아키타입 미적용. 값은 `adc_sim/CLAUDE.md` 의 타깃 아키타입 절 |
| 수치 기준 | 출처 기록 없음 [미확인]. 마나는 DDragon 16.13.1(2026-06-29), R 피해만 16.24 로 갱신(2026-12-13) |

## 모델

데미지 모델·마나 모델은 공통이다 — `adc_sim/CLAUDE.md`. 코르키는 시전형이라 스킬마다 `mana_cost` 로 막는다.

- **기본 스탯**: AD 52(성장 2.5), 공속 0.644(계수 0.644, 성장 2.8%), 사거리 550, 마나 350(+40), MP5 7.4(+0.7).
- **패시브**: 평타마다 (평타 물리 기본 피해 + 주문검 피해) × 20% 를 고정 피해로 **더한다**. 물리 피해를 깎지 않는다.
  평타 물리 기본 피해는 베이스가 증폭·C44·치명타 기대값을 반영한 뒤의 값이다. 이 식의 근거는 기록이 없다 [미확인].
- **Q**: 마법 60~240 + 1.25 추가 AD + 1.0 AP. 쿨 9~7초, 마나 80.
- **W**: 마법 5틱 × (30~90 + 0.4 추가 AD + 0.3 AP)를 한 번에 넣는다. 쿨 20~12초, 마나 100.
  단일 고정 대상이 트레일 전부를 맞는다고 본다 [Hypothesis].
- **E**: 물리 80~280 + 2.4 추가 AD 를 한 번에 넣고, 대상 방어력·마저를 12~20 깎는다(고정값, 2초). 쿨 12초, 마나 70.
- **R**: 미사일 물리 100 / 190 / 280 + 0.9 추가 AD. 세 발째마다 큰 미사일(기본 ×2 + 1.8 추가 AD)이고 첫 발이 큰 미사일이다.
  충전 4, 재충전 20초·발사 간격 2초(둘 다 스킬 가속 적용), 첫 발은 1.5초. 마나 35.
- **R 재충전 단축**: 평타마다 `2 + 2 × crit_damage_modifier` 초를 줄인다. 기본 치명타 배수 2.0 이면 평타당 6초다.
  치명타 확률이 아니라 치명타 피해 배수를 쓴다 — 의도인지 확인되지 않았다 [미확인].
- **시전**: t=0 에 E·Q·W 를 수동 시전하고 R 은 1.5초. 이후 E → Q → W → R 순으로 자동 시전한다.
  모든 스킬이 `cast_spell` 로 주문검(삼위일체·정수 약탈자)을 장전한다.
- **스킬 피해에는 증폭·그림자불꽃이 붙지 않는다** — 엔진은 경감만 한다. 아이템 `on_skill_hit`(무라마나 충격)은 붙는다.
- **랭킹·탐색·power_compare 는 W 를 뺀다**(`include_w=False`). 즉발 5틱 버스트가 처치 시간 기반 DPS 를 왜곡해
  3코어가 2코어보다 낮게 나오기 때문이다.

### 모델하지 않은 것

- W 트레일·E 의 지속 시간 — 피해를 한 번에 합산한다.

## 가정과 가설

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| [Hypothesis] | W 트레일 5틱을 단일 대상이 전부 맞는다 | 가설 | `Corki.__init__` 주석 |
| [Hypothesis] | 5코어 후보 = 4코어 후보 재사용(전용 풀 없음) | 가설 | `CORE5_CANDIDATES` 주석 |
| — | 패시브 = 평타 물리 기본 피해·주문검 피해의 20% 를 고정 피해로 가산 | 근거 기록 없음 [미확인] | 초기 코드부터 |
| — | R 재충전 단축식 `2 + 2 × crit_damage_modifier` | 근거 기록 없음 [미확인] | 초기 코드부터 |
| — | 윤탈 치명타: 구매 코어 5%, 다음 코어부터 25% | 가정 | `simulate_corki_core_path` |
| — | `muramana` 키는 1코어부터 무라마나(마나 풀스택) | 가정 | `adc_sim/data/items_registry.py` |
| — | 코어별 스킬 레벨표 | 가정(사용자 요청값) | `CORKI_SKILL_LEVELS` |
| — | W 를 랭킹에서 뺀다 | 설계 결정 | 2026-06-19 |

## 탐색 설정

- **레벨**: 코어 1~5 = 9 / 11 / 13 / 15 / 17(`CORE_LEVELS`).
- **스킬 레벨** Q / E / R: 1코어 3/1/1 · 2코어 4/2/1 · 3코어 4/3/2 · 4코어 5/4/2 · 5코어 5/5/3.
  W 는 생성자 기본값 5 그대로다(랭킹에서는 안 쓴다).
- **시작**: 도란 검 또는 활 + 판금 장화. 핏빛길 피흡은 `rune_lifesteal` 에 기록만 한다. K=2.

### 후보 풀

| 슬롯 | 아이템 |
|---|---|
| 1~2코어 12종 | muramana · trinity · statikk · kraken · guinsoo · storm |
| | essence · ie · collector · yuntal · botrk · terminus |
| 3코어 18종 | ldr · ie · mortal · statikk · pd · runaan · guinsoo · terminus · botrk · essence · trinity · muramana |
| | kraken · shieldbow · collector · rfc · storm · yuntal |
| 4코어 10종 | ie · ldr · botrk · bt · kraken · yuntal · storm · essence · trinity · statikk |
| 5코어 | 4코어 목록 재사용 [Hypothesis] |

- 제약: 중복 금지, 삼위일체·정수 약탈자 동시 불가(`_corki_path_ok`), 관통 배타 `pen_rule_ok`.

### 기본 탐색 (`main`)

- 시나리오 = 정복자·LT × 도란 검·활 = 4개. 판금 고정, W 제외.
- 코그모와 같은 greedy receding-horizon 과 앵커 누적 `_score_combo` 다(`docs/champions/cogmaw.md` 탐색 설정). 하프 코어 없음.
- 시뮬 메모 `SimCache` 의 키 = (정렬 집합, 마지막 아이템이 윤탈인가) — 윤탈 구매 코어 치명타 할인을 지키려는 것이다.

### legacy 4코어 전수 랭킹 (`main_legacy_ranking`)

- 룬 2 × 도란 2 × 전수 경로를 시뮬해 **두 룬을 한 표에 섞어** 컨트롤 대비로 순위를 낸다. 집합 dedup 은 없다.
- 점수 = 코어별 (빌드 DPG ÷ 컨트롤 DPG × 100 − 100)의 `CORE_WEIGHTS_RAW` 가중 평균. 컨트롤은 도란 둘 중 가중 DPG 최고.
- 상위 50 + 컨트롤 + "Requested Build"(trinity-muramana-ldr 로 시작, 판금·정복자) 출력, 그래프 1장.

### power_compare

- top1 = `get_corki_4core_top1_build`(legacy 와 같은 조건과 점수, 기본 `rank_by="dpg"`).
- basic = `trinity-muramana-collector-ie` + 판금 + 정복자("requested base build"). 둘 다 W 제외.

### 테스트

- `tests/test_regression_diff.py` — 컨트롤 빌드의 T1~T4 DPS 를 `tests/_baseline_dps.json` 과 대조한다.
  기준선 생성은 `tests/regression_snapshot.py`. 이 경로는 광전사 신발·정복자·도란 없음·W 포함으로 잰다.
- `tests/test_mana_data.py`(마나 수치), `tests/test_ranking_scoring.py`(CLI 기본값·γ·5슬롯),
  `tests/coach/test_reco_adapter.py`(코치 어댑터 스모크).

## 결론

해당 없음 — 기록된 결론이 없다. 위 실행 명령으로 만든다.

## 함정

- 컨트롤 `trinity-muramana-collector-ldr` 이 풀에서 빠지거나 정복자 후보가 사라지면 `RuntimeError` 다.
- W 를 켜고(`include_w=True`) 코어별로 비교하면 3코어가 2코어보다 낮게 나오는 왜곡이 있다. 랭킹에는 쓰지 않는다.
- 회귀 기준선은 광전사 신발·W 포함으로 잰다 — 판금 고정·W 제외인 탐색 조건과 다르다.
- legacy 의 광전사 변형 "Requested Build" 는 신발이 판금 고정이라 출력되지 않는다.
- R 재충전 단축식과 패시브 식은 근거가 없다 [미확인]. 고치기 전에 사용자에게 확인한다.
- γ 는 모듈이 `DEFAULT_DISCOUNT_GAMMA` 를 직접 읽는다. `RANKING_GAMMA_OVERRIDES` 에 코르키를 넣으면 반영되지 않고
  `tests/test_ranking_scoring.py` 가 실패한다.

## 이력

- 초기 코드부터 있던 챔피언이다(애쉬·카이사와 함께 추가).
- 2026-06-18: W(발키리) 피해 모델 추가.
- 2026-06-19: W 를 랭킹에서 뺐다(버그픽스), 도란 검·활 축 추가.
- 2026-06-29: 마나 수치 DDragon 16.13.1 확정, 마나 하드 바운드 적용.
- 2026-07-06: 관통 배타를 `pen_rule_ok` 로 중앙화.
- 2026-08-08: 기본 CLI 가 1~5코어 receding-horizon 으로 바뀌고 4코어 전수 랭킹은 `legacy-ranking` 으로 남았다.
- 2026-08-31: 타깃 표 마저 일괄 +5(사용자 확정). 코드 반영은 2026-09-15.
- 2026-12-13: 패치 16.24 — R 기본 피해 90 / 170 / 250 → 100 / 190 / 280, 추가 AD 계수 0.85 → 0.9.

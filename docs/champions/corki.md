# 코르키 — 평타 고정 피해 패시브와 Q·E·R 스킬을 섞는 AD 원딜

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `Corki` in `adc_sim/champion.py` · 탐색 `adc_sim/simulations/corki.py` · 테스트 `tests/test_corki_model_fixes.py` |
| 실행 | `python -m adc_sim.simulations.corki [gamma]` — 기본. 1~5코어 receding-horizon, 표만 출력 |
| | `python -m adc_sim.simulations.corki legacy-ranking` — 4코어 전수 랭킹 + 그래프. `plt.show()` 로 멈춘다 |
| 컨트롤 빌드 | `trinity-muramana-collector-ldr` + 판금 장화 + 정복자(legacy 와 power_compare top1 의 기준) |
| 룬·패키지 | 키스톤 정복자·치명적 속도(LT), 보조 CutDown. 신발 판금 장화 고정(`CORKI_FORCED_SHOE`) |
| | 전설 룬 핏빛길 고정(`CORKI_FORCED_LEGEND_RUNE`, 피흡 6.75% — 지속력 지표만). 도란 검·활은 자유(`DORAN_OPTIONS`) |
| γ·순위 규칙 | γ 0.8(`DEFAULT_DISCOUNT_GAMMA`). 기본 탐색은 score 최대, legacy 는 컨트롤 대비 ΔDPG% 가중 평균 |
| 타깃 | 옛 단일 고정 표의 모듈 사본(`CORE_TARGET_STATS`) — 아키타입 미적용. 값은 `adc_sim/CLAUDE.md` 의 타깃 아키타입 절 |
| 수치 기준 | 기본 스탯·Q·W·E 피해는 출처 기록 없음 [미확인]. 마나 풀은 DDragon 16.13.1(2026-06-29), R 피해 16.24(2026-12-13) |
| | 스킬 마나·R 재충전 단축·E 감소 지속은 CDragon 16.24 bin + DDragon 16.24.1(2026-12-15) |

## 모델

데미지 모델·마나 모델은 공통이다 — `adc_sim/CLAUDE.md`. 코르키는 시전형이라 스킬마다 `mana_cost` 로 막는다.

- **기본 스탯**: AD 52(성장 2.5), 공속 0.644(계수 0.644, 성장 2.8%), 사거리 550, 마나 350(+40), MP5 7.4(+0.7).
- **패시브**: 평타마다 (평타 물리 기본 피해 + 주문검 피해) × 20% 를 고정 피해로 **더한다**. 물리 피해를 깎지 않는다.
  평타 물리 기본 피해는 베이스가 증폭·C44·치명타 기대값을 반영한 뒤의 값이고, 주문검 피해는 증폭 전 원시값이다.
  주문검 몫은 그 평타에서 발동한 주문검(삼위일체·정수 약탈자·황혼과 새벽·리치베인) 1회분이다 — 구인수 팬텀 히트나
  황혼 추가 적용으로 아이템 `on_hit` 이 두 번 불려도 한 번만 더한다(2026-12-15 수정, 아래 이력).
  LoL Wiki(2026-12-15 조회)는 "평타 = 20% AD 고정 피해(치명타 배율 적용), 주문검 효과도 사전 경감 피해의 20%"로 적는다 —
  골격은 맞지만 1소스라 [미확인]으로 둔다.
- **Q**: 마법 60~240 + 1.25 추가 AD + 1.0 AP. 쿨 9~7초, 마나 60 / 65 / 70 / 75 / 80.
- **W**: 마법 5틱 × (30~90 + 0.4 추가 AD + 0.3 AP)를 한 번에 넣는다. 쿨 20~12초, 마나 80 / 85 / 90 / 95 / 100.
  단일 고정 대상이 트레일 전부를 맞는다고 본다 [Hypothesis].
- **E**: 물리 80~280 + 2.4 추가 AD 를 한 번에 넣고, 대상 방어력·마저를 12~20 깎는다(고정값). 쿨 12초, 마나 50 / 55 / 60 / 65 / 70.
  감소는 **시전부터 6초**(`E_SPRAY_DURATION` 4 + `E_SHRED_DURATION` 2) — 라이브는 틱(초당 4회)마다 2초짜리 중첩을 걸고
  다음 틱이 갱신하므로 마지막 틱 뒤 2초까지 남는다(CDragon bin `GGun`). 중첩 램프(틱마다 1/4씩, 4틱 ≈ 1초에 최대)는
  모델하지 않고 시전 즉시 최대치를 건다 [Hypothesis]. 다시 시전하면 갱신만 하고 두 번 깎지 않는다.
- **R**: 미사일 물리 100 / 190 / 280 + 0.9 추가 AD. 세 발째마다 큰 미사일(기본 ×2 + 1.8 추가 AD)이고 첫 발이 큰 미사일이다.
  충전 4, 재충전 20초·발사 간격 2초(둘 다 스킬 가속 적용), 첫 발은 1.5초. 마나 35.
- **R 재충전 단축**: 평타마다 `2 × (1 + 2 × 치명타 확률)` 초 = 2~6초를 줄인다(`R_REFUND_BASE` · `R_REFUND_CRIT_RATIO`).
  CDragon bin `MissileBarrage.AttackRefund` = CDReductionOnHit 2 × (1 + 2.0 × mStat 8). mStat 8 이 치명타 확률인 것은
  진 패시브(0.35 × mStat 8)와 대조했고, LoL Wiki V26.14 "2 – 6 (based on critical strike chance)"와 맞는다.
- **시전**: t=0 에 E·Q·W 를 수동 시전하고 R 은 1.5초. 이후 E → Q → W → R 순으로 자동 시전한다.
  모든 스킬이 `cast_spell` 로 주문검(삼위일체·정수 약탈자)을 장전한다.
- **스킬 피해에는 증폭·그림자불꽃이 붙지 않는다** — 엔진은 경감만 한다. 아이템 `on_skill_hit`(무라마나 충격)은 붙는다.
- **랭킹·탐색·power_compare 는 W 를 뺀다**(`include_w=False`). 즉발 5틱 버스트가 처치 시간 기반 DPS 를 왜곡해
  3코어가 2코어보다 낮게 나오기 때문이다.

### 모델하지 않은 것

- W 트레일·E 분사의 지속 시간 — 피해를 시전 시각에 한 번에 합산한다. E 감소는 6초 지속을 모델하되 램프는 뺀다.

## 가정과 가설

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| [Hypothesis] | W 트레일 5틱을 단일 대상이 전부 맞는다 | 가설 | `Corki.__init__` 주석 |
| [Hypothesis] | 5코어 후보 = 4코어 후보 재사용(전용 풀 없음) | 가설 | `CORE5_CANDIDATES` 주석 |
| — | 패시브 = 평타 물리 기본 피해·주문검 피해의 20% 를 고정 피해로 가산 | 1소스(LoL Wiki) [미확인] | 초기 코드부터. 위키 대조 2026-12-15 |
| — | R 재충전 단축 = 2 × (1 + 2 × 치명타 확률) | 확정 | CDragon bin + LoL Wiki V26.14, 사용자 승인 2026-12-15 |
| [Hypothesis] | E 감소 램프 무시 — 시전 즉시 최대치, 6초 지속. 더미가 분사 4초 내내 부채꼴 안 | 가설 | `Corki._cast_e` 주석, 2026-12-15 |
| — | 스킬 마나 랭크별(Q 60~80 · W 80~100 · E 50~70 · R 35) | 확정 | CDragon bin `mana` = DDragon 16.24.1 `cost`, 2026-12-15 |
| — | 윤탈 치명타: 구매 코어 5%, 다음 코어부터 25% | 가정 | `simulate_corki_core_path` |
| — | `muramana` 키는 1코어부터 무라마나(마나 풀스택) | 가정 | `adc_sim/data/items_registry.py` |
| — | 코어별 스킬 레벨표: Q > E > W 선마, R 은 6/11/16 | 확정(사용자 승인) | `CORKI_SKILL_LEVELS`, 2026-12-22. 코치의 표준 오더와 같다 |
| — | W 를 랭킹에서 뺀다 | 설계 결정 | 2026-06-19 |

## 탐색 설정

- **레벨**: 코어 1~5 = 9 / 11 / 13 / 15 / 17(`CORE_LEVELS`).
- **스킬 레벨** Q / E / W / R: 1코어 5/2/1/1 · 2코어 5/3/1/2 · 3코어 5/5/1/2 · 4코어 5/5/3/2 · 5코어 5/5/4/3.
  각 레벨의 스킬 포인트를 정확히 다 쓰는 한 가지 순서다. W 랭크도 표에서 넘긴다(랭킹은 W 를 빼고 잰다).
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
- `tests/test_corki_model_fixes.py` — R 재충전 단축(치명타 확률 0/25/50/100%), 구인수 팬텀 히트에서의 주문검 몫,
  E 감소 6초·재시전 갱신, 랭크별 마나(2026-12-15).
- `tests/test_mana_data.py`(마나 수치), `tests/test_ranking_scoring.py`(CLI 기본값·γ·5슬롯),
  `tests/coach/test_reco_adapter.py`(코치 어댑터 스모크).

## 결론

해당 없음 — 기록된 결론이 없다. 위 실행 명령으로 만든다.

## 함정

- 컨트롤 `trinity-muramana-collector-ldr` 이 풀에서 빠지거나 정복자 후보가 사라지면 `RuntimeError` 다.
- W 를 켜고(`include_w=True`) 코어별로 비교하면 3코어가 2코어보다 낮게 나오는 왜곡이 있다. 랭킹에는 쓰지 않는다.
- 회귀 기준선은 광전사 신발·W 포함으로 잰다 — 판금 고정·W 제외인 탐색 조건과 다르다.
- legacy 의 광전사 변형 "Requested Build" 는 신발이 판금 고정이라 출력되지 않는다.
- 패시브 식은 위키 1소스뿐이다 [미확인]. 고치기 전에 사용자에게 확인한다.
- 주문검 아이템의 `last_spellblade_damage` 는 **발동할 때만** 기록하고 코르키가 평타 직전에 비운다. 아이템 `on_hit`
  첫머리에서 0 으로 되돌리면 같은 평타의 두 번째 호출(구인수 팬텀 히트·황혼 추가 적용)이 주문검 몫을 지운다 —
  2026-12-15 이전 버그. 이 값을 읽는 챔피언을 새로 만들면 같은 규약(평타 직전에 비우기)을 따른다.
- K=2 짧은 교전은 처치 시각이 평타 하나 단위로 끊긴다. E 감소를 2초 → 6초로 늘렸을 때 회귀 기준선 2·4코어가 +9% · +13%
  뛴 것도, 판금·정복자·도란 활 2·3코어가 −1.7% · −4.1% 내려간 것도 대부분 이 계단이다(둘째 바를 평타 하나 일찍 잡거나,
  큰 평타 대신 R 미사일로 끝내 그 평타의 오버킬이 빠진다). 감소 자체의 손익으로 읽지 않는다.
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
- 2026-12-15: 라이브 16.24 데이터와 맞춤(사용자 승인, CDragon bin `latest` = 16.24 · DDragon 16.24.1 · LoL Wiki 대조).
  - R 재충전 단축 `2 + 2 × crit_damage_modifier`(늘 약 6초) → `2 × (1 + 2 × 치명타 확률)`(2~6초).
    컨트롤 경로(판금·W 제외)는 1코어만 −2.4 ~ +0.2%, 2~4코어 0%. 2~4코어는 교전이 6초 안팎이라 R 이 발사 간격(2초)에
    묶인 채 충전 4개 안에서 끝난다 — 단축량이 결과에 닿지 않는다.
  - 주문검 몫이 구인수 팬텀 히트·황혼 추가 적용 때 사라지던 버그 수정. 컨트롤 경로 0%(구인수 없음),
    삼위일체-구인수 2코어 +7.5% · 3코어 +0.8%, 구인수-정수 약탈자 2~4코어 +0.6%(판금·정복자·도란 검).
  - E 감소 2초 → 6초(시전 기준). 컨트롤 경로 1코어 +1.7 ~ +17%, 2~4코어 −4.1 ~ +4.1%.
  - 스킬 마나 최대 랭크 고정(80 / 100 / 70) → 랭크별. 측정 영향 0%.
  - 기본 탐색 궤적: 정복자·도란 검은 그대로(`essence-yuntal-ldr-ie-kraken`). 정복자·도란 활은 3·4코어 순서가
    `ldr-ie` → `ie-ldr`, LT·도란 검은 5코어 `kraken` → `botrk`, LT·도란 활은 5코어 `storm` → `bt`(모두 E 감소 변경 때문).
- 2026-12-22: 스킬 레벨표를 한 가지 합법 순서(Q > E > W, R 6/11/16)로 다시 썼다(사용자 승인). 이전 표는 9레벨에 포인트 5개만 쓰고
  W 는 항상 5레벨이었다. 컨트롤 경로(정복자·도란검·판금, W 제외) 1~4코어 DPS +5.6 / +11.6 / +2.1 / +1.3%. 회귀 기준선 재캡처.

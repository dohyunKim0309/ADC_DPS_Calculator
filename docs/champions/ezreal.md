# 이즈리얼 — Q 를 중심으로 평타와 스킬을 섞는 스킬샷 원딜

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `Ezreal` in `adc_sim/champion.py` · 탐색 `adc_sim/simulations/ezreal.py`. 전용 테스트 파일은 없다 |
| 실행 | `python -m adc_sim.simulations.ezreal [gamma]` — 기본. 1~5코어 receding-horizon, 표만 출력 |
| | `python -m adc_sim.simulations.ezreal legacy-ranking` — 4코어 전수 랭킹 + 그래프. `plt.show()` 로 멈춘다 |
| 컨트롤 빌드 | `trinity-muramana-ie-ldr` + 광전사 + 치명적 속도(legacy 전용) |
| 룬·패키지 | 키스톤 정복자·치명적 속도(LT), 보조 CutDown. 신발 판금·광전사, 도란 검·활 — 시작 패키지 대신 자유 조합 |
| γ·순위 규칙 | γ 0.8(`DEFAULT_DISCOUNT_GAMMA`). 기본 탐색은 score 최대, legacy 는 컨트롤 대비 ΔDPG% 가중 평균 |
| power_compare | 연동하지 않았다(`get_ezreal_4core_top1_build` 가 없다) |
| 타깃 | 옛 단일 고정 표의 모듈 사본(`CORE_TARGET_STATS`) — 아키타입 미적용. 값은 `adc_sim/CLAUDE.md` 의 타깃 아키타입 절 |
| 수치 기준 | 설계 당시 DDragon 16.12.1 + CDragon + LoL Wiki, 마나는 DDragon 16.13.1, Q·W 일부는 16.24(2026-12-13) |
| 설계 | `docs/superpowers/specs/2026-06-24-ezreal-design.md` — 가설 레지스터는 §9 |

## 모델

데미지 모델·마나 모델은 공통이다 — `adc_sim/CLAUDE.md`. 이즈리얼은 시전형이라 스킬마다 `mana_cost` 로 막는다.

- **기본 스탯**: AD 60(성장 3.75 [H-EZ-1]), 공속 0.625(계수 0.625, 성장 2.5%), 사거리 550, 마나 375(+70), MP5 8.5(+1.0).
- **패시브**: 스킬이 적중할 때마다 공속 +10%, 최대 5중첩, 6초(적중 시 갱신) [H-EZ-2].
- **Q**: 물리 20~120 + 1.30 총 AD + 0.4 AP, 치명타 없음 [H-EZ-3] [H-EZ-4]. 쿨 5.5~4.5초, 마나 28 / 31 / 34 / 37 / 40.
  적중하면 Q 자신을 포함한 모든 스킬의 남은 쿨이 1.5초 줄어든다(늘 적중 가정) [H-EZ-5].
  - 평타 온힛 가운데 허용 목록(`Q_ONHIT_ALLOW`)만 Q 에 붙는다: 크라켄 학살자 · 몰락한 왕의 검 · 구인수의 격노검 ·
    경계 · 내셔의 이빨 · 마법사의 최후. 구인수가 있으면 2회 적용한다 [H-EZ-6].
  - 마나무네·무라마나는 엔진 스킬 경로(`on_skill_hit`)가 처리한다 — Q 목록에서 빼서 이중 계산을 막는다.
  - 주문검은 Q 에 붙지 않고 장전만 한다(다음 평타에서 터진다).
- **W**: 마법 80~300 + 1.15 추가 AD + 1.0 AP, 즉시 기폭으로 단순화. 쿨 8초, 마나 50 [H-EZ-7].
- **E**: 마법 80~280 + 0.6 추가 AD + 0.75 AP. 쿨 26~14초, 마나 70 [H-EZ-8].
- **시전**: Q·W·E 를 t=0 에 수동 시전하고 이후 Q → W → E 순으로 자동 시전한다. 셋 다 주문검을 장전하고 패시브를 쌓는다.
- **스킬 피해에는 증폭·그림자불꽃이 붙지 않는다** — 엔진은 경감만 한다.
- **랭킹·탐색은 W·E 를 뺀다**(`include_we=False`) — 평타와 Q 만 잰다. W·E 버스트가 처치 시간 기반 DPS 를 왜곡한다는 이유다.
  그래서 탐색에서는 패시브도 Q 로만 쌓인다.

### 모델하지 않은 것

- R [H-EZ-10]. `r_level` 은 표기만 있다.

## 가정과 가설

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| [H-EZ-1] | AD 성장 3.75 — DDragon 의 0 과 충돌해 Wiki 값을 쓴다 | 가설 | spec §9, 2026-06-24 |
| [H-EZ-2] | 패시브 10%/중첩 · 5중첩 · 6초 | 가설 | spec §9 |
| [H-EZ-3] | Q 치명타 없음 | 사용자 확정, 가설로 추적 | spec §9 |
| [H-EZ-4] | Q 계수 1.30 × 총 AD. AP 계수는 지금 0.4 | 가설 | spec §9 은 0.15 — 16.24 로 갱신 2026-12-13 |
| [H-EZ-5] | Q 는 늘 적중, 적중 시 전 스킬 −1.5초 | 가설 | spec §9 |
| [H-EZ-6] | Q 온힛 허용 목록 · 주문검 장전만 · 마나무네 이중 계산 방지 · 에너자이즈드 제외 | 가설 | spec §9 |
| [H-EZ-7] | W 즉시 기폭. 계수는 지금 1.15 추가 AD · 1.0 AP | 가설 | spec §9 은 1.0 · 0.9 — 16.24 로 갱신 |
| [H-EZ-8] | E 계수 0.6 추가 AD · 0.75 AP | 가설 | spec §9 |
| [H-EZ-9] | 무한 마나 | 폐기 — 마나 하드 바운드로 대체 | 마나 개편 2026-06-29 |
| [H-EZ-10] | R 제외 | 가설 | spec §9 |
| [Hypothesis] | 5코어 스킬 레벨 = 4코어 곡선을 17레벨까지 늘려 E 마스터 | 가설 | `EZREAL_SKILL_LEVELS` |
| [Hypothesis] | 5코어 후보 = 4코어 후보 재사용(전용 풀 없음) | 가설 | `CORE5_CANDIDATES` 주석 |
| — | 윤탈 치명타: 구매 코어 5%, 다음 코어부터 25% | 가정 | `simulate_ezreal_core_path` |
| — | `muramana` 키는 1코어부터 무라마나(마나 풀스택) | 가정 | `adc_sim/data/items_registry.py` |

## 탐색 설정

- **레벨**: 코어 1~5 = 9 / 11 / 13 / 15 / 17(`CORE_LEVELS`).
- **스킬 레벨** Q / W / E / R: 1코어 5/2/1/1 · 2코어 5/4/1/2 · 3코어 5/5/2/2 · 4코어 5/5/4/3 · 5코어 5/5/5/3. Q 선마.
- **시작**: 도란 검 또는 활 + 판금 또는 광전사. K=2.

### 후보 풀

코르키의 AD 캐리 풀에 내셔를 3·4코어에 더한 것이다.

| 슬롯 | 아이템 |
|---|---|
| 1~2코어 12종 | muramana · trinity · statikk · kraken · guinsoo · storm |
| | essence · ie · collector · yuntal · botrk · terminus |
| 3코어 19종 | ldr · ie · mortal · statikk · pd · runaan · guinsoo · terminus · botrk · essence · trinity · muramana |
| | kraken · shieldbow · collector · rfc · storm · yuntal · nashor |
| 4코어 11종 | ie · ldr · botrk · bt · kraken · yuntal · storm · essence · trinity · statikk · nashor |
| 5코어 | 4코어 목록 재사용 [Hypothesis] |

- 제약: 중복 금지, 삼위일체·정수 약탈자 동시 불가(`_ezreal_path_ok`), 관통 배타 `pen_rule_ok`.
- 마법사의 최후(`wit`)는 데이터에 있지만 이 풀에 없다 — Q 허용 목록에 있어도 탐색에서는 나오지 않는다.

### 기본 탐색 (`main`)

- 시나리오 = 정복자·LT × 판금·광전사 × 도란 검·활 = 8개. W·E 제외.
- 코그모와 같은 greedy receding-horizon 과 앵커 누적 `_score_combo` 다(`docs/champions/cogmaw.md` 탐색 설정). 하프 코어 없음.
- 시뮬 메모 `SimCache` 의 키 = (정렬 집합, 마지막 아이템이 윤탈인가).

### legacy 4코어 전수 랭킹 (`main_legacy_ranking`)

- 18,138 경로 × 룬 2 × 신발 2 × 도란 2 를 코어 1~4 마다 시뮬한다. 메모가 없다.
- 모두 한 표에 섞어 컨트롤 대비 ΔDPG% 의 `CORE_WEIGHTS_RAW` 가중 평균으로 순위를 낸다. 상위 30 + 컨트롤, 그래프 1장.

### 테스트

- `tests/test_regression_diff.py` — 컨트롤 빌드의 T1~T4 DPS 를 `tests/_baseline_dps.json` 과 대조한다.
  기준선 생성은 `tests/regression_snapshot.py`. 이 경로는 광전사·정복자·도란 없음·W·E 포함으로 잰다.
- `tests/test_mana_data.py`(마나 수치), `tests/test_ranking_scoring.py`(CLI 기본값·γ·5슬롯),
  `tests/coach/test_reco_adapter.py`(코치 어댑터 스모크).

## 결론

해당 없음 — 기록된 결론이 없다. 위 실행 명령으로 만든다.

## 함정

- W·E 는 탐색에서 빠지므로 W·E 계수를 고쳐도 탐색 결과는 바뀌지 않는다. 회귀 기준선은 W·E 를 포함해 잰다.
- 컨트롤 `trinity-muramana-ie-ldr` + 광전사 + LT 조합이 탐색 공간에서 빠지면 legacy 가 `RuntimeError` 를 낸다.
- γ 는 모듈이 `DEFAULT_DISCOUNT_GAMMA` 를 직접 읽는다. `RANKING_GAMMA_OVERRIDES` 에 이즈리얼을 넣으면 반영되지 않고
  `tests/test_ranking_scoring.py` 가 실패한다.

## 이력

- 2026-06-24: 설계와 구현 — 패시브·Q·W·E, 4코어 전수 탐색, 5:4:3:3 가중 상대 DPG 랭킹, power_compare 제외.
- 2026-06-29: 마나 하드 바운드 적용 — [H-EZ-9] 무한 마나 가정이 폐기됐다.
- 2026-07-06: 관통 배타를 `pen_rule_ok` 로 중앙화.
- 2026-08-08: 기본 CLI 가 1~5코어 receding-horizon 으로 바뀌고 4코어 전수 랭킹은 `legacy-ranking` 으로 남았다.
- 2026-08-31: 타깃 표 마저 일괄 +5(사용자 확정). 코드 반영은 2026-09-15, 같은 때 추가 체력 기준 1500 → 1600.
- 2026-12-13: 패치 16.24 — Q AP 0.15 → 0.4, Q 마나 40 고정 → 31~43, W 계수 추가 AD 1.0 → 1.15 · AP 0.9 → 1.0.
- 2026-12-15: `Ezreal` docstring·주석을 코드에 맞춤 — Q AP 0.4, W 1.15 · 1.0, 마나 하드 바운드(Q 랭크별),
  마법사의 최후는 등록돼 있지만 후보 풀에 없다. 동작 변경 없음.
- 2026-12-15: Q 마나 28~40 으로 되돌림 — 12-13 반영 때 bin 의 mana 배열을 한 칸 밀어 읽었다(DDragon 16.24.1 cost 로 확인). 기준선 불변.

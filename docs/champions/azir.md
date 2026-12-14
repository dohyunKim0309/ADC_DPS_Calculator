# 아지르 — 모래 병사(W)가 평타를 대신하는 미드 AP 지속 딜러

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `Azir` in `adc_sim/champion.py` · 탐색 `adc_sim/simulations/azir.py` · 테스트 `tests/test_azir.py` |
| 실행 | `python -m adc_sim.simulations.azir [gamma]` — 기본. 1~5코어 receding-horizon, PtA·LT 궤적 + 컨트롤 레퍼런스 |
| | 기본 모드 약 47초(2026-12-14 측정) |
| | `python -m adc_sim.simulations.azir legacy-ranking` — 4코어 전수 98,420 경로, 룬별 표 2개 |
| | 두 모드 모두 표만 출력한다(matplotlib 을 쓰지 않는다) — 헤드리스 안전 |
| 컨트롤 빌드 | `nashor-shadowflame-rabadon-void` — 26.17 메타(`CONTROL_PATH`). 풀에 반드시 있어야 한다 |
| 룬·패키지 | 키스톤 집중 공격(PtA)·치명적 속도(LT), 보조 CutDown. 시작 = 도란의 반지 + 마법사의 신발 고정(`AZIR_PACKAGES`) |
| γ·순위 규칙 | γ 0.8(`DEFAULT_DISCOUNT_GAMMA` 를 직접 읽는다). 기본 탐색은 score 최대, legacy 는 rel_dpg_score |
| 타깃 | 옛 단일 고정 표의 모듈 사본(`CORE_TARGET_STATS`) — 아키타입 미적용. 값은 `adc_sim/CLAUDE.md` 의 타깃 아키타입 절 |
| 수치 기준 | 3소스 일치(나무위키 2026-08-27 · LoL Wiki V26.16 · CDragon bin) 위에 16.24 갱신(2026-12-13) |
| 설계 | `docs/superpowers/specs/2026-08-27-azir-design.md` — 가설 레지스터는 §9 |

## 모델

데미지 모델·마나 모델·시전 채널은 공통이다 — `adc_sim/CLAUDE.md`. 아지르는 평타 계산을 통째로 갈아 끼우지만
베이스 `Champion` 과 엔진은 고치지 않았다. 모든 차이는 `Azir` 클래스 안에 있다.

- **기본 스탯**: AD 56(성장 3.5 — DDragon 의 0 은 데이터 버그), 공속 0.625(계수 0.694, 성장 5%), 사거리 550,
  마나 320(+50), MP5 8(+0.8). 사거리는 병사 모델이라 DPS 와 무관하다.

### 병사 공격 — `get_one_hit_damage` 완전 오버라이드

- 물리 기본 피해 0, 치명타 없음. 마법 기본 피해 = W 병사 피해 × (1 + 0.25 × 추가 병사 수) — bin `SubsequentDamageMod`.
  추가 병사 수 = 병사 수 − 1.
- W 병사 피해 = 50~110 + 레벨 보너스 + 0.35~0.65 AP. 레벨 보너스는 10레벨부터 레벨당 8(10레벨 8, 18레벨 72).
- 온힛 배율 `W_ONHIT_MULT` = 0.67(bin `OnHitMultiplier`). 아이템 온힛(내셔·리치베인 등)과 치명적 속도 풀스택 온힛에 곱한다.
  집중 공격 3타 폭발은 1.0(`RUNE_ONHIT_FACTOR`), 표에 없는 룬은 0.67. 구인수 팬텀 히트·황혼 가산 적용분도 같은 배율이다.
- 온힛과 스킬 효과(루덴·리안드리 등)는 병사 수와 무관하게 **공격당 1회**다. 병사 배율은 W 기본 피해에만 붙는다.
- 병사 타격도 스킬 효과로 친다 — `_apply_spell_effects` 를 source `soldier` 로 불러 아이템 효과를 낸다(지평선은 제외).
- 증폭은 `_damage_amp`(아이템·룬을 곱한다, **C44 는 빠진다**). 그림자불꽃은 체력 40% 이하에서 고정 +20%
  (`SHADOWFLAME_PET_DOT_BONUS`, 치명타 피해 보정 없음).
- 병사가 0 이면 베이스 평타로 돌아간다(이론상 마나 고갈 등).

### 병사·스킬 이벤트 — 사용자 확정 모델

- W: 충전 2, 재충전 12 / 10.5 / 9 / 7.5 / 6초(스킬 가속 적용 [H-AZIR-1]), 병사 수명 10초.
  W 자체 쿨 1.5초(가속 미적용), 마나 40 / 35 / 30 / 25 / 20. 충전·수명은 상태 이벤트로 추적한다.
- 시전 순서: W(0) → E(0.25) → R(0.55) → Q(1.05). 시전 락아웃 때문에 동시에 쓰지 못한다 [H-AZIR-3].
  그 뒤로는 쿨마다, W 는 충전이 생기는 대로 쓴다(병사 수 최대 유지). 자동 순서 W · E · R · Q.
- 시전 시간 Q·W 0.25초, R 0.5초, E 돌진 0.3초 — 전부 흡수형 `cast_lockout_until`.
- Q: 75~155 + 0.35~0.55 AP 마법, 쿨 14~6초, 마나 70 / 80 / 90 / 100 / 110.
- E: 70~230 + 0.6 AP 마법, 쿨 22~16초, 마나 60. 병사가 있어야 쓴다. 늘 챔피언에 닿는다고 보고 W 충전 +1 [H-AZIR-3].
- R: 200 / 400 / 600 + 0.75 AP 마법, 쿨 120 / 105 / 90초, 마나 100. 쿨이 길어 사실상 전투당 1회다.
- 로켓 벨트 액티브: t=0 수동 시전(시전 시간 없음), 100 + 10% AP, 쿨 40초.
- **스킬·DoT·지연 피해에도 대미지 증폭과 그림자불꽃(≤40% +20%)을 곱한다** [H-AZIR-8]. 엔진은 경감만 한다.
- W·Q·E·R·벨트 모두 `cast_spell` 로 주문검(리치베인·황혼과 새벽)을 장전한다.
- `fixed_soldiers=n` 을 주면 병사 수를 고정하고 W 자동 시전을 끈다(검증·AB 용).

### 미드 퀘스트 [H-AZIR-4]

- 코어 1: 2티어 신발, 퀘스트 미완.
- 코어 2부터(`QUEST_COMPLETE_FROM_CORE`): 3티어 신발로 무료 승급(`TIER3_BOOTS`, 가격 그대로) + 총 AP ×1.08 + 추가 AD ×1.08.
  `quest_complete` 로 켠다. 추가 AD 보너스는 병사 피해와 무관하다(리치베인은 기본 AD 를 본다).
- `Azir.total_ap = (bonus_ap + Σ get_bonus_ap) × 라바돈 1.3 × 퀘스트 1.08 × Π get_ap_multiplier`(어둠불꽃 1.04).

### 신규 AP 아이템과 아지르만 부르는 훅

- 수치는 `adc_sim/data/items_data.py`(CDragon latest × 나무위키 2026-07-30 교차, 차이는 CDragon 채택).
  동작은 `adc_sim/core_items.py`, 시작템·신발은 `adc_sim/utility_items.py`.
- **선택적 훅 — 아지르만 부른다**: `on_spell_effect` · `get_bonus_ap` · `get_ap_multiplier` · `get_bonus_as` ·
  `try_stormraider` · `active_damage`. 아이템은 챔피언의 `apply_dot` · `apply_mr_debuff` 를 불러 DoT 와 마저 감소를 맡긴다.
  DoT 는 0.5초 틱 스킬 이벤트로 내보낸다(엔진 무수정).
- 다른 챔피언이 이 아이템을 들면 스탯과 **일반 훅 효과만** 받는다: 리치베인 주문검(`on_spell_cast` · `on_hit`),
  리안드리 고난과 균열 생성기 증폭(`get_damage_modifier`). 위 선택적 훅의 효과는 없다.

| 키 | 모델한 동작 |
|---|---|
| `liandry` | 스킬·병사 피해 때 DoT: 0.5초마다 최대 체력 1%, 3초. 고난: 전투 초당 피해 +2%, 최대 6% |
| `lichbane` | 주문검: 다음 공격에 기본 AD 75% + AP 45% 마법. 소비 뒤 1.5초 쿨. 준비 중 공속 +50% |
| `ludens` | 쿨 12초. (75 + 5% AP) × 2.0 — 남은 메아리 5개 × 20% 를 단일 대상에 몰았다 |
| `blackfire` | DoT: 0.5초마다 10 + 1% AP, 3초. 불타는 동안 AP ×1.04 |
| `malignance` | R 적중 때만: DoT 0.5초마다 30 + 2.5% AP, 3초 + 마저 −10 |
| `bloodletter` | 스킬 마법 피해마다 대상 기본 마저의 7.5% 감소, 최대 4중첩, 만료 없음 [H-AZIR-5] |
| `stormsurge` | 최근 2.5초 피해가 최대 체력 25% 이상이면 2초 뒤 125 + 10% AP. 쿨 30초. 리스폰 때 창을 비운다 |
| `horizon` | Q·E·R 적중 → 6초 동안 모든 피해 +10%. 병사 타격으로는 발동하지 않는다 [H-AZIR-6] |
| `riftmaker` | 전투 초당 피해 +2%, 최대 8%. 추가 체력의 2% 만큼 AP. 옴니뱀프는 조건부 지속력 지표만 |
| `archangel` · `seraph` | 추가 마나의 1% · 2% 만큼 AP. 구매 코어는 대천사, 다음 코어부터 세라핀 |
| `belt` | 액티브 100 + 10% AP, 쿨 40초 |
| `cryptbloom` | 스탯만. 마관 배타 — `void` · `terminus` 와 같이 못 산다 |
| `rylai` · `banshee` · `cosmic` · `zhonya` | 스탯만 |
| `doranring` | AP 18 · 체력 90 · MP5 10(`mana_regen` 스탯 키) |
| 신발 | `sorcerer` → `spellslinger` · `ionian` → `crimson` · `berserker` → `gunmetal` · `swift` → `swiftmarch` |
| `swiftmarch` | 전체 이속의 5% 만큼 AP — (기본 330 + 신발 65) × 5% ≈ 19.75 [H-AZIR-SWIFT-1] |

### 모델하지 않은 것

전체 목록은 `docs/unmodeled.md` §2(아이템)·§3(챔피언) 이다. 요점:

- 패시브(태양 원판), E 보호막·이동, Q 둔화·재배치, R 넉백·벽 — 피해만 넣는다.
- 본체 평타(병사 사거리 밖) — 더미는 늘 병사 사거리 안이다. 병사의 두 번째 대상 관통(단일 대상 시뮬).
- 라일라이 둔화, 우주의 추진력 이속, 밴시 주문 방어막, 존야 스테이시스, 대천사 마나 순환 스택(다음 코어 세라핀으로 고정),
  리치베인·폭풍 쇄도 이속.

## 가정과 가설

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| [H-AZIR-1] | W 재충전 시간에 스킬 가속 적용(충전형 스킬 일반 규칙) | 가설 | spec §9, `tests/test_azir.py` |
| [H-AZIR-2] | 온힛 배율: PtA 폭발 1.0, 아이템 온힛·LT 는 병사 온힛 배율 | 확정. 구인수 팬텀 히트분만 가설 | 사용자 2026-08-27. 0.67 은 2026-12-13 확인 |
| [H-AZIR-3] | E 돌진 0.3초 평타 불가(흡수형), E 는 늘 챔피언 충돌 → 충전 +1. 시전 락아웃으로 순차 시전 | 가설 | spec §3·§9 |
| [H-AZIR-4] | 퀘스트 완료 = 코어 2부터. AP 8% 는 총 AP 곱(라바돈과 곱연산) | 가설 | LoL Wiki V26.11 |
| [H-AZIR-5] | 핏빛 저주 스택이 지속 전투 중 만료되지 않는다(공격 간격 < 6초) | 가설 | spec §9 |
| [H-AZIR-6] | Q·E·R 은 늘 600 이상 거리에서 시전 → 지평선 발동. 병사 피해는 발동 안 함, 증폭은 전 피해 | 가설 | spec §9, LoL Wiki |
| [H-AZIR-7] | 시작 병사 2기 = t=0 과 t=1.5 의 W. 실전의 사전 배치 병사는 무시 | 가설 | spec §9 |
| [H-AZIR-8] | DoT·Q·E·R 에도 그림자불꽃 ≤40% +20% 와 대미지 증폭 | 가설 | spec §9. 코그모 스킬과 규약이 다르다 |
| [H-AZIR-SWIFT-1] | 신속행진 적응형 AP 의 이속 = 기본 330 + 신발 65(다른 이속 미모델) | 가설 | `adc_sim/utility_items.py` |
| — | 병사 이벤트 모델(충전·수명 추적, 순차 시전) | 사용자 확정 | spec §1, 2026-08-27 |

## 탐색 설정

- **레벨**: 코어 1~5 = 9 / 11 / 13 / 15 / 17(`CORE_AZIR_LEVELS`).
- **스킬 레벨** Q / W / E / R: 1코어 3/5/1/1 · 2코어 5/5/1/2 · 3코어 5/5/3/2 · 4코어 5/5/5/2 · 5코어 5/5/5/3.
  W > Q > E 선마, R 은 6 / 11 / 16레벨.
- **시작**: 도란의 반지 + 마법사의 신발(코어 2부터 주문투척자의 신발). ADC 패키지 A/B 는 쓰지 않는다. K=2.

### 후보 풀 `AZIR_CORE_CANDIDATES`

| 슬롯 | 아이템 |
|---|---|
| 1코어부터 | nashor · liandry · lichbane · ludens · blackfire · stormsurge · riftmaker |
| | shadowflame · archangel · dawn · guinsoo · horizon · bloodletter · malignance |
| 2코어부터 | rabadon · void · cryptbloom · wit |
| 3코어부터 | zhonya · banshee · rylai · belt · cosmic |
| 5코어 | 위 23종 합집합(`CORE5_CANDIDATES`) |

- 제약: 중복 금지, 관통 배타 `pen_rule_ok`(마관은 void · terminus · cryptbloom 중 하나).
- 대천사: 시뮬 메모 `SimCache` 의 키에 "마지막 코어가 대천사인가"를 넣는다 — 마지막이면 대천사, 아니면 세라핀.

### 기본 탐색 (`main`)

- 시나리오 = PtA → LT 두 개. greedy receding-horizon(horizon 5, γ 0.8), 슬롯별 대안 상위 3과
  [CTRL] 의 코어별 DPS·골드·DPG 를 같은 캐시 척도로 출력한다.
- `_score_combo` 는 **스텝마다 기준을 직전 코어로 갱신하는 증분식**이다. 코그모·코르키·이즈리얼의 앵커 누적식과 다르다.
  하프 코어는 없다.

### legacy 4코어 전수 랭킹 (`main_legacy_ranking`)

- 1~4코어 전수 98,420 경로를 `ranking_core.rank_builds` 와 집합 메모로 잰다. 룬별(PtA, LT) 상위 30 + 컨트롤.
- **power_compare**(8번째 챔피언): best = PtA·LT 각 top1 중 절대 가중 DPG 가 높은 쪽, meta = 컨트롤 + PtA.

## 결론

해당 없음 — 현재 결론표가 기록돼 있지 않다. 위 실행 명령으로 만든다.

## 함정

- 아지르 스킬은 증폭·그림자불꽃을 받고 코그모 스킬은 안 받는다 [H-AZIR-8]. 챔피언 간 스킬 딜 비교에서 감안한다.
- 선택적 훅을 다른 챔피언에 쓰려면 그 챔피언이 직접 불러야 한다. 일반 훅 효과(리치베인·리안드리·균열)는 이미 붙는다.
- C44 는 아지르 증폭에서 빠진다(`_damage_amp`) — 들어도 스탯만 받는다.
- `azir.GAMMA` 는 `DEFAULT_DISCOUNT_GAMMA` 를 직접 읽고 `tests/test_ranking_scoring.py` 의 검사 대상도 아니다.
  `RANKING_GAMMA_OVERRIDES` 에 아지르를 넣어도 반영되지 않는다.
- 동작 클래스에 남은 스탯 리터럴(예: 핏빛 저주 2500골드, 로켓 벨트 가속 20)은 낡았다 — 생성 시 데이터가 덮어쓴다.
- 컨트롤 키가 풀에서 빠지면 `RuntimeError` 다(`rank_builds`).

## 이력

- 2026-08-27: 설계 — 3소스 수치, 병사 이벤트 모델, 온힛 배율 확정, 가설 레지스터. 신규 AP 아이템·신발 추가.
- 2026-08-31: 타깃 표 마저 일괄 +5(사용자 확정).
- 2026-09-15: 코드 병합 — 기본 receding-horizon + `legacy-ranking`, power_compare 연동.
  설계 문서의 "power_compare 9번째"와 달리 코드에서는 8번째다.
- 2026-12-13: 패치 16.24 — 병사 온힛 배율 0.5 → 0.67(사용자 확인), W 마나 40~20 → 35~20, Q 마나 70~110 → 80~110,
  마나 성장 40 → 50, 사거리 525 → 550. 핏빛 저주 2500 → 2900골드·AP 60 → 65·체력 350 → 400, 로켓 벨트 가속 20 → 10.
- 2026-12-15: `Azir` docstring·주석과 리치베인 docstring 의 온힛 배율 0.5 를 0.67(`W_ONHIT_MULT`)로 맞춤. 동작 변경 없음.
- 옛 문서의 "딜 아이템 전 슬롯"은 부정확했다 — rabadon · void · cryptbloom · wit 는 2코어부터다(2026-12-14 코드 대조).
- 옛 문서의 "cryptbloom 은 void 와 공존 불가"는 terminus 와도 못 겹친다로 넓어졌다(`MAGIC_PEN_EXCLUSIVE`).
- 2026-12-15: Q 마나 70~110 · W 마나 40~20 으로 되돌림 — 12-13 반영 때 bin 의 mana 배열을 한 칸 밀어 읽었다(DDragon 16.24.1 cost 로 확인). 골든 불변.

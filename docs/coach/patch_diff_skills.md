# adc_sim 스킬 상수 vs CDragon 16.24 대조표

> **적용 상태(2026-12-13)**: 사용자 승인으로 이 표에서 "현재 시뮬 결과에 영향 있음"으로 판정한 항목은 `adc_sim` 에 반영했다(커밋 f5355c5). 아래 "adc_sim 값" 열은 **반영 전** 값이다. 반영하지 않은 것은 시뮬 무영향 항목(하위템 카탈로그, 판금 장화 방어력 등)과 비교 불가 항목뿐이다.

- 작성: 2026-12-13 (threat 담당 G). 읽기 전용 대조이며, `adc_sim/` 은 수정하지 않았다.
- adc_sim 값은 `adc_sim/champion.py` 에 실제로 쓰인 상수다(줄 번호는 작성 시점 기준).
- CDragon 값은 `raw.communitydragon.org/latest`(content `16.24.8469498`) 챔피언 bin 의 `mSpell.DataValues` / `mSpellCalculations` / `mEffectAmount` / `mana` / `cooldownTime` 에서 읽었다.
- 랭크 색인은 `values[rank]` 다(`values[0]` 은 0랭크 자리). 이 해석은 일치 항목 수십 개(이즈리얼 W 기본값, 카이사 W 등)로 확인했다.
  - **2026-12-15 정정**: 이 규칙은 `DataValues` · `mEffectAmount` · `cooldownTime` · `Cooldown.values` 에만 맞는다.
    **`mana` 배열은 1랭크부터 시작한다** — `mana[rank − 1]`. 작성 때 `mana` 에도 위 규칙을 써서 마나 값이 한 칸씩 밀렸다.
    DDragon 16.24.1 `cost` 와 대조하면 카이사·징크스·이즈리얼·코르키·아리 전 스킬에서 `mana[0..4]` 가 맞고 `mana[1..5]` 는 틀린다.
  - **쿨다운은 `Cooldown.values` 를 읽는다.** `cooldownTime` 은 대개 같지만 카이사 W 는 옛 값(22~14)이 남아 있다(라이브 20~14).
  - 이 착오로 생긴 행 가운데 징크스 W 마나·카이사 W 마나(와 카이사 W 쿨)는 아래 표와 `adc_sim` 을 바로잡았다(사용자 승인 2026-12-15).
    **나머지 마나 4행도 같은 착오다** — DDragon 16.24.1 라이브 값은 이즈리얼 Q 28/31/34/37/40, 코그모 E 40/55/70/85/100,
    아지르 W 40/35/30/25/20, 아지르 Q 70/80/90/100/110 으로 모두 반영 전 adc_sim 값과 같다(5랭크 기준 일치).
    이 넷은 표를 고치지 않았고 `adc_sim` 반영분(12-13)도 되돌리지 않았다 — 별도 승인 대상이다.

## 읽는 법·가정

- **[Hypothesis] 스탯 열거 해석**: 계산식 파트의 `mStat` / `mStatFormula` 의미는 공식 문서가 없다. 수십 개 이름과 대조해 아래처럼 추정했다.
  - `mStat`: 생략 = AP, 2 = AD, 9 = 치명타 확률, 8 = 치명타 피해.
  - `mStatFormula`: 생략 = **총량**, 2 = **추가(bonus)**, 1 = 기본.
  - 이름이 `BonusADRatio` 인 값은 거의 다 `mStatFormula: 2` 다. 그래서 "총 AD 대 추가 AD" 판정은 이 해석에 기대며, 아래 표에서 그런 판정에는 [Hypothesis] 를 붙였다.
- **판정**
  - 일치: 수치와 스탯 종류가 같다.
  - 불일치: 하나라도 다르다.
  - 비교불가: bin 에 대응 값이 없거나, adc_sim 모델 구조가 달라 1:1 대응이 안 된다.
- 마나 비용은 adc_sim 이 고정값(대개 최고 랭크 가정)을 쓰는 경우가 많다. 그래서 랭크 5 값과 비교했다.
- 챔피언 기본 스탯·성장치는 이 표 범위 밖이다(`python -m coach.data.item_map` diff 와 data 담당 보고 참조).

## 요약 — DPS 를 바꾸는 불일치 (9건)

1. **징크스 W 계수 기준** [Hypothesis]
   - adc_sim: +140% **추가** AD. bin: `ADRatio`, `mStat=2`, `mStatFormula` 생략 → **총** AD.
   - 총 AD 가 맞다면 W 한 발에 기본 AD × 1.4 만큼 더해진다(예: 기본 AD 100 이면 +140).
2. **유나라 Q 적중 시 마법 피해**
   - adc_sim 5/10/15/20/25 + 0.1 AP. bin `Damage_Passive` 3/8/13/18/23 + 0.2 AP.
   - 평타당 −2, AP 계수는 2배.
3. **카이사 Q**
   - 미사일당 기본·계수가 바뀌었다. adc_sim 40~100 / 추가 AD 0.5 / AP 0.2, bin 35~95 / 0.55 / 0.15.
   - 단일 대상 합계(×2.25): 기본 −11.25, 추가 AD 계수 1.125→1.2375, AP 계수 0.45→0.3375.
   - 진화 Q(×3.75)도 같은 방향으로 바뀐다.
4. **코르키 R**: adc_sim 90/170/250 + 0.85 추가 AD, bin 100/190/280 + 0.9 추가 AD(큰 미사일 ×2 규칙은 같다).
5. **이즈리얼 Q AP 계수**: adc_sim 0.15, bin 0.4.
6. **이즈리얼 W**: 추가 AD 계수 adc_sim 1.0 → bin 1.15, AP 계수 adc_sim 0.9 → bin 1.0.
7. **베인 W(은화살)**
   - 최대 체력 비율: adc_sim 6/7/8/9/10%, bin 4/5.5/7/8.5/10%.
   - 최소 피해: adc_sim 50~110, bin 40~100.
   - 결과적으로 5랭크 전 구간에서 하향이다.
8. **베인 Q**: 총 AD 비율 adc_sim 75~115%, bin 85~125%. bin 에는 AP 0.5 계수도 붙어 있다.
9. **아지르 병사 온힛 배율**
   - adc_sim 0.5(2026-08-27 사용자 확정 당시 bin 값), 현재 bin `OnHitMultiplier` 0.67.
   - 내셔·리치베인·구인수 팬텀 등 병사 온힛 전반이 +34% 오른다.

**DPS 영향이 작은 불일치(마나 6건)** — 2026-12-15: 6건 모두 `mana` 색인 착오였다(위 "랭크 색인" 정정 참조).
- ~~징크스 W 마나: adc_sim 40~60, bin 45~65.~~ 정정: bin `mana[0..4]` = 40~60 으로 **일치**.
- ~~카이사 W 마나: adc_sim 75, bin 5랭크 85.~~ 정정: bin `mana[0..4]` = 55~75, 5랭크 75 로 **일치**(1~4랭크는 75 고정과 다름).
- 이즈리얼 Q 마나: adc_sim 40, bin 5랭크 43.
- 코그모 E 마나: adc_sim 40~100, bin 55~110.
- 아지르 W 마나: adc_sim 40~20, bin 35~20.
- 아지르 Q 마나: adc_sim 70~110, bin 80~110.

마나가 모자라 시전이 밀리는 긴 교전에서만 영향이 있다.

**DPS 영향이 없는 불일치(3건)**
- 애쉬 `cast_w` 추가 AD 계수: adc_sim 1.1, bin 1.0. 호출처가 없다.
- 카이사 R 보호막 기본값.
- 유나라 기본 W 의 AD 종류. 시뮬은 R 을 먼저 써서 항상 강화 W 를 쓰므로 영향이 없다.

합계: **불일치 18건**(DPS 영향 9 / 미미 6 / 없음 3).

---

## 애쉬 (Ashe)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| Q 추가 공속 | 20/30/40/50/60% (`q_as_amounts`) | 20/30/40/50/60 (`AsheQ.BonusAS`) | 일치 | — |
| Q 평타 피해 배율 | ×1.10/1.15/1.20/1.25/1.30 (`q_dmg_multipliers`) | 1.1~1.3 × 총AD (`DamagePerStrike`, `EmpoweredDamage`) | 일치 | — |
| Q 스택 요구 | 4 (`q_stacks>=4`) | 4 (`MaxStacks`) | 일치 | — |
| Q 지속 | 코드 내 6s | 6 (`BuffDuration`) | 일치 | — |
| Q 마나 | 30 (`q_mana_cost`) | 30 (`AsheQ.mana`) | 일치 | — |
| W 일제사격 | 200 + 1.1×추가AD (`cast_w`, 5랭크) | 60/95/130/165/200 + 1.0×추가AD (`Volley.BaseDamage`, `ADRatio` f2) [Hypothesis: f2=추가] | 불일치 | 없음 — `cast_w` 호출처 없음 |
| 패시브 치명타(서리) | 일반 치명타 모델 | `AshePassive.DamageBonus` = 1+(1+치확)·치피 형태 | 비교불가 | 모델 구조 다름(별도 검토 필요) |

## 징크스 (Jinx)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| Q 미니건 최대 공속 | 30/55/80/105/130% (`q_max_as_bonus`) | 30~130 (`JinxQ.MinigunAttackSpeedMax`) | 일치 | — |
| Q 미니건 스택·감쇠 | 3스택, 2.5s | 3 / 2.5 (`MinigunAttackSpeedStacks`/`Duration`) | 일치 | — |
| Q 로켓 AD 배율 | ×1.10 (`fishbones_ad_multiplier`) | 1.1×총AD (`RocketTAD`) | 일치 | — |
| Q 로켓 공속 페널티 | ×0.90 (`fishbones_bonus_as_multiplier`) | 0.1 (`RocketASPDPenalty`) | 일치 | — |
| W 기본 피해 | 10/60/110/160/210 (`W_BASE`) | 10~210 (`JinxW.Damage`) | 일치 | — |
| W 계수 | 1.40 × **추가** AD (`W_BONUS_AD_RATIO`) | 1.4 × **총** AD (`ADRatio`, mStat 2, mStatFormula 생략) [Hypothesis] | 불일치 | W 1발당 +1.4×기본AD — DPS 상승(코어당 수 %) |
| W 쿨 | 8/7/6/5/4 (`W_CD`) | 8~4 (`cooldownTime`) | 일치 | — |
| W 마나 | 40/45/50/55/60 (`W_MANA`) | 40/45/50/55/60 (`JinxW.mana[0..4]`) — 2026-12-15 정정(옛 45~65 는 색인 착오) | 일치 | — |
| 패시브(신난다!) | 미모델 | 공속 25%, 이속 175% (`JinxPassiveMarker`) | 비교불가 | 처치 조건, 의도적 OFF |

## 유나라 (Yunara)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| Q 추가 공속 | 20~60% (`q_as_amounts`) | 0.2~0.6 (`YunaraQ.Attack_Speed`) | 일치 | — |
| Q 적중 마법 피해 | 5/10/15/20/25 + 0.1 AP (`q_onhit_base`, L910) | 3/8/13/18/23 + 0.2 AP (`Damage_Passive`, `Calc_Passive_Damage`) | 불일치 | 평타당 −2 + 0.1AP — 온힛 빌드 소폭 변화 |
| Q 스택 | 8 (`q_stacks>=8`) | 8 (`Resource_Max`), 챔피언 2 (`Resource_Champion`) | 일치 | — |
| Q 확산 기본딜 반환 | 0.30 (`YUNARA_Q_SPLASH_BASE_RETURN`) | 0.3 (`Spread_AD_Ratio`) | 일치 | — |
| Q 확산 온힛 반환 | 0.30 (`_ONHIT_RETURN`) | 0.3 (`Spread_Onhit_Efficacy`) | 일치 | — |
| Q 마나 | 30 | 30 (`YunaraQ.mana`) | 일치 | — |
| 기본 W 적중 | 55~215 + 0.85×**총**AD + 0.5 AP (`base_w_impact*`) | 55~215 + 0.85×**추가**AD + 0.5 AP (`Calc_Damage_Initial`, ADRatio f2) [Hypothesis] | 불일치 | 없음 — 시뮬은 항상 강화 W |
| 기본 W 지속 | 33~129/초 + 0.51 추가AD + 0.3 AP ×6틱 | 적중 × 0.6/초 (`DPS_Modifier`) = 33~129 + 0.51 + 0.3 | 일치 | — |
| 강화 W(R) | 160/320/480 + 1.2 추가AD + 0.75 AP (`ult_w_*`) | 160/320/480 + 1.2 (f2) + 0.75 AP (`Calc_RW_Damage`) | 일치 | — |
| W 시전 시간 | 0.45/0.225, 강화 0.6/0.45 (`w_cast_*`) | 0.45/0.225, 0.6/0.45 (`Cast_Time_*`) | 일치 | — |
| 패시브 치명타 추가 | (0.10 + 0.001 AP) × 총AD | 0.1 + 0.001 AP (`YunaraPassive.Calc_Damage_Amp`) | 일치 | 곱해지는 AD 종류는 bin 에 없음(비율만 비교) |

## 카이사 (Kai'Sa)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| Q 단일 대상 합계 | 90/123.75/157.5/191.25/225 + 1.125 추가AD + 0.45 AP (= 미사일 40~100, 0.5, 0.2 ×2.25) | 미사일 35/50/65/80/95 + 0.55 추가AD + 0.15 AP, 합계 ×(1+5×0.25)=2.25 → 78.75~213.75 + 1.2375 + 0.3375 (`BaseDamage`, `BonusADRatio`, `APRatio`, `ExtraHitReduction`, `MaxDamageTotal`) | 불일치 | 기본 −11.25, 추가AD↑ AP↓ — AD 빌드 후반 소폭 상승, 초반 하락 |
| 진화 Q 합계 | 150~375 + 1.875 추가AD + 0.75 AP | ×(1+11×0.25)=3.75 → 131.25~356.25 + 2.0625 + 0.5625 (`{b2bd0d2f}`, `MaxDamageEvolved`) | 불일치 | 위와 같은 방향 |
| Q 쿨 | 10/9/8/7/6 | 10~6 (`cooldownTime`) | 일치 | — |
| W 피해 | 30/55/80/105/130 + 1.3 총AD + 0.45 AP | 30~130 (`mEffectAmount[0]`) + 1.3 (mStat2, 총) + 0.45 AP (`TotalDamage`) | 일치 | — |
| W 쿨 | 22/20/18/16/14 | 20/18.5/17/15.5/14 (`Cooldown.values`; 옛 필드 `cooldownTime` 은 22~14) — 2026-12-15 정정 | 불일치(1~4랭크) | 없음 — 시뮬은 5랭크(14) |
| W 마나 | 75 (`mana_cost["w"]`) | 55/60/65/70/75 (`KaisaW.mana[0..4]`) — 2026-12-15 정정(옛 60~85 는 색인 착오) | 일치(5랭크) | 없음 — 85 → 75 로 바꿔도 탐색기 경로·회귀 기준선 숫자가 같다 |
| E 공속 | 40~80% (`e_as_bonus`) | 0.4~0.8 (`mEffectAmount[4]`) | 일치 | — |
| E 쿨·마나 | 16~10 / 30 | 16~10 / 30 | 일치 | — |
| E 평타당 쿨감 (2026-12-15 추가) | 1.0초 — 0.5초씩 두 훅(`get_one_hit_damage`·`on_basic_attack`) | 0.5 (`mEffectAmount[3]`) | 불일치 | 2026-12-15 정정(사용자 승인) — 회귀 기준선 kraken-guinsoo-nashor-terminus T2 −5.35% |
| R 보호막 기본 | 70/90/110 (`r_shield_base`) | 100/150/200 (`RBaseValue`) | 불일치 | 없음(보호막) |
| R AD 계수 | 0.9/1.35/1.8 × 총AD, AP 1.2 | 0.9/1.35/1.8 (`RTotalADRatio`), 1.2 (`RAPRatio`) | 일치 | — |
| 패시브 기본/스택 | lerp(4→30)+0.12AP / lerp(1→8)+0.03AP | 같음 (`PBaseDamage`, `PCurrentPerStackDamage`) | 일치 | — |
| 패시브 폭발 | 잃은 체력 × (0.15 + 0.0006 AP) | 0.15 + 0.0006 AP (`PExecutePercentage`) | 일치 | — |
| 마나 Q/E/R | 55 / 30 / 100 | 55 / 30 / 100 | 일치 | — |

## 코르키 (Corki)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| Q 피해 | 60/105/150/195/240 + 1.25 추가AD + 1.0 AP | 같음 (`PhosphorusBomb.TotalDamage`, ADRatio f2) | 일치 | — |
| Q 쿨 | 9/8.5/8/7.5/7 | 같음 | 일치 | — |
| W 총피해 | 틱 30~90 + 0.4 추가AD + 0.3 AP ×5틱 = 150~450 + 2.0 + 1.5 | 150~450 + 2.0 (f2) + 1.5 AP (`CarpetBomb.MaximumDamage`, `MaximumTicks` 5) | 일치 | — |
| W 쿨 | 20/18/16/14/12 | 같음 | 일치 | — |
| E 피해 | 80~280 + 2.4 추가AD | 같음 (`GGun.TotalDamage`) | 일치 | — |
| E 방깎·마깎 | 12/14/16/18/20 | −12~−20 (`ShredMax`) | 일치 | — |
| E 쿨 | 12 | 12 | 일치 | — |
| R 작은 미사일 | 90/170/250 + 0.85 추가AD (`r_base`) | 100/190/280 + 0.9 추가AD (`MissileBarrage.BaseDamage`, `ADRatio` f2) | 불일치 | R 1발 +10~30 + 0.05 추가AD — DPS 소폭 상승 |
| R 큰 미사일 배율 | ×2 (1.7 = 2×0.85) | ×2 (`RBigOneMultiplier`) | 일치 | — |
| R 충전 단축(평타) | 2 + 치피×2 초 | (1 + 2×stat8)×2 (`AttackRefund`) [Hypothesis: stat8 해석] | 비교불가 | 식 구조 해석 불확실 |
| 패시브 고정 피해 전환 | 20% (`0.2 * (p_base + …)`) | 0.2 (`RapidReload.AttackConversion`) | 일치 | — |
| 마나 Q/W/E/R | 80 / 100 / 70 / 35 | 5랭크 80 / 100 / 70 / 35 | 일치 | — |

## 이즈리얼 (Ezreal)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| Q 기본·AD 계수 | 20/45/70/95/120 + 1.3 총AD | 같음 (`EzrealQ.BaseDamage`, `BaseDamageADRatio` 총) | 일치 | — |
| Q AP 계수 | 0.15 (`q_ap_ratio`) | 0.4 (`BaseDamageAPRatio`) | 불일치 | AP·하이브리드 빌드에서 Q 상승(순수 AD 빌드 무영향) |
| Q 쿨 | 5.5~4.5 | 같음 | 일치 | — |
| Q 마나 | 40 | 31/34/37/40/43 | 불일치 | 미미 |
| W 기본 | 80/135/190/245/300 | 같음 (`EzrealW.BaseDamage`) | 일치 | — |
| W 추가 AD 계수 | 1.0 | 1.15 (`Damage` 계산식 상수, f2) | 불일치 | W 폭발 +0.15 추가AD — 소폭 상승 |
| W AP 계수 | 0.9 | 1.0 (`APRatio`) | 불일치 | AP 빌드에서 상승 |
| W 쿨·마나 | 8 / 50 | 8 / 50 | 일치 | — |
| E 피해 | 80~280 + 0.6 추가AD + 0.75 AP | 같음 (`EzrealE.Damage`, `EAPRatio`) | 일치 | — |
| E 쿨·마나 | 26~14 / 70 | 같음 | 일치 | — |
| 패시브 공속 | 스택당 10%, 5스택, 6s | 0.1 / 5 / 6 (`EzrealPassive`) | 일치 | — |
| R | 미사용(auto_order q,w,e) | 350/600/850 + 1.1 추가AD + 1.2 AP | 비교불가 | 모델 밖 |

## 코그모 (Cog'Maw)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| Q 패시브 공속 | 5/10/15/20/25% (`q_passive_as`) | 0.05~0.25 (`KogMawQ.AttackSpeed`) | 일치 | — |
| Q 피해 | 80/125/170/215/260 + 0.9 AP | 같음 (`TotalDamage`) | 일치 | — |
| Q 방·마저 감소 | 16/20/24/28/32%, 4s | 16~32, 4 (`ShredAmount`, `ShredDuration`) | 일치 | — |
| W 최대 체력 % | 3/3.75/4.5/5.25/6% + 0.00015·AP (`W_PCT`) | (3~6 + 0.015·AP)×0.01 (`TotalHealthDamage`) | 일치 | — |
| W 지속·쿨·마나 | 8s / 17s / 40 | 8 / 17 / 40 | 일치 | — |
| E 피해 | 70/110/150/190/230 + 0.65 AP | 같음 (`KogMawVoidOoze.TotalDamage`) | 일치 | — |
| E 마나 | 40/55/70/85/100 (`e_mana`) | 55/70/85/100/110 (`mana`) | 불일치 | 미미 — 마나 게이트 |
| R 기본·계수 | 100/140/180 + 0.75 추가AD + 0.35/0.40/0.45 AP | 같음 (`BaseDamageCalc`, `APRatio`) | 일치 | — |
| R 잃은 체력 배율 | 1 + 5/6×잃은비율, ≤40% ×2 | 0.8333 (`TooltipMissingHealthDamageAmp`), 2.0 (`FinalDamageMult`) | 일치 | — |
| R 쿨 | 2 / 1.5 / 1 | 2 / 1.5 / 1 | 일치 | — |
| R 마나 램프 | 40 + 40×스택, 최대 400 | 40 (`BaseCost`), 상한 400 (`ManaCostCap`), 8s (`ManaCostDuration`) | 일치 | 스택당 증가폭 40 은 bin 직접 표기 없음(360/9 로 역산) |

## 베인 (Vayne)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| W 최대 체력 % | 6/7/8/9/10% (`W_PCT`) | 4/5.5/7/8.5/10% (`VayneSilveredBolts.MaxHealthRatio`) | 불일치 | 1~4랭크 은화살 고정피해 하락 — 중반 DPS 하락 |
| W 최소 피해 | 50/65/80/95/110 (`W_FLOOR`) | 40/55/70/85/100 (`DamageFloor`) | 불일치 | 저체력 대상 은화살 −10 |
| Q 추가 피해 | 총AD × 75/85/95/105/115% (`Q_AD_RATIO`) | 총AD × 85/95/105/115/125% + 0.5 AP (`TotalADRatio`, `APRatio`, `ADRatioBonus`) | 불일치 | 강화 평타 +10% 총AD — DPS 상승 |
| Q 쿨 | 6/5/4/3/2 | 같음 | 일치 | — |
| Q 마나 | 30 | 30 | 일치 | — |
| R 추가 AD | 35/50/65 (`R_BONUS_AD`) | 35/50/65 (`BonusAttackDamage`) | 일치 | — |
| R 지속 | 8/10/12 | 8/10/12 (`BaseDuration`) | 일치 | — |
| R Q 쿨감 | 30/40/50% | 30/40/50 (`TumbleCDReduction`) | 일치 | — |
| R 쿨·마나 | 100/85/70 / 80 | 같음 | 일치 | — |
| E(선고) | 미모델 | 50~190 + 0.5 추가AD | 비교불가 | 모델 밖 |

## 아지르 (Azir)

| 항목 | adc_sim 값 | CDragon 16.24 값(출처 필드명) | 판정 | DPS 영향 한 줄 |
|---|---|---|---|---|
| W 병사 기본 | 50/65/80/95/110 (`W_BASE`) | 같음 (`AzirW.BaseDamage`) | 일치 | — |
| W AP 계수 | 0.35/0.425/0.5/0.575/0.65 | 같음 (`APRatio`) | 일치 | — |
| W 레벨 가산 | 10레벨부터 +8/레벨 | 10레벨 브레이크포인트 +8/레벨 (`TotalDamage`) | 일치 | — |
| W 온힛 배율 | 0.5 (`W_ONHIT_MULT`, 2026-08-27 사용자 확정) | 0.67 (`OnHitMultiplier`) | 불일치 | 병사 온힛(내셔·리치베인·치속 등) +34% — 온힛 빌드 DPS 상승 |
| W 추가 병사 | +25% (`W_EXTRA_SOLDIER_RATIO`) | 25 (`SubsequentDamageMod`) | 일치 | — |
| W 지속·충전 | 10s / 12~6s / 2충전 | 10 / 12~6 (`mAmmoRechargeTime`) / 2 (`mMaxAmmo`) | 일치 | — |
| W 마나 | 40/35/30/25/20 | 35/30/25/20/20 | 불일치 | 미미 |
| Q 피해 | 75/95/115/135/155 + 0.35~0.55 AP | 같음 (`AzirQWrapper`) | 일치 | — |
| Q 쿨 | 14~6 | 같음 | 일치 | — |
| Q 마나 | 70/80/90/100/110 | 80/90/100/110/110 | 불일치 | 미미 |
| E 피해 | 70/110/150/190/230 + 0.6 AP | 같음 (`AzirEWrapper.TotalDamage`) | 일치 | — |
| E 쿨·마나 | 22~16 / 60 | 같음 | 일치 | — |
| R 피해 | 200/400/600 + 0.75 AP | 같음 (`AzirR.TotalDamage`) | 일치 | — |
| R 쿨·마나 | 120/105/90 / 100 | 같음 | 일치 | — |

---

### 재현 방법

1. 캐시가 없으면 bin 을 받는다: `curl https://raw.communitydragon.org/latest/game/data/characters/<champ>/<champ>.bin.json`. `coach/threat/build_spell_table.py --cache DIR` 가 같은 파일을 저장한다.
2. 각 SpellObject 의 `mSpell.DataValues[].values[rank]` 와 `mSpellCalculations` 파트를 읽는다. 파트 해석은 `coach/threat/spell_extract.py` 의 `_eval_part` 와 같다.
3. adc_sim 쪽은 위 표의 상수명을 `adc_sim/champion.py` 에서 찾는다.

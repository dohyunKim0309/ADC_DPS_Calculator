# adc_sim — 시뮬 공통 규약

`adc_sim/` 의 파일을 만질 때 읽는 문서다. **모든 챔피언에 공통인 것**만 둔다.
챔피언별 모델·가정·결론은 `docs/champions/` 의 그 챔피언 문서에 있다 — 챔피언 코드를 고치기 전에 먼저 읽는다.

## 모듈 지도

| 파일 | 역할 |
|---|---|
| `adc_sim/engine.py` | `run_simulation`(이벤트 루프), `calculate_mitigation`(방어력·마저·관통) |
| `adc_sim/champion.py` | `Target`(더미), `Champion` 베이스(데미지 모델·스탯·마나·이벤트 인터페이스), 챔피언 서브클래스 11종 |
| `adc_sim/item_base.py` | `Item` 공통 인터페이스와 기본 훅(전부 no-op) |
| `adc_sim/core_items.py` · `adc_sim/component_items.py` · `adc_sim/utility_items.py` | 전설템 / 하위템 / 시작템·신발의 전투 동작 클래스 |
| `adc_sim/runes.py` | `Rune` 베이스와 룬(LethalTempo · PressTheAttack · CoupDeGrace · CutDown · Conqueror) |
| `adc_sim/growth.py` | 레벨 성장 곡선(`growth_at_level`) |
| `adc_sim/settings.py` | 전역 설정: export·그래프, `RANKING_SCORING`, γ·순위 규칙 예외, `CASE_RANKING_OUTPUT` |
| `adc_sim/data/items_data.py` | **아이템 스탯·가격의 단일 출처**, 시작 패키지, `pen_rule_ok`, `PATCH` |
| `adc_sim/data/items_registry.py` | `create_item_from_key` — 키로 동작 클래스를 고르고 데이터를 주입한다 |
| `adc_sim/data/recipe_states.py` | 조합 트리의 부분 보유 상태와 하프 코어 예산창 |
| `adc_sim/data/cdragon.py` | Community Dragon 에서 패치 데이터 받아오기(대조용. 자동 반영은 없다) |
| `adc_sim/simulations/receding.py` | 하프 코어 포함 receding-horizon 공통 엔진(`score_combo` · `select_half` · `solve`) |
| `adc_sim/simulations/ranking_core.py` | 4코어 전수 랭킹 공통 러너(`rank_builds`) |
| `adc_sim/simulations/target_archetypes.py` | 상대 타깃 아키타입 표 |
| `adc_sim/simulations/ehp.py` | 유효 체력과 생존성(피흡 환산 포함) |
| `adc_sim/simulations/sim_settings.py` · `adc_sim/simulations/case_ranking.py` | 케이스 기반 랭킹(지금은 애쉬 전용) |
| `adc_sim/simulations/power_compare.py` | 챔피언별 Top1 을 모아 교차 비교 |
| `adc_sim/simulations/` 의 챔피언 이름 파일 | 그 챔피언의 탐색·랭킹·출력 |

## 이벤트 루프 (`engine.run_simulation`)

- 매 스텝 `next_attack` · `skill_dt` · `state_dt` 중 **가장 가까운 시각**까지 진행하고, 그 시점의 이벤트만 처리한다.
- 같은 시각이면 **스킬이 평타보다 먼저**다. `eps`(1e-9)로 같은 시각에 묶이는 것을 막는다.
- 타깃 체력이 0 이하면 끝난다. `DPS = 누적 피해 ÷ 처치 시간`.
- `respawn_to_full_kills=K`: 처치하면 오버킬을 넘기지 않고 풀피로 다시 채워 K개 체력바를 잡는다.
  **K=2 가 프로젝트 표준**이다. 시작 버스트가 분산되고, 현재 체력 비례 피해(몰락한 왕의 검)의 과대평가를 막는다.
  누적 피해에는 처치타의 오버킬이 포함된다. `1` 을 주면 단일 처치로 돌아간다.
- 공속 상한은 3.0 이다(의도된 값 — 고치지 않는다).

## 데미지 모델 (`Champion.get_one_hit_damage`) — 적용 순서

1. **평타 기본 피해**: 룬 `on_attack` 발동 → 기대 물리 = `total_ad × (crit_dmg_mod × crit + (1 − crit))`.
   치명타 확률은 `add_item` 에서 100% 로 자른다(초과분을 AD 로 바꾸는 아이템이 이 모델에 없다).
2. **온힛 합산**: 아이템 `on_hit` + 룬 `get_on_hit_damage` + 챔피언 `get_champion_onhit`.
   - 적용 횟수 = `get_onhit_proc_count`(구인수 = 2회, 여러 개면 max) **+** `get_extra_onhit_applications`(가산).
   - "온힛 1회 추가"류는 가산이라 구인수와 겹쳐도 살아남는다(황혼과 새벽 +1 → 2 + 1 = 3회).
3. **증폭**: 아이템 `get_damage_modifier` + 룬. **서로 다른 소스는 곱한다** — `mod_factor = ∏(1 + mod_i)`
   (실제 규칙, 사용자 확인 2026-07-20). 예: PtA 8% × CutDown 8% × LDR 15% = 1.3411.
   - C44 는 별도 배수이고 평타의 물리 기본 피해에만 붙는다. 예외 둘: 코그모 W 온힛 `[H-C44-KOGW-BUG-1]`,
     유나라 패시브 `[H-C44-YUNPASSIVE-1]`(사용자 확인 2026-08-02).
   - 그림자불꽃은 타깃 체력 40% 이하에서만, 라바돈은 AP ×1.30.
4. **경감**(`engine.calculate_mitigation`): `eff = stat × (1 − %관통) − 고정 관통`(0 아래로 안 내려감),
   `실피해 = raw × 100 / (100 + eff)`. 고정 피해는 경감 없이 더한다.

베이스는 매 평타 `_last_damage_amp`(= `mod_factor`)와 `_last_onhit_applications` 를 남긴다 — 챔피언이
고정 피해에 증폭을 곱하거나 온힛 횟수를 셀 때 쓴다(베인·유나라·트리스타나·진이 읽는다).

## 반환 튜플 규약 — 모양을 정확히 맞춘다

| 훅 | 반환 |
|---|---|
| 아이템 `on_hit` | `(phys, magic, true_base, true_onhit)` 4개 |
| 챔피언·룬 온힛 | `(phys, magic)` 2개 |
| 스킬 `on_skill_hit` | `(phys, magic, true)` 3개 |
| `get_one_hit_damage` | `(phys_base, magic_base, phys_onhit, magic_onhit, true_base, true_onhit)` 6개 |

## 스킬 시전 시간 — 두 채널

베이스 `Champion` 에 있고 기본값은 0 이다(`init_combat_state` 에서 초기화). 설정하지 않은 챔피언은 동작이 그대로다.
엔진이 평타 직전에 소비한다.

| 채널 | 뜻 | 효과 |
|---|---|---|
| `cast_lockout_until` (흡수형) | 평타 캔슬이 되는 스킬 | 그 시각까지 평타를 못 치지만 평타 타이머는 계속 흐른다 → 시전이 평타 간격 안에 들면 손실 없음 |
| `cast_delay_pending` (가산형) | 캔슬이 안 되는 스킬 | 시전 시간을 다음 평타 간격에 그대로 더한다 |

평타 캔슬을 가정하는 챔피언은 캔슬 직후 다음 평타 간격을 `ANIM_CANCEL_CLIP`(0.33초, `adc_sim/champion.py`)로 자른다.
세 번째 통로로 `get_attack_delay_extension(skill_name)` 이 있다 — 스킬별로 다음 평타를 얼마나 미룰지 챔피언이 답한다
(기본 0, 카이사가 쓴다). 어느 챔피언이 무엇을 쓰는지는 챔피언 문서에 있다.

## 마나 모델 (전 챔피언)

- 마나는 **쓰면 없어지는 자원**이다. 전투 시작에 `current_mana = total_mana`, 매 스텝
  `mana_regen_per_sec = (base_mp5 + 성장 + 아이템 mp5) ÷ 5` 만큼 찬다. K개 처치 동안 이어지고 초기화는 한 번이다.
- 스킬은 `can_afford` / `spend_mana` 를 거친다. **마나가 모자라면 쿨이 돌아와도 못 쓴다**(찰 때까지 기다린다 —
  `get_time_to_next_skill_event` 의 `_afford_in` 이 0초 스텝 반복을 막는다). 평타는 마나를 안 쓴다.
- 챔피언별 `base_mana` · `mana_growth` · `base_mp5` · `mp5_growth` · `mana_cost` 는 각 서브클래스에 있다.
- 두 부류: 시전형(카이사·코르키·이즈리얼·코그모·징크스)은 `mana_cost`, 버프형(애쉬·유나라)은 `activate_q` 에서 막는다.

## 지표와 랭킹 규약

- **DPG** = `DPS ÷ (gold ÷ 1000)`.
- **코어 티어**마다 타깃 스탯(`CORE_TARGET_STATS`)과 챔피언·스킬 레벨(`CORE_<CHAMP>_LEVELS`)이 고정이다.
- **컨트롤 빌드**는 후보 풀 안에 있어야 한다(없으면 `RuntimeError`). 기본은 `kraken-pd-ie-ldr`,
  챔피언마다 다른 경우는 챔피언 문서에 적혀 있다. 풀이나 키 이름을 바꿀 때 빠지지 않게 한다.
- **rel_dpg_score** = 코어 구간마다 `빌드 DPG ÷ 컨트롤 DPG` 를 코어 가중으로 더해 ×100.
  가중은 `settings.RANKING_SCORING` 에서 나온다: 기본 `discounted` γ=0.8 → [0.8, 0.64, 0.512, 0.4096].
  `weighted` 모드는 고정 벡터를 쓴다. `CORE_WEIGHTS_RAW` 를 쓰는 곳은 자동으로 따라간다.
- 같은 4개 아이템 **집합**은 순서 후보 중 최고 점수 하나만 남긴다(`combo_best`).
- **모든 챔피언 시뮬의 기본 모드는 1~5코어 receding-horizon 탐색**이다. 옛 4코어 전수 랭킹은 `legacy-ranking` 인자로
  남아 있다(없는 챔피언도 있다 — 챔피언 문서 참조).
- **score 식은 두 계열이다.** 어느 쪽인지는 챔피언 문서에 적혀 있다.
  - 증분(`receding.score_combo`): `score(S, x) = h + √γ·f + γ·V(S+x)`. h = 하프 구간 마지널 DPG,
    f = 완성 구간 마지널 DPG, V = 다음 상태의 최선 score. **스텝마다 기준이 직전 상태**다. 하프 코어를 채점한다.
  - 앵커 누적(챔피언 파일의 `_score_combo` 일부): 한 번의 결정 안에서는 기준이 그 결정 시점의 상태에 고정돼
    첫 아이템의 기여가 뒤 항에 겹친다(결정마다 기준은 다시 잡는다). 두 계열의 점수는 서로 비교할 수 없다.
- **γ 와 순위 규칙의 단일 출처는 `adc_sim/settings.py`** 다: `DEFAULT_DISCOUNT_GAMMA`(0.8) ·
  `RANKING_GAMMA_OVERRIDES` · `RANKING_RULE_OVERRIDES`. 모듈에 숫자를 박으면 `tests/test_ranking_scoring.py` 가 잡는다
  (애쉬·코르키·이즈리얼·코그모·징크스·유나라만 검사한다).
  예외가 있는 챔피언은 시간 선호가 다르므로 `power_compare` 비교에서 감안한다.

## 타깃 아키타입 (`adc_sim/simulations/target_archetypes.py`)

코어 1 → 5 시점의 체력 / 방어력 / 마법 저항력.

| 아키타입 | 1코어 | 2코어 | 3코어 | 4코어 | 5코어 |
|---|---|---|---|---|---|
| 딜러 | 1280/50/39 | 1485/59/42 | 1620/68/44 | 1750/78/46 | 1995/89/49 |
| 브루저(기본) | 1900/70/30 | 2250/95/40 | 2650/125/50 | 3000/155/60 | 3350/185/70 |
| 탱커 | 2100/85/45 | 2550/115/53 | 3050/150/61 | 3550/190/69 | 4050/230/77 |

- 딜러는 원딜 8종 기본 스탯 평균을 레벨 8/10/12/14/16 에 대입하고 도란 체력 80(1~2코어만)을 더한 값이다.
  **딜러만 타깃 레벨이 한 칸 낮다** — 아키타입끼리 절대값을 비교할 때 감안한다(사용자 확정 2026-09-16).
- 하프 구간은 인접 코어의 선형 보간이다(1코어 하프 = 1코어). 추가 체력 = `max(0, HP − 1600)`.
- **쓰는 곳**: 유나라·카이사·트리스타나·진 시뮬과 그 리포트 도구, 코치. `set_target_archetype(name)` 이 완성 코어와
  하프 구간을 함께 바꾼다.
- 브루저의 마저는 코어당 +10, 탱커는 코어당 +8 이다. 딜러 4~5코어 체력은 평균에서 100 을 뺐다.
  유도 과정과 평균값은 모듈의 docstring 에 있다.
- **나머지 챔피언은 옛 단일 표**를 각자 파일에 들고 있다(값은 전부 같다):
  1700/50/30 · 1900/70/35 · 2400/100/55 · 2600/120/75 · 3000/150/95.
  새로 표를 쓰지 말고 이 모듈로 옮긴다 — 챔피언마다 표가 갈라지면 `power_compare` 비교가 무의미해진다.
  두 표를 쓰는 챔피언끼리는 절대 DPS 를 나란히 놓지 않는다.

## 시작 패키지 (`adc_sim/data/items_data.py`)

| 키 | 구성 | 비고 |
|---|---|---|
| A | 도란검 + 광전사 + 핏빛길 | `ADC_PACKAGES` — 여러 챔피언의 기준선이 물려 있다. 바꾸지 않는다(사용자 확정 2026-12-14) |
| B | 도란활 + 탐욕의 군화 + 민첩함 | `ADC_PACKAGES` |
| C | 도란활 + 탐욕의 군화 + 핏빛길 | `ADC_PACKAGES_VIABLE` |
| D | 도란검 + 판금 장화 + 핏빛길 | `ADC_PACKAGES_VIABLE` |
| E | 도란활 + 광전사 + 핏빛길 | `ADC_PACKAGES_VIABLE`, 2026-12-14 추가 |

**피흡 소스(피흡 신발 또는 핏빛길)가 하나는 있어야 한다.** 광전사 + 민첩함(피흡 0)은 어떤 스윕에도 넣지 않는다
(사용자 확정 2026-08-31). 핏빛길은 생명력 흡수 6.75%, 민첩함은 공속 18% 이고 룬은 골드가 들지 않는다.

## 아이템·룬 규약

- **스탯·가격은 `adc_sim/data/items_data.py` 에서만 고친다.** 동작 클래스에 남은 스탯 리터럴은 생성 시 데이터가 덮어쓴다.
- 생성은 `create_item_from_key` 하나로 한다. 윤탈 치명타는 런타임 인자 `yuntal_crit` 이다.
- **관통 배타**(챔피언 무관): 방관 `{ldr, mortal, terminus}` 중 하나, 마관 `{void, terminus, cryptbloom}` 중 하나.
  경계는 둘 다라 공허·무덤꽃과도 못 겹친다. 구현은 `items_data.pen_rule_ok` 하나 — 시뮬마다 상수를 따로 두지 않는다.
- %마법 관통 스탯은 `magic_pen_percent`(`STAT_KEYS` 에 있고 `add_item` 에서 곱연산).
- 방어구 관통을 곱연산으로 합치는 부분은 단순화다. 정밀하게 하려면 모델 가정부터 합의한다.
- **윤탈 치명타는 가정이다**: 대부분 구매한 코어에서는 낮게, 그다음 코어부터 25% 로 본다(`simulate_*_core_path` 안).
  구매 코어 값은 챔피언 시뮬마다 다르다 — 유나라·베인·트리스타나·진 0%, 코르키·이즈리얼 5%,
  애쉬·징크스·카이사·케이스 랭킹 10%, 코그모는 할인 없이 25%. 1~2코어 결론을 직접 좌우한다.
- **LT·PtA 온힛은 적응형**이다(`runes._adaptive_split`): 추가 AP 가 추가 AD 보다 크면 마법, 아니면 물리.
  AP 빌드에서는 마저 경감·마관·그림자불꽃 경로를 탄다.
- 일부 훅(`on_spell_effect` · `apply_dot` · `get_bonus_ap` 등)은 아지르만 부른다. 다른 챔피언이 그 아이템을 들면 스탯만 받는다.

## 패치마다 갱신

변경 전에 AGENTS.md 의 승인 절차를 따른다.

1. **아이템 스탯·가격** → `adc_sim/data/items_data.py` 의 `ITEMS[key]`.
2. **새 아이템** → `ITEMS` 에 키 추가(name · cost · stats · behavior). 특수 동작이 있을 때만 동작 클래스를 만든다.
   특수 효과가 없거나 모델 밖인 아이템은 behavior `"StatOnly"` 로 둔다 — `items_registry` 가 범용 `Item` 으로 만든다(예: 오만).
   **후보 풀에 넣어야 랭킹에 나온다** — 풀은 챔피언 시뮬 파일마다 있다(챔피언 문서 참조).
3. **챔피언 스탯·스킬 계수** → `adc_sim/champion.py` 의 그 서브클래스. 레벨표와 타깃 표도 점검한다.
4. **룬** → `adc_sim/runes.py`.
5. **`items_data.PATCH` 를 같이 올린다**(지금 `"26.24"`). 코치가 이 값으로 패치 불일치를 경고한다.
6. 시뮬을 다시 돌리고, 바뀐 결론을 챔피언 문서의 "결론"과 "이력"에 적는다. 리포트 데이터도 다시 만든다
   (유나라 리포트 빌드는 데이터가 코드보다 낡으면 멈춘다).

수치 출처는 Community Dragon 이다. `python -m adc_sim.data.cdragon` 으로 연결을 확인하고 `snapshot()` 으로 원본을 받는다.
CDragon 의 스킬 계수는 불완전하니(궁 0 등) 기본 스탯은 DDragon 과 대조한다. DDragon 16.24.1 은 전 챔피언의 AD 성장을 0 으로
주는 데이터 버그가 있다. 아이템 고유 효과의 계수(예: 루난 볼트)는 스탯 비교로는 안 잡힌다 — bin 을 직접 본다.

## 자주 틀리는 것

- 반환 튜플 개수를 틀린다(위 표).
- 스탯을 동작 클래스에서 고친다(데이터가 덮어써서 반영되지 않는다).
- 새 아이템을 `ITEMS` 에만 넣고 후보 풀에 안 넣는다.
- 타깃 표나 γ 를 시뮬 파일에 새로 적는다(단일 출처를 쓴다).
- 가설을 사실처럼 적는다. 새 메커니즘은 AGENTS.md 4장대로 표기한다.

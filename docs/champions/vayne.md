# 베인 — 은화살 고정 피해와 구르기 강화 평타로 싸우는 물리 온힛·치명타 원딜

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `Vayne` 은 `adc_sim/champion.py`, 탐색은 `adc_sim/simulations/vayne.py`, 룬 비교는 `adc_sim/simulations/vayne_rune_compare.py` |
| 기본 실행 | `python -m adc_sim.simulations.vayne [gamma]` — 1~5코어 receding-horizon, 8시나리오. 표만 출력 |
| 옛 랭킹 | `python -m adc_sim.simulations.vayne legacy-ranking` — 1~4코어 전수, 룬별 표 2개 + 치속 그래프. `plt.show` 가 블로킹 |
| 보조룬 비교 | `python -m adc_sim.simulations.vayne pta-alacrity-subs [gamma]` — 집공·민첩함 고정, 체력차 극복 대 최후의 일격 |
| 룬 비교 | `python -m adc_sim.simulations.vayne_rune_compare [top_n]` — 치속·집공 전수 랭킹 표 2개, top_n 기본 10 + 컨트롤. 약 1분 30초 |
| 컨트롤 빌드 | `botrk-guinsoo-terminus-pd`(`CONTROL_PATH`) — 전수 랭킹과 power_compare 의 기준 |
| 기본 룬·패키지 | 기본 탐색은 도란의 활 + 탐욕의 군화 고정, 키스톤·전설 룬·보조룬 8조합. 전수 랭킹은 `ADC_PACKAGES` A/B, 보조룬 CutDown |
| γ·순위 규칙 | γ 0.8(`DEFAULT_DISCOUNT_GAMMA`), horizon 5, 마지널 DPG 할인합 최대. 전수 랭킹은 rel_dpg_score |
| DPS 측정 | K=2(`VAYNE_RESPAWN_TO_FULL_KILLS`). R 은 t=0 수동 시전, Q 는 자동 |
| 수치 기준 패치 | 16.24(사용자 승인 2026-12-13). 타깃은 아키타입이 아닌 옛 단일 표 |

공통 규약(데미지 모델 순서·지표·마나·시전 시간 두 채널·시작 패키지)은 `adc_sim/CLAUDE.md` 에 있다.

## 모델

**기본 스탯**(16.24): AD 60(+2.35) · 공속 0.658(계수 0.67, 성장 2.8%) · 사거리 550 · 체력 580(+98) ·
방어력 23(+4.6) · 마저 33(+1.1) · 마나 232(+35) · mp5 7(+0.4). 방어 스탯은 생존성 지표에만 쓴다.

**W 은화살** [H-VAYNE-W] — `Vayne.get_one_hit_damage` 오버라이드
- 3번째 타격마다 고정 피해 `max(W_FLOOR, W_PCT × 대상 최대 체력)`. 비율 4/5.5/7/8.5/10%, 최소 40/55/70/85/100.
- 온힛 proc 루프 **바깥**의 `true_onhit` 채널에 더한다. 카운터는 베인 전용 `sb_stacks` 다.
- 스택은 이번 평타의 온힛 적용 횟수(`_last_onhit_applications`)만큼 쌓인다 [H-VAYNE-W-GUI].
  구인수 팬텀 히트는 스택을 앞당기지만 버스트는 3 에 닿을 때 한 번이라 피해가 2배가 되지는 않는다.
- 예: 풀스택 구인수, sb=0 시작, *=팬텀 히트로 적용 2회.
  평(1) 평(2) 평*(3 버스트→1) 평(2) 평(3 버스트) 평*(1,2) 평(3 버스트) — 코드 실행으로 확인(2026-12-14).
- 고정 피해에 **대미지 증가는 곱하고 경감은 건너뛴다**. 곱하는 값은 베이스가 남긴 `_last_damage_amp`
  = PtA·CutDown·CoupDeGrace·LDR 거인 학살자의 `mod_factor` 다. C44 증폭은 붙지 않는다.

**Q 구르기** [H-VAYNE-Q] — 직접 피해 없는 스킬 이벤트
- 시전하면 `q_empowered` 를 켜고, 다음 평타에 물리 `(총AD × Q_AD_RATIO + 0.5 × AP) × _last_damage_amp` 를 더한다.
  `Q_AD_RATIO` 는 0.85/0.95/1.05/1.15/1.25. 크리·C44 는 안 붙고 대미지 증가만 붙는다. 온힛은 1회 그대로다.
- 쿨 6/5/4/3/2초에 스킬 가속, R 중이면 × (1 − 30/40/50%). 마나 30. 강화 평타를 쓰기 전에는 다시 시전하지 않는다.
- **DPS 기본 설정** `q_first_wall_reset_only=True` — `simulate_vayne_core_path` 가 항상 켠다.
  - 첫 Q 만 벽 평캔: 다음 평타를 `ANIM_CANCEL_CLIP` 0.33초 뒤에 친다.
  - 이후 Q 는 쿨이 돌아온 순간 직전 평타가 0.1초(`Q_RECENT_ATTACK_WINDOW`) 안이면 바로, 아니면 다음 평타 직후에 쓴다.
  - 그 Q 뒤 강화 평타는 `Q_CAST_TIME` 0.25초 + 평타 간격 뒤다. 엔진 타이머를 `attack_timer_override_pending` 로 덮는다.
- 저수준 모드 — 생성자 기본값 `q_first_wall_reset_only=False`, 시뮬은 쓰지 않는다.
  - `q_wall_reset=False` 오픈 필드: 시전 0.25초를 가산형 `cast_delay_pending` 으로 잃는다.
  - `q_wall_reset=True` 벽: 다음 평타 간격을 0.33초로 자르고 시전 시간은 없앤다.
  - R 중 Q: 은신을 지키려고 평타를 1초(`Q_STEALTH_ATTACK_DELAY`) 막는다. 흡수형 `cast_lockout_until` 이다.

**R 결전** [H-VAYNE-R]
- t=0 에 한 번 수동 시전한다. 마나 80, 쿨 100/85/70초. 추가 AD 35/50/65, Q 쿨 감소 30/40/50%, 지속 8/10/12초.
- 만료되면 추가 AD 를 되돌린다. 자동 시전은 꺼져 있어 다시 쓰지 않는다 — 처치가 긴 초반 코어에서는 전투 도중 끝난다.
- R 중 Q 는 비노출 시작 시각 `unseen_since` 를 남기고 평타가 지운다.
  그림자 검의 밤의 추적자가 이 값을 읽는다: 1초 이상 비노출 뒤 첫 평타에 고정 피해 50 + 물리 관통력 150%.

**스킬 레벨**: 선마 Q→W→E, R 은 레벨 기반 [H-VAYNE-SKILL]. 표는 탐색 설정.

**모델하지 않은 것**: E(선고), 패시브 이동 속도, R 이동 속도, 핏빛길 피흡(함정 참조).
짧은 사거리 550 의 불리함도 모델 밖이다 — 시뮬은 늘 평타가 닿는다고 본다. 징크스 문서의 저평가 주의와 거울상이다.
전체 미반영 목록은 `docs/unmodeled.md`.

## 가정과 가설

출처 스펙: `docs/superpowers/specs/2026-07-01-vayne-design.md` §9. 수치는 bin·LoL Wiki·DDragon 3소스 교차검증 후 16.24 로 갱신.

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| [H-VAYNE-W] | 은화살은 proc 루프 바깥 고정 채널, 베인 전용 3타 카운터 | 가설 | 스펙 §9 H-VAYNE-W-1 |
| [H-VAYNE-W-GUI] | 스택 = 평타의 온힛 적용 횟수. 팬텀 히트가 가속, 버스트 2배 없음 | 가설 | 2026-07-14, `tests/test_vayne_silverbolts.py` |
| H-VAYNE-W-2 | 은화살은 대미지 증가로 증폭, 경감은 건너뜀. C44·그림자불꽃 제외 | 가설, 사용자 정정 반영 | 스펙 §9, `tests/test_vayne_pta_silverbolts.py` |
| [H-VAYNE-Q] | Q 추가 피해에 크리·C44 미적용, 대미지 증가만 적용 | 확정 | 사용자 확인 2026-07-14, `tests/test_vayne_c44_scope.py` |
| [Hypothesis] | Q 의 AP 0.5 몫도 물리 피해로 넣는다 | 가설 | 16.24 갱신 2026-12-13 |
| [H-VAYNE-Q-WALL-1] | Q 는 오픈 필드에서 평타 캔슬 불가, 벽에 붙어 구를 때만 가능 | 확정 | 사용자 확정 2026-07-20 |
| [H-VAYNE-Q-CAST-1] | Q 시전 0.25초 — 오픈 필드는 순수 손실, 벽과 DPS 기본 설정에서는 없음 | 확정 | 사용자 확정 2026-07-20 |
| 없음 | DPS 기본 설정: 첫 Q 만 벽 평캔, 이후 0.1초 창 또는 다음 평타 직후 Q | 확정 | 사용자 확정 2026-07-28, `tests/test_vayne_tumble.py` |
| 없음 | R 중 Q 뒤 은신 1초를 지키고 공격 — 저수준 모드 | 확정 | 사용자 확정 2026-07-25 |
| [H-VAYNE-R] | R 은 t=0 한 번, 추가 AD 고정·Q 쿨 감소. 은화살 비율은 안 늘림 | 가설 | 스펙 §9 H-VAYNE-R-1 |
| [H-VAYNE-SKILL] | 선마 Q→W→E, R 레벨 기반 | 가설 | 스펙 §9 |
| H-VAYNE-DATA-1 | AD 성장 2.35 — DDragon 의 0 은 데이터 버그라 bin·Wiki 값 | 가설 | 스펙 §9 |
| H-VAYNE-CTRL-1 | 컨트롤 `botrk-guinsoo-terminus-pd` | 확정 | 사용자 확정, 스펙 2026-07-01 |
| 없음 | 윤탈 치명타: 구매 코어 0%, 다음 코어부터 25% | 0% 확정, 25% 가정 | 사용자 확정 2026-07-20, 실 인게임. 이전 10% 는 오류 |

## 탐색 설정

**타깃·레벨**: `CORE_TARGET_STATS` 는 애쉬와 같은 옛 단일 표를 파일에 복사해 둔 것이다(값은 `docs/champions/ashe.md`).

| 코어 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| 챔피언 레벨 | 9 | 11 | 13 | 15 | 17 |
| Q/W/E/R | 5/2/1/1 | 5/3/1/2 | 5/5/1/2 | 5/5/3/2 | 5/5/4/3 |

`_skill_levels_for_core` 가 네 값의 합이 레벨과 같은지 assert 한다. E 는 미모델이라 레벨만 차지한다.

**기본 탐색 후보 풀**(`CANDIDATES_BY_SLOT`) — 리스트 자체가 슬롯 제약이다.

| 코어 | 후보 |
|---|---|
| 1 | botrk guinsoo kraken terminus wit runaan pd rfc statikk yuntal25 c44 storm collector umbral essence |
| 2 | botrk guinsoo kraken terminus wit runaan pd ie rfc collector yuntal25 statikk storm umbral essence |
| 3 | ie ldr guinsoo terminus pd collector wit kraken storm umbral essence |
| 4·5 | ie ldr pd runaan rfc collector kraken wit statikk terminus c44 storm umbral essence |

- 결과로 윤탈·몰락한 왕의 검은 1~2코어, C44 는 1·4·5코어, LDR 은 3코어부터다. 중복 금지, 관통 배타는 `pen_rule_ok`.
- **8시나리오**, 출력 순서도 이 순서다. 모두 도란의 활 + 탐욕의 군화.
  키스톤 치속 → 집공 × 전설 룬 핏빛길(공속 0) → 민첩함(공속 18%) × 보조룬 체력차 극복(CutDown) → 최후의 일격(CoupDeGrace).
- `SimCache` 는 순서 무관 집합 + 윤탈이 막 산 코어인지를 키로 메모이즈한다.
- `solve_greedy` 옵션: `initial_fixed` 로 앞 코어 고정, `first_step_horizon`·`second_step_horizon` 으로 1·2코어 선택의 lookahead 만 줄인다.

**전수 랭킹**(`legacy-ranking`·`vayne_rune_compare`·power_compare)
- 1~4코어 후보 리스트의 곱에서 중복·관통 배타를 뺀 22,703 경로 × `ADC_PACKAGES` A/B. 4코어 후보는 위 4·5 행과 같다.
- `ranking_core.rank_builds` 로 같은 집합은 최고 1행, 컨트롤은 지정 순서로 고정하고 정규화한다. 키스톤 치속·집공 각각, 보조룬 CutDown.
- power_compare: best 는 치속·집공 1위 중 절대 가중 DPG 가 큰 쪽, meta 는 치속 기준 컨트롤(최적 패키지).

## 결론

해당 없음 — 기본 8시나리오 탐색의 결과를 문서로 남긴 적이 없다.

참고값(2026-12-14, 문서 재구성 중 `vayne_rune_compare` 실행 · 16.24 · 옛 4코어 전수 · 보조룬 CutDown · γ 0.8 가중):
- 치속 rel_dpg 1위 `윤탈-구인수-LDR-크라켄` [B 도란활+탐욕+민첩함] 119.0.
- 집공 1위 `그림자 검-폭풍갈퀴-LDR-무한` [B] 123.0. 그림자 검 발동 규칙(함정)의 영향일 수 있다 [미확인].

## 함정

- 팬텀 히트로 은화살이 앞당겨지는 효과는 현재 체력 비례 아이템(몰락한 왕의 검)이 든 빌드에만 영향을 준다.
  전 크리 코어 빌드는 그런 아이템이 없어 영향이 없다.

- **시뮬은 `q_first_wall_reset_only=True` 로 만든다.** 생성자 기본값은 저수준 오픈 필드 모드라 DPS 가 다르다. 실험·테스트에서 섞지 않는다.
- **은화살·Q 는 베이스 stash 두 값에 기댄다** — `_last_damage_amp`, `_last_onhit_applications`. 베이스 데미지 함수를 고칠 때
  유지한다. `_last_onhit_applications` 는 유나라도 읽는다. 베이스의 `attack_timer_override_pending`·`unseen_since` 도 베인용이다.
- **은화살 팬텀 히트 가속의 CTRL 영향**(16.24, B 패키지, 치속+CutDown): 가속 전 대비 T2 −0.11% · T3 +3.03% · T4 +4.36%.
  CutDown 을 빼면 T3 가 −0.47% 로 부호가 바뀐다. 원인 미규명 [Hypothesis] — "%증폭이 몰락한 왕의 검 손실을 키운다"는
  근거가 없다. 값은 `tests/test_vayne_silverbolts_botrk_interaction.py` 가 고정하니 인용 전에 테스트를 다시 돌린다.
- **그림자 검 발동이 주석과 다르다**: `_cast_q` 주석은 "DPS 기본 설정에선 비노출이 최대 0.33초라 안 터진다"고 하지만,
  둘째 Q 부터는 0.25초 + 평타 간격 뒤에 치므로 간격이 0.75초를 넘으면 R 중 Q 마다 터진다.
  1코어 그림자 검 단독·집공으로 2.57~8.79초에 6회 발동을 확인했다(2026-12-14). 의도인지 [미확인] — 그림자 검이 상위면 먼저 본다.
- **핏빛길 피흡은 시뮬에 안 들어간다**: 핏빛길 시나리오는 공속 0 만 반영하고 `rune_lifesteal` 을 넘기지 않는다.
  회복·생존성 열이 낮게 나온다. DPS 는 무관하다. 전수 랭킹의 패키지 A 도 같다.
- 다른 고정 피해(코르키, 악마사냥꾼 석궁)는 아직 대미지 증가를 받지 않는다 — 고정 피해 증폭 일반화는 후속 과제다.
- 컨트롤은 `_build_all_paths` 가 없으면 끝에 강제로 넣고, `rank_builds` 는 그래도 없으면 `RuntimeError` 를 낸다.
  후보 풀에서 botrk·guinsoo·terminus·pd 를 빼지 않는다.
- 타깃이 옛 단일 표라 아키타입을 쓰는 챔피언(유나라·카이사·트리스타나)과 절대 DPS 를 나란히 놓지 않는다.

## 이력

- 2026-07-01 베인 시뮬 추가: 4코어 전수 RelDPG 랭킹, 컨트롤 `botrk-guinsoo-terminus-pd`, 가중 5:4:3:3.
- 2026-07-06 랭킹 파이프라인을 `ranking_core.rank_builds` 로 옮겼다(골든 diff 0).
- 2026-07-14 Q 추가 피해에서 크리·C44 를 뺐다. 이전 스펙은 크리 자연 반영이라 크리 코어를 과대평가했다.
- 2026-07-14 은화살 스택을 온힛 적용 횟수만큼 쌓게 고쳤다 [H-VAYNE-W-GUI]. 당시 CTRL T2~T4 가 −1% 안팎 떨어졌고,
  팬텀 히트로 버스트가 앞당겨져 몰락한 왕의 검의 현재 체력 % 피해를 잃는다고 해석했다.
  CutDown 을 빼면 T3 델타가 +4.19% 로 뒤집혀 "%증폭이 BotRK 손실을 키운다"고 결론냈다.
- 2026-07-20 치속·집공 룬 선택 추가, 은화살에 대미지 증가 자동 적용. Q 오픈 필드 평캔 불가·시전 0.25초 확정.
- 2026-07-20 윤탈 구매 코어 치명타 10% → 0%(실 인게임 확인). 순차 그리디 5코어 탐색 추가.
- 2026-07-21 C44 를 4코어 후보에, 07-22 폭풍갈퀴를 2~5코어 후보에 넣었다.
- 2026-07-22 첫 처치 오버킬을 두 번째 체력바로 넘기던 엔진 동작을 없앴다.
- 2026-07-25 R 중 Q 뒤 평타 1초 잠금(은신)을 넣었다.
- 2026-07-26 DPS 기본 설정을 첫 Q 벽 평캔 1회로 바꿨다. 이 설정의 은화살 픽스 델타 T2 −1.02% · T3 +4.04% · T4 +4.52%.
- 2026-07-28 이후 Q 규칙(0.1초 창, 0.25초 + 새 평타 타이머)을 사용자가 확정했다.
- 2026-08-08 기본 CLI 를 1~5코어 receding-horizon 으로 바꾸고 옛 전수 랭킹은 `legacy-ranking` 으로 남겼다.
- 2026-08-16 표에 회복·생존성 3축을 넣었다.
- 2026-08-31 타깃 마저를 일괄 +5 했다.
- 2026-09-15 성장 곡선 정정 뒤 재측정: CutDown 제거 시 T3 부호 반전이 사라졌다(−0.48%, CutDown 있을 때 −0.49%).
  델타 T2 −0.12% · T3 −0.49% · T4 +4.42%. "%증폭이 BotRK 손실을 키운다"는 근거를 잃었다.
- 2026-12-13 16.24 갱신: W 4~10%·최소 40~100, Q 총AD 85~125% + AP 0.5, 공속 계수 0.67·성장 2.8, 체력 580(+98).
  재측정에서 부호 반전이 반대 방향으로 되살아났다(CutDown 있음 T3 +3.03%, 없음 −0.47%).
  변경을 하나씩 켜 보니 Q 총AD 계수 75~115% → 85~125% 하나가 만든다. CutDown 60% 문턱 정렬 탓으로 추정 [Hypothesis].
- 2026-12-14 문서 재구성: `vayne_rune_compare` 소요를 약 1분에서 약 1분 30초로 재측정했다(22,703 경로).
  은화살 예시의 7번째 평타를 "3 버스트→1" 에서 "3 버스트" 로 고쳤다(코드 실행 결과). R 이 "상시"라는 표현을 걷어냈다.

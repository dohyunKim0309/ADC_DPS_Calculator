# 트리스타나 — Q 공속 버프와 E 폭발 화약을 얹은 크리 평타 캐리, 단일 대상 시뮬

## 한눈에

| 항목 | 내용 |
|---|---|
| 클래스·파일 | `Tristana` — `adc_sim/champion.py` · 시뮬 `adc_sim/simulations/tristana.py` · 탐색기 `tools/tristana_explorer_data.py` |
| 실행 명령 | `python -m adc_sim.simulations.tristana [target=<아키타입>] [γ]` — 아키타입은 dealer · bruiser · tank, 기본 bruiser |
| | 패키지별 1~5코어 receding-horizon(하프 포함) + 메타 빌드 표. 표만 출력해 헤드리스 안전, 아키타입 하나에 약 30초 |
| | 탐색기: `python -m tools.tristana_explorer_data <출력경로>` · `--verify`, 리포트: `python -m tools.build_explorer_report tristana` |
| 컨트롤 빌드 | 메타 빌드 2종 `CONTROL_PATHS` — 윤탈-나보리-무한-도미닉 / 크라켄-나보리-무한-도미닉. 비교 표와 탐색기 강제 전개용 |
| 기본 룬·패키지 | 치명적 속도 + 체력차 극복, 파편 공속 10% + 적응형 AD 5.4. 패키지는 시나리오 축이고 기본값은 A |
| γ·순위 규칙 | γ 0.8 — `discount_gamma("tristana")`. 탐색기: mDPG 1차, 0.5% 동률이면 score. CLI: score 최대(`receding.solve`) |
| 수치 기준 패치 | 26.23 — 2026-11-19 3소스 교차검증. 16.24 에서 그대로임을 2026-12-14 확인 |
| 테스트 | `tests/test_tristana.py`(수치·E 스택·Q 공속·나보리) · `tests/test_explorer_pins.py`(고정·메타 경로 전개) |

## 모델

공통 데미지 모델·마나 모델·시전 시간 채널은 `adc_sim/CLAUDE.md` 를 본다. 아래는 트리스타나 고유 부분이다.

- **기본 스탯**: AD 60(+3.4), 공속 0.656 / 비율 0.694 / +1.5%, 사거리 550, 체력 640(+102), 방어 30(+4.0), 마저 33(+1.1),
  마나 300(+32) / mp5 7.2(+0.45). AD 성장은 DDragon 의 0 이 데이터 버그라 bin `damagePerLevel` 3.4 를 쓴다.
  방어 스탯은 생존성 계산에만 쓴다.
- **평타**: 베이스 데미지 모델 그대로다. 크리·온힛·증폭 순서는 공통 문서를 따른다.
- **Q 속사**: 쿨과 마나가 되면 바로 시전한다(t=0 포함). 7초간 추가 공속 40/60/80/100/120%. 시전 시간 0.
  쿨 20~16, 마나 15~35 — bin `manaValues` 값이다. bin 의 `mana` 필드 30~50 은 옛 값이다.
- **E 폭발 화약**: 쿨과 마나가 되면 Q 다음 순서로 시전한다. 쿨 16~14(시전 시점부터), 마나 50~70.
  - 붙어 있는 동안 평타마다 **그 평타의 총 온힛 적용 횟수만큼** 스택이 쌓인다(`_last_onhit_applications`, 구인수 팬텀히트 = 2).
  - 4스택이 되면 그 평타에서 바로 터져 물리 온힛 채널에 더해진다. 4를 넘는 스택은 버린다.
  - 4스택 전이면 시전 4초 뒤 그때의 스택으로 터진다 — 스킬 피해 이벤트 `e_detonate`.
  - 피해: `(60~160 + 0.8·추가AD + 0.5·AP) × (1 + 0.25·스택) × (1 + 0.4·치확·(치피배수 − 1))` — bin `ActiveDamage` 식, 물리.
    추가 AD 는 총 AD 에서 레벨 기본 AD 를 뺀 값이다.
  - 대미지 증폭은 붙고 평타 크리·C44 는 안 붙는다(자체 치확 배수만). 4스택 폭발은 그 평타의 `_last_damage_amp`,
    만료 폭발은 `_damage_amp` 를 쓴다 — 둘 다 C44 를 뺀 곱연산이다.
  - 시전 시간 = 평타 윈드업 `0.14801 ÷ 현재 공속`. 평타 캔슬 불가로 보고 가산형 `cast_delay_pending` 에 더한다.
- **나보리**: `on_basic_attack` 에서 평타당 한 번 Q·E 남은 쿨을 ×0.85 한다. 구인수 횟수에 곱해지지 않는다.
- **스킬 레벨**: E 선마 → Q 차선마 → W. E 는 1·4·5·7·9 레벨, Q 는 2·8·10·12·13 레벨에 오른다(`skill_levels`).

  | 챔피언 레벨 | 8 | 9 | 10 | 11 | 12 | 13 이상 |
  |---|---|---|---|---|---|---|
  | Q / E | 2 / 4 | 2 / 5 | 3 / 5 | 3 / 5 | 4 / 5 | 5 / 5 |

- **모델하지 않은 것**: W 로켓 점프와 R 대포 발사(쓰지 않는다 — 이동기·마무리기로 본다), E 패시브(처치 시 폭발),
  레벨 비례 사거리 패시브, 징수의 총 처형(`TheCollector.execute_threshold` 는 있지만 아무 데서도 읽지 않는다), 나보리 이속.

## 가정과 가설

| 태그 | 내용 | 상태 | 근거와 날짜 |
|---|---|---|---|
| `[H-TRIST-E-STACK]` | E 스택 = 평타의 총 온힛 적용 횟수. 구인수 팬텀히트는 2스택 | 가설 | Wiki "on-hit effect … Phantom Hit" 인용, 2026-11-19 |
| `[H-TRIST-E-CAST]` | E 시전 시간 = 평타 윈드업 14.801% ÷ 공속, 가산형 | 가설 | Wiki 윈드업 비율, 2026-11-19 |
| `[H-TRIST-SKILL]` | 스킬 오더 E > Q > W, 궁 6/11/16 | 가설 | op.gg 26.23 우선순위 |
| `[H-NAVORI-1]` | 나보리: 평타마다 기본 스킬 남은 쿨 ×0.85 | 가설 | LoL Wiki·CDragon 교차검증 |
| `[H-HALF-2]` | 하프 구간에서 이미 완성된 윤탈은 25% | 가설 | 유나라 규약 |
| — | 킷 범위: Q·E 만 쓰고 W·R 은 쓰지 않는다. E 패시브·사거리 패시브 미모델 | 확정 | 사용자 확정 2026-11-19 |
| — | 단일 대상만 본다 — 적 수 축 없음 | 확정 | 사용자 확정 2026-11-19 |
| — | 후보는 AD 아이템만, AP 제외 | 확정 | 사용자 확정 2026-11-19 |
| — | 시작 패키지는 피흡 규칙을 지킨다. op.gg 26.23 실전 1위인 도란활 + 광전사 + 민첩함은 피흡 0 이라 제외 | 확정 | 사용자 확정 2026-11-19 |
| — | 윤탈 치명타: 구매 코어 0% → 다음 코어부터 25% | 가정 | 유나라·베인과 같은 가정. 실측 아님 |
| — | 수치 3소스: CDragon `tristana.bin` · LoL Wiki V26.21 · DDragon 16.23.1. Meraki 는 26.01 이전 값이라 기각 | 확정 | 2026-11-19 |

## 탐색 설정

**리포트는 기존 템플릿을 쓴다.** 후보 순서는 mDPG 1차, 최고치와 0.5% 안이면 동률로 보고 score 로 세운다(`_order_rows`).
전개는 mDPG · score · m생존 각 상위 3 의 합집합에 고정 항목과 메타 경로를 더한 것이다. 리포트 구성·화면은
`docs/reports/README.md` 가 정본이다. 생존성 정의는 `adc_sim/simulations/ehp.py`. 점수식은 공통 엔진 `adc_sim/simulations/receding.py`.

- **후보 풀**(`CORE_POOL`, AD 15종): kraken · yuntal25 · navori · ie · ldr · collector · c44 · storm · pd · runaan · guinsoo ·
  bot · terminus · statikk · mortal. 유나라 풀의 AD 쪽 13종에 나보리·징수의 총을 더했다.
- **슬롯 제약**: 윤탈(`yuntal25`)은 1~2코어만(`YUNTAL_MAX_SLOT`), 1코어에서 ldr · mortal 제외(`CORE1_EXCLUDED`),
  관통 배타 `pen_rule_ok`. 슬롯별 후보 수는 13 / 15 / 14 / 14 / 14.
- **시나리오 축 = 시작 패키지.** CLI 는 `ADC_PACKAGES_VIABLE` 전체(A~E 5종)를 돈다. 탐색기 `SCENARIOS` 는 A~D 4종이다.
  패키지 구성은 `adc_sim/CLAUDE.md`. 아키타입은 CLI 가 `target=` 로 하나, 탐색기는 3종 모두.
- **고정 전개**(`PINNED_BY_SLOT`): 1코어 c44, 3~5코어 terminus · ldr — 유나라·카이사 목록에서 루난만 뺐다(단일 대상이라 무의미).
  여기에 메타 2경로(`FORCED_PATHS` = `CONTROL_PATHS`)를 순위와 무관하게 끝까지 전개한다.
  불변식은 `tests/test_explorer_pins.py` 가 생성된 JSON 으로 검사한다.
- **하프 코어**: 유나라 규약 — `adc_sim/data/recipe_states.py` 의 예산창 후보 중 스텝 마지널 DPG 최대(`receding.select_half`).
  5코어 직전 하프는 재지 않는다(`HALF_INCLUDE_LAST_SLOT = False`).
- **레벨표**: 완성 9/11/13/15/17(`CORE_LEVELS`), 하프 8/10/12/14/16(`HALF_TIER_LEVELS`). 스킬 레벨은 모델 절의 표.
- **DPS**: K=2 지속딜, 단일 대상. 나보리 조합식(단검 + 열정의 검 + 단검)은 하프 코어용으로 `adc_sim/data/items_data.py` 에 있다.
  탐색기 JSON 에는 DPG·하프 DPG 를 싣지 않는다 — dps·gold 에서 리포트가 계산한다.
- **`--verify`**: 브루저 · 패키지 A 에서 `receding.solve`(순열 전수)와 1코어 후보 score 가 같은지 본다.

## 결론

해당 없음 — 검토를 거친 결론 기록이 없다. 2026-12-14 의 CLI 측정값은 이력에 참고로 남겼다.

## 함정

- **패키지 축이 CLI 와 탐색기에서 다르다.** CLI 는 5종, 탐색기는 A~D 하드코딩이다. 탐색기 `meta.package` 문구와
  두 모듈의 독스트링도 "4종" 이다. E 를 리포트에 넣으려면 `SCENARIOS` 와 `COPY["scenarios"]` 를 같이 고친다.
- **전투가 몇 초라 Q 는 사실상 상시, E 는 한두 번만 터진다.** 나보리 쿨감 가치가 긴 교전보다 덜 잡힌다.
- **징수의 총은 처형이 없어 저평가된다.**
- **power_compare 에 연동하지 않았다.** 다른 챔피언 다수가 옛 고정 타깃표라 섞으면 비교가 무의미하다.
- **리포트 배포 URL**: https://claude.ai/artifact/LCc5PCP74nEsZpy2hQSZAJ — 갱신은 이 URL 에 publish 한다. 새로 만들지 않는다.
  탐색기 데이터가 12MB 를 넘어 빌드가 gzip+base64 로 싣는다(Artifact 한도 16MB) — `docs/reports/README.md`.
- **로컬 탐색기 데이터는 16.24 아이템 갱신 전이다.** docs/reports/tristana_explorer.json 은 2026-11-19 생성분이고,
  12-13 의 아이템 변경(폭풍갈퀴 공속 20 → 25%, 도란활 AD 8 → 7, 탐욕의 군화 1000 → 1100G)이 빠져 있다.
  배포본의 데이터 시점은 [미확인]. 기존 템플릿 빌드는 소스 지문을 검사하지 않으니 다시 배포하기 전에 데이터를 새로 만든다.
- **E 증폭 경로가 두 곳이다**(4스택 = 평타의 `_last_damage_amp`, 만료 = `_damage_amp`). `_damage_amp` 는 C44 를
  아이템 이름 "Hextech Scope C44" 로 거른다. 증폭 규칙을 바꾸면 두 곳을 같이 본다.
- **탐색기 도구 독스트링이 옛 유나라 탐색기 경로를 가리킨다.** 그 도구는 `_to_delete/yunara_explorer_data.py` 로 옮겨졌다.

## 이력

- 2026-11-19: 신규 — 패치 26.23 수치 3소스 교차검증, 킷 모델 사용자 확정, 하프 코어용 나보리 조합식(CDragon id6675) 추가,
  탐색기 리포트 배포. 당시 시작 패키지는 `ADC_PACKAGES_VIABLE` 4종이었고 실행 시간은 아키타입 하나에 약 40초였다.
- 2026-12-14: main 병합 때 16.24 재확인 — 기본 스탯(DDragon 16.24.1)과 Q 공속·쿨·E 기본 피해·계수·쿨·마나(CDragon 16.24 bin)가
  그대로였다. 문서 이관 때 기본 스탯과 Q·E 쿨·마나를 `coach/data/snapshot/16.24.1.json` 으로 다시 대조했다.
- 2026-12-14: 패키지 E(도란활 + 광전사 + 핏빛길)가 `ADC_PACKAGES_VIABLE` 에 들어와 CLI 시나리오가 5종이 됐다. 탐색기는 4종 그대로다.
- 2026-12-14: 문서 이관 때 CLI 1회 실행 — 브루저 · γ 0.8, 약 27초. 5개 패키지 모두 score 그리디 궤적이
  윤탈 - 무한 - 도미닉 - C44 - 크라켄 이었다. 검토 전 참고값이다.

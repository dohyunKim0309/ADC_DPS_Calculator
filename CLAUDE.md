# CLAUDE.md

> 이 파일은 Claude Code가 매 세션 자동으로 읽는다. 운영 규칙(승인/변경 절차)은 **`AGENTS.md`가 우선**이며, 이 문서는 프로젝트 구조·도메인 지식·패치 갱신 흐름을 다룬다. 둘이 충돌하면 `AGENTS.md`를 따른다.

## 목적
롤(LoL) 전투를 **이벤트 기반(event-driven)** 으로 시뮬레이션해서, **패치마다 어떤 아이템트리(코어 순서)가 수학적으로 가장 뛰어난지**를 DPS·골드효율로 정량 비교·랭킹하는 도구.
- 핵심 산출물: 챔피언별 코어 빌드 랭킹, 챔피언 간 파워 비교, CSV/JSON 리포트, matplotlib 그래프.
- 결론은 "이론상 DPS 모델" 위에서 나온다. 실측이 아니라 **모델/가설의 합**이라는 점을 항상 기억할 것(→ 가설 태깅 규칙).

## 실행
- 환경: **`.venv` 하나로 통일**(Python 3.10). 의존성은 `requirements.txt` 한 줄 = **matplotlib**(numpy 등은 matplotlib가 끌어옴; 그 외는 표준 라이브러리 `csv/json/datetime/pathlib/itertools`).
  - 셋업: `python3.10 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt`
  - ⚠️ 시스템 `python3`(3.9)나 다른 인터프리터로 돌리지 말 것. 항상 **`.venv/bin/python`** 사용.
- 시뮬은 패키지 모듈이라 **repo 루트에서 `-m`으로 실행**한다:
  - `.venv/bin/python -m adc_sim.simulations.ashe` — 애쉬 4코어 랭킹(+1~3코어 별도 랭킹 — 가중은 설정 파생 상위 3개)
  - `… adc_sim.simulations.yunara [late-yuntal] [half5] [target=dealer|bruiser|tank] [gamma]` —
    **기본** 유나라 1~5코어 receding-horizon(하프 코어 포함, §Yunara 빌드 탐색).
    40표(패키지 5 × 파편 2 × TC1/2/3+MIX 1:1:1 — 2026-12-14 패키지 E 추가로 32→40), 표만 출력이라
    **헤드리스 안전**(matplotlib 비의존). 전체 ≈15분은 32표 시절 측정값(40표로는 재측정 안 함). `target=` 로 상대 타깃 아키타입 교체(기본 브루저).
  - `… adc_sim.simulations.kaisa` / `.corki` / `.ezreal` / `.cogmaw`
  - `… adc_sim.simulations.vayne [gamma]` — **기본** 베인 1~5코어 receding-horizon 탐색(마지널 DPG 미래 할인합, γ 기본 0.8, 베인 DPS 측정 K=2). 8시나리오(치속/집공 × 핏빛길/민첩함 × 체력차 극복/최후의 일격), 도란활+탐식 고정. 출력 순서도 이 축 순서를 따른다.
  - `… adc_sim.simulations.vayne legacy-ranking` — 보존된 기존 1~4코어 전수 랭킹(온힛+크리 풀, 컨트롤 botrk-guinsoo-terminus-pd).
  - `… adc_sim.simulations.vayne pta-alacrity-subs [gamma]` — 집공·민첩함 고정 후 최후의 일격/체력차 극복 receding-horizon 비교.
  - `… adc_sim.simulations.vayne_rune_compare [top_n]` — LT vs PtA 룬 비교(top_n 기본 10 + 컨트롤, 코어 타이밍별 DPS/DPG 나열). 두 룬 전수 랭킹 소요 ≈1분.
  - `… adc_sim.simulations.jinx` — 징크스 4코어 랭킹(미니건+W, Get Excited OFF, Ashe 크리풀·컨트롤 kraken-pd-ie-ldr 재사용)
  - `… adc_sim.simulations.azir [gamma | legacy-ranking]` — **아지르**(미드 AP) 1~5코어 receding-horizon(기본, PtA·LT 룬별 궤적 + 컨트롤 레퍼런스) / `legacy-ranking` 4코어 전수(집합 메모이즈, 룬별 표 2개). 표만 출력(헤드리스 안전). 전수 ≈ 98k 경로지만 고유 집합 시뮬만 돌아 수 분.
  - `… adc_sim.simulations.tristana [target=dealer|bruiser|tank] [gamma]` — **트리스타나** 1~5코어 receding-horizon(하프 포함, 단일 대상),
    시작 패키지 4종(ADC_PACKAGES_VIABLE)별 궤적 + 메타 빌드 2종 표. 표만 출력(헤드리스 안전), 아키타입 1개 ≈40초.
  - `… adc_sim.simulations.power_compare` — 챔피언 간 Top1/Basic 비교
  - `… adc_sim.simulations.case_ranking ["케이스필터"]` — **애쉬 케이스 기반 빌드 랭킹**(비-방어 전 아이템 전수조사, 14케이스). 표만 출력(그래프/`plt.show()` 없음)이라 **헤드리스 안전**. 인자로 케이스명 부분일치 필터(예: `"alldps/nohc"`). 전체 ~45초.
- 각 시뮬 모듈은 `if __name__ == "__main__"` 진입점을 가진다. (`case_ranking` 제외) 실행 끝에 `plt.show()`가 **블로킹**으로 창을 띄운다(헤드리스/자동화 시 유의). import만으로는 안 뜸 — 실행 코드가 main 가드 안에 있어 import 스모크 테스트는 안전.
- **유나라 템트리 리포트(HTML, v2 — 2026-12-14)**: `python -m tools.yunara_state_table --verify`(점수식 검사, 10초)
  → `python -m tools.yunara_state_table`(24상황 전체 상태표, ≈2분 → `docs/reports/yunara_table.json`)
  → `python -m tools.build_explorer_report yunara`(템플릿 + 계산부 JS + gzip 데이터 → `docs/reports/yunara_report.html`, ≈3MB).
  빌드는 데이터의 소스 지문(`meta.source`)이 지금 `adc_sim` 코드와 다르면 "낡았다"며 멈춘다 — 시뮬을 고쳤으면 재생성부터.
  산출물은 git 제외이고, 배포는 Artifact 로 **기존 URL 에 publish**(새로 만들지 말 것).
  데이터는 `target_archetypes` 표를 그대로 읽으므로 시뮬과 리포트가 갈라지지 않는다.
  리포트가 score 를 브라우저에서 다시 계산하므로 **`pytest tests/test_yunara_table.py tests/test_explorer_core_js.py`
  로 파이썬 ↔ JS 일치를 확인**할 것(node 필요). 구성·지표는 `docs/reports/README.md`.
  가독성·레이아웃 수정은 **템플릿 파일**에서 한다(데이터가 안 섞여 diff 가 읽힌다).
- **실시간 원딜 코치(`coach/`)**: `python -m coach --live`(게임 중, Windows·macOS — mac 설치·권한은 `docs/coach/README.md` §2-1)
  / `python -m coach.vision.capture`(캡처 진단: 권한·Retina 배율·창 목록·game.cfg 위치) / `--replay <jsonl.gz> --speed 0 --no-llm --text-only`
  (녹화 재생). 의존성은 `requirements-coach.txt`. 테스트 `python -m pytest tests/coach -q`(게임·네트워크 없이 동작).
  사용 안내 `docs/coach/README.md`, 모듈 계약 정본 `docs/coach/DESIGN.md`, 조사 근거 `docs/coach/research.md`.
  macOS `--live` 는 게임 위 오버레이와 함께 `~/.lolcoach/LoLCoach.app` 으로 다시 뜬다(README §2-2). 음성 입력·오버레이는
  2026-12-14 구현, **다음 작업(실게임 확인·미니맵 실화면 보정·신속 대전)은 `docs/coach/NEXT.md` §9** 가 정본 인계 문서다.
  §실시간 코치 참조.
- 리포트 저장은 기본 **꺼져 있음**. `adc_sim/settings.py`의 `SIMULATION_SETTINGS['result_export_enabled'] = True`로 켜면 **루트 `reports/`** 에 UTC 타임스탬프로 `.csv`/`.json` 저장(`result_export_format`: `csv`/`json`/`both`). `graph_style`은 `step`/`linear`. (`PROJECT_ROOT`는 `parent.parent`로 repo 루트를 가리키므로 출력은 항상 루트 기준.)

## 아키텍처 (데이터 흐름)
```
adc_sim/                  ← 소스 패키지 (코어 모듈끼리는 서로 import 안 함)
  settings.py ─ 전역 설정(그래프 스타일, export 토글/경로; PROJECT_ROOT=repo 루트) + 케이스랭킹 출력설정 `CASE_RANKING_OUTPUT`(top_n/대상케이스/prune)
  items.py    ─ Item 베이스 + 동작 서브클래스(on_hit 등 효과 훅). 스탯/가격은 data/items_data.py 가 출처
  runes.py    ─ Rune 베이스 + 룬 서브클래스(효과 훅)
  champion.py ─ Target(더미), Champion 베이스(데미지 모델·스탯·이벤트 인터페이스) + 챔피언 서브클래스
  engine.py   ─ run_simulation(): 이벤트 루프 / calculate_mitigation(): 방저·관통 적용
  simulations/
    ashe.py · yunara.py · kaisa.py · corki.py · ezreal.py · cogmaw.py · vayne.py · jinx.py · azir.py · tristana.py ─ 빌드 탐색·랭킹·리포트·그래프 (챔피언별)
    power_compare.py ─ 각 챔피언 Top1을 모아 교차 비교 (simulations만 `adc_sim.*` import)
    sim_settings.py ─ 케이스랭킹 '모델' 설정 데이터(가중 프로파일/축/제약/풀 제외세트/컨트롤 오프닝). 순수 설정·헬퍼(코어 import 안 함)
    case_ranking.py ─ 케이스 기반 빌드 랭킹 엔진(집합 메모이즈 시뮬 + 14케이스 전수). 현재 Ashe 전용(레벨표/타깃은 ashe.py 재사용)
    ranking_core.py ─ 공통 랭킹 러너(rank_builds; Phase1 vayne 이관, cogmaw/jinx 예정)
    target_archetypes.py ─ 상대 타깃 아키타입(딜러/브루저/탱커) 코어·하프 스탯표. **현재 유나라만 사용, 확장 예정**
  data/
    items_data.py ─ 아이템 스탯/가격 데이터(숫자의 단일 출처)   ← 패치마다 가장 자주 바뀜
    items_registry.py ─ 키→인스턴스 통합 create_item_from_key(데이터 주입; 시뮬별 복제 제거)
    recipe_states.py ─ 조합 트리 부분 보유 상태 열거 + 하프 코어 예산창(receding-horizon 용)
    cdragon.py ─ Community Dragon에서 패치 데이터 받아오기(소스 연동만; 계수→sim 매핑은 추후)
tools/ ─ 리포트·데이터 생성 도구(`python -m tools.<모듈>`, repo 루트에서 실행)
  yunara_state_table.py ─ **유나라 리포트 v2 데이터**: 합법 상태 전부(상황당 7,496개)의 DPS·골드·생존성 +
      전이별 하프 값 → docs/reports/yunara_table.json(생성물, 14MB). 상황 = 패키지 2(B·E) × 타깃 3 × 적 수 4.
      `solve`·`baseline` 이 점수식의 **파이썬 정본**이고 `check` 블록에 검산값을 싣는다. `--verify` 로 원본 엔진과 대조.
  kaisa_explorer_data.py · tristana_explorer_data.py ─ 탐색기 노드 JSON(+챔피언 문구 `COPY`) — **기존 템플릿용,
      카이사·트리스타나가 쓴다**.
      (옛 유나라 도구 `yunara_explorer_data.py`·`yunara_report_data.py`·`yunara_curves.json` 은 v2 로 대체돼
      2026-12-14 `_to_delete/` 로 옮겼다.)
      **지표 3종 = mDPG · score · m생존**(생존성 = (물리 EHP + 마법 EHP + 체력)/3, 피흡은
      축별 (100+저항)/100 로 환산해 가산 — `simulations/ehp.py`, 사용자 확정 2026-09-28).
      순위는 리포트 정렬 스위치가 고른 지표 1차·0.5% 동률이면 다음 지표.
      **전개 = 세 지표 각 상위 3의 합집합 ∪ `PINNED_BY_SLOT`**(두 챔피언 공통: 1코어 c44, 3~5코어 runaan·terminus·ldr — 순위와
      무관하게 항상 전개, 사용자 지정 2026-09-28. 그 칸에 **합법일 때만** — 이미 보유·관통
      배타·완주 불가(카이사 2코어 스탯 하한)면 애초에 후보가 아니다. 카이사 풀엔 runaan 이
      없고 1코어 c44 는 하한에 걸려 실질 대상은 terminus·ldr 뿐). 불변식은
      `tests/test_explorer_pins.py` 가 배포 JSON 으로 검사한다. `--verify` 로 원본 greedy 와 대조.
      dpg/half_dpg 는 dps·gold 파생이라 JSON 에 없다(리포트가 계산).
      생존성 세 축 가중은 리포트의 **적 딜 구성 스위치**가 화면에서 곱한다(데이터 불변).
      실측 근거는 `tools/riot_damage_mix.py`(라이엇 매치 API, 로컬 실행 — 키 필요):
      A 받은 피해 전체(미니언·포탑 포함) / B 적 팀이 챔피언에 가한 피해 / C 죽을 때 맞은
      피해 세 관점을 같이 뽑는다. **셋 다 경감 후 수치라 내 방어템이 비중을 왜곡한다** —
      편향 없는 근거는 챔피언별 피해 타입 프로파일(2단계, 미착수).
      ⚠️ **탐색기 JSON 은 추적하지 않는다**(생성물 — 유나라 50MB / 노드 22,979). 로컬에서
      `python -m tools.<champ>_explorer_data docs/reports/<champ>_explorer.json` 으로 만든다
  build_explorer_report.py ─ 공용 템플릿+JSON → 배포용 HTML(`all|yunara|kaisa|tristana`, 산출물 git 제외).
      유나라 = v2(계산부 JS + gzip 데이터 임베드, 소스 지문 검사), 카이사·트리스타나 = 기존 템플릿
      (12MB 넘는 탐색기 데이터는 gzip+base64 로 싣고 템플릿 로더가 푼다 — Artifact 16MB 한도, README.md 참조)
docs/reports/ ─ 코어 결정 탐색기 리포트. **v2(유나라)**: explorer_v2.template.html(화면) +
  explorer_core.js(계산부 — DOM 없음, node 로 테스트) + <champ>_table.json.
  **기존(카이사·트리스타나)**: explorer.template.html + <champ>_explorer.json(+선택적 <champ>_curves.json).
  **편집 대상은 템플릿·계산부**, 챔피언 이름·문구는 데이터의 `copy` 블록에만 둔다(README.md 참조)
results/{ashe,yunara}/ ─ 결과 PNG(생성물, git 제외)    reports/ ─ export 리포트(생성물, git 제외)
coach/ ─ 실시간 원딜 코치(adc_sim 을 읽기 전용으로 재사용; adc_sim 쪽은 coach 를 import 하지 않음)
  data/ (DDragon/CDragon 정적 데이터 + 커밋된 정규화 스냅샷) · live/ (Live Client 상태·타이머·주문·규칙)
  reco/ (라이브 상태용 시뮬 어댑터 + 하위템 단위 추천) · threat/ (킬각) · vision/ (미니맵, [Experimental])
  agent/ (Claude 도구 루프·비용 장부) · io/ (음성·명령·핫키·마우스 PTT — Windows/macOS) · overlay/ (게임 위 오버레이, macOS)
  · app.py · config/*.yaml (설정·규칙·패치 타이밍·말투 별칭)
experiments/ ─ 비패키지 스크래치(옛 테스트)   Archive/ ─ 수동 보관용   docs/ ─ superpowers 스펙·플랜 문서
_to_delete/ ─ 교체돼 쓰이지 않는 코드 보관(어디서도 import 안 함; 지우기 전 근거를 남기는 용도)
```
**이벤트 루프(`engine.run_simulation`)**: 매 스텝에서 `next_attack` / `skill_dt`(다음 스킬) / `state_dt`(다음 상태 변화) 중 **최소 시간(dt)** 만큼 시간을 진행시키고, 그 시점에 도달한 이벤트만 처리한다. 동시 시각이면 **스킬을 평타보다 먼저** 처리. `eps`(1e-9) 넛지로 같은 시각 고착을 방지. 타깃 HP가 0 이하가 되면 종료, `dps = 누적피해 / 처치시간`.

**데미지 모델(`Champion.get_one_hit_damage`)** 의 적용 순서(특수 케이스 다수):
1. 룬 `on_attack` 발동 → 기대 평타 물리 = `total_ad*(crit_dmg_mod*crit + (1-crit))`. **치명타 확률은 `add_item`에서 100% 캡(초과분 무효)** — 이 모델엔 초과 치확→AD 환산 아이템이 없으므로.
2. 온힛 합산: 아이템 `on_hit` + 룬 `get_on_hit_damage` + 챔피언 `get_champion_onhit`. 적용 횟수 = `get_onhit_proc_count`(**구인수=2회**, max 합성) **+** `get_extra_onhit_applications`(가산). 주문검류 '온힛 1회 추가'는 가산이라 구인수와 겹쳐도 살아남음(**황혼과 새벽=+1** → 강화평타 온힛 2+1=3회). 미보유 빌드는 가산 0이라 기존 동작 불변.
3. 증폭 적용(아이템 `get_damage_modifier` + 룬). **서로 다른 소스는 곱연산 스택** — `mod_factor = ∏(1+mod_i)` (실 LoL 규칙, 사용자 확인 2026-07-20). 예: PtA 8% × CutDown 8% × LDR 15% = 1.3411. **C44는 별도 배수(평타 물리 기본딜만; 예외: 코그모 W 온힛 인게임 버그 [H-C44-KOGW-BUG-1] + 유나라 패시브(치명타 시 추가 마법) [H-C44-YUNPASSIVE-1] 사용자 확인 2026-08-02)**, **Shadowflame은 타깃 HP≤40%에서만**, **Rabadon은 AP ×1.30**.
4. `engine.calculate_mitigation`에서 방어력/마저 + 관통 적용: `eff = stat*(1-%pen) - flat_pen`(음수 클램프), `실피해 = raw * 100/(100+eff)`. 고정(true) 피해는 경감 없이 합산.

## 핵심 지표·개념
- **DPS** = 누적 피해 / 처치 시간. (엔진 `run_simulation(respawn_to_full_kills=K)`: 처치 시 오버킬을 다음 바에 이월하지 않고 풀피로 리필해 K개 체력바를 처치하는 지속딜 측정 — 시작 버스트(W/궁캔슬) 분산, 바 크기 유지로 몰왕검(현재체력%) 과대평가 방지. 피해 누적에는 처치타의 오버킬이 포함된다. **기본 K=2(리스폰 1회)가 프로젝트 표준**; `respawn_to_full_kills=1`로 단일 처치 복원.)
- **DPG** = `DPS / (gold/1000)` — 1000골드당 DPS, 즉 골드 효율.
- **rel_dpg_score**(주 랭킹 지표) = 각 코어 구간의 `row_DPG / control_DPG` 비율을 **`settings.RANKING_SCORING`에서 파생된 코어 가중**(기본 discounted γ=0.8 → [0.8, 0.64, 0.512, 0.4096]; "weighted" 모드 시 fixed_raw)으로 가중합 ×100. 즉 **컨트롤 빌드 대비 상대 골드효율**. 가중은 settings.RANKING_SCORING("weighted" 고정벡터 | "discounted" γ-할인, **기본 discounted γ=0.8**)에서 파생 — CORE_WEIGHTS_RAW 소비처는 자동 반영.
- **Control(기준) 빌드** = `kraken-pd-ie-ldr` 로 하드코딩. 탐색 경로 안에 반드시 존재해야 하며 없으면 `RuntimeError`. 후보 풀이나 키 이름을 바꿀 때 이 빌드가 빠지지 않게 할 것.
- **코어 티어 1~4** = 아이템 1/2/3/4개 시점의 파워 스파이크. 티어마다 타깃 스탯(`CORE_TARGET_STATS`)과 챔피언 레벨/스킬 레벨(`CORE_<CHAMP>_LEVELS`)이 고정. **유나라는 이 표를 `simulations/target_archetypes.py`(딜러/브루저/탱커)에서 파생**하고, 나머지 챔피언은 아직 각자 파일에 표 한 벌(1700/50/30 … 3000/150/95)을 복사해 들고 있다 — 확장 시 표를 새로 쓰지 말고 그 모듈을 쓸 것(챔피언별로 표가 갈라지면 power_compare 비교가 무의미해진다). (케이스 랭킹은 티어 1~5 사용 — `CORE_ASHE_LEVELS[5]`/`CORE_TARGET_STATS[5]`.)
- 같은 4개 아이템 "집합"은 순서 후보 중 **최고 점수 하나로 dedup**(`combo_best`).
- **`ashe.py` 보조 랭킹**: 메인 1~4(설정 파생 가중) 표와 **별도로** 1~3코어(설정 파생 가중 상위 3개) 랭킹을 같이 출력(`rel_dpg_score_3c`). 1~3 오프닝(앞 3아이템 집합)별 1행으로 dedup. 근거: 4코어는 실전상 보통 방어템이라 DPS-골드 랭킹에서 1~3코어가 더 현실적.

### 케이스 기반 랭킹 (`case_ranking.py` / `sim_settings.py`)
- **케이스 = 축들의 (조건부) 곱**: 방어 타이밍 {def@4, def@5, alldps} × (방어 타이밍이면) 방어템 {maw, ga, mercurial} × 치유감소 {nohc, hc} × zeal {zealfree, zealreq} = **28케이스**. 각 케이스 별도 랭킹. 축 추가 시 자동 확장(`build_ranking_cases`). 출력은 `settings.CASE_RANKING_OUTPUT['exclude']`(name 부분일치, 현재 alldps·mercurial)로 일부 끔 — 엔진/케이스 정의는 유지.
- **전수조사 풀**: `ITEMS`에서 `NON_DPS_KEYS`(방어/신발/도란/중복키)만 뺀 비-방어 전 아이템(현재 27종, ITEMS 파생 — 자동 확장). 슬롯 제약 `SLOT_RESTRICTED_ITEMS`(윤탈/마나무네=1~2코어만, statikk=1~3코어만). `hc`는 펜 슬롯을 `mortal`로 강제. `zealreq`는 오프닝(1~3코어)에 zeal 아이템(`ZEAL_ITEMS`={pd,runaan,rfc}; 윤탈·스태틱 제외) 1개+ 강제. 방어템은 케이스 슬롯(4/5)에 고정 삽입.
- **점수 = 1~5코어 가중 상대-DPG**: `WEIGHT_PROFILES`(callable(n)→가중치 또는 명시벡터, 기본 `early_heavy`)로 코어별 rel-DPG 가중합·정규화 ×100. 표에는 **DPG(랭킹 지표)와 DPS(절대 파워) 점수·vsCTRL 둘 다** 표시. 컨트롤 = `CONTROL_OPENING`(kraken-pd-ie) + 같은 케이스 구조(최적 연계). 오프닝마다 최적 연계 1빌드 평가, 같은 DPS 집합은 dedup.
- **스택 아이템**: 구매코어=약/다음코어=풀을 resolved-key 로 인코딩(윤탈 crit 10%→25%, 마나무네 100스택→무라마나). **DPS는 장착 '집합'에만 의존**하므로 (집합, 패키지) 단위 메모이즈 — 각 고유 셋 1회만 시뮬. 채점은 오프닝 prefix(1~3) 재사용으로 중복 제거.
- 모델 설정은 전부 `sim_settings.py` 데이터(하드코딩 가중치 없음), 출력 정책은 `settings.CASE_RANKING_OUTPUT`.

### 마나 자원 모델 (전 챔피언)
- **마나는 하드 바운드 소비 자원**(`champion` 베이스): 전투 시작 `current_mana=total_mana` 충전, 매 스텝 `mana_regen_per_sec=(base_mp5+성장+아이템mp5)/5` 재생, 스킬은 `can_afford`/`spend_mana` 게이트 — **비용>현재마나면 시전 불가**(off-CD라도 충전까지 대기; `get_time_to_next_skill_event`가 `_afford_in`으로 0-dt 스핀 방지). 평타는 무비용. (K개 처치 지속딜 동안 마나 지속·재생, init 1회.)
- 챔프별 `base_mana/mana_growth/base_mp5/mp5_growth/mana_cost{skill}`는 각 서브클래스(`champion.py`, DDragon 16.13.1 교차검증). 캐스트형(KaiSa/Corki/Ezreal/CogMaw/Jinx)=`mana_cost` 게이트, 버프형(Ashe/Yunara)=`activate_q` 게이트.

### Cog'Maw (`champion.py` CogMaw + `simulations/cogmaw.py`) [수치 4소스 교차검증·가설은 spec 참조]
- **W 바이오아케인**(쿨관리 버프 8s/17s/마나40): 활성 중 평타가 **대상 최대체력 `[3,3.75,4.5,5.25,6]%` + 0.00015·AP 마법 온힛**(`get_champion_onhit`→구인수 2배·증폭·Shadowflame 적용). **Q 패시브**=공속 상수, **Q 액티브**=마법넛지+방/마저 %셔레드(Corki E식), **E**=마법넛지, **R**=`(base+0.75추가AD+apMin·AP)×잃은체력배율`(≤40%HP ×2) + 마나램프(40→400)로 자연 스로틀. ad_growth=3.1(16.24, 옛 3.11).
- **전용 sim**: kaisa.py 미러(4코어 전수→`rel_dpg`(설정 파생 가중)). 컨트롤 `guinsoo-navori-terminus-wit`(실전 메타 빌드 — RelDPG를 '메타 대비'로 측정; 풀에 존재해야 함). 풀=온힛+AP(guinsoo/kraken/nashor/terminus/bot/rfc/pd/ie/yuntal/statikk/storm + 4코어 rabadon/shadowflame; **shadowflame은 1~4코어 전부**, **void 2~4코어**, **황혼과 새벽(`dawn`)·나보리(`navori`)·마법사의최후(`wit`)·**C44(`c44`)** 1~4코어 전부**; c44는 26.13 버프(확대: 500거리부터 최대 10% 증폭, `items.py` 반영) 편입). 후보 풀은 `COGMAW_CORE_CANDIDATES` 상수로 중앙화(top1·`__main__` 공유). 랭킹 표 뒤에 **패키지 A/B(도란검+광전사+핏빛길 vs 도란활+피흡신발+민첩함) RelDPG 비교표**(상위 10+컨트롤)를 룬별로 출력. 크리 레퍼런스 `[CTRL2]`=c44-pd-ldr-ie(표시 전용, baseline 아님)도 표·A/B 비교에 항상 표시. **룬 2종 평가**: `__main__`이 `_run_cogmaw_ranking`을 **치명적속도(LethalTempo)·집중공격(PressTheAttack)** 두 keystone으로 각각 호출(룬별 표 2개; `simulate_cogmaw_core_path(keystone_cls=...)`, 보조룬 CutDown 고정). **power_compare 연동 완료**: top1=룬무관 최강(`get_cogmaw_powercompare_builds` — LT·PtA top1 중 절대 weighted-DPG 우위), basic=메타빌드(치속). skill-level 튜닝은 미완(todo).
- **황혼과 새벽(`dawn`, 주문검)** [H-DAWN-1, 나무위키/LoL Wiki V26.09/CDragon id2510 교차검증]: 3100G·AP60/AS20%/AH20 + 체력300(16.24 갱신으로 `hp` 스탯에 보존 — 생존·EHP 지표 전용, DPS 무영향). 스킬 시전 후 다음 평타에 **(기본AD75%+AP10%) 마법 버스트**(`DuskAndDawn.on_hit`, 1회 소비) + **온힛 효과 1회 추가**(`get_extra_onhit_applications`=가산 → 코그모 W 최대체력%·나셔 온힛 시너지). 쿨2s는 시전시각 기준(EssenceReaver와 동일), 회복은 DPS 모델 무시. Q/E/R/W 시전 모두 `cast_spell`→`on_spell_cast`로 arm. 테스트 `tests/test_dusk_dawn.py`.
- **나보리(`navori`) / 마법사의최후(`wit`)** [H-NAVORI-1, LoL Wiki/CDragon 교차검증]: **navori** 2650G·AS40%/치확25%(이속4% 미모델) — 패시브 **평타마다 기본스킬 Q/W/E 남은 쿨 ×0.85**(궁 R 제외, 치명타 무관). `on_hit` 이 아니라 **엔진 평타훅 `champion.on_basic_attack(time)`**(base=no-op, `CogMaw`만 적용)에서 **평타당 1회** — 구인수 proc_count 에 안 곱해지도록. **wit** 2800G·AS50%/MR45(보존,DPS무영향)/인내20%(미모델) — 온힛 **45 마법**(`WitsEnd.on_hit`, 구인수×2·dawn 가산 적용). 테스트 `tests/test_navori_witend.py`.
- **순차 최적 빌드 탐색**(`simulations/cogmaw_sequential.py`, 파일럿): 매 코어 시점에서 다음
  아이템을 "미래 코어 파워의 γ-할인합(γ=0.8, 5코어 호라이즌)" 최대화로 선택하는 DP.
  룬(치속/집공)×패키지(A/B)×지표(DPS/DPG)별 궤적 + 분기점 대안 top3 + [CTRL]/[CTRL2] 동일
  척도 비교 출력. 기존 가중 랭킹과 병행(대체 아님). `-m adc_sim.simulations.cogmaw_sequential`
  로 실행(표만, 헤드리스 안전 — 전체 풀 실행은 수 분). spec: 2026-07-06 설계 문서.

### Vayne (`champion.py` Vayne + `simulations/vayne.py`) [수치 3소스 교차검증·가설은 spec §9]
- **물리 온힛/크리 하이퍼캐리**. 킷: 평타 + **W 은화살**(3번째 연속 타격마다 `max(floor, %최대체력)`
  **고정(true)피해**; %maxHP 4/5.5/7/8.5/10, floor 40~100 — 16.24) + **Q 구르기**(다음 평타 **총AD** 85~125%
  + 0.5 AP 추가 물리(AP 몫도 물리로 넣음 [Hypothesis])·평타리셋 — 16.24) + **R 결전**(고정 추가AD 35/50/65 + Q쿨감 30/40/50%, 지속 8/10/12s).
  base AD 60(**+2.35**, DDragon raw=0 은 데이터버그 → bin+Wiki 채택), AS 0.658(ratio **0.67**, 성장 **2.8** — 16.24), 체력 580(+98).
- **은화살 배치(핵심)** [H-VAYNE-W][H-VAYNE-W-GUI]: `get_one_hit_damage` 오버라이드에서 **proc 루프 바깥** `true_onhit`
  채널에 베인 전용 3타 카운터(`sb_stacks`)로 가산 — 스택은 **이번 평타의 총 온힛 적용 횟수만큼 소비**
  (베이스가 stash 한 `_last_onhit_applications`; 구인수 풀스택 후 3평마다 apps=2 → 팬텀히트가 스택 가속).
  버스트는 stack==3 도달 시점에 1회 발동해 **버스트 대미지가 구인수로 2배가 되진 않음**(가속만).
  풀스택 뒤 sb=0 시작 시 예시: 평(1) 평(2) 평(3버스트→1) 평(2) 평(3버스트) 평(1,2) 평(3버스트→1)...
  고정피해는 **대미지증가(PtA/CutDown/LDR거인학살자=`mod_factor`)로 증폭**하되 **경감(방/마저)은 우회** —
  베이스가 stash 한 `_last_damage_amp` 를 곱해 반영. (베이스 `Champion.get_one_hit_damage` 에
  `_last_damage_amp = mod_factor` 및 `_last_onhit_applications = total_applications` stash 2줄 추가 =
  유일한 베이스 변경, 값 저장뿐이라 기존 챔프 수치 불변. Corki/DHC true 증폭 일반화는 후속.)
  ⚠️ **BotRK×은화살 반작용**: CTRL(botrk-guinsoo-...) T2~T4 는 픽스 후 오히려 소폭(-1% 내외) DPS 하락 —
  총 버스트 수는 동일하나 팬텀히트로 버스트가 프론트로드 → 타깃 HP 조기 하락 → BotRK 6%현재HP 딜 손실.
  전 크리코어 빌드는 %현재HP 아이템이 없어 영향 無. 진단·회귀는 `tests/test_vayne_silverbolts_botrk_interaction.py` 참조.
  ⚠️ **2026-09-15 재측정**: 성장 곡선 정정(`growth.py`) 이후 "CutDown 제거 시 T3 델타 부호 반전"이
  재현되지 않는다(옛 +4.19% → 현 −0.48%, CutDown 있을 때 −0.49% 와 사실상 동일). 즉 "%증폭이 BotRK
  손실을 확대한다"는 옛 결론은 현행 엔진에서 근거를 잃었다. 원인 미규명 — 위 반작용 서술을 인용하기
  전에 재확인할 것. [Hypothesis]
  ⚠️ **2026-12-13 16.24 갱신 후 재측정**: 위 "재현되지 않는다"가 다시 뒤집혔다. CutDown 있음 T3 **+3.03%**,
  없음 **−0.47%** — 부호 반전이 되살아났지만 **2026-07-14 관측과 반대 방향**(이번엔 CutDown 이 있을 때 NEW>OLD).
  16.24 변경을 하나씩 켜 본 결과 **Q 총AD 계수 75~115%→85~125% 하나**가 반전을 만든다(Q AP 항·공속·W·도란활은 무관).
  CutDown 60% 체력 문턱 위/아래로 떨어지는 타격 배분이 바뀐 탓으로 추정 [Hypothesis]. 관계식은
  `tests/test_vayne_silverbolts_botrk_interaction.py` 에 반영(T2 NEW<OLD, T3·T4 NEW>OLD). "%증폭이 BotRK 손실을
  확대한다"는 여전히 근거 없음.
- **Q/R 엔진 모델**: Q 는 스킬 이벤트(무직접피해)로 `q_empowered` arm + `q_reset_pending` +
  마나30 게이트. **베인 DPS 기본 설정은 첫 Q에서만 벽 평캔 `ANIM_CANCEL_CLIP=0.33s`를 1회 적용한다.
  이후 Q 쿨 완료 시 직전 평타가 0.1초 이내면 즉시 Q, 아니면 다음 일반 평타 직후 Q를 사용하며,
  Q는 시전 시간 `Q_CAST_TIME=0.25s` 뒤 새 평타 타이머를 시작**(`q_first_wall_reset_only=True`, 사용자 확정 2026-07-28).
  저수준 호환 옵션 `q_wall_reset=False`는 기본 오픈 필드를 재현하며, 실 인게임에서
  Q 는 오픈 필드에서 평타 캔슬 불가, 벽 붙어 텀블 시에만 가능(사용자 확정 2026-07-20
  [H-VAYNE-Q-WALL-1]). `Vayne(..., q_wall_reset=True)` 로 벽 시나리오 재현(다음 평타 간격
  `ANIM_CANCEL_CLIP=0.33s` 상한 클리핑). **Q 시전 시간 `Q_CAST_TIME=0.25s`** [H-VAYNE-Q-CAST-1]:
  저수준 오픈 필드는 가산형(`cast_delay_pending`) 순수 손실, 벽 상황과 DPS 기본 설정에서는 소멸(미반영).
  **강화 평타 Q 추가딜은 크리·C44 둘 다 미반영**([H-VAYNE-Q-1],
  사용자 확인 2026-07-14) — 평타 본체 `p_base` 는 크리 기대값·C44 증폭 포함이지만 Q 추가딜은
  `(total_ad × ratio + 0.5 × AP) × _last_damage_amp` 로 별도 가산(16.24 AP 항 추가)(**대미지증가는 적용, 크리·C44 는 미적용 = 실 LoL 동작**).
  온힛은 미증폭(강화평타도 온힛 1회). R 은 t=0 매뉴얼 시전(마나80): `bonus_ad += R_BONUS_AD`,
  Q쿨 `×(1-R_Q_CDR)`, 지속 만료 시 원복(짧은 버스트라 상시).
- **전용 sim**: cogmaw.py 이중-키스톤(치속·집공) 미러. 온힛+크리 풀, 컨트롤 **`botrk-guinsoo-terminus-pd`**
  (탐색공간 필수·없으면 RuntimeError). 설정 파생 가중 RelDPG, ADC_PACKAGES A/B, K=2.
  `simulate_vayne_core_path(..., keystone_cls=LethalTempo|PressTheAttack)`, 보조룬 CutDown 고정
  (simulate 내부). `__main__` 이 두 룬 각각 랭킹 표 출력(그래프는 첫 룬 LT 기준 1장 — CogMaw 관례).
  **은화살 대미지증폭**: PtA 8%·CutDown 8%·CoupDeGrace 8% 는 `_last_damage_amp`(mod_factor)
  경유로 은화살 고정딜에 자동 적용(경감 우회, 증폭만). **power_compare 통합**: top1=룬 무관 최강
  (LT·PtA 절대 weighted-DPG 우위), basic=컨트롤 under 치속(실전 기준). 스킬 선마 Q→W→E, R=lvl 기반
  (코어 1~5: Q/W/E/R = 5/2/1/1, 5/3/1/2, 5/5/1/2, 5/5/3/2, 5/5/4/3).
  E(콘뎀)·패시브(이속) 미모델.

### Yunara 빌드 탐색 (`simulations/yunara.py`) — receding-horizon + 하프 코어 [2026-09-15 교체]
- **기본 모드 = 1~5코어 receding-horizon, 아이템 사이 구간(하프 코어)까지 채점.** 옛 4코어 전수
  랭킹의 표/그래프/리포트 출력과, 앵커 누적 점수식을 쓰던 비-하프 경로는 `_to_delete/`로 보냈다.
  랭킹 엔진(`rank_yunara_4core_paths`/`get_yunara_4core_top1_build`)만 power_compare·ashe 용으로 남음.
- **점수식(증분)**: `V(S) = max_x [ γ^(s/2)·m_half(S,x) + γ^((s+1)/2)·m_full(S,x) + … ]`,
  `m_half = (D(S+재료)−D(S)) / (재료비/1000)`, `m_full = (D(S+x)−D(S+재료)) / ((가격−재료비)/1000)`.
  **스텝마다 기준을 직전 상태로 갱신**한다(타 챔프 `_score_combo`의 앵커 누적과 다름 — 그쪽은
  첫 아이템 기여가 모든 항에 중복 계상된다). 하프 스텝 할인 √γ.
  **유나라 γ = 0.7** (사용자 확정 2026-12-14, `settings.RANKING_GAMMA_OVERRIDES = {"yunara": 0.7}` 가
  단일 출처 — 모듈에 숫자를 박으면 `tests/test_ranking_scoring.py` 가 잡는다). 나머지 챔피언은 0.8.
  근거: 순위 지표를 score 하나로 통합하면서 γ 가 "당장 ↔ 미래"를 정하는 1차 손잡이가 됐고,
  12상황 스윕에서 "N코어 시점 최강 조합 대비 평균 부족분"이 mDPG 1차 −6.8% / γ0.8 −4.1%(2코어 −12.4%) /
  γ0.7 −2.9% 였다. 이력: 0.7(2026-09-20~28) → 0.8(09-28, mDPG 1차 전환) → 0.7(12-14).
  ⚠️ 챔피언마다 시간 선호가 다르므로 power_compare 비교에서는 이 차이를 감안해 읽을 것.
  **실시간 코치도 같은 설정을 읽는다** — 유나라 γ 0.7, 순위 규칙 score 단일
  (`settings.RANKING_RULE_OVERRIDES = {"yunara": "score"}`, 코치의 `resolve_rank_by`: `reco.rank_by` 명시값 >
  이 표 > 기본 "mdpg"). 다른 챔피언은 코치에서 여전히 mDPG 1차·0.5% 동률이다.
- **하프 코어 규칙** [사용자 확정 2026-09-15]: 목표 아이템 x 의 **하위템만**, 조합 트리를 재귀로
  내려가 부분 보유 상태를 전수 열거(`data/recipe_states.py`). 예산창 `[ceil100(가격/2), +100]`,
  창이 비면 **하단만** 100씩 완화(상단은 절대 안 넘김 — 라바돈 1200, 공허 1250 처럼 크게 밑돌 수 있음).
  선택은 **스텝 마지널 DPG 최대**(점수에 들어가는 축과 동일). 레벨 8/10/12/14/16, 타깃은 인접 코어
  선형 보간. **5코어 하프는 기본 생략**(`HALF_INCLUDE_LAST_SLOT=False`, `half5` 인자로 켬) — 비용의
  57%를 먹는데 가중은 γ^9 ≈ 0.36, 실전에서도 5코어는 칸이 모자라 계획대로 못 산다.
  ⚠️ **알려진 왜곡**: 점수가 "비율의 합"이라 하프 위치가 절반에서 멀수록 값이 부푼다(U자, 최소점이
  절반 부근). 실측 밴드 42~54% 안에서는 0.5% 미만이라 그대로 두기로 했다(사용자 확정).
- **코어 풀**: `CORE_POOL` 17종을 1~5코어가 공유. 예외는 둘뿐 — 윤탈 1~2코어만(`YUNTAL_MIN_SLOT`/
  `YUNTAL_MAX_SLOT`), 1코어 제외 5종(rabadon/shadowflame/void/ldr/mortal). 슬롯별 손코딩 리스트
  (몰락 1~2코어 한정, 3코어 공속템 전면 제외 등)는 근거가 없어 폐기. pen 배타는 `pen_rule_ok` +
  하프의 **역병의 보석**(공허 하위)도 마관 슬롯 차지.
- **시나리오 축**: `ADC_PACKAGES_VIABLE` **5조합**(피흡 소스 ≥1 — 광전사+민첩함 금지. 2026-12-14 에
  **E = 도란활 + 광전사 + 핏빛길** 추가 — 리포트의 두 번째 시작 패키지. A 는 도란검 그대로) × 파편 2
  (`SHARD_SCENARIOS`: 공속10%+적응형AD5.4 / 적응형AD5.4×2) × 적 수 TC1/TC2/TC3 + **MIX 1:1:1**.
  MIX 는 `MixedSimCache(caches=...)`로 TC 런 캐시를 재사용해 추가 시뮬 비용 0.
  `late-yuntal` 인자 = 라인전 난항으로 1코어 윤탈 불가한 판.
  **핏빛길 피흡은 시뮬에 실제로 들어간다**(2026-12-14: `simulate_yunara_core_path`·`_half_tier` 의
  `rune_lifesteal`, `SimCache` 가 패키지의 `bloodline_lifesteal` 을 넘긴다). DPS 는 불변이고 회복량·생존성만
  바뀐다. 그 전에는 유나라 시뮬이 이 룬을 무시해 핏빛길 패키지의 생존성이 낮게 나왔다.
- **상대 타깃 아키타입** [사용자 확정 2026-09-16] — `simulations/target_archetypes.py`:
  **딜러 / 브루저(기본) / 탱커** 3종. 완성 코어와 하프 구간이 같은 표를 읽으므로
  `set_target_archetype(name)` 또는 CLI `target=<name>` 한 번으로 둘 다 바뀐다.
  · 딜러 = **원딜 8종 기본 스탯 평균**(체력 608.1+102.75 / 방어 25.0+4.39 / 마저 33.0+1.1,
    `growth.py` 곡선)을 **레벨 8/10/12/14/16** 에 대입 + 도란 체력 80(1~2코어만)
    → **1280/50/39 → 1995/89/49**(4~5코어 체력은 평균에서 −100). ⚠️ 딜러만 타깃 레벨이 한 칸 낮다(5코어에 18레벨을 못 찍는
    현 메타 반영, 사용자 확정) — 아키타입 간 절대 비교 시 이 차이를 감안할 것.
  · 브루저 1900/70/30 → 3350/185/70(**마저 코어당 +10**), 탱커 2100/85/45 → 4050/230/77(**마저 레벨당 +4 = 코어당 +8**).
  · 하프는 인접 코어 선형 보간(1코어 하프 = 코어1). 추가체력 = `max(0, HP−1600)` 규약 유지.
  · **옛 단일 표(1700/50/30 → 3000/150/95)는 유나라에서 폐기** — 타 챔피언은 아직 그 표를 쓴다.
    유나라 DPS 절대값이 바뀌므로 `tests/_baseline_dps.json` 을 재캡처했다.
- **루난 확산의 정체** [H-YUN-RUNAAN-RETURN-1, 사용자 확정 2026-09-16] — 오해하기 쉬운 지점:
  `target_count≥2` 에서 곱해지는 배수는 "서브 타겟에게 준 피해"가 아니다. **서브 타겟 피해는
  아예 집계하지 않는다**(이 시뮬은 메인 타겟 DPS 만 잰다). 가산되는 건 **유나라 Q 확산이
  루난 볼트에서 메인 타겟으로 되돌린 분량**뿐이다:
  · 기본딜 = 볼트 **60%**(`RUNAAN_BOLT_AD_RATIO` — 패치 26.20 너프 0.65→0.60, CDragon 16.24 `Items/3085`
    `BoltDamage` 로 확인 2026-12-14) × 확산 **30%** → 서브당 +18%, 치명타·패시브 적용.
    · 온힛 = 볼트 100% × 확산 **30%** → 서브당 +30%.
    (나무위키 덤프의 55% 는 08-11 버프 전 스냅샷 — 그걸로 상수를 0.55 로 내리지 말 것. 값은 CDragon bin 으로 확인.)
  · 상수는 `champion.py` 의 `YUNARA_Q_SPLASH_BASE_RETURN` / `_ONHIT_RETURN`.
  ⚠️ 두 계수 모두 0.30(사용자 확정). **"적 몇 명부터 루난이냐"의 경계선이 여기 달려 있다** —
  3코어 루난−도미닉이 온힛 0.3 에서 적2 **−0.4%** / 적3 **+46.2%**, 0.5 로 올리면 적2 +1.7% /
  적3 +64.6% 로 부호까지 바뀐다(볼트 0.65 시절 측정 — 0.60 에서 다시 재지는 않았다). 건드리기 전에 사용자 확인 필수.
  한타 총딜을 보고 싶으면 서브 타겟 원장을 따로 만들어야 하며, 그건 엔진 반환 규약 변경이다.
- **혼합 가중 변경** [사용자 확정 2026-09-16]: `TARGET_MIX_WEIGHTS` 가 적1:적2 = 0.5:0.5 에서
  **적1:적2:적3 = 1:1:1** 로 바뀌었다(한 판에 라인전·소규모 교전·한타를 다 겪는다는 해석).
  이 가중이 3코어 결론을 직접 지배한다 — 적3이 들어오면서 **3코어 추천이 도미닉 → 루난**으로
  바뀌었고, 도미닉이 3코어로 남는 건 적1 단독 시나리오뿐이다.
- **순위 기준 = score 하나** [사용자 확정 2026-12-14]. mDPG 1차·0.5% 동률 규칙(2026-09-21, 챌린저 피드백
  "5코어까지 계획대로 가는 판이 드물다")은 **유나라 리포트에서 폐기**했다 — 같은 뜻을 γ(계획이 다음 코어까지
  이어질 확률)로 표현하고, 독자가 리포트에서 γ 를 0.30~1.00 으로 직접 움직인다. score 차 1% 안쪽은 "동률권"으로만 표시.
  · **기준선** = N코어 시점에 살 수 있는 조합 중 DPS 최대(γ 무관, 골드 무시). 리포트는 추천·고른 경로를
    시점마다 이 기준선과 비교해 "손해 %"로 보여 준다. 빌드 순서의 실제 결정은 어느 시점의 손해를 받아들이느냐다.
  · 생존은 "그 아이템으로 늘어난 생존성" 표시만 — 순위·전개에 안 쓴다.
- **결론 템트리** [2026-12-14 — 패치 16.24 수치 · **루난 0.60** · score 단일 · **γ=0.7** · 1:1:1 혼합]
  (`docs/reports/yunara_table.json` 의 `check[...]["0.7"]["path"]`. 대괄호 = 1~5코어 시점의 기준선 대비 손해 %).

  **도란활 + 탐욕의 군화 + 민첩함 (B)**

  | | 적1 | 적2 | 적3 | 혼합 |
  |---|---|---|---|---|
  | 딜러 | 윤탈-무한-C44-도미닉-구인수 [−7/0/0/0/0] | 크라켄-윤탈-루난-무한-C44 [0/−12/0/0/−4] | 크라켄-루난-경계-무한-유령무희 [0/0/−5/−7/−11] | 크라켄-윤탈-루난-무한-도미닉 [0/−16/0/0/0] |
  | 브루저 | 윤탈-무한-도미닉-C44-구인수 [−14/0/0/0/0] | 크라켄-윤탈-도미닉-루난-무한 [0/−10/−5/0/0] | 크라켄-루난-경계-구인수-내셔 [0/0/−3/−3/−11] | 크라켄-윤탈-루난-도미닉-무한 [0/−10/−2/0/0] |
  | 탱커 | 윤탈-구인수-도미닉-무한-C44 [−16/0/−3/−1/−2] | 크라켄-윤탈-도미닉-루난-구인수 [0/−11/−2/0/−3] | 크라켄-루난-구인수-도미닉-유령무희 [0/0/0/−1/−5] | 크라켄-구인수-루난-도미닉-몰왕검 [0/−1/0/−2/−4] |

  등장 횟수(12상황): 도미닉 9 · 크라켄 9 · 루난 9 · 윤탈 8 · 무한 8 · 구인수 7 · C44 4 · 경계 2 · 유령무희 2 ·
  내셔 1 · 몰왕검 1 (폭풍갈퀴·스태틱·그림자불꽃·라바돈·징수의총·공허 0).

  **도란활 + 광전사 + 핏빛길 (E)**

  | | 적1 | 적2 | 적3 | 혼합 |
  |---|---|---|---|---|
  | 딜러 | 윤탈-무한-C44-도미닉-구인수 [−7/0/0/0/0] | 크라켄-윤탈-루난-무한-C44 [0/−13/0/0/−4] | 크라켄-루난-경계-무한-유령무희 [0/0/−4/−7/−11] | 크라켄-윤탈-루난-무한-도미닉 [0/−17/0/0/0] |
  | 브루저 | 윤탈-무한-도미닉-C44-구인수 [−13/−1/0/0/0] | 크라켄-윤탈-도미닉-루난-무한 [0/−10/−3/0/0] | 크라켄-루난-구인수-도미닉-몰왕검 [0/0/0/−4/−7] | 크라켄-윤탈-루난-도미닉-무한 [0/−9/−1/0/0] |
  | 탱커 | 윤탈-구인수-도미닉-무한-C44 [−16/0/−2/−1/0] | 크라켄-윤탈-도미닉-루난-무한 [0/−8/0/−1/0] | 크라켄-도미닉-루난-구인수-몰왕검 [0/−19/0/0/0] | 크라켄-도미닉-루난-구인수-몰왕검 [0/−5/0/−1/−4] |

  패키지를 바꿔도 12칸 중 8칸은 같은 경로다. 갈리는 곳은 브루저 적3과 탱커 적2·적3·혼합.
  **읽는 법**: 윤탈을 산 직후 칸의 손해(−7~−17%)는 "구매 코어 치확 0%" 가정에서 나온다 — 그 손해를 내고
  뒤 시점의 최강 조합에 닿는 경로들이다. 적3 은 윤탈 없이 `크라켄-루난` 으로 2코어 최강을 찍고 5코어에서 잃는다.
  **γ 에 민감하다**: 0.3 으로 내리면 12상황 중 9곳에서 윤탈이 빠지고 `크라켄-루난-…` 이 주가 되며, 0.9 로 올리면
  전 상황에 윤탈이 들어오고 12상황 중 9곳이 1코어 윤탈·무한으로 시작한다(탐색 스윕, 패키지 B). 2코어 윤탈의 경계는 γ≈0.55.
  이력: 2026-12-13 표(루난 0.65 · mDPG 1차)는 12상황 전부 윤탈·무한 0회였다. mDPG 1차 규칙을 루난 0.60 으로 다시 돌려도
  윤탈 0회이고 5코어 시점에 기준선 대비 평균 −14.8%(최악 −28%)다.
  그 표의 "16.24 로 8칸이 바뀐 원인 분석"(Q 온힛 AP 0.1→0.2, 공속 성장 2.75→2.0)은 옛 규칙 기준이라 지금 표에는 그대로 옮기지 말 것.
- **AP 풀**: score 단일·γ0.7(2026-12-14)에서는 **내셔 1회(브루저 적3의 5코어, 패키지 B)** 가 전부다 — 그림자불꽃·라바돈·공허는 0회.
  (mDPG 1차 시절에는 내셔 5·그림자불꽃 3·라바돈 1회가 중반 칸에도 나왔다 — 자기 칸 효율만 보면 AP 가 올라온다.)
  ※ 퍼센트 차를 적을 때는 **분자 기준을 함께 적을 것** — 2026-09-16 교차검증에서
    C44 기준과 루난 기준을 섞어 적은 사례가 실제로 걸렸다(같은 비교인데 −32.5% / +48.0%).
  1코어 DPG(브루저): 라바돈 50.3 vs 구인수 74.3(16.24 이전 47.7 vs 76.9; 딜러 50.9/71.0, 탱커 46.3/66.5).
  예전 문서의 "50.6 vs 80.3"은 옛 코드로도 재현되지 않는다(이전 타깃 표 시절 수치로 보인다).
  유나라의 평타당 AP 채널이 Q 온힛 AP 계수 하나뿐이라 구조적으로 나오는 결과다. 16.24 값(0.2 AP)은 CDragon bin
  (`Calc_Passive_Damage`)에서 읽었다.
- **신뢰도 주의**: 1코어 선택은 2위와 score 차 **중앙 0.69%(최소 0.20%)** 라 가정 변화에 쉽게 뒤집힌다 — 리포트가
  "동률권"(1% 이내)으로 표시하는 이유다. 4코어는 중앙 8.1%(최소 1.6%)로 더 견고하다(패키지 B · γ0.7 · 12상황,
  `yunara_table.json`. 패키지 E 는 0.90% / 7.2%). 윤탈 스택 가정(구매 코어 0%/12% → 다음 코어 25%)이 1~2코어 결론을
  직접 지배한다(사용자 확정: 타당).

### Kai'Sa (`champion.py` KaiSa + `simulations/kaisa.py`)
- **타깃 = 아키타입 모듈**(사용자 확정 2026-09-21). 옛 고정표(1700/50/30 … 3000/150/95)를 버리고
  `target_archetypes` 의 딜러/브루저/탱커를 쓴다. `set_target_archetype(name)` 이 완성 코어와
  하프 구간(`_kaisa_half_tier_target`)을 함께 바꾼다 — 유나라와 같은 규약.
  ⚠️ 이 교체로 **KaiSa 절대 DPS 가 ±3~7% 이동**했고 `tests/_baseline_dps.json` 을 재캡처했다.
  옛 수치를 인용한 문서·주석이 있으면 그쪽이 낡은 것이다.
- **탐색기**(`tools/kaisa_explorer_data.py`): 기존 하프 코어 RH(`solve_greedy_half_kaisa` ·
  `_score_combo_half` · `kaisa_sim_half`) 점수식 그대로, 순열 전수 대신 집합 단위 DP.
  `--verify` 로 원본과 1코어 후보 score 가 Δ0 인지 확인한다. 유나라와 다른 점:
  **5코어 하프도 잰다** · **적 수 축 없음**(단일 대상 시뮬, 시나리오 `solo` 하나) ·
  슬롯별 후보 풀이 좁고 **앞 두 아이템 합계 AD 75·공속 65% 하한**이 추가로 걸린다 ·
  윤탈 키는 `yuntal`(유나라는 `yuntal25`) · γ 는 프로젝트 기본 0.8.
- **막다른 길 제외 규칙**: 2코어 스탯 하한 탓에 1코어 내셔·C44 는 다음 칸 후보가 0 이 된다.
  원본 `_enumerate_future_combos` 도 그런 경로를 안 만들므로 탐색기도 후보에서 뺀다
  (`_next_exists`). 안 빼면 score 가 미래 항 없이 잘려 순위가 왜곡된다.
- **결론**(2026-12-13 재스윕, 패치 16.24 · mDPG 1차 · 패키지 A(도란검+광전사+핏빛길) · 치속+체력차극복 · 파편 AS10%+AD5.4):
  딜러 `무한-유령무희-크라켄-도미닉-구인수` / 브루저 `구인수-윤탈-도미닉-크라켄-무한` /
  탱커 `구인수-윤탈-내셔-그림자불꽃-라바돈` — **16.24 에서 세 경로 모두 그대로다.**
  (딜러 4·5코어는 예전 문서에 `…구인수-도미닉`으로 적혀 있었으나 옛 코드·옛 데이터 모두 `…도미닉-구인수`였다.
  4코어 도미닉 mDPG 163.0 vs 구인수 163.8 이 0.5% 동률이라 score 로 도미닉이 앞선다 — 문서 오기였다.)
  **유나라와 달리 윤탈이 2코어로 살아남는다**(온힛·진화 스케일이라 구인수-윤탈 연계가 그 칸에서 바로 값을 낸다).
  딜러 1코어는 무한이 mDPG 92.9 로 1위지만 score 는 786 으로 윤탈 980·구인수 922 에 밀린다
  (16.24 이전 92.8 / 775 vs 1079·1071 — Q 미사일 너프로 윤탈·구인수 score 가 100~150 내려간 것으로 보인다 [Hypothesis]).

### Tristana (`champion.py` Tristana + `simulations/tristana.py` + `tools/tristana_explorer_data.py`) [2026-11-19 신규]
- **수치 3소스 교차검증**(패치 26.23): CDragon latest `tristana.bin` · LoL Wiki(V26.21) · DDragon 16.23.1.
  AD 60(**+3.4** — DDragon 0 은 데이터 버그, bin `damagePerLevel` 채택), AS 0.656 / ratio 0.694 / +1.5%,
  사거리 550, 마나 300(+32) / mp5 7.2(+0.45). Q 마나는 bin `manaValues` 15~35(`mana` 필드 30~50 은 구값).
  Meraki 는 26.01 이전 값이라 기각. 16.24 재확인(2026-12-14, main 병합 때): 기본 스탯(DDragon 16.24.1)과
  Q 공속·쿨·E 기본피해·계수·쿨·마나(CDragon 16.24 bin)가 위 값 그대로다.
- **킷 모델**(사용자 확정 2026-11-19): **Q 속사** 쿨마다(7초 추가 공속 40~120%, 시전 0) · **E 폭발 화약** 쿨마다 —
  평타 **온힛 적용 횟수**만큼 스택(구인수 팬텀히트=2, [H-TRIST-E-STACK]), 4스택 즉시 폭발/아니면 4초 뒤.
  피해 = (60~160 + 80%추가AD + 50%AP) × (1+25%×스택) × (1 + 0.4×치확×(치피배수−1)) — bin `ActiveDamage` 식,
  물리, **대미지증폭 적용 · 크리/C44 미적용**. E 시전 = 평타 윈드업(0.14801/공속)을 **가산형** 지연 [H-TRIST-E-CAST].
  **W·R 미사용**, E 패시브(처치 폭발)·사거리 패시브 미모델. 나보리 쿨감은 `on_basic_attack`(Q·E).
  스킬 오더 E>Q>W(E5@9, Q5@13) [H-TRIST-SKILL].
- **시뮬**: 유나라/카이사 규약 — 아키타입 타깃, 하프 코어 RH(5코어 하프 생략), γ 0.8, **단일 대상만**.
  시작 패키지 = `ADC_PACKAGES_VIABLE` 4종(op.gg 실전 1위 도란활+광전사+민첩함은 피흡 0 규칙으로 제외 — 사용자 확정).
  풀 = AD 15종(AP 제외, 나보리·징수 추가). 메타 빌드 `CONTROL_PATHS` = 윤탈/크라켄-나보리-무한-도미닉.
  나보리 조합식(단검+열정의 검+단검, CDragon id6675)을 items_data 에 추가했다(하프 코어용).
- **탐색기**: 시나리오 축 = 패키지 A~D. 메타 경로 2종은 `FORCED_PATHS` 로 항상 끝까지 전개(`tests/test_explorer_pins.py`).
  ⚠️ 전투가 수 초라 Q 는 사실상 상시, E 는 한두 번 — 나보리 쿨감 가치가 덜 잡힌다. 징수 처형 미모델. power_compare 미연동
  (타 챔피언은 옛 고정 타깃표라 섞으면 비교가 무의미).
  리포트 배포 URL: https://claude.ai/artifact/LCc5PCP74nEsZpy2hQSZAJ — 갱신은 이 URL 에 publish(새로 만들지 말 것).

### Jinx (`champion.py` Jinx + `simulations/jinx.py`) [수치 3소스 교차검증 patch16.13·가설 태그]
- **미니건 크리 평타 캐리 + W 넛지**. Q 스위쳐루=미니건(평타 최대 3스택 +130% 공속, 2.5s 감쇠)/로켓 토글 —
  **단일 더미선 로켓 전략적 열세(미니건 스택 상실 + 20마나/발)라 미니건 고정**. base AD 59(**+3.0** — 16.24, 옛 3.25),
  AS 0.625(ratio 0.625, +1%/lvl — V26.01 너프). 마나 260(+50)/mp5 6.7(+1.0). 공속캡은 엔진 3.0(의도된 값 — 건드리지 말 것).
- **W(Zap!) 엔진 스킬 넛지**(Ezreal 미러): 마나[45~65]+쿨[8~4] 게이트, **base[10~210] + 140% *총*AD 순수 물리**(16.24 bin `ADRatio` = 총 AD로 판독 [Hypothesis]; 옛 모델은 추가 AD)
  (크리·평타온힛 미적용 = `get_on_skill_hit_damage` 미오버라이드; manamune류 스킬훅만 base가 처리). `_cast_w`. 테스트 `tests/test_jinx.py`.
- **Get Excited! 패시브 미모델(OFF, 사용자 합의)** — 처치 조건이라 더미 시뮬엔 안 뜸 + 타 챔프 조건부 스틸과 일관.
  → **Jinx 저평가**(리셋/AoE/궁 강점이 모델 밖; Vayne 사거리 캐비엇의 거울상). E·R 미모델.
- **전용 sim**: vayne.py 미러. Ashe 크리풀(`_build_ashe_4core_all_paths`)·컨트롤 `kraken-pd-ie-ldr` 재사용,
  스킬 선마 로컬 계산(Q선마). power_compare 7번째 챔프 연동(best=RelDPG top1, meta=컨트롤). Top1=`윤탈-C44-LDR-무한`(Ashe와 동일 크리코어).

### Azir (`champion.py` Azir + `simulations/azir.py`) [수치 3소스 일치(나무위키 2026-08-27·LoL Wiki V26.16·CDragon bin)·가설은 spec 2026-08-27 §9]
- **모래 병사(W) 평타 대체형 AP 지속딜러**. `get_one_hit_damage` **완전 오버라이드**: `phys_base=0`,
  `magic_base = W(50~110 + lv≥10 부터 +8/lv(0~72) + 0.35~0.65AP) × (1+0.25(n−1))`(병사 n, bin `SubsequentDamageMod`),
  **아이템 온힛(내셔·리치베인) ×0.67, 치속 풀스택 온힛 ×0.67, 집중공격 3타 폭발 ×1.0**(bin `OnHitMultiplier`, 16.24 에서 0.5→0.67 — 사용자 확인 2026-12-13; 구인수 팬텀히트·황혼 가산도 같은 배율, `RUNE_ONHIT_FACTOR`의 치속 = `W_ONHIT_MULT`). **온힛·스킬효과(루덴/리안드리)는 병사 수와 무관하게 공격당 1회** — 병사 배율은 W 기본 피해에만.
  치명타 없음. base AD 56(+3.5, DDragon raw=0 은 데이터버그), AS 0.625(**ratio 0.694**, +5%/lvl), 마나 320(+50 — 16.24)/mp5 8(+0.8). 사거리 550(16.24, 병사 모델이라 DPS 무관).
- **병사 이벤트 모델**(사용자 확정): W 2충전·재충전 12→6s(**스킬가속 적용** [H-AZIR-1])·수명 10s 를 상태이벤트로 추적.
  W(0) → E(0.25, 항상 챔피언 충돌 가정 → 충전 +1 [H-AZIR-3]) → R(0.55) → Q(1.05) **시전 락아웃 순차**(동시 시전 금지), 이후 쿨마다; 충전 생기는 대로 W(병사 최대 유지). 마나 하드 바운드.
  시전 시간 Q/W 0.25s, R 0.5s, E 돌진 0.3s = 전부 **흡수형** `cast_lockout_until`. `fixed_soldiers=n` 으로 상수 병사(검증용).
- **스킬 효과 훅**: 병사 타격·Q·E·R·벨트마다 `_apply_spell_effects` → 아이템 `on_spell_effect`(루덴 즉시피해, 리안드리/어둠불꽃/악의 DoT `apply_dot`,
  핏빛저주 마저 −7.5%×4 [H-AZIR-5], 지평선 +10% 6s [H-AZIR-6: Q/E/R 만 발동, 병사 제외]). DoT 는 0.5s 틱 스킬 이벤트로 방출(엔진 무수정).
  **스킬·DoT 에도 대미지증폭(PtA/CutDown/고난/균열)과 그림자불꽃 ≤40% +20% 적용** [H-AZIR-8] — 코그모 스킬(SF 미적용)과 규약 차이 있음.
- **미드 퀘스트** [H-AZIR-4]: 코어 1 = 2티어 신발·퀘스트 미완, **코어 ≥2 = 3티어 신발 무료 승급(`TIER3_BOOTS`) + 총AP ×1.08 + 추가AD ×1.08**(`quest_complete`).
  `Azir.total_ap = (bonus_ap + Σ item.get_bonus_ap) × 라바돈1.3 × 퀘스트1.08 × Π get_ap_multiplier(어둠불꽃 1.04)`.
- **전용 sim**: cogmaw.py 미러. 시작 **도란의 반지 + 마법사의 신발 고정**(ADC A/B 미사용, `AZIR_PACKAGES` 단일). 룬 PtA·LT(보조 CutDown).
  **컨트롤 `nashor-shadowflame-rabadon-void`**(26.17 메타; 풀 필수). 후보: 딜 아이템 전 슬롯, 유틸(zhonya/banshee/rylai/belt/cosmic)은 3코어부터.
  `archangel` 은 구매 코어=대천사, 다음 코어부터 세라핀(마나무네 규약; `SimCache` 키에 마지막코어 여부 포함). 레벨 9/11/13/15/17, W>Q>E 선마.
  power_compare 8번째 챔프(best=PtA·LT 절대 weighted-DPG 우위, meta=컨트롤 under PtA). 테스트 `tests/test_azir.py`.
- **신규 AP 아이템**(items_data, CDragon latest × 나무위키 7/30 교차): liandry/lichbane/cryptbloom(**마관 배타 void 와 공존불가**)/bloodletter/stormsurge/
  ludens/blackfire/malignance/archangel·seraph/rylai/belt/banshee/horizon/cosmic/riftmaker + doranring(`mana_regen` STAT_KEY 신설)/sorcerer/spellslinger/
  ionian/crimson/gunmetal/swift/swiftmarch. 선택적 훅(`on_spell_effect`/`apply_dot`/`get_bonus_ap`/`get_ap_multiplier`/`get_bonus_as`/`try_stormraider`/`active_damage`)은
  **Azir 만 호출** — 타 챔피언이 끼면 스탯만. 미반영 목록은 `docs/unmodeled.md` §2.

### 실시간 코치 (`coach/`) [2026-12-13 신설]
- **경계(사용자 합의)**: 화면에 보이는 정보 + 공식 Live Client Data API 만. 메모리 읽기·입력 자동화 금지.
  Riot 서드파티 정책상 제재 위험은 사용자가 감수.
- **플랫폼**: Windows·macOS(사용자 실사용 환경은 맥북). 플랫폼별 부분은 `io/speech.py`(Windows pyttsx3 / mac `say`,
  `voice.tts_engine: auto`), `io/input.py`(Windows `keyboard` / mac `pynput`, 기본 핫키 `voice.hotkey: auto` = Windows
  ctrl+alt+space, mac ctrl+shift+space — mac 은 ⌃Space·⌃⌥Space 가 한/영 전환), `vision/capture.py`(Windows dxcam/mss /
  mac Quartz+mss). 캡처 좌표·ROI 는 **캡처 프레임 픽셀**(Retina 배율 반영) 규약. mac 창 이름·game.cfg 경로·권한 동작은
  [Hypothesis](실기 미확인). 테스트 `tests/coach/test_platform_mac.py`(가짜 모듈로 Linux 에서 동작).
- **adc_sim 은 읽기 전용**. `coach/reco/adapter.py` 가 챔피언 서브클래스·아이템·`Target` 을 직접 만들어
  `engine.run_simulation(K=2)` 를 부른다(챔피언 sim 의 `simulate_*_core_path` 는 레벨·타깃·룬이 고정이라 못 씀).
  어댑터는 `simulate_yunara_core_path`/`simulate_kaisa_core_path` 와 비트 단위로 같은 DPS 를 낸다(골든 테스트).
- **추천 점수**는 `receding.score_combo` 를 라이브 상태에 앵커한 것(γ 하나로 즉시↔미래, 1차 mDPG·0.5% 동률 score).
  "지금 살 것"은 골드 안에서 ΔDPS 최대, 지불액은 **현재 패치 상점가**(mDPG 분모는 adc_sim 가격).
- **정적 데이터 함정**: DDragon 16.24.1 은 전 챔피언 `attackdamageperlevel=0`(데이터 버그) → 스냅샷은 CDragon
  챔피언 레코드 사용. 아이템 스탯도 DDragon `stats` 에 치명타 피해·관통 등이 없어 설명문 `<stats>` 블록에서 파싱.
- **adc_sim 은 16.24 수치로 갱신됨**(사용자 승인 2026-12-13, 커밋 f5355c5): 시뮬 결과에 영향 있는 챔피언 스탯·스킬 계수·
  마나·아이템만. `items_data.PATCH = "26.24"` 표기로 coach 가 패치 불일치를 경고한다. **패치를 올릴 때 PATCH 도 같이 올릴 것.**
  남은 차이(현재 시뮬 무영향): 하위템 카탈로그(티아맷·억겁의 카탈리스트·도란의 투구·룬 나침반), 판금 장화 방어력 —
  `python -m coach.data.item_map` 으로 확인. 근거 표 `docs/coach/patch_diff*.md`.
- 새 패치: `python -m coach.data.fetch --build-snapshot` → `python -m coach.threat.build_spell_table` →
  `coach/config/timings.yaml` 점검.
- **음성 입력 + 게임 위 오버레이 + 채팅 읽기**(2026-12-14, macOS 전용 — 다른 OS·의존성 없음이면 그 기능만 꺼짐).
  스펙 `docs/superpowers/specs/2026-12-14-coach-voice-overlay-design.md`, 계획 `docs/superpowers/plans/2026-12-14-coach-voice-overlay.md`,
  계약 정본 DESIGN §9, 사용법 README §2-2. 실게임 확인 전([Hypothesis] 다수 — NEXT §9-1).
  · 모듈: `overlay/`(`state.py` 상태 JSON · `web/` 화면 전부 · `host.py` NSPanel+WKWebView · `layout.py` · `icons.py` · `bundle.py` ·
    `preview.py`), `io/ptt_mouse.py`(옆 버튼 듣기 전용 탭), `io/voice_text.py` + `config/aliases.yaml`("케틀 노플" 말투),
    `vision/chat_ocr.py`(채팅 OCR), `agent/usage_ledger.py`(실행 간 비용 장부, 상한 `agent.max_usd_total`).
  · 오버레이 모드: **메인 스레드 = AppKit 런루프, 기존 `run()` = 워커 스레드**(`run_with_overlay`). 오버레이가 꺼지면 예전 그대로.
  · ⚠️ **게임 모드 함정**: 롤이 맨 앞이면 macOS 게임 모드가 터미널에서 띄운 python(`anon<…>`)을 백그라운드로 보고 타이머 8~14Hz·
    WKWebView 2.5fps 로 떨어뜨린다. LSUIElement 앱 묶음을 `open` 으로 띄우면 `app<…>` 로 분류돼 60fps → `--live` 는
    `~/.lolcoach/LoLCoach.app` 으로 자기 자신을 다시 띄운다. **권한(마이크·입력 모니터링·화면 기록)은 터미널이 아니라 LoLCoach 에** 붙는다.
  · 창 사실: 롤 레벨 = 전체 화면 `CGShieldingWindowLevel()` / 테두리 없음 1000 → 오버레이 **`CGShieldingWindowLevel()+1` 을
    맨 마지막에**(`setFloatingPanel_` 이 3 으로 덮음) + `CanJoinAllSpaces|FullScreenAuxiliary|Stationary|IgnoresCycle` 이면 **전체 화면에서도**
    보인다. 클릭 받는 패널 = `NSPanel`(Borderless|NonactivatingPanel) + key/main 불가 + `acceptsFirstMouse_` → 포커스 안 뺏음.
  · 진단 도구: `python -m coach.overlay.preview`(게임 없이 두 패널), `python -m coach.vision.chat_ocr --region L T W H`(채팅 영역 읽기,
    출력에 다른 플레이어 이름 — 저장소·이슈에 붙이지 말 것), `python -m coach.io.stt_bench`(받아쓰기 측정).
  · STT 측정(2026-12-14, M4 Max, 게임 없이, 합성 음성): medium int8 + `mps` + 그 판 챔피언 힌트 = 0.40초/문장 명령 10/10,
    CPU medium 2.68초, CPU small 0.85초(7/10), 힌트 없으면 1~3/10 → 기본 `voice.stt_model: medium`·`voice.stt_device: mps`
    (실패 시 CPU 대체, 비 macOS 는 직접 정하지 않았으면 small). macOS 는 시작 때 마이크를 한 번 열고(`probe_microphone`),
    `--live` 면 화면 기록 권한이 없을 때 한 번 요청한다(`request_mac_screen_recording`) — 둘 다 게임 중에만 쓰여서 대화상자가 게임
    위에 뜨지 않게 하려는 것.

## 패치마다 갱신 (이 프로젝트의 일상)
새 패치가 나오면 보통 아래를 손본 뒤 시뮬을 다시 돌려 랭킹을 갱신한다. **변경 전 `AGENTS.md`의 승인 절차를 따른다.**
1. **아이템 스탯/가격 변경** → `adc_sim/data/items_data.py`의 `ITEMS[key]`(`stats`/`cost`). 숫자의 단일 출처.
2. **신규 아이템** → `adc_sim/data/items_data.py`의 `ITEMS`에 키 추가(name/cost/stats/behavior). 특수 메커니즘이 있을 때만 `adc_sim/items.py`에 동작 클래스를 추가해 `behavior`로 지정. 생성은 **통합 `create_item_from_key`**(`adc_sim/data/items_registry.py`) 하나가 처리 — 시뮬별 복제 없음(윤탈 crit 은 런타임 파라미터 `yuntal_crit`).
   - 새 키를 **탐색 후보 풀**에 넣어야 실제 랭킹에 등장한다. **유나라는 자체 풀 `_build_yunara_4core_all_paths`(yunara.py, AP 아이템 포함)**, 애쉬는 `ashe.py`의 `_build_ashe_4core_all_paths`, kaisa/corki는 대응 풀. **pen 배타(챔피언 무관 필수)**: 방관 `{ldr, mortal, terminus}` 한 빌드 1개 + 마관 `{void, terminus}` 한 빌드 1개(terminus는 양쪽 겸비 → 공허와도 공존 불가). 구현은 items_data.pen_rule_ok(방관≤1 AND 마관≤1) 중앙화 — 시뮬별 로컬 상수 금지.
   - **%마법관통** 스탯은 `magic_pen_percent`(STAT_KEYS 포함, `add_item`에서 곱연산). 예: 공허의 지팡이(`void`, AP95/마관40%).
3. **챔피언 기본 스탯/스킬 계수 변경** → `adc_sim/champion.py`의 해당 서브클래스. 코어별 레벨표(`CORE_*_LEVELS`)·타깃 스탯(`CORE_TARGET_STATS`)도 패치 메타에 맞게 점검.
4. **룬 변경** → `adc_sim/runes.py`.
5. 갱신 후 시뮬 재실행 → 그래프/리포트 확인. 리포트를 남기려면 export 토글을 켠다.
- 📥 패치 수치 출처는 **Community Dragon** — `python -m adc_sim.data.cdragon`로 연결 점검(전 챔피언+유나라 커버), `snapshot()`으로 raw JSON 덤프. **지금은 소스 연동까지만**(수동 대조용, items/champion 자동 반영 안 함). CDragon 클라 데이터의 스킬 계수는 불완전(궁 0 등)하니 정밀 base 스탯은 DDragon으로 교차검증.

## 시뮬레이션 함정·규칙 (수정 시 주의)
- **반환 튜플 모양을 정확히 맞출 것**: 아이템 `on_hit` → `(phys, magic, true_base, true_onhit)` 4-튜플 / 챔피언·룬 온힛 → `(phys, magic)` 2-튜플 / 스킬 `on_skill_hit` → `(phys, magic, true)` 3-튜플 / `get_one_hit_damage` → `(phys_base, magic_base, phys_onhit, magic_onhit, true_base, true_onhit)` 6-튜플.
- **아이템 스탯의 단일 출처는 `adc_sim/data/items_data.py`**. items.py 동작 클래스에 남은 레거시 스탯 리터럴은 런타임에 데이터가 덮어쓴다(2b에서 제거 예정) — 스탯 수정은 반드시 items_data.py 에서.
- **윤탈 치명타 가정**: 구매 코어/다음 코어 여부에 따라 0%/12%/5%/25%로 분기(`simulate_*_core_path` 내부). 가정이지 실측이 아님.
- **유나라 시뮬 코드는 `adc_sim/simulations/yunara.py`에 자체 보관**(타깃 스탯/레벨표/`simulate_yunara_*` 모두). 애쉬 파일에 두지 말 것. 공유 인프라(`_build_ashe_4core_all_paths`/`build_ashe_like_core_report_meta`)만 ashe.py에서 import. 레벨표(`CORE_YUNARA_LEVELS`)는 Ashe 참조 없이 독립.
- **유나라 로테이션**(`adc_sim/champion.py` Yunara): 첫 평타(궁 전이라 Q 비활성) → 직후 궁=초월(Q 활성) → 둘째 평타 이후 평타 지속 + W는 쿨마다. 평타 윈드업은 모델 없음(첫 평타 t=0 즉시). **유나라 스킬은 전부 평타캔슬 불가 → 0.33 클립 없음**(시전 시간만 가산형으로 반영, 아래 시전 시간 항목 참조). (구 가정 `activate_q(0.0)` 강제활성, 및 궁/Q/W 후 0.33 클립은 폐기)
- **Q 평캔/재적립 규칙(Ashe·Yunara 공통)**: Q 만료 후 평타로 **전용 스택**을 재적립해야 재사용(Ashe `q_stacks`≥4, Yunara `q_stacks`≥8=4평타; 활성 시 0 리셋). Ashe Q는 전역 `hit_count`가 아닌 전용 스택 사용(과거 즉시 재활성 버그 수정). **Ashe** 는 스킬 평캔 직후 다음 평타 간격을 **`ANIM_CANCEL_CLIP`(=0.33s, `champion.py` 모듈 상수)** 로 상한 클리핑(평타캔슬 가정). **유나라는 이 클립을 쓰지 않음**(스킬 전부 비캔슬 — 시전 시간 항목 참조).
- **유나라 W**(`adc_sim/champion.py`)는 엔진 스킬 이벤트로 모델링: Q활성(초월)이면 강화 W(파멸의 궤적, 궁 레벨 색인 160/320/480 +1.2추가AD +0.75AP, 쿨5s), 비활성이면 기본 W(심판의 궤적, W 레벨 색인, 적중+6초 DoT, 쿨10s). **`[Hypothesis]` 나무위키 수치(CDragon API 미검증)**. W 레벨/궁 레벨은 `CORE_YUNARA_LEVELS`의 `w_level`/`r_level`(Q선마→W차선마 가정). `Yunara(w_enabled=False)`로 W 이전 동작 복귀(검증/AB용).
- **스킬 시전 시간(cast time)** [H-YUNARA-CAST-1, 유나라 파일럿]: 베이스 `Champion`에 두 채널(기본 0, `init_combat_state`에서 리셋; 미설정 챔피언은 **기존 동작 불변**). `engine.run_simulation`이 평타 게이트에서 소비 — **캔슬 가능/불가 구분**(사용자 확정):
  - **캔슬 가능(흡수형) `cast_lockout_until`**: 이 시각까지 평타 불가하되 평타 타이머는 밑에서 계속 흐름 → 시전 시간이 평타 간격 안에 들면 **무손실(위빙)**. 시전 후 회복 캔슬로 0.33 클립.
  - **캔슬 불가(가산형) `cast_delay_pending`**: 시전 시간을 다음 평타 간격에 **그대로 가산**(두 시간의 합 = 평타간격 + 시전). 흡수 없음, 0.33 클립 없음.
  - **유나라 스킬은 전부 평타캔슬 불가(사용자 확정)** → 전부 가산형, **0.33 평캔 클립 없음**(관련 `_clip_next_interval`/`ult_cancel_clip` 로직 제거). W 시전 시 `cast_delay_pending += w_cast_time()`. `w_cast_time()`은 Q활성 여부로 분기: **강화 W(파멸의 궤적, Q활성)=max(0.45, 0.6/(1+추가공속))**, 기본 W(심판의 궤적)=max(0.225, 0.45/(1+추가공속)). 시뮬은 R 선시전으로 **Q 상시 활성 → 항상 강화 W(사실상 0.45 바닥)**. **R(초월)=시전 시간 없음(0), Q(정신 수양)=즉발(시전0)+활성 중 평타 윈드업 캔슬 불가**(→ 클립 없음의 근거), E=이동기 미모델. `w_cancelable`(기본 False; True면 흡수형 경로로 다른 캔슬 가능 스킬 재사용). **이전의 무조건 0.33 클립 + 기본 W 값 사용은 오류였음**(W는 강화형·비캔슬). Yunara DPS 약 −14~19%(kraken-pd-ie-ldr, 원본 대비; 회귀 기준선 갱신). 테스트 `tests/test_yunara_cast_time.py`. 타 챔피언 확장은 해당 스킬 시전 지점에서 두 채널 중 하나 설정.
- **방어구 관통**은 `add_item`에서 곱연산으로 합치지만 주석상 "단순화" 영역 — 정밀화하려면 모델 가정부터 합의.
- **가설은 가설로 표시**: 새 메커니즘은 `AGENTS.md` 4장대로 `Hypothesis/Experimental/Unsupported`로 명시하고 단정하지 말 것. (유나라 SF 재귀 증폭은 2026-08-02 사용자 확정으로 가설→확정 승격됨.)
- **Jinx 전용 시뮬 `simulations/jinx.py` 있음**(미니건+W, §Jinx 참조). `ashe.py` 안의 옛 `simulate_jinx_reference_path`(Ashe 대비 그래프용)도 잔존하나, 랭킹/파워비교 정본은 `jinx.py`.
- 정의돼 있는 챔피언: Ashe / Jinx / Yunara / KaiSa / Corki / Ezreal / Cog'Maw / Vayne / **Azir**(미드 AP, §Azir) / **Tristana**(§Tristana). 룬: LethalTempo / PressTheAttack / CoupDeGrace / CutDown / Conqueror. **LT·PtA 온힛 보너스는 적응형**(`runes._adaptive_split`: bonus AP>bonus AD 면 마법, 아니면 물리) — AP 빌드(코그모 등)는 마법으로 들어가 마저 경감·마관(공허/그불)·Shadowflame 증폭 경로를 탄다. 물리 ADC는 그대로 물리.

## 거버넌스
- 변경 절차·승인은 **`AGENTS.md`** 가 정본(특히: 최소 변경·무단 리팩터 금지, 가정/구조 변경 시 사전 승인).
- `docs/assumptions.md`, `docs/architecture.md`는 `AGENTS.md`가 참조하지만 **아직 미생성**된 예약 문서다. **만들기 전에 사용자에게 확인**할 것.

### Git·IDE 위생 — `.idea/` 등 로컬 설정은 절대 트랙 금지
- **`.idea/`(PyCharm)·`.venv/`·생성물(`results/`·`reports/`)은 `.gitignore` 대상 — 절대 커밋/트랙하지 말 것**(로컬·재생성 가능). `.idea/`는 재구조화 커밋 `5e4189f`에서 추적 해제됨.
- **⚠️ 근본 함정**: 재구조화 *이전* 옛 커밋(예: `afa4a7b`)은 아직 `.idea/`를 트랙한다 → 그 커밋으로 `git checkout`하면 옛 `.idea/`가 워킹트리에 풀렸다가 이후(추적해제) 커밋으로 넘어갈 때 git이 삭제 → **사용자의 PyCharm 인터프리터/모듈/run-config 소실**(증상: "PyCharm에서 바로 실행 안 됨"). 실제 사고: 머지 중 stale local main 체크아웃→ff.
- **규칙**: ① `.idea/`를 트랙하던 옛 커밋/브랜치로 `git checkout` 금지 — 히스토리는 `git fetch` + `git log/show/diff <ref>`로만 검사. ② 머지 전 로컬 타깃 브랜치를 먼저 origin과 동기화(`git fetch && git branch -f main origin/main`)해 stale 스냅샷 체크아웃 방지(round-trip 체크아웃 최소화). ③ 망가지면 `.idea/` 재생성(`misc.xml` SDK=프로젝트 `.venv`, `.iml` content root=repo root, `modules.xml`; `workspace.xml`은 보존).

## 이 문서 유지
구조·핵심 개념·갱신 흐름이 바뀌면 이 `CLAUDE.md`도 같이 갱신한다(특히 챔피언/시뮬 파일 추가, 랭킹 지표·컨트롤 빌드 변경, 새 아이템 키 규약). 오래된 안내는 함정이 된다.

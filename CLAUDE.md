# CLAUDE.md

Claude Code 가 매 세션 읽는 **허브**다. 여기에는 지도와 항상 필요한 규칙만 둔다.
세부는 아래 "문서 지도"의 문서에 있고, 관련 작업을 할 때 읽는다.

운영 규칙(승인·변경 절차)의 정본은 AGENTS.md 다. 이 문서와 충돌하면 AGENTS.md 를 따른다: @AGENTS.md

## 목적

롤(LoL) 전투를 이벤트 기반으로 시뮬레이션해서, 패치마다 어떤 코어 아이템 순서가 가장 좋은지
DPS 와 골드 효율로 비교·랭킹하는 도구다.

- 산출물: 챔피언별 빌드 랭킹, 챔피언 간 파워 비교, 코어 결정 탐색기 리포트(HTML), 실시간 코치.
- 결론은 실측이 아니라 **모델과 가설의 합**이다. 가설은 가설로 표기한다(→ 거버넌스).

## 문서 지도

| 하려는 일 | 먼저 읽을 문서 | 로드 |
|---|---|---|
| `adc_sim/` 코드 수정(엔진·데미지 모델·아이템·룬·랭킹 공통) | `adc_sim/CLAUDE.md` | 그 폴더 파일을 열면 자동 |
| **특정 챔피언**의 모델·시뮬·결론을 다룸 | `docs/champions/` 의 그 챔피언 문서 | **작업 전 직접 읽는다** |
| 실시간 코치 | `coach/CLAUDE.md` → `docs/coach/DESIGN.md` | 그 폴더 파일을 열면 자동 |
| 탐색기 리포트 생성·배포·템플릿 | `docs/reports/README.md` | 직접 읽는다 |
| **새 패치 반영** | `adc_sim/CLAUDE.md` 의 "패치마다 갱신" + `coach/CLAUDE.md` 의 "패치와 정적 데이터" | 직접 읽는다 |
| 모델하지 않은 것의 목록 | `docs/unmodeled.md` | 직접 읽는다 |
| 파일 역할·구조 변경 | `docs/architecture.md` (AGENTS.md 2장) | 직접 읽는다 |
| 과거 설계 결정의 배경 | `docs/superpowers/specs/` · `docs/superpowers/plans/` | 필요할 때 |

**규칙: 챔피언의 코드를 고치거나, 그 시뮬을 돌리거나, 리포트를 다시 만들거나, 결론을 말하기 전에 해당 문서를 읽는다.**
결론표·가정·함정은 거기에만 있다.

폴더의 CLAUDE.md 는 그 폴더의 파일을 열 때만 자동으로 붙는다. 시뮬을 실행만 하거나 `tools/` · `tests/` 를 고칠 때는
붙지 않으니, 그때는 `adc_sim/CLAUDE.md` 를 직접 읽는다.

| 챔피언 | 문서 | 한 줄 |
|---|---|---|
| 애쉬 | `docs/champions/ashe.md` | 치명타 원딜. 공유 크리 풀의 기준, 케이스 기반 랭킹 |
| 징크스 | `docs/champions/jinx.md` | 로켓 평타 + W. 처치 패시브·광역이 모델 밖이라 저평가로 읽는다 |
| 유나라 | `docs/champions/yunara.md` | 하프 코어 포함 탐색, 상대 타깃·적 수 축, 리포트 v2 |
| 카이사 | `docs/champions/kaisa.md` | 진화 스케일. 아키타입 타깃, 기존 템플릿 리포트 |
| 코르키 | `docs/champions/corki.md` | 평타 고정 피해 패시브 + Q·E·R |
| 이즈리얼 | `docs/champions/ezreal.md` | Q 중심 스킬샷 원딜 |
| 코그모 | `docs/champions/cogmaw.md` | 온힛 + AP, 룬 2종, 순차 탐색 파일럿 |
| 베인 | `docs/champions/vayne.md` | 은화살 고정 피해, 8시나리오 탐색 |
| 아지르 | `docs/champions/azir.md` | 미드 AP, 병사 평타 대체 |
| 트리스타나 | `docs/champions/tristana.md` | E 스택 폭발, 기존 템플릿 리포트 |
| 진 | `docs/champions/jhin.md` | 4발 탄창·재장전, 공속·치명타가 AD 로. 재장전 경계로 DPS 가 계단식 |

## 실행

- 환경은 **`.venv` 하나**(Python 3.10). 항상 `.venv/bin/python` 을 쓴다. 시스템 `python3` 로 돌리지 않는다.
- 셋업: `python3.10 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt`
  (직접 의존성은 matplotlib 하나. 코치는 `requirements-coach.txt`.)
- 모든 명령은 **repo 루트에서 `-m`** 으로 실행한다.

| 명령 | 무엇 |
|---|---|
| `python -m adc_sim.simulations.<champ>` | 기본은 1~5코어 탐색(표 출력). 옛 4코어 전수 랭킹은 `legacy-ranking` 인자(유나라·트리스타나·진은 없음). 인자는 챔피언 문서 |
| `python -m adc_sim.simulations.power_compare` | 챔피언 간 Top1 / Basic 비교 |
| `python -m adc_sim.simulations.case_ranking` | 애쉬 케이스 기반 랭킹(표만 출력) |
| `python -m tools.yunara_state_table` | 유나라 리포트 v2 데이터(약 3분). `--verify` 로 점수식 검사 |
| `python -m tools.build_explorer_report yunara` | 리포트 HTML 빌드(`kaisa` · `tristana` · `all` 도 가능) |
| `python -m coach --live` | 실시간 코치 |
| `python -m pytest tests -q` | 전체 테스트(약 4분). 코치만은 `tests/coach` |
| `python -m adc_sim.data.cdragon` | Community Dragon 연결 점검 |

- **헤드리스 주의**: 그래프를 그리는 모드(`legacy-ranking` 등)와 `power_compare` 는 끝에 `plt.show()` 가 창을 띄우고
  멈춘다. 기본 탐색 모드는 표만 출력한다. import 만으로는 창이 뜨지 않는다.
- **리포트 배포**는 Artifact 의 **기존 URL 에 새 버전으로 publish** 한다(새로 만들지 않는다).
- CSV/JSON 내보내기는 기본 꺼짐. `adc_sim/settings.py` 의 `SIMULATION_SETTINGS['result_export_enabled']` 로 켜면
  루트 `reports/` 에 UTC 타임스탬프 이름으로 저장한다(`result_export_format`: csv · json · both).
  그래프 모양은 `graph_style`(step · linear).

## 폴더 지도

```
adc_sim/            시뮬 패키지 — 상세는 adc_sim/CLAUDE.md
  engine.py           이벤트 루프, 방어력·관통 경감
  champion.py         Target, Champion 베이스(데미지 모델), 챔피언 11종
  item_base.py · core_items.py · component_items.py · utility_items.py   아이템 동작
  runes.py · growth.py · settings.py
  data/               items_data.py(숫자의 단일 출처) · items_registry.py · recipe_states.py · cdragon.py
  simulations/        챔피언별 탐색·랭킹 + 공통(receding · ranking_core · target_archetypes · ehp · …)
tools/              리포트 데이터·빌드 도구(python -m tools.<모듈>)
coach/              실시간 코치 — adc_sim 을 읽기 전용으로 쓴다. 상세는 coach/CLAUDE.md
tests/              pytest. tests/coach 는 게임·네트워크 없이 돈다
docs/
  champions/          챔피언 문서 11개 + 틀(README.md)
  reports/            탐색기 리포트 템플릿·계산부·README
  coach/              코치 설계·사용·인계 문서
  superpowers/        설계(specs)·계획(plans) 기록
  architecture.md · unmodeled.md
_to_delete/         대체돼 쓰이지 않는 코드 보관(어디서도 import 안 함)
experiments/ · Archive/   스크래치와 수동 보관
results/ · reports/       생성물(git 제외)
```

의존 방향: `adc_sim` 의 코어 모듈끼리는 서로 import 하지 않고, `simulations` 만 `adc_sim.*` 를 가져다 쓴다.
`coach` 와 `tools` 는 `adc_sim` 을 쓰지만 `adc_sim` 은 둘을 import 하지 않는다.

## 핵심 개념 (정의는 `adc_sim/CLAUDE.md`)

| 용어 | 뜻 |
|---|---|
| DPS | 누적 피해 ÷ 처치 시간. 같은 체력바를 2회 처치하는 지속딜(K=2)이 표준 |
| DPG | DPS ÷ (골드 ÷ 1000). 골드 효율 |
| 코어 티어 | 아이템 1~5개 시점. 티어마다 타깃 스탯과 챔피언 레벨이 고정 |
| 컨트롤 빌드 | 상대 지표의 기준 빌드. 챔피언마다 정해져 있고 후보 풀에 반드시 있어야 한다 |
| rel_dpg_score | 컨트롤 대비 코어별 DPG 비율의 가중합 ×100. 옛 4코어 전수 랭킹의 주 지표(예외는 챔피언 문서) |
| score · γ | 다음 구매부터의 마지널 DPG 를 γ 로 할인해 더한 값. 1~5코어 탐색의 지표(식은 두 계열) |
| 하프 코어 | 다음 아이템의 하위템만 든 구간. 유나라·카이사·트리스타나·진 탐색이 채점한다 |
| 타깃 아키타입 | 딜러·브루저·탱커 세 종류의 상대 스탯표 |

## 거버넌스

- 변경 절차·승인은 AGENTS.md 가 정본이다. 특히 최소 변경, 무단 리팩터 금지, 가정·구조 변경 전 승인.
- **가설은 가설로 표기한다**: `[Hypothesis]` · `[Experimental]` · `[Unsupported]` 또는 `[H-…]` 태그.
  확정은 사용자 확인이 있을 때만, 날짜와 함께 적는다.
- **수치는 추정하지 않는다.** Community Dragon·DDragon 등 둘 이상의 출처로 대조하고 근거를 남긴다.
- `docs/architecture.md` 는 있다(파일 역할 일부만 적혀 있다). AGENTS.md 가 말하는 docs/assumptions.md 는 **없다** —
  챔피언 문서의 "가정과 가설" 표가 그 역할을 한다. 만들려면 먼저 사용자에게 확인한다.

## Git · IDE 위생

- `.idea/` · `.venv/` · 생성물(`results/` · `reports/` · 리포트 HTML·데이터)은 추적하지 않는다.
  `.idea/` 는 재구조화 커밋 `5e4189f` 에서 추적을 풀었다.
- **`.idea/` 를 추적하던 옛 커밋(예: `afa4a7b`)이나 브랜치로 `git checkout` 하지 않는다.** 돌아올 때 git 이
  `.idea/` 를 지워 사용자의 PyCharm 인터프리터·모듈·실행 설정이 사라진다(증상: "PyCharm 에서 바로 실행이 안 됨").
  실제 사고가 있었다 — 병합 중 낡은 로컬 main 을 체크아웃했다가 fast-forward 하면서 지워졌다.
- 히스토리는 `git fetch` 와 `git log` · `git show` · `git diff <ref>` 로만 본다.
- 병합 전에 로컬 대상 브랜치를 origin 과 맞춘다: `git fetch && git branch -f main origin/main`.
- 망가졌으면 `.idea/` 를 다시 만든다: `misc.xml` 의 SDK = 프로젝트 `.venv`, `.iml` 의 content root = repo 루트,
  `modules.xml`. `workspace.xml` 은 보존한다.

## 이 문서들을 유지하는 법

- **허브는 200줄 이하**로 둔다. 챔피언 상세·날짜별 기록은 여기 쓰지 않는다.
- 챔피언 문서는 `docs/champions/README.md` 의 틀(일곱 절)을 따른다. 현재 사실은 본문, 지난 일은 "이력".
- 파일 경로는 **루트 기준 전체 경로를 백틱 안에** 적는다. `tests/test_docs_structure.py` 가 그 경로의 실재,
  허브 길이, 챔피언 문서의 틀을 검사한다.
- 구조·지표·컨트롤 빌드·아이템 키 규약이 바뀌면 관련 문서를 같은 변경에서 고친다. 낡은 안내는 함정이 된다.

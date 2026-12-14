# 코어 결정 탐색기 리포트 — 빌드

`*_report.html` 은 **혼자 도는 파일 하나**다. 브라우저로 열기만 하면 되고 설치·서버·인터넷
연결이 필요 없다(글꼴만 온라인이면 예쁘게 뜨고, 없으면 시스템 글꼴로 떨어진다).
비개발자에게는 이 파일을 그대로 보내면 된다.

템플릿이 **두 세대**다. 유나라는 v2, 카이사·트리스타나는 기존 템플릿을 쓴다.

## v2 (유나라)

### 구성
| 파일 | 뭐냐 | git |
|---|---|---|
| `explorer_v2.template.html` | **챔피언 중립** 화면(조건 바·결론·상황 전체표·트리·곡선). 자리표시자 `__TITLE__`·`__CORE_JS__`·`__DATA_GZ_B64__` | 추적 |
| `explorer_core.js` | **계산부**(DOM 없음). 상태표에서 score·추천 경로·기준선·곡선 점을 계산한다 | 추적 |
| `<champ>_table.json` | **전체 상태표** + 챔피언 문구(`copy`) + 검산값(`check`) | 제외(생성물, 약 20MB) |
| `<champ>_report.html` | 위를 합친 **배포용 결과물**(데이터는 gzip+base64 임베드, 약 4MB) | 제외(생성물) |

### 무엇을 보여 주나
| 화면 | 내용 |
|---|---|
| 조건 바 | 상대 타깃 · 교전 적 수 · 시작 패키지 · **할인율 γ 슬라이더** |
| 결론 | 이 조건의 추천 경로, 시점별 DPS, **그 시점 최강 조합(기준선)** 과의 차이 |
| 상황 전체 비교 | 타깃 3 × 적 수 4 를 한 표로 — 추천 경로와 손해 / 시점별 최강 조합 |
| 빌드 트리 | 칸마다 상위 3개를 가지로 편다. 여러 가지를 동시에 펴 둘 수 있다. 모든 후보를 5코어까지 누를 수 있다 |
| 경로 비교 곡선 | 고른 경로 · 추천 경로 · 기존 메타의 누적 골드별 DPS·DPG, 기준선은 마름모 |

### 지표
| 지표 | 뜻 |
|---|---|
| **score** | 순위를 정하는 **유일한** 지표. `하프 효율 + √γ·완성 효율 + γ·(그다음부터의 최선 score)` — 구간마다 "늘어난 DPS ÷ 쓴 골드(1000 단위)" |
| **γ** | 계획이 다음 코어까지 이어질 확률로 읽는다. 낮추면 당장, 높이면 5코어까지. 기본 0.7(`settings.RANKING_GAMMA_OVERRIDES`), 페이지에서 0.30~1.00 으로 조절 |
| **기준선** | 그 코어 시점에 살 수 있는 조합 중 DPS 최대. γ 와 무관, 골드를 보지 않는다 |
| **손해** | 경로의 그 시점 DPS ÷ 기준선 − 1 |
| **생존** | 그 칸에서 늘어난 생존성((물리 EHP + 마법 EHP + 체력)/3 + 피흡 환산). 그사이 레벨 성장도 포함된다. 표시만 하고 순위에는 안 쓴다 |

mDPG 1차·0.5% 동률 규칙과 "상위 3개만 전개 + 고정 전개"는 v2 에 없다(2026-12-14 폐기).

### 숫자가 맞는지
계산이 파이썬(`tools/yunara_state_table.py` 의 `solve`·`baseline`)과 JS(`explorer_core.js`) 두 곳에 있다.
세 겹으로 대조한다.
1. `python -m tools.yunara_state_table --verify` — 표의 DP 가 원본 엔진(`receding.solve`)과 같은가.
2. `pytest tests/test_yunara_table.py tests/test_explorer_core_js.py` — 파이썬·JS(node)가 `check` 블록과 같은가.
3. 페이지가 로드될 때 같은 비교를 하고, 어긋나면 상단에 경고를 띄운다.

### 다시 만들기
```bash
python -m tools.yunara_state_table --verify      # 점수식 검사(10초)
python -m tools.yunara_state_table               # 24상황 표 생성(약 3분) → docs/reports/yunara_table.json
python -m tools.build_explorer_report yunara     # 템플릿 + 계산부 + 데이터 → yunara_report.html
```
빌드는 데이터에 적힌 **소스 지문**(`meta.source` — `adc_sim/**/*.py` + 도구 파일의 해시)을 지금 코드와 비교해,
다르면 "낡았다"며 멈춘다. 상수를 고치고 데이터를 안 다시 뽑은 채 배포하는 사고를 막는 장치다.
문구·레이아웃만 고칠 때는 마지막 줄만 다시 돌리면 된다(시뮬 코드를 건드렸다면 `--stale-ok` 또는 재생성). 화면은 `explorer_v2.template.html`,
계산은 `explorer_core.js`, 챔피언 문구는 도구의 `COPY` 를 고친다.

## 기존 템플릿 (카이사 · 트리스타나)

| 파일 | 뭐냐 | git |
|---|---|---|
| `explorer.template.html` | 챔피언 중립 템플릿. 자리표시자 `__TITLE__`·`__CURVES_JSON__`·`__EXPLORER_JSON__` | 추적 |
| `<champ>_explorer.json` | 탐색기 노드(상위 후보만 전개) + 챔피언 문구 | 제외(생성물) |
| `<champ>_curves.json` | 고정 비교 트리의 구간별 DPS/DPG — 선택 사항(지금 쓰는 챔피언 없음) | 추적 |

카이사는 단일 대상이라 시나리오 축이 없고, 트리스타나는 시나리오 축이 시작 패키지 4종이며 메타 빌드 2경로를 강제 전개한다.

지표는 세 축(mDPG · score · m생존)이고, 순위는 정렬 스위치가 고른 지표 1차·0.5% 동률이면 다음 지표다.
전개는 세 지표 각 상위 3의 합집합 ∪ 고정 항목.
**적 딜 구성 스위치**(균등 / AD 위주 / 혼합 / AP 위주)는 생존성 세 축(물리·마법·고정)을 섞는 비율을 바꾼다 —
세 축이 데이터에 다 들어 있어 화면에서 계산한다(전개 가지는 생성 시점의 균등 가중 기준으로 고정). 균등 외 프리셋은
실측 전 임시치이며 `tools/riot_damage_mix.py` 출력으로 교체한다. 이 도구는 라이엇 매치 API(키 필요, 로컬 실행)로
세 관점을 뽑는다: 받은 피해 전체(미니언·포탑 포함) / 적 팀이 챔피언에 가한 피해 / 죽을 때 맞은 피해.
**셋 다 경감 후 수치라 내 방어템이 비중을 왜곡한다** — 편향 없는 근거는 챔피언별 피해 타입 프로파일이고 아직 착수 전이다.
탐색기 데이터가 12MB 를 넘으면 빌드가 gzip+base64 로 넣고(`data-encoding="gzip-base64"`) 템플릿 로더가 푼다.

```bash
python -m tools.kaisa_explorer_data    docs/reports/kaisa_explorer.json
python -m tools.tristana_explorer_data docs/reports/tristana_explorer.json
python -m tools.kaisa_explorer_data --verify
python -m tools.tristana_explorer_data --verify
python -m tools.build_explorer_report kaisa          # 또는 tristana
```
옛 유나라 도구(`yunara_explorer_data.py`, `yunara_report_data.py`)와 `yunara_curves.json` 은 이 템플릿용이었고,
유나라가 v2 로 옮겨 가면서 `_to_delete/` 로 보냈다(2026-12-14).

## 챔피언 추가
v2 로 붙인다.
1. `tools/<champ>_state_table.py` 를 유나라 도구를 미러링해 만든다(같은 JSON 형식, 모듈 상수 `COPY`).
2. `tools/build_explorer_report.py` 의 `REPORTS` 에 한 줄 추가한다.

**템플릿과 `explorer_core.js` 에는 챔피언 이름을 넣지 말 것** — 넣는 순간 공용이 아니게 된다.
상태에 붙는 플래그 표식(유나라의 "윤탈 가정")도 `copy.flag_label` 로 데이터에서 온다.

## 파일을 남에게 줄 때
- 그대로 첨부하거나, 드라이브·메신저에 올려 링크로 보낸다(유나라 약 4MB · 카이사 1MB · 트리스타나는 데이터가 커서 약 11MB).
- 스위치와 슬라이더가 파일 안에서 다 계산되므로 받는 쪽에서 바로 바꿔 볼 수 있다.
- 최신 브라우저가 필요하다(압축 해제에 `DecompressionStream` 을 쓴다).

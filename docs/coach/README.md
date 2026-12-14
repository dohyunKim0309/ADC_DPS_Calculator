# LoL 실시간 원딜 코치 — 사용 안내

게임 중에 옆에서 말로 도와주는 로컬 프로그램입니다. 이 저장소의 DPS 시뮬레이터(`adc_sim`)를 그대로 써서
**지금 골드로 무엇을 사야 하는지**를 계산하고, 웨이브·오브젝트·소환사 주문 타이밍과 사용자가 정한 규칙을
음성이나 콘솔로 알려 줍니다. Claude API 자격 증명이 있으면 LLM 코치와 대화하면서 규칙을 함께 바꿀 수 있습니다.

> **정책 위험**: 이 프로그램은 화면에 보이는 정보와 Riot 공식 Live Client Data API만 쓰고, 게임 메모리 읽기와
> 입력 자동화는 하지 않습니다. 그래도 적 소환사 주문 타이머 추적, 실시간 행동 권고 같은 기능은 Riot 서드파티
> 정책이 금지하는 범주에 들어갑니다(`docs/coach/research.md` §6). 제재 위험은 사용자가 감수하기로 했습니다.

## 1. 기능 한눈에 보기

| 기능 | 상태 | 정보 출처 |
|---|---|---|
| 아이템 추천(하위템 단위, 지금 살 것 + 목표 완성템) | 정식 | Live Client API + `adc_sim` 엔진 |
| 웨이브·대포 웨이브 타이밍, 용·유충·전령·바론 타이머 | 정식(일부 수치 [미확인]) | 게임 시간 + 이벤트 |
| 규칙 알림(용 1분 전 귀환 등, YAML로 수정) | 정식 | 위 변수 전부 |
| 소환사 주문 추적(텍스트·음성 명령, 채팅 타이머 줄) | 정식 | 사용자 입력 |
| LLM 코치(질문, 사망·오브젝트 브리핑, 규칙 수정 제안) | 정식(실제 API 미검증) | Claude API |
| 킬각: 내 버스트로 적을 잡는가 | 정식 | `adc_sim` 엔진 |
| 킬각: 적 콤보에 내가 죽는가 | [Experimental] | CDragon 스킬 계수 근사 |
| 미니맵 챔피언 위치·적 정글 추적 | [Experimental], 기본 꺼짐 | 화면 캡처 |

엔진이 지원하는 챔피언은 9명입니다: 애쉬, 징크스, 유나라, 카이사, 코르키, 이즈리얼, 코그모, 베인, 아지르.
다른 챔피언으로 플레이하면 아이템 추천과 내 버스트는 "미지원"으로 표시되고, 나머지 기능은 그대로 동작합니다.

## 2. 설치(Windows)

1. Python 3.10 이상을 설치합니다.
2. 저장소 루트에서 가상 환경을 만들고 의존성을 설치합니다.
   ```bat
   py -3.10 -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt -r requirements-coach.txt
   ```
3. 선택 기능은 `requirements-coach.txt` 아래쪽의 주석을 풀어 설치합니다.
   - 음성 출력: `pyttsx3` (Windows 설정 > 시간 및 언어 > 음성에서 한국어 음성을 추가)
   - 핫키: `keyboard` (게임 위에서 동작하려면 관리자 권한 터미널이 필요할 수 있습니다)
   - 한국어 음성 입력: `faster-whisper`, `sounddevice`
   - 미니맵 캡처: `dxcam` 또는 `mss`
   - macOS는 아래 §2-1을 보세요.
4. LLM 코치를 쓰려면 `ant auth login`으로 로그인하거나 환경 변수 `ANTHROPIC_API_KEY`를 설정합니다.
   자격 증명이 없어도 코치는 실행되고, 시작 점검에 "LLM 코치: OFF"가 표시됩니다.

## 2-1. 설치와 실행(macOS)

macOS용 League of Legends도 같은 Live Client Data API(`https://127.0.0.1:2999`)를 제공하므로 상태 폴링, 아이템 추천,
타이머, 규칙, LLM 코치는 Windows와 똑같이 동작합니다. 플랫폼마다 다른 부분은 음성 출력(macOS 내장 `say`),
핫키(`pynput`), 미니맵 캡처(Quartz + `mss`)뿐입니다.

0. 이미 저장소를 받아 두었다면 먼저 최신 `main`으로 업데이트합니다.
   ```bash
   git checkout main
   git pull origin main
   ```
1. Python 3.10 이상이 필요합니다. 터미널에서 `python3 --version`을 확인하세요. Xcode 명령행 도구에 딸린
   `/usr/bin/python3`는 3.9라서 쓸 수 없으므로, python.org 설치 파일이나 Homebrew(`brew install python@3.12`)로
   새 Python을 설치합니다.
2. 저장소 루트에서 가상 환경을 만들고 의존성을 설치합니다.
   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt -r requirements-coach.txt
   ```
3. 선택 기능이 필요하면 다음 패키지를 추가로 설치합니다. `requirements-coach.txt`의 해당 줄 주석을 풀어도 됩니다
   (macOS 전용 줄에는 `sys_platform == "darwin"` 표시가 붙어 있어서 Windows에서는 설치되지 않습니다).
   ```bash
   .venv/bin/python -m pip install pynput                       # 핫키
   .venv/bin/python -m pip install mss pyobjc-framework-Quartz  # 미니맵 캡처
   .venv/bin/python -m pip install faster-whisper sounddevice   # 한국어 음성 질문(STT)
   ```
   음성 출력은 macOS에 들어 있는 `say` 명령을 쓰므로 따로 설치할 패키지가 없습니다.
4. 한국어 목소리가 있는지 확인합니다.
   ```bash
   say -v '?' | grep ko
   say -v Yuna "용 1분 전입니다"
   ```
   목록에 `ko_KR` 목소리가 없으면 시스템 설정 → 손쉬운 사용 → 읽기 및 말하기 → 시스템 음성에서 한국어 목소리(예: Yuna)를
   내려받습니다(메뉴 이름은 macOS 버전에 따라 조금 다를 수 있습니다 [미확인]). 코치는 `Yuna`를 먼저 찾고, 없으면 처음
   보이는 한국어 목소리를, 그것도 없으면 기본 목소리를 씁니다. 다른 목소리나 속도는 설정의 `voice.tts_voice`,
   `voice.tts_rate`로 바꿉니다.
5. 게임 없이 먼저 동작을 확인합니다. 합성 풀게임 리플레이(카이사 0:30~24:00, 각본)를 대기 없이 재생해서
   알림이 `say` 목소리로 나오는지 봅니다.
   ```bash
   .venv/bin/python -m coach --replay tests/coach/fixtures/app/full_game_kaisa.jsonl.gz --speed 0 --no-llm
   ```
   소리 없이 글로만 보려면 `--text-only`를 붙입니다.
6. LLM 코치를 쓰려면 `ant auth login`으로 로그인하거나 `export ANTHROPIC_API_KEY=...`를 설정합니다. 자격 증명이
   없으면 LLM 기능만 꺼진 채로 실행됩니다.
7. 게임을 시작한 뒤(로딩 화면 이후) 실행합니다. 처음에는 녹화를 켜 두기를 권합니다.
   ```bash
   .venv/bin/python -m coach --live --record games/g1.jsonl.gz
   ```
   나머지 옵션은 아래 §3 표와 같습니다. 경로 구분자만 `/`로 쓰면 됩니다.

### macOS 권한

macOS는 기능마다 권한을 따로 묻습니다. 권한은 **코치를 실행한 앱**에 줍니다. 터미널에서 실행했다면 "터미널"(또는
iTerm), PyCharm에서 실행했다면 "PyCharm"을 켭니다. 권한을 바꾼 뒤에는 그 앱을 완전히 종료했다가 다시 실행해야
적용됩니다. 시작 시 자기 점검에 권한이 없어서 꺼진 기능과 그 이유가 한국어로 표시됩니다.

| 기능 | 시스템 설정 → 개인정보 보호 및 보안 → | 없을 때 |
|---|---|---|
| 핫키(`pynput`) | 손쉬운 사용, 그리고 입력 모니터링 | 자기 점검에 "손쉬운 사용 권한 없음"이 뜨고 핫키만 꺼짐(콘솔 입력은 동작) |
| 미니맵 캡처 | 화면 기록 | 자기 점검에 "화면 기록 권한이 없어…"가 뜨고 미니맵만 꺼짐 |
| 음성 질문(STT) | 마이크 | 처음 녹음할 때 macOS가 묻습니다. 거절했다면 마이크 항목에서 켭니다 |

음성 출력(`say`)에는 권한이 필요 없습니다.

### macOS 참고 사항

- **기본 핫키는 `ctrl+shift+space`입니다.** macOS에서는 ⌃Space와 ⌃⌥Space가 입력 소스(한/영) 전환 기본 단축키라서,
  Windows 기본값인 `ctrl+alt+space`를 그대로 쓰면 한/영이 바뀌어 버립니다. 설정 `voice.hotkey`의 기본값 `"auto"`가
  플랫폼에 맞는 값을 고릅니다. 직접 정할 때는 `"ctrl+alt+v"`, `"cmd+shift+k"`처럼 씁니다(`alt`는 ⌥, `cmd`는 ⌘).
- **게임은 창 모드나 테두리 없는 창 모드를 권합니다.** 미니맵 캡처는 게임 창의 위치를 찾아서 그 안을 잘라내는데,
  macOS 전체 화면은 별도의 Space로 넘어가서 창 정보와 캡처가 어긋날 수 있습니다 [미확인]. 창 모드에서는 제목 표시줄이
  캡처 영역에 포함되므로, 미니맵 위치 보정은 실제로 쓸 창 모드에서 하세요.
- **Retina 화면**: 창 위치는 포인트 단위, 캡처 이미지는 픽셀 단위라서 코치가 배율(보통 2배)을 곱해 맞춥니다. 미니맵
  보정 결과(`minimap_calibration.json`)는 픽셀 기준 창 크기(예: `2560x1440`)로 저장됩니다.
- **첫 실행 진단**: 게임을 켠 상태에서 아래 명령을 실행하면 화면 기록 권한, 화면 배율, 보이는 창 목록, 코치가 고른
  게임 창, `game.cfg` 위치를 출력합니다. 미니맵 기능이 이상하면 이 출력을 공유해 주세요.
  ```bash
  .venv/bin/python -m coach.vision.capture
  ```
- **게임 설정 파일**: `/Applications/League of Legends.app/Contents/LoL/Config/game.cfg`와 같은 폴더의
  `PersistedSettings.json`을 찾습니다(`~/Applications` 설치도 찾습니다). 이 경로는 실제 Mac에서 확인하지 못했습니다 [미확인].
- **안티치트**: Riot Vanguard는 Windows 전용이라 macOS에는 설치되지 않는 것으로 알려져 있습니다 [미확인]. 코치는 어느
  플랫폼에서든 메모리를 읽거나 입력을 자동화하지 않습니다. 위의 정책 위험 안내는 macOS에서도 똑같이 적용됩니다.
- 추천 계산 프로세스는 macOS에서도 같은 방식(별도 프로세스, 낮은 우선순위)으로 돌아갑니다. `faster-whisper`는 Apple
  Silicon에서 CPU로 돌며, 첫 실행 때 모델(약 0.5GB)을 내려받습니다.

## 3. 실행

게임을 시작한 뒤(로딩 화면 이후) 실행합니다.

```bat
.venv\Scripts\python -m coach --live
```

| 옵션 | 뜻 |
|---|---|
| `--text-only` | 음성 대신 콘솔에만 출력 |
| `--record games\g1.jsonl.gz` | 게임 상태를 녹화(나중에 리플레이·규칙 드라이런에 사용) |
| `--replay 파일 --speed 8` | 녹화를 8배속으로 재생(`--speed 0`은 대기 없이) |
| `--no-llm` / `--no-reco` / `--no-vision` | 해당 기능 끄기 |
| `--config 내설정.yaml` | 설정 덮어쓰기(아래 §6) |

처음에는 **`--record`를 켜고 봇전이나 일반 게임을 한 판 해 보기를 권합니다.** 실제 게임 데이터로 타이밍과
추천을 검증할 수 있고, 그 녹화가 이후 규칙 수정의 드라이런 자료가 됩니다.

시작하면 자기 점검이 출력됩니다. 각 기능이 켜졌는지, 꺼졌다면 이유가 무엇인지(의존성 없음, 자격 증명 없음,
미지원 챔피언, 패치 차이 경고 등)를 보여 줍니다.

## 4. 게임 중 입력

콘솔에 입력하거나, 음성 입력을 켰다면 핫키(Windows `ctrl+alt+space`, macOS `ctrl+shift+space`)를 누른 채 말합니다.
음성 입력을 켜지 않았다면 핫키를 누를 때 지금 살 것 브리핑(`/shop`)이 나옵니다.

| 입력 | 동작 |
|---|---|
| `적 원딜 플`, `탑 텔 빠짐`, `서폿 점멸` | 해당 적의 소환사 주문 사용 기록(쿨타임 추적 시작) |
| `카이사 점멸 언제` | 남은 쿨타임 조회(우주적 통찰력 여부를 모르면 범위로 답함) |
| 일반 문장(예: `지금 바론 쳐도 돼?`) | LLM 코치에게 질문 |
| `/shop` | 지금 살 것 브리핑 |
| `/reco`, `/timers`, `/spells`, `/rules` | 추천표·타이머·주문 상태·규칙 목록 |
| `승인` 또는 `/approve [id]`, `거절` 또는 `/reject [id]` | LLM이 제안한 규칙 변경을 적용/폐기 |
| `/undo` | 마지막 주문 기록 취소 |
| `/fight on`·`/fight off` | 교전 중 표시(교전 중에는 급하지 않은 말을 미룸) |
| `/status`, `/help`, `/quit` | 상태, 도움말, 종료 |

팀원이 Tab 스코어보드에서 적 주문을 클릭하면 게임이 남은 시간을 팀 채팅에 올립니다. 그 줄을 그대로 붙여 넣어도
타이머가 맞춰집니다.

## 5. 아이템 추천을 읽는 법

- **목표 완성템**은 "지금 이 아이템을 완성했다고 볼 때의 골드당 DPS 증가(mDPG)"가 높은 순서이고,
  0.5% 이내로 비슷하면 미래 가치까지 더한 점수로 순서를 정합니다(저장소의 기존 랭킹 규약과 같습니다).
- **지금 살 것**은 목표 완성템으로 가는 하위템 조합 중에서, 가진 골드로 살 수 있으면서 DPS가 가장 많이 오르는
  조합입니다. 경로 밖 하위템은 권하지 않습니다.
- **즉시 효율 ↔ 미래 가치** 손잡이는 `reco.gamma` 하나입니다. 0이면 지금 칸 효율만, 1이면 먼 미래도 같은 무게로
  봅니다. 기본값은 저장소 설정(유나라 0.7, 나머지 0.8 — `settings.RANKING_GAMMA_OVERRIDES`)입니다.
- 계산 대상은 실제 적 5명의 레벨·아이템으로 계산한 체력·방어력·마법 저항력이며, 이것을 대표 타깃 3개(단단한
  상대/중간/무른 상대, 가중 0.5/0.3/0.2)로 묶습니다. 14분 전에는 라인 상대(적 원딜·서폿) 쪽에 무게를 둡니다.
- 태그의 뜻: `[가정]` 윤탈 스택 같은 가정에 의존, `[근사]` 엔진이 모델링하지 않은 아이템을 스탯만으로 근사했거나
  시뮬 가격과 상점 가격이 다름, `[partial]` 시간 예산(3초)을 넘겨 일부만 계산, `[미지원]` 챔피언 미지원.
- 지불액은 **현재 패치 상점 가격**으로 계산합니다. 효율(mDPG)은 시뮬레이터의 가격표를 씁니다.

## 6. 규칙 바꾸기

규칙은 `coach/config/rules.yaml`에 있고, 각 규칙은 조건(`when`)과 말할 문장(`say`)으로 이루어집니다.

```yaml
- id: dragon_recall
  enabled: true
  when: dragon_spawn_in <= 60 and dragon_spawn_in > 45 and not dragon_is_elder
  say: 용 1분 전입니다. 지금 귀환하면 용 싸움에 맞춰 돌아올 수 있습니다.
  priority: 1
  cooldown: 120
  once_per: dragon_epoch      # 용 회차마다 1회
```

- 조건식에는 비교·`and`/`or`/`not`·사칙연산과 정해진 변수만 쓸 수 있습니다(코드 실행 불가).
  변수 목록은 `/rules` 또는 `coach/live/rules.py`의 `KNOWN_VARIABLES`에 있습니다.
  값을 모르는 변수(예: 미니맵이 꺼져 있을 때의 적 정글 위치)는 조건을 거짓으로 만듭니다.
- 직접 고치거나, LLM 코치에게 "용 알림을 1분 30초 전으로 바꿔 줘"처럼 말하면 코치가 변경안과
  **지난 녹화에서 언제 울렸을지(드라이런)** 를 보여 줍니다. `승인`을 입력해야만 저장되고, 저장 전에 백업이 남습니다.
- 설정 전체는 `~/.lolcoach/config.yaml`(또는 `--config`)로 덮어씁니다. 지정한 키만 바뀝니다.

## 7. 미니맵 인식 켜기 [Experimental]

합성 미니맵에서는 위치·챔피언 식별 정확도가 약 95%이지만, **실제 게임 화면에서는 아직 검증하지 않았습니다.**
켜려면 설정에서 `vision.enabled: true`로 바꾸고 다음을 확인합니다.

1. 게임은 테두리 없는 창 모드를 권합니다.
2. 처음 한 번 미니맵 위치 보정이 필요합니다(`coach.vision.capture.calibrate_from_screenshot`, 결과는
   `minimap_calibration.json`에 저장). 해상도나 미니맵 크기 설정을 바꾸면 다시 보정합니다.
3. 아군/적/나의 테두리 색 범위, 아이콘 크기 비율은 실제 스크린샷으로 조정해야 합니다.
   스크린샷 몇 장을 주시면 이 값을 맞추겠습니다.

## 8. 알려진 한계

- 적 아이템은 API가 주는 값이며, 적이 안개 속에 있을 때 마지막으로 본 값일 수 있습니다 [미확인].
  오래 안 바뀐 적은 추천 근거에 표시됩니다.
- 2026 시즌 대포 웨이브 주기, 라인 도착 시간은 [미확인]입니다(`coach/config/timings.yaml`에서 수정 가능).
- API에는 "상점을 열었다/귀환했다" 신호가 없습니다. 상점 브리핑은 `/shop`·핫키·사망 시점에만 나옵니다.
- 적 콤보 추정은 스킬을 한 번씩 모두 맞힌다고 보는 근사입니다. 패시브·처형·스택·룬(감전 등)은 빠져 있습니다.
- 교전 판정은 체력 급감과 킬 이벤트에 기반한 휴리스틱입니다.
- LLM 경로는 이 개발 환경에 자격 증명이 없어 실제 API로 호출해 보지 못했습니다(SDK 요청 형식은 오프라인으로 검증).

## 9. 첫 실게임에서 확인할 것

16.24 수치 반영, 징크스 W 계수, 패치 표기는 2026-12-13에 반영을 마쳤습니다(`docs/coach/patch_diff*.md`).
지금 남은 것은 **실제 게임에서만 확인할 수 있는 가정**들입니다. 첫 판을 녹화하면서 아래 자료를 모아 주세요.

| 확인할 것 | 자료 | 틀렸을 때 고칠 곳 |
|---|---|---|
| 적이 안개 속에 있을 때도 API의 적 아이템이 갱신되는가 [미확인] | 녹화 `games/g1.jsonl.gz` | `coach/reco/targets.py`(오래된 아이템 처리) |
| 2026 시즌 대포 웨이브 주기·라인 도착 시간 [미확인] | 녹화 + 실제로 본 대포 웨이브 시각 | `coach/config/timings.yaml` |
| macOS 게임 창 이름, `game.cfg` 위치, 권한 동작, Retina 배율 [Hypothesis] | `python -m coach.vision.capture` 출력 | `coach/vision/capture.py` |
| 미니맵 테두리 색·아이콘 크기 [Experimental] | 게임 중 스크린샷 몇 장 | `coach/vision/config.py` |
| 교전 판정·알림 빈도(대포 웨이브 알림이 잦은지 등) | 플레이 소감 | `coach/config/rules.yaml`, `coach/app.py`의 `FightDetector` |
| LLM 응답 지연(질문 2초, 브리핑 5초 목표) | 실제 사용 | `coach/config/default.yaml`의 `agent` |

Claude Code에서 이어서 작업할 때는 **`docs/coach/NEXT.md`(로컬 인계 문서: 음성 입력·오버레이·미니맵 보정 순서)**와 이 표, `docs/coach/DESIGN.md`를 먼저 보면 됩니다. 녹화 파일은
`--replay`로 그대로 재생해 재현할 수 있습니다.

## 10. 개발자용

- 설계와 모듈 계약: `docs/coach/DESIGN.md`, 조사 근거: `docs/coach/research.md`.
- 테스트: `python -m pytest tests/coach -q` (게임·네트워크 없이 동작).
- 합성 풀게임 리플레이: `python -m coach --replay tests/coach/fixtures/app/full_game_kaisa.jsonl.gz --speed 0 --no-llm --text-only`
- 정적 데이터 갱신(새 패치): `python -m coach.data.fetch --build-snapshot` →
  스킬 표: `python -m coach.threat.build_spell_table`.

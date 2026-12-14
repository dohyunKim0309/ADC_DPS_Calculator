# coach — 실시간 원딜 코치

`coach/` 의 파일을 만질 때 읽는 요약이다. 정본은 아래 문서들이다.

| 문서 | 내용 |
|---|---|
| `docs/coach/DESIGN.md` | **모듈 계약 정본**. 통계 추천은 §4.1, 음성·오버레이는 §9 |
| `docs/coach/README.md` | 사용 안내. macOS 설치·권한 §2-1, 오버레이 §2-2, OP.GG 통계 추천 §5-1 |
| `docs/coach/NEXT.md` | **인계 문서**. 다음 작업(실게임 확인·미니맵 실화면 보정·신속 대전)은 §9, 진·통계 추천 확인은 §9-3 |
| `docs/coach/research.md` | 조사 근거 |
| `docs/coach/patch_diff.md` · `docs/coach/patch_diff_skills.md` | adc_sim 수치와 현재 패치의 차이 표 |

## 실행

| 명령 | 무엇 |
|---|---|
| `python -m coach --live` | 게임 중 실행(Windows·macOS). macOS 는 오버레이와 함께 앱 묶음으로 다시 뜬다 |
| `python -m coach --replay <jsonl.gz> --speed 0 --no-llm --text-only` | 녹화 재생 |
| `python -m coach.vision.capture` | 캡처 진단: 권한·Retina 배율·창 목록·game.cfg 위치 |
| `python -m coach.overlay.preview` | 게임 없이 오버레이 두 패널 보기 |
| `python -m coach.vision.chat_ocr --region L T W H` | 채팅 영역 읽기 진단 |
| `python -m coach.io.stt_bench` | 받아쓰기 측정 |
| `python -m pytest tests/coach -q` | 테스트(게임·네트워크 없이 돈다) |

의존성은 `requirements-coach.txt`.

## 경계와 원칙

- **화면에 보이는 정보와 공식 Live Client Data API 만 쓴다.** 메모리 읽기·입력 자동화는 하지 않는다(사용자 합의).
  Riot 서드파티 정책상 제재 위험은 사용자가 감수한다.
- **adc_sim 은 읽기 전용이다.** `adc_sim` 쪽은 `coach` 를 import 하지 않는다.
- `coach/vision/` 의 미니맵은 `[Experimental]` 이다.
- 채팅 OCR 출력에는 다른 플레이어 이름이 들어간다. 저장소나 이슈에 붙이지 않는다.

## 폴더

| 폴더 | 내용 |
|---|---|
| `coach/data/` | DDragon·CDragon 정적 데이터와 커밋된 정규화 스냅샷 |
| `coach/live/` | Live Client 상태·타이머·주문·규칙 |
| `coach/reco/` | 라이브 상태용 시뮬 어댑터와 하위템 단위 추천, 엔진 미지원 챔피언의 OP.GG 통계 추천 |
| `coach/threat/` | 킬각 |
| `coach/vision/` | 캡처·미니맵·채팅 OCR |
| `coach/agent/` | Claude 도구 루프와 비용 장부 |
| `coach/io/` | 음성·명령·핫키·마우스 PTT |
| `coach/overlay/` | 게임 위 오버레이(macOS) |
| `coach/config/` | 설정·규칙·패치 타이밍·말투 별칭(yaml) |
| `coach/app.py` | 진입점과 실행 루프 |

## 추천이 시뮬을 쓰는 방식

- `coach/reco/adapter.py` 가 챔피언 서브클래스·아이템·`Target` 을 직접 만들어 `engine.run_simulation` 을 K=2 로 부른다.
  챔피언 시뮬의 `simulate_*_core_path` 는 레벨·타깃·룬이 고정이라 쓸 수 없다.
- 엔진 지원 챔피언은 어댑터 `CHAMPIONS` 의 10명이다: 애쉬·징크스·유나라·카이사·코르키·이즈리얼·코그모·베인·아지르·진
  (진은 2026-12-15 추가). 트리스타나는 adc_sim 에만 있고 어댑터에는 없다.
- 어댑터는 `simulate_yunara_core_path` · `simulate_kaisa_core_path` · `simulate_jhin_core_path` 와 비트 단위로 같은 DPS 를
  낸다(골든 테스트 `tests/coach/test_reco_adapter.py`).
  챔피언 시뮬의 설정을 그대로 본뜨므로, 어댑터를 고치기 전에 `docs/champions/` 의 그 챔피언 문서를 읽는다.
- 추천 점수는 `receding.score_combo` 를 라이브 상태에 앵커한 것이다. γ 하나가 즉시와 미래의 무게를 정한다.
- **γ 와 순위 규칙은 `adc_sim/settings.py` 를 따른다**: 설정 파일의 `reco.gamma` · `reco.rank_by` 명시값 >
  `RANKING_GAMMA_OVERRIDES` · `RANKING_RULE_OVERRIDES` > 기본값(γ 0.8, mDPG 1차·0.5% 동률이면 score).
  지금 유나라는 γ 0.7 · score 단일이고 나머지는 기본값이다. score 규칙이면 후보 전부를 채점한다.
- "지금 살 것"은 가진 골드 안에서 ΔDPS 가 가장 큰 것이다. 지불액은 **현재 패치 상점가**, mDPG 의 분모는 adc_sim 가격이다.

## 엔진 미지원 챔피언의 통계 추천 (2026-12-15)

계약은 DESIGN §4.1, 스펙 `docs/superpowers/specs/2026-12-15-jhin-and-stats-fallback-design.md` §3.

- 엔진이 모르는 챔피언이면 소환사의 협곡(맵 11, CLASSIC·SWIFTPLAY `[Hypothesis]`·PRACTICETOOL)에서만
  `coach/reco/stats_fallback.py` 가 OP.GG 빌드 순서로 목표·지금 살 것을 고른다. 태그 `[통계]`, mDPG·score 는 NaN 이고
  화면·LLM 으로는 내보내지 않는다(오버레이 `mdpg` null, 요약은 키 없음). 엔진이 아는 챔피언은 OP.GG 를 쓰지 않는다.
- 추천은 `CoachApp.recommendations()` 하나로만 읽는다(오버레이·규칙 변수·LLM 요약·즉답). `AppOptions.stats_reco` 는
  테스트 주입이지 켜고 끄는 설정이 아니다. 끄려면 `--no-reco`(엔진 추천도 꺼진다).
- **네트워크**: `coach/reco/opgg.py` 가 OP.GG 공식 MCP 에 챔피언·포지션·모드·언어·티어·필드 목록·`client_app` 만 보낸다.
  Riot ID·소환사 도구는 쓰지 않는다. 호출은 뒤 스레드에서만(타임아웃 8초), 게임 루프를 막지 않는다.
- **캐시**는 `~/.lolcoach/cache/builds/<패치>/` 에만 쓴다. 저장소에는 응답 픽스처 `tests/coach/fixtures/opgg/` 만 둔다.
- 테스트는 가짜 transport·픽스처로 네트워크 없이 돈다: `tests/coach/test_reco_opgg.py`, `tests/coach/test_reco_stats_fallback.py`.

## 패치와 정적 데이터

- adc_sim 수치는 16.24 기준이다(사용자 승인 2026-12-13). `items_data.PATCH` 가 다르면 코치가 경고한다 —
  **패치를 올릴 때 `PATCH` 도 같이 올린다.**
- 남은 차이(지금 시뮬에 영향 없음): 하위템 카탈로그 일부(티아맷·억겁의 카탈리스트·도란의 투구·룬 나침반), 판금 장화 방어력.
  `python -m coach.data.item_map` 으로 확인한다.
- 새 패치 절차: `python -m coach.data.fetch --build-snapshot` → `python -m coach.threat.build_spell_table` →
  `coach/config/timings.yaml` 점검.
- **DDragon 함정**: 16.24.1 은 전 챔피언의 `attackdamageperlevel` 이 0 이다(데이터 버그) → 스냅샷은 CDragon 챔피언
  레코드를 쓴다. 아이템도 DDragon `stats` 에 치명타 피해·관통이 없어 설명문의 `<stats>` 블록에서 읽는다.

## 플랫폼 (Windows · macOS — 사용자의 실사용 환경은 맥북)

| 부분 | Windows | macOS |
|---|---|---|
| 음성 출력 `coach/io/speech.py` | pyttsx3 | `say` (`voice.tts_engine: auto`) |
| 입력 `coach/io/input.py` | `keyboard`, 기본 핫키 ctrl+alt+space | `pynput`, 기본 핫키 ctrl+shift+space |
| 캡처 `coach/vision/capture.py` | dxcam / mss | Quartz + mss |

- macOS 에서 ⌃Space 와 ⌃⌥Space 는 한/영 전환이라 핫키로 쓰지 않는다(`voice.hotkey: auto`).
- 캡처 좌표와 ROI 는 **캡처 프레임 픽셀**(Retina 배율 반영)이다.
- macOS 의 창 이름·game.cfg 경로·권한 동작은 실기 미확인이다 `[Hypothesis]`.
  테스트 `tests/coach/test_platform_mac.py` 는 가짜 모듈로 Linux 에서도 돈다.

## 음성 입력 · 오버레이 · 채팅 읽기 (2026-12-14, macOS 전용)

다른 OS 이거나 의존성이 없으면 그 기능만 꺼진다. 실게임 확인 전이라 `[Hypothesis]` 가 많다(NEXT §9-1).
스펙 `docs/superpowers/specs/2026-12-14-coach-voice-overlay-design.md`,
계획 `docs/superpowers/plans/2026-12-14-coach-voice-overlay.md`.

- **모듈**: `coach/overlay/`(`state.py` 상태 JSON · `web/` 화면 · `host.py` NSPanel + WKWebView · `layout.py` ·
  `icons.py` · `bundle.py` · `preview.py`), `coach/io/ptt_mouse.py`(옆 버튼 듣기 전용 탭),
  `coach/io/voice_text.py` 와 `coach/config/aliases.yaml`("케틀 노플" 말투), `coach/vision/chat_ocr.py`,
  `coach/agent/usage_ledger.py`(실행 간 비용 장부, 상한 `agent.max_usd_total`).
- **스레드**: 오버레이 모드에서는 메인 스레드가 AppKit 런루프이고 기존 `run()` 이 워커 스레드다(`run_with_overlay`).
  오버레이가 꺼지면 예전 그대로다.
- **게임 모드 함정**: 롤이 맨 앞이면 macOS 게임 모드가 터미널에서 띄운 python 을 백그라운드로 보고 타이머를 8~14Hz,
  WKWebView 를 2.5fps 로 떨어뜨린다. LSUIElement 앱 묶음을 `open` 으로 띄우면 60fps 가 된다.
  그래서 `--live` 는 자기 자신을 앱 묶음(홈의 .lolcoach/LoLCoach.app)으로 다시 띄운다.
  **권한(마이크·입력 모니터링·화면 기록)은 터미널이 아니라 LoLCoach 에 붙는다.**
- **창 레벨**: 롤은 전체 화면이면 `CGShieldingWindowLevel()`, 테두리 없음이면 1000 이다. 오버레이는
  `CGShieldingWindowLevel()+1` 을 **맨 마지막에** 설정한다(`setFloatingPanel_` 이 3 으로 덮어쓴다).
  `CanJoinAllSpaces|FullScreenAuxiliary|Stationary|IgnoresCycle` 을 주면 전체 화면에서도 보인다.
- **클릭 패널**: `NSPanel`(Borderless|NonactivatingPanel)에 key·main 불가와 `acceptsFirstMouse_` 를 주면 포커스를 안 뺏는다.
- **권한 요청 시점**: macOS 는 시작할 때 마이크를 한 번 열고(`probe_microphone`), `--live` 면 화면 기록 권한이 없을 때
  한 번 요청한다(`request_mac_screen_recording`). 대화상자가 게임 위에 뜨지 않게 하려는 것이다.
- **받아쓰기 기본값**: `voice.stt_model: medium` · `voice.stt_device: mps`(실패하면 CPU, macOS 가 아니면 small).
  측정(2026-12-14, M4 Max, 게임 없이, 합성 음성): medium int8 + mps + 그 판 챔피언 힌트 = 문장당 0.40초, 명령 10/10.
  CPU medium 2.68초, CPU small 0.85초(7/10). 힌트가 없으면 1~3/10.

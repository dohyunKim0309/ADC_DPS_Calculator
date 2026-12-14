# 코치 음성 입력 + 게임 위 오버레이 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 마우스 옆 버튼으로 말해서 코치를 조작하고, 게임 화면 위 Porofessor 풍 오버레이(코치 패널 + 클릭 가능한 적 주문 패널)로 숫자를 다시 보게 한다.

**Architecture:** 한 프로그램(`python -m coach`). 오버레이가 켜지면 코치는 LSUIElement 앱 묶음으로 다시 떠서(게임 모드 감속 회피) 메인 스레드에서 AppKit, 워커 스레드에서 기존 폴링 루프를 돌린다. 화면은 `coach/overlay/web/` 의 HTML/JS 가 그리고, 파이썬은 0.5초마다 상태 JSON 을 밀어 넣고 클릭 메시지를 받는다.

**Tech Stack:** Python 3.10(`.venv`), PyObjC(Cocoa·Quartz·WebKit·Vision), WKWebView(HTML/CSS/JS), faster-whisper + sounddevice, anthropic SDK.

**Spec:** `docs/superpowers/specs/2026-12-14-coach-voice-overlay-design.md` (모든 작업자는 계획과 함께 읽는다)

## Global Constraints

- 실행은 항상 repo 루트에서 `.venv/bin/python`. 테스트: `.venv/bin/python -m pytest tests/coach -q`(마이크·게임·네트워크 없이 통과해야 한다).
- macOS 전용 기능(오버레이·마우스 PTT·Vision OCR)은 import 를 함수 안에서 하고, 없으면 `(False, 사유)` 를 돌려 기능만 끈다(기존 `available()` 규약). 다른 플랫폼·테스트에서 import 에러가 나면 안 된다.
- 오버레이 창: `NSPanel`(Borderless|NonactivatingPanel), `canBecomeKeyWindow/MainWindow=False`, 뷰 `acceptsFirstMouse_=True`, `setHidesOnDeactivate_(False)`, 컬렉션 동작 `CanJoinAllSpaces|FullScreenAuxiliary|Stationary|IgnoresCycle`, **레벨 `CGShieldingWindowLevel()+1` 을 맨 마지막에**(`setFloatingPanel_` 이 덮어쓴다).
- 사용자에게 보이는·들리는 문장은 한국어. 새 함수에는 docstring(목적·비자명한 인자·반환), 확인 안 된 가정은 `[Hypothesis]` 주석(AGENTS.md §4, §5-7).
- `adc_sim/` 수정 금지. 기존 반환값·동작은 스펙 §0 이 선언한 두 곳 외에는 바꾸지 않는다(Add Before Replace).
- pi 키(`~/.pi/agent/auth.json`)는 메모리에서만 쓴다 — 출력·로그·파일·테스트 출력 금지. 실제 API 호출은 `claude-haiku-5-5` 만, 비용 장부 상한 10달러.
- 저장소는 공개: 다른 플레이어 이름이 든 녹화·스크린샷을 커밋하지 않는다.
- **파일 소유권**(AGENTS.md §6): 각 작업은 자기 Files 목록만 고친다. 다른 작업 소유 파일이 필요하면 고치지 말고 보고한다.
- **커밋은 컨트롤러가 한다**(병렬 작업의 git index 충돌 방지). 작업자는 커밋하지 않는다. 커밋 메시지에 Co-Authored-By 등 서명 줄을 넣지 않는다(사용자 규칙).

## Review Focus

1. 게임이 없거나(로비·로딩·Live Client 오류) 상태가 비어 있을 때 → 오버레이는 숨고 예외 없이 돈다. (Task 1 `test_state_without_game`, Task 3 `test_should_show_*`)
2. 적 데이터가 이상할 때(강타·순간이동 변형 키, 신속 대전 포지션 `NONE`, 모르는 챔피언 키) → 이름 글자로라도 그려지고 예외 없음. (Task 1 `test_state_odd_enemies`)
3. 저장된 패널 위치가 화면 밖(외장 모니터를 뺐을 때) → 기본 위치로 되돌린다. (Task 3 `test_layout_offscreen_resets`)
4. 받아쓰기가 비었거나 엉뚱하거나 너무 길 때 → 죽지 않고, 짧은 엉뚱한 말은 되묻고, 긴 말은 LLM 질문으로. (Task 4 `test_garbage_and_long_utterances`)
5. 비용 장부 파일이 없거나 깨졌을 때 → 0 에서 시작(깨진 파일은 `.bak` 로 보존), 상한은 계속 지킨다. (Task 5 `test_ledger_corrupt_file`)

## 공유 계약: 오버레이 상태 JSON (Task 1 이 만들고 Task 2·3·7 이 쓴다)

```json
{
  "v": 1,
  "mode": "live",
  "game_time": 872.5,
  "icon_base": "file:///Users/<u>/.lolcoach/icons/16.24.1/",
  "buy": {"target": {"id": 6672, "name": "크라켄 학살자"},
          "now": [{"id": 1043}, {"id": 1042}], "cost": 950, "gold": 1240,
          "affordable": true, "to_complete": 1760, "mdpg": 78.2},
  "timers": [{"key": "cannon", "label": "대포 웨이브", "seconds": 42.0},
             {"key": "dragon", "label": "드래곤 · 화염", "seconds": 95.0},
             {"key": "grubs",  "label": "공허 유충", "seconds": null},
             {"key": "baron",  "label": "내셔 남작", "seconds": 328.0}],
  "alert": {"text": "대포 웨이브 20초 전", "at": 860.0},
  "enemies": [{"id": "riot#id", "champion": "Caitlyn", "name": "케이틀린", "position": "원딜",
               "spells": [{"key": "SummonerFlash", "phase": "cooldown", "remaining": 128.0, "total": 254.2},
                          {"key": "SummonerHeal",  "phase": "ready",    "remaining": 0.0,   "total": 0.0}]}]
}
```
- `buy`·`alert` 는 없으면 `null`. `buy.to_complete` = `max(0, 목표의 남은 조합 비용(보유 하위템 반영) − gold)` — "보유 골드를 다 쓰고도 더 필요한 골드"(시안 문구 "완성까지 1,760g"). `to_complete`·`mdpg` 는 null 가능. 세 번째 타이머 키는 유충이 남아 있으면 `grubs`, 이후 `herald`. 타이머 `seconds`: `null`=모름/해당 없음, `0`=출현.
- 주문 `phase`: `"ready"` | `"cooldown"`(숫자 카운트다운: `remaining`=통찰 있다면 남은 초, `total`=그 쿨) | `"maybe"`(주황 `?`: `remaining`=통찰 없다면 남은 초, `total`=두 쿨의 차).
- 아이콘 경로(웹이 조합): `icon_base + "champion/<Key>.png"`, `"spell/<Key>.png"`, `"item/<id>.png"`. 파일이 없으면 웹은 이름 글자를 그린다.
- 웹 → 파이썬 메시지(`window.webkit.messageHandlers.coach.postMessage`): `{"type":"spell_click","player":<id>,"spell":<key>}`, `{"type":"minimize","panel":"coach"|"spells","value":bool}`.
- 파이썬 → 웹: `window.coach.update(<state JSON>)`, `window.coach.setMinimized(<bool>)`. 머리줄 높이 26px(고정, 호스트가 끌기 영역으로 씀).
- 예시 파일: `tests/coach/fixtures/overlay/state_example.json`(Task 1 이 실제 `overlay_state()` 출력으로 생성).

---

### Task 0: 의존성 설치 (컨트롤러가 직접)

- [ ] `uv pip install --python .venv/bin/python pyobjc-framework-Cocoa pyobjc-framework-Quartz pyobjc-framework-WebKit pyobjc-framework-Vision faster-whisper sounddevice`
- [ ] 확인: `.venv/bin/python -c "import AppKit, Quartz, WebKit, Vision, faster_whisper, sounddevice; print('ok')"` → `ok`
- [ ] 기준선: `.venv/bin/python -m pytest tests/coach -q` → **434 passed**(2026-12-14 측정, 설치 전).

**실행 순서:** Task 0 → Task 1~6 병렬(파일 소유권이 겹치지 않음) → Task 7 → Task 8. 작업마다 Fable 조언자 1명이 검토하고, 통과하면 컨트롤러가 커밋한다.

### Task 1: 상태 JSON + 주문 클릭 규칙

**목표:** 허브에서 공유 계약 JSON 을 만들고, 주문 클릭/재사용 규칙(스펙 §6.3)을 추적기에 넣는다.

**Files:**
- Create: `coach/overlay/__init__.py`, `coach/overlay/state.py`, `tests/coach/fixtures/overlay/state_example.json`
- Modify: `coach/live/spells.py`(추가만), `coach/live/state.py`(`GameState.map_terrain` 추가), `coach/agent/tools.py`(`CoachHub.spell_click` 추가)
- Test: `tests/coach/test_overlay_state.py`, `tests/coach/test_spell_click.py`

**Interfaces:**
- Produces: `overlay_state(hub, *, last_alert=None, mode="live", icon_base="") -> dict` — 공유 계약 그대로.
- Produces: `SummonerSpellTracker.phase(player, spell, now) -> tuple[str, float, float]` → `(phase, remaining, total)`.
- Produces: `SummonerSpellTracker.record_use(player, spell, now, source="user") -> str` → `"used"` | `"reused"`(`maybe` 구간이면 `report_observed_ready(now)` 후 `mark_used`).
- Produces: `SummonerSpellTracker.click(player, spell, now) -> str` → `cooldown` 이면 `undo` 후 `"cancelled"`, 아니면 `record_use`.
- Produces: `CoachHub.spell_click(player: str, spell: str) -> dict` → `{"status": "used"|"reused"|"cancelled"|"unavailable", "label": str}`.
- Produces: `SPELL_SHORT_KO: dict[str, str]`(`coach/live/spells.py`) — `{"SummonerFlash": "플", "SummonerTeleport": "텔", "SummonerDot": "점화", "SummonerHeal": "힐", "SummonerBarrier": "베리어", "SummonerExhaust": "탈진", "SummonerBoost": "정화", "SummonerHaste": "유체화", "SummonerSmite": "강타"}`.
- Produces: `GameState.map_terrain: str = ""`(`gameData.mapTerrain`, 없으면 `""`). 드래곤 라벨 속성은 이것이 `"Default"`/`""` 가 아닐 때만.
- Changes(선언된 동작 변경, 스펙 §6.3): `handle_command` 의 사용 기록은 `mark_used` 대신 `record_use`(음성 "케틀 플"이 `maybe` 구간이면 재사용 추론).
  조회 답은 `phase` 기준 — cooldown: `"케이틀린 점멸 {n}초 남음(통찰이 없으면 {m}초 더)"`(통찰 모를 때만 괄호), maybe: `"이미 돌아왔을 수 있음, 늦어도 {n}초"`.

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_phase_ready_cooldown_maybe`: 영감 트리 있는 적(통찰 모름)에 t=100 점멸 기록 → t=200 `("cooldown", 254.2-100, 254.2)`(±0.5), t=360 `("maybe", 400-260, 300-254.2)`(±0.5), t=401 `("ready", 0, 0)`.
  - `test_click_cancels_during_cooldown`: 기록 직후 `click` → `"cancelled"`, 상태 ready.
  - `test_click_in_maybe_infers_cosmic`: t=100 기록, t=356 `click` → `"reused"`, `cosmic(player) == "assumed_yes"`, 새 기록 `used_at == 356`.
  - `test_state_matches_contract`: `allgamedata_mid_1400.json` 로 만든 허브 → 키 집합·타입이 공유 계약과 같다, `enemies` 5개.
  - `test_state_without_game`: 상태 없는 허브 → `{"v":1, "enemies":[], "timers":[], "buy":None, "alert":None, ...}` 예외 없음.
  - `test_state_odd_enemies`: 포지션 `NONE`, 주문 키 `SummonerSmitePlayerGanker`·`SummonerTeleportUpgrade`, 모르는 챔피언 → 예외 없음, 강타 든 적이 첫 번째·라벨 `""`.
  - `test_voice_query_uses_range`: 통찰 모르는 적 점멸 기록 후 "케틀 플 언제" → 답에 `"통찰이 없으면"` 포함, 영감 트리 없는 적이면 미포함.
- [ ] **Step 2:** `.venv/bin/python -m pytest tests/coach/test_overlay_state.py tests/coach/test_spell_click.py -q` → FAIL(이름 없음)
- [ ] **Step 3:** 위 Interfaces 구현. 구매는 `hub.recos()[0]` 을 `coach.agent.summary._reco` 로, 타이머는 `hub.timers_summary()` 키(`next_cannon_wave_in`, `dragon_spawn_in`, `grubs_spawn_in`/`herald_spawn_in`, `baron_spawn_in`)로, 알림은 `last_alert`(Alert 또는 None)로.
- [ ] **Step 4:** 같은 명령 → PASS, 전체 `pytest tests/coach -q` 통과. 실제 출력으로 `state_example.json` 생성(다른 플레이어 이름 대신 `PlayerN#TEST` 로 치환).

### Task 2: 웹 화면 (HTML/CSS/JS)

**목표:** 시안(스펙 §7.1, 세션 시안 `mock/*.html`)을 공유 계약 데이터로 그리는 두 페이지.

**Files:**
- Create: `coach/overlay/web/overlay.css`, `coach/overlay/web/overlay.js`, `coach/overlay/web/coach.html`, `coach/overlay/web/spells.html`, `coach/overlay/web/preview.html`
- Test: `tests/coach/test_overlay_web.py`

**Interfaces:**
- Consumes: 공유 계약 JSON, `tests/coach/fixtures/overlay/state_example.json`(Task 1 — 없으면 계약 예시로 임시 작성 후 교체).
- Produces: 두 페이지 모두 `window.coach.update(state)`, `window.coach.setMinimized(bool)` 정의. 메시지는 공유 계약대로. 머리줄 26px(로고·제목·게임 시계·오른쪽 끝 최소화 버튼 22px).
- Produces: 5초마다 `{"type":"perf","page":"coach"|"spells","fps":<rAF 초당 횟수>}` 메시지(게임 중 60fps 확인용, 스펙 §11-4).

- [ ] **Step 1: 테스트** `test_pages_define_api`: 두 HTML 이 `overlay.js`·`overlay.css` 를 참조하고, `overlay.js` 에 `window.coach`·`update`·`setMinimized`·`spell_click`·`minimize` 문자열이 있다. `test_preview_uses_fixture`: `preview.html` 이 픽스처를 불러 두 패널을 나란히 그린다(문자열 확인).
- [ ] **Step 2:** 실행 → FAIL
- [ ] **Step 3:** 구현. 갱신 사이에는 JS 가 `remaining` 을 스스로 줄인다(200ms). 시각 규칙: cooldown=어둡게+시계방향 덮개+숫자, ≤30초 청록, `maybe`=주황 `?` + 주황 테두리, 준비 순간 한 번 반짝, 누를 때 `scale(.93)`. 바탕 알파 0.80/0.72(투명도는 CSS 변수 `--panel-alpha` 로 호스트가 조절 가능).
- [ ] **Step 4:** PASS + 육안 확인: `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --screenshot=/tmp/claude-501/preview.png --window-size=520,700 file://$PWD/coach/overlay/web/preview.html` 후 이미지를 열어 시안과 같은 모양인지 확인(컨트롤러가 리뷰 때 다시 봄).

### Task 3: 맥 오버레이 호스트 + 위치 저장 + 아이콘 + 앱 묶음

**목표:** 두 패널을 게임 위에 띄우고(§5 확인 사실 그대로), 상태를 밀어 넣고, 클릭·최소화·끌기를 처리한다. 앱 묶음 재실행 도구를 만든다.

**Files:**
- Create: `coach/overlay/layout.py`, `coach/overlay/icons.py`, `coach/overlay/bundle.py`, `coach/overlay/host.py`, `coach/overlay/preview.py`
  (`coach/overlay/__init__.py` 는 Task 1 소유 — 없을 때도 네임스페이스 패키지로 import 된다)
- Test: `tests/coach/test_overlay_layout.py`, `tests/coach/test_overlay_icons.py`, `tests/coach/test_overlay_bundle.py`, `tests/coach/test_overlay_host_logic.py`

**Interfaces:**
- Consumes: 웹 파일 경로 `coach/overlay/web/{coach,spells}.html`(Task 2), 공유 계약.
- Produces: `PanelLayout.load(path=~/.lolcoach/overlay.json, screens=[(x,y,w,h),...]) -> PanelLayout`, `.get(panel) -> {"x","y","minimized"}`, `.set(panel, **kw)`, `.save()`. 기본: 코치 (36, 상단 16), 주문 패널은 코치 아래 10px.
- Produces: `IconCache(version, root=~/.lolcoach/icons, fetch=None)`, `.base_url() -> str`, `.ensure(kind, key) -> Path | None`(DDragon `https://ddragon.leagueoflegends.com/cdn/<ver>/img/<champion|spell|item>/<key>.png`, 실패 시 None), `.ensure_for_state(state: dict) -> None`(백그라운드 스레드에서 호출 가능).
- Produces: `bundle.BUNDLE_PATH = ~/.lolcoach/LoLCoach.app`, `ensure_bundle(python: str, repo: str) -> Path`(바뀔 때만 다시 쓰고 `codesign -s -` ad-hoc), `relaunch_command(argv: list[str], tty: str) -> list[str]`(→ `["open","-W","-n","--stdin",tty,"--stdout",tty,"--stderr",tty, BUNDLE, "--args", *argv]`), `in_bundle() -> bool`(환경변수 `LOLCOACH_IN_BUNDLE=1`).
- Produces: `should_show(mode: str, game_live: bool, frontmost: str) -> bool`(replay → True, live → `game_live and "league of legends" in frontmost.lower()`).
- Produces: `OverlayHost(on_message: Callable[[dict], None], layout: PanelLayout, icons: IconCache, opacity: float = 0.8)`, `.start()`(메인 스레드), `.push(state: dict)`, `.set_visible(bool)`, `.close()`. 시작 전 맨 앞 앱을 기억했다가, 띄운 뒤 우리가 활성이면 그 앱을 다시 활성화(스펙 §5 함정 3).
- Produces: `python -m coach.overlay.preview [--seconds N]` — 픽스처 상태를 0.5초마다 넣어 두 패널을 띄우는 수동 확인 도구(클릭 메시지는 콘솔에 출력).

- [ ] **Step 1: 테스트** `test_layout_roundtrip`, `test_layout_offscreen_resets`(저장 위치가 어느 화면에도 없으면 기본값), `test_icons_cache_and_offline`(가짜 fetch: 성공 시 파일 생성·재호출 시 fetch 안 함, 실패 시 None), `test_bundle_plist_and_command`(Info.plist 에 `LSUIElement` true·고정 번들 ID, `relaunch_command` 모양), `test_should_show_live_replay`.
- [ ] **Step 2:** 실행 → FAIL
- [ ] **Step 3:** 구현. 끌기는 머리줄 26px 안 mouseDown 을 네이티브 `performWindowDragWithEvent_` 로(최소화 버튼 22px 제외), 이동 끝나면 위치 저장. 코치 패널 본문 클릭 통과·머리줄만 클릭 받기 방식은 작업자 판단(스펙 §9). 최소화는 JS 메시지 → 창 높이를 26px 로 줄이고 저장.
- [ ] **Step 4:** PASS + 수동: `.venv/bin/python -m coach.overlay.preview --seconds 60` 로 두 패널 표시·클릭 로그·끌기·최소화·재실행 시 위치 복원 확인(바탕화면에서. 게임 위 확인은 Task 8).

### Task 4: 음성 입력 — 마우스 PTT, 받아쓰기 보정, 말투·명령

**목표:** 옆 버튼(4번)으로 녹음, 게임 용어 힌트로 받아쓰기, "케틀 노플"을 알아듣고 "오케이, 케틀 노플"로 받기, 즉답 명령(스펙 §6.5).

**Files:**
- Create: `coach/io/ptt_mouse.py`, `coach/io/voice_text.py`, `coach/config/aliases.yaml`, `coach/io/stt_bench.py`
- Modify: `coach/io/input.py`, `coach/io/commands.py`
- Test: `tests/coach/test_voice_text.py`, `tests/coach/test_ptt_mouse.py`, `tests/coach/test_io_commands.py`(추가)

**Interfaces:**
- Consumes: `SPELL_SHORT_KO`(Task 1), 기존 `SummonerSpellTracker.handle_command/set_cosmic`(사용 기록은 Task 1 이 `record_use` 로 바꿔 둔다), 기존 `parse_spell_command`, `CoachHub.recos()/timers_summary()/approve()`.
- Produces: `MouseButtonPTT(button: int = 4, on_press, on_release, enabled_fn=lambda: True)`, `.available() -> (bool, str)`, `.start() -> (bool, str)`, `.stop()`. 듣기 전용 `CGEventTap`(클릭을 가로채지 않음), `enabled_fn()` 이 False 면 무시.
- Produces: `normalize_utterance(text: str, champion_names: list[str]) -> str` — 줄임말→챔피언 이름, "노플/노텔/노점/노힐/노베/노정/노탈/노유"→"<주문> 사용", "플 있음/돌아옴"→돌아옴. `ack_text(heard: str) -> str` → `"오케이, " + heard`. `hint_prompt(champion_names) -> str`(whisper `initial_prompt`).
- Produces: `PushToTalk(..., ptt="mouse4"|<핫키>, hint_fn: Callable[[], str] | None, enabled_fn, model_size="small")` — 기존 인자 유지.
- Produces: `Commands(..., ack: Callable[[str], None] | None = None)` — 새 명령: 통찰 고치기("케틀 통찰 있어/없어"), "조용히"(→ `hub.flags["quiet_until"] = game_time + 60`), "말해"(→ 해제), 즉답("뭐 사"/"용·바론·대포 언제" → LLM 없이 한 문장), "자세히"(→ LLM), 애매하면 되묻기(`hub.flags["pending_confirm"]`, 10초 안 "응/맞아"로 확정). 주문 기록·승인·통찰 고치기는 처리 후 `ack(ack_text(들은 말))`.

- [ ] **Step 1: 테스트**
  - `test_normalize_no_flash`: `normalize_utterance("케틀 노플", ["케이틀린","다리우스"])` 가 `parse_spell_command` 로 (케이틀린, 점멸, 사용)이 된다. "다리 노텔", "카사 노점" 도.
  - `test_ack_text`: `ack_text("케틀 노플") == "오케이, 케틀 노플"`.
  - `test_cosmic_voice`: "케틀 통찰 있어" → `cosmic == "assumed_yes"`.
  - `test_quick_answers_no_llm`: agent=None 에서 "지금 뭐 사?"·"용 언제?" 가 한국어 한 줄을 돌려준다.
  - `test_quiet_and_speak`: "조용히" → `quiet_until == t+60`, "말해" → 해제.
  - `test_garbage_and_long_utterances`: `""`→ 출력 없음, "어어 음" → 되묻는 문장, 40자 넘는 문장 → ask 라우팅.
  - `test_mouse_ptt_fake_quartz`: 가짜 Quartz 로 버튼 4 down/up → on_press/on_release, 버튼 3 무시, `enabled_fn=False` 면 무시.
- [ ] **Step 2:** 실행 → FAIL
- [ ] **Step 3:** 구현. 별칭은 `aliases.yaml`(챔피언 줄임말·주문 말투) 데이터로. 기존 `route` 앞에서 `normalize_utterance` 를 거친다(콘솔 입력도 같은 경로).
- [ ] **Step 4:** PASS + 전체 테스트. `stt_bench`: `say -v Yuna -o` 로 "케틀 노플" 등 10문장을 만들어 16kHz 로 바꾼 뒤 small·medium(int8, CPU)의 문장당 지연·정확도를 재고, 결과 표를 스펙 §6.5 아래 "측정" 줄로 컨트롤러에게 보고(기본 모델 크기를 그 결과로 정한다).

### Task 5: LLM 자격 증명(pi) + 비용 장부

**목표:** pi 키로 Claude 를 쓰고, 실행 간 누적 비용 장부로 10달러 상한을 지킨다(스펙 §6.6).

**Files:**
- Create: `coach/agent/usage_ledger.py`
- Modify: `coach/agent/coach_agent.py`
- Test: `tests/coach/test_usage_ledger.py`, `tests/coach/test_agent_credentials.py`

**Interfaces:**
- Produces: `PRICES: dict[str, tuple[float, float]]`(per 1M: opus-5-5 (4,20), sonnet-5-5 (2,10), haiku-5-5 (0.10,0.50)), `UsageLedger(path=~/.lolcoach/usage.json, cap_usd=10.0)`, `.add(model: str, usage) -> float`(이번 비용, 캐시 쓰기 ×1.25·읽기 ×0.1, 모르는 모델은 가장 비싼 단가), `.total -> float`, `.over_cap -> bool`, `.reset()`.
- Produces: `make_client(timeout=20.0, max_retries=1, credentials="auto", pi_auth_path="~/.pi/agent/auth.json")` → `(client|None, reason)`. `"pi"`: 그 파일의 `anthropic.key`. `"auto"`: 환경/프로필 먼저, 없으면 pi.
- Produces: `CoachAgent(..., ledger: UsageLedger | None = None)` — 응답마다 `ledger.add(response.model, response.usage)`, `over_cap` 이면 `enabled=False`, `disabled_reason="비용 상한 도달"`.

- [ ] **Step 1: 테스트** `test_ledger_prices_and_persist`(Haiku 1000/500 토큰 = $0.00035, 다시 열면 누적 유지), `test_ledger_cap`, `test_ledger_corrupt_file`(깨진 JSON → `.bak` 보존·0 시작), `test_pi_credentials_never_printed`(임시 auth 파일·`capsys` 에 키 문자열 없음, 클라이언트 `api_key` 가 그 값), `test_agent_disables_over_cap`(FakeClient + 상한 0.0001).
- [ ] **Step 2:** 실행 → FAIL
- [ ] **Step 3:** 구현.
- [ ] **Step 4:** PASS + 실제 1회 확인(비용 1센트 미만): `.venv/bin/python -c` 로 `make_client(credentials="pi")` → `claude-haiku-5-5` 에 짧은 질문 1개 → 장부 합계 출력(키는 출력하지 않는다).

### Task 6: 채팅 읽기 (캡처 + Vision OCR)

**목표:** 채팅 영역의 새 줄을 읽어 주문 기록에 반영하고 "다리우스 노플이라고 합니다" 문장을 만든다(스펙 §6.9).

**Files:**
- Create: `coach/vision/chat_ocr.py`
- Test: `tests/coach/test_chat_ocr.py`

**Interfaces:**
- Consumes: `grab_screen(region)`(`coach/vision/capture.py`), `SPELL_SHORT_KO`(Task 1), `SummonerSpellTracker.apply_chat_message(text, state)`(기존).
- Produces: `vision_ocr_lines(img) -> list[str]`(Vision `VNRecognizeTextRequest`, 언어 `["ko-KR","en-US"]`, 정확 모드), `LineDeduper(max_keep=200).feed(lines) -> list[str]`(처음 보는 줄만, 타임스탬프+본문 기준), `ChatReader(region: tuple[int,int,int,int], on_line: Callable[[str], None], *, grab=None, ocr=None, interval=1.0, enabled_fn=lambda: True)`, `.poll_once() -> list[str]`, `.start()`, `.stop()`, `chat_announcement(champion_ko: str, spell_key: str) -> str`(→ `"다리우스 노플이라고 합니다"`).

- [ ] **Step 1: 테스트** `test_dedupe_repeated_frames`(같은 줄이 3프레임 연속 → 한 번), `test_reader_pipeline_fake_ocr`(가짜 grab/ocr → on_line 호출 순서), `test_announcement`, `test_vision_ocr_renders_korean`(darwin+Vision 있을 때만: AppKit 으로 "12:34 다리우스 점멸" 이미지를 그려 OCR → 숫자·"다리우스" 포함, 아니면 skip).
- [ ] **Step 2:** 실행 → FAIL
- [ ] **Step 3:** 구현. 영역 기본값은 1080p 왼쪽 아래 채팅창 추정치로 두고 `[Hypothesis]` 표시(첫 실게임에서 보정, Task 8). 화면 원본은 저장하지 않는다.
- [ ] **Step 4:** PASS + 전체 테스트.

### Task 7: 앱 통합

**목표:** 위 부품을 `CoachApp` 에 연결한다 — 오버레이 모드(메인=AppKit, 워커=폴링), 앱 묶음 재실행, PTT·채팅 읽기 게이트, 받기·즉답·조용히, 비용 장부, 설정·CLI.

**Files:**
- Modify: `coach/app.py`, `coach/config/default.yaml`, `requirements-coach.txt`
- Test: `tests/coach/test_app_overlay.py`

**Interfaces:**
- Consumes: Task 1~6 의 Produces 전부.
- Produces: 설정 키 `overlay.enabled: auto`, `overlay.opacity: 0.8`, `voice.ptt: mouse4`, `voice.stt: auto`, `voice.stt_model: <Task 4 측정 결과>`, `agent.credentials: auto`, `agent.max_usd_total: 10`, `chat.enabled: auto`, `chat.region: [..]`. CLI `--no-overlay`, `--no-chat`, `--llm-model MODEL`.
- Produces: `CoachApp.run_with_overlay(host_factory=None) -> int` — 워커 스레드에서 `run()`, 메인에서 `host.start()`, 0.5초 타이머로 `host.push(overlay_state(...))`·`host.set_visible(should_show(...))`, 메시지 처리(`spell_click` → `hub.spell_click` → 받기 문장, `minimize` → 저장). `host_factory` 로 가짜 호스트 주입(테스트).
- 메시지 `perf` 는 fps < 30 일 때만 `[overlay] fps=…` 로그(앱 묶음이 아닐 때 게임 모드 감속 경고 문구 포함).
- 채팅: `chat.enabled` 면 `ChatReader(region, on_line)` 시작, `enabled_fn` = `should_show`; 새 줄 → `hub.spells.apply_chat_message(line, state)` → 결과가 있으면 `chat_announcement(...)` 를 Alert 로.
- `main()`: live + 오버레이 켬 + darwin + `not in_bundle()` 이면 `ensure_bundle` 후 `relaunch_command(sys.argv[1:], tty)` 실행·종료코드 반환. Ctrl+C 는 앱 묶음 프로세스까지 종료되게.
- 교전 판정에 `hub.flags["quiet_until"] > game_time` 를 더한다. 받기·채팅 알림은 Alert(priority 0, source `"ack"`/`"chat"`, ttl 5)로 발화 큐에.

- [ ] **Step 1: 테스트** `test_overlay_mode_runs_poll_in_worker`(가짜 호스트 + `mini_replay.jsonl.gz`, speed 0: 폴링이 메인이 아닌 스레드, push ≥1, 마지막 상태가 계약 키를 가짐), `test_spell_click_message_records_and_acks`, `test_no_overlay_path_unchanged`(기존 `run()` 경로·자기 점검 줄 유지), `test_quiet_until_suppresses_speech`.
- [ ] **Step 2:** 실행 → FAIL
- [ ] **Step 3:** 구현. 오버레이·PTT·채팅 쪽 예외는 삼키고 `[overlay]`/`[voice]`/`[chat]` 로그만. 자기 점검 줄에 오버레이·PTT·채팅·비용 장부 상태 추가.
- [ ] **Step 4:** PASS + 전체 `pytest tests/coach -q` + 수동: `.venv/bin/python -m coach --replay tests/coach/fixtures/app/full_game_kaisa.jsonl.gz --speed 8 --no-llm` 에서 패널 갱신·클릭 확인.

### Task 8: 실게임 확인 + 문서 (컨트롤러 + 사용자)

- [ ] 사용자와 연습 모드: 스펙 §11-4 확인 목록(전체 화면·테두리 없음, 클릭·포커스, 이동·최소화·복원, 첫 실행 포커스, 게임 중 60fps 로그, 앱 묶음 권한·Ctrl+C).
- [ ] 실제 마이크로 명령 10종(§11-3), 받기 문장 확인.
- [ ] 채팅: 팀원/본인 Tab 클릭 줄이 찍힌 화면 1장으로 한국어 문구·영역 보정(이름은 가림) → `chat.region`·파서 보정(Task 6 파일, 컨트롤러가 수정).
- [ ] Haiku 로 질문 1회, 장부 합계 보고(§11-5).
- [ ] 문서: `docs/coach/README.md`(실행·권한·말투), `docs/coach/DESIGN.md`(오버레이·상태 계약), `CLAUDE.md` §실시간 코치, `docs/coach/NEXT.md`(§2·§3 완료, 전체 화면 전제 정정).

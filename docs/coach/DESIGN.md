# LoL 실시간 원딜 코치 (`coach/`) — 설계 문서

> 상태: v0.5 (2026-12-15, 진 엔진 추천·엔진 미지원 챔피언의 OP.GG 통계 추천 — §4.1, 오버레이 `buy.source` — §9.2, 음성 답 길이 — §9.5).
> v0.4(2026-12-14)는 음성 입력·게임 위 오버레이·채팅 읽기(§9). 사용 안내는 `docs/coach/README.md`. 이 문서가 모듈 간 **인터페이스 계약의 정본**이다.
> 구현 중 계약을 바꿔야 하면 이 문서를 먼저 고치고 변경 사유를 맨 아래 변경 이력에 남긴다.

## 0. 목적과 경계

게임 중 원딜 플레이어 옆에서 "코치"처럼 말해 주는 로컬 프로그램.

- 실시간 아이템 추천: 현재 골드·인벤토리·**적 아이템(Live Client API, 안개 속이면 마지막 관측값일 수 있음 [미확인])** 기준,
  하위템 단위 구매 후보를 "즉시 마지널 DPG ↔ 미래 가치" 블렌드로 순위화. `adc_sim` 엔진 재사용.
- 웨이브/대포 타이밍, 오브젝트 타이머, 소환사 주문 쿨 추적(입력 기반 + 보조 자동 감지).
- 규칙 기반 즉시 알림(예: 용 1분 전 귀환) — 규칙은 YAML, 사용자·LLM 이 의논해 수정.
- 미니맵 인식: 아군·적 챔피언 위치 → 구역 판정.
- LLM 에이전트(Claude API): 상태 스냅샷을 도구로 읽고 음성/텍스트 질의응답, 귀환 브리핑, 규칙 수정 제안.
- 킬각 추정: 내 버스트(엔진) / 적 버스트(근사, [Experimental]).

**경계(사용자와 합의, 2026-12-13)**: 화면에 보이는 정보 + 공식 Live Client Data API 만 쓴다.
게임 메모리 읽기·패킷 분석·입력 자동화는 하지 않는다. Riot 서드파티 정책상 제재 위험은 사용자가 감수.

실행 환경: **사용자 PC — Windows 또는 macOS**(게임과 같은 머신, 2026-12-13 macOS 포팅), Python ≥ 3.10.
플랫폼별 부분은 TTS(pyttsx3 / `say`)·핫키(keyboard / pynput)·캡처(dxcam·mss / Quartz+mss)와, **macOS 전용 기능**
(게임 위 오버레이·마우스 옆 버튼 PTT·채팅 OCR — §9)이다. macOS 전용 기능은 import 를 함수 안에서 하고, 없으면
`(False, 사유)` 로 그 기능만 끈다(다른 플랫폼에서는 예전 동작 그대로). 개발/테스트는 Linux 컨테이너에서
픽스처(녹화된 API 응답·합성 미니맵)로 한다 → **모든 모듈은 게임 없이 테스트 가능해야 한다.**

## 1. 디렉터리

```
coach/
  __init__.py
  config.py            설정 로딩(coach/config/*.yaml + 사용자 오버라이드 ~/.lolcoach/)
  config/
    default.yaml       전역 설정(폴링 주기, LLM 모델, 음성 on/off, 추천 λ/γ …)
    rules.yaml         규칙 엔진 규칙(사용자·LLM 수정 대상)
    timings.yaml       패치 의존 타이밍(웨이브·대포 규칙, 오브젝트 스폰/리스폰) [Hypothesis 태그 포함]
  data/                ← [에이전트 C] 정적 데이터 계층
    fetch.py           DDragon/CDragon 다운로드 → 캐시(coach_data/<ver>/, git 제외)
    static.py          StaticData: 아이템/챔피언/소환사주문 조회 API (아래 §3)
    item_map.py        DDragon item id ↔ adc_sim ITEMS key / ITEM_CATALOG 이름 매핑
    stats.py           챔피언 스탯 계산(레벨 성장 + 아이템) → 적 타깃 스탯
  live/                ← [에이전트 E1]
    client.py          Live Client Data API 폴러(https://127.0.0.1:2999, riotgames.pem)
    state.py           GameState 데이터클래스(§2) + allgamedata JSON 파서
    recorder.py        API 응답 녹화/재생(픽스처·리플레이 테스트용)
    timers.py          웨이브/대포/오브젝트 타이머
    spells.py          소환사 주문 쿨 추적기
    rules.py           YAML 규칙 엔진
  reco/                ← [에이전트 D]
    adapter.py         adc_sim 어댑터: (챔피언, 아이템 목록, 레벨, 타깃) → DPS
    recommender.py     구매 후보 열거 + 점수(§4)
  threat/              ← [에이전트 G] 킬각 (내 버스트 / 적 버스트 근사)
  vision/              ← [에이전트 F] 미니맵 캡처·인식
  agent/               ← [에이전트 E2] LLM 에이전트(도구, 프롬프트, 대화 루프)
  io/                  ← [에이전트 E2] 출력(TTS/콘솔/오버레이), 입력(텍스트 명령, 핫키, STT)
  app.py               ← [에이전트 E2] 메인 루프. 진입점은 `python -m coach --live | --replay <file>`
                         (`--record`, `--no-llm`, `--no-reco`, `--no-vision`, `--text-only`)
  reco/types.py · targets.py · worker.py · variables.py  ← Recommendation 계약, 대표 타깃, 백그라운드 워커,
                         추천 → 규칙 변수
  reco/opgg.py · stats_fallback.py  ← 2026-12-15 엔진 미지원 챔피언: OP.GG 빌드 통계(MCP 클라이언트·캐시)와
                         통계 추천(§4.1). 픽스처 tests/coach/fixtures/opgg/
  threat/api.py · my_burst.py · enemy_burst.py · spell_table.json  ← 킬각(§8)
  overlay/             ← 2026-12-14 게임 위 오버레이(§9, macOS)
    state.py           overlay_state(hub) → 상태 JSON(§9.2, 순수 함수 — 플랫폼 무관)
    web/               coach.html · spells.html · overlay.css · overlay.js(화면 전부) + preview.html · preview_state.js
    host.py            OverlayHost: NSPanel + WKWebView 두 개, 끌기·접기·클릭 게이트, should_show(§6.7)
    layout.py          PanelLayout: 패널 위치·접힘 저장(~/.lolcoach/overlay.json), 화면 밖이면 기본 위치
    icons.py           IconCache: DDragon 챔피언·주문·아이템 아이콘 → ~/.lolcoach/icons/<버전>/
    bundle.py          LoLCoach.app 앱 묶음(LSUIElement) 만들기·서명·open 명령(§9.4)
    preview.py         python -m coach.overlay.preview — 게임 없이 예시 상태로 두 패널 띄우기
  io/ptt_mouse.py      MouseButtonPTT: 마우스 옆 버튼 듣기 전용 CGEventTap(§9.5)
  io/voice_text.py     받아쓰기 보정(말투 "케틀 노플" → 명령), whisper 힌트, 받기 문장
  io/stt_bench.py      python -m coach.io.stt_bench — 받아쓰기 모델·장치별 지연·정확도 측정
  config/aliases.yaml  챔피언 줄임말·"노+주문"·명령 어휘(데이터)
  agent/usage_ledger.py 실행 간 누적 LLM 비용 장부(§9.7)
  vision/chat_ocr.py   채팅 영역 캡처 + macOS Vision 문자 인식 → 적 주문 줄(§9.6)
tests/coach/           각 모듈 테스트(픽스처: tests/coach/fixtures/)
docs/coach/            설계·조사 문서
```

**파일 소유권**(AGENTS.md §6): 위 [에이전트 X] 표기 디렉터리는 그 에이전트만 수정한다.
`adc_sim/` 은 **읽기 전용**(재사용만). 수정이 꼭 필요하면 코디네이터에게 보고만 한다.

## 2. GameState (live/state.py) — 모든 모듈의 공통 입력

```python
@dataclass(frozen=True)
class ItemSlot:  id: int; name: str; count: int; slot: int
@dataclass(frozen=True)
class PlayerState:
    riot_id: str; champion: str            # championName(표시명) 그대로
    champion_key: str | None               # DDragon id(예 "KaiSa") — StaticData 로 해석
    team: str                              # "ORDER" | "CHAOS"
    is_ally: bool; is_me: bool
    position: str                          # "TOP"|"JUNGLE"|"MIDDLE"|"BOTTOM"|"UTILITY"|""
    rune_trees: tuple = (); skin_id: int = 0   # skin_id 는 미니맵 아이콘 선택용
    level: int; items: tuple[ItemSlot, ...]
    summoner_spells: tuple[str, str]       # 안정 키(예 "SummonerFlash"); 표시명은 summoner_spell_names
    summoner_spell_names: tuple[str, str]  # displayName(클라 언어)
    keystone: str | None
    kills: int; deaths: int; assists: int; cs: int
    is_dead: bool; respawn_timer: float
@dataclass(frozen=True)
class ActivePlayerState:
    riot_id: str; level: int; current_gold: float
    stats: dict[str, float]                # championStats 원본 키
    abilities: dict[str, int]              # {"Q":lvl,...}
    full_runes: dict                       # 원본
    current_health: float; max_health: float   # championStats 에서 꺼낸 타입 필드
    resource_value: float; resource_max: float
```
**적의 골드·체력은 API 에 없다.** 적 스탯은 레벨+아이템으로 *계산*하고(data/stats.py), 적 골드는 아이템
가치로 *추정*한다. 관전/리플레이에서는 `me` 가 None 일 수 있다(`GameState.me: ActivePlayerState | None`).
```python
@dataclass(frozen=True)
class GameEvent: id: int; name: str; time: float; data: dict
@dataclass(frozen=True)
class GameState:
    game_time: float; game_mode: str; map_number: int
    me: ActivePlayerState; players: tuple[PlayerState, ...]
    events: tuple[GameEvent, ...]
    schema_version: int = 1
    # 편의: allies(), enemies(), me_player(), by_position(team, pos)
```

이벤트 버스: `app.py` 가 상태 스냅샷마다 `on_state(state)` 를 각 구독자(rules, spells, timers,
recommender 트리거, agent 브리핑)에 전달한다. 구독자는 `list[Alert]` 를 돌려준다.

```python
@dataclass(frozen=True)
class Alert:
    key: str               # 중복 억제 키
    text: str              # 한국어 음성 문장
    priority: int          # 0=긴급 … 3=정보 (LLM 은 0 을 낼 수 없다)
    created_at: float      # 게임 시간(초)
    ttl: float = 5.0       # created_at + ttl 이 지나면 말하지 않음
    source: str = ""       # "rules"|"spells"|"reco"|"vision"|"agent"
    interruptible: bool = True
    dedupe_window: float = 30.0
```
**동기/비동기 구분**: rules·timers·spells 는 `on_state` 에서 동기로 `list[Alert]` 를 반환한다.
reco·agent·vision 은 **비동기 생산자**로, 자기 스레드/프로세스에서 일하고 결과를 큐에 넣는다
(폴링 루프를 막지 않는다).
(`Alert` 는 `coach/live/state.py` 에 둔다.)

## 3. StaticData (data/static.py) 계약

```python
sd = StaticData.load(version="latest" | "16.24.1", lang="ko_KR")   # 캐시 없으면 fetch
sd.version
sd.item(id) -> ItemInfo(id, name, gold_total, gold_base, purchasable, from_ids, into_ids,
                        stats: dict[str,float] (adc_sim STAT_KEYS 로 정규화), tags, maps_ok_sr: bool)
sd.items_sr() -> list[ItemInfo]                 # 소환사의 협곡 구매 가능
sd.recipe_cost(target_id, owned_ids) -> int     # 보유 하위템 반영 실제 지불액
sd.champion(key_or_name) -> ChampInfo(key, name_ko, name_en, base stats + per-level, spells…)
sd.summoner(name) -> SpellInfo(key, name, cooldown)
sd.adc_key(item_id) -> str | None               # adc_sim ITEMS 키(시뮬 모델된 완성템)
# recipe_cost 의 owned 는 멀티셋(롱소드 2개 등)이고 소비된다. 모델된 아이템의 부분 보유 상태 열거는
# reco 가 adc_sim.data.recipe_states 를 직접 쓴다. 버전은 게임 세션마다 고정하고,
# DDragon 패치와 items_data.py 기준 패치가 다르면 경고한다.
sd.catalog_name(item_id) -> str | None          # adc_sim ITEM_CATALOG 이름(하위템/재료)
```
성장 공식은 `adc_sim.growth` 와 동일해야 한다(같은 곡선 재사용).

## 4. 추천 점수 (reco/) — 사용자 요구: "최대 DPG 와 미래 가치 사이 적절한 지점"

상태 S = 내 인벤토리(완성템 + 하위템). 행동 a = 지금 골드로 살 수 있는 구매(하위템/완성/조합 완성).

- `D(S)` = adc_sim 엔진 DPS. 타깃 = **실제 적 5명의 계산된 스탯**(data/stats.py)의 가중 혼합
  (기본: 적 원딜·미드 = 딜러 가중, 탑·정글 = 앞라인 가중; 설정 `reco.target_weights`).
- 즉시 가치 `m_now(a) = (D(S+a) − D(S)) / (cost(a)/1000)`.
- 미래 가치 `F(a)` = a 이후 최적 연속 경로의 할인 합(저장소 receding-horizon 증분식과 같은 규약,
  γ = `settings.RANKING_GAMMA_OVERRIDES` 또는 `reco.gamma`).
- ~~λ 블렌드~~ (v0.2 폐기: m_now 와 F 의 단위가 달라 λ 가 의미 있는 손잡이가 아님).
  **최종 `score(x) = h(x) + √γ·m_full(x) + γ·V(S+x)`** = 저장소 `receding.score_combo` 를 라이브 상태에 앵커한 것
  (h = x 로 가는 하프 스텝, m_full = 완성 스텝, V = 이후 2개 완성템 룩어헤드). γ=0 이면 하프 스텝 mDPG 만 남는다.
  "즉시 ↔ 미래" 손잡이는 **γ 하나**(0 = 순수 즉시 mDPG, 1 = 무할인). 우선순위: `reco.gamma`(사용자 설정)
  > `settings.RANKING_GAMMA_OVERRIDES` > `settings.DEFAULT_DISCOUNT_GAMMA`.
  순위 규칙은 챔피언별 저장소 설정을 따른다: 기본 **1차 mDPG_now, 0.5% 이내 동률이면 score**, 유나라는
  **score 하나**(2026-12-14 확정, 유나라 리포트와 같은 규칙). 우선순위는 γ 와 같다: `reco.rank_by`(사용자 설정,
  `"mdpg"`|`"score"`) > `settings.RANKING_RULE_OVERRIDES` > `settings.DEFAULT_RANKING_RULE`. 배포 기본값은
  `rank_by: null`(저장소 설정을 따름). score 규칙이면 score 를 후보 전부에 계산한다(mDPG 상위 `score_top` 가지치기 없음).
- 미래 호라이즌: 현재 목표 이후 **완성템 2개**까지만(라이브 타깃이 계속 바뀌므로).
- 하위템: (a) 목표 완성템 x 를 순위대로 고르고 (b) x 의 `partial_states` 중 현재 보유의 상위집합이면서
  **현재 패치 상점가로** 살 수 있는 것 중 **DPS 증가량(절대값) 최대**(동률이면 싼 쪽)를 "지금 살 것"으로 낸다.
  (v0.2 의 "스텝 mDPG 최대"는 1850G 보유 시 단검 250G 만 권하는 과소 지출을 낳아 v0.3 에서 바꿨다.)
  지불액·잔액은 상점가, mDPG 분모는 adc_sim 가격(골든 정합); 두 가격 차 > 50G 면 `[근사]`.
- 칸 수: 기본 6 + 26.1 원딜 퀘스트 완료 후 신발 전용 칸(`quest_boots_slot`, 조사 문서 §4). 경로 밖 하위템은 추천하지 않는다.
  "저축" 의사 행동(m=0)도 후보에 둔다.
- 윤탈/마나무네 스택: 구매 시각 추적으로 추정, 불가하면 저장소 가정 사용 + `[가정]` 태그.
- 도란 판매는 6칸이 찼을 때만. 신발은 DPG 순위에서 제외(이속 미모델), 타이밍만 규칙으로.
- 미모델 아이템: `create_catalog_item(allow_unsupported=True)` 스탯 근사 + `[근사]`. 엔진 미지원 챔피언(어댑터
  `CHAMPIONS` 10종 — 애쉬·징크스·유나라·카이사·코르키·이즈리얼·코그모·베인·아지르·진 — 밖)은 조용히 다른 챔피언으로
  대체하지 않는다. 소환사의 협곡이면 OP.GG 통계 추천(§4.1, 태그 `[통계]`)으로 바꾸고, 아니면 자기 점검에 "미지원"을 명시한다.
  진은 2026-12-15 에 추가했다(어댑터 골든 = `simulate_jhin_core_path` 와 비트 단위 일치, 유나라·카이사와 같은 규약).
- 타깃 혼합: 적 5명을 내 피해 유형 기준 EHP 로 정렬해 **최대 3개 대표 타깃**(가장 단단/중간/가장 무른)으로
  압축, 기본 가중 0.5/0.3/0.2, 14분 전에는 라인 상대(적 원딜+서폿) 쪽으로 이동. 설정 가능.
- `reco/adapter.py` 는 챔피언별 `simulate_*_core_path` 를 쓰지 않는다(레벨·타깃·룬이 하드코딩됨).
  `Champion` + 아이템 + `Target` 을 직접 만들어 `engine.run_simulation(respawn_to_full_kills=2)` 호출.
- 연산: (아이템 멀티셋, 레벨, 양자화 타깃[HP 100, 저항 5 단위]) 메모이즈, 상태 변화 시 **백그라운드 프로세스**
  (게임 FPS 보호, 낮은 우선순위)에서 선계산, 상점 열 때는 조회만. 예산 초과 시 남은 후보는 score 없이
  mDPG 순 + `[partial]`(score 규칙이면 그 후보들은 score 를 낸 후보 뒤).
- 골든 테스트: 라이브 상태 = 저장소 코어 티어와 같으면 `receding.solve` 의 첫 선택을 재현해야 한다.

```python
@dataclass(frozen=True)
class Recommendation:            # coach/reco/types.py
    target_item_id: int; target_name: str
    buy_now_ids: tuple[int, ...]  # 지금 살 하위템/완성템(빈 튜플 = 저축)
    buy_now_cost: int; gold_after: int
    mdpg_now: float; score: float
    dps_now: float; dps_after: float
    per_target: dict[str, float]  # 대표 타깃별 ΔDPS%
    defense: dict | None          # 방어 열: Δ생존시간(초)/1000g 등
    tags: tuple[str, ...]         # "[근사]" "[가정]" "[partial]" "[미지원]" "[통계]"(§4.1)
    reason: str                   # 한국어 한 줄 근거
    # 계약 밖 보조 필드(기본값 있음, 기존 생성자 호출과 호환): target_key, buy_now_names, sell_ids, step_mdpg,
    # stale: bool = False — 통계 추천([통계])이 지난 패치 캐시 자료로 만든 것(2026-12-15, 오버레이 buy.stale)
```
- 방어 선택지: 공격과 **한 숫자로 합치지 않는다.** 두 열로 표시: `ΔDPS%/1000g` 와
  `Δ생존시간(초)/1000g`(threat 모듈의 상위 위협 피해 기준, 적 피해 유형 가중은 적 아이템 AD/AP 골드×레벨).
- 모델 밖 아이템(adc_sim 미지원)은 "스탯만" 근사 또는 제외하고 **표시에 [근사] 태그**.
- 시간 예산: 상점 진입·골드 임계·아이템 변화 시에만 계산, 결과 캐시. 목표 < 3초(Windows 일반 PC).

## 4.1 엔진 미지원 챔피언의 통계 추천 (reco/opgg.py · reco/stats_fallback.py, 2026-12-15)

계기·결정은 스펙 `docs/superpowers/specs/2026-12-15-jhin-and-stats-fallback-design.md` §3, 작업 분할은 계획
`docs/superpowers/plans/2026-12-15-jhin-and-stats-fallback.md`. 엔진이 아는 챔피언은 지금 그대로 시뮬 추천이고 통계를 쓰지 않는다.
통계 추천은 엔진과 **별개의 구현**이다(목표 아이템이 adc_sim 에 없을 수 있어 DPS 를 계산하지 않는다).

**전환과 읽기(app.py)**
- `CoachApp._feed_reco` 가 `input_from_state` 에서 `UnsupportedChampion` 을 받으면 엔진 추천을 끄고(`_reco_disabled`)
  `_start_stats` 로 **판마다 한 번** 바꾼다. 판정 `stats_fallback.is_sr_mode(game_mode, map_number)` = 맵 11 이고 gameMode 가
  `CLASSIC`·`SWIFTPLAY`·`PRACTICETOOL`(대소문자 무시) [Hypothesis: 신속 대전의 gameMode 표기 = `SWIFTPLAY`, 실게임 미확인].
  그 밖(칼바람 맵 12, URF 등)이면 아이템 추천이 꺼진 채로 남는다 — 자기 점검 '챔피언' 줄 "엔진 미지원 — 이 모드는 통계 추천
  없음", 터미널 `[app] 아이템 추천 끔: … (gameMode, 맵 N)`. 추천은 빈 목록이 아니라 `[미지원]` 한 줄
  "이 모드는 통계 추천을 하지 않아요 (gameMode)"(`stats_fallback.mode_off_reason`)라 오버레이 `buy.source` "none" + 그 문장,
  즉답도 그 문장이다. `StatsReco` 를 시작하지 못하면(예외) '챔피언' 줄이 "통계 추천 시작 실패(예외 이름)"로 바뀌고 추천은
  "통계 추천을 시작하지 못했어요" 한 줄이다. 추천이 꺼져 있으면(`--no-reco`, 정적 데이터 없음) 통계 추천도 없다.
- **새 게임**(최종 리뷰 C1, 2026-12-15): `CoachApp._maybe_new_game` 이 `on_state` 맨 앞에서 내 챔피언 키가 바뀌었거나 게임
  시간이 30초(`NEW_GAME_REWIND_S`, `CoachAgent.on_state` 와 같은 규칙) 넘게 되감기면 엔진 추천 끔·통계 모드·`stats_reco`
  (다음 판은 새 객체)·`[미지원]` 이유 줄·챔피언 확인·구매 시각·자기 점검 '챔피언' 줄을 되돌린다. 한 실행에서 판을 여러 번 해도
  앞 판 챔피언의 OP.GG 빌드가 남지 않는다.
- **추천 접근자는 `CoachApp.recommendations()` 하나**다(허브 `reco_get` → 오버레이·LLM 요약·`recommend_items`·"지금 뭐 사?",
  그리고 규칙 변수). 통계 모드면 `stats_reco.recommendations(내 보유 아이템 id 멀티셋, 지금 골드)`, 아니면 엔진 워커
  `latest()`(오류·없음이면 []). 블로킹 없음 — 폴링·오버레이·명령·LLM 스레드가 함께 부른다.
- `AppOptions.stats_reco` 는 **테스트용 주입**(`ensure`/`recommendations` 를 가진 가짜, 네트워크 없이)이다. None(기본)이면
  앱이 판마다 새 `StatsReco(sd)` 를 만든다(주입값은 판이 바뀌어도 같은 객체). 켜고 끄는 설정 키가 아니다 — 통계 추천만 끄는
  설정은 없다.

**`StatsReco(sd, *, client=None, cache_root=None, loader=opgg.load_build, clock=time.monotonic)`** — 챔피언 한 명(한 판)용
- `.ensure(champion_key, live_position, game_mode, map_number) -> bool`: 협곡이면 처음 한 번 데몬 스레드
  `coach-stats-reco` 에서 로더를 부른다(시작했으면 True). 포지션은 Live Client 값 그대로 — 빈 값(연습 모드)이면 로더가 고른다.
  이미 시작했으면 `.retry_if_due()` 와 같다(다른 챔피언 인자는 무시).
- `.retry_if_due() -> bool`: 로드가 실패했고(None·예외) 마지막 실패에서 `RETRY_DELAY_S`(60초, `clock` 기준) 지났고 다시 받은
  횟수가 `RETRY_MAX`(3) 미만이면 다시 받기를 뒤 스레드로 시작한다(True). 앱은 통계 모드에서 `on_state` 마다 부른다
  (`_retry_stats`, 이 메서드가 없는 대역은 건너뜀).
- `.recommendations(owned_ids, gold) -> list[Recommendation]`(최대 한 줄): 로드 전 [], 로드 실패(다시 받는 중 포함) = `[미지원]`
  한 줄 `NO_DATA_REASON`("이 챔피언은 추천 데이터가 없어요"), 순서의 항목을 다 가졌으면 `[미지원]` 한 줄 `BUILD_DONE_REASON`
  ("통계 빌드를 다 갖췄어요"). 빈 목록은 "아직 받는 중"일 때뿐이다.
- `.status`(사람이 읽는 한 줄, 챔피언 키 포함), `.wait(timeout)`(테스트·진단용, 게임 루프에서는 부르지 않는다).

**데이터 `opgg.load_build(champion_key, live_position, sd, *, client, cache_root, now) -> BuildStats | None`** — 예외를 내지 않는다.
- OP.GG 공식 MCP(`https://mcp-api.op.gg/mcp`, 키 없음, Streamable HTTP, 표준 라이브러리 urllib). `OpggClient` 는
  `initialize` → `notifications/initialized` → 도구 호출(JSON-RPC 메서드 tools/call), 세션 id·`MCP-Protocol-Version` 헤더,
  세션 404 면 한 번 다시 연결, 요청 타임아웃 8초(`DEFAULT_TIMEOUT_S`). 서버가 멈추면 최악 약 32초(요청 4개 × 8초) — 그래서
  뒤 스레드에서만 부른다.
- 도구 `lol_get_champion_analysis`: game_mode `ranked`, lang `ko_KR`, tier `emerald_plus`(op.gg 사이트 기본. 2026-12-15 실호출:
  tier 를 빼도 같은 표본이었다), `desired_output_fields`(시작템·신발·코어·4~6번째·최종 인벤토리·요약·트렌드), `client_app`.
  포지션이 빈 값·NONE 이면 `lol_list_lane_meta_champions`(position all)에서 그 챔피언의 `play` 최다 레인을 쓴다.
- **보내는 것**: 챔피언·포지션·모드·언어·티어·필드 목록·`client_app`("lolcoach/1.0")뿐. 소환사 계열 도구와 Riot ID 는 쓰지 않는다.
- 응답은 압축 텍스트(`class X: f1,f2` 헤더 줄 + 생성자 식 하나) → `parse_compact`. 생성자 인자는 **그 클래스 헤더의 필드 순서**로
  붙는다(요청한 필드 순서가 아니다 — 진 응답에서 첫 목록은 `last_items`, `fourth_items` 는 그다음).
- 캐시: `~/.lolcoach/cache/builds/<패치>/<CHAMP>_<position>.json`(패치 = `sd.version` 앞 두 자리, 예 `16.24/JHIN_adc.json`),
  레인 메타는 같은 폴더 `_lane_meta.json`. (챔피언, 포지션, 패치)마다 한 번 받는다. 저장은 임시 파일 + 바꿔 끼우기,
  아이템 id 는 불러올 때마다 지금 스냅샷으로 다시 거른다(없는 id 는 버림). 저장소에는 픽스처(`tests/coach/fixtures/opgg/`)만 둔다.
- 패치 첫날: 받은 자료의 OP.GG 버전(`trends.pick.version`)이 폴더 패치와 다르면 임시로 본다 — 받은 지 12시간
  (`PROVISIONAL_REFETCH_S`)이 지나면 다시 받고, 실패하면 예전 파일을 그대로 쓴다. 버전이 맞는 캐시는 다시 받지 않는다.
- 실패: 네트워크·해석 실패 → 더 낮은 패치 폴더의 같은 파일(`stale=True`) → 없으면 None. 받지 못한 응답은 저장하지 않는다.
- `BuildStats(champion_key, position, version, core, boots, starter, later, sample, win_rate, fetched_at, stale)` — `later` 는
  4·5·6번째 순번(`fourth_items`·`fifth_items`·`sixth_items`)마다 후보 id(응답 순서 = 인기순).
- [Hypothesis] 약관: OP.GG 약관은 자동 수집을 금지하지만 MCP 서버가 앱 연동을 전제한다고 보고, 개인·저빈도(패치당 챔피언·포지션
  1회)로만 쓴다. 지역 구분 인자가 없어 전 지역 집계로 보인다.

**추천 규칙 `recommend_from_build(build, owned_ids, gold, sd) -> Recommendation | None`**
- 순서 = [코어1, 신발 1순위, 코어2, 코어3, 그다음 4·5·6번째 순번마다 "아직 없고 앞에서 고르지 않은 첫 후보"].
  신발을 코어 1개 뒤에 두는 것은 [Hypothesis](OP.GG 통계에 신발의 구매 순번이 없다).
- 목표 = 순서에서 처음으로 아직 없는 항목. **신발 완료** = 그 id 를 가졌거나, 장화(1001)를 **어느 깊이에서든** 재료로 쓰는
  다른 신발(2단·3단, `components_closure`)을 가졌을 때. 장화만 있으면 완료가 아니다.
- 지금 살 것 = 목표의 남은 지불액(`sd.recipe_cost`, 현재 패치 상점가·보유 하위템 반영) ≤ 골드면 목표 자체. 아니면 목표 조합
  트리에서 보유로 채워지지 않은 노드(보유 배정은 `recipe_purchase` 와 같은 위에서부터·멀티셋 규칙) 중 지금 골드로 살 수 있는
  가장 비싼 것(같으면 트리에서 먼저 나온 것). 없으면 저축(빈 튜플, 0).
- 필드: `mdpg_now`·`score` = NaN(계산 안 함, 기존 `[미지원]` 과 같은 표기), `dps_*` = 0, `per_target` = {}, `tags` = `("[통계]",)`
  (`TAG_STATS`), `reason` = "미스 포츈: 엔진 미지원 — 통계 추천(OP.GG 16.24, adc, 표본 180,746판, 승률 50%)"(챔피언 이름은
  스냅샷 한국어 이름, 없으면 키. 낡은 캐시면 뒤에
  " (지난 패치 자료)"), `stale` = 낡은 캐시 여부, `buy_now_names` = 스냅샷 이름.
- **NaN 은 밖으로 내보내지 않는다**: `coach.agent.summary._reco` 가 NaN·inf 인 mdpg·score 키를 빼고(LLM 요약·`recommend_items`
  결과), 오버레이는 `mdpg: null`(§9.2). 프롬프트 태그 범례에 `[통계]`(DPS 계산 아님, "통계로는"이라고 밝힘). "지금 뭐 사?" 즉답은
  "통계로는 …"으로 시작하고, `[미지원]` 한 줄이면 그 이유 문장("이 챔피언은 추천 데이터가 없어요")을 말한다.
- 알려진 한계(미룸): 변신 아이템(무라마나 3042·대천사의 포옹 3040·종말의 겨울 3121)을 원래 아이템 보유로 치지 않는다.
  칸이 다 찬 경우(7번째 아이템)를 따로 처리하지 않아 다음 후보를 계속 가리킬 수 있다.

## 5. 규칙 엔진 (live/rules.py)

YAML 규칙 = `{id, enabled, when: <식>, say: <템플릿>, priority, cooldown}`. 식은 **안전한 미니 DSL**
(eval 금지): 비교/논리 연산 + 화이트리스트 변수(`game_time`, `gold`, `dragon_spawn_in`,
`baron_spawn_in`, `next_cannon_wave_in`, `my_hp_pct`, `enemy_jungle_last_seen_zone` …).
예: `id: dragon_recall, when: "dragon_spawn_in <= 60 and dragon_spawn_in > 45", say: "용 1분 전입니다. 지금 귀환하세요."`
LLM 은 `propose_rule_change` 도구로 diff 를 제안 → 사용자 승인 시에만 저장(`rules.yaml` 백업 후).

## 6. LLM 에이전트 (agent/)

- 2층 구조: 빠른 층(규칙·타이머·인식, 즉시 TTS) / 느린 층(LLM, 이벤트 기반 호출).
- Claude Messages API(anthropic SDK) + 클라이언트 도구, 로컬에서 루프 실행(실시간·로컬 상태 때문).
  모델 기본 `claude-opus-5-5`(설정 가능), 지연 줄이려 effort 기본 `low`, 시스템 프롬프트+도구 캐시.
- 호출 시점(이벤트 기반, 틱마다 호출 금지): 사용자 발화/텍스트, 사망(부활 대기), 귀환·상점 브리핑,
  오브젝트 5분 전 계획. 규칙·타이머는 LLM 없이 말한다.
- 상태 요약(~600 토큰 JSON)은 도구가 아니라 **캐시된 접두부 뒤에 주입**한다. 시스템 프롬프트에 시각을 넣지 않는다.
- 도구: `recommend_items`, `get_timers`, `get_spell_status`, `mark_spell_used`(유일한 상태 변경, 멱등·취소 가능),
  `estimate_kill`, `list_rules`, `propose_rule_change`(검증된 diff + 지난 리플레이 드라이런 결과 반환).
- 제한: 도구 루프 3회, max_tokens ~400, 최근 6턴 유지, 게임당 호출 예산. `tool_choice: auto` + `strict: true`,
  `stop_reason == "refusal"` 처리. 스트리밍 + 첫 문장부터 TTS. 지연 목표: 질문 ≤2초, 브리핑 ≤5초.
- LLM 금지: 숫자 직접 계산, rules.yaml 직접 쓰기, 우선순위 0 알림, 교전 중 발화.
- 입력: 콘솔 텍스트 + 푸시투토크. 2026-12-14 부터 macOS 는 마우스 옆 버튼 + 한국어 받아쓰기가 기본이고(§9.5),
  즉답 명령("지금 뭐 사?", "용 언제?")은 LLM 을 거치지 않는다. 받아쓰기는 게임 소리와 섞이면 정확도가 낮을 수 있다.
- 자격 증명·비용: `agent.credentials`(auto|env|pi), 실행 간 누적 비용 장부와 상한(§9.7).
- 원칙: 숫자는 도구 결과만 인용(환각 금지), 답은 짧게(음성 평소 2~3문장, 교전 중이라고 알리면 한 문장 — 시스템 프롬프트
  `coach/agent/prompts.py`, 음성 질문 힌트는 §9.5), 게임 중엔 결정을 대신 내리기보다 근거와 함께 권고.

## 7. 미니맵 (vision/)

**선택 기능**: 모든 소비자는 vision 결과가 `None` 이어도 동작해야 한다(실제 화면 정확도는 사용자 PC 에서
보정 전까지 미검증 — [Experimental]).

캡처(Windows: dxcam/mss, macOS: Quartz 창 찾기 + mss — ROI 는 Retina 배율을 반영한 창 기준 **픽셀**) → 아이콘 검출 → 10명 후보 템플릿 매칭(DDragon 초상화) →
미니맵 좌표 → 맵 좌표(0~14870) → 구역 판정. 개발·테스트는 **DDragon 맵 이미지 + 초상화로 합성한
미니맵**으로 한다. 조사 결과는 `docs/coach/research.md`.

## 5.1 규칙 변수 제공자
`coach.live.rules.KNOWN_VARIABLES` 가 정본이다. 타이머·주문·게임 상태는 live 가 직접 계산하고,
reco(`coach.reco.variables.rule_variables`: `can_complete_item`, `reco_target_name`, `reco_buy_now_name` …),
threat(`most_dangerous_enemy`, `enemy_combo_pct_max`, `enemy_danger_count`, 게임 5초 간격 스로틀),
vision(`enemy_jungle_last_seen_zone`, `enemy_jungle_seen_ago`, `enemies_near_bot` …)은 앱이 `extra` 로 넘긴다.
값이 없으면 None/False 이고 그 조건은 거짓이 된다.

## 6.1 자동 브리핑 트리거(구현)
- 사망 전이 → 부활 대기 브리핑. **간격 제한(60초) 예외**(부활 대기가 가장 좋은 발화 시간).
- 용/바론까지 남은 시간이 `objective_lead`(300초) 창에 **들어오는 순간** 1회(위에서 내려오며 지나는 경우와
  처치 직후 리스폰 타이머가 창 안에서 시작하는 경우 모두). **기본 꺼짐**(`agent.briefings.objective: false`, 사용자 결정
  2026-12-14 "직전에 알려주면 충분") — 규칙 알림("용 1분 전" 등)은 그대로.
- API 에 상점/귀환 신호가 없어 상점 브리핑은 `/shop`·핫키·사망 시점뿐이다(자동 귀환 감지는 미해결 과제).
- 대화 기록은 텍스트만 유지(사고·도구 블록 미재전송), 마지막 반복은 `tool_choice` 없이 텍스트 답을 강제.

## 8. 킬각 (threat/)
- v1 정식: **내 버스트 vs 적 EHP**(엔진 첫 N초 피해, 적 스탯은 계산값).
- 적 버스트 → 내가 죽는가: [Experimental]. 평타 DPS(계산 스탯) + 데이터로 수치를 확보한 스킬만 근사,
  확보 못 한 챔피언은 "미지원"을 명시한다.
- API: `estimate_kill(state, target, direction="me_vs"|"vs_me"|"both")`, `threat_summary`, `rule_variables`.
- "N초 안 피해"는 adc_sim 을 고치지 않고 Target.current_hp 프로퍼티 후킹 + 인스턴스 시계로 잰다(K=1).
- 스킬 계수: CDragon bin + DDragon 툴팁에서 추출한 `threat/spell_table.json`(피해 스킬 522/563 파싱),
  재생성 `python -m coach.threat.build_spell_table`. 판정: 콤보/내 체력 ≥100% 위험, ≥60% 주의.

## 9. 음성 입력 + 게임 위 오버레이 + 채팅 읽기 (2026-12-14, macOS)

설계 근거·결정은 스펙 `docs/superpowers/specs/2026-12-14-coach-voice-overlay-design.md`, 작업 분할은 계획
`docs/superpowers/plans/2026-12-14-coach-voice-overlay.md`. 이 절은 그 결과로 생긴 **모듈 계약**만 적는다.

### 9.1 오버레이 모듈 (`coach/overlay/`)

| 모듈 | 계약 |
|---|---|
| `state.py` | `overlay_state(hub, *, last_alert=None, mode="live", icon_base="") -> dict` — §9.2 JSON. 순수 함수(읽기만), 칸(buy/timers/alert/enemies)별 예외를 삼키고 그 칸만 비운다. 게임 없음 → `buy/alert` None, 목록 빈 값. NaN/inf 없음 |
| `web/` | `coach.html`(코치 패널 290×256) · `spells.html`(적 주문 패널 140×272) — 크기는 `<meta name="coach-panel-size">`. 공용 `overlay.css`·`overlay.js`. 모양은 전부 웹이 맡고 파이썬은 데이터만 넣는다. 200ms 자체 틱으로 남은 시간을 줄이고, DOM 은 구조가 바뀔 때만 다시 만든다. 클릭은 예상 모양을 먼저 보인다(호스트 확인 또는 1.5초까지). 같은 주문 칸을 300ms 안에 다시 누르면 무시. 저축 추천(`buy.now` 빈 목록)은 "골드 모으기". 통계 추천·데이터 없음 표시는 `buy.source`(§9.2) |
| `host.py` | `OverlayHost(on_message, layout, icons, opacity=0.8)`: `.call_every(interval, fn)`(start 전에 등록) · `.start()`(메인 스레드, close 까지 블록) · `.push(state)` · `.set_visible(bool)` · `.close()`(push/set_visible/close 는 아무 스레드에서). `should_show(mode, game_live, frontmost)`(리플레이 = 항상, 실게임 = 진행 중 + 맨 앞 앱 이름에 "league of legends"). `OverlayHost.available()` = (bool, 사유) |
| `layout.py` | `PanelLayout.load(path=~/.lolcoach/overlay.json, screens=…)` · `.get/.set/.save/.fit`. 좌표 = 전역 좌상단 원점 포인트. 머리줄 잡는 점이 어느 화면에도 없으면 그 패널만 기본 위치(36,16)/(36,282) |
| `icons.py` | `IconCache(version, root=~/.lolcoach/icons)`: `.base_url()`, `.ensure(kind, key) -> Path|None`, `.ensure_for_state(state)`(뒤 스레드). PNG 확인·키 화이트리스트·실패 키 재시도 간격 |
| `bundle.py` | `ensure_bundle(python, repo, say=)`(실행 파일 = 인터프리터 복사본 + `pyvenv.cfg` + venv `.pth`; 입력이 바뀔 때만 다시 쓰고 `--identifier local.lolcoach.coach` 로 ad-hoc 서명, 다시 만들면 권한 안내 한 줄; 서명 표시는 쓰기 전·서명 실패 시 지워 다음 실행이 다시 서명), `bundle_changes(python)`(쓰지 않는 dry-run, [] = 그대로), `relaunch_command(argv, tty, repo=)` = `open -W -n -g --env …(LOLCOACH_IN_BUNDLE·LOLCOACH_REPO·PYTHONPATH·PYTHONUNBUFFERED·PYTHONIOENCODING + LOLCOACH_*/ANTHROPIC_*) --stdin/--stdout/--stderr <tty> <BUNDLE> --args -u -m coach …`, `redact_command`, `in_bundle()`. 번들 ID `local.lolcoach.coach`, Info.plist `CFBundleExecutable=LoLCoach`·`LSUIElement`·`NSMicrophoneUsageDescription` |
| `preview.py` | `python -m coach.overlay.preview [--seconds N] [--state P] [--opacity F]` — 픽스처 상태로 두 패널, 클릭 규칙 흉내 |

창 설정(스펙 §5 실측): `NSPanel`(Borderless|NonactivatingPanel), `canBecomeKeyWindow/MainWindow=False`, 뷰
`acceptsFirstMouse_=True`, `setHidesOnDeactivate_(False)`, 컬렉션 동작 `CanJoinAllSpaces|FullScreenAuxiliary|Stationary|IgnoresCycle`,
**레벨 `CGShieldingWindowLevel()+1` 을 맨 마지막에**(`setFloatingPanel_` 이 레벨을 3 으로 덮어쓴다). 롤 창 레벨은 전체 화면 =
`CGShieldingWindowLevel()`, 테두리 없음 = 1000 이라 shield+1 이면 **두 모드 모두** 위에 뜬다. 레벨은 비동기로 반영되므로
0.6초 뒤 한 번 확인한다. 띄우기 직전 맨 앞 앱을 기억했다가 우리가 활성이 되면 그 앱을 다시 활성화한다(포커스 보호).
코치 패널은 30Hz 로 커서를 보고 머리줄(위 26px) 위일 때만 클릭을 받는다(본문은 클릭 통과). 끌기는 머리줄(오른쪽 22px
접기 버튼 제외) 위 투명 뷰의 `performWindowDragWithEvent_`. 주문 패널 높이는 적 행 수에 맞춘다(빈 영역이 게임 클릭을 막지 않게).
웹 파일은 `~/.lolcoach/overlay-web/` 로 복사하고 WKWebView 읽기 허용은 `~/.lolcoach` 하나로 좁힌다(홈·`~/.pi` 를 열지 않음).

### 9.2 상태 JSON 계약 (파이썬 ↔ 웹, v1)

```json
{
  "v": 1,
  "mode": "live",
  "game_time": 872.5,
  "icon_base": "file:///Users/<u>/.lolcoach/icons/16.24.1/",
  "buy": {"target": {"id": 6672, "name": "크라켄 학살자"},
          "now": [{"id": 1043}, {"id": 1042}], "cost": 950, "gold": 1240,
          "affordable": true, "to_complete": 1760, "mdpg": 78.2,
          "source": "engine", "stale": false, "reason": ""},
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
- `buy`·`alert` 는 없으면 `null`. `buy.now` 가 빈 목록이면 저축 추천(`cost` 0). `buy.to_complete` = `max(0, 목표의 남은 조합 비용
  (보유 하위템 반영) − gold)` — "보유 골드를 다 쓰고도 더 필요한 골드"("완성까지 1,760g"). `to_complete`·`mdpg` 는 null 가능.
  세 번째 타이머 키는 유충이 남아 있으면 `grubs`, 이후 `herald`. 타이머 `seconds`: `null` = 모름/해당 없음, `0` = 출현.
  드래곤 속성은 알 때만 라벨에 붙는다(`GameState.map_terrain` = `gameData.mapTerrain`, "Default"/없음이면 "드래곤"만).
- `buy.source`(2026-12-15, 늘 있음): `"engine"` = 엔진 추천 | `"stats"` = 1위가 태그 `[통계]`(§4.1) — `mdpg` 는 **항상 null**,
  웹은 mDPG 자리에 "통계 · OP.GG"(`stale` 이면 "통계 · OP.GG (지난 패치)") | `"none"` = 추천 데이터 없음(1위가 `[미지원]` 이거나
  목표 id·이름이 둘 다 없음) — 살 것을 지어내지 않는다: `target` {-1, ""}, `now` [], `cost` 0, `affordable` false,
  `to_complete`·`mdpg` null, 웹은 아이템 칸·"골드 모으기" 대신 `reason` 한 줄(넘치면 말줄임, 비면 "추천 데이터가 없어요").
  `buy.stale`(bool) 은 `source` 가 stats 일 때만 참일 수 있다(`Recommendation.stale`). `buy.reason`(str) 은 `source` 가 none 일 때
  추천기 근거, 그 밖에는 "". 웹은 `source` 가 없으면 engine 으로 본다(미리보기 상태 호환).
- 주문 `phase`: `"ready"` | `"cooldown"`(숫자 카운트다운: `remaining` = 통찰 있다면 남은 초, `total` = 그 쿨) | `"maybe"`(주황 `?`:
  `remaining` = 통찰 없다면 남은 초, `total` = 두 쿨의 차). 계산은 `SummonerSpellTracker.phase(player, spell, now)`.
- 아이콘 경로(웹이 조합): `icon_base + "champion/<Key>.png"`, `"spell/<Key>.png"`, `"item/<id>.png"`. 파일이 없으면 이름 글자.
- 웹 → 파이썬(`window.webkit.messageHandlers.coach.postMessage`): `{"type":"spell_click","player":<id>,"spell":<key>}`,
  `{"type":"minimize","panel":"coach"|"spells","value":bool}`, `{"type":"perf","page":…,"fps":…}`(5초마다). 호스트가 `panel` 을 붙여 넘긴다.
- 파이썬 → 웹: `window.coach.update(<state JSON>)`, `window.coach.setMinimized(<bool>)`(메시지를 되돌려 보내지 않음).
  머리줄 높이 26px 고정(호스트가 끌기 영역으로 쓴다).
- 예시: `tests/coach/fixtures/overlay/state_example.json`(실제 `overlay_state()` 출력). 웹 렌더 테스트는 헤드리스 크롬이 있을 때만 돈다.
- 주문 클릭 규칙(`SummonerSpellTracker.click` → `CoachHub.spell_click(player, spell) -> {"status","label"}`): ready → 사용 기록,
  cooldown → 취소(undo), maybe → `report_observed_ready` 로 통찰 추론 후 새 사용("reused"). 음성 "케틀 플"이 maybe 구간에 와도 같다.

### 9.3 스레드 모델 (오버레이 모드)

| 스레드 | 하는 일 |
|---|---|
| **메인** = AppKit 런루프 | `OverlayHost.start()`. 0.5초 타이머 `_overlay_tick`: `should_show` → `set_visible`, 보이면 `push(overlay_state(…))`. 웹 메시지(`on_overlay_message`): 주문 클릭 → 허브 → 바로 push(말 대답 없음 — 2026-12-14 사용자 결정, 받기는 음성만). 예외는 삼키고 `[overlay]` 로그 |
| `coach-poll` | 기존 `run()`: 폴 → `hub.set_state` → 동기 구독자(timers·spells·rules) → 발화 큐. 리플레이 끝·`/quit` 이면 `host.close()`. 호스트가 닫히면(Ctrl+C·종료 Apple Event) `stop_event` → 최대 5초 join |
| `coach-mouse-ptt` | 옆 버튼 듣기 전용 탭(전용 CFRunLoop). 누름 → 녹음 시작(sounddevice 콜백 스레드), 뗌 → 받아쓰기 스레드 → `Commands.handle_voice`(RLock 으로 콘솔·음성·오버레이 직렬화). `enabled_fn = _should_show`(0.5초 캐시) |
| `chat-ocr` | 1초마다(보일 때만) 캡처 → Vision → 새 줄 → `on_chat_line` |
| `coach-speech` | 발화 큐(우선순위·TTL·교전 억제). 받기·채팅 소식은 priority 0 이라 교전 중에도 말한다. 음성 질문의 답은 priority 1 + 교전 억제 통과(`through_fight`) |
| 그 밖 | `coach-console-input`, `coach-agent`(LLM), `coach-stt-warmup`(모델 미리 올리기), `coach-mic-probe`(시작 때 마이크 확인), 추천 워커(별도 프로세스) |

오버레이가 꺼지면(비 macOS, `--no-overlay`, 리플레이 배속 0, 테스트) `run()` 이 지금처럼 메인 스레드에서 돈다.
주문 추적기는 메인(클릭, 허브 락)·폴·입력·채팅 스레드가 함께 고친다 — 공통 락 하나는 없고 `on_state` 가 목록 사본을 돌아
위험은 낮다고 본다. PTT·채팅 스레드의 맨 앞 앱 조회는 캐시(0.5초)로 줄였다 [Hypothesis: 비메인 스레드 조회 안전].

### 9.4 게임 모드 함정과 앱 묶음

- **발견**(2026-12-14 시험 창): 롤이 맨 앞이면 macOS 게임 모드(`gamepolicyd`)가 터미널에서 띄운 python
  (`anon<python3.10>`)을 백그라운드로 취급해 **파이썬 타이머 60 → 8~14Hz, WKWebView 60 → 2.5fps**. `NSProcessInfo` 활동
  선언으로는 풀리지 않았다.
- **해결**: LSUIElement `.app` 묶음을 `open`(LaunchServices)으로 실행하면 `app<…>` 로 분류되어 같은 조건에서 60Hz/60fps.
  `python -m coach --live`(오버레이 켬, macOS, tty 있음)는 `~/.lolcoach/LoLCoach.app` 으로 자기 자신을 다시 띄운다
  (`_relaunch_in_bundle`).
- **실행 파일 = 인터프리터 복사본**(2026-12-14 수정): 처음엔 sh 스크립트가 `.venv` python 을 exec 했는데, 그러면 도는
  이미지가 uv python(ad-hoc linker-signed, 식별자 `-`)이라 TCC 가 LoLCoach 가 아닌 python 의 신원으로 권한을 봤다 —
  입력 모니터링에 LoLCoach 를 켜도 묶음 안 `IOHIDCheckAccess(ListenEvent)` = 1(거부), 옆 버튼 탭에 이벤트가 안 왔다
  (`lsappinfo`: `executable path=.venv/bin/python`, `originalExecutablePath=…/MacOS/run`). 자식 python 을 띄우는 런처는
  자식이 `anon<python3.10>` 이라 게임 모드 감속(함정 4)을 받으므로 쓸 수 없다. 그래서 `Contents/MacOS/LoLCoach` 에 진짜
  인터프리터 바이너리(`.venv/bin/python` 링크를 따라간 uv 파일 — 정적 링크라 복사만으로 돈다)를 복사하고 묶음 전체를
  `codesign --force --sign - --identifier local.lolcoach.coach` 로 서명한다(`codesign -dv` → `Identifier=local.lolcoach.coach`).
  venv 연결은 `Contents/pyvenv.cfg`(home = 진짜 인터프리터 폴더, sys.prefix = `Contents`) + `Contents/lib/pythonX.Y/
  site-packages/lolcoach-venv.pth`(`site.addsitedir(<.venv site-packages>)`). site-packages 를 묶음 밖 심볼릭 링크로 두면
  `codesign --verify --strict` 가 "invalid destination for symbolic link" 로 거부해서 .pth 를 쓴다. `Contents/` 바로 아래
  파일은 codesign 이 중첩 코드로 보므로 pyvenv.cfg 를 먼저 따로 서명한다. 다시 만들기 판단은 `Contents/Resources/
  lolcoach-bundle.json`(묶음 구조 판·인터프리터 경로·sha256) + 설정 파일 바이트 비교 — 다시 서명하면 cdhash 가 바뀌어
  권한을 잊으므로 바뀔 때만, 그때 터미널에 한 줄 알린다. site-packages 경로는 realpath 로 맞추고 `MacOS/.DS_Store` 는
  변경으로 보지 않는다(필요 없는 다시 서명 방지). 서명 표시(`_CodeSignature/CodeResources`)는 첫 변경을 쓰기 전과
  서명 실패 때 지운다 — 끊기거나 실패해도 '서명됨'으로 고착되지 않고 다음 실행이 서명만 다시 한다. 묶음 안 설정은 `--env`(`LOLCOACH_IN_BUNDLE=1`·`LOLCOACH_REPO`·
  `PYTHONPATH`=저장소·`PYTHONUNBUFFERED`·`PYTHONIOENCODING`)로 넘기고, LaunchServices 로 뜬 앱의 작업 폴더가 `/` 라
  `main()` 이 시작하자마자 `LOLCOACH_REPO` 로 chdir 한다(`_enter_repo_in_bundle`). 확인: 묶음 프로세스 ppid 1, 실행 파일 =
  묶음의 `LoLCoach`, `NSRunningApplication` 실행 경로도 같다. 추천 워커(spawn)는 묶음 바이너리의 자식으로 돌며 앱으로
  등록되지 않는다.
- 터미널 입출력은 `open -W --stdin/--stdout/--stderr <tty>` 로 잇는다(바탕화면에서 확인). `-g` 로 앞으로 가져오지 않는다.
  앱은 터미널 환경을 물려받지 않아 `LOLCOACH_*`·`ANTHROPIC_*` 만 `--env` 로 넘긴다(값은 `ps` 에 보임, 출력은 `redact_command`).
- 종료(`_run_bundle`): 부모가 SIGINT·SIGHUP·SIGTERM 을 받거나 `open` 이 신호로 죽으면 새로 띄운 묶음 인스턴스에
  `terminate()`(8초 뒤 `forceTerminate`, 두 번째 신호면 바로). 시작 전 남아 있는 인스턴스도 끈다. 묶음 안에서는 콘솔 EOF 에 멈춘다.
- [Hypothesis] 묶음이 게임 중에도 `app<…>` 로 분류된다(인터프리터 복사본으로 바꾼 뒤에도 LaunchServices 가 띄운 앱 프로세스 자체라 같다고 본다) / 경로·서명이 같으면 TCC 권한이 유지된다 / 새 서명에 입력 모니터링을 허용하면 `IOHIDCheckAccess` = 0 이 된다 — 실게임·사용자 허용 뒤 확인 전.

### 9.5 음성 입력 (`io/ptt_mouse.py`, `io/input.py`, `io/voice_text.py`, `io/commands.py`)

- `MouseButtonPTT(button=4, on_press, on_release, enabled_fn)` — `kCGEventTapOptionListenOnly`(클릭을 가로채지 않음),
  OtherMouseDown/Up 만. 켜져 있을 때 누른 버튼의 뗌은 꺼진 뒤라도 전달한다. 탭을 못 만들면 앱이 키보드 핫키로 물러난다.
- `PushToTalk(..., ptt, hint_fn, enabled_fn, model_size, stt_device, on_device_fallback, mic_check)` — `mic_check=True`(앱)면
  STT 녹음 경로가 켜질 때 `probe_microphone()` 으로 마이크를 한 번 열었다 닫는다(macOS 권한 대화상자를 게임 전에 — 앱은 macOS 에서만
  켠다, 다른 OS 는 예전처럼 첫 누름에 처음 연다). 결과
  `ok|denied|no_device|error` 를 자기 점검 '입력' 줄에. [Hypothesis] macOS 는 권한이 없거나 대화상자 대기 중이면 오류 없이 0 만 준다.
- `STT(model_size, device)` — faster-whisper, `device="mps"` 가 로드·받아쓰기 중 실패하면 같은 모델을 CPU int8 로 다시 올리고
  한 번 알린다. 기본 `medium` + `mps`(macOS), 다른 OS 는 `auto` + (직접 정하지 않았으면) `small`. 첫 누름 전에 미리 올린다.
- 측정(2026-12-14, M4 Max, 게임 없이, 합성 음성 10문장, `python -m coach.io.stt_bench`): medium+mps+힌트 0.40초/문장 명령 10/10,
  medium CPU 2.68초, small CPU 0.85초 7/10, 힌트 없으면 1~3/10.
- 보정: `voice_text.hint_prompt(그 판 챔피언)` → whisper `initial_prompt`. `normalize_utterance`/`interpret_utterance` 가
  "노+주문"·줄임말·유사 이름을 `parse_spell_command` 가 읽는 문장으로 바꾸고, 확신 없는 부분은 되묻는다. 데이터는 `config/aliases.yaml`.
- `Commands(..., ack=…)` 라우팅 종류: 주문 기록·돌아옴·조회, `cosmic`("통찰 있어/없어/몰라" → `set_cosmic`), `quick`(즉답: 구매·
  용·바론·대포·유충·전령·아타칸 — LLM 없이), `detail`(LLM), `quiet`(`hub.flags["quiet_until"]` = 지금+60초) / `speak`(삭제),
  `undo`, 승인/거절(받은 뒤 적용), `unclear`(되묻기). 40자 넘는 말은 바로 LLM. 받기 = Alert(priority 0, source `ack`, ttl 5).
  (선언된 동작 변경: "지금 뭐 사?"가 LLM 대신 즉답.)
- 음성 대답 보장(첫 실게임 시험 2026-12-14, 옆 버튼 말에 아무 반응이 없었다): 받아쓴 말은 `Commands.handle_voice` —
  콘솔(`handle`)과 같은 경로 + 음성 전용 규칙(이 판에 없는 대상 "케틀은 이 판에 없어요", 양 팀 같은 챔피언 팀 되묻기
  `pending_confirm` choose + `teams`; 짧은 비명령 말 되묻기는 두 번째 시험 뒤 폐지 — 아래) + 끝에 말한 대답이 없고 LLM 에도
  안 넘겼으면 한 번 말한다(정확히 한 번). 명령까지 못 간 누름은 `PushToTalk(on_feedback=_ack)`: 빈 받아쓰기(무음 =
  최대 음량 < `SILENT_PEAK` [Hypothesis] → 마이크 안내, 아니면 되묻기)·0.3초 미만·녹음 시작/STT 실패. 콘솔은 예전 그대로.
- 두 번째 실게임 시험 뒤(2026-12-14, 사용자 결정, 세션 로그 coach-20261214-213352):
  · TTS 목소리 자동 선택(`speech.pick_say_voice`): `voice.tts_voice` 가 null 이면 설치된 ko_* 중 Premium > Enhanced(향상됨) > Yuna
    > 그 밖(같은 등급은 이름순), 장난감 목소리(Eddy·Flo·Grandma·Grandpa·Reed·Rocko·Sandy·Shelley) 제외. 명시 이름이 이긴다
    (`say -v` 인자 하나로, 공백·괄호 그대로). 압축 목소리뿐이면 자기 점검 '출력' 줄에 내려받기 안내.
  · 받아쓰기 보정(`voice_text.jamo_similarity` = 자모 가중 편집 거리, 비슷한 소리 반값): 명령의 빈 자리(대상·주문)만
    그 판 어휘(챔피언·그 판 줄임말·포지션·주문·"노+주문", 팀 말은 높은 확신만)로 채우고 바꾼 문장이 명령으로 읽힐 때만 받는다
    (`_fill_slots`). `Interpretation.confidence` ≥ `FUZZY_HIGH`(0.85) 면 조용히 적용, 그 아래(≥ `FUZZY_MEDIUM` 0.6,
    한글 두 음절 이하 말은 ≥ `FUZZY_SHORT_MIN` 0.75)면 주문·통찰 명령(조회 포함)을 고친 뜻으로 되묻는다("카서스 탈진이요?").
    고친 문장에 모르는 말이 남으면 받지 않는다("정말 점멸 아깝다"). 의문사·흔한 부사(누구·이제·정말…)는 아는 말.
    대상·주문을 둘 다 추정했으면 중간 확신으로 낮춘다. [Hypothesis] 문턱값.
  · "<말>은 이 판에 없어요" 는 그 말이 진짜 챔피언 이름·줄임말(`voice_text.is_champion_word` — 스냅샷 전 챔피언 + 별칭표)일
    때만. 그 밖에 주문 말이 든 말("지금 점멸 써도 돼?")은 명령이 아니다 → LLM.
  · 받기: 이름·줄임말로 지목 + 보정 없음 → 들은 말 그대로, 포지션·보정 → "<챔피언> 노<짧은 주문>"/"<챔피언> <주문> 있음"
    (우리 팀은 "우리 "). `Commands._ack_spell`.
  · 명령이 아닌 짧은 말은 LLM 으로(예전 `VOICE_SHORT_LEN` 되묻기 규칙은 쓰지 않음). 군말·잡음·빈 소리만 `unclear`.
  · 음성 질문 빠른 길: `Commands` 가 `agent.ask_voice` → `Trigger("voice")`(사용자 질문, 자동 브리핑 예산 밖) → 별도 워커
    `coach-agent-voice`·큐. `voice_needs_tools`(규칙·킬각 단어 [Hypothesis])가 아니면 호출 1번(tool_choice none, 도구·시스템은
    그대로 보내 캐시 접두부 유지), Haiku 면 `thinking: disabled`, 요청 타임아웃 `voice_timeout`(8초)·재시도 없음, 턴 마감
    `voice_deadline`(15초, 감시 타이머가 스트림을 닫는다 — SSE 핑만 오는 스트림 대비), 요청 끝에 답 길이 힌트(2026-12-15
    사용자 결정): **교전 중**(`hub.flags["fight"]` — 교전 감지·`/fight on`·"조용히" 60초 동안 참)이면 `VOICE_HINT_FIGHT`
    ("교전 중이니 한 문장으로 짧게"), 아니면 `VOICE_HINT`("2~3문장으로"). 힌트는 그 턴의 마지막 사용자 블록에만 붙고
    system·tools(캐시 접두부)와 대화 기록에는 들어가지 않는다(`CoachAgent._user_content`). 시스템 프롬프트도 같은 규칙이다
    (평소 2~3문장, 사용자 턴이 교전 중이라고 알리면 한 문장 — `coach/agent/prompts.py`). 사고 끄기는 Haiku + effort
    low~high 일 때만. 답 Alert priority 1(콘솔 답 2, 자동 3), **교전 억제 통과**
    (`SpeechQueue.push(through_fight=True)`, 사용자 결정 — 우선순위 0 은 아님). 자동 브리핑·규칙 알림·콘솔 답은 예전 교전 규칙.
  · 진단: `CoachAgent(timing_log=…)` → `[agent] 응답 시간(음성|질문|자동 …): 대기 · 첫 문장 · 끝 · 호출 · 도구`,
    `SpeechQueue(log=…)` → `[speech] 코치 답변이 n초 기다린 뒤 말함(교전 억제 · 앞 발화 · 그 밖)`, TTL 로 버린 답, 15초 넘게 걸린 발화.
  · `stt_bench --record`(내 목소리 20문장 → `~/.lolcoach/voice_clips/` WAV + labels.jsonl) / `--clips DIR`(medium vs
    large-v3-turbo, mps, 문장당 지연·명령 정확도[보정 뒤, 되묻고 맞힌 수 따로]).
- 단계 로그(한 번 시험으로 끊긴 곳을 짚게): 탭 `[voice] 버튼 눌림`(무시면 `— 무시: 게임 아님/롤이 맨 앞 아님(맨 앞: …)`),
  `[voice] 녹음 n.n초, 최대 음량 x`, `[voice] 받아쓰기 '…' (n.n초, 장치)`(빈 것도), `[voice] STT 실패`, 시작 때
  `[voice] 마우스 탭 생성됨/실패` + `ptt_mouse.input_monitoring_access()`(IOKit `IOHIDCheckAccess(ListenEvent)`, 허용이 아니면
  `IOHIDRequestAccess` 한 번 — 결과는 값과 함께 '입력' 줄에). 누름 소리 `PressCue`(NSSound "Tink", `voice.ptt_cue`).
- 세션 로그(`app.SessionLog`, `--live` 만): `AppOptions.print_fn` 을 tee 해 `~/.lolcoach/logs/coach-YYYYMMDD-HHMMSS.log`
  (권한 600, 최근 10개)에 시각 머리와 함께 남긴다. `sk-ant-…` 모양과 이름에 KEY·TOKEN·SECRET 등이 든 환경 변수 값은 `***`.

### 9.6 채팅 읽기 (`vision/chat_ocr.py`) [Experimental]

- `ChatReader(region, on_line, *, grab, ocr, interval=1.0, enabled_fn)` — 캡처(`capture.grab_screen`) → `vision_ocr_lines`
  (Vision `VNRecognizeTextRequest`, ko-KR·en-US, 정확 모드) → `clean_ocr_line` → `LineDeduper`(타임스탬프+본문) → `on_line`.
  예외는 삼키고 같은 오류는 한 번만 로그. 화면 원본은 저장하지 않는다. `available()` = Vision + 화면 기록 권한(묻지 않고 확인만).
- 권한 요청: 캡처는 게임 중에만 돌므로, 앱이 `--live` + macOS 로 시작할 때 `capture.request_mac_screen_recording()` 으로
  `CGPreflightScreenCaptureAccess()` 를 보고 False 면 `CGRequestScreenCaptureAccess()` 를 한 번 불러 대화상자를 게임 전에 띄운다.
  요청했으면 이번 실행은 채팅 읽기를 끄고 자기 점검에 '허용 뒤 다시 켜기'를 찍는다(macOS 는 다시 켜야 적용). 리플레이는 요청하지 않는다.
- 앱(`CoachApp.on_chat_line`): 줄 앞 타임스탬프(`chat_line_game_time`)가 지금 게임 시각 기준 −2초(미래 허용) ~ +30초 과거일 때만
  `apply_chat_message(now=그 줄의 시각)`. [Hypothesis] 채팅 타임스탬프 = 게임 시계.
- 알림 규칙(스펙 §6.9 "이미 기록한 것과 같으면 조용히"): 그 주문이 **이미 쿨 중으로 기록돼 있고** 채팅의 복귀 시각이 지금
  기록보다 3초 넘게 늦지 않으면 시각만 고치고 말하지 않는다. 기록 없음·이미 돌아옴·채팅이 3초 넘게 늦음(다시 썼다)일 때만
  "다리우스 노플이라고 합니다"(priority 0, ttl 5). 한국어 문구·채팅창 위치(`chat.region`)는 실게임 보정 전 [Hypothesis].
- 진단: `python -m coach.vision.chat_ocr --region L T W H [--upscale k]`(읽은 줄·시간 출력, 다른 플레이어 이름이 보일 수 있음).

### 9.7 LLM 자격 증명·비용 장부

- `make_client(credentials="auto"|"env"|"pi")`: auto = 환경 변수·`ant auth login` 먼저, 없으면 pi 키(`~/.pi/agent/auth.json` 의
  `anthropic.key` → `anthropic.Anthropic(api_key=…)`). 키는 메모리에만 두고 사유 문구에도 넣지 않는다.
- `UsageLedger(path=~/.lolcoach/usage.json, cap_usd=agent.max_usd_total)`: 응답 `usage` 로 달러를 계산(응답 `model` 기준 단가,
  모르는 모델은 가장 비싼 단가)해 실행 간 누적한다. 깨진 파일은 `.bak` 로 보존하고 0 에서 시작. 상한에 닿으면 에이전트가 꺼지고
  자기 점검·오버레이 알림 줄에 표시. 초기화 `python -m coach --reset-usage`. `--llm-model` 이 설정 모델을 덮는다.

## 변경 이력
- 2026-12-13 v0.1 초안.
- 2026-12-13 v0.2 설계 검토 반영: λ 블렌드 → γ 단일 손잡이 score, Recommendation 계약, Alert 필드,
  동기/비동기 생산자 구분, GameState 필드 보강, LLM 호출·제한 정책, vision 선택 기능화, threat 범위.
- 2026-12-13 v0.3 구현 반영: score 식을 score_combo 그대로 명시, 지금 살 것 = 골드 안 ΔDPS 최대 + 상점가,
  7번째(퀘스트 신발) 칸, 규칙 변수 제공자(§5.1), 자동 브리핑 트리거(§6.1), threat API(§8), 진입점 `python -m coach`,
  적 아이템은 마지막 관측값일 수 있음.
- 2026-12-14 v0.4 음성 입력 + 게임 위 오버레이 + 채팅 읽기(§9, 스펙 `docs/superpowers/specs/2026-12-14-coach-voice-overlay-design.md`):
  `coach/overlay/` 패키지와 상태 JSON 계약(§9.2), 오버레이 모드 스레드 구조(메인 = AppKit, 폴링 = 워커, §9.3), 게임 모드 감속을
  피하는 LoLCoach 앱 묶음 재실행(§9.4), 마우스 옆 버튼 PTT·받아쓰기 보정·즉답 명령·시작 때 마이크 확인(§9.5), 채팅 OCR 과
  "이미 쿨 중이면 조용히" 규칙(§9.6), pi 자격 증명·실행 간 비용 장부(§9.7). 선언된 동작 변경 2건: 통찰 범위 표시·발화(§9.2 phase),
  "지금 뭐 사?" 즉답(§9.5). 새 의존성은 macOS 표시가 붙은 선택 설치(`requirements-coach.txt`).
- 2026-12-14 순위 규칙을 챔피언별 저장소 설정(`settings.RANKING_RULE_OVERRIDES`)으로: 유나라 = score 단일(리포트와 일치),
  나머지 = mDPG 1차 유지. `reco.rank_by` 기본값 `"mdpg"` → `null`(저장소 설정을 따름), 명시값은 그대로 우선(§4).
- 2026-12-15 v0.5 진 + 통계 추천(스펙 `docs/superpowers/specs/2026-12-15-jhin-and-stats-fallback-design.md`, 사용자 승인 2026-12-15):
  어댑터에 진 추가(엔진 지원 10종, 골든 = `simulate_jhin_core_path`). 엔진 미지원 챔피언은 소환사의 협곡에서 OP.GG 통계 추천
  (§4.1 — `coach/reco/opgg.py`·`coach/reco/stats_fallback.py`, 태그 `[통계]`, `Recommendation.stale`, 추천 접근자
  `CoachApp.recommendations()` 하나로 통일, 테스트 주입 `AppOptions.stats_reco`). 오버레이 `buy.source`·`buy.stale`·`buy.reason`
  (§9.2). 선언된 동작 변경 4건: LLM 요약·`recommend_items` 에서 NaN mdpg·score 키를 뺌(예전 `[미지원]` 줄도 NaN 이 샜다),
  `[미지원]` 1위의 즉답이 "골드를 모으세요" 대신 이유 문장, 같은 경우 오버레이가 빈 목표 + "골드 모으기" 대신 이유 한 줄,
  음성 질문 답 길이가 교전 중에만 한 문장·평소 2~3문장(§9.5, 시스템 프롬프트도 같은 규칙).
- 2026-12-15 v0.5 최종 리뷰 반영(§4.1): 새 게임이면 추천 상태를 되돌린다(`_maybe_new_game` — 예전에는 통계 모드가 실행 끝까지
  남아 다음 판에 앞 챔피언의 OP.GG 빌드가 나왔다). OP.GG 로드 실패 뒤 60초 간격 3번 다시 받기(`retry_if_due`).
  빈 추천 목록이던 두 길(통계 추천을 안 하는 모드, 통계 빌드를 다 갖춤)과 통계 추천기 시작 실패는 `[미지원]` 이유 한 줄
  (오버레이 `buy.source` "none"). 통계 `reason`·`status` 에 챔피언 이름. 자기 점검 '챔피언' 줄이 시작 실패를 반영.

# LoL 실시간 원딜 코치 (`coach/`) — 설계 문서

> 상태: v0.3 (2026-12-13, 구현 반영). 사용 안내는 `docs/coach/README.md`. 이 문서가 모듈 간 **인터페이스 계약의 정본**이다.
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
플랫폼별 부분은 TTS(pyttsx3 / `say`)·핫키(keyboard / pynput)·캡처(dxcam·mss / Quartz+mss)뿐이다. 개발/테스트는 Linux 컨테이너에서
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
  threat/api.py · my_burst.py · enemy_burst.py · spell_table.json  ← 킬각(§8)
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
  순위는 저장소 규약대로 **1차 mDPG_now, 0.5% 이내 동률이면 score**(설정 `reco.rank_by`로 변경 가능).
- 미래 호라이즌: 현재 목표 이후 **완성템 2개**까지만(라이브 타깃이 계속 바뀌므로).
- 하위템: (a) 목표 완성템 x 를 순위대로 고르고 (b) x 의 `partial_states` 중 현재 보유의 상위집합이면서
  **현재 패치 상점가로** 살 수 있는 것 중 **DPS 증가량(절대값) 최대**(동률이면 싼 쪽)를 "지금 살 것"으로 낸다.
  (v0.2 의 "스텝 mDPG 최대"는 1850G 보유 시 단검 250G 만 권하는 과소 지출을 낳아 v0.3 에서 바꿨다.)
  지불액·잔액은 상점가, mDPG 분모는 adc_sim 가격(골든 정합); 두 가격 차 > 50G 면 `[근사]`.
- 칸 수: 기본 6 + 26.1 원딜 퀘스트 완료 후 신발 전용 칸(`quest_boots_slot`, 조사 문서 §4). 경로 밖 하위템은 추천하지 않는다.
  "저축" 의사 행동(m=0)도 후보에 둔다.
- 윤탈/마나무네 스택: 구매 시각 추적으로 추정, 불가하면 저장소 가정 사용 + `[가정]` 태그.
- 도란 판매는 6칸이 찼을 때만. 신발은 DPG 순위에서 제외(이속 미모델), 타이밍만 규칙으로.
- 미모델 아이템: `create_catalog_item(allow_unsupported=True)` 스탯 근사 + `[근사]`. 미모델 챔피언(9종 외)은
  조용히 대체하지 말고 "미지원"을 명시한다.
- 타깃 혼합: 적 5명을 내 피해 유형 기준 EHP 로 정렬해 **최대 3개 대표 타깃**(가장 단단/중간/가장 무른)으로
  압축, 기본 가중 0.5/0.3/0.2, 14분 전에는 라인 상대(적 원딜+서폿) 쪽으로 이동. 설정 가능.
- `reco/adapter.py` 는 챔피언별 `simulate_*_core_path` 를 쓰지 않는다(레벨·타깃·룬이 하드코딩됨).
  `Champion` + 아이템 + `Target` 을 직접 만들어 `engine.run_simulation(respawn_to_full_kills=2)` 호출.
- 연산: (아이템 멀티셋, 레벨, 양자화 타깃[HP 100, 저항 5 단위]) 메모이즈, 상태 변화 시 **백그라운드 프로세스**
  (게임 FPS 보호, 낮은 우선순위)에서 선계산, 상점 열 때는 조회만. 예산 초과 시 mDPG-only + `[partial]`.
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
    tags: tuple[str, ...]         # "[근사]" "[가정]" "[partial]" "[미지원]"
    reason: str                   # 한국어 한 줄 근거
```
- 방어 선택지: 공격과 **한 숫자로 합치지 않는다.** 두 열로 표시: `ΔDPS%/1000g` 와
  `Δ생존시간(초)/1000g`(threat 모듈의 상위 위협 피해 기준, 적 피해 유형 가중은 적 아이템 AD/AP 골드×레벨).
- 모델 밖 아이템(adc_sim 미지원)은 "스탯만" 근사 또는 제외하고 **표시에 [근사] 태그**.
- 시간 예산: 상점 진입·골드 임계·아이템 변화 시에만 계산, 결과 캐시. 목표 < 3초(Windows 일반 PC).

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
- 입력: v1 은 푸시투토크 핫키 + 텍스트. 한국어 STT 는 선택 기능(게임 소리와 섞이면 정확도가 낮다).
- 원칙: 숫자는 도구 결과만 인용(환각 금지), 답은 짧게(음성 1~2문장), 게임 중엔 결정을 대신 내리기보다 근거와 함께 권고.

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
  처치 직후 리스폰 타이머가 창 안에서 시작하는 경우 모두).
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

## 변경 이력
- 2026-12-13 v0.1 초안.
- 2026-12-13 v0.2 설계 검토 반영: λ 블렌드 → γ 단일 손잡이 score, Recommendation 계약, Alert 필드,
  동기/비동기 생산자 구분, GameState 필드 보강, LLM 호출·제한 정책, vision 선택 기능화, threat 범위.
- 2026-12-13 v0.3 구현 반영: score 식을 score_combo 그대로 명시, 지금 살 것 = 골드 안 ΔDPS 최대 + 상점가,
  7번째(퀘스트 신발) 칸, 규칙 변수 제공자(§5.1), 자동 브리핑 트리거(§6.1), threat API(§8), 진입점 `python -m coach`,
  적 아이템은 마지막 관측값일 수 있음.

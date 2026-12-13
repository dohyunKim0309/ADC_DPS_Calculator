# 코치(`coach/`) 사전 조사 — Live Client API · 미니맵 · 캡처 · 타이밍 · 소환사 주문 · 정책

> 작성: 2026-12-13 (패치 16.24 시점, DDragon `16.24.1` / CDragon `16.24.8469498` 기준).
> 규칙: 모든 사실 주장에 출처 URL 을 붙였다. 직접 확인하지 못한 것은 **[미확인]** 으로 표시했다.
> 조사 환경 제약: 이 컨테이너에서는 `developer.riotgames.com`, `static.developer.riotgames.com`,
> `wiki.leagueoflegends.com`, `support-developer.riotgames.com`, `dev.overwolf.com` 에 직접 접속할 수 없었다.
> 그래서 이 호스트들의 내용은 **검색 엔진 요약(스니펫)** 으로만 확인했고, 원문을 직접 읽은 것은
> GitHub·DDragon·CDragon 자료뿐이다. Riot 공식 문서 원문 대조가 필요한 항목은 그렇게 표시했다.

---

## 0. 요약 — 코치가 믿고 쓸 수 있는 것

| 항목 | 믿을 수 있나 | 근거 요약 | 구현 함의 |
|---|---|---|---|
| Live Client API 엔드포인트 목록(12개) | **예** | OpenAPI 스키마 2종에서 동일 확인(§1.1) | `client.py` 는 `allgamedata` 1회 폴링 + 필요 시 `eventdata?eventID=` 증분 |
| `allPlayers[*].items` 에 적 아이템 포함 | **예(필드 존재)** | 실측 샘플 10인 전원 `items` 보유(§1.3) | 파서는 적 아이템을 그대로 읽는다 |
| 적 아이템이 **안개 속에서도 실시간 갱신** | **아니오 가능성 높음 [미확인]** | 스코어보드는 "마지막으로 본 아이템"을 보여준다는 자료만 있음(§1.4) | DESIGN.md §0 의 "적 아이템 항상 보임"은 **"마지막 관측값"** 으로 다뤄야 안전. 첫 실전 녹화로 검증 필요 |
| 플레이어별 룬 | **키스톤 + 주/보조 트리만** | 스키마·샘플(§1.5) | 적 Cosmic Insight 는 "Inspiration 트리 보유 여부"까지만 확정 가능 |
| 이벤트 이름/필드 | **예** | 스키마 + 2024~2026 샘플(§1.6) | `EventID` 로 중복 제거, `Stolen` 은 문자열 `"True"/"False"` |
| 관전/리플레이 | **부분** | `activePlayer` 는 에러 객체, 에픽몹·억제기 이벤트 누락 보고(§1.8) | `--replay` 테스트는 **녹화한 라이브 응답**으로 해야 함 |
| 미니맵 개발용 이미지 | **예** | DDragon `map11.png`, CDragon `2dlevelminimap_*`, 챔피언 `*_circle.png`(§2) | 합성 미니맵 픽스처 생성 가능. 단 실제 인게임 렌더와 색감 차이 [미확인] |
| 미니맵 화면 좌표 | **근사식 있음(타 프로젝트 실측)** | `side ≈ (0.0764·MinimapScale + 0.1651)·H`(§3.3) | 설정 파일 읽기 + 수동 보정(nudge) UI 필요 |
| 캡처 | **WGC(`windows-capture`) 또는 DXGI(`dxcam`)** | README·타 프로젝트(§3.1) | 테두리 없는 창 모드 권장, OBS 게임 캡처식 훅 금지 |
| 웨이브/오브젝트 타이밍 | **대부분 확인, 일부 [미확인]** | Riot 2026 프리뷰·26.1 노트 요약 + 가이드(§4) | `timings.yaml` 에 출처·[Hypothesis] 태그 |
| 소환사 주문 쿨 | **예(DDragon·CDragon 일치)** | §5.1 표 | 강타 90초/텔 레벨별은 별도 규칙 |
| 게임 내 적 주문 쿨 표시 | **예(Tab 클릭 → 채팅에 남은 초)** | 타 프로젝트 관찰(§5.4) | 채팅 OCR 이 가장 정확한 자동 입력원 |
| Riot 정책 | 적 궁 타이머 명시 금지, "플레이 중 결론 도출" 금지 | §6 인용 | 사용자 위험 감수(기록용) |

---

## 1. Live Client Data API (`https://127.0.0.1:2999/liveclientdata/...`)

### 1.1 엔드포인트

게임 클라이언트가 자체 제공하는 OpenAPI(`/swagger/v3/openapi.json`)를 정리한 스키마 저장소에 따르면
엔드포인트는 다음 12개다([lolgameapi-schema `openapi-lcd.json`](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/openapi-lcd.json),
[Irelia `schemas/game.json`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/schemas/game.json)).

| 경로 | 내용 |
|---|---|
| `/liveclientdata/allgamedata` | 아래 전부를 한 번에 |
| `/liveclientdata/activeplayer` | 내 챔피언 전체(스탯·골드·스킬·전체 룬) |
| `/liveclientdata/activeplayername` | 내 이름 |
| `/liveclientdata/activeplayerabilities` | 내 스킬 |
| `/liveclientdata/activeplayerrunes` | 내 전체 룬 |
| `/liveclientdata/playerlist` | 10인 목록 |
| `/liveclientdata/playerscores?riotId=` | 특정 플레이어 KDA·CS·와드점수 |
| `/liveclientdata/playersummonerspells?riotId=` | 특정 플레이어 소환사 주문 |
| `/liveclientdata/playermainrunes?riotId=` | 특정 플레이어 키스톤·트리 |
| `/liveclientdata/playeritems?riotId=` | 특정 플레이어 아이템 |
| `/liveclientdata/eventdata?eventID=` | 이벤트 목록(선택 파라미터 `eventID` = "다음에 기대하는 이벤트 ID") |
| `/liveclientdata/gamestats` | 게임 모드·시간·맵 |

- 플레이어 지정 파라미터는 현재 `riotId`(URL 인코딩된 `이름#태그`)다([Irelia `schemas/game.json`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/schemas/game.json)). 2021년 스키마에서는 `summonerName` 이었다([lolgameapi-schema](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/openapi-lcd.json)).
- 같은 포트에 리플레이 API(`/replay/game`, `/replay/playback`, `/replay/render`, `/replay/recording`, `/replay/sequence`, `/replay/particles`, `/replay/banners`)도 있다([Irelia `schemas/replay.json`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/schemas/replay.json)). 이는 `game.cfg` 의 `EnableReplayApi=1` 설정이 필요하다는 기록이 있다([Amberstone CV_STACK 문서](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/docs/research/CV_STACK_2026-07-28.md)) **[미확인: Riot 원문 미대조]**.
- 응답은 폴링 전용이며 로컬 왕복 10~33ms 라는 실측 보고가 있다([lol-vod-review PLAN.md](https://github.com/nelcolon/lol-vod-review/blob/1f2360d4fef10da5675357e564e23e1f39c5c1ba/docs/PLAN.md)).

### 1.2 `allgamedata` 필드 목록

최상위 키는 `activePlayer`, `allPlayers`, `events`, `gameData` 네 개다(샘플: [417-devops allgamedata_example.json](https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json), [KurtHokke allgamedata.json](https://github.com/KurtHokke/.env/blob/6f875dacba0bc31a3b1b0d19d6b0ffbc39f24c3b/lol/res/allgamedata.json)).

**activePlayer**
- `abilities`: `Passive`(displayName, id, rawDescription, rawDisplayName), `Q/W/E/R`(위 + `abilityLevel`)
- `championStats`: abilityHaste, abilityPower, armor, armorPenetrationFlat, armorPenetrationPercent,
  attackDamage, attackRange, attackSpeed, bonusArmorPenetrationPercent, bonusMagicPenetrationPercent,
  critChance, critDamage, currentHealth, healShieldPower, healthRegenRate, lifeSteal, magicLethality,
  magicPenetrationFlat, magicPenetrationPercent, magicResist, maxHealth, moveSpeed, omnivamp,
  physicalLethality, physicalVamp, resourceMax, resourceRegenRate, resourceType, resourceValue,
  spellVamp, tenacity
- `currentGold`, `level`
- `fullRunes`: `keystone`, `primaryRuneTree`, `secondaryRuneTree`, `generalRunes`(6개 룬 전체), `statRunes`(파편)
- `summonerName`, `riotId`, `riotIdGameName`, `riotIdTagLine`, `teamRelativeColors`

(필드 근거: [lolgameapi-schema ranked 샘플](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/data/11.21/liveclientdata/allgamedata/ranked_00.json), riotId 계열은 [KurtHokke 샘플](https://github.com/KurtHokke/.env/blob/6f875dacba0bc31a3b1b0d19d6b0ffbc39f24c3b/lol/res/allgamedata.json))

**allPlayers[*]**
- `championName`(클라 언어 표시명), `rawChampionName`(`game_character_displayname_<DDragonId>` 형태라 안정 키 추출 가능 — [flashwatch `live_client.py`](https://github.com/abenfraj/flashwatch/blob/main/src/live_client.py))
- `isBot`, `isDead`, `respawnTimer`, `level`, `position`(`TOP/JUNGLE/MIDDLE/BOTTOM/UTILITY`, 비랭크에선 빈 문자열일 수 있음 [미확인])
- `items[*]`: `canUse`, `consumable`, `count`, `displayName`, `itemID`, `price`, `rawDescription`, `rawDisplayName`, `slot`
- `runes`, `scores`(assists, creepScore, deaths, kills, wardScore), `skinID`, `skinName`, `rawSkinName`
- `summonerName`, `riotId`, `riotIdGameName`, `riotIdTagLine`, `summonerSpells`, `team`(`ORDER`=블루/`CHAOS`=레드)

**gameData**: `gameMode`(예 `CLASSIC`, `PRACTICETOOL`), `gameTime`(초, float), `mapName`(`Map11`), `mapNumber`(11), `mapTerrain`(`Default` 또는 용 영혼 지형 예 `Chemtech`, `Mountain`)([417-devops 샘플](https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json)).

**events**: `{"Events": [...]}` (§1.6).

### 1.3 (a) 적 아이템 포함 여부

- 포함된다. 실제 랭크 게임 샘플에서 `allPlayers` 10명 모두(`ORDER` 5, `CHAOS` 5)가 `items` 배열을 가진다([417-devops 샘플](https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json)).
- flashwatch 는 이 피드가 "적의 챔피언·주문·레벨·아이템, 즉 스코어보드(Tab)가 보여주는 것과 정확히 같은 것"을 준다고 설명한다([flashwatch README](https://github.com/abenfraj/flashwatch/blob/main/README.md)).

### 1.4 (a) 안개 속 갱신 여부 — **[미확인], 보수적으로 설계할 것**

- 오래된 팬 가이드는 스코어보드의 적 아이템이 "시야에 있을 때만 보이고, 안개로 들어가면 마지막으로 본 아이템을 보여준다"고 설명한다([Summoner Academy — The Game Screen](https://summoneracademy.blogspot.com/p/game-screen.html)). 현행 클라이언트에서 같은지 Riot 공식 근거는 찾지 못했다.
- Live Client API 가 스코어보드와 같은 정보를 준다는 서술(§1.3)과 합치면, **API 의 적 아이템도 "마지막 관측값"일 가능성이 높다** [미확인].
- 검증 방법(제안): 사용자 PC 에서 봇전(사용자 정의 게임)을 녹화(`recorder.py`)해, 적 봇이 귀환·구매하는 동안 안개 속에서 `items` 가 바뀌는지와 재등장 시점에 바뀌는지를 비교한다.
- **구현 함의**: `reco/`·`threat/` 는 적 아이템에 "관측 시각"을 붙여 쓰고, 안개 속 구매 가능성은 골드 추정으로 보정하는 쪽이 안전하다. DESIGN.md §0 의 "적 아이템(Live Client API 로 항상 보임)" 문구는 검증 전까지 가설로 취급해야 한다.

### 1.5 (b) 소환사 주문 필드 / (c) 룬 필드

- `summonerSpells` = `{summonerSpellOne, summonerSpellTwo}`, 각각 `displayName`, `rawDescription`, `rawDisplayName` 3개 필드만 있다. **쿨다운 정보는 없다**([lolgameapi-schema `openapi-lcd.json`](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/openapi-lcd.json)).
  - `rawDisplayName` 은 `GeneratedTip_SummonerSpell_SummonerFlash_DisplayName` 형태라 언어와 무관한 안정 키(`SummonerFlash`)를 뽑을 수 있다([샘플](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/data/11.21/liveclientdata/allgamedata/ranked_00.json), 추출 정규식 예: [flashwatch `live_client.py`](https://github.com/abenfraj/flashwatch/blob/main/src/live_client.py)). DESIGN.md §2 의 `summoner_spells` 안정 키는 이 필드에서 얻으면 된다.
- 플레이어별 `runes` = `keystone`, `primaryRuneTree`, `secondaryRuneTree` **세 개뿐**(각 displayName, id, rawDescription, rawDisplayName). 일반 룬·파편은 **내 것(`activePlayer.fullRunes`)만** 있다([스키마](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/openapi-lcd.json), [샘플](https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json)).
  - 따라서 적의 Cosmic Insight(우주적 통찰력, 영감 트리 id 8300)는 "영감 트리가 주/보조 어디에도 없으면 확실히 없음"까지만 알 수 있다는 점을 flashwatch 가 그대로 이용한다([flashwatch `live_client.py`](https://github.com/abenfraj/flashwatch/blob/main/src/live_client.py)).

### 1.6 (d) 이벤트 이름과 필드

공통 필드: `EventID`(int), `EventName`, `EventTime`(게임 초). 이벤트는 누적 목록이라 `EventID` 로 중복 제거한다([lol-vod-review PLAN.md](https://github.com/nelcolon/lol-vod-review/blob/1f2360d4fef10da5675357e564e23e1f39c5c1ba/docs/PLAN.md)).

| EventName | 추가 필드 | 출처 |
|---|---|---|
| `GameStart` | — | 샘플·스키마 |
| `MinionsSpawning` | — | 샘플(2024 샘플에서 65.1초) |
| `FirstBlood` | `Recipient` | 샘플 |
| `ChampionKill` | `KillerName`, `VictimName`, `Assisters[]` | 샘플 |
| `Multikill` | `KillerName`, `KillStreak`(int) | 샘플 |
| `Ace` | `Acer`, `AcingTeam`(`ORDER`/`CHAOS`) | 샘플 |
| `FirstBrick` | `KillerName` | 샘플 |
| `TurretKilled` | `KillerName`, `Assisters[]`, `TurretKilled`(구조물 ID) | 샘플 |
| `InhibKilled` | `KillerName`, `Assisters[]`, `InhibKilled` | 샘플 |
| `InhibRespawningSoon` | `InhibRespawningSoon` | 스키마 |
| `InhibRespawned` | `InhibRespawned` | 스키마·Irelia |
| `DragonKill` | `DragonType`, `KillerName`, `Assisters[]`, `Stolen` | 샘플 |
| `HordeKill`(공허 유충) | `KillerName`, `Assisters[]`, `Stolen` | Irelia·2024 샘플 |
| `HeraldKill` | `KillerName`, `Assisters[]`, `Stolen` | 샘플 |
| `BaronKill` | `KillerName`, `Assisters[]`, `Stolen` | 샘플 |
| `AtakhanKill` | `KillerName`, `Assisters[]`, `Stolen` | Irelia (26.1 에서 아타칸 제거, §4) |
| `GameEnd` | `Result`(`Win`/`Lose`) | Irelia |

출처: [lolgameapi-schema ranked_00.json](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/data/11.21/liveclientdata/allgamedata/ranked_00.json),
[Irelia `events.json`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/irelia/src/in_game/events.json),
[Irelia `types.rs`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/irelia/src/in_game/types.rs),
[스키마](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/openapi-lcd.json).

세부 주의점:
- `DragonType` 값은 `Fire`, `Earth`, `Water`, `Air`, `Hextech`, `Chemtech`, `Elder` 이다(인게임 이름 화염/대지/바다/바람과 다름)([Irelia `types.rs`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/irelia/src/in_game/types.rs)).
- `Stolen` 은 bool 이 아니라 문자열 `"True"`/`"False"` 다([샘플](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/data/11.21/liveclientdata/allgamedata/ranked_00.json)).
- `KillerName` 이 플레이어가 아닌 경우가 있다. 예: `TurretKilled` 의 `KillerName = "Minion_T200L1S27N0167"`([417-devops 샘플](https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json)).
- 구조물 ID 형식이 세 번 바뀌었다는 보고가 있다(`Turret_T2_L_03_A` → `Turret_T100_L2_P3_…` → `Turret_TChaos_L2_P3_…`)([lol-vod-review PLAN.md](https://github.com/nelcolon/lol-vod-review/blob/1f2360d4fef10da5675357e564e23e1f39c5c1ba/docs/PLAN.md)) **[미확인: 2026 실데이터 미확보]**. 파서는 모르는 이벤트·형식을 통과시켜야 한다(Irelia 도 `Unknown(Value)` 로 받는다).
- `KillerName`/`Assisters` 의 이름이 `summonerName`(예 `이름#태그`)인지 `riotIdGameName`(태그 없음)인지는 버전마다 다르다. 2024 샘플은 `summonerName` 에 `#태그`가 포함되어 있다([417-devops 샘플](https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json)) → 매칭은 `riotId`·`riotIdGameName`·`summonerName` 셋 다 시도할 것.

### 1.7 (e) `riotgames.pem` 과 TLS 검증

- 인증서 배포 URL(Riot 문서 링크): `https://static.developer.riotgames.com/docs/lol/riotgames.pem` — 이 컨테이너에서는 해당 호스트가 막혀 직접 내려받지 못했다 **[미확인: 원문 접근 불가]**. 공식 문서 위치는 [developer.riotgames.com/docs/lol#game-client-api](https://developer.riotgames.com/docs/lol) 이다.
- 같은 인증서 사본이 Irelia 저장소에 들어 있다([Irelia `riotgames.pem`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/irelia/src/riotgames.pem)). `openssl x509` 로 직접 확인한 내용:
  - Subject = Issuer = `C=US, ST=California, L=Santa Monica, O=Riot Games, OU=LoL Game Engineering, CN=LoL Game Engineering Certificate Authority`(자체 서명 루트 CA)
  - 유효기간 2013-12-04 ~ 2043-11-27, SHA-256 지문 `CA:8C:9D:32:5B:4C:DC:46:4C:6C:94:A5:85:C8:5E:91:EC:23:D4:0B:A5:BF:3A:E2:82:2B:95:1A:4A:50:4E:A3`
- 검증 방법: Irelia 는 이 인증서 **하나만** 신뢰 루트로 둔 rustls 설정으로 `127.0.0.1:2999` 에 접속한다([Irelia `tls/rustls.rs`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/irelia/src/tls/rustls.rs), [`in_game.rs`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/irelia/src/in_game.rs)). Python 에선 `ssl.create_default_context(cafile="riotgames.pem")` 로 같은 효과를 낸다.
  - 서버 인증서의 호스트명(SAN)이 `127.0.0.1` 과 일치하는지는 **[미확인]**. 일치하지 않으면 `check_hostname=False` + `verify_mode=CERT_REQUIRED`(체인만 검증)로 타협한다.
  - 반대로 flashwatch 는 "루프백이라 네트워크가 없고 자격 증명도 보내지 않는다"는 이유로 검증을 끄고, 환경 프록시도 무시한다([flashwatch `live_client.py`](https://github.com/abenfraj/flashwatch/blob/main/src/live_client.py)). **프록시 무시(`trust_env=False`)는 우리도 따라야 한다**.
- **구현 함의**: 인증서는 `coach_data/` 캐시가 아니라 저장소에 고정(지문 비교 테스트 포함)하는 편이 낫다. 다운로드 실패 시 검증 없는 폴백을 설정으로만 허용.

### 1.8 (f) 관전·리플레이

- 관전 모드에서 `activePlayer` 는 `{"error": "Spectator mode doesn't currently support this feature"}` 로 온다. `allPlayers`·`gameData` 는 정상이다([lolgameapi-schema spectate_ranked_00.json](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/data/11.21/liveclientdata/allgamedata/spectate_ranked_00.json)). Irelia 도 "관전/리플레이에선 active player 가 없다"고 처리한다([Irelia `in_game/types.rs`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/irelia/src/in_game/types.rs)).
- 같은 관전 샘플(게임 시간 588초)의 이벤트는 `GameStart`, `ChampionKill` 두 종류뿐이었다([spectate 샘플](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/data/11.21/liveclientdata/allgamedata/spectate_ranked_00.json)). 다른 프로젝트는 "관전/리플레이 피드는 에픽 몬스터·억제기 이벤트를 전부 빠뜨린다"고 기록한다([lol-vod-review PLAN.md](https://github.com/nelcolon/lol-vod-review/blob/1f2360d4fef10da5675357e564e23e1f39c5c1ba/docs/PLAN.md)) **[부분 확인]**.
- 관전 시 `skinName`/`rawSkinName` 은 없을 수 있다([Irelia `types.rs`](https://github.com/AlsoSylv/Irelia/blob/7c34d65f22ef9060270d996c808b5ade29775c06/irelia/src/in_game/types.rs)).
- **구현 함의**: `app.py --replay` 는 `.rofl` 이 아니라 **라이브 중 녹화한 JSON 시퀀스**를 재생해야 한다. 리플레이로는 골드·내 스탯·오브젝트 이벤트를 복원할 수 없다.

### 1.9 다운로드한 예시

- `tests/coach/fixtures/research_assets/allgamedata_example.json` — 10인 랭크 게임(약 17분, Chemtech 지형, `HordeKill` 포함, 2024년경). 출처: [417-devops/RiotAPI_course](https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json) (라이선스 표기 없음 — 저장소 공개용으로 쓰기 전 확인 필요). `riotId*` 필드는 없다.
- `allgamedata_example_riotid_custom.json` — `riotId`/`riotIdGameName`/`riotIdTagLine`/`teamRelativeColors` 가 있는 최신 형식, 사용자 정의 게임(봇 1명, 110초). 출처: [KurtHokke/.env](https://github.com/KurtHokke/.env/blob/6f875dacba0bc31a3b1b0d19d6b0ffbc39f24c3b/lol/res/allgamedata.json).
- `allgamedata_spectate_example.json` — 관전 모드 응답(패치 11.21). 출처: [MingweiSamuel/lolgameapi-schema](https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/data/11.21/liveclientdata/allgamedata/spectate_ranked_00.json) (MIT).
- 주의: 세 파일 모두 **실제 플레이어 이름**을 담고 있다. 테스트 픽스처로 쓸 때는 익명화본을 만드는 것이 좋다.

---

## 2. 개발용 미니맵 이미지(화면 캡처 없이)

### 2.1 공식·커뮤니티 에셋

| 에셋 | URL | 내용 |
|---|---|---|
| DDragon 맵 | `https://ddragon.leagueoflegends.com/cdn/16.24.1/img/map/map11.png` | 512×512, 소환사의 협곡 도식(벽 검정, 길 연녹색, 강 파랑) |
| CDragon 미니맵 텍스처 | `https://raw.communitydragon.org/latest/game/assets/maps/info/map11/2dlevelminimap_base_baron1.png` | 512×512, 위와 같은 도식이지만 벽 영역이 투명 |
| CDragon 지형별 변형 | `…/map11/2dlevelminimap_{base,cloud,hextech,infernal,mountain,ocean}_baron{1,2,3}.png` | 용 영혼 지형·바론 둥지 형태별 |
| CDragon 안개 오버레이 | `…/map11/fogofwaroverlay*.png` | 지형별 |
| CDragon 미니맵 아이콘 | `https://raw.communitydragon.org/latest/game/assets/ux/minimap/icons/` | `baron.png`, `dragon_*.png`, `champion_dead.png`, `dummy_enemy_circle.png`, `dummy_friendly_circle.png` 등 |
| CDragon 챔피언 원형 | `https://raw.communitydragon.org/latest/game/assets/characters/<champ>/hud/<champ>_circle.png` | 128×128 원형 초상(스킨별 `_circle_<n>.png`) |
| CDragon 챔피언 사각 | `…/characters/<champ>/hud/<champ>_square.png` | 128×128 |
| DDragon 사각 아이콘 | `https://ddragon.leagueoflegends.com/cdn/16.24.1/img/champion/<Id>.png` | 128×128 |

출처: 버전 [DDragon versions.json](https://ddragon.leagueoflegends.com/api/versions.json)(최신 `16.24.1`), 파일 목록 [CDragon files.exported.txt](https://raw.communitydragon.org/latest/cdragon/files.exported.txt), [CDragon content-metadata.json](https://raw.communitydragon.org/latest/content-metadata.json)(16.24). 위 파일들은 직접 내려받아 크기를 확인했다.

- 신규 챔피언은 파일명이 다를 수 있다: 유나라는 `yunara_circle_0.png`/`yunara_square_0.png` 만 있다([CDragon 파일 목록](https://raw.communitydragon.org/latest/cdragon/files.exported.txt)). → `data/fetch.py` 는 `<champ>_circle.png` 실패 시 `_circle_0.png` 폴백이 필요.
- DDragon `map11.png` 와 CDragon `2dlevelminimap` 은 **도식 이미지**다. 실제 인게임 미니맵이 이 텍스처를 그대로 쓰는지(색감·해상도·지형 오버레이)는 **[미확인]**. 합성 픽스처는 형상 검증용으로만 쓰고, 색 임계값은 실제 캡처 몇 장으로 보정해야 한다.

### 2.2 인게임 미니맵 챔피언 아이콘의 모양

- 원형 초상 + 팀 색 테두리. CDragon 의 `dummy_enemy_circle.png` 는 **적갈색(어두운 빨강)** 바탕 원, `dummy_friendly_circle.png` 는 **어두운 청록** 바탕 원이다(직접 확인한 파일; [CDragon 아이콘 폴더](https://raw.communitydragon.org/latest/game/assets/ux/minimap/icons/)).
- "아군 파랑 / 적 빨강 / 나 노랑(금색)" 테두리 규칙을 명시한 출처는 찾지 못했다 **[미확인]**. 색약 모드가 미니맵 테두리 색을 바꾸는지도 확인하지 못했다 **[미확인]**. 다만 색약 모드(`ColorPalette`)가 HUD 색을 바꾸므로 설정을 읽어 대응해야 한다는 실무 기록은 있다([Amberstone `hud_settings.py`](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/core/hud_settings.py)).
- 아이콘 크기 대비 미니맵: 정량 출처를 찾지 못했다 **[미확인]**. 공개 데이터셋 작성자들은 "작고 빠르게 움직이는 요소라 검출이 어렵다"고 서술한다([AAAI 2026 학생 초록](https://ojs.aaai.org/index.php/AAAI/article/view/42235)). 첫 실캡처에서 미니맵 변 길이 대비 아이콘 지름 비율을 재서 `timings.yaml` 처럼 설정값으로 두는 것을 권한다.
- 죽은 챔피언은 미니맵에 표시되지 않는다는 팬 위키 서술이 있다([Leaguepedia — The Minimap](https://lol.fandom.com/wiki/New_To_League/Understanding_the_Stream/The_Minimap)).

### 2.3 공개 데이터셋·오픈소스 미니맵 검출

| 프로젝트 | 방식 | 데이터/정확도 |
|---|---|---|
| [DeepLeague](https://github.com/farzaa/DeepLeague) ([블로그](https://medium.com/@farzatv/deepleague-leveraging-computer-vision-and-deep-learning-on-the-league-of-legends-mini-map-giving-d275fd17c4e0)) | YAD2K 기반 YOLO(v2) | 라벨 10만 장 이상, 80/17.5/2.5 분할, 압축 30GB. **1080p VOD 미니맵에만 학습**, 다른 해상도 미검증(README 원문). 정확도 수치는 README 에 없음 |
| [LeagueAI](https://github.com/Oleffa/LeagueAI) ([논문 arXiv:1905.13546](https://arxiv.org/abs/1905.13546)) | PyTorch YOLOv3, 게임 3D 모델로 학습 데이터 자동 합성 | 미니맵이 아니라 메인 화면 객체(타워·미니언·베인) 위주. README TODO 에 "미니맵에서 위치 추출"이 남아 있음 |
| [PandaScore 블로그(2018)](https://www.pandascore.co/blog/league-of-legends-getting-champion-coordinates-from-the-minimap-using-deep-learning) | 딥러닝으로 미니맵 좌표 추출 | 세부 수치 [미확인] |
| [jasperan YOLO11 (Hugging Face)](https://huggingface.co/jasperan/leagueoflegends-minimap-detection-yolo) | YOLOv11x 미세조정 | 모델 카드에 0.859/0.939 등 수치가 있으나 지표 정의 [미확인] |
| [Roboflow league-minimap-detection](https://universe.roboflow.com/markus-srensen/league-minimap-detection) | 공개 라벨 데이터셋 | 규모 [미확인] |
| [AAAI 2026 학생 초록](https://ojs.aaai.org/index.php/AAAI/article/view/42235) | 대규모 합성 미니맵 + 소량 실제 리플레이로 도메인 갭 축소 | 합성→실제 전이가 유효하다고 보고 |
| [Amberstone CV_STACK](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/docs/research/CV_STACK_2026-07-28.md) | **고전 CV**: 블롭 검출 + 10명 로스터 한정 템플릿 매칭 | 실측: 32×32 크롭 로스터-10 템플릿 매칭 0.94ms, 전체 173 카탈로그 16.0ms, 미니맵 1패스 약 28ms(CPU). "로스터 한정이 모델 선택보다 17배 효과" |

**구현 함의**: 우리는 API 로 10명 챔피언을 이미 안다. 따라서 (1) 미니맵 크롭 → (2) 원형 블롭/팀색 테두리 후보 → (3) 10개 `*_circle.png` 템플릿(미니맵 아이콘 크기로 축소·원형 마스크)만 매칭하는 고전 CV 경로가 의존성(torch/onnx) 없이 충분할 가능성이 높다. 합성 픽스처 = `2dlevelminimap` 위에 `*_circle.png` 를 축소·테두리 합성해 붙인 이미지(정답 좌표 포함)로 만들 수 있다.

---

## 3. Windows 런타임 캡처와 미니맵 좌표

### 3.1 캡처 방식

| 방식 | 파이썬 라이브러리 | 성능(출처 주장) | 비고 |
|---|---|---|---|
| DXGI Desktop Duplication | [`dxcam`](https://github.com/ra1nty/DXcam) | README: 1080p 에서 240fps 이상, 240Hz 출력 벤치에서 평균 239.19fps(python-mss 75.87, D3DShot 118.36). `grab(region=…)`, `start(target_fps=…)` 지원 | 디스플레이 단위만 캡처(창 지정 불가)([Amberstone CV_STACK](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/docs/research/CV_STACK_2026-07-28.md)). README 는 "전체화면 Direct3D 앱 포함"이라 주장 |
| Windows Graphics Capture | [`windows-capture`](https://github.com/NiiightmareXD/windows-capture) ([파이썬 README](https://github.com/NiiightmareXD/windows-capture/blob/main/windows-capture-python/README.md)) | 수치 없음("가장 빠른 파이썬 캡처 라이브러리"라고 자칭). `window_name` 으로 창 지정, `draw_border` 옵션, `DxgiDuplicationSession` 도 제공 | 창 지정·가림 영향 없음 → 우리 오버레이가 입력을 오염시키지 않음([Amberstone](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/docs/research/CV_STACK_2026-07-28.md)). Win10 에선 노란 테두리 제거 불가(`IsBorderRequired` 는 Win11 전용)라는 기록 |
| GDI BitBlt | [`mss`](https://github.com/BoboTiG/python-mss) | ctypes 기반 "초고속" 자칭, 위 벤치에선 약 76fps | 크롭만 BitBlt 하면 10~30fps 유지 가능, 전체 화면 BitBlt 는 부족하다는 실측 기록([Amberstone](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/docs/research/CV_STACK_2026-07-28.md)) |

- 미니맵 추적에는 2~10fps 면 충분하므로 셋 다 성능은 넉넉하다. 파이썬 래퍼는 GPU 텍스처를 CPU 로 되돌리는 왕복이 강제된다는 지적이 있다([Amberstone](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/docs/research/CV_STACK_2026-07-28.md)).
- **창 모드**: 배타적 전체화면에서는 WGC 동작이 보장되지 않고([Amberstone](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/docs/research/CV_STACK_2026-07-28.md)), 오버레이는 배타적 전체화면 위에 그릴 수 없다([flashwatch README](https://github.com/abenfraj/flashwatch/blob/main/README.md), [Flashback README](https://github.com/KudoExtase810/Flashback)). → **테두리 없는 창(Borderless) 권장**. lol-vod-review 도 전체화면에서 WGC 가 검은/정지 화면이면 모니터 캡처로 폴백하고 Borderless 를 권하라고 정리했다([PLAN.md](https://github.com/nelcolon/lol-vod-review/blob/1f2360d4fef10da5675357e564e23e1f39c5c1ba/docs/PLAN.md)).
- **Vanguard**: OBS "게임 캡처"는 게임 프로세스에 훅 DLL 을 주입하는 방식이라 Vanguard 와 충돌해 검은 화면이 된 사례가 있다. OBS 포럼은 창 캡처·디스플레이 캡처를 대안으로 권했고([OBS 포럼](https://obsproject.com/forum/threads/game-capture-black-screen-with-only-league-of-legends.195861/)), 이후 Vanguard 업데이트로 해결됐다는 보도가 있다([win.gg](https://win.gg/obs-game-capture-not-working-valorant-league-of-legends-fix/)). 우리는 **주입 없는 WGC/DXGI 만** 쓴다(OBS 의 창/디스플레이 캡처와 같은 계열). 그 밖에 하지 말 것: 게임 프로세스 메모리 읽기, 게임 창에 입력 보내기(`SendInput`/`PostMessage`), 커널 드라이버([lol-vod-review PLAN.md §2.1](https://github.com/nelcolon/lol-vod-review/blob/1f2360d4fef10da5675357e564e23e1f39c5c1ba/docs/PLAN.md)). Riot 은 2026-10-06 부터 승인되지 않은 서드파티 도구의 게임 메모리 직접 접근을 기본 차단한다고 밝혔다([Riot 지원 — game memory access removed](https://support.riotgames.com/ar-ae/riot/performance/game-memory-access-removed-for-third-party-apps), 검색 요약으로만 확인).

### 3.2 설정 파일 위치와 키

- 경로: `C:\Riot Games\League of Legends\Config\game.cfg` 와 같은 폴더의 `PersistedSettings.json`([Amberstone `hud_settings.py`](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/core/hud_settings.py), [dotesports](https://dotesports.com/league-of-legends/news/how-to-expand-your-minimap-scale-past-100-percent-in-league-of-legends)).
- 관련 키: `[General] Width`, `Height`, `WindowMode`; `[HUD] MinimapScale`, `GlobalScale`, `FlipMiniMap`, `ShowTeamFramesOnLeft`, `MirroredScoreboard`; 색 관련 `ColorPalette`(색약)·`ColorBrightness/Contrast/Gamma/Level`([Amberstone `hud_settings.py`](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/core/hud_settings.py), [matootie gist](https://gist.github.com/matootie/dcfef766dec2a4b74df9457d6933e599)).
- `MinimapScale` 은 `game.cfg` 와 `PersistedSettings.json` 양쪽에 나타나며 어느 쪽이 정본인지는 자료마다 다르다([일본어 gist](https://gist.github.com/notsunohito/c0b9e2fceaf21a6636bcb19fe6731cb1), [dotesports](https://dotesports.com/league-of-legends/news/how-to-expand-your-minimap-scale-past-100-percent-in-league-of-legends)) **[미확인]**. 인게임 슬라이더 100% 의 내부 값 범위도 자료가 엇갈린다(“기본·상한 1.0” 서술 vs. 실측 1.62·2.70 값) **[미확인]**.
- `WindowMode=2` 의 의미(창/테두리 없음/전체화면)도 한 프로젝트 안에서 세 가지로 기록돼 있어 확정되지 않았다([Amberstone CV_STACK](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/docs/research/CV_STACK_2026-07-28.md)) **[미확인]**.

### 3.3 미니맵 화면 사각형 — 실측 기반 근사식

공식 공식은 찾지 못했다. 다른 프로젝트가 2560×1440 에서 실측한 값으로 만든 식이 있다([Amberstone `minimap_geometry.py`](https://github.com/Remus3/Amberstone/blob/8517d6d850377351fdd332f7ed09d7edecda248c/core/minimap_geometry.py)):

```
s      = clamp(MinimapScale, 0, 3)
side   = (0.0764 * s + 0.1651) * H          # 0.15H ~ 0.45H 로 클램프
margin_r = 0.0039 * W                        # 오른쪽 여백
margin_b = 0.0069 * H                        # 아래쪽 여백
x = W - margin_r - side   (FlipMiniMap=1 이면 x = margin_r, 좌하단)
y = H - margin_b - side
```

- 실측점: `MinimapScale` 0.0 → 약 238px, 0.93 → 약 340px, 1.62 → 416px, 2.70 → 약 535px (H=1440). 원점을 지나는 비례가 아니라 **바닥값이 있는 1차식**이다(같은 출처).
- `GlobalScale`(HUD 크기)이 미니맵 크기에 영향을 주는지는 이 식에 반영되지 않았다 **[미확인]**. 미니맵 위의 팀 프레임 띠가 `MinimapScale` 과 함께 커진다는 관찰은 있다(같은 출처).
- **구현 함의**: `vision/` 은 (1) 설정 파일로 초기 사각형을 계산하고 (2) 미니맵 테두리 검출로 보정하며 (3) 사용자가 미세 조정할 수 있게 한다. 근사식 계수는 `config/default.yaml` 에 두고 [Hypothesis] 로 표시.

---

## 4. 2026 시즌(패치 16.x / 26.x) 타이밍

> 패치 표기: 게임 클라이언트 버전은 16.x(DDragon `16.24.1`), Riot 패치 노트 표기는 26.x 이다(시즌 16 = 2026)([sheepesports 26.1](https://www.sheepesports.com/en/lol/articles/patch-26-1-new-role-quests-atakhan-and-feats-of-strength-removed-new-items-added/en)).

### 4.1 미니언

| 항목 | 값 | 출처 / 신뢰도 |
|---|---|---|
| 첫 웨이브 스폰 | **0:30** (이전 1:05) | [Riot 2026 시즌1 게임플레이 프리뷰](https://www.leagueoflegends.com/en-us/news/dev/dev-2026-season-one-gameplay-preview/) — "65초에서 30초로". 프리뷰는 "수치는 26.1 노트에서 확정"이라 했음 |
| 웨이브 간격(라인전) | 30초 | 프리뷰의 "25초(기존 30초 대신)" 표현에서 추론. [unplayed.gg](https://unplayed.gg/blog/lol-objective-timers) 도 14:00 까지 30초 |
| 14:00 이후 | **25초 간격**, 대포가 나오는 웨이브는 근접 미니언 1기 감소 | [패치 26.1 노트](https://www.leagueoflegends.com/en-us/news/game-updates/patch-26-1-notes/)(검색 요약: "At 14 minutes, minion waves now spawn every 25 seconds"), [riftpatchnotes 미니언](https://www.riftpatchnotes.com/lol/system/minions), [프리뷰](https://www.leagueoflegends.com/en-us/news/dev/dev-2026-season-one-gameplay-preview/) |
| 30:00 이후 | **20초 간격**, 원거리(캐스터) 미니언 1기 감소 | [26.1 노트](https://www.leagueoflegends.com/en-us/news/game-updates/patch-26-1-notes/), [프리뷰](https://www.leagueoflegends.com/en-us/news/dev/dev-2026-season-one-gameplay-preview/) |
| 대포(공성) 미니언 | 15분 전: 3웨이브마다 / 15~25분: 2웨이브마다 / 25분 후: 매 웨이브 (첫 대포 = 3번째 웨이브) | [LoL 위키 미니언](https://wiki.leagueoflegends.com/en-us/Minion_(League_of_Legends)) — **2026 변경 반영 여부 [미확인]**. riftpatchnotes 에 "첫 스폰 4→3웨이브"와 "2:05(3웨이브)→2:35(4웨이브)" 라는 상충 항목이 함께 있음([riftpatchnotes](https://www.riftpatchnotes.com/lol/system/minions)) |
| 이동 시간 | 사이드 라인 중앙까지 약 32초, 미드 중앙까지 약 22초 | [Mobalytics 웨이브 가이드](https://mobalytics.gg/blog/league-of-legends-guide-everything-you-need-to-know-wave-management/) — 2026 이전 자료, 26.x 미니언 이속 변경 여부 [미확인] |
| 첫 웨이브 유령화 | 탑·봇 28초, 미드 18초 | 같은 Mobalytics 자료 [미확인: 2026] |

- 이벤트 `MinionsSpawning` 의 `EventTime` 이 실제 첫 스폰 시각이다(2024 샘플에서 65.1초 — 당시 1:05 규칙과 일치, [417-devops 샘플](https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json)). **구현 함의**: 웨이브 타이머는 하드코딩 0:30 대신 이 이벤트 시각을 기준점으로 잡으면 패치 변화에 강하다.
- 웨이브 수 → 대포 판정은 "몇 번째 웨이브인가"가 기준이라, 14:00 의 간격 변경과 결합하면 시각 계산이 복잡해진다. `timings.yaml` 에 규칙(간격 구간, 대포 주기 구간)을 데이터로 두고 [Hypothesis] 태그를 붙인다.

### 4.2 에픽 몬스터

| 대상 | 첫 스폰 | 리스폰 / 비고 | 출처 |
|---|---|---|---|
| 원소 드래곤 | 5:00 | 처치 후 5:00, 한 팀이 영혼 획득할 때까지 | [unplayed.gg](https://unplayed.gg/blog/lol-objective-timers), [neuralboost](https://neuralboost.gg/blog/league-of-legends-objective-timers-2026-dragon-baron-herald-voidgrubs) |
| 장로 드래곤 | 영혼 획득(4번째 용) 6:00 후 | 6:00 | 같은 출처 |
| 공허 유충 | 8:00, 3마리, 리스폰 없음 | 14:45 까지 안 잡으면 사라짐 | 같은 출처; 25.9 에서 6:00→8:00·리스폰 제거([riftpatchnotes 공허 유충](https://www.riftpatchnotes.com/lol/unit/void-grubs)). 26.7 에 8분 관련 변경·핫픽스 롤백이 있었다는 검색 요약이 있으나 확인 실패 **[미확인]** |
| 협곡의 전령 | 15:00, 1회 | 19:45 에 사라짐(바론 스폰 위해) | [unplayed.gg](https://unplayed.gg/blog/lol-objective-timers) |
| 내셔 남작 | **20:00** (26.1 에서 25:00→20:00 복귀) | 6:00 | [Riot 프리뷰](https://www.leagueoflegends.com/en-us/news/dev/dev-2026-season-one-gameplay-preview/) "Baron will now return to spawning at 20 minutes", [unplayed.gg](https://unplayed.gg/blog/lol-objective-timers) |
| 아타칸 | **26.1 에서 제거**(피의 장미 포함) | — | [sheepesports](https://www.sheepesports.com/en/lol/articles/patch-26-1-new-role-quests-atakhan-and-feats-of-strength-removed-new-items-added/en), [Riot 프리뷰](https://www.leagueoflegends.com/en-us/news/dev/dev-2026-season-one-gameplay-preview/) |

- 26.1 은 또한 "힘의 위업(Feats of Strength)"을 제거하고 첫 킬 100골드·첫 포탑 300골드 보상을 되살렸다([sheepesports](https://www.sheepesports.com/en/lol/articles/patch-26-1-new-role-quests-atakhan-and-feats-of-strength-removed-new-items-added/en)).
- 26.1 이후 스폰 시각을 바꾼 패치는 없다는 가이드 서술이 있다([guides-factory 26.21](https://guides-factory.com/guides/lol-season-changes-guide)) **[미확인: Riot 노트 전수 대조 안 함]**.
- **원딜 관련 참고(질문 범위 밖이지만 추천기에 영향)**: 26.1 역할 퀘스트로 원딜은 퀘스트 완료 시 신발이 퀘스트 칸으로 옮겨져 **사실상 7번째 아이템 칸**이 생긴다([ProBuilds 26.1](https://probuilds.net/news/league-of-legends-patch-notes-breakdown-26-1), [sheepesports](https://www.sheepesports.com/en/lol/articles/patch-26-1-new-role-quests-atakhan-and-feats-of-strength-removed-new-items-added/en)). `reco/` 의 인벤토리 상한을 6으로 고정하면 안 된다.
- **구현 함의**: 오브젝트 리스폰 타이머는 `DragonKill`/`BaronKill`/`HeraldKill`/`HordeKill` 이벤트 시각 + 위 리스폰 값으로 계산한다. 용 영혼 지형은 `gameData.mapTerrain` 으로 알 수 있다. 장로 조건(영혼 획득)은 팀별 `DragonKill` 수 4 로 판정한다.

---

## 5. 소환사 주문

### 5.1 기본 쿨다운(소환사의 협곡, 16.24)

| 주문 | DDragon 키 | 쿨다운(초) | 비고 |
|---|---|---|---|
| 점멸 Flash | `SummonerFlash` | 300 | |
| 회복 Heal | `SummonerHeal` | 240 | |
| 방어막 Barrier | `SummonerBarrier` | 180 | |
| 탈진 Exhaust | `SummonerExhaust` | 240 | |
| 점화 Ignite | `SummonerDot` | 180 | |
| 정화 Cleanse | `SummonerBoost` | 240 | |
| 유체화 Ghost | `SummonerHaste` | 240 | |
| 순간이동 Teleport | `SummonerTeleport` | 300 | 10:00 이후 "강화된 순간이동"으로 승급, 쿨은 레벨에 따라 330초(1레벨)→240초(18레벨) — flashwatch 구현값 **[미확인: Riot 원문]** |
| 강타 Smite | `SummonerSmite` | 15 (데이터 값) | 15초는 충전 사이 잠금 시간이고, 실제 충전 재생은 90초 — flashwatch 구현값 **[미확인: Riot 원문]** |

출처: [DDragon summoner.json 16.24.1](https://ddragon.leagueoflegends.com/cdn/16.24.1/data/en_US/summoner.json), [CDragon summoner-spells.json](https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/default/v1/summoner-spells.json) — 두 소스 수치가 모두 일치했다. 텔·강타 비고는 [flashwatch `cooldowns.py`](https://github.com/abenfraj/flashwatch/blob/main/src/cooldowns.py).
- flashwatch 는 손으로 관리한 표가 패치마다 틀어졌다(예: 텔 360초를 2년간 유지, 정화 210초)고 기록하며 DDragon 에서 매번 읽으라고 권한다([flashwatch `cooldowns.py`](https://github.com/abenfraj/flashwatch/blob/main/src/cooldowns.py)). → `data/static.py` 는 DDragon 값을 쓰되 강타만 예외 처리.

### 5.2 소환사 주문 가속 출처

| 출처 | 수치 | 근거 |
|---|---|---|
| 우주적 통찰력(Cosmic Insight, 룬 8347, 영감 트리) | 소환사 주문 가속 18 (+아이템 가속 10) | [CDragon perks.json](https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/default/v1/perks.json), [LoL 위키](https://wiki.leagueoflegends.com/en-us/Cosmic_Insight)(V11.1 에 15→18) |
| 명석함의 아이오니아 장화(3158, 900G) | 10 | [DDragon item.json 16.24.1](https://ddragon.leagueoflegends.com/cdn/16.24.1/data/en_US/item.json) "Gain 10 Summoner Spell Haste." |
| 진홍의 명석함(Crimson Lucidity, 3171, 3티어 신발) | 20 | 같은 item.json "Gain 20 Summoner Spell Haste." |

- 합산 후 한 번 적용하며, 일반 스킬 가속은 소환사 주문에 영향이 없다([LoL 위키 — Summoner spell haste](https://wiki.leagueoflegends.com/en-us/Summoner_spell_haste), 검색 요약).
- 최대치 예: 우주적 통찰력 18 + 진홍의 명석함 20 = 38(flashwatch 주석에서도 약 38을 상한으로 봄: [timer_manager.py](https://github.com/abenfraj/flashwatch/blob/main/src/timer_manager.py)).

### 5.3 가속 → 쿨다운 공식

`쿨다운 = 기본 × 100 / (100 + 소환사 주문 가속)`

- 근거: [flashwatch `cooldowns.py`](https://github.com/abenfraj/flashwatch/blob/main/src/cooldowns.py)(2020 년 이후 가속 체계, 예전 % 감소식 쓰면 점멸이 8초 일찍 돌아온다고 지적), [LoL 위키 Haste](https://wiki.leagueoflegends.com/en-us/Summoner_spell_haste)(100 가속 = 50%).
- 검산: 점멸 300초 → 가속 10: 272.73초, 가속 28: 234.38초. LoL 위키 장화 페이지의 표 값과 일치한다([LoL 위키 Ionian Boots of Lucidity](https://wiki.leagueoflegends.com/en-us/Ionian_Boots_of_Lucidity), 검색 요약). 가속 18: 254.2초(flashwatch 의 "254초" 예시와 일치).

### 5.4 게임이 적 주문 쿨을 보여주는 방식과 Cosmic Insight 추론

- 게임에는 적 주문 쿨을 상시 표시하는 UI 가 없다. 대신 **Tab 스코어보드에서 적의 소환사 주문 아이콘을 클릭하면 게임이 팀 채팅에 한 줄을 써 준다**([mid.gg 가이드](https://mid.gg/guides/cooldown-tracking), [flashwatch README](https://github.com/abenfraj/flashwatch/blob/main/README.md)).
- flashwatch 가 연습 모드에서 관찰한 형식(프랑스어 클라이언트)([`message_parser.py`](https://github.com/abenfraj/flashwatch/blob/main/src/message_parser.py)):
  - 쿨 중인 주문 클릭: `Joueur (Champion): Attendez Ahri Saut eclair - 245 sec.` → **남은 초를 게임이 직접 명시**. flashwatch 는 이것이 추론보다 정확하다고 본다(궁극기 타이머도 정확해진다고 기술).
  - 사용 가능한 주문 클릭: `02:21 Nelo Angelo (Ambessa): Morgana a utilise Saut eclair` 형태(사용 알림 문구).
  - 한국어 클라이언트 문구는 **[미확인]** → 첫 실전에서 채팅 스크린샷으로 확정 필요.
- **Cosmic Insight 추론(사용자 주장 검토)**: 게임이 알려 주는 "남은 초"는 적의 실제 가속을 반영한 값일 것이므로, **사용 시각을 정확히 아는 경우**(예: 내가 직접 본 점멸 직후 클릭) `기본쿨 − (현재시각 − 사용시각)` 과 비교하면 가속량, 즉 Cosmic Insight 여부를 역산할 수 있다 [Hypothesis — 원리상 타당하나 남은 초가 가속을 반영한다는 직접 출처 없음, 미확인]. API 쪽 보조 단서: 적의 룬 트리에 영감(8300)이 없으면 Cosmic Insight 는 확실히 없고([flashwatch `live_client.py`](https://github.com/abenfraj/flashwatch/blob/main/src/live_client.py)), 장화 종류는 `items` 로 안다(단 §1.4 의 안개 문제).
  - 다른 도구(Flashback)는 API 로 알 수 없어 사용자가 "Cosmic Insight 의심" 아이콘을 직접 누르게 한다([Flashback README](https://github.com/KudoExtase810/Flashback)).
- **구현 함의**: `live/spells.py` 의 1순위 자동 입력은 채팅 OCR(게임이 쓴 줄)이고, 핫키 수동 입력이 2순위. 적 가속 = (장화 가속) + (영감 트리 있으면 Cosmic Insight 확률, 관측 쿨로 갱신). 강화된 순간이동은 적 레벨(`allPlayers.level`) 로 쿨 계산.

---

## 6. Riot 서드파티 정책 (기록용 인용)

> 원문 페이지에 직접 접속하지 못해 **검색 엔진이 보여준 문장**을 옮긴다. 원문 대조 필요 **[미확인: 원문 직접 열람 안 됨]**.

- League 개발자 API 정책([support-developer.riotgames.com — League of Legends](https://support-developer.riotgames.com/hc/en-us/articles/22698698001939-League-of-Legends)):
  - "Products must not use or incorporate information not present in the game client that would give players a competitive edge (e.g., automatically or manually allowing tracking enemy ultimate cooldowns)."
  - "Products may not provide any game-session-specific information that would be previously unknown to the player."
- 일반 정책(2025-03-11 갱신, [developer.riotgames.com/policies/general](https://developer.riotgames.com/policies/general)):
  - "Products cannot create an unfair advantage for players, like a cheating program or giving some players an advantage that others would not otherwise have."
  - "Products should not remove game decisions, but may highlight decisions that are important and give multiple choices to help players make good decisions."
  - "Products should increase, and not decrease the diversity of game decisions (builds, compositions, characters, decks)."
  - "Products cannot de-anonymize players who cannot reasonably be identified from visible information."
- Riot 공식 X 공지(2025-03): "To maintain fair play, we've updated our policy to prohibit Enemy Ultimate Timers, effective March 13, 2025, 12AM PDT. Third-party apps must remove this feature by then or risk API key deactivation."([RiotGamesDevRel](https://x.com/RiotGamesDevRel/status/1899532362637250955))
- 플레이어 지원 페이지 "Third Party Applications"([support-leagueoflegends](https://support-leagueoflegends.riotgames.com/hc/en-us/articles/225266848-Third-Party-Applications), [support.riotgames.com](https://support.riotgames.com/en-us/riot/events/third-party-applications)): 측정 가능한 이점을 주는 앱의 예로 "Exposing information that's intentionally obfuscated", "taking actions on your behalf (botting or scripting)", "drawing conclusions for you during gameplay", "Altering your field of intelligence (zoomhacks or global ult alerts)" 를 든다.
- Overwolf 의 Riot 준수 가이드(서드파티 해석)는 금지 기능으로 "Tracking of enemy ability cooldowns, or facilitating players tracking these with timers." 와 "Tracking of enemy summoner spells cooldowns, or facilitating players tracking these with timers." 를 나열한다([dev.overwolf.com Riot compliance](https://dev.overwolf.com/ow-native/guides/game-compliance/riot-games/)). 다른 정리 글은 아군 주문·정글 타이머는 허용으로 분류한다([buildzcrank](https://buildzcrank.com/en/blog/riot-api-and-third-party-apps-what-is-allowed/)).
- 해석 메모: 이 코치의 **적 소환사 주문 타이머, 실시간 조언(“플레이 중 결론 도출”), 미니맵 기반 적 위치 판정**은 위 문구들과 충돌할 소지가 있다. DESIGN.md §0 대로 사용자가 위험을 감수했으며, 이 절은 기록 목적이다. 별개로 우리 설계(메모리 읽기·입력 자동화·주입 없음)는 2026-10-06 메모리 접근 차단 조치([Riot 지원](https://support.riotgames.com/ar-ae/riot/performance/game-memory-access-removed-for-third-party-apps))와는 무관하다.

---

## 7. 구현에 주는 함의(모듈별 정리)

- **live/client.py**: `allgamedata` 를 1초 이하 주기로 폴링(로컬 수 ms). 프록시 무시. 인증서는 저장소 고정 + 지문 테스트, 호스트명 검증은 실측 후 결정. 게임 미실행 시 연결 거부를 정상 상태로 처리. 로딩 화면에서 포트가 열려도 응답이 늦을 수 있어 타임아웃을 짧게(flashwatch 0.8초: [live_client.py](https://github.com/abenfraj/flashwatch/blob/main/src/live_client.py)).
- **live/state.py**: `activePlayer` 가 `{"error": …}` 인 관전 응답을 허용. 이름 매칭은 `riotId`/`riotIdGameName`/`summonerName` 모두. 안정 키는 `rawChampionName`·`rawDisplayName` 에서 추출. 모르는 이벤트는 통과.
- **live/recorder.py**: 라이브 응답을 그대로 녹화하는 것이 유일한 재현 수단(리플레이는 이벤트 누락). 첫 실전 녹화로 §1.4(안개 속 아이템)와 2026 구조물 ID 형식을 확정한다.
- **live/timers.py / config/timings.yaml**: `MinionsSpawning` 시각을 웨이브 기준점으로. 14:00/30:00 간격 변경, 대포 주기, 오브젝트 리스폰을 데이터화하고 [Hypothesis] 태그와 출처 URL 을 함께 둔다.
- **live/spells.py**: DDragon 쿨 + 강타 90초 예외 + 강화 텔 레벨식. 가속은 장화(아이템)·Cosmic Insight(트리 단서 + 관측 역산). 채팅 OCR(게임이 쓴 “남은 초” 줄)을 1순위 입력으로.
- **vision/**: 설정 파일 기반 미니맵 사각형 근사식 + 테두리 검출 보정 + 사용자 nudge. 10명 로스터 템플릿 매칭(고전 CV) 우선. 합성 픽스처 = CDragon `2dlevelminimap` + `*_circle.png`. 캡처는 WGC(창 지정) 우선, DXGI 폴백, Borderless 권장.
- **reco/**: 적 아이템은 "마지막 관측값"으로 다루고, 원딜 7번째 칸(26.1 역할 퀘스트)을 고려.

---

## 부록 A. 내려받은 파일 (`tests/coach/fixtures/research_assets/`, 총 약 452KB)

| 파일 | 원본 URL |
|---|---|
| `allgamedata_example.json` | https://github.com/417-devops/RiotAPI_course/blob/dab205254ccd5befd1331bf5757c8f5dce8cc8f0/Sample%20Data/allgamedata_example.json |
| `allgamedata_example_riotid_custom.json` | https://github.com/KurtHokke/.env/blob/6f875dacba0bc31a3b1b0d19d6b0ffbc39f24c3b/lol/res/allgamedata.json |
| `allgamedata_spectate_example.json` | https://github.com/MingweiSamuel/lolgameapi-schema/blob/3aa00fcc48c51bda0f7fadc3fe247e2fa07f796a/data/11.21/liveclientdata/allgamedata/spectate_ranked_00.json |
| `ddragon_map11.png` | https://ddragon.leagueoflegends.com/cdn/16.24.1/img/map/map11.png |
| `cdragon_map11_2dlevelminimap_base_baron1.png` | https://raw.communitydragon.org/latest/game/assets/maps/info/map11/2dlevelminimap_base_baron1.png |
| `cdragon_{ashe,jinx,kaisa}_circle.png` | https://raw.communitydragon.org/latest/game/assets/characters/<champ>/hud/<champ>_circle.png |
| `cdragon_{ashe,jinx,kaisa}_square.png` | https://raw.communitydragon.org/latest/game/assets/characters/<champ>/hud/<champ>_square.png |
| `ddragon_{Ashe,Jinx,Kaisa}_square.png` | https://ddragon.leagueoflegends.com/cdn/16.24.1/img/champion/<Id>.png |
| `cdragon_minimap_icon_{dummy_enemy_circle,dummy_friendly_circle,champion_dead,mapcircle}.png` | https://raw.communitydragon.org/latest/game/assets/ux/minimap/icons/<name>.png |

## 부록 B. 열람하지 못한 공식 원문(네트워크 허용 필요)

`developer.riotgames.com`(Live Client 문서·정책), `static.developer.riotgames.com`(`riotgames.pem`, 공식 샘플 JSON),
`support-developer.riotgames.com`(LoL API 정책), `wiki.leagueoflegends.com`, `dev.overwolf.com`.
이 호스트들을 세션 네트워크 설정에서 허용하면 위 [미확인] 항목 중 정책 인용·쿨다운·미니언 규칙을 원문과 대조할 수 있다.

"""GameState 데이터클래스(DESIGN §2) + Live Client Data API ``allgamedata`` 파서.

모든 coach 모듈의 공통 입력이다. 파서는 **필드 누락에 관대**하다(관전/리플레이 모드에는
``activePlayer`` 가 없고, 로딩 중에는 일부 키가 빈다). 누락 필드는 0 / "" / None 으로 채운다.

Riot 원본 필드 참고(공식 문서 + 실 응답 관찰):
  activePlayer{riotId|summonerName, level, currentGold, championStats{...}, abilities{Q:{abilityLevel}}, fullRunes}
  allPlayers[{championName, rawChampionName, riotId|summonerName, team, position, level,
              items[{itemID, displayName, count, slot}],
              summonerSpells{summonerSpellOne{displayName, rawDisplayName}, summonerSpellTwo{...}},
              runes{keystone{displayName}}, scores{kills,deaths,assists,creepScore}, isDead, respawnTimer}]
  events{Events[{EventID, EventName, EventTime, ...}]}
  gameData{gameTime, gameMode, mapNumber, mapTerrain}
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

SCHEMA_VERSION = 1

POSITIONS = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")


# ─────────────────────────────── dataclasses ───────────────────────────────
@dataclass(frozen=True)
class ItemSlot:
    """인벤토리 한 칸. ``id`` 는 DDragon item id, ``slot`` 은 0~6(6=장신구)."""

    id: int
    name: str
    count: int
    slot: int


@dataclass(frozen=True)
class PlayerState:
    """allPlayers 의 한 플레이어(아군·적 공통). 적의 골드·체력은 API 에 없다."""

    riot_id: str
    champion: str                      # championName(클라 언어 표시명) 그대로
    champion_key: Optional[str]        # DDragon id(예 "KaiSa")
    team: str                          # "ORDER" | "CHAOS"
    is_ally: bool
    is_me: bool
    position: str                      # "TOP"|"JUNGLE"|"MIDDLE"|"BOTTOM"|"UTILITY"|""
    level: int
    items: tuple
    summoner_spells: tuple             # 안정 키 2개(예 "SummonerFlash"); 해석 불가면 ""
    summoner_spell_names: tuple        # displayName 2개(클라 언어)
    keystone: Optional[str]
    kills: int
    deaths: int
    assists: int
    cs: int
    is_dead: bool
    respawn_timer: float
    # (DESIGN §2 외 추가 필드 — 기본값이 있어 계약 호환) 주/보조 룬 트리 (id, displayName) 2개.
    # 적 우주적 통찰력 판정(영감 8300 이 없으면 확실히 없음)에 쓴다.
    rune_trees: tuple = ()
    skin_id: int = 0                   # allPlayers[].skinID — vision 이 스킨별 미니맵 아이콘 선택에 사용

    def item_ids(self) -> tuple:
        """보유 아이템 id 튜플(슬롯 순)."""
        return tuple(it.id for it in self.items)

    def has_item(self, item_id: int) -> bool:
        """해당 id 의 아이템을 갖고 있는지."""
        return any(it.id == item_id for it in self.items)


@dataclass(frozen=True)
class ActivePlayerState:
    """activePlayer(=나). 관전/리플레이에서는 존재하지 않는다(GameState.me=None)."""

    riot_id: str
    level: int
    current_gold: float
    stats: dict                         # championStats 원본 키
    abilities: dict                     # {"Q": lvl, "W": ..., "E": ..., "R": ...}
    full_runes: dict                    # 원본
    current_health: float = 0.0
    max_health: float = 0.0
    resource_value: float = 0.0
    resource_max: float = 0.0

    @property
    def hp_pct(self) -> Optional[float]:
        """현재 체력 비율(0~100). 최대 체력이 0 이면 None."""
        if self.max_health <= 0:
            return None
        return 100.0 * self.current_health / self.max_health


@dataclass(frozen=True)
class GameEvent:
    """events.Events 의 한 항목. ``data`` 는 EventID/EventName/EventTime 을 뺀 나머지 원본 키."""

    id: int
    name: str
    time: float
    data: dict


@dataclass(frozen=True)
class GameState:
    """한 폴 시점의 게임 스냅샷.

    ``me`` 는 관전/리플레이 모드(activePlayer 없음)에서 None 이다. 그 경우 ``is_ally`` 는
    ``perspective_team``(기본 "ORDER") 기준으로 계산된다 — parse_allgamedata 참조.
    """

    game_time: float
    game_mode: str
    map_number: int
    me: Optional[ActivePlayerState]
    players: tuple
    events: tuple
    schema_version: int = SCHEMA_VERSION
    # (DESIGN §2 외 추가 필드 — 기본값이 있어 계약 호환) gameData.mapTerrain: "Default" 또는 용 영혼 지형
    # (예 "Chemtech", "Mountain" — research.md §3). 없으면 "". 오버레이 드래곤 라벨 속성에 쓴다(스펙 §6.8).
    map_terrain: str = ""

    def allies(self) -> tuple:
        """아군 플레이어(나 포함)."""
        return tuple(p for p in self.players if p.is_ally)

    def enemies(self) -> tuple:
        """적 플레이어."""
        return tuple(p for p in self.players if not p.is_ally)

    def me_player(self) -> Optional[PlayerState]:
        """allPlayers 안의 내 항목. 못 찾으면(관전 등) None."""
        for p in self.players:
            if p.is_me:
                return p
        return None

    def by_position(self, team: str, pos: str) -> Optional[PlayerState]:
        """팀·포지션으로 플레이어 찾기.

        team: "ally"|"enemy"|"ORDER"|"CHAOS". pos: POSITIONS 중 하나(대소문자 무관).
        포지션 정보가 비어 있으면(일반/커스텀 일부) None.
        """
        team_u = team.upper()
        pos_u = pos.upper()
        for p in self.players:
            if team_u == "ALLY" and not p.is_ally:
                continue
            if team_u == "ENEMY" and p.is_ally:
                continue
            if team_u in ("ORDER", "CHAOS") and p.team != team_u:
                continue
            if p.position == pos_u:
                return p
        return None

    def find_player(self, riot_id: str) -> Optional[PlayerState]:
        """riot_id 로 플레이어 찾기(정확 일치 → '#' 앞 이름 일치)."""
        for p in self.players:
            if p.riot_id == riot_id:
                return p
        base = riot_id.split("#")[0]
        for p in self.players:
            if p.riot_id.split("#")[0] == base:
                return p
        return None

    def events_named(self, *names: str) -> tuple:
        """이름이 names 중 하나인 이벤트(시간순)."""
        return tuple(e for e in self.events if e.name in names)


@dataclass(frozen=True)
class Alert:
    """구독자가 내는 알림(DESIGN §2). 우선순위 0=긴급 … 3=정보."""

    key: str
    text: str
    priority: int
    created_at: float
    ttl: float = 5.0
    source: str = ""
    interruptible: bool = True
    dedupe_window: float = 30.0


# ─────────────────────────────── 파서 ───────────────────────────────
def _f(v: Any, default: float = 0.0) -> float:
    """숫자 변환(실패 시 default)."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _i(v: Any, default: int = 0) -> int:
    """정수 변환(실패 시 default)."""
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _d(v: Any) -> dict:
    """dict 가 아니면 빈 dict."""
    return v if isinstance(v, dict) else {}


def player_identity(p: Mapping) -> str:
    """플레이어 dict 의 식별자: riotId > riotIdGameName#riotIdTagLine > summonerName."""
    rid = p.get("riotId")
    if rid:
        return str(rid)
    name = p.get("riotIdGameName")
    tag = p.get("riotIdTagLine")
    if name:
        return f"{name}#{tag}" if tag else str(name)
    return str(p.get("summonerName") or "")


def _identity_candidates(p: Mapping) -> set:
    """'나' 매칭용 후보 문자열 집합(riotId, 게임네임, summonerName, '#' 앞 부분 포함)."""
    out = set()
    for k in ("riotId", "summonerName", "riotIdGameName"):
        v = p.get(k)
        if v:
            out.add(str(v))
            out.add(str(v).split("#")[0])
    return out


def _find_me_index(me_raw: Mapping, players: list) -> Optional[int]:
    """allPlayers 안에서 activePlayer 의 인덱스. 강한 키부터 시도(riotId → summonerName → 게임네임).

    여러 명이 같은 약한 키로 걸리면(익명화 데이터 등) 다음 단계로 넘어가 모호한 매칭을 피한다.
    """
    for key in ("riotId", "summonerName"):
        v = me_raw.get(key)
        if not v:
            continue
        hits = [i for i, p in enumerate(players) if p.get(key) == v or p.get("riotId") == v
                or p.get("summonerName") == v]
        if len(hits) == 1:
            return hits[0]
    ids = _identity_candidates(me_raw)
    hits = [i for i, p in enumerate(players) if _identity_candidates(p) & ids]
    return hits[0] if len(hits) == 1 else None


def champion_key_from_raw(raw: Optional[str]) -> Optional[str]:
    """``rawChampionName``("game_character_displayname_KaiSa") → "KaiSa". 형식이 다르면 None.

    [Hypothesis] raw 이름 접미사가 DDragon id 와 같다는 관찰(대부분 챔피언에서 성립,
    예외 가능 — StaticData resolver 가 주입되면 그쪽을 우선한다).
    """
    prefix = "game_character_displayname_"
    if raw and isinstance(raw, str) and raw.startswith(prefix):
        key = raw[len(prefix):]
        return key or None
    return None


def _parse_items(raw_items: Any) -> tuple:
    """items 배열 → ItemSlot 튜플(슬롯 순)."""
    out = []
    if isinstance(raw_items, list):
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            out.append(ItemSlot(id=_i(it.get("itemID")), name=str(it.get("displayName") or ""),
                                count=_i(it.get("count"), 1), slot=_i(it.get("slot"))))
    out.sort(key=lambda s: s.slot)
    return tuple(out)


def _parse_spells(raw: Any) -> tuple:
    """summonerSpells → (stable_keys, display_names)."""
    from coach.live.spells import spell_key_from_raw, normalize_spell  # 순환 import 방지(지연)

    raw = _d(raw)
    keys, names = [], []
    for slot in ("summonerSpellOne", "summonerSpellTwo"):
        s = _d(raw.get(slot))
        name = str(s.get("displayName") or "")
        key = spell_key_from_raw(s.get("rawDisplayName")) or normalize_spell(name) or ""
        keys.append(key)
        names.append(name)
    return tuple(keys), tuple(names)


def _parse_active(ap: Mapping) -> ActivePlayerState:
    """activePlayer dict → ActivePlayerState."""
    stats_raw = _d(ap.get("championStats"))
    stats = {k: _f(v) for k, v in stats_raw.items() if isinstance(v, (int, float))}
    abilities = {}
    for k, v in _d(ap.get("abilities")).items():
        if k in ("Q", "W", "E", "R"):
            abilities[k] = _i(_d(v).get("abilityLevel"))
    return ActivePlayerState(
        riot_id=player_identity(ap),
        level=_i(ap.get("level")),
        current_gold=_f(ap.get("currentGold")),
        stats=stats,
        abilities=abilities,
        full_runes=_d(ap.get("fullRunes")),
        current_health=stats.get("currentHealth", 0.0),
        max_health=stats.get("maxHealth", 0.0),
        resource_value=stats.get("resourceValue", 0.0),
        resource_max=stats.get("resourceMax", 0.0),
    )


def parse_allgamedata(
    data: Mapping,
    *,
    champion_resolver: Optional[Callable[[str], Optional[str]]] = None,
    perspective_team: Optional[str] = None,
) -> GameState:
    """``/liveclientdata/allgamedata`` JSON(dict) → GameState.

    Parameters
    ----------
    data : 원본 JSON dict. 누락 키는 기본값으로 채운다(예외를 던지지 않음).
    champion_resolver : 표시명 → DDragon id 해석기(예 ``lambda n: sd.champion_by_display_name(n).key``).
        없거나 None 을 돌려주면 ``rawChampionName`` 접미사로 대체한다.
    perspective_team : activePlayer 가 없을 때(관전/리플레이) 아군으로 볼 팀. 기본 "ORDER".
        activePlayer 가 있으면 무시(내 팀이 아군).

    Returns
    -------
    GameState. 관전 모드면 ``me=None`` 이고 모든 ``is_me=False``.
    """
    data = _d(data)
    gd = _d(data.get("gameData"))
    ap_raw = data.get("activePlayer")
    # 관전 모드에서는 activePlayer 키가 없거나 {"error": ...} 형태로 온다.
    me = None
    if isinstance(ap_raw, dict) and ap_raw and "error" not in ap_raw:
        me = _parse_active(ap_raw)
    raw_players = [p for p in (data.get("allPlayers") or []) if isinstance(p, dict)]
    me_idx = _find_me_index(ap_raw, raw_players) if me is not None else None
    my_team = str(raw_players[me_idx].get("team") or "") if me_idx is not None else None
    ally_team = my_team or (perspective_team or "ORDER").upper()

    players = []
    for idx, p in enumerate(raw_players):
        ident = player_identity(p)
        is_me = idx == me_idx
        team = str(p.get("team") or "")
        champ = str(p.get("championName") or "")
        key = None
        if champion_resolver is not None and champ:
            try:
                key = champion_resolver(champ)
            except Exception:  # 주입 객체의 실패가 파싱을 막지 않게
                key = None
        if not key:
            key = champion_key_from_raw(p.get("rawChampionName"))
        spell_keys, spell_names = _parse_spells(p.get("summonerSpells"))
        runes = _d(p.get("runes"))
        keystone = _d(runes.get("keystone")).get("displayName")
        trees = tuple((_i(_d(runes.get(k)).get("id")), str(_d(runes.get(k)).get("displayName") or ""))
                      for k in ("primaryRuneTree", "secondaryRuneTree") if _d(runes.get(k)))
        sc = _d(p.get("scores"))
        players.append(PlayerState(
            riot_id=ident,
            champion=champ,
            champion_key=key,
            team=team,
            is_ally=(team == ally_team),
            is_me=is_me,
            position=str(p.get("position") or "").upper(),
            level=_i(p.get("level")),
            items=_parse_items(p.get("items")),
            summoner_spells=spell_keys,
            summoner_spell_names=spell_names,
            keystone=str(keystone) if keystone else None,
            kills=_i(sc.get("kills")),
            deaths=_i(sc.get("deaths")),
            assists=_i(sc.get("assists")),
            cs=_i(sc.get("creepScore")),
            is_dead=bool(p.get("isDead", False)),
            respawn_timer=_f(p.get("respawnTimer")),
            rune_trees=trees,
            skin_id=_i(p.get("skinID")),
        ))

    events = []
    ev_root = data.get("events")
    ev_list = _d(ev_root).get("Events") if isinstance(ev_root, dict) else ev_root
    if isinstance(ev_list, list):
        for e in ev_list:
            if not isinstance(e, dict):
                continue
            rest = {k: v for k, v in e.items() if k not in ("EventID", "EventName", "EventTime")}
            events.append(GameEvent(id=_i(e.get("EventID")), name=str(e.get("EventName") or ""),
                                    time=_f(e.get("EventTime")), data=rest))
    events.sort(key=lambda ev: (ev.time, ev.id))

    return GameState(
        game_time=_f(gd.get("gameTime")),
        game_mode=str(gd.get("gameMode") or ""),
        map_number=_i(gd.get("mapNumber")),
        me=me,
        players=tuple(players),
        events=tuple(events),
        map_terrain=str(gd.get("mapTerrain") or ""),
    )


def team_of_name(state: GameState, name: Optional[str]) -> Optional[str]:
    """이벤트의 KillerName 등 이름 → 팀("ORDER"/"CHAOS"). 플레이어가 아니면(미니언 등) None.

    이벤트의 이름은 riotId 의 게임네임 부분 또는 summonerName 으로 온다(버전에 따라 다름).
    """
    if not name:
        return None
    base = str(name).split("#")[0]
    for p in state.players:
        if p.riot_id == name:
            return p.team
    for p in state.players:
        if p.riot_id.split("#")[0] == base:
            return p.team
    return None

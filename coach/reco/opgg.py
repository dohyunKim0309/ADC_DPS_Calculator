"""OP.GG 빌드 통계 — 엔진이 모르는 챔피언의 통계 추천용 데이터(스펙 2026-12-15 §3).

OP.GG 공식 MCP 서버(`https://mcp-api.op.gg/mcp`, 키 없음)의 `lol_get_champion_analysis` 로 챔피언·포지션의
시작템·신발·코어 순서·4~6번째 후보·표본·승률을 받고, `lol_list_lane_meta_champions` 로 최다 포지션을 고른다.

- 보내는 것: 챔피언·포지션·모드·언어·티어·필드 목록·`client_app`("lolcoach/1.0")뿐. 소환사 도구·Riot ID 는 쓰지 않는다.
- (챔피언, 포지션, 패치)마다 **한 번만** 받아 `~/.lolcoach/cache/builds/<패치>/<CHAMP>_<position>.json` 에 캐시한다.
  레인 메타는 같은 폴더의 `_lane_meta.json`. 네트워크·해석이 실패하면 더 낮은 패치 폴더의 같은 파일을 낡음(stale)으로 쓴다.
- 표준 라이브러리(urllib)만 쓴다. `load_build` 는 예외를 밖으로 내지 않는다(게임 루프 보호).

[Hypothesis] OP.GG 약관은 자동 수집을 금지하지만 MCP 서버가 앱 연동을 전제한다고 보고, 개인·저빈도(패치당
챔피언·포지션 1회)로만 쓴다. 지역 구분 인자가 없어 전 지역 집계로 보인다.

응답 형식(2026-12-15 실호출로 확인): `result.content[0].text` 는 압축 텍스트다. 앞에 `class Name: f1,f2` 헤더 줄들,
빈 줄, 그다음 생성자 식 하나(`Name(...)`). 생성자의 위치 인자는 **그 클래스 헤더의 필드 순서**로 붙는다 — 요청한
필드 순서가 아니다. 예: 진 분석 응답의 `Data` 헤더는 `summary,core_items,boots,starter_items,last_items,fourth_items,…`
이라 첫 번째 목록은 `last_items`(최종 인벤토리 인기)이고 `fourth_items` 는 그다음이다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

OPGG_MCP_URL = "https://mcp-api.op.gg/mcp"
CLIENT_APP = "lolcoach/1.0"
PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "lolcoach", "version": "1.0"}
DEFAULT_TIMEOUT_S = 8.0

ANALYSIS_TOOL = "lol_get_champion_analysis"
LANE_META_TOOL = "lol_list_lane_meta_champions"
GAME_MODE = "ranked"
LANG = "ko_KR"
# op.gg 사이트 기본 필터와 같게 한다(스펙 내 결정). 2026-12-15 실호출: 진 adc 표본이 tier 생략·"emerald_plus"
# 모두 180746판, "all" 은 621894판이었다 → 도구 설명의 "생략하면 전 티어"와 달리 생략값이 에메랄드+로 보인다.
TIER = "emerald_plus"

# 픽스처(tests/coach/fixtures/opgg/jhin_adc_ko.json)를 받은 요청과 같은 목록.
ANALYSIS_FIELDS = (
    "champion",
    "position",
    "data.starter_items.{ids[],ids_names[],pick_rate,play,win}",
    "data.boots.{ids[],ids_names[],pick_rate,play,win}",
    "data.core_items.{ids[],ids_names[],pick_rate,play,win}",
    "data.fourth_items[].{ids[],ids_names[],pick_rate,play,win}",
    "data.{fifth_items,sixth_items}",
    "data.last_items[].{ids[],ids_names[],pick_rate,play,win}",
    "data.summary.average_stats.{pick_rate,play,win_rate,tier}",
    "data.trends.pick.{created_at,rank,rate,version}",
)
OPGG_LANES = ("top", "jungle", "mid", "adc", "support")
LANE_META_FIELDS = tuple(f"data.positions.{lane}[].{{champion,play,role_rate}}" for lane in OPGG_LANES)
LATER_SLOTS = ("fourth_items", "fifth_items", "sixth_items")

LANE_META_FILE = "_lane_meta.json"
CACHE_SCHEMA = 1
# 패치 첫날 OP.GG 가 아직 지난 패치 자료를 줄 때(자료 버전 ≠ 캐시 폴더 패치) 그 캐시를 다시 받기까지의 시간.
PROVISIONAL_REFETCH_S = 12 * 3600.0

# Live Client `position`(BOTTOM 등) → OP.GG 포지션.
_LIVE_TO_OPGG = {"BOTTOM": "adc", "UTILITY": "support", "MIDDLE": "mid", "JUNGLE": "jungle", "TOP": "top"}


class OpggError(RuntimeError):
    """OP.GG MCP 호출 실패(HTTP 오류, JSON-RPC error, 도구 오류, 해석할 수 없는 본문)."""


class _SessionExpired(OpggError):
    """세션 id 를 붙인 요청에 404 — MCP 규약상 세션이 끝났으니 다시 initialize 해야 한다."""


# ── 압축 텍스트 해석 ──────────────────────────────────────────────────────
_CLASS_RE = re.compile(r"^class\s+([A-Za-z_]\w*)\s*:\s*(.*)$")
_IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_STRING_RE = re.compile(r'"(?:[^"\\]|\\.)*"', re.S)
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
_LITERALS = {"null": None, "None": None, "true": True, "True": True, "false": False, "False": False}


def parse_compact(text: str) -> dict:
    """OP.GG 압축 텍스트를 중첩 dict 로 바꾼다.

    text: `class X: a,b` 헤더 줄들 + 생성자 식 하나(`X(1,[Y("s")])`). 생성자는 헤더의 필드 이름을 키로 하는 dict,
    `[...]` 는 list, 문자열은 JSON 문자열 규칙, 숫자는 int/float 가 된다.
    반환: 최상위 생성자의 dict. 헤더와 인자 수가 다르거나, 모르는 클래스·남는 글자가 있으면 ValueError.
    """
    classes: dict[str, list[str]] = {}
    body: list[str] = []
    for line in str(text or "").splitlines():
        m = _CLASS_RE.match(line.strip())
        if m and not body:
            classes[m.group(1)] = [f.strip() for f in m.group(2).split(",") if f.strip()]
        elif line.strip():
            body.append(line)
    if not classes or not body:
        raise ValueError("압축 응답에 헤더나 본문이 없다")
    value = _CompactParser("\n".join(body), classes).parse()
    if not isinstance(value, dict):
        raise ValueError("압축 응답의 최상위가 생성자가 아니다")
    return value


class _CompactParser:
    """`parse_compact` 의 재귀 하강 파서. src = 본문 식, classes = 클래스 이름 → 필드 목록."""

    def __init__(self, src: str, classes: dict[str, list[str]]):
        """src = 본문 식, classes = 헤더의 클래스 → 필드 목록. i = 읽는 위치."""
        self.s = src
        self.i = 0
        self.classes = classes

    def parse(self) -> Any:
        """식 하나를 읽고, 뒤에 남는 글자가 없는지 확인한다."""
        value = self._value()
        self._ws()
        if self.i != len(self.s):
            raise ValueError(f"압축 응답 {self.i} 위치에 남는 글자: {self.s[self.i:self.i + 20]!r}")
        return value

    def _ws(self) -> None:
        """공백을 건너뛴다."""
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def _peek(self) -> str:
        """공백 뒤 다음 글자(끝이면 빈 문자열). 위치는 공백 뒤로 옮긴다."""
        self._ws()
        return self.s[self.i] if self.i < len(self.s) else ""

    def _expect(self, ch: str) -> None:
        """다음 글자가 ch 여야 한다(아니면 ValueError). 맞으면 넘어간다."""
        if self._peek() != ch:
            raise ValueError(f"압축 응답 {self.i} 위치에 {ch!r} 가 와야 한다")
        self.i += 1

    def _value(self) -> Any:
        """값 하나: 문자열 · 목록 · 숫자 · 리터럴(null/true/false) · 생성자 `Name(...)`(헤더 필드로 dict)."""
        c = self._peek()
        if c == '"':
            m = _STRING_RE.match(self.s, self.i)
            if not m:
                raise ValueError(f"압축 응답 {self.i} 위치의 문자열이 닫히지 않았다")
            self.i = m.end()
            return json.loads(m.group(0))
        if c == "[":
            return self._seq("[", "]")
        if c == "-" or c.isdigit():
            m = _NUMBER_RE.match(self.s, self.i)
            if not m:
                raise ValueError(f"압축 응답 {self.i} 위치의 숫자를 읽을 수 없다")
            self.i = m.end()
            tok = m.group(0)
            return float(tok) if any(ch in tok for ch in ".eE") else int(tok)
        m = _IDENT_RE.match(self.s, self.i)
        if not m:
            raise ValueError(f"압축 응답 {self.i} 위치에서 값을 읽을 수 없다: {c!r}")
        name = m.group(0)
        self.i = m.end()
        if self._peek() != "(":
            if name in _LITERALS:
                return _LITERALS[name]
            raise ValueError(f"압축 응답의 모르는 이름: {name}")
        fields = self.classes.get(name)
        if fields is None:
            raise ValueError(f"압축 응답의 헤더에 없는 클래스: {name}")
        args = self._seq("(", ")")
        if len(args) != len(fields):
            raise ValueError(f"{name}: 헤더 필드 {len(fields)}개, 인자 {len(args)}개")
        return dict(zip(fields, args))

    def _seq(self, open_: str, close: str) -> list:
        """`open_ v, v, ... close` 를 list 로."""
        self._expect(open_)
        out: list = []
        if self._peek() == close:
            self.i += 1
            return out
        while True:
            out.append(self._value())
            c = self._peek()
            if c == ",":
                self.i += 1
                continue
            if c == close:
                self.i += 1
                return out
            raise ValueError(f"압축 응답 {self.i} 위치에 ',' 나 {close!r} 가 와야 한다")


# ── 이름·포지션 ───────────────────────────────────────────────────────────
def opgg_champion_name(name_en: str) -> str:
    """챔피언 영어 이름 → OP.GG 도구의 UPPER_SNAKE_CASE 이름.

    아포스트로피·마침표는 지우고, 나머지 영숫자 아닌 글자 묶음은 `_` 로 바꾼다.
    "Miss Fortune"→"MISS_FORTUNE", "Kai'Sa"→"KAISA", "Dr. Mundo"→"DR_MUNDO", "Nunu & Willump"→"NUNU_WILLUMP".
    (2026-12-15 실호출: MISS_FORTUNE·KAISA·DR_MUNDO·NUNU_WILLUMP·JARVAN_IV·CHOGATH·KSANTE·RENATA_GLASC·WUKONG 모두 통함.)
    """
    s = re.sub(r"['’.]", "", str(name_en or ""))
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()


def opgg_position(live_position: str | None) -> str | None:
    """Live Client 포지션(BOTTOM·UTILITY·MIDDLE·JUNGLE·TOP) → OP.GG 포지션. 빈 값·NONE·그 외는 None."""
    return _LIVE_TO_OPGG.get(str(live_position or "").strip().upper())


def patch_of(version: str) -> str:
    """DDragon 버전 "16.24.1" → 캐시 폴더용 패치 "16.24"(앞 두 자리)."""
    return ".".join(str(version).split(".")[:2])


def default_cache_root() -> Path:
    """기본 캐시 루트 `~/.lolcoach/cache/builds`(부를 때의 HOME 기준)."""
    return Path.home() / ".lolcoach" / "cache" / "builds"


# ── 빌드 통계 ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class BuildStats:
    """한 챔피언·포지션의 OP.GG 빌드 통계(스냅샷에 없는 아이템 id 는 뺀 상태).

    champion_key: DDragon 키("Jhin"). position: OP.GG 포지션("adc"). version: OP.GG 데이터 패치("16.24").
    core: 코어 3개 순서. boots: 1순위 신발. starter: 시작템.
    later: 4·5·6번째 순번마다 후보 아이템 id(응답 순서, 인기순). later[0] 이 4번째 순번.
    sample: 표본(판 수). win_rate: 평균 승률(0~1). fetched_at: 받은 시각(epoch 초).
    stale: 이번 패치 자료를 못 받아 더 낮은 패치 캐시를 쓴 경우 True.
    """
    champion_key: str
    position: str
    version: str
    core: tuple[int, ...]
    boots: tuple[int, ...]
    starter: tuple[int, ...]
    later: tuple[tuple[int, ...], ...]
    sample: int
    win_rate: float
    fetched_at: float
    stale: bool = False


def _get(d: Any, *path: str) -> Any:
    """중첩 dict 를 안전하게 내려간다. 중간이 dict 가 아니면 None."""
    for k in path:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _ids(block: Any, sd) -> list[int]:
    """`{ids: [...]}` 블록의 정수 id 목록. sd 가 있으면 스냅샷에 없는 id 를 버린다."""
    out: list[int] = []
    for raw in (block.get("ids") if isinstance(block, dict) else None) or []:
        try:
            iid = int(raw)
        except (TypeError, ValueError):
            continue
        if sd is not None and sd.get_item(iid) is None:
            continue
        out.append(iid)
    return out


def build_stats_from_analysis(analysis: dict, champion_key: str, position: str, sd, *,
                              fetched_at: float = 0.0, stale: bool = False) -> BuildStats:
    """`parse_compact` 한 분석 응답 → BuildStats.

    analysis: `{"data": {...}}` 형태. sd: StaticData(없는 아이템 id 를 버리는 데 쓴다. None 이면 거르지 않는다).
    later 는 fourth/fifth/sixth_items 순번마다 후보들의 id 를 응답 순서대로 이어 붙인다(순번 안 중복 제거).
    코어 아이템이 하나도 남지 않으면 ValueError(쓸 수 있는 빌드가 아니다).
    """
    data = _get(analysis, "data")
    if not isinstance(data, dict):
        raise ValueError("분석 응답에 data 가 없다")
    core = tuple(_ids(data.get("core_items"), sd))
    if not core:
        raise ValueError("분석 응답에 쓸 수 있는 코어 아이템이 없다")
    later: list[tuple[int, ...]] = []
    for slot in LATER_SLOTS:
        seen: list[int] = []
        entries = data.get(slot)
        for entry in entries if isinstance(entries, list) else []:
            for iid in _ids(entry, sd):
                if iid not in seen:
                    seen.append(iid)
        later.append(tuple(seen))
    avg = _get(data, "summary", "average_stats") or {}
    return BuildStats(
        champion_key=champion_key, position=position,
        version=str(_get(data, "trends", "pick", "version") or ""),
        core=core, boots=tuple(_ids(data.get("boots"), sd)), starter=tuple(_ids(data.get("starter_items"), sd)),
        later=tuple(later), sample=int(avg.get("play") or 0), win_rate=float(avg.get("win_rate") or 0.0),
        fetched_at=float(fetched_at), stale=stale)


def most_played_position(lane_meta: dict, champion_key: str, sd) -> str | None:
    """레인 메타(`parse_compact` 결과)에서 그 챔피언의 `play` 가 가장 큰 레인(OP.GG 포지션). 없으면 None.

    레인 메타의 `champion` 은 요청 언어의 **표시 이름**이다(ko_KR "진"·"미스 포츈", en_US "Kai'Sa"·"Wukong" —
    2026-12-15 실호출 확인) → `sd.champion(이름)` 으로 DDragon 키를 찾아 맞춘다.
    """
    want = sd.champion(champion_key)
    key = want.key if want is not None else champion_key
    positions = _get(lane_meta, "data", "positions")
    best: tuple[str, float] | None = None
    for lane, entries in (positions or {}).items():
        if lane not in OPGG_LANES or not isinstance(entries, list):
            continue
        for e in entries:
            if not isinstance(e, dict):
                continue
            c = sd.champion(str(e.get("champion") or ""))
            if c is None or c.key != key:
                continue
            play = float(e.get("play") or 0)
            if best is None or play > best[1]:
                best = (lane, play)
    return best[0] if best else None


# ── MCP 클라이언트 ────────────────────────────────────────────────────────
Transport = Callable[[dict, dict], "tuple[int, dict, str]"]


class OpggClient:
    """OP.GG MCP(Streamable HTTP) 최소 클라이언트. 한 인스턴스가 세션 하나를 재사용한다(스레드 하나에서 쓴다).

    흐름: `initialize` → 응답 헤더 `mcp-session-id` 를 이후 요청에 `Mcp-Session-Id` 로 → `notifications/initialized`
    → `tools/call`. 응답 본문은 JSON 이거나 SSE(`data: {...}` 줄)다. 세션 id 를 붙인 요청이 404 면 한 번 다시 연결한다.

    transport: `(payload: dict, headers: dict) -> (status, headers, body)` 를 주입할 수 있다(테스트용).
    기본은 urllib 로 `url` 에 POST 한다(`timeout` 초).
    """

    def __init__(self, url: str = OPGG_MCP_URL, client_app: str = CLIENT_APP, timeout: float = DEFAULT_TIMEOUT_S,
                 transport: Transport | None = None):
        """인자는 클래스 설명 참고. 세션은 첫 도구 호출 때 연다."""
        self.url = url
        self.client_app = client_app
        self.timeout = timeout
        self._transport = transport if transport is not None else self._urllib_transport
        self._session_id: str | None = None
        self._protocol_version: str | None = None  # initialize 에서 협상한 버전(이후 요청 헤더)
        self._initialized = False
        self._next_id = 0

    # ── 공개 도구 ──
    def champion_analysis(self, champion: str, position: str) -> dict:
        """`lol_get_champion_analysis` → `parse_compact` 결과. champion 은 OP.GG 이름("JHIN"), position 은 "adc" 등."""
        args = {"game_mode": GAME_MODE, "champion": champion, "position": position, "lang": LANG,
                "tier": TIER, "desired_output_fields": list(ANALYSIS_FIELDS), "client_app": self.client_app}
        return parse_compact(self.call_tool(ANALYSIS_TOOL, args))

    def lane_meta(self) -> dict:
        """`lol_list_lane_meta_champions`(전 레인) → `parse_compact` 결과(`data.positions.<lane>[]`)."""
        args = {"position": "all", "lang": LANG, "desired_output_fields": list(LANE_META_FIELDS),
                "client_app": self.client_app}
        return parse_compact(self.call_tool(LANE_META_TOOL, args))

    def call_tool(self, name: str, arguments: dict) -> str:
        """`tools/call` 을 보내고 압축 텍스트(`class ` 로 시작하는 첫 text 콘텐츠)를 돌려준다. 실패하면 OpggError.

        세션 만료(세션 id 를 붙인 요청에 404)는 세션 열기 단계(initialized 알림 포함)든 도구 호출이든 한 번 다시
        연결해 재시도한다 — 오래 사는 클라이언트가 회복하게.
        """
        params = {"name": name, "arguments": arguments}
        try:
            self._ensure_session()
            result = self._request("tools/call", params)
        except _SessionExpired:
            self._initialized = False
            self._ensure_session()
            result = self._request("tools/call", params)
        content = result.get("content") if isinstance(result, dict) else None
        texts = [c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
        if isinstance(result, dict) and result.get("isError"):
            raise OpggError(f"{name}: 도구 오류: {(texts or [''])[0][:200]}")
        for t in texts:
            if t.lstrip().startswith("class "):
                return t
        raise OpggError(f"{name}: 압축 텍스트 응답이 없다")

    # ── 세션·전송 ──
    def _ensure_session(self) -> None:
        """세션이 없으면 initialize + notifications/initialized.

        initialize 는 늘 새 세션으로 보낸다(지난 세션 id·프로토콜 헤더를 먼저 지운다). 알림이 404 면 _SessionExpired
        (call_tool 의 복구 경로가 받는다), 그 밖의 HTTP 오류면 OpggError — 둘 다 다음 호출에서 처음부터 다시 연다.
        """
        if self._initialized:
            return
        self._session_id = None
        self._protocol_version = None
        result, headers = self._request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                                       "clientInfo": dict(CLIENT_INFO)}, with_headers=True)
        self._session_id = headers.get("mcp-session-id") or None
        negotiated = result.get("protocolVersion") if isinstance(result, dict) else None
        self._protocol_version = str(negotiated or PROTOCOL_VERSION)
        status, _, _ = self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if status == 404 and self._session_id:
            raise _SessionExpired("notifications/initialized: 세션 만료(HTTP 404)")
        if status >= 400:
            raise OpggError(f"notifications/initialized: HTTP {status}")
        self._initialized = True

    def _headers(self) -> dict:
        """요청 헤더. initialize 뒤에는 `Mcp-Session-Id`(서버가 줬으면)와 `MCP-Protocol-Version` 을 붙인다
        (MCP 2025-06-18: 협상한 버전을 이후 모든 HTTP 요청에 보내야 한다)."""
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        if self._protocol_version:
            h["MCP-Protocol-Version"] = self._protocol_version
        return h

    def _send(self, payload: dict) -> tuple[int, dict, str]:
        """transport 호출. 응답 헤더 이름은 소문자로 맞춘다."""
        status, headers, body = self._transport(payload, self._headers())
        return int(status), {str(k).lower(): v for k, v in (headers or {}).items()}, body or ""

    def _request(self, method: str, params: dict, *, with_headers: bool = False):
        """JSON-RPC 요청 하나. 반환: result(with_headers 면 (result, 응답 헤더)). 오류면 OpggError."""
        self._next_id += 1
        rid = self._next_id
        status, headers, body = self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        if status == 404 and self._session_id:
            raise _SessionExpired(f"{method}: 세션 만료(HTTP 404)")
        if status >= 400:
            raise OpggError(f"{method}: HTTP {status}")
        msg = _decode_message(body, headers.get("content-type", ""), rid)
        if "error" in msg:
            err = msg["error"] if isinstance(msg["error"], dict) else {"message": msg["error"]}
            raise OpggError(f"{method}: JSON-RPC 오류 {err.get('code')}: {str(err.get('message'))[:200]}")
        result = msg.get("result")
        return (result, headers) if with_headers else result

    def _urllib_transport(self, payload: dict, headers: dict) -> tuple[int, dict, str]:
        """기본 transport: urllib POST. HTTP 오류 코드는 예외 대신 (status, headers, body) 로 돌려준다."""
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode("utf-8"), headers=headers,
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, dict(resp.headers.items()), resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace") if e.fp is not None else ""
            return e.code, dict(e.headers.items()) if e.headers is not None else {}, body


def _decode_message(body: str, content_type: str, rid: int) -> dict:
    """응답 본문(JSON 또는 SSE)에서 id 가 rid 인 JSON-RPC 응답을 찾는다. 없으면 OpggError."""
    text = (body or "").strip()
    if not text:
        raise OpggError("빈 응답")
    if "text/event-stream" in content_type.lower() or not text.startswith(("{", "[")):
        messages = _sse_messages(text)
    else:
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            raise OpggError(f"JSON 해석 실패: {e}") from e
        messages = obj if isinstance(obj, list) else [obj]
    for m in messages:
        if isinstance(m, dict) and m.get("id") == rid and ("result" in m or "error" in m):
            return m
    raise OpggError(f"id {rid} 의 응답이 없다")


def _sse_messages(text: str) -> list:
    """SSE 본문 → 이벤트마다 `data:` 줄을 이어 붙여 JSON 으로 읽은 목록(읽을 수 없는 이벤트는 건너뛴다)."""
    out: list = []
    for block in re.split(r"\r?\n\r?\n", text):
        data = [ln[5:].lstrip(" ") if ln.startswith("data:") else None for ln in block.splitlines()]
        data = [d for d in data if d is not None]
        if not data:
            continue
        try:
            out.append(json.loads("\n".join(data)))
        except json.JSONDecodeError:
            continue
    return out


# ── 캐시 ──────────────────────────────────────────────────────────────────
def _read_json(path: Path) -> dict | None:
    """캐시 파일 읽기. 없거나 깨졌으면 None."""
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return obj if isinstance(obj, dict) and obj.get("schema") == CACHE_SCHEMA else None


def _write_json(path: Path, obj: dict) -> None:
    """임시 파일에 쓰고 바꿔 끼운다(쓰는 도중 끊겨도 반쪽 파일이 남지 않게)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _older_patch_dirs(root: Path, patch: str) -> list[Path]:
    """root 아래 `<major>.<minor>` 폴더 중 patch 보다 낮은 것, 높은 순(16.23, 16.9, …)."""
    try:
        cur = tuple(int(x) for x in patch.split("."))
    except ValueError:
        return []
    found = []
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    for p in children:
        if p.is_dir() and re.fullmatch(r"\d+\.\d+", p.name):
            ver = tuple(int(x) for x in p.name.split("."))
            if ver < cur:
                found.append((ver, p))
    return [p for _, p in sorted(found, reverse=True)]


def _cached(root: Path, patch: str, filename: str, fetch: Callable[[], dict],
            check: Callable[[dict], Any],
            needs_refresh: Callable[[dict], bool] | None = None) -> tuple[dict | None, bool]:
    """이번 패치 캐시 → (없으면) fetch 후 저장 → (실패하면) 더 낮은 패치 캐시. 반환 (payload, stale).

    check(payload) 가 예외를 내면 쓸 수 없는 payload 로 본다(받은 것이면 저장하지 않는다).
    needs_refresh(이번 패치 캐시) 가 참이면 그 캐시는 임시다: 다시 받아 보고, 실패하면 그 캐시를 그대로 쓴다
    (지우거나 덮어쓰지 않는다).
    """
    path = root / patch / filename
    current = _read_json(path)
    if current is not None:
        try:
            check(current)
        except Exception as e:  # noqa: BLE001 — 깨진 캐시는 새로 받는다
            log.warning("OP.GG 캐시를 쓸 수 없어 다시 받는다(%s): %s", path.name, e)
            current = None
    if current is not None:
        if needs_refresh is None or not needs_refresh(current):
            return current, False
        log.info("OP.GG 임시 캐시를 다시 받는다(%s)", path.name)
    try:
        payload = fetch()
        check(payload)
    except Exception as e:  # noqa: BLE001 — 네트워크·해석 실패는 낡은 캐시로 대신한다
        log.warning("OP.GG 자료를 받지 못했다(%s): %s", filename, e)
    else:
        try:
            _write_json(path, payload)
        except OSError as e:  # 캐시를 못 써도 받은 자료는 쓴다(다음 실행에서 다시 받는다)
            log.warning("OP.GG 캐시를 쓰지 못했다(%s): %s", path, e)
        return payload, False
    if current is not None:  # 임시 캐시를 다시 받지 못했다 → 예전 것을 그대로 쓴다
        return current, False
    for older in _older_patch_dirs(root, patch):
        payload = _read_json(older / filename)
        if payload is None:
            continue
        try:
            check(payload)
        except Exception:  # noqa: BLE001
            continue
        log.info("OP.GG 지난 패치 캐시 사용: %s/%s", older.name, filename)
        return payload, True
    return None, False


def load_build(champion_key: str, live_position: str | None, sd, *, client: OpggClient | None = None,
               cache_root: str | Path | None = None, now: float | None = None) -> BuildStats | None:
    """챔피언의 OP.GG 빌드 통계. 예외를 밖으로 내지 않는다(실패하면 None).

    champion_key: DDragon 키("Jhin") 또는 sd 가 아는 이름. live_position: Live Client 포지션 —
    빈 값·NONE 이면 레인 메타에서 그 챔피언의 최다 포지션을 쓴다(연습 모드).
    sd: StaticData(패치 = `sd.version` 앞 두 자리, 아이템 id 검증). client: 기본은 새 OpggClient(필요할 때만 만든다).
    cache_root: 기본 `~/.lolcoach/cache/builds`. now: 받은 시각(기본 time.time()).
    캐시: `<cache_root>/<패치>/<CHAMP>_<position>.json`, 레인 메타 `<cache_root>/<패치>/_lane_meta.json`.
    이번 패치 자료를 못 받으면 더 낮은 패치 폴더의 같은 파일을 `stale=True` 로 돌려준다. 그것도 없으면 None.

    패치 첫날(컨트롤러 결정 2026-12-15): 받은 자료의 OP.GG 버전(`trends.pick.version`)이 캐시 폴더 패치와 다르면
    저장은 하되 임시로 본다 — 뒤의 호출에서 받은 지 PROVISIONAL_REFETCH_S(12시간)가 지났으면(`now` 기준) 다시 받고,
    다시 받기에 실패하면 예전 파일을 그대로 쓴다. 버전이 맞는 캐시는 다시 받지 않는다.
    """
    try:
        champ = sd.champion(champion_key)
        if champ is None:
            log.warning("OP.GG: 스냅샷에 없는 챔피언 %r", champion_key)
            return None
        name = opgg_champion_name(champ.name_en)
        patch = patch_of(sd.version)
        root = Path(cache_root) if cache_root is not None else default_cache_root()
        stamp = float(now) if now is not None else time.time()
        holder: list[OpggClient] = [client] if client is not None else []

        def get_client() -> OpggClient:
            """주입된 client, 없으면 네트워크가 필요할 때 처음 만든다."""
            if not holder:
                holder.append(OpggClient())
            return holder[0]

        position = opgg_position(live_position)
        if position is None:
            meta, _ = _cached(
                root, patch, LANE_META_FILE,
                fetch=lambda: {"schema": CACHE_SCHEMA, "fetched_at": stamp, "lane_meta": get_client().lane_meta()},
                check=lambda p: _require(_get(p, "lane_meta", "data", "positions"), "레인 메타에 positions 가 없다"))
            position = most_played_position(meta["lane_meta"], champ.key, sd) if meta else None
            if position is None:
                log.warning("OP.GG: %s 의 최다 포지션을 알 수 없다", champ.key)
                return None

        def to_stats(p: dict, stale: bool = False) -> BuildStats:
            """캐시 payload → BuildStats(지금 sd 로 아이템 id 를 다시 거른다). 캐시 검사에도 쓴다."""
            return build_stats_from_analysis(p["analysis"], champ.key, position, sd,
                                             fetched_at=float(p.get("fetched_at") or 0.0), stale=stale)

        def provisional_expired(p: dict) -> bool:
            """OP.GG 버전이 폴더 패치와 다르고(패치 첫날 지난 패치 자료) 받은 지 12시간이 지났는가."""
            version = str(_get(p, "analysis", "data", "trends", "pick", "version") or "")
            age = stamp - float(p.get("fetched_at") or 0.0)
            return version != patch and age > PROVISIONAL_REFETCH_S

        payload, stale = _cached(
            root, patch, f"{name}_{position}.json",
            fetch=lambda: {"schema": CACHE_SCHEMA, "fetched_at": stamp, "champion": name, "position": position,
                           "analysis": get_client().champion_analysis(name, position)},
            check=to_stats, needs_refresh=provisional_expired)
        if payload is None:
            return None
        return to_stats(payload, stale)
    except Exception as e:  # noqa: BLE001 — 게임 루프를 멈추지 않는다
        log.warning("OP.GG 빌드 통계 실패(%s): %s", champion_key, e)
        return None


def _require(value: Any, message: str) -> Any:
    """value 가 비었으면 ValueError(message). 캐시 검사용."""
    if not value:
        raise ValueError(message)
    return value

"""coach.reco.opgg 오프라인 테스트 — OP.GG MCP 응답 픽스처와 가짜 transport 만 쓴다(네트워크 금지).

픽스처(`tests/coach/fixtures/opgg/`)는 실제 OP.GG MCP `tools/call` 응답 본문 원문이다.
- `jhin_adc_ko.json`: lol_get_champion_analysis(JHIN, adc, ranked, ko_KR) — 2026-12-15 수집.
- `lane_meta_all.json`: lol_list_lane_meta_champions(position all, ko_KR) — 2026-12-15 수집.

압축 형식의 생성자 인자는 **헤더(`class X: a,b`)의 필드 순서**로 붙는다. 진 픽스처의 `Data` 헤더는
`summary,core_items,boots,starter_items,last_items,fourth_items,fifth_items,sixth_items,trends` 순서라
첫 번째 목록은 `last_items`(최종 아이템 인기: 3031·6697·6676), 그다음이 `fourth_items`(3036·3094·3031)다.
2026-12-15 실호출에서 `data.fourth_items` 만 요청하면 [3036, 3094, 3031] 이 온다는 것을 확인했다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from coach.data.static import StaticData
from coach.reco import opgg
from coach.reco.opgg import (
    BuildStats,
    OpggClient,
    build_stats_from_analysis,
    load_build,
    most_played_position,
    opgg_champion_name,
    opgg_position,
    parse_compact,
)

FIX = Path(__file__).parent / "fixtures" / "opgg"
JHIN_BODY = (FIX / "jhin_adc_ko.json").read_text(encoding="utf-8")
LANE_BODY = (FIX / "lane_meta_all.json").read_text(encoding="utf-8")


def _text(body: str) -> str:
    """JSON-RPC 응답 본문 → result.content[0].text(압축 형식)."""
    return json.loads(body)["result"]["content"][0]["text"]


JHIN_TEXT = _text(JHIN_BODY)
LANE_TEXT = _text(LANE_BODY)


@pytest.fixture(scope="module")
def sd():
    """16.24.1 스냅샷(오프라인)."""
    return StaticData.load("16.24.1", lang="ko_KR", allow_fetch=False)


# ── 가짜 transport ────────────────────────────────────────────────────────
class FakeTransport:
    """OpggClient 에 주입하는 가짜 HTTP. 받은 (payload, headers) 를 기록하고 메서드별로 응답한다.

    sse=True 면 tools/call 응답을 `text/event-stream`(`data: {...}` 줄)으로 준다.
    fail=True 면 모든 호출에서 OSError 를 낸다(네트워크 끊김).
    analysis_text 로 분석 도구의 압축 텍스트를 바꿔 끼울 수 있다.
    """

    def __init__(self, *, sse: bool = False, fail: bool = False, analysis_text: str | None = None):
        """옵션은 클래스 설명 참고. calls 에 (payload, headers) 를 쌓는다."""
        self.sse = sse
        self.fail = fail
        self.analysis_text = analysis_text
        self.calls: list[tuple[dict, dict]] = []

    @property
    def methods(self) -> list[str]:
        """받은 JSON-RPC 메서드 이름 순서."""
        return [p["method"] for p, _ in self.calls]

    def tool_calls(self) -> list[dict]:
        """tools/call 요청의 params 목록."""
        return [p["params"] for p, _ in self.calls if p["method"] == "tools/call"]

    def __call__(self, payload: dict, headers: dict):
        """transport 규약: (status, headers, body)."""
        self.calls.append((payload, dict(headers)))
        if self.fail:
            raise OSError("network down")
        method = payload["method"]
        if method == "initialize":
            body = {"jsonrpc": "2.0", "id": payload["id"],
                    "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                               "serverInfo": {"name": "fake-opgg", "version": "0"}}}
            return 200, {"Content-Type": "application/json", "mcp-session-id": "sess-123"}, json.dumps(body)
        if method == "notifications/initialized":
            return 202, {}, ""
        assert method == "tools/call", method
        name = payload["params"]["name"]
        src = JHIN_BODY if name == "lol_get_champion_analysis" else LANE_BODY
        body = json.loads(src)
        body["id"] = payload["id"]
        if name == "lol_get_champion_analysis" and self.analysis_text is not None:
            body["result"]["content"][0]["text"] = self.analysis_text
        text = json.dumps(body, ensure_ascii=False)
        if self.sse:
            return 200, {"Content-Type": "text/event-stream"}, f"event: message\ndata: {text}\n\n"
        return 200, {"Content-Type": "application/json"}, text


# ── 압축 형식 해석 ────────────────────────────────────────────────────────
def test_parse_compact_jhin():
    """헤더 필드 순서대로 생성자 인자를 붙여 중첩 dict 를 만든다."""
    d = parse_compact(JHIN_TEXT)
    assert d["champion"] == "진"
    assert d["position"] == "ADC"
    assert d["data"]["core_items"]["ids"] == [6697, 3046, 3031]
    assert d["data"]["core_items"]["ids_names"] == ["오만", "유령 무희", "무한의 대검"]
    assert d["data"]["boots"]["ids"] == [3009]
    assert d["data"]["starter_items"]["ids"] == [1120, 2003]
    # 헤더 순서: ...,starter_items,last_items,fourth_items,... → 첫 목록은 last_items 다.
    assert d["data"]["last_items"][0]["ids"] == [3031]
    assert d["data"]["fourth_items"][0]["ids"] == [3036]
    assert d["data"]["sixth_items"][2]["ids"] == [3095]
    assert d["data"]["trends"]["pick"]["version"] == "16.24"
    assert d["data"]["summary"]["average_stats"]["play"] == 180746
    assert d["data"]["summary"]["average_stats"]["win_rate"] == 0.5


def test_parse_compact_strings_and_literals():
    """문자열 안의 괄호·쉼표·이스케이프, 음수·소수·지수, null/true/false 를 다룬다."""
    text = ('class Root: a,b,c,d,e\nclass Sub: x\n\n'
            'Root("a(b),\\"c\\"",[-1,2.5,1e3],null,[true,false],Sub([]))')
    d = parse_compact(text)
    assert d == {"a": 'a(b),"c"', "b": [-1, 2.5, 1000.0], "c": None, "d": [True, False], "e": {"x": []}}


def test_parse_compact_rejects_bad_input():
    """헤더와 인자 수가 다르거나 모르는 클래스면 ValueError."""
    with pytest.raises(ValueError):
        parse_compact("class A: x,y\n\nA(1)")
    with pytest.raises(ValueError):
        parse_compact("class A: x\n\nB(1)")
    with pytest.raises(ValueError):
        parse_compact("class A: x\n\nA(1) trailing")


def test_parse_lane_meta():
    """레인 메타의 `champion` 은 요청 언어의 표시 이름이다(ko_KR 이면 "진")."""
    d = parse_compact(LANE_TEXT)
    lanes = d["data"]["positions"]
    assert set(lanes) == {"top", "jungle", "mid", "adc", "support"}
    jhin = [e for e in lanes["adc"] if e["champion"] == "진"]
    assert jhin and jhin[0]["play"] > 0


# ── BuildStats ────────────────────────────────────────────────────────────
def test_build_stats_from_fixture(sd):
    """코어·신발·시작템·4/5/6번째 후보·표본·승률·데이터 버전."""
    b = build_stats_from_analysis(parse_compact(JHIN_TEXT), "Jhin", "adc", sd, fetched_at=123.0)
    assert isinstance(b, BuildStats)
    assert (b.champion_key, b.position, b.version) == ("Jhin", "adc", "16.24")
    assert b.core == (6697, 3046, 3031)
    assert b.boots == (3009,)
    assert b.starter == (1120, 2003)
    assert b.later == ((3036, 3094, 3031), (3094, 3026, 3036), (3026, 3072, 3095))
    assert b.later[0] == (3036, 3094, 3031)
    assert b.sample == 180746
    assert b.win_rate == pytest.approx(0.5)
    assert b.fetched_at == 123.0 and b.stale is False


def test_unknown_ids_dropped(sd):
    """스냅샷에 없는 id(99999)는 결과에서 빠진다."""
    text = JHIN_TEXT.replace("CoreItems([6697,3046,3031]", "CoreItems([6697,99999,3046,3031]")
    text = text.replace("CoreItems([3036]", "CoreItems([99999,3036]")
    assert "99999" in text
    b = build_stats_from_analysis(parse_compact(text), "Jhin", "adc", sd, fetched_at=0.0)
    assert b.core == (6697, 3046, 3031)
    assert b.later[0] == (3036, 3094, 3031)


# ── 이름·포지션 ───────────────────────────────────────────────────────────
def test_opgg_names_and_positions():
    """영어 이름 → OP.GG UPPER_SNAKE_CASE, Live Client 포지션 → OP.GG 포지션."""
    assert opgg_champion_name("Miss Fortune") == "MISS_FORTUNE"
    assert opgg_champion_name("Kai'Sa") == "KAISA"
    assert opgg_champion_name("Jhin") == "JHIN"
    assert opgg_champion_name("Dr. Mundo") == "DR_MUNDO"
    assert opgg_champion_name("Nunu & Willump") == "NUNU_WILLUMP"
    assert opgg_position("BOTTOM") == "adc"
    assert opgg_position("UTILITY") == "support"
    assert opgg_position("MIDDLE") == "mid"
    assert opgg_position("JUNGLE") == "jungle"
    assert opgg_position("TOP") == "top"
    assert opgg_position("") is None
    assert opgg_position("NONE") is None
    assert opgg_position(None) is None


def test_most_played_position_from_lane_meta(sd):
    """레인 메타 픽스처로 진의 최다 포지션은 adc."""
    assert most_played_position(parse_compact(LANE_TEXT), "Jhin", sd) == "adc"


def test_most_played_position_picks_max_play(sd):
    """여러 레인에 나오면 play 가 가장 큰 레인. 한·영 표시 이름 모두 챔피언 키로 맞춘다. 없으면 None."""
    meta = {"data": {"positions": {
        "top": [{"champion": "Jhin", "play": 500, "role_rate": 0.2}],
        "adc": [{"champion": "진", "play": 100, "role_rate": 0.8}],
    }}}
    assert most_played_position(meta, "Jhin", sd) == "top"
    assert most_played_position(meta, "Ashe", sd) is None


# ── 클라이언트 프로토콜 ────────────────────────────────────────────────────
@pytest.mark.parametrize("sse", [False, True])
def test_client_session_flow(sse):
    """initialize → notifications/initialized → tools/call. 두 번째부터 세션 헤더와 MCP-Protocol-Version
    (MCP 2025-06-18 규약: initialize 뒤 모든 요청에 협상한 버전). SSE 도 같은 결과."""
    fake = FakeTransport(sse=sse)
    c = OpggClient(transport=fake)
    d = c.champion_analysis("JHIN", "adc")
    assert fake.methods == ["initialize", "notifications/initialized", "tools/call"]
    first_headers = fake.calls[0][1]
    assert "Mcp-Session-Id" not in first_headers
    assert "MCP-Protocol-Version" not in first_headers
    assert first_headers["Content-Type"] == "application/json"
    assert first_headers["Accept"] == "application/json, text/event-stream"
    for _, h in fake.calls[1:]:
        assert h["Mcp-Session-Id"] == "sess-123"
        assert h["MCP-Protocol-Version"] == "2025-06-18"
    init = fake.calls[0][0]["params"]
    assert init["protocolVersion"] == "2025-06-18"
    assert init["clientInfo"] == {"name": "lolcoach", "version": "1.0"}
    assert d == parse_compact(JHIN_TEXT)
    # 세션은 재사용한다: 두 번째 도구 호출 앞에 initialize 가 다시 오지 않는다.
    c.lane_meta()
    assert fake.methods == ["initialize", "notifications/initialized", "tools/call", "tools/call"]


def test_client_rpc_error_raises():
    """JSON-RPC error 응답은 예외(OpggError)로 바뀐다 — load_build 가 받아서 처리한다."""
    def transport(payload, headers):
        """initialize 는 정상, tools/call 은 JSON-RPC error."""
        if payload["method"] == "initialize":
            return 200, {"mcp-session-id": "s"}, json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": {}})
        if payload["method"] == "notifications/initialized":
            return 202, {}, ""
        return 200, {"Content-Type": "application/json"}, json.dumps(
            {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32600, "message": "bad tier"}})
    with pytest.raises(opgg.OpggError):
        OpggClient(transport=transport).champion_analysis("JHIN", "adc")


def test_client_reconnects_when_session_expires():
    """세션 id 를 붙인 tools/call 이 404 면 한 번 다시 initialize 하고 새 세션으로 다시 보낸다."""
    inner = FakeTransport()
    sessions = iter(["sess-old", "sess-new"])
    seen_tool_sessions: list[str] = []

    def transport(payload, headers):
        """첫 세션(sess-old)의 tools/call 에만 404, 다시 연 세션(sess-new)은 정상."""
        if payload["method"] == "initialize":
            status, h, body = inner(payload, headers)
            return status, dict(h, **{"mcp-session-id": next(sessions)}), body
        if payload["method"] == "tools/call":
            seen_tool_sessions.append(headers.get("Mcp-Session-Id"))
            if headers.get("Mcp-Session-Id") == "sess-old":
                return 404, {}, ""
        return inner(payload, headers)

    d = OpggClient(transport=transport).champion_analysis("JHIN", "adc")
    assert d["data"]["core_items"]["ids"] == [6697, 3046, 3031]
    assert seen_tool_sessions == ["sess-old", "sess-new"]


@pytest.mark.parametrize("notif_status", [500, 404])
def test_client_recovers_after_failed_initialized_notification(notif_status):
    """notifications/initialized 가 한 번 실패해도 오래 사는 클라이언트가 회복한다.

    다시 보내는 initialize 에는 지난 세션 헤더가 없다. 500 이면 그 호출은 실패하고 다음 호출이 다시 연결해 성공한다.
    404(세션 만료)면 같은 호출 안의 복구 경로에서 다시 연결해 바로 성공한다.
    """
    inner = FakeTransport()
    sessions = iter(["sess-1", "sess-2"])
    notif_results = iter([notif_status])  # 첫 알림만 실패, 그다음은 정상(202)
    init_headers: list[dict] = []
    tool_sessions: list[str | None] = []

    def transport(payload, headers):
        """첫 notifications/initialized 만 notif_status 로 실패시킨다. initialize 마다 새 세션 id."""
        method = payload["method"]
        if method == "initialize":
            init_headers.append(dict(headers))
            status, h, body = inner(payload, headers)
            return status, dict(h, **{"mcp-session-id": next(sessions)}), body
        if method == "notifications/initialized":
            status = next(notif_results, 202)
            if status != 202:
                return status, {}, ""
        if method == "tools/call":
            tool_sessions.append(headers.get("Mcp-Session-Id"))
        return inner(payload, headers)

    c = OpggClient(transport=transport)
    if notif_status == 500:
        with pytest.raises(opgg.OpggError):
            c.champion_analysis("JHIN", "adc")
    d = c.champion_analysis("JHIN", "adc")
    assert d["data"]["core_items"]["ids"] == [6697, 3046, 3031]
    assert len(init_headers) == 2
    assert all("Mcp-Session-Id" not in h and "MCP-Protocol-Version" not in h for h in init_headers)
    assert tool_sessions == ["sess-2"]


def test_request_arguments_are_minimal():
    """OP.GG 에 보내는 인자는 챔피언·포지션·모드·언어·티어·필드·client_app 뿐이다."""
    fake = FakeTransport()
    c = OpggClient(transport=fake)
    c.champion_analysis("JHIN", "adc")
    c.lane_meta()
    analysis, lane = fake.tool_calls()
    assert analysis["name"] == "lol_get_champion_analysis"
    args = analysis["arguments"]
    assert set(args) <= {"game_mode", "champion", "position", "lang", "tier",
                         "desired_output_fields", "client_app"}
    assert (args["game_mode"], args["champion"], args["position"]) == ("ranked", "JHIN", "adc")
    assert (args["lang"], args["tier"], args["client_app"]) == ("ko_KR", "emerald_plus", "lolcoach/1.0")
    assert "data.fourth_items[].{ids[],ids_names[],pick_rate,play,win}" in args["desired_output_fields"]
    assert all("summoner" not in f for f in args["desired_output_fields"])
    assert lane["name"] == "lol_list_lane_meta_champions"
    assert set(lane["arguments"]) <= {"position", "lang", "desired_output_fields", "client_app"}
    assert lane["arguments"]["position"] == "all"


# ── load_build · 캐시 ─────────────────────────────────────────────────────
def test_cache_roundtrip(sd, tmp_path):
    """첫 호출은 transport 를 부르고 캐시 파일을 쓴다. 같은 패치의 두 번째 호출은 부르지 않는다."""
    fake = FakeTransport()
    b1 = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=fake), cache_root=tmp_path, now=1000.0)
    assert fake.tool_calls() and b1 is not None
    path = tmp_path / "16.24" / "JHIN_adc.json"
    assert path.exists()
    assert b1.fetched_at == 1000.0 and b1.stale is False
    fake2 = FakeTransport()
    b2 = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=fake2), cache_root=tmp_path, now=2000.0)
    assert fake2.calls == []
    assert b2 == b1


HOUR = 3600.0
# 패치 첫날: OP.GG 가 아직 지난 패치("16.23") 자료를 주는 응답.
LAGGING_TEXT = JHIN_TEXT.replace('Pick("16.24"', 'Pick("16.23"')


def test_provisional_cache_refetched_after_12h(sd, tmp_path):
    """받은 자료의 버전이 캐시 폴더 패치와 다르면 임시: 12시간 안에는 그대로, 지나면 다시 받는다.
    버전이 맞는 캐시는 아무리 오래돼도 다시 받지 않는다."""
    assert LAGGING_TEXT != JHIN_TEXT
    path = tmp_path / "16.24" / "JHIN_adc.json"
    lag = FakeTransport(analysis_text=LAGGING_TEXT)
    b0 = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=lag), cache_root=tmp_path, now=1000.0)
    assert b0 is not None and b0.version == "16.23" and path.exists()

    early = FakeTransport()
    b1 = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=early), cache_root=tmp_path,
                    now=1000.0 + 11 * HOUR)
    assert early.calls == [] and b1 == b0

    late = FakeTransport()  # 이제 OP.GG 가 16.24 자료를 준다
    b2 = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=late), cache_root=tmp_path,
                    now=1000.0 + 13 * HOUR)
    assert late.tool_calls()
    assert b2.version == "16.24" and b2.fetched_at == 1000.0 + 13 * HOUR and b2.stale is False

    much_later = FakeTransport()
    b3 = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=much_later), cache_root=tmp_path,
                    now=1000.0 + 1000 * HOUR)
    assert much_later.calls == [] and b3 == b2


def test_provisional_refetch_failure_keeps_old(sd, tmp_path):
    """임시 캐시를 다시 받으려다 실패하면 예전 파일을 그대로 쓰고 지우거나 덮어쓰지 않는다."""
    path = tmp_path / "16.24" / "JHIN_adc.json"
    b0 = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=FakeTransport(analysis_text=LAGGING_TEXT)),
                    cache_root=tmp_path, now=1000.0)
    before = path.read_text(encoding="utf-8")
    down = FakeTransport(fail=True)
    b1 = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=down), cache_root=tmp_path,
                    now=1000.0 + 13 * HOUR)
    assert down.calls  # 다시 받으려고 시도했다
    assert b1 == b0 and b1.version == "16.23" and b1.fetched_at == 1000.0
    assert path.read_text(encoding="utf-8") == before


def test_stale_cache_on_network_error(sd, tmp_path):
    """이번 패치 캐시가 없고 네트워크가 끊기면 더 낮은 패치("16.23") 캐시를 stale=True 로 돌려준다."""
    good = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=FakeTransport()),
                      cache_root=tmp_path, now=1000.0)
    (tmp_path / "16.24").rename(tmp_path / "16.23")
    down = FakeTransport(fail=True)
    b = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=down), cache_root=tmp_path, now=3000.0)
    assert down.calls  # 시도는 했다
    assert b is not None and b.stale is True
    assert b.core == good.core and b.later == good.later


def test_network_error_without_cache_returns_none(sd, tmp_path):
    """캐시도 없고 네트워크도 안 되면 예외 없이 None. 더 높은 패치 폴더의 캐시는 쓰지 않는다."""
    load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=FakeTransport()), cache_root=tmp_path)
    (tmp_path / "16.24").rename(tmp_path / "16.25")
    b = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=FakeTransport(fail=True)),
                   cache_root=tmp_path)
    assert b is None


def test_bad_response_is_not_cached(sd, tmp_path):
    """해석할 수 없는 응답이면 None 을 돌려주고 캐시 파일을 쓰지 않는다."""
    fake = FakeTransport(analysis_text="not a compact response")
    b = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=fake), cache_root=tmp_path)
    assert b is None
    assert not (tmp_path / "16.24" / "JHIN_adc.json").exists()


def test_cache_write_failure_still_returns_fetched(sd, tmp_path):
    """캐시 폴더를 만들 수 없어도(같은 이름의 파일이 막고 있음) 받은 자료는 돌려준다."""
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    fake = FakeTransport()
    b = load_build("Jhin", "BOTTOM", sd, client=OpggClient(transport=fake), cache_root=blocker)
    assert fake.tool_calls()
    assert b is not None and b.stale is False and b.core == (6697, 3046, 3031)


def test_load_build_empty_position_uses_lane_meta(sd, tmp_path):
    """연습 모드(포지션 빈 값)면 레인 메타의 최다 포지션(진 → adc)으로 분석 도구를 부른다."""
    fake = FakeTransport()
    b = load_build("Jhin", "", sd, client=OpggClient(transport=fake), cache_root=tmp_path)
    names = [p["name"] for p in fake.tool_calls()]
    assert names == ["lol_list_lane_meta_champions", "lol_get_champion_analysis"]
    assert fake.tool_calls()[1]["arguments"]["position"] == "adc"
    assert b is not None and b.position == "adc"
    assert (tmp_path / "16.24" / "_lane_meta.json").exists()
    # 레인 메타도 패치마다 한 번: 두 번째는 네트워크를 쓰지 않는다.
    fake2 = FakeTransport()
    assert load_build("Jhin", "NONE", sd, client=OpggClient(transport=fake2), cache_root=tmp_path) == b
    assert fake2.calls == []


def test_load_build_unknown_champion_returns_none(sd, tmp_path):
    """스냅샷에 없는 챔피언이면 네트워크를 쓰지 않고 None."""
    fake = FakeTransport()
    assert load_build("NotAChampion", "BOTTOM", sd, client=OpggClient(transport=fake), cache_root=tmp_path) is None
    assert fake.calls == []

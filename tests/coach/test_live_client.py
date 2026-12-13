"""coach.live.client / recorder — 네트워크 없이 가짜 세션·녹화 파일로 검증."""
import gzip
import json
import threading
from pathlib import Path

import pytest
import requests

from coach.live.client import LiveClient, ReplaySource, is_loopback
from coach.live.recorder import Recorder, load_recording

FIX = Path(__file__).parent / "fixtures" / "live"
REPLAY = FIX / "replay_early_0350.jsonl.gz"
EARLY = json.loads((FIX / "allgamedata_early_0330.json").read_text("utf-8"))


class FakeResp:
    """requests.Response 흉내."""

    def __init__(self, status, payload):
        """status/payload 보관."""
        self.status_code, self._p = status, payload

    def json(self):
        """payload 반환(문자열이면 ValueError)."""
        if isinstance(self._p, str):
            raise ValueError("not json")
        return self._p


class FakeSession:
    """응답 큐를 돌려주는 가짜 세션(요청 인자 기록)."""

    def __init__(self, responses):
        """responses: FakeResp 또는 예외 인스턴스 목록."""
        self.responses, self.calls = list(responses), []

    def get(self, url, **kw):
        """다음 응답 반환(예외면 raise)."""
        self.calls.append((url, kw))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_loopback_and_verify_policy():
    """루프백 판정, 비루프백 + verify=False 거부."""
    assert is_loopback("https://127.0.0.1:2999") and is_loopback("https://localhost:2999")
    assert not is_loopback("https://example.com")
    with pytest.raises(ValueError):
        LiveClient("https://example.com", verify=False)


def test_get_allgamedata_cases():
    """정상 / 404 / JSON 아님 / gameData 없음 / 연결 실패 → dict 또는 None."""
    sess = FakeSession([FakeResp(200, EARLY), FakeResp(404, {}), FakeResp(200, "x"), FakeResp(200, {"a": 1}),
                        requests.exceptions.ConnectionError("no game")])
    c = LiveClient(verify=False, session=sess)
    assert c.get_allgamedata()["gameData"]["gameTime"] == 210.5
    assert [c.get_allgamedata() for _ in range(4)] == [None] * 4
    assert sess.calls[0][0].endswith("/liveclientdata/allgamedata")
    assert sess.calls[0][1]["verify"] is False and sess.calls[0][1]["timeout"] == (0.5, 1.0)


def test_ssl_error_falls_back_once_on_loopback(tmp_path):
    """pem 으로 SSLError → 루프백이면 verify=False 로 1회 재시도."""
    pem = tmp_path / "riot.pem"
    pem.write_text("-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----\n")
    sess = FakeSession([requests.exceptions.SSLError("hostname mismatch"), FakeResp(200, EARLY)])
    c = LiveClient(verify=str(pem), session=sess)
    c._mount_chain_only_adapter = lambda cafile: None     # 가짜 pem 이라 SSL 컨텍스트 생성 생략
    c._verify_resolved = None
    assert c.get_allgamedata() is not None
    assert sess.calls[0][1]["verify"] == str(pem) and sess.calls[1][1]["verify"] is False


def test_auto_verify_without_network_uses_cache_or_false(tmp_path, monkeypatch):
    """auto: 캐시 pem 있으면 사용, 없고 다운로드 실패면 루프백 한정 False."""
    import coach.live.client as cl
    monkeypatch.setattr(cl, "fetch_riot_cert", lambda *a, **k: None)
    c = LiveClient(verify="auto", session=FakeSession([]))
    assert c.resolve_verify() is False


def test_endpoint_params():
    """플레이어별 엔드포인트는 ?riotId=, eventdata 는 ?eventID=."""
    sess = FakeSession([FakeResp(200, []), FakeResp(200, {"Events": []})])
    c = LiveClient(verify=False, session=sess)
    c.get_endpoint("playeritems", riot_id="적원딜#KR2")
    c.get_endpoint("eventdata", event_id=5)
    assert sess.calls[0][1]["params"] == {"riotId": "적원딜#KR2"}
    assert sess.calls[1][1]["params"] == {"eventID": 5}


def test_poll_backoff_and_callback():
    """실패 시 간격 2배(상한), 성공 시 원래 간격; max_polls 종료."""
    sess = FakeSession([requests.exceptions.ConnectionError(), requests.exceptions.ConnectionError(),
                        requests.exceptions.ConnectionError(), FakeResp(200, EARLY)])
    c = LiveClient(verify=False, session=sess)
    sleeps, got = [], []
    n = c.poll(0.5, got.append, max_polls=4, max_backoff=1.5, sleep=sleeps.append)
    assert n == 1 and len(got) == 1 and sleeps == [1.0, 1.5, 1.5, 0.5]


def test_poll_stop_event():
    """stop_event 가 set 이면 즉시 종료."""
    ev = threading.Event()
    ev.set()
    assert LiveClient(verify=False, session=FakeSession([])).poll(0.5, print, stop_event=ev) == 0


def test_recorder_roundtrip_gz_and_dedupe(tmp_path):
    """JSONL(.gz) 녹화 → 로드, 같은 game_time 중복 건너뜀, 깨진 줄 무시."""
    p = tmp_path / "rec" / "g.jsonl.gz"
    with Recorder(p) as r:
        assert r.record(EARLY, wall_time=10.0)
        assert not r.record(EARLY, wall_time=10.5)           # 같은 game_time
        d2 = json.loads(json.dumps(EARLY))
        d2["gameData"]["gameTime"] = 211.0
        assert r.record(d2, wall_time=11.0)
        assert not r.record(None)
    with gzip.open(p, "at", encoding="utf-8") as fh:
        fh.write("{broken\n\n")
    snaps = load_recording(p)
    assert [(s.wall_time, s.game_time) for s in snaps] == [(10.0, 210.5), (11.0, 211.0)]
    plain = tmp_path / "plain.jsonl"
    plain.write_text(json.dumps(EARLY, ensure_ascii=False) + "\n", encoding="utf-8")
    assert load_recording(plain)[0].game_time == 210.5


def test_live_client_records(tmp_path):
    """recorder 를 주면 성공한 폴만 녹화."""
    p = tmp_path / "x.jsonl"
    with Recorder(p) as rec:
        c = LiveClient(verify=False, session=FakeSession([FakeResp(200, EARLY), FakeResp(404, {})]), recorder=rec)
        c.get_allgamedata()
        c.get_allgamedata()
    assert len(load_recording(p)) == 1


def test_replay_source_poll_speed_and_step_mode():
    """ReplaySource: 녹화 간격/속도만큼 sleep, speed<=0 은 호출마다 다음 스냅샷."""
    rs = ReplaySource(REPLAY, speed=4.0)
    assert len(rs) == 17 and rs.game_times[0] == 230.25
    sleeps, got = [], []
    assert rs.poll(0.5, got.append, sleep=sleeps.append) == 17
    assert sleeps == [0.5] * 16 and got[-1]["gameData"]["gameTime"] == 262.25
    step = ReplaySource(REPLAY, speed=0)
    gts = []
    while (d := step.get_allgamedata()) is not None:
        gts.append(d["gameData"]["gameTime"])
    assert gts == rs.game_times
    assert step.get_state() is None


def test_replay_source_wallclock_mode():
    """speed>0 의 get_allgamedata 는 경과 벽시계×speed 위치의 스냅샷."""
    now = [100.0]
    rs = ReplaySource(REPLAY, speed=2.0, clock=lambda: now[0])
    assert rs.get_state().game_time == 230.25
    now[0] = 105.0                                     # 10초 진행 → 녹화 5번째(인덱스 5)
    assert rs.get_allgamedata()["gameData"]["gameTime"] == 240.25
    now[0] = 200.0
    assert rs.get_allgamedata() is None
    loop = ReplaySource(REPLAY, speed=2.0, loop=True, clock=lambda: now[0])
    loop.get_allgamedata()
    now[0] = 300.0
    assert loop.get_allgamedata() is not None

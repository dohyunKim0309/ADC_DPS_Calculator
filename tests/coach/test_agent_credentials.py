"""LLM 자격 증명(pi 키·환경) + 비용 상한으로 에이전트 끄기 (스펙 §6.6).

네트워크 없이 돈다. 실제 ``~/.pi/agent/auth.json`` 은 읽지 않는다(항상 임시 auth 파일 경로를 넘긴다).
키 문자열이 어떤 출력(stdout/stderr·사유 문자열·로그)에도 나오지 않는지 확인한다.
"""
import json

import pytest

from coach.agent.coach_agent import CoachAgent, FakeClient, FakeResponse, Trigger, make_client
from coach.agent.tools import CoachHub
from coach.agent.usage_ledger import UsageLedger
from tests.coach.test_agent_summary import make_state

SECRET = "sk-ant-test-DO-NOT-PRINT-7f3a9c"
# 환경/프로필 자격 증명이 없을 때 env 경로의 사유(SDK 2.20 은 기본 프로필이 없으면 생성자에서 CredentialsError)
ENV_MISSING = ("자격 증명 없음", "클라이언트 생성 실패")


@pytest.fixture
def no_env_creds(monkeypatch, tmp_path):
    """환경·프로필 자격 증명을 모두 지운다(``auto`` 가 pi 로 넘어가는 조건)."""
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_IDENTITY_TOKEN",
              "ANTHROPIC_IDENTITY_TOKEN_FILE", "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "no-anthropic-config"))


def _pi_file(tmp_path, entry=None, raw=None):
    p = tmp_path / "auth.json"
    if raw is not None:
        p.write_text(raw, encoding="utf-8")
    else:
        p.write_text(json.dumps({"google": {"type": "api_key", "key": "g-other"},
                                 "anthropic": entry if entry is not None else {"type": "api_key", "key": SECRET}}),
                     encoding="utf-8")
    return p


def test_pi_credentials_never_printed(tmp_path, capsys, no_env_creds):
    p = _pi_file(tmp_path)
    client, why = make_client(credentials="pi", pi_auth_path=str(p))
    assert client is not None, why
    assert client.api_key == SECRET
    assert SECRET not in why and "pi" in why
    out, err = capsys.readouterr()
    assert SECRET not in out and SECRET not in err


def test_auto_prefers_env_then_falls_back_to_pi(tmp_path, monkeypatch, no_env_creds):
    p = _pi_file(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env-key")
    client, _ = make_client(credentials="auto", pi_auth_path=str(p))
    assert client.api_key == "sk-env-key"                   # 환경/프로필 먼저
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    client, why = make_client(credentials="auto", pi_auth_path=str(p))
    assert client is not None and client.api_key == SECRET  # 없으면 pi
    assert SECRET not in why


def test_env_mode_never_reads_pi(tmp_path, monkeypatch, no_env_creds):
    import coach.agent.coach_agent as ca
    reads = []
    monkeypatch.setattr(ca, "_read_pi_key", lambda path: reads.append(path) or (None, "x"))
    p = _pi_file(tmp_path)
    client, why = make_client(credentials="env", pi_auth_path=str(p))
    assert client is None and any(s in why for s in ENV_MISSING) and reads == []


def test_pi_bad_files_give_reason_without_key(tmp_path, capsys, no_env_creds):
    missing = tmp_path / "nope.json"
    client, why = make_client(credentials="pi", pi_auth_path=str(missing))
    assert client is None and "pi" in why
    # 잘린 JSON(키 문자열 포함) → 사유에 파일 내용이 섞이지 않는다
    bad = _pi_file(tmp_path, raw='{"anthropic": {"type": "api_key", "key": "' + SECRET)
    client, why = make_client(credentials="pi", pi_auth_path=str(bad))
    assert client is None and SECRET not in why
    for entry in ({"type": "oauth", "access": SECRET}, {"type": "api_key", "key": ""}, "just-a-string"):
        client, why = make_client(credentials="pi", pi_auth_path=str(_pi_file(tmp_path, entry=entry)))
        assert client is None and SECRET not in why
    # auto 인데 환경도 pi 도 없으면 둘 다 사유에 남는다
    client, why = make_client(credentials="auto", pi_auth_path=str(missing))
    assert client is None and any(s in why for s in ENV_MISSING) and "pi 자격 증명 파일 없음" in why
    out, err = capsys.readouterr()
    assert SECRET not in out and SECRET not in err


def test_unknown_credentials_mode_does_not_echo_value(no_env_creds):
    client, why = make_client(credentials=SECRET)            # 키를 설정 칸에 잘못 넣은 경우
    assert client is None and SECRET not in why


def test_agent_uses_credentials_config(tmp_path, no_env_creds):
    p = _pi_file(tmp_path)
    logs = []
    agent = CoachAgent(CoachHub(), lambda s, t: None, config={"credentials": "pi", "pi_auth_path": str(p)},
                       log=logs.append)
    assert agent.enabled and agent.client.api_key == SECRET
    assert all(SECRET not in m for m in logs)
    # 설정이 없으면 예전과 같이 환경/프로필만 본다(pi 파일이 있어도 읽지 않음)
    agent2 = CoachAgent(CoachHub(), lambda s, t: None, config={"pi_auth_path": str(p)}, log=logs.append)
    assert not agent2.enabled


def _hub():
    hub = CoachHub()
    hub.set_state(make_state(600.0))
    return hub


HAIKU_USAGE = {"input_tokens": 1000, "output_tokens": 500}   # Haiku 단가로 $0.00035


def test_agent_disables_over_cap(tmp_path):
    ledger = UsageLedger(tmp_path / "usage.json", cap_usd=0.0001)
    out = []
    client = FakeClient([FakeResponse(text="지금은 바텀 웨이브를 받으세요.", model="claude-haiku-5-5", usage=HAIKU_USAGE),
                         FakeResponse(text="다음 답.", model="claude-haiku-5-5", usage=HAIKU_USAGE)])
    agent = CoachAgent(_hub(), lambda s, t: out.append(s), client=client, ledger=ledger, log=lambda m: None)
    assert agent.enabled
    res = agent.run_turn(Trigger("user", "뭐 해?"))
    assert res.sentences[0] == "지금은 바텀 웨이브를 받으세요."   # 이미 받은 답은 전한다
    assert ledger.total == pytest.approx(0.00035)            # 응답의 model(Haiku) 단가 — 설정 모델(Opus) 아님
    assert not agent.enabled and agent.disabled_reason == "비용 상한 도달"
    assert any("비용 상한" in s for s in out)                  # 한 번 알린다
    assert agent.ask("또?")[0] is False
    assert len(client.calls) == 1


def test_agent_stops_tool_loop_when_cap_hit_mid_turn(tmp_path):
    ledger = UsageLedger(tmp_path / "usage.json", cap_usd=0.0001)
    client = FakeClient([FakeResponse(tool_calls=[("get_timers", {})], model="claude-haiku-5-5", usage=HAIKU_USAGE),
                         FakeResponse(text="안 불려야 함.", model="claude-haiku-5-5", usage=HAIKU_USAGE)])
    out = []
    agent = CoachAgent(_hub(), lambda s, t: out.append(s), client=client, ledger=ledger, log=lambda m: None)
    res = agent.run_turn(Trigger("user", "용 언제?"))
    assert len(client.calls) == 1 and res.error            # 상한을 넘긴 뒤 다음 반복을 부르지 않는다
    assert sum("비용 상한" in s for s in out) == 1


def test_agent_prices_fallback_model_from_response(tmp_path):
    """요청은 Opus 5.5 지만 서버 폴백으로 claude-opus-4-8 이 답하면 $5/$25 로 센다."""
    ledger = UsageLedger(tmp_path / "usage.json")
    client = FakeClient([FakeResponse(text="답.", model="claude-opus-4-8",
                                      usage={"input_tokens": 1000, "output_tokens": 1000})])
    agent = CoachAgent(_hub(), lambda s, t: None, client=client, ledger=ledger, log=lambda m: None)
    agent.run_turn(Trigger("user", "q"))
    assert ledger.total == pytest.approx(1000 * 5 / 1e6 + 1000 * 25 / 1e6)


def test_agent_starts_disabled_when_ledger_already_over_cap(tmp_path):
    path = tmp_path / "usage.json"
    UsageLedger(path).add("claude-opus-5-5", {"input_tokens": 0, "output_tokens": 1000})   # $0.02
    ledger = UsageLedger(path, cap_usd=0.01)
    client = FakeClient([FakeResponse(text="x.")])
    agent = CoachAgent(_hub(), lambda s, t: None, client=client, ledger=ledger, log=lambda m: None)
    assert not agent.enabled and agent.disabled_reason == "비용 상한 도달"
    assert agent.ask("hi")[0] is False and client.calls == []


def test_agent_without_ledger_or_usage_unchanged(tmp_path):
    # 장부가 없거나 응답에 usage 가 없으면(기존 FakeResponse) 동작이 예전과 같다
    agent = CoachAgent(_hub(), lambda s, t: None, client=FakeClient([FakeResponse(text="a.")]), log=lambda m: None)
    assert agent.run_turn(Trigger("user", "q")).error is None and agent.enabled
    ledger = UsageLedger(tmp_path / "usage.json", cap_usd=0.0001)
    agent = CoachAgent(_hub(), lambda s, t: None, client=FakeClient([FakeResponse(text="b.")]), ledger=ledger,
                       log=lambda m: None)
    assert agent.run_turn(Trigger("user", "q")).error is None and agent.enabled
    assert ledger.total == 0.0 and not (tmp_path / "usage.json").exists()


def test_ledger_with_real_sdk_stream_offline(tmp_path):
    """실제 SDK 베타 스트림(네트워크 없음, MockTransport)의 최종 메시지 ``model``·``usage`` 로 장부가 쌓인다.

    요청 모델은 Opus 지만 응답 model 이 Haiku(서버 폴백 흉내)면 Haiku 단가로 센다.
    """
    import anthropic
    import httpx2

    def sse(events):
        return "".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)

    body = sse([
        {"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": [],
            "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 1, "cache_creation_input_tokens": 0,
                      "cache_read_input_tokens": 0}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "바텀으로 가세요. "}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
         "usage": {"output_tokens": 500}},
        {"type": "message_stop"},
    ])

    def handler(request):
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode("utf-8"))

    client = anthropic.Anthropic(api_key="sk-test", base_url="http://mock.local", max_retries=0,
                                 http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    ledger = UsageLedger(tmp_path / "usage.json")
    out = []
    agent = CoachAgent(_hub(), lambda s, t: out.append(s), client=client, ledger=ledger, log=lambda m: None)
    res = agent.run_turn(Trigger("user", "뭐 해?"))
    assert res.error is None and out == ["바텀으로 가세요."]
    assert ledger.total == pytest.approx(0.00035)
    assert json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))["by_model"]["claude-haiku-5-5"]["calls"] == 1


def test_agent_logs_ledger_errors_once(tmp_path, monkeypatch):
    """장부 오류(시작 시 깨짐, 실행 중 쓰기 실패)는 새로 생길 때 한 번씩 로그로 드러난다."""
    import coach.agent.usage_ledger as ul
    path = tmp_path / "usage.json"
    path.write_text("{broken", encoding="utf-8")
    ledger = UsageLedger(path)
    logs = []
    client = FakeClient([FakeResponse(text=f"답{i}.", model="claude-haiku-5-5", usage=HAIKU_USAGE) for i in range(3)])
    agent = CoachAgent(_hub(), lambda s, t: None, client=client, ledger=ledger, log=logs.append)
    assert sum("usage.json.bak" in m for m in logs) == 1     # 생성 시: 깨진 장부를 보존하고 0 에서 시작
    agent.run_turn(Trigger("user", "a"))
    assert len(logs) == 1                                    # 정상 기록은 조용하다
    monkeypatch.setattr(ul.tempfile, "mkstemp", lambda *a, **k: (_ for _ in ()).throw(PermissionError("denied")))
    agent.run_turn(Trigger("user", "b"))
    agent.run_turn(Trigger("user", "c"))
    assert sum("쓰기 실패" in m for m in logs) == 1           # 같은 실패가 반복돼도 한 번
    assert agent.enabled and ledger.total == pytest.approx(3 * 0.00035)

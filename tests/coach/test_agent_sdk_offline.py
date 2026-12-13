"""실제 anthropic SDK 경로를 **네트워크 없이** 검증 — httpx2.MockTransport 로 SSE 응답을 흉내 낸다.

FakeClient 테스트가 놓칠 수 있는 것(SDK 가 우리 요청 파라미터를 받아들이는지, beta 스트림 이벤트·최종 메시지
파싱, 도구 결과 왕복)을 확인한다. 요청 본문(JSON)도 검사해 캐시·도구·폴백 설정이 실제로 실리는지 본다.
"""
import json

import anthropic
import httpx2

from coach.agent.coach_agent import CoachAgent, Trigger
from coach.agent.tools import CoachHub
from tests.coach.test_agent_summary import make_state


def _sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)


def _msg_start():
    return {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}}


def _tool_turn():
    return _sse([
        _msg_start(),
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "toolu_01", "name": "get_timers", "input": {}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None},
         "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ])


def _text_turn(chunks):
    ev = [_msg_start(), {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}]
    ev += [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": c}} for c in chunks]
    ev += [{"type": "content_block_stop", "index": 0},
           {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": 9}},
           {"type": "message_stop"}]
    return _sse(ev)


def test_real_sdk_stream_tool_roundtrip_offline():
    bodies = []
    script = [_tool_turn(), _text_turn(["용 스폰까지 ", "남은 시간은 타이머 값 그대로예요. ", "웨이브 밀고 가세요."])]

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append((dict(request.headers), json.loads(request.content)))
        return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                               content=script.pop(0).encode("utf-8"))

    client = anthropic.Anthropic(api_key="sk-test", base_url="http://mock.local",
                                 http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
                                 max_retries=0)

    class Timers:
        def summary(self, state):
            return {"dragon_spawn_in": {"seconds": 75.0, "mmss": "1:15"}}

        def variables(self, state):
            return {"dragon_spawn_in": 75.0}

    hub = CoachHub(timers=Timers())
    hub.set_state(make_state(600.0))
    out = []
    agent = CoachAgent(hub, lambda s, t: out.append(s), client=client, log=lambda m: None)
    res = agent.run_turn(Trigger("user", "용 언제야?"))
    assert res.error is None, res.error
    assert [c[0] for c in res.tool_calls] == ["get_timers"]
    assert out == ["용 스폰까지 남은 시간은 타이머 값 그대로예요.", "웨이브 밀고 가세요."]

    headers, body = bodies[0]
    assert "server-side-fallback-2026-07-01" in headers.get("anthropic-beta", "")
    assert body["fallbacks"] == "default"
    assert body["output_config"] == {"effort": "low"} and body["stream"] is True
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert [t["name"] for t in body["tools"]] == sorted(t["name"] for t in body["tools"])
    assert all(t["strict"] is True for t in body["tools"])
    # 2번째 요청: assistant tool_use 에코 + tool_result
    _, body2 = bodies[1]
    assert body2["messages"][-2]["content"][0]["type"] == "tool_use"
    tr = body2["messages"][-1]["content"][0]
    assert tr["type"] == "tool_result" and tr["tool_use_id"] == "toolu_01" and "1:15" in tr["content"]

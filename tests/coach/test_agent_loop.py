"""CoachAgent 루프 — FakeClient(네트워크 없음)로 도구 호출·스트리밍·거부·예산·오류·트리거를 검증."""
import anthropic
import httpx2

from coach.agent import prompts
from coach.agent.coach_agent import (CoachAgent, FakeBlock, FakeClient, FakeResponse, SentenceSplitter, Trigger,
                                     echo_content, FALLBACK_BETA)
from coach.agent.tools import CoachHub
from tests.coach.test_agent_summary import make_state


class FakeTimers:
    def __init__(self):
        self.v = {"dragon_spawn_in": 400.0, "baron_spawn_in": 900.0}

    def variables(self, state):
        return dict(self.v)

    def summary(self, state):
        return {"dragon_spawn_in": {"seconds": self.v["dragon_spawn_in"], "mmss": "x"}}


def make(responses, **cfg):
    hub = CoachHub(timers=FakeTimers())
    hub.set_state(make_state(600.0))
    out = []
    client = FakeClient(responses)
    agent = CoachAgent(hub, lambda s, trig: out.append((s, trig.kind)), client=client, config=cfg,
                       log=lambda m: None)
    return agent, client, out, hub


def test_sentence_splitter():
    sp = SentenceSplitter()
    got = sp.feed("용까지 1.5분 남았어요. 지금")
    assert got == ["용까지 1.5분 남았어요."]
    got = sp.feed(" 귀환하세요! **좋아요**")
    assert got == ["지금 귀환하세요!"]
    assert sp.flush() == ["좋아요"]


def test_tool_call_then_final_text_streams_sentences():
    agent, client, out, _ = make([
        FakeResponse(tool_calls=[("get_timers", {})]),
        FakeResponse(text="용은 곧 나와요. 지금 웨이브를 밀고 귀환하세요."),
    ])
    res = agent.run_turn(Trigger("user", "용 언제야?", 600.0))
    assert res.error is None and res.iterations == 2
    assert [c[0] for c in res.tool_calls] == ["get_timers"]
    assert [s for s, _ in out] == ["용은 곧 나와요.", "지금 웨이브를 밀고 귀환하세요."]
    # 두 번째 요청에 tool_result 가 들어갔다
    msgs = client.calls[1]["messages"]
    assert msgs[-1]["role"] == "user" and msgs[-1]["content"][0]["type"] == "tool_result"
    assert msgs[-1]["content"][0]["tool_use_id"] == "toolu_1_0"
    # 요청 형태: 고정 system(cache_control), strict 도구, effort low, auto, 폴백 beta
    c0 = client.calls[0]
    assert c0["system"][0]["text"] == prompts.SYSTEM_PROMPT
    assert c0["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert all(t["strict"] for t in c0["tools"])
    assert c0["output_config"] == {"effort": "low"} and c0["tool_choice"] == {"type": "auto"}
    assert c0["betas"] == [FALLBACK_BETA] and c0["fallbacks"] == "default"
    assert c0["model"] == "claude-opus-5-5" and c0["max_tokens"] == 400
    assert "thinking" not in c0
    user = c0["messages"][-1]["content"]
    assert user[0]["text"].startswith("<game_state>") and user[1]["text"] == "<request>용 언제야?</request>"
    # 히스토리에는 텍스트만 저장
    assert agent.history == [("용 언제야?", "용은 곧 나와요. 지금 웨이브를 밀고 귀환하세요.")]


def test_request_prefix_is_byte_stable_across_calls():
    agent, client, _, hub = make([FakeResponse(text="a."), FakeResponse(text="b.")])
    agent.run_turn(Trigger("user", "q1"))
    hub.set_state(make_state(700.0))
    agent.run_turn(Trigger("user", "q2"))
    import json
    a, b = client.calls
    assert json.dumps(a["tools"], sort_keys=True) == json.dumps(b["tools"], sort_keys=True)
    assert a["system"] == b["system"]


def test_refusal_runs_no_tools_and_says_fallback_line():
    agent, client, out, _ = make([
        FakeResponse(text="", tool_calls=[("mark_spell_used", {"target": "적 원딜", "spell": "점멸", "undo": False})],
                     stop_reason="refusal"),
    ])
    res = agent.run_turn(Trigger("user", "?"))
    assert res.refused and res.tool_calls == []
    assert out == [("그 요청에는 답하기 어려워요.", "user")]
    assert agent.history == []


def test_tool_loop_cap_forces_text_on_last_iteration():
    agent, client, out, _ = make([
        FakeResponse(tool_calls=[("get_timers", {})]),
        FakeResponse(tool_calls=[("list_rules", {})]),
        FakeResponse(text="여기까지만 답할게요."),
    ], max_tool_loops=3)
    res = agent.run_turn(Trigger("user", "q"))
    assert res.iterations == 3
    assert [c["tool_choice"]["type"] for c in client.calls] == ["auto", "auto", "none"]
    assert out[-1][0] == "여기까지만 답할게요."


def test_budget_caps_and_auto_fraction():
    agent, client, out, _ = make([FakeResponse(text="ok.")] * 10, calls_per_game=2, auto_budget_frac=0.5)
    assert agent.submit(Trigger("death", "[부활 대기] x", 100.0))[0]
    agent.drain()
    ok, why = agent.submit(Trigger("objective", "[오브젝트 계획] x", 500.0))
    assert not ok and "자동" in why                  # 자동 브리핑은 예산 50% 까지만
    assert agent.submit(Trigger("user", "q", 500.0))[0]
    agent.drain()
    ok, why = agent.submit(Trigger("user", "q2", 510.0))
    assert not ok and "예산" in why
    assert len(client.calls) == 2


def test_history_kept_to_last_n_turns():
    agent, client, _, _ = make([FakeResponse(text=f"a{i}.") for i in range(9)], history_turns=6)
    for i in range(9):
        agent.run_turn(Trigger("user", f"q{i}"))
    assert len(agent.history) == 6
    msgs = client.calls[-1]["messages"]
    assert len(msgs) == 6 * 2 + 1 and msgs[0]["content"] == "q2"


def test_auth_error_disables_agent():
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.AuthenticationError("bad key", response=httpx2.Response(401, request=req), body=None)
    agent, client, out, _ = make([FakeResponse(raise_exc=err)])
    res = agent.run_turn(Trigger("user", "q"))
    assert not agent.enabled and "인증" in agent.disabled_reason
    assert out == [("지금은 코치 답변을 가져오지 못했어요.", "user")]
    assert agent.submit(Trigger("user", "q"))[0] is False


def test_fallback_rejected_retries_without_fallbacks():
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.BadRequestError("fallbacks: not supported for this model", response=httpx2.Response(400, request=req),
                                    body=None)
    agent, client, out, _ = make([FakeResponse(raise_exc=err), FakeResponse(text="좋아요.")])
    res = agent.run_turn(Trigger("user", "q"))
    assert res.error is None and out[-1][0] == "좋아요."
    assert "fallbacks" in client.calls[0] and "fallbacks" not in client.calls[1]
    assert agent.calls_used == 1


def test_connection_error_auto_trigger_is_silent():
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    agent, client, out, _ = make([FakeResponse(raise_exc=anthropic.APIConnectionError(request=req))])
    res = agent.run_turn(Trigger("death", "[부활 대기] x"))
    assert res.error and out == []


def test_pause_turn_continues():
    agent, client, out, _ = make([FakeResponse(text="", stop_reason="pause_turn"), FakeResponse(text="끝.")])
    res = agent.run_turn(Trigger("user", "q"))
    assert res.iterations == 2 and out[-1][0] == "끝."


def test_max_tokens_with_tool_use_does_not_run_tool():
    agent, client, out, _ = make([FakeResponse(text="잘린", tool_calls=[("get_timers", {})], stop_reason="max_tokens")])
    res = agent.run_turn(Trigger("user", "q"))
    assert res.tool_calls == [] and "truncated" in res.error


def test_echo_content_drops_pre_fallback_internal_blocks():
    blocks = [FakeBlock("thinking"), FakeBlock("tool_use", id="t0", name="get_timers", input={}),
              FakeBlock("text", text="부분"), FakeBlock("fallback"), FakeBlock("thinking"),
              FakeBlock("tool_use", id="t1", name="list_rules", input={})]
    kept = [b.type for b in echo_content(blocks)]
    assert kept == ["text", "fallback", "thinking", "tool_use"]
    assert echo_content(blocks[:3]) == blocks[:3]


def test_on_state_triggers_death_and_objective():
    agent, client, out, hub = make([FakeResponse(text="부활하면 바텀으로 가세요."), FakeResponse(text="용 준비.")],
                                   min_auto_interval=0)
    st = make_state(600.0)
    agent.on_state(st)
    assert agent._q.empty()
    # 나 사망
    import dataclasses
    players = tuple(dataclasses.replace(p, is_dead=True, respawn_timer=20.0) if p.is_me else p for p in st.players)
    dead = dataclasses.replace(st, game_time=610.0, players=players)
    agent.on_state(dead)
    # 용 5분 전 경계 통과
    hub.timers.v["dragon_spawn_in"] = 299.0
    agent.on_state(dataclasses.replace(dead, game_time=611.0))
    results = agent.drain()
    kinds = [k for _, k in out]
    assert kinds == ["death", "objective"] and len(results) == 2
    req0 = client.calls[0]["messages"][-1]["content"][1]["text"]
    assert req0.startswith("<request>[부활 대기]")


def test_disabled_without_client_credentials(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", "/nonexistent-coach-test")
    hub = CoachHub()
    agent = CoachAgent(hub, lambda s, t: None, config={}, log=lambda m: None)
    assert not agent.enabled and agent.disabled_reason
    assert agent.ask("hi")[0] is False


def test_objective_triggers_when_timer_starts_inside_window_and_death_bypasses_interval():
    """회귀(통합 리플레이, 2026-12-13): ① 용 처치 직후 리스폰 타이머가 정확히 5:00 에서 시작하면 '경계 통과'가
    없어 계획 브리핑이 안 나왔다. ② 직전 오브젝트 브리핑의 60초 간격 제한이 사망 브리핑을 막았다."""
    import dataclasses
    agent, client, out, hub = make([FakeResponse(text="a")] * 4, min_auto_interval=60)
    st = make_state(900.0)
    hub.timers.v["dragon_spawn_in"] = 0.0            # 용 살아 있음
    agent.on_state(st)
    hub.timers.v["dragon_spawn_in"] = 300.0          # 처치 직후: 리스폰까지 정확히 5:00
    agent.on_state(dataclasses.replace(st, game_time=905.0))
    hub.timers.v["dragon_spawn_in"] = 295.0          # 창 안에 계속 있으면 다시 트리거하지 않는다
    agent.on_state(dataclasses.replace(st, game_time=910.0))
    players = tuple(dataclasses.replace(p, is_dead=True, respawn_timer=20.0) if p.is_me else p for p in st.players)
    agent.on_state(dataclasses.replace(st, game_time=930.0, players=players))   # 25초 뒤 사망
    agent.drain()
    assert [k for _, k in out] == ["objective", "death"]


# ─────────── 음성 질문 빠른 길(두 번째 실게임 시험 2026-12-14: "여보세요?" 답이 약 14초 뒤) ───────────
def test_voice_chat_is_one_call_without_tools_and_thinking_off_on_haiku():
    """대화·상태로 답할 수 있는 음성 질문: 호출 1번(tool_choice none), Haiku 면 사고 끔, 도구·시스템 접두부는 그대로(캐시)."""
    agent, client, out, _ = make([FakeResponse(text="네, 듣고 있어요.")], model="claude-haiku-5-5")
    res = agent.run_turn(Trigger("voice", "여보세요?", 600.0))
    assert res.error is None and res.iterations == 1 and out == [("네, 듣고 있어요.", "voice")]
    c0 = client.calls[0]
    assert c0["tool_choice"] == {"type": "none"} and c0["thinking"] == {"type": "disabled"}
    assert c0["system"][0]["text"] == prompts.SYSTEM_PROMPT and all(t["strict"] for t in c0["tools"])
    assert c0["output_config"] == {"effort": "low"}
    assert agent.history[-1] == ("여보세요?", "네, 듣고 있어요.")
    assert Trigger("voice", "x").auto is False                    # 사용자 질문(자동 브리핑 예산·간격 규칙 밖)


def test_voice_question_that_needs_tools_keeps_tool_loop():
    agent, client, out, _ = make([FakeResponse(tool_calls=[("estimate_kill", {"target": "적 원딜"})]),
                                  FakeResponse(text="지금은 잡기 어려워요.")], model="claude-haiku-5-5")
    res = agent.run_turn(Trigger("voice", "적 원딜 잡을 수 있어?", 600.0))
    assert res.iterations == 2 and client.calls[0]["tool_choice"] == {"type": "auto"}
    assert out[-1] == ("지금은 잡기 어려워요.", "voice")


def test_voice_path_keeps_thinking_default_on_models_that_reject_disabled():
    agent, client, _, _ = make([FakeResponse(text="네.")], model="claude-opus-5-5")
    agent.run_turn(Trigger("voice", "안녕", 600.0))
    assert "thinking" not in client.calls[0] and client.calls[0]["tool_choice"] == {"type": "none"}
    agent2, client2, _, _ = make([FakeResponse(text="네.")], model="claude-haiku-5-5")
    agent2.run_turn(Trigger("user", "라인전 어떻게 해?", 600.0))           # 콘솔 질문은 예전 그대로
    assert "thinking" not in client2.calls[0] and client2.calls[0]["tool_choice"] == {"type": "auto"}


def test_voice_turn_deadline_gives_error_line():
    """음성 답이 마감(``voice_deadline`` 초) 안에 끝나지 않으면 끊고 실패 문장을 말한다(스트림이 핑만 보내며 늘어지는 경우)."""
    agent, client, out, _ = make([FakeResponse(text="아주 늦은 답이에요. 계속.")], model="claude-haiku-5-5",
                                 voice_deadline=0.0)
    res = agent.run_turn(Trigger("voice", "여보세요?", 600.0))
    assert res.error and "deadline" in res.error
    assert out == [("지금은 코치 답변을 가져오지 못했어요.", "voice")]


def test_voice_turn_logs_timing():
    logs = []
    agent, client, out, _ = make([FakeResponse(text="네, 듣고 있어요.")], model="claude-haiku-5-5")
    agent.timing_log = logs.append                      # 앱은 세션 로그로 보낸다(없으면 남기지 않음 — 예전 동작)
    agent.run_turn(Trigger("voice", "여보세요?", 600.0))
    line = [m for m in logs if "응답 시간" in m]
    assert line and "음성" in line[0] and "첫 문장" in line[0] and "호출 1회" in line[0]


def test_voice_lane_does_not_wait_behind_auto_briefing():
    """자동 브리핑(사망)이 API 응답을 기다리는 중에도 음성 질문은 자기 줄(별도 워커)에서 바로 답한다."""
    import threading
    gate, entered = threading.Event(), threading.Event()

    class SlowBriefingClient(FakeClient):
        def _stream(self, kw):
            if "[부활 대기]" in str(kw["messages"][-1]["content"]):
                entered.set()
                gate.wait(5)
            return super()._stream(kw)

    hub = CoachHub(timers=FakeTimers())
    hub.set_state(make_state(600.0))
    out = []
    client = SlowBriefingClient([FakeResponse(text="부활하면 바텀으로.")] * 2)
    agent = CoachAgent(hub, lambda s, trig: out.append((s, trig.kind)), client=client,
                       config={"model": "claude-haiku-5-5"}, log=lambda m: None)
    agent.start()
    try:
        assert agent.submit(Trigger("death", "[부활 대기] 할 일", 600.0))[0]
        assert entered.wait(2)
        assert agent.ask_voice("여보세요?")[0]
        for _ in range(200):
            if any(k == "voice" for _, k in out):
                break
            threading.Event().wait(0.01)
        assert [k for _, k in out] == ["voice"] and agent.busy      # 브리핑은 아직 막혀 있다
    finally:
        gate.set()
        for _ in range(200):
            if len(out) == 2:
                break
            threading.Event().wait(0.01)
        agent.stop()
    assert [k for _, k in out] == ["voice", "death"]


def test_empty_answer_to_user_question_says_error_line():
    """사고가 max_tokens 를 다 써서 글자 없이 끝난 답(비용 장부 평균 출력 357토큰 / 상한 400 — 사고가 대부분)은
    사용자 질문이면 조용히 사라지지 않고 실패 문장을 말한다(음성은 항상 대답). 자동 브리핑은 예전처럼 조용히."""
    agent, client, out, _ = make([FakeResponse(text="", stop_reason="max_tokens")] * 2)
    res = agent.run_turn(Trigger("voice", "여보세요?", 600.0))
    assert res.error and "empty" in res.error and out == [("지금은 코치 답변을 가져오지 못했어요.", "voice")]
    out.clear()
    agent.run_turn(Trigger("death", "[부활 대기] x", 600.0))
    assert out == []


def test_voice_deadline_closes_a_stream_that_stops_sending_text():
    """스트림이 글자 없이 늘어지면(SSE 핑만 오면 요청 타임아웃에 안 걸린다) 마감 시각에 감시 타이머가 스트림을 닫는다."""
    import threading
    import time as _t

    class HangingStream:
        def __init__(self):
            self.closed = threading.Event()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            yield type("E", (), {"type": "text", "text": "네"})()
            if not self.closed.wait(5):
                raise AssertionError("감시 타이머가 닫지 않음")
            raise RuntimeError("stream closed")

        def close(self):
            self.closed.set()

    class HangingClient(FakeClient):
        def _stream(self, kw):
            self.calls.append(kw)
            return HangingStream()

    hub = CoachHub(timers=FakeTimers())
    hub.set_state(make_state(600.0))
    out = []
    agent = CoachAgent(hub, lambda s, trig: out.append((s, trig.kind)), client=HangingClient([]),
                       config={"model": "claude-haiku-5-5", "voice_deadline": 0.3}, log=lambda m: None)
    t0 = _t.monotonic()
    res = agent.run_turn(Trigger("voice", "여보세요?", 600.0))
    assert _t.monotonic() - t0 < 2.0
    assert res.error and "deadline" in res.error
    assert out == [("지금은 코치 답변을 가져오지 못했어요.", "voice")]


def test_thinking_off_only_at_effort_low_medium_high():
    agent, client, _, _ = make([FakeResponse(text="네.")], model="claude-haiku-5-5", effort="max")
    agent.run_turn(Trigger("voice", "안녕", 600.0))
    assert "thinking" not in client.calls[0]


def test_voice_request_asks_for_a_short_answer():
    """교전 중 음성 질문은 "짧게"(한 문장) 힌트를 단다."""
    agent, client, _, hub = make([FakeResponse(text="네.")], model="claude-haiku-5-5")
    hub.flags["fight"] = True
    agent.run_turn(Trigger("voice", "여보세요?", 600.0))
    blocks = client.calls[0]["messages"][-1]["content"]
    assert blocks[1]["text"] == "<request>여보세요?</request>" and "짧게" in blocks[-1]["text"]


def test_voice_hint_depends_on_fight():
    """음성 답 길이 힌트: 교전 중(``hub.flags["fight"]``)만 한 문장, 아니면 2~3문장.
    힌트는 사용자 턴 끝 블록에만 들어가고 캐시 접두부(system·tools)는 두 경우가 바이트 단위로 같다."""
    agent, client, _, hub = make([FakeResponse(text="네."), FakeResponse(text="네.")], model="claude-haiku-5-5")
    agent.run_turn(Trigger("voice", "여보세요?", 600.0))           # flags 비어 있음 = 교전 아님
    hub.flags["fight"] = True
    agent.run_turn(Trigger("voice", "여보세요?", 600.0))
    calm, fight = client.calls[0], client.calls[1]
    assert calm["messages"][-1]["content"][-1]["text"] == "(음성 질문입니다. 2~3문장으로 답하세요.)"
    assert fight["messages"][-1]["content"][-1]["text"] == "(음성 질문입니다. 교전 중이니 한 문장으로 짧게 답하세요.)"
    assert calm["system"] == fight["system"] and calm["tools"] == fight["tools"]
    # 대화 기록(앞 턴 재생)에는 힌트가 들어가지 않는다
    assert all("음성 질문입니다" not in str(m["content"]) for m in fight["messages"][:-1])

"""앱 리플레이 스모크 — 짧은 녹화를 끝까지 돌린다(네트워크·게임·TTS 없이).

픽스처 ``fixtures/app/mini_replay.jsonl.gz``: research_assets/allgamedata_example.json 을 바탕으로 만든 7개 스냅샷
(게임 9:00~10:00, 10초 간격). 나 = ORDER 원딜(징크스로 치환), 9:15 무렵 체력 급감 → 9:18 사망 → 9:50 부활.
"""
from pathlib import Path

from coach.agent.coach_agent import FakeClient, FakeResponse
from coach.app import AppOptions, CoachApp, FightDetector, main

FIX = Path(__file__).parent / "fixtures" / "app" / "mini_replay.jsonl.gz"


def _opts(lines, **kw):
    base = dict(mode="replay", replay_path=str(FIX), speed=0.0, text_only=True, no_input=True,
                no_vision=True, threaded_speech=False, print_fn=lines.append)
    base.update(kw)
    return AppOptions(**base)


def test_replay_smoke_no_llm():
    lines = []
    app = CoachApp(_opts(lines, no_llm=True))
    status = app.build()
    assert status[0] == "코치 자기 점검:"
    joined = "\n".join(status)
    assert "LLM 코치: --no-llm" in joined and "상태 소스" in joined
    n = app.run()
    app.shutdown()
    assert n == 7
    assert app.hub.state.game_time == 600.0
    assert not any("error" in l.lower() for l in lines), lines


def test_replay_with_fake_agent_death_briefing():
    lines = []
    client = FakeClient([FakeResponse(text="부활하면 바텀 웨이브부터 받으세요. 구매는 BF 대검이 좋아요.")] * 3)
    app = CoachApp(_opts(lines, agent_client=client))
    app.build()
    assert app.agent is not None and app.agent.enabled
    app.run()
    app.shutdown(drain_s=3.0)
    assert len(client.calls) >= 1
    req = client.calls[0]["messages"][-1]["content"]
    assert "[부활 대기]" in req[1]["text"] and '"dead"' in req[0]["text"]
    assert any("부활하면 바텀 웨이브부터 받으세요." in l for l in lines), lines


def test_fight_detector_on_fixture():
    from coach.live.client import ReplaySource
    from coach.live.state import parse_allgamedata
    fd = FightDetector()
    flags = [fd.update(parse_allgamedata(s.data)) for s in ReplaySource(str(FIX), speed=0)]
    assert flags[0] is False and any(flags)


def test_main_cli_replay(capsys):
    rc = main(["--replay", str(FIX), "--speed", "0", "--no-llm", "--text-only", "--no-input", "--no-vision"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "코치 자기 점검" in out and "종료(상태 7개 처리" in out

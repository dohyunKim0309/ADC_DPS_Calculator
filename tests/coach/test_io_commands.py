"""명령 라우팅 + 실행(주문 추적기·승인 경로·에이전트 위임)."""
from coach.agent.tools import CoachHub
from coach.io.commands import Commands, route
from tests.coach.test_agent_summary import make_state

CHAMPS = ["챔피언이름3", "징크스"]


def test_routing_table():
    assert route("").kind == "empty"
    assert route("적 원딜 플").kind == "spell"
    assert route("탑 텔 빠짐").kind == "spell"
    assert route("징크스 점멸 언제", CHAMPS).kind == "spell"
    assert route("지금 뭐 사야 돼?").kind == "ask"
    assert route("미드 라인에서 플레이를 어떻게 해야 하는지 알려줘").kind == "ask"   # 긴 문장은 질문
    assert route("/ask 용 언제야") == route("/ask 용 언제야") and route("/ask 용 언제야").arg == "용 언제야"
    assert route("승인").kind == "approve" and route("/approve r2").arg == "r2"
    assert route("거절").kind == "reject"
    for c in ("rules", "reco", "timers", "spells", "shop", "undo", "status", "help"):
        assert route(f"/{c}").kind == c
    assert route("/fight on") .kind == "fight"
    assert route("/quit").kind == "quit"
    assert route("/zzz").kind == "unknown"


class FakeAgent:
    def __init__(self):
        self.asked = []
        self.shop = 0

    def ask(self, text):
        self.asked.append(text)
        return True, "ok"

    def request_shop_briefing(self):
        self.shop += 1
        return True, "ok"


def _hub():
    from coach.live.spells import SummonerSpellTracker
    hub = CoachHub(spells=SummonerSpellTracker(timings={}))
    hub.set_state(make_state(600.0))
    return hub


def test_handle_spell_and_undo():
    hub = _hub()
    c = Commands(hub, agent=None)
    out = c.handle("적 원딜 플")
    assert out and "기록" in out[0]
    adc = hub.state.by_position("enemy", "BOTTOM")
    assert hub.spells.status(adc.riot_id, "SummonerFlash", 600.0).ready is False
    out = c.handle("/undo")
    assert out[0].startswith("취소")
    assert hub.spells.status(adc.riot_id, "SummonerFlash", 600.0).ready is True


def test_handle_ask_routes_to_agent_or_explains_no_llm():
    hub = _hub()
    ag = FakeAgent()
    assert Commands(hub, agent=ag).handle("지금 뭐 사?") == []
    assert ag.asked == ["지금 뭐 사?"]
    assert "꺼져" in Commands(hub, agent=None).handle("지금 뭐 사?")[0]
    Commands(hub, agent=ag).handle("/shop")
    assert ag.shop == 1


def test_approve_is_user_path_only():
    hub = _hub()

    class Rules:
        applied = []

        def apply_change(self, change):
            self.applied.append(change)
            return None

    hub.rules = Rules()
    hub.proposals.add({"change": {"op": "disable", "id": "x"}, "action": "disable", "rule_id": "x", "reason": ""})
    out = Commands(hub).handle("승인")
    assert "적용 완료" in out[0] and Rules.applied == [{"op": "disable", "id": "x"}]
    assert "없습니다" in Commands(hub).handle("/approve")[0]


def test_fight_flag_and_quit():
    from coach.io.speech import SpeechQueue, ConsoleSink
    hub = _hub()
    q = SpeechQueue(ConsoleSink(lambda s: None))
    quit_called = []
    c = Commands(hub, speech=q, on_quit=lambda: quit_called.append(1))
    c.handle("/fight on")
    assert q.in_fight
    c.handle("/fight off")
    assert not q.in_fight
    c.handle("/quit")
    assert quit_called == [1]

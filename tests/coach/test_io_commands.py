"""명령 라우팅 + 실행(주문 추적기·승인 경로·에이전트 위임)."""
from coach.agent.tools import CoachHub
from coach.io.commands import Command, Commands, route
from tests.coach.test_agent_summary import make_state

CHAMPS = ["챔피언이름3", "징크스"]


def test_routing_table():
    assert route("").kind == "empty"
    assert route("적 원딜 플").kind == "spell"
    assert route("탑 텔 빠짐").kind == "spell"
    assert route("징크스 점멸 언제", CHAMPS).kind == "spell"
    # 스펙 §0·§6.5 선언된 동작 변경: "지금 뭐 사?"는 LLM 대신 즉답(quick). 예전 기대값은 "ask".
    assert route("지금 뭐 사야 돼?") == Command("quick", "buy")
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
    # "지금 뭐 사?"는 이제 즉답(스펙 §6.5) — 자유 질문 경로는 다른 질문·/ask 로 확인한다.
    hub = _hub()
    ag = FakeAgent()
    assert Commands(hub, agent=ag).handle("라인전 어떻게 해?") == []
    assert Commands(hub, agent=ag).handle("/ask 지금 뭐 사?") == []
    assert ag.asked == ["라인전 어떻게 해?", "지금 뭐 사?"]
    assert "꺼져" in Commands(hub, agent=None).handle("라인전 어떻게 해?")[0]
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


# ─────────────── 음성 입력(스펙 §6.5): 말투·받기·즉답·되묻기 ───────────────
import dataclasses  # noqa: E402

import pytest  # noqa: E402

from tests.coach.test_agent_summary import FakeReco  # noqa: E402

ALLY_NAMES = ["가렌", "리 신", "아리", "카이사", "노틸러스"]           # P3(카이사) = 나
ENEMY_NAMES = ["다리우스", "녹턴", "카사딘", "케이틀린", "쓰레쉬"]       # P5..P9
CAIT = "P8#KR1"
KASSADIN = "P7#KR1"


class FakeTimers:
    def summary(self, state):
        return {"dragon_spawn_in": {"seconds": 75.4, "mmss": "1:15"},
                "baron_spawn_in": {"seconds": 0.0, "mmss": "0:00"},
                "grubs_spawn_in": {"seconds": None, "mmss": None},
                "next_cannon_wave_in": {"seconds": 30.0, "mmss": "0:30"},
                "dragon_is_elder": False}


def _named_hub(t=600.0, reco=False, timers=False):
    from coach.live.spells import SummonerSpellTracker
    st = make_state(t)
    names = ALLY_NAMES + ENEMY_NAMES
    st = dataclasses.replace(st, players=tuple(dataclasses.replace(p, champion=n)
                                                for p, n in zip(st.players, names)))
    hub = CoachHub(spells=SummonerSpellTracker(timings={}),
                   reco_get=(lambda: [FakeReco(1)]) if reco else None,
                   timers=FakeTimers() if timers else None)
    hub.set_state(st)
    return hub


def _flash_ready(hub, pid):
    return hub.spells.status(pid, "SummonerFlash", hub.game_time()).ready


def test_voice_spell_ack_and_undo():
    hub = _named_hub()
    acks = []
    c = Commands(hub, ack=acks.append)
    out = c.handle("케틀 노플")
    assert out and not _flash_ready(hub, CAIT)
    assert acks == ["오케이, 케틀 노플"]
    out = c.handle("취소")
    assert out[0].startswith("취소") and _flash_ready(hub, CAIT)
    assert acks[-1] == "오케이, 취소"
    c.handle("적 원딜 플")                      # 기존 말투도 같은 경로
    assert not _flash_ready(hub, CAIT) and acks[-1] == "오케이, 적 원딜 플"


def test_spell_query_answer_is_spoken():
    hub = _named_hub()
    acks = []
    c = Commands(hub, ack=acks.append)
    c.handle("케틀 노플")
    out = c.handle("케틀 플 언제?")
    assert "남" in out[0] and acks[-1] == out[0]


def test_cosmic_voice():
    hub = _named_hub()
    acks = []
    c = Commands(hub, ack=acks.append)
    c.handle("케틀 통찰 있어")
    assert hub.spells.cosmic(CAIT) == "assumed_yes"
    assert acks[-1] == "오케이, 케틀 통찰 있어"
    c.handle("케틀 통찰 없어")
    assert hub.spells.cosmic(CAIT) == "assumed_no"
    c.handle("케틀 통찰 몰라")
    assert hub.spells.cosmic(CAIT) == "unknown"


def test_quick_answers_no_llm():
    hub = _named_hub(reco=True, timers=True)
    ag = FakeAgent()
    acks = []
    c = Commands(hub, agent=ag, ack=acks.append)
    buy = c.handle("지금 뭐 사?")
    assert len(buy) == 1 and "아이템1" in buy[0] and "롱소드" in buy[0] and "\n" not in buy[0]
    dragon = c.handle("용 언제?")
    assert len(dragon) == 1 and "드래곤" in dragon[0] and "1분 15초" in dragon[0]
    assert "바론" in c.handle("바론 언제")[0] and "나와" in c.handle("바론 언제")[0]
    assert "30초" in c.handle("다음 대포 언제?")[0]
    assert "몰라" in c.handle("유충 언제")[0]
    assert ag.asked == []                        # LLM 을 부르지 않는다
    assert acks[:2] == [buy[0], dragon[0]]        # 즉답은 말로도
    # LLM 이 꺼져 있어도 같은 즉답
    assert "아이템1" in Commands(hub, agent=None).handle("뭐 사야 돼")[0]
    assert "1분 15초" in Commands(hub, agent=None).handle("용 언제")[0]
    # 타이머·추천이 없으면 없다고 한 줄
    bare = Commands(_named_hub(), agent=None)
    assert len(bare.handle("용 언제")) == 1 and len(bare.handle("뭐 사?")) == 1
    # "자세히" 는 LLM — 직전 즉답 질문을 넘긴다
    c.handle("용 언제?")
    assert c.handle("자세히") == []
    assert len(ag.asked) == 1 and "용 언제" in ag.asked[0] and "자세히" in ag.asked[0]


def test_quiet_and_speak():
    from coach.io.speech import ConsoleSink, SpeechQueue
    hub = _named_hub(t=600.0)
    acks = []
    q = SpeechQueue(ConsoleSink(lambda s: None))
    c = Commands(hub, speech=q, ack=acks.append)
    c.handle("조용히")
    assert hub.flags["quiet_until"] == pytest.approx(660.0)
    assert acks[-1] == "오케이, 조용히"
    c.handle("말해")
    assert "quiet_until" not in hub.flags
    assert acks[-1] == "오케이, 말해"
    c.handle("조용히 해 줘.")
    assert hub.flags["quiet_until"] == pytest.approx(660.0)


def test_garbage_and_long_utterances():
    hub = _named_hub()
    ag = FakeAgent()
    acks = []
    c = Commands(hub, agent=ag, ack=acks.append)
    assert c.handle("") == [] and c.handle("   ") == [] and acks == []
    out = c.handle("어어 음")
    assert len(out) == 1 and "다시" in out[0] and acks == out
    out = c.handle("시청해 주셔서 감사합니다.")       # 무음에서 whisper 가 지어내는 말
    assert len(out) == 1 and "다시" in out[0]
    long = "용 언제 나오는지랑 그 다음에 바론까지 우리 팀이 뭘 준비해야 하는지 하나씩 알려줘 지금 플 없는 사람도"
    assert len(long) > 40
    assert c.handle(long) == []
    assert ag.asked == [long]                        # 긴 말은 즉답·주문으로 해석하지 않고 LLM 질문
    assert _flash_ready(hub, CAIT)
    assert "꺼져" in Commands(hub, agent=None).handle(long)[0]


def test_ambiguous_name_asks_back_then_choice():
    hub = _named_hub()
    acks = []
    c = Commands(hub, ack=acks.append)
    c.handle("카사 노플")
    assert "카이사요" in acks[-1] and "카사딘이요" in acks[-1] and acks[-1].endswith("?")
    assert hub.flags.get("pending_confirm") and _flash_ready(hub, KASSADIN)
    c.handle("카사딘")
    assert not _flash_ready(hub, KASSADIN) and acks[-1] == "오케이, 카사딘 노플"
    assert "pending_confirm" not in hub.flags


def test_fuzzy_name_confirm_yes_and_expiry():
    hub = _named_hub()
    acks = []
    now = [100.0]
    c = Commands(hub, ack=acks.append, clock=lambda: now[0])
    c.handle("케이트린 노플")
    assert acks[-1] == "케이틀린 노플이요?" and _flash_ready(hub, CAIT)
    c.handle("응")
    assert not _flash_ready(hub, CAIT) and acks[-1] == "오케이, 케이틀린 노플"
    # 10초가 지나면 "응" 은 확정이 아니다
    hub2 = _named_hub()
    c2 = Commands(hub2, ack=acks.append, clock=lambda: now[0])
    c2.handle("케이트린 노플")
    now[0] += 11.0
    out = c2.handle("응")
    assert _flash_ready(hub2, CAIT) and "다시" in out[0]
    # "아니" 는 취소
    c2.handle("케이트린 노플")
    c2.handle("아니")
    assert _flash_ready(hub2, CAIT) and "pending_confirm" not in hub2.flags


def test_partial_utterance_asks_for_missing_part():
    hub = _named_hub()
    acks = []
    c = Commands(hub, ack=acks.append)
    c.handle("케틀")
    assert acks[-1] == "케이틀린 무슨 주문이요?"
    c.handle("노플")
    assert not _flash_ready(hub, CAIT) and acks[-1] == "오케이, 케틀 노플"
    hub2 = _named_hub()
    c2 = Commands(hub2, ack=acks.append)
    c2.handle("노플")
    assert acks[-1] == "누구 점멸이요?"
    c2.handle("케틀")
    assert not _flash_ready(hub2, CAIT) and acks[-1] == "오케이, 케틀 노플"


def test_approve_acks_then_applies():
    hub = _named_hub()

    class Rules:
        applied = []

        def apply_change(self, change):
            self.applied.append(change)
            return None

    hub.rules = Rules()
    hub.proposals.add({"change": {"op": "disable", "id": "x"}, "action": "disable", "rule_id": "x", "reason": ""})
    acks = []
    c = Commands(hub, ack=acks.append)
    out = c.handle("승인.")
    assert "적용 완료" in out[0] and Rules.applied == [{"op": "disable", "id": "x"}]
    assert acks == ["오케이, 승인"]
    c.handle("/approve")
    assert acks[-1] == "승인할 제안이 없습니다."


def test_ack_errors_do_not_break_commands():
    hub = _named_hub()

    def bad(_):
        raise RuntimeError("tts down")

    out = Commands(hub, ack=bad).handle("케틀 노플")
    assert out and not _flash_ready(hub, CAIT)

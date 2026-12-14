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


def _named_hub(t=600.0, reco=False, timers=False, names=None):
    from coach.live.spells import SummonerSpellTracker
    st = make_state(t)
    names = names or (ALLY_NAMES + ENEMY_NAMES)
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
    # 2026-12-14 사용자 결정: 포지션으로 지목하면 알아들은 뜻(챔피언 이름)으로 받는다(예전: "오케이, 적 원딜 플")
    assert not _flash_ready(hub, CAIT) and acks[-1] == "오케이, 케이틀린 노플"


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


def test_fuzzy_name_high_confidence_applies_silently():
    """2026-12-14 사용자 결정: 높은 확신 보정은 조용히 적용(예전: 항상 "케이틀린 노플이요?" 로 확인).
    받기는 알아들은 뜻(챔피언 이름)으로 — 들은 말("케이트린")을 되풀이하지 않는다."""
    hub = _named_hub()
    acks = []
    c = Commands(hub, ack=acks.append)
    c.handle("케이트린 노플")
    assert not _flash_ready(hub, CAIT) and acks == ["오케이, 케이틀린 노플"]
    assert "pending_confirm" not in hub.flags


# 두 번째 실게임 시험(2026-12-14, 세션 로그 coach-20261214-213352)의 판: 적 탑 이렐리아·정글 카서스·미드 브랜드.
KARTHUS_NAMES = ["가렌", "리 신", "아리", "카이사", "노틸러스", "이렐리아", "카서스", "브랜드", "케이틀린", "쓰레쉬"]
IRELIA, KARTHUS, BRAND = "P5#KR1", "P6#KR1", "P7#KR1"


def _karthus_hub():
    hub = _named_hub(names=KARTHUS_NAMES)
    spells = {"카서스": ("SummonerFlash", "SummonerExhaust"), "브랜드": ("SummonerFlash", "SummonerTeleport")}
    st = hub.state
    hub.set_state(dataclasses.replace(st, players=tuple(
        dataclasses.replace(p, summoner_spells=spells.get(p.champion, p.summoner_spells)) for p in st.players)))
    return hub


def test_real_mishearing_asks_back_with_corrected_meaning_then_expiry_and_no():
    """"카서스 탈진 없어" → 받아쓰기 "가오스 설진 없어"(실게임) → 중간 확신 → "카서스 탈진이요?" 로 되묻는다."""
    hub = _karthus_hub()
    acks = []
    now = [100.0]
    c = Commands(hub, ack=acks.append, clock=lambda: now[0])
    assert c.handle_voice("가오스 설진 없어.") == ["카서스 탈진이요?"]
    assert acks == ["카서스 탈진이요?"] and _ready(hub, KARTHUS, "SummonerExhaust")
    c.handle_voice("응")
    assert not _ready(hub, KARTHUS, "SummonerExhaust") and acks[-1] == "오케이, 카서스 노탈진"
    # 10초가 지나면 "응" 은 확정이 아니다
    hub2 = _karthus_hub()
    c2 = Commands(hub2, ack=acks.append, clock=lambda: now[0])
    c2.handle_voice("가오스 설진 없어.")
    now[0] += 11.0
    out = c2.handle_voice("응")
    assert _ready(hub2, KARTHUS, "SummonerExhaust") and "다시" in out[0]
    # "아니" 는 취소
    c2.handle_voice("가오스 설진 없어.")
    c2.handle_voice("아니")
    assert _ready(hub2, KARTHUS, "SummonerExhaust") and "pending_confirm" not in hub2.flags


def test_ack_says_understood_meaning():
    """받기(스펙 §6.5 + 2026-12-14 사용자 결정): 사용자가 이름·줄임말로 지목했으면 그 말 그대로, 포지션으로 지목했거나
    받아쓰기를 고쳤으면 알아들은 챔피언 이름으로("자꾸 미드 노텔" → "오케이, 브랜드 노텔")."""
    hub = _karthus_hub()
    acks = []
    c = Commands(hub, ack=acks.append)
    c.handle_voice("자꾸 미드 노텔.")                      # 실게임: '적 미드 노텔' 이 '자꾸 미드 노텔' 로
    assert not _ready(hub, BRAND, "SummonerTeleport") and acks == ["오케이, 브랜드 노텔"]
    c.handle_voice("이렐리아 노플.")
    assert not _ready(hub, IRELIA) and acks[-1] == "오케이, 이렐리아 노플"
    c.handle_voice("카서스 탈진 없어.")
    assert acks[-1] == "오케이, 카서스 탈진 없어"
    c.handle_voice("케이트린 노플")
    assert acks[-1] == "오케이, 케이틀린 노플"
    c.handle_voice("탑 플 있음")                             # 돌아옴 보고도 이름으로
    assert _ready(hub, IRELIA) and acks[-1] == "오케이, 이렐리아 플 있음"
    c.handle_voice("우리 미드 노플")                         # 우리 팀은 '우리' 를 붙인다
    assert not _ready(hub, "P2#KR1") and acks[-1] == "오케이, 우리 아리 노플"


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


# ─────────────── 음성 입력은 항상 말로 대답한다(첫 실게임 시험 2026-12-14) ───────────────
from coach.io.commands import (NO_LLM_CAP_REPLY, NO_LLM_REPLY, UNCLEAR_REPLY,  # noqa: E402
                               VOICE_ERROR_REPLY)

# 첫 실게임 시험의 판: 나 = 유나라(P3), 적 = 그라가스/워윅/벡스/유나라/룰루 — 케이틀린 없음, 유나라가 양 팀에.
MIRROR_NAMES = ["가렌", "리 신", "아리", "유나라", "노틸러스", "그라가스", "워윅", "벡스", "유나라", "룰루"]
ME = "P3#KR1"
ENEMY_YUNARA = "P8#KR1"


def _ready(hub, pid, spell="SummonerFlash"):
    return hub.spells.status(pid, spell, hub.game_time()).ready


class CappedAgent:
    """비용 상한에 걸린 에이전트(실행 중 상한 도달 — ask 가 거절 사유를 돌려준다)."""

    def __init__(self):
        self.asked = []

    def ask(self, text):
        from coach.agent.coach_agent import CAP_REASON
        self.asked.append(text)
        return False, f"에이전트 꺼짐: {CAP_REASON}"


def test_voice_absent_champion_is_named_not_sent_to_llm():
    """이 판에 없는 챔피언의 주문 말("케틀 노플") → "케틀은 이 판에 없어요"(들은 말 그대로), LLM 으로 보내지 않는다.
    콘솔 입력은 예전 그대로(LLM 질문, 새 실패 문장을 말하지 않음)."""
    hub = _named_hub(names=MIRROR_NAMES)
    ag = FakeAgent()
    acks = []
    c = Commands(hub, agent=ag, ack=acks.append)
    assert c.handle_voice("케틀 노플") == ["케틀은 이 판에 없어요."]
    assert acks == ["케틀은 이 판에 없어요."] and ag.asked == []
    c.handle_voice("카이사 노텔")
    assert acks[-1] == "카이사는 이 판에 없어요."
    c.handle_voice("케틀이 노플")                   # 조사가 붙어도 줄임말로 부른다
    assert acks[-1] == "케틀은 이 판에 없어요."
    assert all(_ready(hub, p.riot_id) for p in hub.state.players)
    acks.clear()
    assert c.handle("케틀 노플") == [] and ag.asked == ["케틀 노플"] and acks == []


def test_voice_mirrored_champion_asks_which_team():
    """같은 챔피언이 양 팀에 있고 팀을 말하지 않았으면 되묻는다 → "적"/"우리"(또는 "우리 유나라")로 확정."""
    hub = _named_hub(names=MIRROR_NAMES)
    acks = []
    c = Commands(hub, ack=acks.append)
    c.handle_voice("유나라 노플")
    assert acks == ["적 유나라요, 우리 유나라요?"]
    assert hub.flags.get("pending_confirm") and _ready(hub, ENEMY_YUNARA) and _ready(hub, ME)
    c.handle_voice("적")
    assert not _ready(hub, ENEMY_YUNARA) and _ready(hub, ME)
    assert acks[-1] == "오케이, 적 유나라 노플" and "pending_confirm" not in hub.flags
    c.handle_voice("유나라 노힐")
    c.handle_voice("우리 유나라")
    assert not _ready(hub, ME, "SummonerHeal") and _ready(hub, ENEMY_YUNARA, "SummonerHeal")
    assert acks[-1] == "오케이, 우리 유나라 노힐"
    n = len(acks)
    c.handle_voice("우리 유나라 노플")                 # 팀을 말했으면 묻지 않는다
    assert acks[n:] == ["오케이, 우리 유나라 노플"] and not _ready(hub, ME)


def test_voice_short_chat_goes_to_llm_but_filler_and_noise_ask_again():
    """2026-12-14 사용자 결정(두 번째 실게임 시험): 명령이 아닌 짧은 말("안녕", "하이", "아니 대답 좀 해봐")은 LLM 으로
    (예전: 질문처럼 안 보이면 "잘 못 들었어요"). 군말·잡음·빈 소리만 예전처럼 되묻는다."""
    hub = _named_hub()
    ag = FakeAgent()
    acks = []
    c = Commands(hub, agent=ag, ack=acks.append)
    chat = ["안녕.", "어 어, 하이.", "아니 대답 좀 해봐.", "여보세요?", "라인 밀어", "라인전 어떻게 해?"]
    for text in chat:
        assert c.handle_voice(text) == [], text
    assert ag.asked == chat and acks == []                     # LLM 답이 곧 대답(따로 말하지 않는다)
    for text in ("어어 음", "음", "시청해 주셔서 감사합니다.", "...", "네"):
        c.handle_voice(text)
        assert acks[-1] == UNCLEAR_REPLY, text
    assert ag.asked == chat and len(acks) == 5
    assert c.handle("라인 밀어") == [] and ag.asked[-1] == "라인 밀어"       # 콘솔은 그대로 LLM


def test_voice_question_uses_agent_voice_lane_console_does_not():
    """음성 질문은 에이전트의 음성 전용 빠른 길(``ask_voice``)로, 콘솔 질문은 예전 ``ask`` 로."""
    class VoiceAgent(FakeAgent):
        def __init__(self):
            super().__init__()
            self.voiced = []

        def ask_voice(self, text):
            self.voiced.append(text)
            return True, "ok"

    hub = _named_hub()
    ag = VoiceAgent()
    c = Commands(hub, agent=ag, ack=lambda _: None)
    c.handle_voice("여보세요?")
    c.handle("라인전 어떻게 해?")
    assert ag.voiced == ["여보세요?"] and ag.asked == ["라인전 어떻게 해?"]


def test_voice_question_when_llm_off_or_over_cap():
    hub = _named_hub()
    acks = []
    Commands(hub, agent=None, ack=acks.append).handle_voice("라인전 어떻게 해?")
    assert acks == [NO_LLM_REPLY]
    Commands(hub, agent=CappedAgent(), ack=acks.append).handle_voice("라인전 어떻게 해?")
    assert acks[-1] == NO_LLM_CAP_REPLY and "비용 상한" in NO_LLM_CAP_REPLY
    capped_at_start = Commands(hub, agent=None, ack=acks.append)
    capped_at_start.no_llm_reply = NO_LLM_CAP_REPLY        # 앱: 시작 때 이미 상한이면
    capped_at_start.handle_voice("라인전 어떻게 해?")
    assert acks[-1] == NO_LLM_CAP_REPLY


def test_voice_every_utterance_gets_exactly_one_reply():
    hub = _named_hub(reco=True, timers=True)
    ag = FakeAgent()
    acks = []
    c = Commands(hub, agent=ag, ack=acks.append)
    for text in ("케틀 노플", "케틀 플 언제?", "취소", "용 언제", "뭐 사?", "어어 음", "시청해 주셔서 감사합니다.",
                 "벡스 노플", "케틀 통찰 있어", "조용히", "말해", "카사 노플", "카사딘", "케틀", "노플",
                 "승인", "   "):
        n = len(acks)
        c.handle_voice(text)
        assert len(acks) == n + 1, (text, acks[n:])
    n = len(acks)
    c.handle_voice("라인전 어떻게 해?")              # LLM 답이 대답 — 따로 말하지 않는다
    c.handle_voice("라인 밀어")                     # 짧은 말도 LLM(2026-12-14 사용자 결정)
    assert len(acks) == n and ag.asked == ["라인전 어떻게 해?", "라인 밀어"]

    def boom(arg):
        raise RuntimeError("x")

    c._do_spell = boom                                 # 처리 중 예외도 한 번 말한다
    out = c.handle_voice("적 원딜 플")
    assert acks[n:] == [VOICE_ERROR_REPLY] and "오류" in out[0]


# ─────────── 리뷰 Fix C 1차: 평범한 말은 보정하지 않고, 주문 말이 든 질문·혼잣말은 LLM 으로 ───────────
class _VoiceAgent(FakeAgent):
    def __init__(self):
        super().__init__()
        self.voiced = []

    def ask_voice(self, text):
        self.voiced.append(text)
        return True, "ok"


@pytest.mark.parametrize("text", ["지금 점멸 써도 돼?", "텔 타도 돼?", "점멸 없이 싸워도 돼?", "정말 점멸 아깝다.",
                                  "원딜 정말 못한다.", "우린 점멸 다 있어.", "이제 플 있어.", "점멸 쓸까?",
                                  "힐 지금 쓸까?", "탑 가야 돼?"])
def test_voice_spell_word_chat_goes_to_llm_not_absent_or_record(text):
    """주문 말이 들어 있어도 진짜 대상(이 판 챔피언·포지션)이 없으면 명령이 아니다 → LLM. "<말>은 이 판에 없어요"는
    그 말이 진짜 챔피언 이름·줄임말일 때만(컨트롤러 판정 2026-12-14)."""
    hub = _karthus_hub()
    ag = _VoiceAgent()
    acks = []
    c = Commands(hub, agent=ag, ack=acks.append)
    assert c.handle_voice(text) == [] and ag.voiced == [text] and acks == []
    assert all(_ready(hub, p.riot_id, sp) for p in hub.state.players for sp in p.summoner_spells)


def test_absent_target_only_for_real_champion_words():
    hub = _named_hub(names=MIRROR_NAMES)                    # 케이틀린·카이사 없음
    ag = _VoiceAgent()
    acks = []
    c = Commands(hub, agent=ag, ack=acks.append)
    c.handle_voice("케틀 노플")
    c.handle_voice("카이사 노텔")
    assert acks == ["케틀은 이 판에 없어요.", "카이사는 이 판에 없어요."] and ag.voiced == []
    c.handle_voice("지금 점멸 써도 돼?")
    assert ag.voiced == ["지금 점멸 써도 돼?"] and len(acks) == 2


def test_medium_correction_of_a_query_asks_back_too():
    """중간 확신 추정은 조회에도 조용히 적용하지 않는다: "가오스 플 언제?" → "카서스 플 언제요?" → "응" 이면 답."""
    hub = _karthus_hub()
    acks = []
    c = Commands(hub, ack=acks.append)
    assert c.handle_voice("가오스 플 언제?") == ["카서스 플 언제요?"]
    c.handle_voice("응")
    assert "카서스" in acks[-1] and "pending_confirm" not in hub.flags


def test_quick_buy_stats_prefix():
    """통계 추천([통계])의 즉답은 "통계로는" 으로 시작한다(구매·저축 둘 다). 데이터가 없으면([미지원]) 그 이유를 말한다."""
    from tests.coach.test_agent_summary import stats_reco
    hub = _named_hub()
    hub.reco_get = lambda: [stats_reco()]
    out = Commands(hub, agent=None).handle("지금 뭐 사?")
    assert len(out) == 1 and out[0].startswith("통계로는")
    assert "롱소드" in out[0] and "350골드" in out[0] and "오만" in out[0]
    hub.reco_get = lambda: [stats_reco(buy_now_ids=(), buy_now_names=(), cost=0)]
    out = Commands(hub, agent=None).handle("뭐 사?")
    assert out[0].startswith("통계로는") and "모으" in out[0] and "오만" in out[0]
    hub.reco_get = lambda: [stats_reco(buy_now_ids=(), buy_now_names=(), cost=0, tags=("[미지원]",),
                                       reason="이 챔피언은 추천 데이터가 없어요", target="")]
    out = Commands(hub, agent=None).handle("뭐 사?")
    assert out == ["이 챔피언은 추천 데이터가 없어요."]
    assert "통계로는" not in Commands(_named_hub(reco=True), agent=None).handle("뭐 사?")[0]   # 엔진 추천은 그대로

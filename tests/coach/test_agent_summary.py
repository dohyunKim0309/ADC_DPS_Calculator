"""coach.agent.summary — 크기 상한·결정성·선택 섹션."""
import json

from coach.agent import summary as S
from coach.live.state import (ActivePlayerState, GameEvent, GameState, ItemSlot, PlayerState)

LONG_ITEMS = ["몰락한 왕의 검", "크라켄 학살자", "구인수의 격노검", "루난의 허리케인", "무한의 대검", "피바라기"]


def _player(i, ally, me=False, pos="BOTTOM", dead=False):
    return PlayerState(
        riot_id=f"P{i}#KR1", champion=f"챔피언이름{i}", champion_key=f"Champ{i}", team="ORDER" if ally else "CHAOS",
        is_ally=ally, is_me=me, position=pos, level=13,
        items=tuple(ItemSlot(id=3000 + k, name=n, count=1, slot=k) for k, n in enumerate(LONG_ITEMS))
        + (ItemSlot(id=3340, name="투명 와드", count=1, slot=6),),
        summoner_spells=("SummonerFlash", "SummonerHeal"), summoner_spell_names=("점멸", "회복"),
        keystone="치명적 속도", kills=3, deaths=2, assists=5, cs=150, is_dead=dead, respawn_timer=12.3 if dead else 0.0)


def make_state(t=754.2):
    pos = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
    players = tuple(_player(i, True, me=(i == 3), pos=pos[i]) for i in range(5)) + \
        tuple(_player(5 + i, False, pos=pos[i], dead=(i == 1)) for i in range(5))
    me = ActivePlayerState(riot_id="P3#KR1", level=13, current_gold=1234.56, stats={}, abilities={"Q": 5},
                           full_runes={}, current_health=800.0, max_health=1600.0)
    return GameState(game_time=t, game_mode="CLASSIC", map_number=11, me=me, players=players,
                     events=(GameEvent(0, "GameStart", 0.0, {}),))


class FakeReco:
    def __init__(self, i):
        self.target_name = f"아이템{i}"
        self.buy_now_ids = (1036, 1037)
        self.buy_now_names = ("롱소드", "곡괭이")
        self.buy_now_cost = 1225
        self.mdpg_now = 81.234
        self.score = 512.77
        self.dps_now = 400.0
        self.dps_after = 431.0
        self.tags = ("[가정]",)
        self.reason = "즉시 mDPG 1위, 다음 칸 크리 시너지까지 고려하면 미래 가치도 높음" * 2


def test_summary_none_state():
    assert S.build_summary(None) == {"game": "none"}


def test_summary_contents_and_rounding():
    st = make_state()
    s = S.build_summary(st, timers={"dragon_spawn_in": {"seconds": 75.4, "mmss": "1:15"}, "cannon_wave_next": True},
                        recos=[FakeReco(1)], max_tokens=5000)
    assert s["t"] == "12:34"
    assert s["me"]["gold"] == 1235 and s["me"]["hp%"] == 50
    assert len(s["enemies"]) == 5 and len(s["allies"]) == 4
    assert all("투명 와드" not in p["items"] for p in s["enemies"])      # 장신구 제외
    assert s["enemies"][1]["dead"] == 12
    assert s["timers"]["dragon"] == "1:15"
    assert s["reco"][0]["dps%"] == 7.8 and s["reco"][0]["buy_now"] == ["롱소드", "곡괭이"]


def test_summary_size_bound_and_trim_order():
    st = make_state()
    big_spells = {f"적 {i}": {"점멸": "3:12", "점화": "ready"} for i in range(5)}
    recos = [FakeReco(i) for i in range(5)]
    for cap in (600, 400, 250):
        s = S.build_summary(st, timers={"dragon_spawn_in": 75.0, "baron_spawn_in": 900.0}, spells=big_spells,
                            recos=recos, threat={"note": "x" * 300}, vision={"enemy_jungle": "아군 레드"}, max_tokens=cap)
        txt = S.dumps(s)
        assert S.estimate_tokens(txt) <= cap, (cap, S.estimate_tokens(txt))
        assert s.get("trimmed") is True
        assert "me" in s and "enemies" in s        # 핵심 정보는 끝까지 남는다


def test_summary_deterministic_bytes():
    st = make_state()
    a = S.summary_json(st, recos=[FakeReco(1)])
    b = S.summary_json(st, recos=[FakeReco(1)])
    assert a == b
    json.loads(a)


def test_estimate_tokens_conservative_for_korean():
    assert S.estimate_tokens("가" * 10) >= 10
    assert S.estimate_tokens("abcdefg") == 2


def stats_reco(buy_now_ids=(1036,), buy_now_names=("롱소드",), cost=350, tags=("[통계]",),
               reason="엔진 미지원 — 통계 추천(OP.GG 16.24, adc, 표본 180,746판, 승률 50%)", target="오만"):
    """통계 추천 한 줄(mDPG·score NaN — 기존 [미지원] 과 같은 표기). 다른 테스트 파일도 쓴다."""
    from coach.reco.types import Recommendation
    return Recommendation(
        target_item_id=6697, target_name=target, buy_now_ids=tuple(buy_now_ids), buy_now_cost=cost,
        gold_after=0, mdpg_now=float("nan"), score=float("nan"), dps_now=0.0, dps_after=0.0, per_target={},
        defense=None, tags=tuple(tags), reason=reason, buy_now_names=tuple(buy_now_names))


def test_summary_stats_reco_has_no_nan():
    """통계 추천 → 요약에 mdpg·score 키가 없고(NaN 이 LLM 으로 새지 않음) 태그 [통계] 와 근거는 남는다."""
    d = S._reco(stats_reco())
    assert "mdpg" not in d and "score" not in d and "dps%" not in d
    assert "[통계]" in d["tags"] and "OP.GG" in d["why"]
    assert d["target"] == "오만" and d["buy_now"] == ["롱소드"] and d["cost"] == 350
    json.dumps(d, allow_nan=False)
    json.dumps(S.build_summary(make_state(), recos=[stats_reco()], max_tokens=5000), allow_nan=False)

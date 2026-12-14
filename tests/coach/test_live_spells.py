"""coach.live.spells — 쿨다운·가속·통찰력 추론·한국어 명령·채팅 파서 테스트."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from coach.live.spells import (SummonerSpellTracker, cooldown_with_haste, josa_eunneun, josa_iga, normalize_spell,
                               parse_chat_spell_timer, parse_spell_command, spell_key_from_raw)
from coach.live.state import parse_allgamedata

FIX = Path(__file__).parent / "fixtures" / "live"


def state(name):
    """픽스처 → GameState."""
    return parse_allgamedata(json.loads((FIX / name).read_text(encoding="utf-8")))


def test_haste_formula():
    """cd = base × 100/(100+haste) — research.md §5.3 검산값."""
    assert cooldown_with_haste(300, 0) == 300
    assert cooldown_with_haste(300, 10) == pytest.approx(272.727, abs=1e-3)
    assert cooldown_with_haste(300, 18) == pytest.approx(254.237, abs=1e-3)
    assert cooldown_with_haste(300, 28) == pytest.approx(234.375, abs=1e-3)


@pytest.mark.parametrize("name,key", [
    ("플", "SummonerFlash"), ("플래시", "SummonerFlash"), ("점멸", "SummonerFlash"), ("Flash", "SummonerFlash"),
    ("텔", "SummonerTeleport"), ("순간이동", "SummonerTeleport"), ("Unleashed Teleport", "SummonerTeleport"),
    ("점화", "SummonerDot"), ("이그나이트", "SummonerDot"), ("회복", "SummonerHeal"), ("힐", "SummonerHeal"),
    ("방어막", "SummonerBarrier"), ("배리어", "SummonerBarrier"), ("탈진", "SummonerExhaust"),
    ("정화", "SummonerBoost"), ("유체화", "SummonerHaste"), ("강타", "SummonerSmite"), ("없는주문", None),
])
def test_normalize(name, key):
    """한/영 별칭 정규화."""
    assert normalize_spell(name) == key


def test_raw_keys():
    """rawDisplayName 변형 접기."""
    assert spell_key_from_raw("GeneratedTip_SummonerSpell_S12_SummonerTeleportUpgrade_DisplayName") == "SummonerTeleport"
    assert spell_key_from_raw("GeneratedTip_SummonerSpell_S5_SummonerSmitePlayerGanker_DisplayName") == "SummonerSmite"
    assert spell_key_from_raw(None) is None


@pytest.mark.parametrize("text,team,pos,spell,action", [
    ("적 원딜 플", "enemy", "BOTTOM", "SummonerFlash", "used"),
    ("탑 텔 빠짐", "enemy", "TOP", "SummonerTeleport", "used"),
    ("서폿 점멸", "enemy", "UTILITY", "SummonerFlash", "used"),
    ("우리 정글 강타 있음", "ally", "JUNGLE", "SummonerSmite", "ready"),
    ("미드 점화 언제?", "enemy", "MIDDLE", "SummonerDot", "query"),
    ("원딜플", "enemy", "BOTTOM", "SummonerFlash", "used"),
    ("상대 봇 힐 썼음", "enemy", "BOTTOM", "SummonerHeal", "used"),
])
def test_parse_command(text, team, pos, spell, action):
    """짧은 한국어 명령 파싱(팀 기본=적, 동작 기본=사용)."""
    c = parse_spell_command(text)
    assert (c.team, c.position, c.spell, c.action) == (team, pos, spell, action)


def test_parse_command_rejects_incomplete():
    """주문 또는 대상 없으면 None; 영어 별칭은 단어 경계."""
    assert parse_spell_command("적 원딜") is None
    assert parse_spell_command("플") is None
    assert parse_spell_command("stop it") is None
    c = parse_spell_command("징크스 플", ["징크스", "카이사"])
    assert c.champion == "징크스" and c.spell == "SummonerFlash"


def test_mark_used_and_status_with_rune_knowledge():
    """적 원딜(징크스)은 영감 없음 → 통찰력 확실히 없음 → 불확실 범위 0."""
    st = state("allgamedata_early_0330.json")
    tr = SummonerSpellTracker()
    tr.update_state(st)
    jinx = st.by_position("enemy", "BOTTOM").riot_id
    assert tr.cosmic(jinx) == "assumed_no"
    s = tr.mark_used(jinx, "플", 200.0)
    assert s.remaining == pytest.approx(300.0) and s.remaining_min == s.remaining_max
    s = tr.status(jinx, "SummonerFlash", 350.0)
    assert not s.ready and s.remaining == pytest.approx(150.0)
    assert tr.status(jinx, "SummonerFlash", 500.0).ready


def test_unknown_cosmic_gives_range_and_ionian_detected():
    """적 서폿(쓰레쉬): 영감 있음 → 통찰력 모름 → 범위; 14분 스냅샷에서 아이오니아 장화(3158) 감지."""
    st = state("allgamedata_mid_1400.json")
    tr = SummonerSpellTracker()
    tr.update_state(st)
    th = st.by_position("enemy", "UTILITY").riot_id
    assert tr.cosmic(th) == "unknown" and tr.item_haste(th) == 10.0
    s = tr.mark_used(th, "SummonerFlash", 840.0)
    assert s.remaining == pytest.approx(cooldown_with_haste(300, 10))            # 기본 추정 = 통찰력 없음
    assert s.remaining_min == pytest.approx(cooldown_with_haste(300, 28))
    assert s.remaining_max == pytest.approx(cooldown_with_haste(300, 10))


def test_crimson_lucidity_by_name():
    """이름 패턴으로 진홍의 명석함(20) 감지."""
    tr = SummonerSpellTracker()
    tr._items["p"] = ((99999, "진홍의 명석함"),)
    assert tr.item_haste("p") == 20.0


def test_infer_cosmic_from_observed_ready():
    """관측 쿨 ≈ 254초 → 통찰력 있음, ≈300 → 없음."""
    tr = SummonerSpellTracker()
    tr.mark_used("a", "SummonerFlash", 100.0)
    assert tr.report_observed_ready("a", "SummonerFlash", 100.0 + 255.0) == "assumed_yes"
    assert tr.status("a", "SummonerFlash", 360.0).ready         # 기록 삭제됨
    tr.mark_used("b", "SummonerFlash", 100.0)
    assert tr.report_observed_ready("b", "SummonerFlash", 400.5) == "assumed_no"
    tr.mark_used("c", "SummonerFlash", 100.0)
    assert tr.report_observed_ready("c", "SummonerFlash", 600.0) == "unknown"   # 늦은 보고 → 추론 불가
    tr.set_cosmic("c", "assumed_yes")
    assert tr.cosmic("c") == "assumed_yes"
    with pytest.raises(ValueError):
        tr.set_cosmic("c", "maybe")


def test_idempotent_mark_and_undo():
    """3초 이내 재기록은 하나로, undo 는 직전 기록 복원."""
    tr = SummonerSpellTracker()
    tr.mark_used("a", "플", 100.0)
    tr.mark_used("a", "플", 101.5)
    assert tr.status("a", "플", 101.5).used_at == 100.0
    tr.mark_used("a", "플", 500.0)
    assert tr.undo("a", "플") and tr.status("a", "플", 501).used_at == 100.0
    assert tr.undo("a", "플") and not tr.status("a", "플", 501).tracked
    assert not tr.undo("a", "플")


def test_unleashed_teleport_level_scaling():
    """10:00 이후 순간이동은 레벨 기반(1레벨 330 → 18레벨 240) [미확인 값]."""
    tr = SummonerSpellTracker()
    assert tr.base_cooldown("텔", 300.0, 9) == 300.0
    assert tr.base_cooldown("텔", 700.0, 1) == pytest.approx(330.0)
    assert tr.base_cooldown("텔", 700.0, 18) == pytest.approx(240.0)


def test_static_data_injection_and_smite_exception():
    """StaticData 우선, 단 강타는 YAML 90초."""
    sd = SimpleNamespace(summoner=lambda k: SimpleNamespace(cooldown={"SummonerFlash": 299.0,
                                                                        "SummonerSmite": 15.0}[k]))
    tr = SummonerSpellTracker(static_data=sd)
    assert tr.base_cooldown("플") == 299.0 and tr.base_cooldown("강타") == 90.0
    tr2 = SummonerSpellTracker(cooldown_lookup=lambda k: 111.0)
    assert tr2.base_cooldown("점멸") == 111.0


def test_handle_command_flow_and_alert():
    """'적 원딜 플' → 기록 → 쿨 끝나면 on_state 알림 1회."""
    st = state("allgamedata_early_0330.json")
    tr = SummonerSpellTracker()
    r = tr.handle_command("적 원딜 플", st)
    assert r.ok and r.spell == "SummonerFlash" and "징크스" in r.message and "5분" in r.message
    q = tr.handle_command("원딜 플 언제", st, now=st.game_time + 100)
    assert q.ok and q.action == "query" and "3분 20초" in q.message
    bad = tr.handle_command("적 원딜 텔", st)
    assert not bad.ok                                       # 징크스는 텔이 없음
    assert tr.variables(st)["enemy_flash_down_count"] == 1 and tr.variables(st)["my_flash_up"] is True
    later = parse_allgamedata({**json.loads((FIX / "allgamedata_early_0330.json").read_text("utf-8")),
                               "gameData": {"gameTime": st.game_time + 301, "gameMode": "CLASSIC", "mapNumber": 11}})
    alerts = tr.on_state(later)
    assert len(alerts) == 1 and alerts[0].source == "spells" and "점멸" in alerts[0].text
    assert tr.on_state(later) == []


@pytest.mark.parametrize("word,expected", [
    ("점멸", "점멸이"), ("정화", "정화가"), ("순간이동", "순간이동이"), ("강타", "강타가"),
    ("Flash", "Flash이(가)"), ("", "이(가)"),
])
def test_josa_iga(word, expected):
    """주격 조사: 받침이 있으면 "이", 없으면 "가". 한글이 아니면 "이(가)" 그대로."""
    assert josa_iga(word) == expected


def test_spell_messages_use_subject_particle():
    """주문 돌아옴 알림과 '그 주문 없음' 답에 "이(가)" 대신 받침에 맞는 조사가 붙는다."""
    st = state("allgamedata_early_0330.json")
    tr = SummonerSpellTracker()
    bad = tr.handle_command("적 원딜 텔", st)                # 징크스는 텔이 없음
    assert not bad.ok and "순간이동이 없습니다." in bad.message and "이(가)" not in bad.message
    assert tr.handle_command("적 원딜 플", st).ok
    later = parse_allgamedata({**json.loads((FIX / "allgamedata_early_0330.json").read_text("utf-8")),
                               "gameData": {"gameTime": st.game_time + 301, "gameMode": "CLASSIC", "mapNumber": 11}})
    alerts = tr.on_state(later)
    assert len(alerts) == 1 and "점멸이 돌아왔을 수 있습니다." in alerts[0].text and "이(가)" not in alerts[0].text


@pytest.mark.parametrize("word,expected", [
    ("점멸", "점멸은"), ("정화", "정화는"), ("순간이동", "순간이동은"), ("강타", "강타는"),
    ("Flash", "Flash은(는)"), ("", "은(는)"),
])
def test_josa_eunneun(word, expected):
    """보조사: 받침이 있으면 "은", 없으면 "는". 한글이 아니면 "은(는)" 그대로."""
    assert josa_eunneun(word) == expected


def test_spell_query_ready_answer_uses_topic_particle():
    """기록된 주문이 쿨이 다 돈 뒤 조회하면 "점멸은 있는 것으로 봅니다." — "은(는)" 이 없다."""
    st = state("allgamedata_early_0330.json")
    tr = SummonerSpellTracker()
    assert tr.handle_command("적 원딜 플", st).ok
    q = tr.handle_command("원딜 플 언제", st, now=st.game_time + 400)
    assert q.ok and q.action == "query"
    assert "점멸은 있는 것으로 봅니다." in q.message and "은(는)" not in q.message


def test_chat_parser_formats():
    """게임이 쓴 채팅 줄: 프랑스어(flashwatch 관찰), 한국어 [미확인 형식 가정], m:ss."""
    m = parse_chat_spell_timer("Joueur (Champion): Attendez Ahri Saut eclair - 245 sec.", ["Ahri"])
    assert (m.champion, m.spell, m.remaining) == ("Ahri", "SummonerFlash", 245.0)
    m = parse_chat_spell_timer("02:21 Nelo (Ambessa): Morgana a utilise Saut eclair", ["Morgana", "Ambessa"])
    assert m.champion == "Morgana" and m.remaining is None
    m = parse_chat_spell_timer("나원딜 (카이사): 징크스 점멸 - 245초", ["징크스", "카이사"])
    assert (m.champion, m.remaining) == ("징크스", 245.0)
    m = parse_chat_spell_timer("Jinx Flash 4:05", ["Jinx"])
    assert m.remaining == 245
    assert parse_chat_spell_timer("gg wp", ["Jinx"]) is None


def test_chat_sets_exact_remaining_and_infers_cosmic():
    """채팅 남은 초로 확정 + 사용 시각 알면 통찰력 역산."""
    st = state("allgamedata_early_0330.json")
    tr = SummonerSpellTracker()
    tr.update_state(st)
    th = st.by_position("enemy", "UTILITY").riot_id               # 영감 있음 → unknown
    tr.mark_used(th, "SummonerFlash", 100.0)
    r = tr.apply_chat_message("나원딜 (카이사): 쓰레쉬 점멸 - 154초", st, now=200.0)
    assert r is not None and r.player == th
    assert tr.cosmic(th) == "assumed_yes"                         # 100 → 354 = 254초
    s = tr.status(th, "SummonerFlash", 200.0)
    assert s.remaining == pytest.approx(154.0) and s.remaining_min == s.remaining_max
    assert tr.apply_chat_message("hello", st) is None


def test_chat_parser_sender_prefix_without_colon():
    """OCR 이 '이름 (챔피언)' 뒤 ': ' 를 빼먹어도 보낸 사람의 챔피언을 대상으로 고르지 않는다."""
    names = ["카이사", "징크스"]                               # 보낸 사람 챔피언이 먼저(이름 길이도 같음)
    for line in ("나원딜 (카이사) 징크스 점멸 - 245초", "나원딜 (카이사):징크스 점멸 - 245초",
                 "12:34 나원딜(카이사) 징크스 점멸 - 245초", "나원딜 (카이사): 징크스 점멸 - 245초"):
        m = parse_chat_spell_timer(line, names)
        assert (m.champion, m.spell, m.remaining) == ("징크스", "SummonerFlash", 245.0), line
    m = parse_chat_spell_timer("Joueur (Ahri) Attendez Jinx Saut eclair - 245 sec.", ["Ahri", "Jinx"])
    assert (m.champion, m.remaining) == ("Jinx", 245.0)
    # 괄호 안이 챔피언이 아니면 보낸 사람으로 보지 않는다(본문을 잘라 먹지 않음)
    m = parse_chat_spell_timer("징크스 점멸 (245초)", names)
    assert (m.champion, m.spell, m.remaining) == ("징크스", "SummonerFlash", 245.0)


def test_chat_parser_hour_timestamp():
    """1시간 넘은 게임의 'h:mm:ss' 타임스탬프를 남은 시간으로 읽지 않는다."""
    m = parse_chat_spell_timer("1:02:03 Jinx Flash", ["Jinx"])
    assert (m.champion, m.spell, m.remaining) == ("Jinx", "SummonerFlash", None)
    m = parse_chat_spell_timer("1:02:03 Nelo (Ambessa) Morgana a utilise Saut eclair", ["Ambessa", "Morgana"])
    assert (m.champion, m.remaining) == ("Morgana", None)
    m = parse_chat_spell_timer("[1:02:03] Jinx Flash 4:05", ["Jinx"])
    assert m.remaining == 245

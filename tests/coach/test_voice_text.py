"""받아쓰기 보정(coach.io.voice_text): 줄임말·"노+주문" 말투 → 주문 명령, 받기 문장, whisper 힌트."""
import json
from pathlib import Path

import pytest

from coach.io.voice_text import (ack_text, hint_prompt, interpret_utterance, load_aliases,
                                 normalize_utterance)
from coach.live.spells import parse_spell_command

REPO = Path(__file__).resolve().parents[2]
NAMES = ["케이틀린", "다리우스", "카이사", "노틸러스", "미스 포츈", "리 신", "징크스"]


def _cmd(text, names=NAMES):
    norm = normalize_utterance(text, names)
    c = parse_spell_command(norm, names)
    assert c is not None, f"{text!r} → {norm!r} 가 주문 명령으로 안 읽힘"
    return c.champion or c.position, c.spell, c.action


def test_normalize_no_flash():
    names = ["케이틀린", "다리우스"]
    assert _cmd("케틀 노플", names) == ("케이틀린", "SummonerFlash", "used")
    assert _cmd("다리 노텔", names) == ("다리우스", "SummonerTeleport", "used")
    assert _cmd("카사 노점", ["카이사", "다리우스"]) == ("카이사", "SummonerDot", "used")


def test_normalize_other_no_spells_and_ready():
    assert _cmd("케틀 노힐") == ("케이틀린", "SummonerHeal", "used")
    assert _cmd("케틀 노베") == ("케이틀린", "SummonerBarrier", "used")
    assert _cmd("케틀 노정") == ("케이틀린", "SummonerBoost", "used")
    assert _cmd("케틀 노탈") == ("케이틀린", "SummonerExhaust", "used")
    assert _cmd("케틀 노유") == ("케이틀린", "SummonerHaste", "used")
    assert _cmd("케틀 플 있음") == ("케이틀린", "SummonerFlash", "ready")
    assert _cmd("케틀 플 돌아옴") == ("케이틀린", "SummonerFlash", "ready")
    assert _cmd("케틀 플 언제") == ("케이틀린", "SummonerFlash", "query")


def test_normalize_keeps_existing_commands_and_noise():
    assert _cmd("적 원딜 노플") == ("BOTTOM", "SummonerFlash", "used")
    assert _cmd("어 그 케틀 노플.") == ("케이틀린", "SummonerFlash", "used")       # 군말·마침표
    assert _cmd("케틀이 노플이야") == ("케이틀린", "SummonerFlash", "used")        # 조사·어미
    assert _cmd("노틸 노플") == ("노틸러스", "SummonerFlash", "used")             # '노틸' 은 주문 아님
    assert _cmd("미포 노플") == ("미스 포츈", "SummonerFlash", "used")            # 띄어쓴 이름
    assert _cmd("리신 노점") == ("리 신", "SummonerDot", "used")                  # 붙여 쓴 이름
    assert normalize_utterance("/ask 케틀 노플", NAMES) == "/ask 케틀 노플"        # 슬래시 명령은 그대로
    assert normalize_utterance("", NAMES) == ""


def test_normalize_stt_mishearings():
    """stt_bench 에서 실제로 나온 받아쓰기 변형(2026-12-14, say -v Yuna)."""
    assert _cmd("다리 노테", ["다리우스"]) == ("다리우스", "SummonerTeleport", "used")
    assert _cmd("다리 노태", ["다리우스"]) == ("다리우스", "SummonerTeleport", "used")
    assert _cmd("다리노테", ["다리우스"]) == ("다리우스", "SummonerTeleport", "used")
    assert _cmd("케틀플 언제?") == ("케이틀린", "SummonerFlash", "query")        # 이름+주문 붙여 씀
    assert _cmd("케틀 풀 언제") == ("케이틀린", "SummonerFlash", "query")         # 플 → 풀
    assert _cmd("케이틀 노플.") == ("케이틀린", "SummonerFlash", "used")
    # 노틸러스 줄임말 '노틸' 은 힌트에 넣지 않는다(노텔을 노틸로 받아쓰게 만든다)
    assert "노틸)" not in hint_prompt(["노틸러스", "다리우스"])


def test_ack_text():
    assert ack_text("케틀 노플") == "오케이, 케틀 노플"
    assert ack_text("  케틀 노플. ") == "오케이, 케틀 노플"


def test_ambiguous_and_fuzzy_names():
    it = interpret_utterance("카사 노플", ["카이사", "카사딘", "다리우스"])
    assert it.ambiguous and set(it.ambiguous[0][1]) == {"카이사", "카사딘"}
    it = interpret_utterance("카사 노플", ["카사딘", "다리우스"])            # 카이사가 없으면 카사딘 하나
    assert not it.ambiguous and parse_spell_command(it.text, ["카사딘"]).champion == "카사딘"
    it = interpret_utterance("케이트린 노플", NAMES)                          # 받아쓰기 오타 → 추정(확인 필요)
    assert it.guesses == (("케이트린", "케이틀린"),)
    assert parse_spell_command(it.text, NAMES).champion == "케이틀린"
    exact = interpret_utterance("케이틀린 노플", NAMES)
    assert not exact.guesses and not exact.ambiguous


# ─────────── 받아쓰기 보정: 그 판 어휘에 자모 유사도로 맞추기(두 번째 실게임 시험 2026-12-14) ───────────
# 그 판(실게임 로그 coach-20261214-213352): 적에 이렐리아·카서스·브랜드. 나머지는 채움.
KARTHUS_GAME = ["가렌", "리 신", "아리", "카이사", "노틸러스", "이렐리아", "카서스", "브랜드", "케이틀린", "쓰레쉬"]


def test_jamo_similarity_is_normalized_weighted_edit_distance():
    from coach.io.voice_text import jamo_similarity
    assert jamo_similarity("케이틀린", "케이틀린") == 1.0
    assert jamo_similarity("케이트린", "케이틀린") == pytest.approx(0.9)          # ㄹ 하나 빠짐(10자모 중 1)
    assert 0.6 <= jamo_similarity("가오스", "카서스") < 0.85                    # ㄱ↔ㅋ·ㅗ↔ㅓ 는 비슷한 소리(반값)
    assert 0.6 <= jamo_similarity("설진", "탈진") < 0.85
    assert jamo_similarity("라인", "라이즈") < 0.85
    assert jamo_similarity("", "카서스") == 0.0


def test_real_mishearing_karthus_exhaust_is_medium_confidence():
    """'카서스 탈진 없어' 가 처음엔 '가오스 설진 없어' 로 받아써졌다 → 카서스 탈진(되물을 만한 중간 확신)."""
    from coach.io.voice_text import FUZZY_HIGH
    it = interpret_utterance("가오스 설진 없어.", KARTHUS_GAME)
    sc = parse_spell_command(it.text, KARTHUS_GAME)
    assert sc is not None and (sc.champion, sc.spell, sc.action) == ("카서스", "SummonerExhaust", "used")
    assert dict(it.guesses) == {"가오스": "카서스", "설진": "탈진"}
    assert it.confidence < FUZZY_HIGH                                         # 둘 다 고쳤다 → 확인 필요
    exact = interpret_utterance("카서스 탈진 없어.", KARTHUS_GAME)
    assert not exact.guesses and exact.confidence == 1.0


def test_close_typo_is_high_confidence():
    from coach.io.voice_text import FUZZY_HIGH
    it = interpret_utterance("케이트린 노플", NAMES)
    assert it.guesses == (("케이트린", "케이틀린"),) and it.confidence >= FUZZY_HIGH
    it = interpret_utterance("케틀 노텐", NAMES)                                 # 주문 말 오타(ㄹ↔ㄴ)
    assert parse_spell_command(it.text, NAMES).spell == "SummonerTeleport" and it.confidence >= FUZZY_HIGH


def test_correction_only_fills_a_missing_slot():
    """대상·주문이 이미 다 있으면 고치지 않는다 — '자꾸 미드 노텔' 의 '자꾸' 를 그 판 '자크' 로 바꾸면 미드가 아니라 자크가 된다."""
    names = ["자크", "아리", "브랜드", "카서스", "이렐리아"]
    it = interpret_utterance("자꾸 미드 노텔.", names)
    sc = parse_spell_command(it.text, names)
    assert (sc.champion, sc.position, sc.spell, sc.team) == (None, "MIDDLE", "SummonerTeleport", "enemy")
    assert not it.guesses
    # 명령이 되지 않는 말은 고치지 않는다(일반 대화는 그대로 LLM 으로)
    for text in ("아니 대답 좀 해봐.", "안녕.", "라인 밀어", "여보세요?"):
        it = interpret_utterance(text, KARTHUS_GAME)
        assert not it.guesses and parse_spell_command(it.text, KARTHUS_GAME) is None, text
    # 이 판에 없는 진짜 챔피언 이름은 다른 챔피언으로 바꾸지 않는다("벡스는 이 판에 없어요" 로 가야 한다)
    it = interpret_utterance("벡스 노플", KARTHUS_GAME)
    assert not it.guesses and parse_spell_command(it.text, KARTHUS_GAME) is None


def test_hint_prompt_has_game_names_and_slang():
    p = hint_prompt(["케이틀린", "다리우스"])
    assert "케이틀린" in p and "케틀" in p and "다리우스" in p
    assert "노플" in p and "통찰" in p
    assert p.rstrip().endswith(".")
    assert hint_prompt([]) and "\n" not in p


def test_alias_targets_are_real_champions():
    """별칭표의 값은 한국어 클라이언트 표시명과 글자까지 같아야 한다(스냅샷 대조)."""
    snap_dir = REPO / "coach" / "data" / "snapshot"
    latest = json.loads((snap_dir / "latest.json").read_text(encoding="utf-8"))
    ver = latest.get("version") if isinstance(latest, dict) else latest
    snap = json.loads((snap_dir / f"{ver}.json").read_text(encoding="utf-8"))
    real = {c["name_ko"] for c in snap["champions"].values()}
    al = load_aliases()
    bad = {k: v for k, v in al["champions"].items() if v not in real}
    assert not bad, f"스냅샷에 없는 챔피언 이름: {bad}"
    from coach.live.spells import SPELL_KEYS
    assert set(al["no_spell"].values()) <= set(SPELL_KEYS)


@pytest.mark.parametrize("text", ["어어 음", "음"])
def test_filler_only_is_left_alone(text):
    # 군말만 있으면 지우지 않는다 — 빈 문장(무시)과 구별해 명령 라우터가 되묻게 한다
    assert normalize_utterance(text, NAMES) == text


# 리뷰(Fix C 1차, 실제 로스터로 측정): 주문·포지션 말 하나에 흔한 2음절 말이 0.6 이상 비슷하기만 해도 채워졌다.
OTHER_GAME = ["누누와 윌럼프", "바드", "소나", "가렌", "아리", "카이사", "다리우스", "녹턴", "징크스", "럭스"]


@pytest.mark.parametrize("text,names", [
    ("정말 점멸 아깝다.", KARTHUS_GAME), ("원딜 정말 못한다.", KARTHUS_GAME), ("우린 점멸 다 있어.", KARTHUS_GAME),
    ("이제 플 있어.", KARTHUS_GAME), ("점멸 쓸까?", KARTHUS_GAME), ("힐 지금 쓸까?", KARTHUS_GAME),
    ("탑 가야 돼?", KARTHUS_GAME), ("정말 플 없어?", KARTHUS_GAME), ("지금 점멸 써도 돼?", KARTHUS_GAME),
    ("텔 타도 돼?", KARTHUS_GAME), ("점멸 없이 싸워도 돼?", KARTHUS_GAME),
    ("누구 점멸 있어?", OTHER_GAME), ("다들 점멸 있어?", OTHER_GAME), ("점멸 썼나?", OTHER_GAME),
])
def test_ordinary_words_are_not_corrected(text, names):
    it = interpret_utterance(text, names)
    assert not it.guesses, (text, it)


def test_two_syllable_floor_and_leftover_rule_keep_real_cases():
    """2음절 말은 0.75 이상만(설진→탈진 0.75 유지), 3음절은 0.6(가오스→카서스 0.667 유지), 고친 문장에 모르는 말이
    남으면 받지 않는다."""
    it = interpret_utterance("가오스 설진 없어.", KARTHUS_GAME)
    assert dict(it.guesses) == {"가오스": "카서스", "설진": "탈진"}
    assert not interpret_utterance("가오스 설진 없어 아깝다.", KARTHUS_GAME).guesses     # '아깝다' 가 남는다
    assert dict(interpret_utterance("카서스 설진 없어.", KARTHUS_GAME).guesses) == {"설진": "탈진"}

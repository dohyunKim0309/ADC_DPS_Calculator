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

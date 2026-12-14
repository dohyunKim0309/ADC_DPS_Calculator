"""주문 클릭 규칙(스펙 §6.3) — phase 3상태, 클릭 기록·취소·재사용 추론, 음성 조회 범위 답, 허브 spell_click.

쿨 기준값(timings.yaml): 점멸 300초, 우주적 통찰력 가속 18 → 300×100/118 = 254.24초.
"""
import json
from pathlib import Path

import pytest

from coach.agent.tools import CoachHub
from coach.live.spells import SummonerSpellTracker
from coach.live.state import parse_allgamedata

FIX = Path(__file__).parent / "fixtures" / "live"
FLASH = "SummonerFlash"
CD_YES = 254.237   # 통찰 있음
CD_NO = 300.0      # 통찰 없음


def _state(name="allgamedata_mid_1400.json", **game_data):
    """픽스처 → GameState. game_data 로 gameData 일부(gameTime 등)를 덮어쓴다."""
    raw = json.loads((FIX / name).read_text(encoding="utf-8"))
    if game_data:
        raw["gameData"] = {**raw["gameData"], **game_data}
    return parse_allgamedata(raw)


@pytest.fixture
def game():
    """(상태, 추적기, 다리우스 id, 징크스 id). 다리우스 = 영감 트리 있음(통찰 모름)·장화 없음, 징크스 = 영감 없음."""
    st = _state()
    tr = SummonerSpellTracker()
    tr.update_state(st)
    darius = st.by_position("enemy", "TOP").riot_id
    jinx = st.by_position("enemy", "BOTTOM").riot_id
    assert tr.cosmic(darius) == "unknown" and tr.cosmic(jinx) == "assumed_no"
    assert tr.item_haste(darius) == 0.0
    return st, tr, darius, jinx


def test_phase_ready_cooldown_maybe(game):
    """통찰 모르는 적: 통찰 있다면 쿨까지 cooldown, 그 뒤 통찰 없다면 쿨까지 maybe, 그 뒤 ready."""
    _st, tr, darius, _jinx = game
    assert tr.phase(darius, FLASH, 50.0) == ("ready", 0.0, 0.0)          # 기록 없음
    tr.mark_used(darius, FLASH, 100.0)
    ph, rem, tot = tr.phase(darius, FLASH, 200.0)
    assert ph == "cooldown"
    assert rem == pytest.approx(254.2 - 100, abs=0.5) and tot == pytest.approx(254.2, abs=0.5)
    ph, rem, tot = tr.phase(darius, FLASH, 360.0)
    assert ph == "maybe"
    # 브리프의 "400-260" 은 오기로 보고 400-360(통찰 없다면 남은 초)으로 검사한다.
    assert rem == pytest.approx(400 - 360, abs=0.5) and tot == pytest.approx(300 - 254.2, abs=0.5)
    assert tr.phase(darius, FLASH, 401.0) == ("ready", 0.0, 0.0)


def test_phase_known_cosmic_has_no_maybe(game):
    """통찰 여부를 알면(영감 트리 없음) 범위가 없다: 쿨 끝까지 cooldown, total = 그 쿨."""
    _st, tr, _darius, jinx = game
    tr.mark_used(jinx, FLASH, 100.0)
    ph, rem, tot = tr.phase(jinx, FLASH, 360.0)
    assert ph == "cooldown" and rem == pytest.approx(40.0, abs=0.01) and tot == pytest.approx(CD_NO)
    assert tr.phase(jinx, FLASH, 400.5)[0] == "ready"


def test_phase_chat_confirmed_is_exact(game):
    """채팅으로 복귀 시각이 확정되면 범위 없이 cooldown(total = 확정 쿨)."""
    _st, tr, darius, _jinx = game
    tr.set_remaining(darius, FLASH, 200.0, 120.0)            # 사용 시각 모름 → 현재 추정 쿨로 역산
    ph, rem, tot = tr.phase(darius, FLASH, 200.0)
    assert ph == "cooldown" and rem == pytest.approx(120.0)
    assert tot == pytest.approx(CD_NO, abs=0.01)             # cosmic_default_guess = assumed_no


def test_click_cancels_during_cooldown(game):
    """숫자 카운트다운 중 클릭 = 잘못 누름 → 취소, 상태 ready."""
    _st, tr, darius, _jinx = game
    assert tr.click(darius, FLASH, 100.0) == "used"
    assert tr.phase(darius, FLASH, 100.5)[0] == "cooldown"
    assert tr.click(darius, FLASH, 100.5) == "cancelled"
    assert tr.phase(darius, FLASH, 100.5) == ("ready", 0.0, 0.0)
    assert not tr.status(darius, FLASH, 100.5).tracked


def test_click_in_maybe_infers_cosmic(game):
    """? 구간 클릭 = 다시 썼다: 직전 사용이 돌아와 있었다고 보고 통찰을 추론한 뒤 새 사용을 기록."""
    _st, tr, darius, _jinx = game
    tr.mark_used(darius, FLASH, 100.0)
    assert tr.phase(darius, FLASH, 356.0)[0] == "maybe"
    assert tr.click(darius, FLASH, 356.0) == "reused"
    assert tr.cosmic(darius) == "assumed_yes"                 # 관측 쿨 256 ≈ 254.2
    assert tr.status(darius, FLASH, 356.0).used_at == 356.0
    ph, rem, tot = tr.phase(darius, FLASH, 356.0)
    assert ph == "cooldown" and rem == pytest.approx(CD_YES, abs=0.01) and tot == pytest.approx(CD_YES, abs=0.01)


def test_click_cancel_after_reuse_restores_previous(game):
    """재사용 클릭을 바로 취소하면 그 클릭이 만든 추론까지 되돌린다(직전 기록·통찰 상태 복원)."""
    _st, tr, darius, _jinx = game
    tr.mark_used(darius, FLASH, 100.0)
    assert tr.click(darius, FLASH, 356.0) == "reused"
    assert tr.click(darius, FLASH, 357.0) == "cancelled"
    assert tr.cosmic(darius) == "unknown"
    assert tr.status(darius, FLASH, 357.0).used_at == 100.0
    assert tr.phase(darius, FLASH, 357.0)[0] == "maybe"


def test_record_use_ready_and_maybe(game):
    """record_use: 준비/쿨 중이면 used(기존 mark_used 동작), ? 구간이면 reused."""
    _st, tr, darius, jinx = game
    assert tr.record_use(jinx, FLASH, 100.0) == "used"
    assert tr.status(jinx, FLASH, 100.0).used_at == 100.0
    tr.mark_used(darius, FLASH, 100.0)
    assert tr.record_use(darius, FLASH, 395.0, source="user") == "reused"
    assert tr.cosmic(darius) == "assumed_no"                  # 관측 쿨 295 ≈ 300
    assert tr.status(darius, FLASH, 395.0).used_at == 395.0


def test_voice_used_in_maybe_reuses(game):
    """음성 '적 탑 플' 이 ? 구간에 오면 클릭과 똑같이 재사용으로 처리(통찰 추론)."""
    st, tr, darius, _jinx = game
    r = tr.handle_command("적 탑 플", st, now=100.0)
    assert r.ok and r.action == "used"
    r = tr.handle_command("적 탑 플", st, now=356.0)
    assert r.ok and r.action == "used" and "통찰" in r.message
    assert tr.cosmic(darius) == "assumed_yes"
    assert tr.status(darius, FLASH, 356.0).used_at == 356.0


def test_voice_query_uses_range(game):
    """조회 답은 phase 기준: 통찰 모르면 '(통찰이 없으면 n초 더)', ? 구간이면 '이미 돌아왔을 수 있음'."""
    st, tr, _darius, _jinx = game
    tr.handle_command("적 탑 플", st, now=100.0)
    q = tr.handle_command("탑 플 언제", st, now=200.0)
    assert q.ok and q.action == "query"
    assert "2분 34초 남음" in q.message and "(통찰이 없으면 46초 더)" in q.message
    q = tr.handle_command("탑 플 언제", st, now=360.0)
    assert "이미 돌아왔을 수 있음, 늦어도 40초" in q.message
    q = tr.handle_command("탑 플 언제", st, now=401.0)
    assert "있는 것으로 봅니다" in q.message
    # 영감 트리 없는 적(징크스): 통찰 없음 확정 → 괄호 없음
    tr.handle_command("적 원딜 플", st, now=100.0)
    q = tr.handle_command("원딜 플 언제", st, now=200.0)
    assert "3분 20초 남음" in q.message and "통찰이 없으면" not in q.message


# ───────────────────────── 허브 ─────────────────────────
def _hub(st, tr):
    """주문 추적기만 꽂은 허브."""
    hub = CoachHub(spells=tr)
    hub.set_state(st)
    return hub


def test_hub_spell_click_used_cancelled_and_undo(game):
    """허브 spell_click: 기록 → 재클릭 취소. 기록은 기존 /undo 경로(_mark_log)로도 취소된다."""
    st, tr, darius, _jinx = game
    hub = _hub(st, tr)
    assert hub.spell_click(darius, FLASH) == {"status": "used", "label": "다리우스 노플"}
    assert tr.phase(darius, FLASH, st.game_time)[0] == "cooldown"
    assert hub.spell_click(darius, FLASH) == {"status": "cancelled", "label": "다리우스 플 취소"}
    assert tr.phase(darius, FLASH, st.game_time)[0] == "ready"
    assert hub.mark_spell("", "", undo=True)["status"] == "nothing_to_undo"   # 취소가 로그에서도 빠짐
    hub.spell_click(darius, "SummonerTeleport")
    assert hub.mark_spell("", "", undo=True)["status"] == "undone"


def test_hub_spell_click_reused(game):
    """게임 시간이 흘러 ? 구간에서 누르면 reused."""
    _st, tr, darius, _jinx = game
    hub = _hub(_state(gameTime=100.0), tr)
    assert hub.spell_click(darius, FLASH)["status"] == "used"
    hub.set_state(_state(gameTime=356.0))
    assert hub.spell_click(darius, FLASH) == {"status": "reused", "label": "다리우스 노플"}
    assert tr.cosmic(darius) == "assumed_yes"


def test_hub_spell_click_unavailable(game):
    """추적기·상태 없음, 모르는 플레이어, 갖고 있지 않은 주문 → unavailable(예외 없음)."""
    st, tr, darius, _jinx = game
    assert CoachHub().spell_click(darius, FLASH) == {"status": "unavailable", "label": ""}
    assert CoachHub(spells=tr).spell_click(darius, FLASH)["status"] == "unavailable"
    hub = _hub(st, tr)
    assert hub.spell_click("없는사람#XX", FLASH)["status"] == "unavailable"
    assert hub.spell_click(darius, "SummonerHeal")["status"] == "unavailable"       # 다리우스는 회복 없음
    assert hub.spell_click(darius, "")["status"] == "unavailable"
    assert not tr.status(darius, "SummonerHeal", st.game_time).tracked


# ───────────────────────── Task 1b: 입력 경로 일관성 ─────────────────────────
def test_hub_undo_after_reuse_restores_previous(game):
    """? 구간 재사용(record_use) 뒤 허브 취소(음성 '취소'·/undo·LLM undo 공용 경로) → 직전 기록·통찰 복원."""
    st, tr, darius, _jinx = game
    hub = _hub(st, tr)
    tr.mark_used(darius, FLASH, 100.0)
    assert tr.record_use(darius, FLASH, 356.0) == "reused" and tr.cosmic(darius) == "assumed_yes"
    assert hub.mark_spell("다리우스", "플", undo=True)["status"] == "undone"
    assert tr.cosmic(darius) == "unknown"
    assert tr.status(darius, FLASH, 357.0).used_at == 100.0
    assert tr.phase(darius, FLASH, 357.0)[0] == "maybe"


def test_slash_undo_after_reuse_click_restores_previous(game):
    """클릭 재사용 → /undo(대상 없이 마지막 기록 취소) 도 클릭 취소와 똑같이 복원."""
    _st, tr, darius, _jinx = game
    hub = _hub(_state(gameTime=100.0), tr)
    assert hub.spell_click(darius, FLASH)["status"] == "used"
    hub.set_state(_state(gameTime=356.0))
    assert hub.spell_click(darius, FLASH)["status"] == "reused"
    assert hub.mark_spell("", "", undo=True)["status"] == "undone"
    assert tr.cosmic(darius) == "unknown"
    assert tr.status(darius, FLASH, 356.0).used_at == 100.0


def test_undo_chain_after_reuse_then_new_record(game):
    """재사용 → 다른 새 기록 → 취소 2번: 새 기록 취소(재사용 기록 복원) → 재사용 취소(직전 기록·통찰 복원)."""
    _st, tr, darius, _jinx = game
    tr.mark_used(darius, FLASH, 100.0)
    tr.record_use(darius, FLASH, 356.0)
    tr.mark_used(darius, FLASH, 380.0)                     # 쿨 중 다시 기록(기존 동작: 직전은 history 로)
    assert tr.undo(darius, FLASH) and tr.status(darius, FLASH, 381.0).used_at == 356.0
    assert tr.cosmic(darius) == "assumed_yes"
    assert tr.undo(darius, FLASH) and tr.status(darius, FLASH, 381.0).used_at == 100.0
    assert tr.cosmic(darius) == "unknown"


def test_llm_mark_spell_reuses_in_maybe_window(game):
    """LLM 도구 mark_spell_used 도 record_use 로 기록 → ? 구간이면 재사용 추론."""
    _st, tr, darius, _jinx = game
    hub = _hub(_state(gameTime=100.0), tr)
    assert hub.mark_spell("적 탑", "플")["status"] == "marked"
    hub.set_state(_state(gameTime=356.0))
    r = hub.mark_spell("적 탑", "플")
    assert r["status"] == "marked" and r.get("reused") is True
    assert tr.cosmic(darius) == "assumed_yes"
    assert tr.status(darius, FLASH, 356.0).used_at == 356.0


def test_spell_click_tracker_error_is_unavailable(game, caplog):
    """추적기가 예외를 던져도 spell_click 은 unavailable 을 돌려주고 로그를 남긴다."""
    st, _tr, darius, _jinx = game

    class Broken(SummonerSpellTracker):
        def click(self, player, spell, now):
            raise RuntimeError("boom")

    hub = _hub(st, Broken())
    with caplog.at_level("WARNING", logger="coach.agent.tools"):
        assert hub.spell_click(darius, FLASH) == {"status": "unavailable", "label": ""}
    assert any("spell_click" in r.getMessage() for r in caplog.records)
    assert hub._mark_log == []

# -*- coding: utf-8 -*-
"""유나라 모델 수정 (사용자 판정 2026-12-15) — 항목별 회귀 테스트.

1. 크라켄 스택: 루난은 스택을 가속하지 않는다. 평타당 1스택. 적 수에 따른 추가 발동(champion.py 6-1)은 유지.
2. 후보 풀: 존야(`zhonya`) 추가, 1코어 제외. 조합식은 CDragon items.cdtb.bin 3157 과 같다.
3. 스킬 레벨: 코어·하프 레벨표가 하나의 합법 레벨업 순서(1~3레벨 Q·W·E, Q 선마 → W, R 6/11/16)를 따른다.
4. R(초월): 15초 동안 Q 가 무료로 켜진다(CDragon YunaraR Buff_Duration 15).
5. 강화 W(파멸의 궤적) 쿨 10초.
6. 기본 W(심판의 궤적) 적중은 **추가** AD 85%(CDragon YunaraW Calc_Damage_Initial mStatFormula 2).

라이브 동작 맞춤 4건 (사용자 승인 2026-12-15, 근거 CDragon 16.24 yunara.bin · DDragon 16.24.1 · LoL Wiki):
7. 심판의 궤적 잔류 = 1초(Linger_Duration 1.0), 0.25초마다 적중의 15% → 4틱, 합계 적중 × 0.6(DPS_Modifier).
8. 초월 진입·종료 때 남은 W 쿨 80% 감소(YunaraR RW_CDR 0.8).
9. 파멸의 궤적은 초월 중에만. 초월 뒤 스택으로 켠 Q 중의 W 는 심판의 궤적.
10. Q(5초)·초월(15초)은 정확한 시각에 꺼진다(다음 평타가 아니라 상태 이벤트로).

Run: .venv/bin/python -m pytest tests/test_yunara_model_fixes.py -q
"""
import pytest

from adc_sim.champion import Target, Yunara
from adc_sim.data.items_data import ITEM_CATALOG, ITEMS
from adc_sim.data.items_registry import create_item_from_key
from adc_sim.data.recipe_states import half_core_candidates
from adc_sim.simulations import yunara as Y


def _target():
    return Target(hp=3000, armor=100, magic_resist=50)


# ── 1. 크라켄 스택 ─────────────────────────────────────────────────────────────

def test_runaan_does_not_accelerate_kraken_stacks():
    """루난 + Q 활성 + 적 3명이어도 크라켄은 평타당 1스택 — 세 번째 평타에서만 발동한다."""
    y = Yunara(level=13, q_level=5, w_level=5, r_level=2)
    kraken = create_item_from_key("kraken")
    y.add_item(kraken)
    y.add_item(create_item_from_key("runaan"))
    y.set_target_count(3)
    y.q_active = True
    tgt = _target()
    procs = [kraken.on_hit(tgt, y)[0] for _ in range(3)]
    assert procs[0] == 0 and procs[1] == 0
    assert procs[2] > 0


def test_enemy_count_kraken_extra_procs_kept():
    """적 수에 따른 크라켄 추가 발동(Q 확산, champion.py 6-1)은 그대로 — 적3 은 크라켄 피해 × 2/3 를 더한다."""
    def one_hit(tc):
        y = Yunara(level=13, q_level=5, w_level=5, r_level=2)
        y.add_item(create_item_from_key("kraken"))
        y.set_target_count(tc)
        y.init_combat_state()
        y._ult_pending = False
        y.q_active = True
        y.q_start_time = 0.0
        return y.get_one_hit_damage(_target(), time=0.0)[2]      # p_onhit

    kraken_dmg = (120 + (13 - 8) / 10 * 40) * 1.0                 # 풀피 → 잃은 체력 증폭 0
    assert one_hit(3) - one_hit(1) == pytest.approx(kraken_dmg * 2 / 3)


# ── 2. 후보 풀: 존야 ───────────────────────────────────────────────────────────

def test_zhonya_in_pool_but_not_core1():
    assert "zhonya" in Y.CORE_POOL
    assert "zhonya" in Y.CORE1_EXCLUDED
    assert "zhonya" not in Y.CANDIDATES_BY_SLOT[1]
    for slot in range(2, 6):
        assert "zhonya" in Y.CANDIDATES_BY_SLOT[slot]
    for key in ("nashor", "shadowflame", "rabadon"):        # AP 3종은 원래 풀에 있다
        assert key in Y.CORE_POOL


def test_zhonya_recipe_matches_live_data():
    """CDragon items.cdtb.bin Items/3157: recipeItemLinks [1058, 2420] + 조합비 450 = 3250."""
    recipe = ITEMS["zhonya"]["recipe"]
    assert recipe == ("쓸데없이 큰 지팡이", "추적자의 팔목 보호대")
    assert sum(ITEM_CATALOG[name]["cost"] for name in recipe) + 450 == ITEMS["zhonya"]["cost"]
    assert half_core_candidates("zhonya")                  # 하프 구간이 채점된다


def test_zhonya_core_and_half_simulate():
    dps, gold = Y.simulate_yunara_core_path(["kraken", "zhonya"], 2)
    assert dps > 0 and gold > 0
    comps = Y._half_component_options("zhonya")[0]
    hdps, hgold = Y.simulate_yunara_half_tier(["kraken"], "zhonya", comps)
    assert hdps > 0 and hgold > 0


def test_pool_labels_complete():
    from tools import yunara_state_table as T
    for key in Y.CORE_POOL:
        assert key in Y.ITEM_SHORT, key
        assert key in T.ITEM_KO, key
    assert T.ITEM_KO["zhonya"] == "존야"


def test_report_copy_counts_pool():
    """리포트 문구의 풀 크기·1코어 제외 목록이 실제 풀과 같다."""
    from tools import yunara_state_table as T
    method = " ".join(T.COPY["method"])
    assert f"후보 풀은 {len(Y.CORE_POOL)}종" in method
    assert f"{len(Y.CANDIDATES_BY_SLOT[1])}종만" in method
    for key in Y.CORE1_EXCLUDED:
        assert T.ITEM_KO[key] in method, key


# ── 3. 스킬 레벨표 ─────────────────────────────────────────────────────────────

def _q_then_w_order():
    """1~3레벨 Q·W·E 하나씩, 이후 Q → W → E 순 마스터, R 6/11/16. 랭크 상한 = (레벨+1)//2."""
    ranks = {"Q": 0, "W": 0, "E": 0, "R": 0}
    table = {}
    for lvl in range(1, 19):
        if lvl in (6, 11, 16):
            ranks["R"] += 1
        elif lvl <= 3:
            ranks["QWE"[lvl - 1]] += 1
        else:
            for s in "QWE":
                if ranks[s] < 5 and ranks[s] + 1 <= (lvl + 1) // 2:
                    ranks[s] += 1
                    break
        assert sum(ranks.values()) == lvl
        table[lvl] = dict(ranks)
    return table


def test_core_levels_follow_one_legal_order():
    order = _q_then_w_order()
    expected = {9: (5, 2, 1), 11: (5, 3, 2), 13: (5, 5, 2), 15: (5, 5, 2), 17: (5, 5, 3)}
    for k, cfg in Y.CORE_YUNARA_LEVELS.items():
        r = order[cfg["level"]]
        got = (cfg["q_level"], cfg["w_level"], cfg["r_level"])
        assert got == (r["Q"], r["W"], r["R"]) == expected[cfg["level"]], (k, got)


def test_half_levels_follow_same_order():
    order = _q_then_w_order()
    expected = {8: (4, 2, 1), 10: (5, 3, 1), 12: (5, 4, 2), 14: (5, 5, 2), 16: (5, 5, 3)}
    for k, lvl in Y.HALF_TIER_LEVELS.items():
        cfg = Y.HALF_TIER_SKILL_LEVELS[k]
        r = order[lvl]
        got = (cfg["q_level"], cfg["w_level"], cfg["r_level"])
        assert got == (r["Q"], r["W"], r["R"]) == expected[lvl], (k, got)


def test_levels_match_coach_default_order():
    """코치의 표준 오더(라이브 스킬 레벨이 없을 때)와 같은 순서다."""
    from coach.reco.adapter import default_ability_levels
    rows = [(c["level"], c) for c in Y.CORE_YUNARA_LEVELS.values()]
    rows += [(Y.HALF_TIER_LEVELS[k], c) for k, c in Y.HALF_TIER_SKILL_LEVELS.items()]
    for lvl, cfg in rows:
        d = default_ability_levels("Yunara", lvl)
        assert (cfg["q_level"], cfg["w_level"], cfg["r_level"]) == (d["Q"], d["W"], d["R"]), lvl


def test_half_tier_sim_uses_half_skill_table(monkeypatch):
    seen = []

    class Spy(Yunara):
        def __init__(self, **kw):
            seen.append(kw)
            super().__init__(**kw)

    monkeypatch.setattr(Y, "Yunara", Spy)
    comps = Y._half_component_options("kraken")[0]
    Y.simulate_yunara_half_tier([], "kraken", comps)
    assert seen[-1] == {"level": 8, "q_level": 4, "w_level": 2, "r_level": 1}


# ── 4. R 초월 15초, Q 무료 ─────────────────────────────────────────────────────

def _fresh():
    y = Yunara(level=13, q_level=5, w_level=5, r_level=2)
    y.add_item(create_item_from_key("kraken"))
    y.init_combat_state()
    return y


def test_r_turns_q_on_for_15s_free():
    y = _fresh()
    mana0 = y.current_mana
    tgt = _target()
    y.get_one_hit_damage(tgt, time=0.0)        # 첫 평타 → 직후 R
    assert y.q_active
    assert y.current_mana == pytest.approx(mana0)   # Q 30 마나를 내지 않는다
    y.get_one_hit_damage(tgt, time=14.9)
    assert y.q_active                           # 옛 모델은 5초 뒤 꺼졌다
    y.get_one_hit_damage(tgt, time=15.1)
    assert not y.q_active


def test_r_activates_even_when_oom():
    y = _fresh()
    y.current_mana = 0.0
    y.get_one_hit_damage(_target(), time=0.0)
    assert y.q_active


def test_stack_q_after_r_still_5s_and_30_mana():
    y = _fresh()
    tgt = _target()
    y.get_one_hit_damage(tgt, time=0.0)        # R
    y.get_one_hit_damage(tgt, time=15.1)       # R 끝
    y.q_stacks = 8
    y.current_mana = 100.0
    y.get_one_hit_damage(tgt, time=20.0)       # 스택 활성
    assert y.q_active
    assert y.current_mana == pytest.approx(70.0)
    y.get_one_hit_damage(tgt, time=24.9)
    assert y.q_active
    y.get_one_hit_damage(tgt, time=25.1)
    assert not y.q_active


# ── 5·6. W ────────────────────────────────────────────────────────────────────

def _w_ready(q_active, w_level=5, r_active=None):
    """W 쿨이 찬 상태. r_active 를 안 주면 q_active 와 같게(초월이면 Q 도 켜져 있다)."""
    y = Yunara(level=13, q_level=5, w_level=w_level, r_level=2)
    y.add_item(create_item_from_key("ie"))
    y.init_combat_state()
    y.hit_count = 2
    y.q_active = q_active
    y.r_active = q_active if r_active is None else r_active
    y.cooldowns_remaining["w"] = 0.0
    return y


def test_arc_of_ruin_cooldown_10s():
    y = _w_ready(q_active=True)
    y.pop_due_skill_events(1.0, _target())
    assert y.cooldowns_remaining["w"] == pytest.approx(10.0)    # 스킬 가속 0


def test_arc_of_judgment_impact_uses_bonus_ad():
    y = _w_ready(q_active=False, w_level=3)
    events = y.pop_due_skill_events(1.0, _target())
    impact = next(e[2] for e in events if e[0] == "w")
    bonus_ad = y.total_ad - y.base_attack_ad
    assert bonus_ad > 0
    assert impact == pytest.approx(135.0 + 0.85 * bonus_ad + 0.50 * y.total_ap)


# ── 7. 심판의 궤적 잔류 피해 (사용자 승인 2026-12-15) ────────────────────────────

def test_arc_of_judgment_linger_is_1s_of_quarter_second_ticks():
    """잔류 = 1초(CDragon YunaraW Linger_Duration 1.0) 동안 0.25초마다 적중 피해의 15%
    (LoL Wiki) → 4틱, 합계 = 적중 × 0.6(bin DPS_Modifier). 이전 모델은 1초 간격 6틱(합계 적중 × 3.6)."""
    y = _w_ready(q_active=False, w_level=3)
    events = y.pop_due_skill_events(1.0, _target())
    impact = next(e[2] for e in events if e[0] == "w")
    ticks = sorted(y.pending_w_dot)
    assert [t - 1.0 for t, _ in ticks] == pytest.approx([0.25, 0.50, 0.75, 1.00])
    for _, dmg in ticks:
        assert dmg == pytest.approx(0.15 * impact)
    assert sum(d for _, d in ticks) == pytest.approx(0.6 * impact)


def test_arc_of_judgment_linger_ticks_fire_on_schedule():
    """예약된 틱이 0.25초마다 스킬 이벤트로 나오고 1초 뒤엔 남지 않는다."""
    y = _w_ready(q_active=False, w_level=3)
    y.pop_due_skill_events(1.0, _target())
    assert y.get_time_to_next_skill_event(1.0) == pytest.approx(0.25)
    fired = []
    for t in (1.25, 1.50, 1.75, 2.00):
        fired += [e for e in y.pop_due_skill_events(t, _target()) if e[0] == "w_dot"]
    assert len(fired) == 4
    assert y.pending_w_dot == []


# ── 8. 초월 진입·종료 때 남은 W 쿨 80% 감소 ─────────────────────────────────────

def test_r_entry_cuts_remaining_w_cooldown_80pct():
    """CDragon YunaraR RW_CDR 0.8 · LoL Wiki "remaining cooldown reduced by 80% upon both entering and exiting"."""
    y = _fresh()
    y.cooldowns_remaining["w"] = 5.0
    y.get_one_hit_damage(_target(), time=0.0)          # 첫 평타 → 초월
    assert y.cooldowns_remaining["w"] == pytest.approx(1.0)


def test_r_exit_cuts_remaining_w_cooldown_80pct_once():
    y = _fresh()
    tgt = _target()
    y.get_one_hit_damage(tgt, time=0.0)                # 초월 시작(남은 쿨 0 → 그대로 0)
    y.cooldowns_remaining["w"] = 20.0
    y.advance_combat_time(15.1, 15.1, tgt)             # 초월 15초 경과
    y.get_one_hit_damage(tgt, time=15.1)
    assert not y.r_active
    assert y.cooldowns_remaining["w"] == pytest.approx((20.0 - 15.1) * 0.2)
    y.get_one_hit_damage(tgt, time=15.5)               # 종료 감소는 한 번만
    assert y.cooldowns_remaining["w"] == pytest.approx((20.0 - 15.1) * 0.2)


# ── 9. 파멸의 궤적은 초월 중에만 ───────────────────────────────────────────────

def test_stack_q_after_r_fires_arc_of_judgment():
    """초월이 끝난 뒤 스택으로 켠 Q(q_active, r_active 아님) 중의 W 는 심판의 궤적이다
    (LoL Wiki: 파멸의 궤적은 "the upgraded version of Arc of Judgment during Transcendent State")."""
    y = _w_ready(q_active=True, r_active=False, w_level=3)
    events = y.pop_due_skill_events(1.0, _target())
    impact = next(e[2] for e in events if e[0] == "w")
    bonus_ad = y.total_ad - y.base_attack_ad
    assert impact == pytest.approx(135.0 + 0.85 * bonus_ad + 0.50 * y.total_ap)   # 심판 적중
    assert len(y.pending_w_dot) == 4                                             # 잔류 틱
    assert y.cast_delay_pending == pytest.approx(y.w_cast_time())
    assert y.w_cast_time() == pytest.approx(max(0.225, 0.45 / (1 + y.get_total_bonus_as_percent())))


def test_arc_of_ruin_during_r():
    y = _w_ready(q_active=True, r_active=True)
    events = y.pop_due_skill_events(1.0, _target())
    ruin = next(e[2] for e in events if e[0] == "w")
    bonus_ad = y.total_ad - y.base_attack_ad
    assert ruin == pytest.approx(320.0 + 1.2 * bonus_ad + 0.75 * y.total_ap)      # r_level 2
    assert y.pending_w_dot == []
    assert y.w_cast_time() == pytest.approx(max(0.45, 0.6 / (1 + y.get_total_bonus_as_percent())))


# ── 10. Q·초월은 정확한 시각에 꺼진다 ──────────────────────────────────────────

class _LoggedYunara(Yunara):
    """상태 전이와 W 시전을 기록한다(엔진이 부르는 그대로)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.log = []

    def activate_r(self, time):
        self.log.append(("R+", time))
        super().activate_r(time)

    def _end_r(self, time):
        self.log.append(("R-", time))
        super()._end_r(time)

    def activate_q(self, time):
        was = self.q_active
        super().activate_q(time)
        if self.q_active and not was:
            self.log.append(("Q+", time))

    def deactivate_q(self):
        if self.q_active:
            self.log.append(("Q-", self._combat_time))
        super().deactivate_q()

    def pop_due_skill_events(self, current_time, target):
        events = super().pop_due_skill_events(current_time, target)
        for name, _p, magic, _hit in events:
            if name == "w":
                self.log.append(("W", current_time, self.r_active, magic))
        return events


def _long_fight():
    """초월 뒤 스택 Q 가 여러 번 도는 긴 교전(체력 바 1개, 높은 체력)."""
    from adc_sim.engine import run_simulation
    y = _LoggedYunara(level=9, q_level=5, w_level=2, r_level=1)
    y.add_item(create_item_from_key("kraken"))
    run_simulation(y, Target(hp=40000, armor=150, magic_resist=60), verbose=False, respawn_to_full_kills=1)
    return y.log


def test_r_and_q_end_exactly_on_time():
    log = _long_fight()
    r_on = [t for tag, t, *_ in log if tag == "R+"]
    r_off = [t for tag, t, *_ in log if tag == "R-"]
    assert r_on == [0.0]
    assert r_off == pytest.approx([15.0])                  # 이전: 15초 뒤 첫 평타 시각
    q_on = [t for tag, t, *_ in log if tag == "Q+"]
    q_off = [t for tag, t, *_ in log if tag == "Q-"]
    assert q_off[0] == pytest.approx(15.0)                 # 초월이 켠 Q 는 초월과 함께 꺼진다
    assert len(q_on) >= 2
    for on, off in zip(q_on, q_off[1:]):
        assert off - on == pytest.approx(5.0)              # 스택 Q 는 정확히 5초(이전 5.0~5.5초)


def test_state_event_time_points_at_expiry():
    y = _fresh()
    assert y.get_time_to_next_state_event(0.0) == float("inf")
    y.get_one_hit_damage(_target(), time=0.0)              # 초월 시작
    assert y.get_time_to_next_state_event(10.0) == pytest.approx(5.0)
    y.advance_combat_time(5.0, 15.0, _target())            # 15초 도달 → 이 시각에 꺼진다
    assert not y.r_active and not y.q_active
    assert y.get_time_to_next_state_event(15.0) == float("inf")


def test_first_w_after_r_uses_exit_cooldown_cut():
    """초월 종료(15.0초)에 남은 W 쿨 × 0.2 → 그 W 는 심판의 궤적."""
    log = _long_fight()
    ws = [(t, ruin) for tag, t, *rest in log if tag == "W" for ruin in [rest[0]]]
    ruin_times = [t for t, ruin in ws if ruin]
    after = [t for t, ruin in ws if t > 15.0]
    assert all(t < 15.0 for t in ruin_times)
    expected = 15.0 + 0.2 * (ruin_times[-1] + 10.0 - 15.0)  # 쿨 10초, 스킬 가속 0
    assert after[0] == pytest.approx(expected)
    assert not dict(ws)[after[0]]

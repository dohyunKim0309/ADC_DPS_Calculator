# -*- coding: utf-8 -*-
"""진(Jhin) 메커니즘 검증 — 수치(CDragon bin 16.24 · LoL Wiki)와 패시브 AD·탄창·재장전·Q/W 시전 위치.

출처·규칙: docs/superpowers/specs/2026-12-15-jhin-and-stats-fallback-design.md §1~2,
조사 원본 docs/superpowers/specs/2026-12-15-jhin-research.md(부록 = bin 원문).
타깃은 방어력 0, 룬 없음이 기본이다.
"""
import pytest

from adc_sim.champion import Jhin, Target
from adc_sim.data.items_registry import create_item_from_key
from adc_sim.engine import run_simulation
from adc_sim.runes import CoupDeGrace, LethalTempo


def _jhin(items=(), **kw):
    champ = Jhin(**kw)
    for key in items:
        champ.add_item(create_item_from_key(key))
    return champ


def _target(hp=100000):
    return Target(hp=hp, armor=0, magic_resist=0)


def _run(champ, hp=100000, kills=1):
    """엔진을 돌리고 history 를 돌려준다(K=1, 큰 체력바 → 처치가 끼어들지 않는다)."""
    history, _, _ = run_simulation(champ, _target(hp), verbose=False, respawn_to_full_kills=kills)
    return history


# ── 수치 ────────────────────────────────────────────────────────────────────
def test_base_stats():
    """bin CharacterRecord · Wiki: AD 61(+4.4), 공속 0.625 + 레벨 성장 3%(표준 곡선), 사거리 550."""
    j1 = Jhin(level=1)
    assert j1.current_attack_speed == pytest.approx(0.625)
    assert Jhin(level=18).current_attack_speed == pytest.approx(0.944)
    assert (j1.base_ad, j1.ad_growth, j1.range) == (61, 4.4, 550)
    assert (j1.base_hp, j1.hp_growth) == (655, 107)
    assert (j1.base_armor, j1.armor_growth) == (24, 4.7)
    assert (j1.base_mr, j1.mr_growth) == (33, 1.1)
    assert (j1.base_mana, j1.mana_growth, j1.base_mp5, j1.mp5_growth) == (300.0, 50.0, 6.0, 0.8)
    # 스킬·탄창 상수
    assert Jhin.Q_BASE == [44.0, 69.0, 94.0, 119.0, 144.0]
    assert Jhin.Q_AD_RATIO == [0.44, 0.515, 0.59, 0.665, 0.74]
    assert Jhin.Q_CD == [7.0, 6.5, 6.0, 5.5, 5.0]
    assert Jhin.Q_MANA == [40.0, 45.0, 50.0, 55.0, 60.0]
    assert Jhin.W_BASE == [70.0, 105.0, 140.0, 175.0, 210.0]
    assert Jhin.W_AD_RATIO == 0.5 and Jhin.W_CD == 12.0
    assert Jhin.W_MANA == [50.0, 55.0, 60.0, 65.0, 70.0]
    assert (Jhin.W_CAST, Jhin.W_RECOVERY) == (0.75, 0.25)
    assert (Jhin.RELOAD, Jhin.MAX_AMMO) == (2.5, 4)
    assert (Jhin.CRIT_DMG_FACTOR, Jhin.WINDUP_FRACTION) == (0.75, 0.15625)


def test_level_ad_pct_table():
    assert Jhin.LEVEL_AD_PCT == (0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.10, 0.11, 0.12,
                                 0.14, 0.16, 0.20, 0.24, 0.28, 0.32, 0.36, 0.40, 0.44)


# ── 패시브 AD ───────────────────────────────────────────────────────────────
def test_passive_ad_no_items():
    """[H-JHIN-AS-GROWTH] 레벨 성장 공속은 AD 변환에 안 들어간다 → 18레벨 무템 195.6(216.3 이면 기각)."""
    assert Jhin(level=1).total_ad == pytest.approx(61 * 1.04, abs=0.01)
    assert Jhin(level=18).total_ad == pytest.approx(195.55, abs=0.05)


def test_item_as_converts_to_ad_not_speed():
    """유령 무희(공속 65%·치확 25%): 공속은 그대로, AD 배율만 +0.35×0.25 +0.30×0.65."""
    j = _jhin(["pd"], level=18)
    assert j.current_attack_speed == pytest.approx(0.944)
    assert j.total_ad == pytest.approx(135.80 * (1 + 0.44 + 0.35 * 0.25 + 0.30 * 0.65), abs=0.05)


def test_rune_and_shard_as_convert_to_ad():
    """치명적 속도 스택·파편 공속도 공격 횟수가 아니라 AD 로만 바뀐다."""
    j = Jhin(level=18)
    j.bonus_as_percent += 0.10                      # 파편·패키지 공속 경로
    lt = LethalTempo()
    lt.stacks = 6                                   # 6 × 4.8% = 28.8%
    j.set_rune(lt)
    assert j.current_attack_speed == pytest.approx(0.944)
    assert j.total_ad == pytest.approx(135.80 * (1 + 0.44 + 0.30 * (0.10 + 0.288)), abs=0.05)


def test_lt_onhit_reads_same_bonus_as_as_passive():
    """[H-JHIN-AS-GROWTH] 치명적 속도 온힛 계수(1 + 추가 공속)와 패시브 AD 가 같은 추가 공속을 읽는다 —
    레벨 성장 51%(18레벨)는 둘 다에서 빠진다."""
    j = _jhin(["pd"], level=18)
    lt = LethalTempo()
    lt.stacks = 6                                   # 풀스택: 온힛 발동, 공속 28.8%
    j.set_rune(lt)
    bonus = j.get_total_bonus_as_percent()
    assert bonus == pytest.approx(0.65 + 0.288)
    assert bonus == j.passive_bonus_as()
    p, m = lt.get_on_hit_damage(_target(), j)
    assert p + m == pytest.approx(30 * (1 + 0.65 + 0.288) * 2 / 3)   # 18레벨 기본 30, 원거리 2/3


# ── 평타 피해 ───────────────────────────────────────────────────────────────
def test_crit_multiplier_is_075():
    """치명타 피해 = (2.0 + 치피 증가) × 0.75. 무한(+30%) + 유령(치확 합 50%)."""
    j = _jhin(["ie", "pd"], level=18)
    j.init_combat_state()
    ad = j.total_ad
    p_base = j.get_one_hit_damage(_target(), 0.0)[0]
    assert p_base == pytest.approx(ad * (1 + 0.5 * (0.75 * 2.3 - 1)), rel=1e-9)


def test_fourth_shot_crit_and_missing_hp():
    """4번째 탄 = 확정 치명타(1.5) + 잃은 체력 25%(11레벨). [H-JHIN-EXEC-NOCRIT] 잃은 체력 항은 치명타 없음."""
    j = Jhin(level=11)
    j.init_combat_state()
    tgt = Target(hp=3000, armor=0, magic_resist=0)
    tgt.current_hp = 1500
    ad = j.total_ad
    for i in range(3):
        p_base, _, p_onhit, _, _, _ = j.get_one_hit_damage(tgt, float(i))
        assert p_base + p_onhit == pytest.approx(ad)          # 치확 0 → 평범한 평타, 처형 없음
    p_base, _, p_onhit, _, _, _ = j.get_one_hit_damage(tgt, 3.0)
    assert p_base + p_onhit == pytest.approx(ad * 1.5 + 0.25 * 1500)


def test_fourth_shot_does_not_inflate_passive_ad():
    """확정 치명타 처리가 crit_chance 를 1.0 으로 바꾸면 패시브 AD(0.35×치확)가 부푼다 — 그러면 안 된다."""
    j = _jhin(["pd"], level=18)                      # 치확 25%
    j.init_combat_state()
    tgt = _target()
    for i in range(3):
        j.get_one_hit_damage(tgt, float(i))
    ad_before = j.total_ad
    p_base = j.get_one_hit_damage(tgt, 3.0)[0]
    assert j.total_ad == pytest.approx(ad_before, rel=1e-12)
    assert j.crit_chance == pytest.approx(0.25)
    assert p_base == pytest.approx(ad_before * 0.75 * 2.0, rel=1e-9)


def test_fourth_shot_exec_gets_damage_amp_but_not_c44():
    """[H-JHIN-EXEC-NOCRIT] 잃은 체력 항 = exec% × 잃은 체력 × 대미지 증폭(마무리 일격 8%) — C44(10%)는 평타 본체에만."""
    j = _jhin(["c44"], level=11)
    j.set_rune(CoupDeGrace())
    j.init_combat_state()
    tgt = Target(hp=3000, armor=0, magic_resist=0)
    tgt.current_hp = 1000                           # 33% → 마무리 일격 발동, 잃은 체력 2000
    for i in range(3):
        j.get_one_hit_damage(tgt, float(i))
    ad = j.total_ad
    p_base, _, p_onhit, _, _, _ = j.get_one_hit_damage(tgt, 3.0)
    assert j._last_damage_amp == pytest.approx(1.08)
    assert p_onhit == pytest.approx(0.25 * 2000 * j._last_damage_amp)      # 증폭 O, C44 X
    assert p_base == pytest.approx(ad * 0.75 * 2.0 * 1.08 * 1.10)          # 본체: 확정 치명타 × 증폭 × C44


def test_exec_pct_by_level():
    """bin FourthShotExecutePercent: 1레벨 15%, 6레벨 +5%, 11레벨 +5%."""
    assert Jhin(level=1).fourth_shot_exec_pct == pytest.approx(0.15)
    assert Jhin(level=5).fourth_shot_exec_pct == pytest.approx(0.15)
    assert Jhin(level=6).fourth_shot_exec_pct == pytest.approx(0.20)
    assert Jhin(level=10).fourth_shot_exec_pct == pytest.approx(0.20)
    assert Jhin(level=11).fourth_shot_exec_pct == pytest.approx(0.25)
    assert Jhin(level=18).fourth_shot_exec_pct == pytest.approx(0.25)


# ── 탄창·재장전과 스킬 시전 위치 ──────────────────────────────────────────────
RELOAD_SHOTS_LV1 = [0, 1.6, 3.2, 4.8, 7.3, 8.9, 10.5, 12.1, 14.6]


def test_reload_timing():
    """1레벨 공속 0.625 → 간격 1.6초. 4번째 탄(4.8) 뒤 2.5초 재장전 → 7.3."""
    j = Jhin(level=1, q_enabled=False, w_enabled=False)
    history = _run(j)
    assert [t for t, _ in history[1:10]] == pytest.approx(RELOAD_SHOTS_LV1)
    assert j.shot_times[:9] == pytest.approx(RELOAD_SHOTS_LV1)


def test_q_cast_at_reload_start():
    """Q 는 재장전 구간 안에서만. 시작부터 준비돼 있어도 첫 재장전(4.8)까지 기다리고,
    쿨 7초로 11.8 에 돌아오면 다음 재장전 시작(12.1)에 쓴다. 평타 시각은 그대로다."""
    j = Jhin(level=1, q_level=1, w_enabled=False)
    history = _run(j)
    assert j.q_cast_times[:2] == pytest.approx([4.8, 12.1])
    assert [t for t, _ in history[1:10]] == pytest.approx(RELOAD_SHOTS_LV1)


def test_q_at_end_of_reload_costs_its_cast_time():
    """Q 시전 0.25초는 흡수형 잠금이다. 마나가 재장전 끝 0.1초 전(7.2)에야 차면 Q 를 거기서 쓰고,
    시전이 재장전 끝(7.3)을 넘친 만큼 다음 발사가 Q 시각 + 0.25 = 7.45 로 밀린다."""
    j = Jhin(level=1, q_level=1, w_enabled=False)
    start_mana = Jhin.Q_MANA[0] - j.mana_regen_per_sec * 7.2   # 1레벨 초당 1.2 → 7.2초에 정확히 40
    base_init = j.init_combat_state

    def init_with_low_mana(skill_plan=None):
        base_init(skill_plan)
        j.current_mana = start_mana                  # 첫 재장전 시작(4.8)에는 37.12 라 못 쓴다

    j.init_combat_state = init_with_low_mana
    _run(j)
    assert j.shot_times[:4] == pytest.approx([0, 1.6, 3.2, 4.8])
    assert j.q_cast_times[0] == pytest.approx(7.2, abs=1e-6)
    assert j.shot_times[4] >= j.q_cast_times[0] + Jhin.Q_CAST - 1e-9
    assert j.shot_times[4] == pytest.approx(7.45, abs=1e-6)


def test_w_lockout_after_shot():
    """W 는 첫 탄 직후(0.0)에 쓰고, 다음 발사는 W 시작 + 선딜 0.75 + 후딜 0.25 + 평타 준비 동작(15.625%/공속)."""
    j = Jhin(level=18, q_enabled=False)
    _run(j)
    assert j.w_cast_times[0] == pytest.approx(0.0, abs=1e-9)
    assert j.shot_times[0] == pytest.approx(0.0, abs=1e-9)
    assert j.shot_times[1] == pytest.approx(1.0 + 0.15625 / 0.944, abs=1e-3)
    # 쿨 12초 → 12.0 이후 첫 발사(그 탄이 1~3번째라면) 직후에 두 번째 W
    first_after_12 = next(t for t in j.shot_times if t >= 12.0 - 1e-9)
    assert j.w_cast_times[1] == pytest.approx(first_after_12)


@pytest.mark.parametrize("w_cd", [4.0, 3.0])
def test_w_waits_for_shot_after_reload(w_cd):
    """W 쿨이 4번째 탄 직전(3.0) 또는 재장전 구간 안(4.0)에 돌아오면, 4번째 탄 직후·재장전 중이 아니라
    재장전 뒤 첫 발사 직후에 쓴다."""
    j = Jhin(level=18, q_enabled=False)
    j.W_CD = w_cd                                    # 0초 W → w_cd 초에 쿨 복귀
    _run(j)
    third, fourth, first_after = j.shot_times[2], j.shot_times[3], j.shot_times[4]
    if w_cd == 4.0:
        assert fourth < w_cd < fourth + Jhin.RELOAD   # 전제: 쿨 복귀가 재장전 구간 안
    else:
        assert third < w_cd < fourth                  # 전제: 쿨 복귀가 3번째와 4번째 탄 사이
    assert first_after == pytest.approx(fourth + Jhin.RELOAD)
    assert j.w_cast_times[0] == pytest.approx(0.0, abs=1e-9)
    assert j.w_cast_times[1] == j.shot_times[4]


def test_q_w_damage_formula():
    """Q = 144 + 0.74×총AD + 0.6×AP, W = 210 + 0.5×총AD (5랭크, 증폭 1, 물리, 스킬 적중)."""
    j = Jhin(level=18, q_level=5, w_level=5)
    j.bonus_ap = 100
    j.init_combat_state()
    tgt = _target()
    ad = j.total_ad
    j.get_one_hit_damage(tgt, 0.0)                  # 1번째 탄 → W 시전 자리
    w_events = j.pop_due_skill_events(0.0, tgt)
    assert w_events == [("w", pytest.approx(210 + 0.5 * ad), 0.0, True)]
    assert j.cast_lockout_until == pytest.approx(1.0 + 0.15625 / 0.944)
    for t in (1.0, 2.0, 3.0):                       # 4번째 탄(3.0) → 재장전 시작 → Q 시전 자리
        j.get_one_hit_damage(tgt, t)
    q_events = j.pop_due_skill_events(3.0, tgt)
    assert q_events == [("q", pytest.approx(144 + 0.74 * ad + 0.6 * 100), 0.0, True)]


def test_skills_wait_for_mana():
    """마나 0·재생 0 이면 쿨이 돌아와도 Q·W 를 쓰지 않고, 엔진이 0초 스텝에 갇히지 않는다."""
    def oom_jhin():
        j = Jhin(level=18)
        j.base_mana = 0.0; j.mana_growth = 0.0; j.base_mp5 = 0.0; j.mp5_growth = 0.0
        return j

    j = oom_jhin()
    j.init_combat_state()
    tgt = _target()
    assert j.current_mana == 0.0
    j.get_one_hit_damage(tgt, 0.0)                  # W 시전 자리지만 마나 없음
    assert j.get_time_to_next_skill_event(0.0) == float("inf")
    assert j.pop_due_skill_events(0.0, tgt) == []
    for t in (1.0, 2.0, 3.0):                       # 재장전 구간 — Q 시전 자리지만 마나 없음
        j.get_one_hit_damage(tgt, t)
    assert j.get_time_to_next_skill_event(3.0) == float("inf")
    assert j.pop_due_skill_events(3.0, tgt) == []

    j = oom_jhin()
    _run(j, hp=3000, kills=2)
    assert j.q_cast_times == [] and j.w_cast_times == []


# ── 아이템 연동 ─────────────────────────────────────────────────────────────
def test_navori_cuts_remaining_q_w_cooldown_per_attack():
    j = _jhin(["navori"], level=18)
    j.init_combat_state()
    j.cooldowns_remaining["q"] = 8.0
    j.cooldowns_remaining["w"] = 10.0
    j.on_basic_attack(0.0)
    assert j.cooldowns_remaining["q"] == pytest.approx(6.8)
    assert j.cooldowns_remaining["w"] == pytest.approx(8.5)


def test_q_w_casts_trigger_spellblade_hook():
    """Q·W 시전은 cast_spell 을 거친다(주문검 아이템의 on_spell_cast)."""
    class _SpellProbe:
        name = "probe"
        stats = {}

        def __init__(self):
            self.casts = []

        def on_spell_cast(self, champion, time):
            self.casts.append(time)

        def on_hit(self, target, champion):
            return 0, 0, 0, 0

    j = Jhin(level=18)
    probe = _SpellProbe()
    j.inventory.append(probe)
    j.init_combat_state()
    tgt = _target()
    j.get_one_hit_damage(tgt, 0.0)
    j.pop_due_skill_events(0.0, tgt)                # W
    for t in (1.0, 2.0, 3.0):
        j.get_one_hit_damage(tgt, t)
    j.pop_due_skill_events(3.0, tgt)                # Q
    assert probe.casts == [0.0, 3.0]


def test_skills_add_damage_in_full_fight():
    """Q·W 를 켜면 같은 빌드의 DPS 가 오른다(마나·쿨 게이트 포함 전체 루프 스모크)."""
    def dps(**kw):
        j = _jhin(["ie", "pd", "ldr"], level=15, **kw)
        return run_simulation(j, Target(hp=3000, armor=150, magic_resist=95, bonus_hp=1400),
                              verbose=False, respawn_to_full_kills=2)[1]
    off = dps(q_enabled=False, w_enabled=False)
    only_q = dps(w_enabled=False)
    both = dps()
    assert off < only_q < both

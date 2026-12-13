"""베인 은화살 팬텀히트 픽스([H-VAYNE-W-GUI])의 CTRL DPS 변화 회귀 기록.

**배경**
- 픽스: `Vayne.get_one_hit_damage`에서 `sb_stacks += 1` 단발 → `_last_onhit_applications`
  만큼 루프로 전환. 풀스택 구인수 팬텀히트(apps=2)가 은화살 스택을 가속.
- K=2 두 번째 체력바를 항상 풀피로 시작하는 현행 엔진에서 OLD·NEW를 비교한다.
- 관측(2026-07-26 Q 즉시 공격 + 첫 Q 벽캔 1회): T2 -1.02%, T3 +4.04%, T4 +4.52%.
- 관측(2026-12-13 16.24 갱신 후): T2 -0.11%, T3 +3.03%, T4 +4.36% (아래 테스트 docstring).

**시나리오 고정 (2026-07-26)**: 기본 베인 DPS 설정과 동일하게 Q 뒤 즉시 공격하고,
첫 Q에서만 0.33초 벽 평캔을 한 번 적용한다.

**엔진 변경 (2026-07-22, 2026-07-25, 2026-07-26)**
- 첫 처치 오버킬을 두 번째 체력바에 이월하던 동작을 제거했다.
- R 중 Q 후 평타를 1초까지 잠가 은신 지속시간을 반영했다.
- 이후 기본 DPS 설정을 Q 즉시 공격 + 첫 Q 벽캔 1회로 교체했다.
- 따라서 이전 스냅샷의 공격 배치와 CutDown 문턱 상호작용은 더 이상 성립하지 않는다.
- 현행 CutDown 설정에서는 T2 NEW<OLD, T3~T4 NEW>OLD가 관측된다(2026-09-15 엔 T3 도 NEW<OLD, 16.24 갱신으로 다시 NEW>OLD). 이 테스트는 원인을 새로
  단정하지 않고 현행 엔진에서의 관측값만 회귀 검증한다.

**본 테스트의 역할**
- 픽스 이후에도 이 상호작용이 그대로임을 회귀 검증(정합성 감시).
- 미래에 BotRK 계수/은화살 배치가 바뀌면 값이 흔들려 즉시 감지.
- 값은 실측 스냅샷(허용오차 1e-2) — 변경 시 원인 규명 후 갱신.
"""
from adc_sim.champion import Vayne, Champion
from adc_sim.simulations.vayne import (
    build_target_for_core, CONTROL_PATH, CORE_VAYNE_LEVELS, _skill_levels_for_core,
)
from adc_sim.runes import LethalTempo, CutDown
from adc_sim.data.items_registry import create_item_from_key
from adc_sim.engine import run_simulation

NEW_METHOD = Vayne.get_one_hit_damage


def _old_silverbolts_get_one_hit_damage(self, target, time=0):
    """은화살 픽스 이전 로직만 재구성(sb_stacks += 1 단발). Q 로직은 **현행(크리·C44 미반영)** 유지 —
    silverbolts 픽스만 격리해 비교. 16.24 갱신으로 현행 Q 에 AP 0.5 계수가 붙었으므로 여기도 같이
    반영한다(안 하면 구인수 AP 30 만큼 OLD 쪽 Q 가 약해져 은화살 외 차이가 섞인다)."""
    p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit = Champion.get_one_hit_damage(
        self, target, time)
    if self.q_empowered:
        self.q_empowered = False
        ratio = self.Q_AD_RATIO[self.q_level - 1]
        p_base += (self.total_ad * ratio + self.Q_AP_RATIO * self.total_ap) * self._last_damage_amp
    self.sb_stacks += 1
    if self.sb_stacks >= 3:
        self.sb_stacks = 0
        idx = self.w_level - 1
        sb = max(self.W_FLOOR[idx], self.W_PCT[idx] * target.max_hp)
        pt_onhit += sb * self._last_damage_amp
    return p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit


def _run_ctrl_bow_glut(tier, use_new, with_cutdown=True):
    """CTRL 빌드(botrk-guinsoo-terminus-pd, Bow+Glut 패키지) 를 tier 코어까지 시뮬.
    use_new=False 시 OLD 은화살 로직으로 재시뮬(monkey-patch).
    with_cutdown=False 시 sub_rune 미장착(문턱 상호작용 격리 검증용).
    """
    try:
        Vayne.get_one_hit_damage = NEW_METHOD if use_new else _old_silverbolts_get_one_hit_damage
        target = build_target_for_core(tier)
        lvl = CORE_VAYNE_LEVELS[tier]["level"]
        q, w, e, r_lvl = _skill_levels_for_core(tier)
        v = Vayne(
            level=lvl, q_level=q, w_level=w, e_level=e, r_level=r_lvl,
            q_first_wall_reset_only=True,
        )
        v.set_rune(LethalTempo())
        if with_cutdown:
            v.set_sub_rune(CutDown())
        v.add_item(create_item_from_key("doranbow"))
        v.add_item(create_item_from_key("glutton"))
        for k in CONTROL_PATH[:tier]:
            v.add_item(create_item_from_key(k))
        v.bonus_as_percent += 0.18  # 민첩함 룬(Bow+Glut 패키지)
        plan = {"manual_casts": [(0.0, "r")],
                "auto_cast": {"q": True, "r": False}, "auto_order": ["q"]}
        _, dps, _ = run_simulation(v, target, verbose=False, skill_plan=plan,
                                    respawn_to_full_kills=2)
        return dps
    finally:
        Vayne.get_one_hit_damage = NEW_METHOD


def test_ctrl_new_vs_old_snapshot_bow_glut_with_cutdown():
    """OLD vs NEW CTRL DPS 델타 스냅샷 (Bow+Glut, LT+CutDown).

    실측(2026-12-13, 16.24 갱신 — 사용자 승인 2026-12-13 — 이후 재캡처):
      T2: OLD=516.109, NEW=515.561, Δ=-0.11%
      T3: OLD=750.471, NEW=773.204, Δ=+3.03%
      T4: OLD=943.252, NEW=984.366, Δ=+4.36%
    직전(2026-09-15, 성장 곡선 정정 이후): T2 514.565/513.935(-0.12%), T3 728.361/724.811(-0.49%),
    T4 933.716/974.980(+4.42%).
    16.24 변경 분해(각 변경만 단독 적용, 나머지는 옛 값): 공속계수·성장, 은화살 %·floor,
    도란의 활 AD 는 T3 부호를 안 바꾼다. **T3 부호 반전(−0.49% → +3.03%)은 Q 총AD 계수
    75~115% → 85~125% 단독으로 재현**된다(Q AP 0.5 는 무관). 메커니즘은 미규명 — CutDown 60%
    문턱을 넘는 타격 배치가 바뀐 결과로 보인다 [Hypothesis]. 부호 관계가 **T2 NEW<OLD,
    T3·T4 NEW>OLD** 로 바뀌었다(옛: T2·T3 NEW<OLD, T4 NEW>OLD).
    (OLD 는 은화살 픽스만 되돌리고 Q 는 현행 유지 — silverbolts 영향만 격리.)
    """
    EXPECT = {
        2: (516.109, 515.561),
        3: (750.471, 773.204),
        4: (943.252, 984.366),
    }
    for tier, (exp_old, exp_new) in EXPECT.items():
        old_dps = _run_ctrl_bow_glut(tier=tier, use_new=False)
        new_dps = _run_ctrl_bow_glut(tier=tier, use_new=True)
        assert abs(old_dps - exp_old) < 1e-2, (
            f"T{tier} OLD snapshot drift: expected {exp_old}, got {old_dps:.3f}")
        assert abs(new_dps - exp_new) < 1e-2, (
            f"T{tier} NEW snapshot drift: expected {exp_new}, got {new_dps:.3f}")
        if tier == 2:
            assert new_dps < old_dps
        else:
            assert new_dps > old_dps


def test_t3_delta_sign_flips_again_with_cutdown_removal():
    """T3 델타 부호가 CutDown 유무에 따라 다시 갈린다(16.24 이후 관측 기록).

    이력:
      2026-07-14: T3 no-CutDown OLD=991.652, NEW=1033.191, Δ=+4.19% (CutDown 있을 땐 음수 → 부호 반전)
      2026-09-15: T3 no-CutDown OLD=709.079, NEW=705.701, Δ=-0.48% (CutDown 있을 때 -0.49% → 반전 소멸)
      2026-12-13(16.24 갱신 후): T3 no-CutDown OLD=720.449, NEW=717.088, Δ=-0.47%
                                 T3 CutDown    OLD=750.471, NEW=773.204, Δ=+3.03% → **반전 재등장**
    단 방향은 2026-07 과 반대다(이번엔 CutDown 이 있을 때 NEW>OLD). 그러므로 "%증폭이 BotRK
    손실을 확대한다"는 옛 결론은 여전히 근거가 없다. 반전을 만든 건 16.24 Q 총AD 계수 상향
    (분해 결과 — 앞 테스트 docstring 참조)이고, CutDown 60% 문턱 정렬 효과로 추정한다.
    원인 미규명 — 현행 관측만 회귀 고정한다. [Hypothesis]
    """
    old_dps = _run_ctrl_bow_glut(tier=3, use_new=False, with_cutdown=False)
    new_dps = _run_ctrl_bow_glut(tier=3, use_new=True, with_cutdown=False)
    assert abs(old_dps - 720.449) < 1e-2, f"T3 no-CutDown OLD drift: {old_dps:.3f}"
    assert abs(new_dps - 717.088) < 1e-2, f"T3 no-CutDown NEW drift: {new_dps:.3f}"
    assert new_dps < old_dps, (
        f"T3 CutDown 제거 시 NEW<OLD 예상: OLD={old_dps:.3f} NEW={new_dps:.3f}")
    old_cd = _run_ctrl_bow_glut(tier=3, use_new=False, with_cutdown=True)
    new_cd = _run_ctrl_bow_glut(tier=3, use_new=True, with_cutdown=True)
    assert new_cd > old_cd, (
        f"T3 CutDown 장착 시 NEW>OLD 예상(부호 반전): OLD={old_cd:.3f} NEW={new_cd:.3f}")

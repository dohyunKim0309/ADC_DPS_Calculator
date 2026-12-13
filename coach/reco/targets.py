"""라이브 적 5명 → 대표 타깃 ≤3개(가중) 압축. DESIGN §4 "타깃 혼합".

입력 적은 평범한 dict 를 받는다:
    {champion, role, hp, armor, mr, bonus_hp?, ad_gold?, ap_gold?}
(role 은 Live API position: "TOP"|"JUNGLE"|"MIDDLE"|"BOTTOM"|"UTILITY"|"").
coach.data.stats 가 계산한 스탯을 이 모양으로 넘기면 된다(`enemies_from_state` 참조).

규칙(기본값, `TargetMixConfig` 로 변경 가능):
- 14:00 이후(또는 라인 상대가 없을 때): 내 피해 유형 기준 EHP 로 정렬해
  **가장 단단(0.5) / 중간(0.3) / 가장 무른(0.2)** 세 명. 적이 3명 이하면 그 수만큼(가중 재정규화).
- 14:00 전: 라인 상대 쪽으로 이동 — **적 원딜(0.5) / 적 서폿(0.3) / 나머지 중 가장 단단(0.2)**.
  [가정] 라인전 구간에서 실제 교전 상대는 대부분 바텀 2명이라는 판단.

EHP = HP × (1 + (물리비중·방어 + (1−물리비중)·마저)/100) — engine.effective_hp 를 피해 유형
비중으로 섞은 근사 [근사].
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from coach.reco.types import TargetSpec

LANE_PHASE_END_S = 14 * 60


@dataclass(frozen=True)
class TargetMixConfig:
    """대표 타깃 압축 설정."""

    ehp_weights: tuple[float, float, float] = (0.5, 0.3, 0.2)    # 단단/중간/무른
    lane_weights: tuple[float, float, float] = (0.5, 0.3, 0.2)   # 원딜/서폿/나머지 최단단
    lane_phase_end_s: float = LANE_PHASE_END_S
    lane_roles: tuple[str, str] = ("BOTTOM", "UTILITY")


def enemy_ehp(enemy: Mapping, phys_share: float) -> float:
    """피해 유형 비중으로 섞은 유효 체력 [근사]."""
    resist = phys_share * float(enemy["armor"]) + (1.0 - phys_share) * float(enemy["mr"])
    return float(enemy["hp"]) * (100.0 + resist) / 100.0


def _spec(enemy: Mapping, label: str, weight: float) -> TargetSpec:
    """적 dict → TargetSpec."""
    name = str(enemy.get("champion", ""))
    return TargetSpec(label=f"{label}:{name}" if name else label, hp=float(enemy["hp"]),
                      armor=float(enemy["armor"]), mr=float(enemy["mr"]), weight=weight,
                      bonus_hp=enemy.get("bonus_hp"), champion=name,
                      stale=bool(enemy.get("stale", False)))


def _normalize(specs: list[TargetSpec]) -> list[TargetSpec]:
    """가중 합을 1 로 맞춘다."""
    total = sum(s.weight for s in specs)
    if total <= 0:
        return specs
    return [TargetSpec(s.label, s.hp, s.armor, s.mr, s.weight / total, s.bonus_hp, s.champion,
                       s.stale) for s in specs]


def collapse_targets(enemies: Iterable[Mapping], phys_share: float = 0.85,
                     game_time: float = 0.0,
                     config: TargetMixConfig | None = None) -> list[TargetSpec]:
    """적 목록을 대표 타깃 ≤3개로 압축한다(가중 합 1).

    phys_share: 내 피해 중 물리 비중(EHP 정렬용). game_time: 게임 시각(초).
    적이 없으면 빈 목록 — 호출자가 기본 아키타입으로 대체한다.
    """
    cfg = config or TargetMixConfig()
    pool = [dict(e) for e in enemies if e and e.get("hp")]
    if not pool:
        return []
    ranked = sorted(pool, key=lambda e: enemy_ehp(e, phys_share), reverse=True)

    if game_time < cfg.lane_phase_end_s:
        by_role = {}
        for e in pool:
            by_role.setdefault(str(e.get("role", "")).upper(), e)
        lane = [by_role.get(r) for r in cfg.lane_roles]
        if any(lane):
            out = []
            used = set()
            for enemy, weight, label in zip(lane, cfg.lane_weights[:2], ("원딜", "서폿")):
                if enemy is not None:
                    out.append(_spec(enemy, label, weight))
                    used.add(id(enemy))
            rest = [e for e in ranked if id(e) not in used]
            if rest:
                out.append(_spec(rest[0], "단단", cfg.lane_weights[2]))
            return _normalize(out)

    if len(ranked) == 1:
        return _normalize([_spec(ranked[0], "단단", cfg.ehp_weights[0])])
    if len(ranked) == 2:
        return _normalize([_spec(ranked[0], "단단", cfg.ehp_weights[0]),
                           _spec(ranked[1], "무른", cfg.ehp_weights[2])])
    mid = ranked[len(ranked) // 2]
    return _normalize([_spec(ranked[0], "단단", cfg.ehp_weights[0]),
                       _spec(mid, "중간", cfg.ehp_weights[1]),
                       _spec(ranked[-1], "무른", cfg.ehp_weights[2])])


def archetype_targets(tier: int = 3, archetype: str | None = None,
                      half: bool = False) -> list[TargetSpec]:
    """저장소 아키타입 표(target_archetypes)의 단일 타깃 — 적 정보가 없을 때의 대체값."""
    from adc_sim.simulations.target_archetypes import (
        DEFAULT_ARCHETYPE, bonus_hp, core_target_stats, half_target_stats)
    name = archetype or DEFAULT_ARCHETYPE
    tier = max(1, min(5, int(tier)))
    st = half_target_stats(tier, name) if half else core_target_stats(name)[tier]
    return [TargetSpec(label=f"아키타입:{name}", hp=st["hp"], armor=st["armor"], mr=st["mr"],
                       weight=1.0, bonus_hp=bonus_hp(st["hp"]))]


def damage_split_from_gold(enemies: Iterable[Mapping]) -> float:
    """적 AD/AP 골드로 받는 피해 중 물리 비중 추정 [근사]. 정보가 없으면 0.5."""
    ad = sum(float(e.get("ad_gold", 0) or 0) for e in enemies)
    ap = sum(float(e.get("ap_gold", 0) or 0) for e in enemies)
    if ad + ap <= 0:
        return 0.5
    return ad / (ad + ap)


class EnemyItemTracker:
    """적별 아이템 변화 시각 추적 — 안개 속 적 아이템은 마지막 관측값일 수 있다 [미확인].

    `observe(name, item_ids, game_time)` 가 마지막 변화 후 경과 초를 돌려준다.
    stale_after_s 이상 안 바뀌면 그 적 타깃을 stale 로 표시(추천 근거에 태그만, 계산은 그대로).
    """

    def __init__(self, stale_after_s: float = 240.0):
        self.stale_after_s = stale_after_s
        self._last: dict[str, tuple[tuple, float]] = {}

    def observe(self, name: str, item_ids, game_time: float) -> float:
        items = tuple(sorted(int(i) for i in item_ids))
        prev = self._last.get(name)
        if prev is None or prev[0] != items:
            self._last[name] = (items, float(game_time))
            return 0.0
        return float(game_time) - prev[1]

    def is_stale(self, name: str, item_ids, game_time: float) -> bool:
        return self.observe(name, item_ids, game_time) >= self.stale_after_s


def _ad_ap_gold(sd, item_ids) -> tuple[float, float]:
    """아이템 가격을 AD/AP 성향으로 분류해 합산(위협 피해 유형 비율용) [근사].

    AD 계열 = ad/crit/as/lethality/armor_pen 스탯 보유, AP 계열 = ap/magic_pen 보유. 둘 다면 반반.
    """
    ad = ap = 0.0
    for iid in item_ids:
        try:
            info = sd.item(iid)
        except Exception:
            continue
        st = getattr(info, "stats", {}) or {}
        gold = float(getattr(info, "gold_total", 0) or 0)
        is_ad = any(st.get(k) for k in ("ad", "crit", "as", "lethality", "armor_pen_percent"))
        is_ap = any(st.get(k) for k in ("ap", "magic_pen_flat", "magic_pen_percent"))
        if is_ad and is_ap:
            ad += gold / 2
            ap += gold / 2
        elif is_ad:
            ad += gold
        elif is_ap:
            ap += gold
    return ad, ap


def enemies_from_state(state, sd, tracker: EnemyItemTracker | None = None) -> list[dict]:
    """GameState → 적 dict 목록(coach.data.stats.target_from_enemy 계산 스탯).

    적 스탯은 adc_sim 이 아니라 DDragon(StaticData) 수치로 계산된다 — 타깃 쪽이므로 괜찮다
    (내 챔피언 시뮬은 adc_sim 고유 수치). stats 모듈 실패 시 그 적은 건너뛴다.
    """
    try:
        from coach.data import stats as _stats   # 에이전트 C 소유 — 지연 import
    except Exception:   # pragma: no cover
        return []
    out = []
    for p in state.enemies():
        try:
            e = dict(_stats.target_from_enemy(sd, p))
        except Exception:
            continue
        ids = [s.id for s in getattr(p, "items", ()) if getattr(s, "slot", 0) < 6]
        e["ad_gold"], e["ap_gold"] = _ad_ap_gold(sd, ids)
        e["item_ids"] = tuple(sorted(int(i) for i in ids))   # worker.state_digest 비교용
        e.setdefault("champion", getattr(p, "champion_key", None) or getattr(p, "champion", ""))
        e["champion"] = getattr(p, "champion_key", None) or e["champion"]
        e["role"] = getattr(p, "position", "")
        if tracker is not None:
            e["stale"] = tracker.is_stale(getattr(p, "riot_id", e["champion"]), ids,
                                          state.game_time)
        out.append(e)
    return out


def _obj_to_dict(obj) -> dict:
    """데이터클래스/객체 → dict(hp/armor/mr 등 공통 필드명 흡수)."""
    d = dict(getattr(obj, "__dict__", {}))
    if "magic_resist" in d and "mr" not in d:
        d["mr"] = d["magic_resist"]
    if "max_hp" in d and "hp" not in d:
        d["hp"] = d["max_hp"]
    return d

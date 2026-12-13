"""내 버스트 — "지금 X 를 잡을 수 있나" (DESIGN §8 v1 정식).

adc_sim 엔진(`engine.run_simulation`)을 **수정 없이** 그대로 돌린다. 엔진은 "처치까지" 돌고 합계만
돌려주므로, 시간창(2초/4초) 안 피해를 얻으려고 두 개의 얇은 훅을 쓴다:

  1. `_TimelineTarget(Target)` — `current_hp` 를 프로퍼티로 바꿔, 엔진이 `target.current_hp -= dmg`
     할 때마다 (시각, 피해)를 원장에 적는다. 체력 감소 의미는 그대로(엔진 동작 불변).
  2. 시각은 챔피언 **인스턴스**의 `advance_combat_time` 을 감싸 얻는다(엔진은 매 스텝 이 메서드를
     event_time 과 함께 부른다). 클래스는 건드리지 않으므로 다른 시뮬에 영향 없다.

`respawn_to_full_kills=1`(단일 처치)로 돌리므로 처치 시각이 곧 TTK 이고, 실제 대상 체력(현재/최대)을
그대로 쓰므로 몰왕검(현재체력%)·체력 비례 효과도 정상 반영된다. 처치 못 하면 `max_time` 에서 끊는다.

가정(결과 `assumptions` 에 그대로 실린다):
  * 전투 시작 시 마나 풀, 모든 스킬 쿨 완료, 룬 스택 0(치속·집공 새로 쌓음) — adc_sim init_combat_state 규약.
  * 대상은 제자리(사거리·이동 무시), 방어막·회복·방어 액티브·소환사 주문 없음.
  * 스킬 사용 순서·평캔 규칙은 챔피언 서브클래스(adc_sim) 로테이션 그대로.
"""
from __future__ import annotations

from typing import Callable, Iterable

DEFAULT_WINDOWS = (2.0, 4.0)
DEFAULT_MAX_TIME = 30.0

BASE_ASSUMPTIONS = (
    "마나 풀·스킬 쿨 완료 상태에서 교전 시작(adc_sim 규약)",
    "대상 제자리·방어막/회복/방어 액티브 없음",
    "룬 스택은 0에서 시작",
)


class _Stop(Exception):
    """max_time 초과 시 엔진 루프를 끊기 위한 내부 예외."""


def _make_timeline_target(hp: float, armor: float, mr: float, bonus_hp: float,
                          current_hp: float, clock: dict, max_time: float):
    """원장을 가진 Target 서브클래스 인스턴스를 만든다(adc_sim import 지연)."""
    from adc_sim.champion import Target

    class _TimelineTarget(Target):
        """current_hp 대입을 가로채 (시각, 감소량) 을 기록하는 대상. 리필(증가)은 기록하지 않는다."""

        def __init__(self):
            self.ledger = []
            self._hp = float(hp)
            super().__init__(hp, armor, mr, bonus_hp=bonus_hp)

        @property
        def current_hp(self):
            return self._hp

        @current_hp.setter
        def current_hp(self, value):
            value = float(value)
            delta = self._hp - value
            if delta > 0:
                t = clock["t"]
                self.ledger.append((t, delta))
                if t > max_time:
                    self._hp = value
                    raise _Stop()
            self._hp = value

    tgt = _TimelineTarget()
    tgt.current_hp = float(current_hp)  # 시작 체력 설정(감소 기록은 아래에서 비운다)
    tgt.ledger.clear()
    return tgt


def simulate_burst(champion, hp: float, armor: float, mr: float, *,
                   current_hp: float | None = None, bonus_hp: float | None = None,
                   windows: Iterable[float] = DEFAULT_WINDOWS,
                   max_time: float = DEFAULT_MAX_TIME) -> dict:
    """새로 만든 adc_sim 챔피언 1개로 대상(체력/방어/마저)을 때려 TTK·시간창 피해를 잰다.

    champion: 아이템·룬이 장착된 **새** adc_sim Champion(재사용 금지 — 내부 상태가 바뀐다).
    hp: 대상 최대 체력. current_hp: 현재 체력(화면에서 알면; None=풀피).
    bonus_hp: 대상 추가 체력(None 이면 저장소 규약 max(0, hp-1600)).
    반환: {ttk_s|None, dps, killed, damage_in_window:{w:피해}, kill_within:{w:bool}, ledger_len}.
    """
    from adc_sim import engine

    cur = float(hp if current_hp is None else min(current_hp, hp))
    bhp = max(0.0, hp - 1600.0) if bonus_hp is None else float(bonus_hp)
    clock = {"t": 0.0}
    target = _make_timeline_target(hp, armor, mr, bhp, cur, clock, max_time)

    orig_advance = champion.advance_combat_time

    def _advance(delta_time, current_time, tgt):  # 인스턴스 훅: 엔진 시각을 시계에 복사
        clock["t"] = current_time
        return orig_advance(delta_time, current_time, tgt)

    champion.advance_combat_time = _advance
    killed = False
    try:
        _hist, _dps, kill_time = engine.run_simulation(champion, target, verbose=False,
                                                       respawn_to_full_kills=1)
        killed = target.current_hp <= 0
    except _Stop:
        kill_time = None
    finally:
        try:
            del champion.advance_combat_time  # 인스턴스 속성 제거 → 클래스 메서드 복원
        except AttributeError:
            pass

    ttk = kill_time if killed else None
    total = sum(d for _, d in target.ledger)
    span = ttk if ttk is not None else max(clock["t"], 1e-9)
    # 정수 창(2, 4)은 int 키로 — 결과가 {2: …, 4: …} 로 읽히게(2 == 2.0 이라 조회는 둘 다 됨)
    windows = tuple(int(w) if float(w).is_integer() else float(w) for w in windows)
    dmg_in = {w: sum(d for t, d in target.ledger if t <= w + 1e-9) for w in windows}
    return {
        "ttk_s": None if ttk is None else round(ttk, 3),
        "killed": killed,
        "dps": round(total / span, 2) if span > 0 else round(total, 2),
        "damage_in_window": {w: round(v, 1) for w, v in dmg_in.items()},
        "kill_within": {w: (ttk is not None and ttk <= w + 1e-9) for w in windows},
        "target_hp_start": round(cur, 1),
        "events": len(target.ledger),
    }


def _resolve_factory(spec) -> Callable[[], object]:
    """spec → '새 챔피언을 만드는 함수'. 다음 순서로 해석한다.

    1) callable 이면 그대로(테스트·직접 사용).
    2) adc_sim Champion 인스턴스면 deepcopy 하는 함수.
    3) coach.reco.adapter 가 있으면 그 빌더(build_champion / make_champion / champion_for_spec).
    """
    if callable(spec):
        return spec
    try:
        from adc_sim.champion import Champion
        if isinstance(spec, Champion):
            import copy
            return lambda: copy.deepcopy(spec)
    except ImportError:  # pragma: no cover
        pass
    try:
        from coach.reco import adapter  # 병렬 에이전트 소유 — 없으면 ImportError
    except ImportError as exc:
        raise RuntimeError("coach.reco.adapter 가 아직 없다 — champion factory 를 직접 넘길 것") from exc
    for name in ("build_champion", "make_champion", "champion_for_spec", "create_champion"):
        fn = getattr(adapter, name, None)
        if callable(fn):
            def _build(fn=fn):
                out = fn(spec)
                # adapter.build_champion 은 (champion, total_cost) 를 돌려준다
                return out[0] if isinstance(out, tuple) else out
            return _build
    raise RuntimeError("coach.reco.adapter 에서 챔피언 빌더를 찾지 못했다")


def estimate_my_burst(spec, target: dict, *, windows: Iterable[float] = DEFAULT_WINDOWS,
                      max_time: float = DEFAULT_MAX_TIME) -> dict:
    """"내가 X 를 잡을 수 있나" — 공개 API.

    spec: champion factory(callable) | adc_sim Champion | coach.reco.adapter 의 스펙.
    target: {"hp": 최대체력, "armor", "mr", "current_hp"?: 현재체력, "bonus_hp"?, "name"?}.
            current_hp 가 없으면 풀피로 가정하고 assumptions 에 적는다.
    반환: {ttk_s, dps, kill_within:{2.0:bool,4.0:bool}, damage_in_window, killed, assumptions, ...}
    """
    factory = _resolve_factory(spec)
    champ = factory()
    hp = float(target["hp"])
    res = simulate_burst(champ, hp, float(target.get("armor", 0.0)), float(target.get("mr", 0.0)),
                         current_hp=target.get("current_hp"), bonus_hp=target.get("bonus_hp"),
                         windows=windows, max_time=max_time)
    assumptions = list(BASE_ASSUMPTIONS)
    if target.get("current_hp") is None:
        assumptions.append("대상 체력 미상 → 풀피 가정")
    if res["ttk_s"] is None:
        assumptions.append(f"{max_time:.0f}초 안에 처치 못 함 → 계산 중단")
    res["assumptions"] = assumptions
    res["champion"] = getattr(champ, "name", None)
    res["target"] = {k: target.get(k) for k in ("name", "hp", "armor", "mr", "current_hp")}
    res["hp_fraction_in_window"] = {w: round(min(1.0, d / max(res["target_hp_start"], 1e-9)), 3)
                                    for w, d in res["damage_in_window"].items()}
    return res

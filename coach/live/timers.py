"""웨이브/대포/오브젝트 타이머 — game_time + 이벤트 목록에서 **상태 없이** 매번 재계산한다.

모든 숫자는 ``coach/config/timings.yaml`` 에서 온다(docs/coach/research.md §4 반영, 항목별
[Hypothesis]/[미확인] 태그는 그 파일 참조). 패치가 바뀌면 YAML 만 고친다.

규칙 엔진용 변수는 ``GameTimers.variables(state)`` 가 dict 로 돌려준다(이름 목록은
``TIMER_VARIABLES``). 값이 의미 없을 때(예: 바론 처치 후 재스폰 전이 아닌 '더 이상 없음')는 None.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import Optional

from coach.config import load_timings
from coach.live.state import GameState, team_of_name

# 규칙 엔진에 노출되는 타이머 변수 이름 → 설명
TIMER_VARIABLES = {
    "next_wave_in": "다음 웨이브 스폰까지 초",
    "next_wave_number": "다음 스폰 웨이브 번호(1부터)",
    "cannon_wave_next": "다음 스폰 웨이브가 대포 웨이브인가(bool)",
    "next_cannon_wave_in": "다음 대포 웨이브 스폰까지 초",
    "waves_until_cannon": "다음 대포 웨이브 전에 스폰되는 일반 웨이브 수(0=다음이 대포)",
    "my_lane_wave_arrival_in": "내 라인에 다음 웨이브 도착까지 초(근사)",
    "my_lane_last_wave_arrived_ago": "내 라인에 직전 웨이브가 도착한 지 초(없으면 None)",
    "my_lane_cannon_arrival_in": "내 라인에 다음 대포 웨이브 도착까지 초",
    "cannon_arrives_next": "내 라인에 다음으로 도착할 웨이브가 대포인가(bool)",
    "dragon_spawn_in": "용 스폰까지 초(살아 있으면 0, 더 없음 None)",
    "dragon_alive": "용이 지금 살아 있는가(bool)",
    "dragon_is_elder": "다음/현재 용이 장로인가(bool)",
    "dragon_epoch": "용 처치 횟수(once_per 용 '스폰 회차' 식별자)",
    "dragons_ally": "아군 원소 용 수",
    "dragons_enemy": "적 원소 용 수",
    "soul_team": "'ally'|'enemy'|None — 용 영혼 획득 팀",
    "baron_spawn_in": "바론 스폰까지 초(살아 있으면 0)",
    "baron_alive": "바론이 살아 있는가(bool)",
    "baron_epoch": "바론 처치 횟수",
    "herald_spawn_in": "전령 스폰까지 초(살아 있으면 0, 처치/소멸 후 None)",
    "herald_alive": "전령이 살아 있는가(bool)",
    "grubs_spawn_in": "공허 유충 스폰까지 초(살아 있으면 0, 전멸/소멸 후 None)",
    "grubs_remaining": "남은 공허 유충 수",
    "atakhan_spawn_in": "아타칸 스폰까지 초(살아 있으면 0, 처치 후 None)",
    "atakhan_alive": "아타칸이 살아 있는가(bool)",
}

# 포지션 → 웨이브 라인
POSITION_LANE = {"TOP": "top", "MIDDLE": "mid", "BOTTOM": "bot", "UTILITY": "bot", "JUNGLE": "bot", "": "bot"}


@dataclass(frozen=True)
class CannonBracket:
    """``until`` 초 이전 스폰 웨이브는 ``every`` 웨이브마다 대포(until None = 무한)."""
    until: Optional[float]
    every: int


@dataclass(frozen=True)
class IntervalBracket:
    """직전 웨이브 스폰 시각이 ``until`` 초 이전이면 다음 웨이브는 ``interval`` 초 뒤(until None = 무한)."""
    until: Optional[float]
    interval: float


DEFAULT_INTERVALS = (IntervalBracket(840.0, 30.0), IntervalBracket(1800.0, 25.0), IntervalBracket(None, 20.0))
DEFAULT_CANNON = (CannonBracket(900.0, 3), CannonBracket(1500.0, 2), CannonBracket(None, 1))


class WaveSchedule:
    """미니언 웨이브 스폰/도착/대포 계산기. 웨이브 번호 k 는 1부터.

    스폰 시각은 첫 웨이브부터 ``spawn(k+1) = spawn(k) + interval_at(spawn(k))`` 로 미리 펼친다.
    [Hypothesis] 간격 전환(26.1: 14:00 부터 25초, 30:00 부터 20초)은 "직전 웨이브 스폰 시각이
    경계 이상이면 새 간격" 으로 해석 — 경계 직후 첫 간격이 실제와 ±5초 다를 수 있다.
    [Hypothesis] 스폰은 오차 없이 정확한 간격(실제로는 ±1초 지터 가능).
    """

    HORIZON = 7200.0  # 펼쳐 둘 최대 게임 시간(초)

    def __init__(self, first_wave_time: float = 30.0, interval=None, brackets=None,
                 lane_offsets: Optional[dict] = None):
        """first_wave_time: 1번 웨이브 스폰 시각.
        interval: 고정 간격(float) 또는 IntervalBracket 목록(None → 26.1 기본 30/25/20).
        brackets: 대포 규칙 CannonBracket 목록(시간순).
        """
        self.first = float(first_wave_time)
        if interval is None:
            self.intervals = list(DEFAULT_INTERVALS)
        elif isinstance(interval, (int, float)):
            self.intervals = [IntervalBracket(None, float(interval))]
        else:
            self.intervals = list(interval)
        self.brackets = list(brackets or DEFAULT_CANNON)
        self.lane_offsets = dict(lane_offsets or {"top": 32.0, "mid": 22.0, "bot": 32.0})
        self._times = [self.first]
        while self._times[-1] < self.HORIZON:
            self._times.append(self._times[-1] + self.interval_at(self._times[-1]))

    @classmethod
    def from_timings(cls, timings: dict, first_wave_override: Optional[float] = None) -> "WaveSchedule":
        """timings.yaml 의 waves 섹션으로 생성. first_wave_override 가 있으면 첫 웨이브 시각 대체."""
        w = timings.get("waves", {}) or {}
        brackets = [CannonBracket(None if b.get("until") is None else float(b["until"]), int(b["every"]))
                    for b in (w.get("cannon_brackets") or [])]
        iv = w.get("interval_brackets")
        if iv:
            interval = [IntervalBracket(None if b.get("until") is None else float(b["until"]), float(b["interval"]))
                        for b in iv]
        else:
            interval = float(w.get("interval", 30.0))
        first = first_wave_override if first_wave_override is not None else float(w.get("first_wave_time", 30.0))
        return cls(first, interval, brackets or None, w.get("lane_arrival_offset"))

    def interval_at(self, t: float) -> float:
        """t 에 스폰된 웨이브 다음까지의 간격."""
        for b in self.intervals:
            if b.until is None or t < b.until:
                return max(1.0, b.interval)
        return max(1.0, self.intervals[-1].interval)

    def spawn_time(self, k: int) -> float:
        """k 번 웨이브 스폰 시각(k ≥ 1)."""
        if k < 1:
            return self.first - self.interval_at(self.first) * (1 - k)
        while k > len(self._times):
            self._times.append(self._times[-1] + self.interval_at(self._times[-1]))
        return self._times[k - 1]

    def every_at(self, t: float) -> int:
        """시각 t 에 스폰되는 웨이브에 적용되는 '몇 웨이브마다 대포' 값."""
        for b in self.brackets:
            if b.until is None or t < b.until:
                return max(1, b.every)
        return 1

    def is_cannon(self, k: int) -> bool:
        """k 번 웨이브가 대포 웨이브인가.

        [Hypothesis][미확인] k % every == 0 규칙(첫 대포 = 3번 웨이브, 구간 경계에서 카운터 리셋 없음).
        2026 간격 변경 이후의 대포 주기는 research.md 에서도 미확인 — 설정(cannon_brackets)으로만 바꾼다.
        """
        if k < 1:
            return False
        return k % self.every_at(self.spawn_time(k)) == 0

    def next_wave_number(self, t: float) -> int:
        """t 이후(엄밀히 >t) 처음 스폰될 웨이브 번호."""
        if t < self.first:
            return 1
        while self._times[-1] <= t:
            self._times.append(self._times[-1] + self.interval_at(self._times[-1]))
        return bisect.bisect_right(self._times, t) + 1

    def next_wave_in(self, t: float) -> float:
        """다음 웨이브 스폰까지 초."""
        return self.spawn_time(self.next_wave_number(t)) - t

    def next_cannon_wave(self, t: float) -> tuple:
        """t 이후 첫 대포 웨이브 (번호, 스폰 시각)."""
        k = self.next_wave_number(t)
        for kk in range(k, k + 64):
            if self.is_cannon(kk):
                return kk, self.spawn_time(kk)
        raise RuntimeError("cannon wave not found within 64 waves (bad brackets?)")

    def waves_until_cannon(self, t: float) -> int:
        """다음 대포 웨이브 전에 스폰되는 웨이브 수(0 = 다음 웨이브가 대포)."""
        return self.next_cannon_wave(t)[0] - self.next_wave_number(t)

    def lane_offset(self, lane: str) -> float:
        """라인별 '스폰→충돌' 오프셋(초)."""
        return float(self.lane_offsets.get(lane, self.lane_offsets.get("bot", 32.0)))

    def next_arrival(self, t: float, lane: str) -> tuple:
        """내 라인에 t 이후 처음 도착할 웨이브 (번호, 도착 시각)."""
        k = self.next_wave_number(t - self.lane_offset(lane))
        return k, self.spawn_time(k) + self.lane_offset(lane)

    def last_arrival_ago(self, t: float, lane: str) -> Optional[float]:
        """내 라인에 직전 웨이브가 도착한 지 몇 초인지(아직 한 번도 안 왔으면 None)."""
        k, _ = self.next_arrival(t, lane)
        if k <= 1:
            return None
        return t - (self.spawn_time(k - 1) + self.lane_offset(lane))

    def next_cannon_arrival(self, t: float, lane: str) -> tuple:
        """내 라인에 t 이후 처음 도착할 대포 웨이브 (번호, 도착 시각)."""
        k, _ = self.next_arrival(t, lane)
        for kk in range(k, k + 64):
            if self.is_cannon(kk):
                return kk, self.spawn_time(kk) + self.lane_offset(lane)
        raise RuntimeError("cannon wave not found within 64 waves")


def _remaining(spawn_at: Optional[float], t: float) -> Optional[float]:
    """스폰까지 남은 초(이미 스폰됐으면 0, spawn_at None 이면 None)."""
    if spawn_at is None:
        return None
    return max(0.0, spawn_at - t)


class GameTimers:
    """오브젝트 + 웨이브 타이머. 상태가 없으므로 같은 GameState 에 대해 항상 같은 결과.

    timings: timings.yaml dict(None 이면 내장 파일 로드).
    """

    def __init__(self, timings: Optional[dict] = None):
        """timings dict 를 보관한다."""
        self.timings = timings if timings is not None else load_timings()

    # ── 웨이브 ──
    def wave_schedule(self, state: Optional[GameState] = None) -> WaveSchedule:
        """MinionsSpawning 이벤트가 있으면 그 시각으로 첫 웨이브를 앵커링한 스케줄.

        [Hypothesis] MinionsSpawning 의 EventTime = 1번 웨이브 스폰 시각.
        """
        anchor = None
        name = (self.timings.get("waves") or {}).get("anchor_event", "MinionsSpawning")
        if state is not None and name:
            evs = state.events_named(name)
            if evs:
                anchor = evs[0].time
        return WaveSchedule.from_timings(self.timings, anchor)

    # ── 오브젝트 ──
    def _obj(self, name: str) -> dict:
        """objectives.<name> 섹션."""
        return (self.timings.get("objectives") or {}).get(name) or {}

    def dragon(self, state: GameState) -> dict:
        """용 상태: next_spawn(절대시각|None), is_elder, epoch, ally/enemy 원소 용 수, soul_team.

        [Hypothesis] 한 팀이 soul_at(4) 마리째를 잡으면 이후 장로만 elder_respawn_after_soul 뒤 스폰.
        처치자 팀을 알 수 없는 킬(KillerName 이 플레이어가 아님)은 영혼 집계에서 빠진다.
        """
        cfg = self._obj("dragon")
        first = float(cfg.get("first_spawn", 300.0))
        respawn = float(cfg.get("respawn", 300.0))
        soul_at = int(cfg.get("soul_at", 4))
        elder_after_soul = float(cfg.get("elder_respawn_after_soul", 360.0))
        elder_respawn = float(cfg.get("elder_respawn", 360.0))
        elder_name = str(cfg.get("elder_type_name", "Elder"))
        kills = state.events_named(cfg.get("kill_event", "DragonKill"))
        my_team = self._ally_team(state)
        counts = {"ally": 0, "enemy": 0}
        soul_team = None
        next_spawn = first
        is_elder = False
        for ev in kills:
            dtype = str(ev.data.get("DragonType", ""))
            if dtype == elder_name or is_elder:
                # 장로 처치(또는 영혼 이후의 처치) → 장로 재스폰
                next_spawn = ev.time + elder_respawn
                is_elder = True
                continue
            team = team_of_name(state, ev.data.get("KillerName"))
            side = None if team is None else ("ally" if team == my_team else "enemy")
            if side:
                counts[side] += 1
            if side and counts[side] >= soul_at and soul_team is None:
                soul_team = side
                next_spawn = ev.time + elder_after_soul
                is_elder = True
            else:
                next_spawn = ev.time + respawn
        return {"next_spawn": next_spawn, "is_elder": is_elder, "epoch": len(kills),
                "ally": counts["ally"], "enemy": counts["enemy"], "soul_team": soul_team}

    def baron(self, state: GameState) -> dict:
        """바론: next_spawn, epoch(처치 수)."""
        cfg = self._obj("baron")
        kills = state.events_named(cfg.get("kill_event", "BaronKill"))
        nxt = float(cfg.get("first_spawn", 1200.0))
        if kills:
            nxt = kills[-1].time + float(cfg.get("respawn", 360.0))
        return {"next_spawn": nxt, "epoch": len(kills)}

    def herald(self, state: GameState) -> dict:
        """전령(1회성): next_spawn(None=처치/소멸)."""
        cfg = self._obj("herald")
        kills = state.events_named(cfg.get("kill_event", "HeraldKill"))
        desp = cfg.get("despawn")
        if kills or (desp is not None and state.game_time >= float(desp)):
            return {"next_spawn": None}
        return {"next_spawn": float(cfg.get("first_spawn", 900.0))}

    def grubs(self, state: GameState) -> dict:
        """공허 유충: next_spawn(None=전멸/소멸), remaining."""
        cfg = self._obj("voidgrubs")
        count = int(cfg.get("count", 3))
        killed = len(state.events_named(cfg.get("kill_event", "HordeKill")))
        remaining = max(0, count - killed)
        desp = cfg.get("despawn")
        if remaining == 0 or (desp is not None and state.game_time >= float(desp)):
            return {"next_spawn": None, "remaining": remaining}
        return {"next_spawn": float(cfg.get("first_spawn", 480.0)), "remaining": remaining}

    def atakhan(self, state: GameState) -> dict:
        """아타칸(1회성). 26.1 에서 제거됨(research.md §4.2) — timings 에서 enabled: true 일 때만 계산."""
        cfg = self._obj("atakhan")
        if not cfg or not cfg.get("enabled", False):
            return {"next_spawn": None}
        if state.events_named(cfg.get("kill_event", "AtakhanKill")):
            return {"next_spawn": None}
        return {"next_spawn": float(cfg.get("first_spawn", 1200.0))}

    @staticmethod
    def _ally_team(state: GameState) -> str:
        """아군 팀 이름(플레이어가 없으면 ORDER)."""
        for p in state.players:
            if p.is_ally:
                return p.team
        return "ORDER"

    @staticmethod
    def my_lane(state: GameState) -> str:
        """내 포지션 → 웨이브 라인(top/mid/bot). 모르면 bot(원딜 코치 기본)."""
        mp = state.me_player()
        return POSITION_LANE.get(mp.position if mp else "", "bot")

    def variables(self, state: GameState, lane: Optional[str] = None) -> dict:
        """규칙 엔진 변수 dict(TIMER_VARIABLES 의 키 전부)."""
        t = state.game_time
        ws = self.wave_schedule(state)
        lane = lane or self.my_lane(state)
        k_next = ws.next_wave_number(t)
        _, cannon_spawn = ws.next_cannon_wave(t)
        k_arr, t_arr = ws.next_arrival(t, lane)
        _, t_cannon_arr = ws.next_cannon_arrival(t, lane)
        d = self.dragon(state)
        b = self.baron(state)
        h = self.herald(state)
        g = self.grubs(state)
        a = self.atakhan(state)
        dragon_in = _remaining(d["next_spawn"], t)
        baron_in = _remaining(b["next_spawn"], t)
        herald_in = _remaining(h["next_spawn"], t)
        atakhan_in = _remaining(a["next_spawn"], t)
        return {
            "next_wave_in": ws.next_wave_in(t),
            "next_wave_number": k_next,
            "cannon_wave_next": ws.is_cannon(k_next),
            "next_cannon_wave_in": cannon_spawn - t,
            "waves_until_cannon": ws.waves_until_cannon(t),
            "my_lane_wave_arrival_in": t_arr - t,
            "my_lane_last_wave_arrived_ago": ws.last_arrival_ago(t, lane),
            "my_lane_cannon_arrival_in": t_cannon_arr - t,
            "cannon_arrives_next": ws.is_cannon(k_arr),
            "dragon_spawn_in": dragon_in,
            "dragon_alive": dragon_in == 0.0,
            "dragon_is_elder": d["is_elder"],
            "dragon_epoch": d["epoch"],
            "dragons_ally": d["ally"],
            "dragons_enemy": d["enemy"],
            "soul_team": d["soul_team"],
            "baron_spawn_in": baron_in,
            "baron_alive": baron_in == 0.0,
            "baron_epoch": b["epoch"],
            "herald_spawn_in": herald_in,
            "herald_alive": herald_in == 0.0,
            "grubs_spawn_in": _remaining(g["next_spawn"], t),
            "grubs_remaining": g["remaining"],
            "atakhan_spawn_in": atakhan_in,
            "atakhan_alive": atakhan_in == 0.0,
        }

    def summary(self, state: GameState) -> dict:
        """LLM 도구 ``get_timers`` 용 요약(초 단위 + mm:ss 문자열, 검증 여부 포함)."""
        v = self.variables(state)
        keys = ("dragon_spawn_in", "baron_spawn_in", "herald_spawn_in", "grubs_spawn_in",
                "atakhan_spawn_in", "next_wave_in", "next_cannon_wave_in")
        out = {k: {"seconds": v[k], "mmss": fmt_mmss(v[k])} for k in keys}
        out["cannon_wave_next"] = v["cannon_wave_next"]
        out["waves_until_cannon"] = v["waves_until_cannon"]
        out["dragon_is_elder"] = v["dragon_is_elder"]
        out["patch_verified"] = self.timings.get("patch_verified", False)
        return out

    def on_state(self, state: GameState) -> list:
        """이벤트 버스 구독 인터페이스. 타이머 자체는 알림을 내지 않는다(규칙 엔진이 낸다)."""
        return []


def fmt_mmss(seconds: Optional[float]) -> Optional[str]:
    """초 → "m:ss" 문자열(None 은 None)."""
    if seconds is None:
        return None
    s = max(0, int(round(seconds)))
    return f"{s // 60}:{s % 60:02d}"

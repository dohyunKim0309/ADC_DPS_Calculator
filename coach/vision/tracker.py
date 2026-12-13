"""미니맵 검출의 시간축 추적 → 규칙 변수 + Alert 형태 dict.

입력: `MinimapDetector.detect` 결과 목록 + 게임 시간(초). 출력:
- `variables(t)` : 규칙 엔진 화이트리스트 후보 변수. **프레임이 한 번도 없으면 전부 None**
  (vision 은 선택 기능 — 소비자는 None 을 '모름'으로 다룬다).
- `update(...)` 의 반환값: Alert 필드를 가진 plain dict 목록(source="vision").
  `to_alert(d)` 로 `coach.live.state.Alert` 를 지연 생성할 수 있다(필드 필터링).

알림 종류
1. ``enemy_jungle_my_side``  적 정글이 내 쪽 구역(아군 정글/아군 쪽 라인/아군 기지)에 보임.
2. ``enemy_jungle_to_bot``  적 정글 궤적이 봇 쪽으로 향함 [Experimental: 최근 궤적 직선 외삽].
3. ``possible_flash``  같은 챔피언이 ≤0.25s 간격 연속 프레임에서 ≥350 유닛 순간이동
   → **제안(suggestion)일 뿐** [Hypothesis]: 점멸(400)과 다른 돌진기·오식별을 구분하지 못한다.
   오식별을 줄이려고 **다음 프레임에서 새 위치가 다시 확인될 때** 내보낸다(최대 1프레임 지연).

적 정글 판정: 로스터의 position == "JUNGLE" 우선, 없으면 강타(SummonerSmite) 보유자.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

from .zones import bot_lane_anchor, zone_label, zone_of, zone_side


@dataclass
class TrackPoint:
    """한 번의 관측."""

    t: float
    x: float
    y: float
    zone: str
    confidence: float


@dataclass
class ChampTrack:
    """챔피언 하나의 추적 상태."""

    champion: str
    team: str                 # "ally" | "enemy" | "self"
    name: str = ""            # 표시명(한국어 등). 없으면 key
    position: str = ""        # "JUNGLE" 등
    history: deque = field(default_factory=lambda: deque(maxlen=64))

    @property
    def last(self) -> TrackPoint | None:
        return self.history[-1] if self.history else None


class MinimapTracker:
    """미니맵 추적기.

    Args:
        my_team: "ORDER" | "CHAOS" | None (구역 이름을 내 팀 기준으로 바꿀 때 사용).
        min_confidence: 이 미만 검출은 무시.
        missing_after: 이 시간(초) 이상 안 보인 적은 '실종'으로 본다.
        near_bot_radius: 봇 근처 판정 반경(맵 유닛).
        recent_window: '지금 보이는' 판정 창(초) — 최근 프레임 지연 흡수.
        flash_min_dist / flash_max_dt: 점멸 의심 순간이동 최소 거리 / 최대 프레임 간격.
        flash_teams: 점멸 제안을 낼 팀(기본 적만).
    """

    def __init__(self, my_team: str | None = None, *, min_confidence: float = 0.4,
                 missing_after: float = 3.0, near_bot_radius: float = 3500.0,
                 recent_window: float = 1.0, flash_min_dist: float = 350.0,
                 flash_max_dt: float = 0.25, flash_confirm_dist: float = 200.0,
                 flash_teams: tuple[str, ...] = ("enemy",), traj_window: float = 4.0,
                 traj_min_disp: float = 600.0, traj_min_cos: float = 0.75,
                 traj_max_dist: float = 7000.0):
        self.my_team = my_team
        self.min_confidence = min_confidence
        self.missing_after = missing_after
        self.near_bot_radius = near_bot_radius
        self.recent_window = recent_window
        self.flash_min_dist = flash_min_dist
        self.flash_max_dt = flash_max_dt
        self.flash_confirm_dist = flash_confirm_dist
        self.flash_teams = flash_teams
        self.traj_window = traj_window
        self.traj_min_disp = traj_min_disp
        self.traj_min_cos = traj_min_cos
        self.traj_max_dist = traj_max_dist
        self.tracks: dict[str, ChampTrack] = {}
        self.last_frame_t: float | None = None
        self.last_frame_count: dict[str, int] = {}
        self._pending_flash: dict[str, dict] = {}
        self._ejg_side_state: str | None = None
        self._ejg_bot_active = False

    # ── 로스터 ─────────────────────────────────────────────
    def set_roster(self, allies: list[str], enemies: list[str], me: str | None = None,
                   my_team: str | None = None, positions: dict[str, str] | None = None,
                   names: dict[str, str] | None = None, smite: set[str] | None = None) -> None:
        """챔피언 명단 설정. positions={key:"JUNGLE"...}, smite=강타 보유 키 집합(정글 판정 보조)."""
        if my_team:
            self.my_team = my_team
        positions = dict(positions or {})
        for k in smite or ():
            positions.setdefault(k, "JUNGLE")
        for team, keys in (("ally", allies), ("enemy", enemies), ("self", [me] if me else [])):
            for k in keys:
                tr = self.tracks.get(k) or ChampTrack(k, team)
                tr.team = team
                tr.position = positions.get(k, tr.position)
                tr.name = (names or {}).get(k, tr.name or k)
                self.tracks[k] = tr

    def set_roster_from_state(self, state) -> None:
        """GameState(덕 타이핑) 로 로스터 설정. 표시명=champion, 정글=position/강타."""
        allies, enemies, me, my_team = [], [], None, None
        positions, names, smite = {}, {}, set()
        for p in getattr(state, "players", ()):
            k = getattr(p, "champion_key", None) or getattr(p, "champion", None)
            if not k:
                continue
            names[k] = getattr(p, "champion", k) or k
            if getattr(p, "position", ""):
                positions[k] = p.position
            if "SummonerSmite" in tuple(getattr(p, "summoner_spells", ()) or ()):
                smite.add(k)
            if getattr(p, "is_me", False):
                me, my_team = k, getattr(p, "team", None)
            elif getattr(p, "is_ally", False):
                allies.append(k)
            else:
                enemies.append(k)
        # position 이 비어 있는 정글만 강타로 보충
        smite = {k for k in smite if not positions.get(k)}
        self.set_roster(allies, enemies, me, my_team, positions, names, smite)

    def _jungler(self, team: str) -> ChampTrack | None:
        for tr in self.tracks.values():
            if tr.team == team and tr.position == "JUNGLE":
                return tr
        return None

    # ── 갱신 ───────────────────────────────────────────────
    def update(self, detections: list[dict], t: float) -> list[dict]:
        """한 프레임의 검출을 반영하고 새 알림 dict 목록을 반환.

        Args:
            detections: `MinimapDetector.detect` 결과.
            t: 게임 시간(초). 단조 증가 가정.
        """
        alerts: list[dict] = []
        self.last_frame_t = t
        counts = {"ally": 0, "enemy": 0, "self": 0}
        seen = set()
        for d in detections:
            if d.get("confidence", 1.0) < self.min_confidence:
                continue
            k = d["champion"]
            if k in seen:
                continue
            seen.add(k)
            tr = self.tracks.get(k)
            if tr is None:
                tr = self.tracks[k] = ChampTrack(k, d.get("team", "enemy"), name=k)
            counts[tr.team] = counts.get(tr.team, 0) + 1
            x, y = float(d["x_map"]), float(d["y_map"])
            pt = TrackPoint(t, x, y, zone_of(x, y, self.my_team), float(d.get("confidence", 1.0)))
            alerts += self._flash_check(tr, pt)
            tr.history.append(pt)
        self.last_frame_count = counts
        alerts += self._jungle_alerts(t)
        return alerts

    def _flash_check(self, tr: ChampTrack, pt: TrackPoint) -> list[dict]:
        """점멸 의심 판정(확인 프레임 방식). 새 관측 pt 를 넣기 전에 호출."""
        out = []
        pend = self._pending_flash.pop(tr.champion, None)
        if pend is not None:
            if math.hypot(pt.x - pend["x"], pt.y - pend["y"]) <= self.flash_confirm_dist:
                conf = min(pend["confidence"], pt.confidence) * pend["shape"]
                if conf >= 0.3:
                    out.append(self._alert(
                        f"vision.flash.{tr.champion}",
                        f"{tr.name or tr.champion} 점멸 쓴 것 같습니다. 확인해 주세요.",
                        priority=2, t=pend["t"], ttl=6.0, dedupe_window=60.0,
                        kind="possible_flash", champion=tr.champion, team=tr.team,
                        confidence=round(conf, 3), suggestion=True,
                        jump_distance=round(pend["dist"], 1), from_zone=pend["from_zone"],
                        to_zone=pend["to_zone"]))
        last = tr.last
        if last is None or tr.team not in self.flash_teams:
            return out
        dt = pt.t - last.t
        dist = math.hypot(pt.x - last.x, pt.y - last.y)
        if 0 < dt <= self.flash_max_dt and dist >= self.flash_min_dist:
            self._pending_flash[tr.champion] = {
                "t": pt.t, "x": pt.x, "y": pt.y, "dist": dist,
                "confidence": min(last.confidence, pt.confidence),
                "shape": flash_shape_factor(dist), "from_zone": last.zone, "to_zone": pt.zone}
        return out

    def _jungle_alerts(self, t: float) -> list[dict]:
        out = []
        ej = self._jungler("enemy")
        if ej is None or ej.last is None or ej.last.t != t:
            return out
        pt = ej.last
        side = zone_side(pt.zone)
        if side == "ally" and self._ejg_side_state != pt.zone:
            out.append(self._alert(
                f"vision.ejg_my_side.{pt.zone}",
                f"적 정글 {ej.name or ej.champion}, {zone_label(pt.zone)}에서 보였습니다.",
                priority=1, t=t, ttl=6.0, kind="enemy_jungle_my_side", champion=ej.champion,
                zone=pt.zone, confidence=round(pt.confidence, 3)))
        self._ejg_side_state = pt.zone if side == "ally" else None
        heading = self.heading_to(ej, bot_lane_anchor(self.my_team), t)
        if heading and not self._ejg_bot_active:
            out.append(self._alert(
                "vision.ejg_to_bot", f"적 정글 {ej.name or ej.champion}이 봇 쪽으로 오고 있습니다.",
                priority=1, t=t, ttl=5.0, kind="enemy_jungle_to_bot", champion=ej.champion,
                zone=pt.zone, eta_s=heading["eta_s"], confidence=heading["confidence"]))
        self._ejg_bot_active = bool(heading)
        return out

    def heading_to(self, tr: ChampTrack, target: tuple[float, float], t: float) -> dict | None:
        """최근 traj_window 초 궤적이 target 쪽으로 향하는지 [Experimental].

        조건: 관측 ≥3, 순변위 ≥ traj_min_disp, 이동 방향과 target 방향의 cos ≥ traj_min_cos,
        현재 거리 ≤ traj_max_dist 이고 시작보다 가까워짐. 반환 {eta_s, confidence, distance} 또는 None.
        """
        pts = [p for p in tr.history if t - p.t <= self.traj_window]
        if len(pts) < 3:
            return None
        a, b = pts[0], pts[-1]
        vx, vy = b.x - a.x, b.y - a.y
        disp = math.hypot(vx, vy)
        if disp < self.traj_min_disp or b.t <= a.t:
            return None
        tx, ty = target[0] - b.x, target[1] - b.y
        dist = math.hypot(tx, ty)
        d0 = math.hypot(target[0] - a.x, target[1] - a.y)
        if dist > self.traj_max_dist or dist >= d0:
            return None
        cos = (vx * tx + vy * ty) / (disp * max(dist, 1e-6))
        if cos < self.traj_min_cos:
            return None
        speed = disp / (b.t - a.t)
        conf = min(1.0, (cos - self.traj_min_cos) / (1 - self.traj_min_cos) * 0.5 + 0.5) * \
            min(p.confidence for p in pts)
        return {"eta_s": round(dist / max(speed, 1.0), 1), "confidence": round(conf, 3),
                "distance": round(dist, 1)}

    # ── 조회 ───────────────────────────────────────────────
    def variables(self, t: float | None = None) -> dict:
        """규칙 엔진용 변수. 프레임이 없으면 모든 값 None.

        Keys:
            enemy_jungle_last_seen_zone (str|None), enemy_jungle_last_seen_zone_ko,
            enemy_jungle_seen_ago (초|None), ally_jungle_zone, my_zone,
            enemies_visible_count (최근 프레임), enemies_near_bot (최근 recent_window 내, 봇 반경),
            missing_enemies (list[str] — missing_after 이상 안 보인 적 키),
            vision_frame_age (마지막 프레임 이후 초).
        """
        keys = ("enemy_jungle_last_seen_zone", "enemy_jungle_last_seen_zone_ko", "enemy_jungle_seen_ago",
                "ally_jungle_zone", "my_zone", "enemies_visible_count", "enemies_near_bot",
                "missing_enemies", "vision_frame_age")
        out = dict.fromkeys(keys)
        if self.last_frame_t is None:
            return out
        now = self.last_frame_t if t is None else t
        out["vision_frame_age"] = round(now - self.last_frame_t, 3)
        ej = self._jungler("enemy")
        if ej and ej.last:
            out["enemy_jungle_last_seen_zone"] = ej.last.zone
            out["enemy_jungle_last_seen_zone_ko"] = zone_label(ej.last.zone)
            out["enemy_jungle_seen_ago"] = round(now - ej.last.t, 2)
        aj = self._jungler("ally")
        if aj and aj.last and now - aj.last.t <= self.missing_after:
            out["ally_jungle_zone"] = aj.last.zone
        me = next((tr for tr in self.tracks.values() if tr.team == "self"), None)
        if me and me.last and now - me.last.t <= self.missing_after:
            out["my_zone"] = me.last.zone
        out["enemies_visible_count"] = self.last_frame_count.get("enemy", 0)
        bx, by = bot_lane_anchor(self.my_team)
        enemies = [tr for tr in self.tracks.values() if tr.team == "enemy"]
        out["enemies_near_bot"] = sum(
            1 for tr in enemies if tr.last and now - tr.last.t <= self.recent_window
            and math.hypot(tr.last.x - bx, tr.last.y - by) <= self.near_bot_radius)
        out["missing_enemies"] = sorted(
            tr.champion for tr in enemies if tr.last is None or now - tr.last.t >= self.missing_after)
        return out

    def snapshot(self, t: float | None = None) -> dict:
        """LLM `get_minimap` 도구용 요약: 챔피언별 마지막 위치·구역·경과 시간 + variables."""
        now = self.last_frame_t if t is None else t
        champs = {}
        for k, tr in self.tracks.items():
            p = tr.last
            champs[k] = None if p is None or now is None else {
                "team": tr.team, "zone": p.zone, "zone_ko": zone_label(p.zone),
                "x": round(p.x), "y": round(p.y), "seen_ago": round(now - p.t, 2),
                "confidence": round(p.confidence, 2)}
        return {"champions": champs, "variables": self.variables(t)}

    # ── 알림 ───────────────────────────────────────────────
    @staticmethod
    def _alert(key: str, text: str, priority: int, t: float, ttl: float = 5.0,
               dedupe_window: float = 30.0, **extra) -> dict:
        d = {"key": key, "text": text, "priority": priority, "created_at": float(t), "ttl": ttl,
             "source": "vision", "interruptible": True, "dedupe_window": dedupe_window}
        d.update(extra)
        return d


def flash_shape_factor(dist: float) -> float:
    """순간이동 거리 → 점멸일 그럴듯함(0~1) [Hypothesis].

    점멸 사거리 400. 검출 오차(±~100)를 감안해 350~600 은 1.0, 600~900 선형 감소(0.4 까지),
    900 초과는 0.2(텔레포트/오식별 가능성이 더 큼).
    """
    if dist < 350:
        return 0.0
    if dist <= 600:
        return 1.0
    if dist <= 900:
        return 1.0 - 0.6 * (dist - 600) / 300
    return 0.2


def to_alert(d: dict):
    """Alert 형태 dict → `coach.live.state.Alert`(지연 import, 모르는 필드 제거)."""
    import dataclasses

    from coach.live.state import Alert

    names = {f.name for f in dataclasses.fields(Alert)}
    return Alert(**{k: v for k, v in d.items() if k in names})

"""미니맵 챔피언 검출기.

파이프라인
1. **팀 링 후보**: HSV 로 팀 색(아군 파랑 / 적 빨강 / 나 노랑) 마스크를 만들고, 예상 반지름의
   고리(annulus) 커널로 매치드 필터링한다. 점수 = 고리 위 마스크 비율 − 0.5 × 바로 바깥 띠 비율
   (꽉 찬 색 덩어리·큰 핑 링·미니언 점은 낮은 점수). 반지름은 ±tolerance 3단계 탐색.
   부분 겹침: 링이 일부 가려져도 비율이 임계(기본 0.33) 이상이면 후보로 남는다.
2. **식별**: 후보마다 링 안쪽 원 영역을 그 팀의 챔피언(최대 5명) 템플릿과 마스크 ZNCC
   (`cv2.matchTemplate(TM_CCOEFF_NORMED, mask)`, ±2px 위치 탐색) 로 비교.
3. **할당**: 후보×챔피언 점수 행렬에서 같은 챔피언이 두 번 나오지 않도록 비트마스크 DP 로
   총점(임계 초과분)의 최적 할당을 구한다(헝가리안과 같은 결과, n≤5 라 정확·고속).
4. **좌표**: 후보 중심(서브픽셀) → `coords.px_to_map`.

한계 [Experimental]
- 링 색 HSV·아이콘 크기 비율은 합성 기준 기본값 — 실제 화면 보정 필요(config.py).
- 카메라 박스 아래·핑 아래로 링이 크게 가려지면 놓친다. 세 개 이상 겹친 뭉치에서 맨 아래 아이콘은
  자주 놓친다(합성 벤치마크 recall 참조).
- 링이 없는 표시(사망 X 아이콘, 텔레포트 표시, 은신)는 다루지 않는다.
- 스킨 아이콘이 기본 아이콘과 다르면 식별 점수가 떨어진다(assets.py 의 skinID 메모 참조).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import HSVRange, VisionConfig
from .coords import px_to_map


@dataclass
class Candidate:
    """링 후보 하나(식별 전)."""

    team: str
    px: float
    py: float
    radius: float      # 외경 반지름 추정(px)
    ring_score: float
    scale_idx: int


def team_mask(hsv: np.ndarray, ranges: list[HSVRange]) -> np.ndarray:
    """HSV 이미지 → 팀 색 마스크(float32 0/1). h_lo>h_hi 면 0/179 경계 감싸기."""
    import cv2

    out = np.zeros(hsv.shape[:2], np.uint8)
    for r in ranges:
        if r.h_lo <= r.h_hi:
            m = cv2.inRange(hsv, (r.h_lo, r.s_lo, r.v_lo), (r.h_hi, r.s_hi, r.v_hi))
        else:
            m = cv2.inRange(hsv, (r.h_lo, r.s_lo, r.v_lo), (179, r.s_hi, r.v_hi)) | \
                cv2.inRange(hsv, (0, r.s_lo, r.v_lo), (r.h_hi, r.s_hi, r.v_hi))
        out |= m
    return (out > 0).astype(np.float32)


def _ring_kernels(R: float, ring_w: float):
    """외경 R·두께 ring_w 의 고리 커널과 바로 바깥 띠 커널(각각 합 1 로 정규화)."""
    half = int(np.ceil(R + 3))
    yy, xx = np.mgrid[-half:half + 1, -half:half + 1].astype(np.float32)
    rr = np.sqrt(xx ** 2 + yy ** 2)
    rc = R - ring_w / 2.0
    ring = (np.abs(rr - rc) <= ring_w / 2.0 + 0.35).astype(np.float32)
    outer = ((rr >= R + 0.8) & (rr <= R + 2.6)).astype(np.float32)
    return ring / ring.sum(), outer / max(outer.sum(), 1.0)


def _subpixel(resp: np.ndarray, y: int, x: int) -> tuple[float, float]:
    """3×3 포물선 맞춤으로 피크 위치 서브픽셀 보정. 반환 (dx, dy) ∈ [-0.5, 0.5]."""
    H, W = resp.shape
    if not (0 < x < W - 1 and 0 < y < H - 1):
        return 0.0, 0.0

    def para(a, b, c):
        den = a - 2 * b + c
        return 0.0 if abs(den) < 1e-9 else float(np.clip(0.5 * (a - c) / den, -0.5, 0.5))

    return para(resp[y, x - 1], resp[y, x], resp[y, x + 1]), para(resp[y - 1, x], resp[y, x], resp[y + 1, x])


def best_assignment(score: np.ndarray, threshold: float) -> list[tuple[int, int]]:
    """후보×챔피언 점수 행렬에서 중복 없는 최적 할당.

    목적: Σ (score − threshold) 최대(임계 이하 쌍은 할당 안 함). 챔피언 수 n ≤ ~10 가정의
    비트마스크 DP — O(m · 2^n · n). 헝가리안(선형 할당) + '할당 안 함' 옵션과 동치.

    Returns:
        [(candidate_idx, champion_idx), ...]
    """
    m, n = score.shape
    util = score - threshold
    NEG = -1e18
    full = 1 << n
    dp = np.full((m + 1, full), NEG)
    dp[0, 0] = 0.0
    choice = np.full((m + 1, full), -1, dtype=np.int64)  # -1=미할당, else 챔피언 idx
    for i in range(m):
        for mask in range(full):
            v = dp[i, mask]
            if v == NEG:
                continue
            if v > dp[i + 1, mask]:
                dp[i + 1, mask] = v
                choice[i + 1, mask] = -1
            for j in range(n):
                if mask & (1 << j) or util[i, j] <= 0:
                    continue
                nm = mask | (1 << j)
                nv = v + util[i, j]
                if nv > dp[i + 1, nm]:
                    dp[i + 1, nm] = nv
                    choice[i + 1, nm] = j
    mask = int(np.argmax(dp[m]))
    out = []
    for i in range(m, 0, -1):
        j = int(choice[i, mask])
        if j >= 0:
            out.append((i - 1, j))
            mask &= ~(1 << j)
    return out[::-1]


class MinimapDetector:
    """미니맵 BGR 이미지 → 챔피언 검출 목록.

    Args:
        assets: `assets.AssetStore`(템플릿 공급). ``icons`` 를 주면 생략 가능.
        config: VisionConfig.
        icons: {key: BGRA 아이콘} 직접 공급(테스트용, 네트워크 불필요).
        skins: {key: skinId} (선택, 스킨 아이콘 사용).
    """

    SCALES = (-1, 0, 1)  # 반지름 = R·(1 + s·tolerance)

    def __init__(self, assets=None, config: VisionConfig | None = None,
                 icons: dict[str, np.ndarray] | None = None, skins: dict[str, int] | None = None):
        self.assets = assets
        self.cfg = config or VisionConfig()
        self.icons = dict(icons or {})
        self.skins = skins or {}
        self._tpl_cache: dict[tuple[str, int], object] = {}
        self._kern_cache: dict[tuple[int, int], list] = {}

    # ── 템플릿 ─────────────────────────────────────────────
    def _icon(self, key: str) -> np.ndarray:
        if key not in self.icons:
            if self.assets is None:
                raise KeyError(f"no icon for {key!r} and no AssetStore")
            self.icons[key] = self.assets.champion_icon(key, self.skins.get(key))
        return self.icons[key]

    def _template(self, key: str, d_in: int):
        from .assets import make_template

        k = (key, d_in)
        if k not in self._tpl_cache:
            self._tpl_cache[k] = make_template(key, self._icon(key), d_in)
        return self._tpl_cache[k]

    def _radii(self, side: int) -> list[float]:
        R = self.cfg.icon_radius_px(side)
        return [R * (1 + s * self.cfg.radius_tolerance) for s in self.SCALES]

    def _ring_w(self, R: float) -> float:
        return max(1.6, R * self.cfg.ring_width_ratio)

    # ── 1단계: 링 후보 ──────────────────────────────────────
    def find_candidates(self, bgr: np.ndarray, teams=("ally", "enemy", "self")) -> list[Candidate]:
        """팀 색 링 매치드 필터 → 팀별 후보(NMS 적용)."""
        import cv2

        side = bgr.shape[1]
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        radii = self._radii(side)
        key = (side, bgr.shape[0])
        if key not in self._kern_cache:
            # 고리 − 0.5·바깥띠 는 선형이므로 커널 하나로 합쳐 filter2D 1회로 계산
            self._kern_cache[key] = [rk - 0.5 * ok for rk, ok in
                                     (_ring_kernels(R, self._ring_w(R)) for R in radii)]
        kernels = self._kern_cache[key]
        out: list[Candidate] = []
        for team in teams:
            mask = team_mask(hsv, self.cfg.ring_hsv[team])
            if mask.sum() < 4:
                continue
            stack = np.stack([cv2.filter2D(mask, cv2.CV_32F, k, borderType=cv2.BORDER_CONSTANT)
                              for k in kernels])
            best = stack.max(axis=0)
            arg = stack.argmax(axis=0)
            R0 = radii[1]
            nms = max(2.0, self.cfg.nms_ratio * R0)
            k = int(2 * np.floor(nms * 0.5) + 1)
            dil = cv2.dilate(best, np.ones((k, k), np.uint8))
            ys, xs = np.where((best >= dil - 1e-7) & (best >= self.cfg.min_ring_score))
            order = np.argsort(-best[ys, xs])
            kept: list[Candidate] = []
            for idx in order:
                y, x = int(ys[idx]), int(xs[idx])
                if any((c.px - x - 0.5) ** 2 + (c.py - y - 0.5) ** 2 < nms ** 2 for c in kept):
                    continue
                dx, dy = _subpixel(best, y, x)
                si = int(arg[y, x])
                kept.append(Candidate(team, x + 0.5 + dx, y + 0.5 + dy, radii[si], float(best[y, x]), si))
                if len(kept) >= self.cfg.max_candidates_per_team:
                    break
            out.extend(kept)
        return out

    # ── 2단계: 식별 점수 ────────────────────────────────────
    def id_scores(self, bgr: np.ndarray, cand: Candidate, keys: list[str], search: int = 2,
                  padded: np.ndarray | None = None, pad: int = 0) -> np.ndarray:
        """후보 하나 × 챔피언 목록의 마스크 ZNCC 최대값(±search px 위치 탐색).

        padded/pad: 호출자가 미리 만든 가장자리 복제 패딩 이미지(프레임당 1회 생성용).
        """
        import cv2

        R = cand.radius
        d_in = max(4, int(round(2 * (R - self._ring_w(R)) - 1)))
        half = d_in / 2.0
        x0 = int(round(cand.px - half)) - search
        y0 = int(round(cand.py - half)) - search
        size = d_in + 2 * search
        if padded is None or pad < size + 2:
            # 경계 밖은 가장자리 복제로 채운다(가장자리 아이콘)
            pad = size + 2
            padded = cv2.copyMakeBorder(bgr, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
        crop = padded[y0 + pad: y0 + pad + size, x0 + pad: x0 + pad + size].astype(np.float32)
        out = np.zeros(len(keys), np.float32)
        for j, k in enumerate(keys):
            t = self._template(k, d_in)
            m3 = np.repeat(t.mask[..., None].astype(np.float32), 3, axis=2)
            res = cv2.matchTemplate(crop, t.bgr, cv2.TM_CCOEFF_NORMED, mask=m3)
            res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
            out[j] = float(res.max())
        return out

    # ── 전체 ───────────────────────────────────────────────
    def detect(self, bgr: np.ndarray, allies: list[str], enemies: list[str], me: str | None = None,
               my_team: str | None = None) -> list[dict]:
        """미니맵 검출.

        Args:
            bgr: 미니맵 ROI(BGR uint8, 정사각형 권장).
            allies: 아군 챔피언 키(**나 제외**). enemies: 적 챔피언 키. me: 내 챔피언 키.
            my_team: "ORDER"|"CHAOS" (주면 결과에 절대 진영 ``side`` 추가).
        Returns:
            [{champion, team("ally"|"enemy"|"self"), side, x_map, y_map, confidence(0~1),
              px, py, radius, ring_score, id_score}] — 신뢰도 내림차순.
        """
        H, W = bgr.shape[:2]
        roster = {"ally": list(allies), "enemy": list(enemies), "self": [me] if me else []}
        teams = tuple(t for t in ("ally", "enemy", "self") if roster[t])
        import cv2

        cands = self.find_candidates(bgr, teams)
        pad = int(2 * self.cfg.icon_radius_px(W) * (1 + self.cfg.radius_tolerance)) + 8
        padded = cv2.copyMakeBorder(bgr, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
        results = []
        for team in teams:
            cs = [c for c in cands if c.team == team]
            keys = roster[team]
            if not cs:
                continue
            S = np.stack([self.id_scores(bgr, c, keys, padded=padded, pad=pad) for c in cs])
            for ci, kj in best_assignment(S, self.cfg.min_id_score):
                c = cs[ci]
                s = S[ci, kj]
                others = np.delete(S[ci], kj)
                margin = float(s - others.max()) if others.size else float(s)
                xm, ym = px_to_map(c.px, c.py, W, H)
                results.append({
                    "champion": keys[kj], "team": team,
                    "side": _side(team, my_team),
                    "x_map": float(xm), "y_map": float(ym),
                    "confidence": _confidence(s, c.ring_score, margin, self.cfg.min_id_score),
                    "px": float(c.px), "py": float(c.py), "radius": float(c.radius),
                    "ring_score": float(c.ring_score), "id_score": float(s),
                })
        results.sort(key=lambda d: -d["confidence"])
        return results

    def detect_state(self, bgr: np.ndarray, state) -> list[dict]:
        """GameState(coach.live.state) 로부터 로스터를 꺼내 `detect` 호출(덕 타이핑, import 불필요)."""
        allies, enemies, me, my_team = roster_from_state(state)
        return self.detect(bgr, allies, enemies, me, my_team)


def roster_from_state(state) -> tuple[list[str], list[str], str | None, str | None]:
    """GameState → (아군 키[나 제외], 적 키, 내 키, 내 진영). champion_key 가 None 이면 champion 사용."""
    allies, enemies, me, my_team = [], [], None, None
    for p in getattr(state, "players", ()):
        key = getattr(p, "champion_key", None) or getattr(p, "champion", None)
        if not key:
            continue
        if getattr(p, "is_me", False):
            me, my_team = key, getattr(p, "team", None)
        elif getattr(p, "is_ally", False):
            allies.append(key)
        else:
            enemies.append(key)
    return allies, enemies, me, my_team


def _side(team: str, my_team: str | None) -> str | None:
    if my_team not in ("ORDER", "CHAOS"):
        return None
    other = "CHAOS" if my_team == "ORDER" else "ORDER"
    return my_team if team in ("ally", "self") else other


def _confidence(id_score: float, ring_score: float, margin: float, thr: float) -> float:
    """검출 신뢰도(0~1) [Experimental 휴리스틱].

    0.5·식별점수(임계~1 정규화) + 0.25·링점수(0.8 에서 포화) + 0.25·2위와의 차(0.3 에서 포화).
    확률로 보정된 값이 아니다 — 실제 스크린샷 라벨로 보정 곡선을 맞춰야 한다.
    """
    a = np.clip((id_score - thr) / max(1e-6, 1 - thr), 0, 1)
    b = np.clip(ring_score / 0.8, 0, 1)
    c = np.clip(margin / 0.3, 0, 1)
    return float(0.5 * a + 0.25 * b + 0.25 * c)

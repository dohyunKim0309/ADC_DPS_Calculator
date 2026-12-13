"""vision 조정 파라미터(팀 링 색, 아이콘 크기, 검출 임계값).

모든 값은 **합성 미니맵 기준으로 정한 기본값**이고, 실제 게임 화면에서는 사용자 스크린샷으로
보정해야 한다. 특히 링 색 HSV 범위는 [Hypothesis] — 클라이언트 색약 모드·HUD 스킨·HDR/감마에 따라
달라진다. ``VisionConfig.from_dict`` 로 YAML/JSON 오버라이드를 받는다.

HSV 는 OpenCV 규약(H 0~179, S 0~255, V 0~255).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

# 팀 라벨: ally(아군, 나 제외) / enemy(적) / self(나)
TEAMS = ("ally", "enemy", "self")


@dataclass
class HSVRange:
    """HSV 범위 하나. h_lo > h_hi 이면 0/179 경계를 감싸는 범위(빨강)로 해석한다."""

    h_lo: int
    h_hi: int
    s_lo: int = 120
    s_hi: int = 255
    v_lo: int = 110
    v_hi: int = 255


def _default_ring_hsv() -> dict[str, list[HSVRange]]:
    # [Hypothesis] 인게임 링 색: 아군 파랑, 적 빨강, 나 노랑/금색.
    # 협곡 강(river)은 청록(H≈90~100)이라 아군 파랑(H≈103~125)과 겹치지 않게 하한을 잡았다.
    return {
        "ally": [HSVRange(103, 125, 140, 255, 120, 255)],
        "enemy": [HSVRange(172, 8, 150, 255, 120, 255)],
        "self": [HSVRange(20, 35, 140, 255, 150, 255)],
    }


@dataclass
class VisionConfig:
    """검출기·합성기 공용 설정.

    Attributes:
        ring_hsv: 팀별 링 색 HSV 범위 목록.
        icon_diameter_ratio: 챔피언 아이콘 **외경**(링 포함) / 미니맵 한 변. [Hypothesis] 0.085
            (1080p·기본 미니맵 크기에서 아이콘 ≈ 24px 추정). 보정 필요.
        ring_width_ratio: 링 두께 / 아이콘 외경 반지름. [Hypothesis]
        radius_tolerance: 반지름 탐색 폭(±비율).
        min_ring_score: 링 매치드 필터 최소 점수(링 위 마스크 비율 − 바깥 띠 패널티).
        min_id_score: 템플릿 정규화 상관 최소값(이보다 낮으면 '미확인'으로 버림).
        nms_ratio: 같은 팀 후보 간 최소 중심 거리 / 외경 반지름.
        max_candidates_per_team: 팀당 후보 상한(할당 DP 비용 제한).
    """

    ring_hsv: dict[str, list[HSVRange]] = field(default_factory=_default_ring_hsv)
    icon_diameter_ratio: float = 0.085
    ring_width_ratio: float = 0.14
    radius_tolerance: float = 0.12
    min_ring_score: float = 0.33
    min_id_score: float = 0.35
    nms_ratio: float = 0.75
    max_candidates_per_team: int = 9

    def icon_radius_px(self, minimap_side: int) -> float:
        """미니맵 한 변 길이(px) → 예상 아이콘 외경 반지름(px)."""
        return 0.5 * self.icon_diameter_ratio * minimap_side

    def to_dict(self) -> dict:
        """JSON 직렬화용 dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "VisionConfig":
        """dict(예: YAML 로드 결과) → VisionConfig. 누락 키는 기본값."""
        d = dict(d or {})
        rh = d.pop("ring_hsv", None)
        cfg = cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        if rh:
            merged = _default_ring_hsv()
            for team, ranges in rh.items():
                merged[team] = [r if isinstance(r, HSVRange) else HSVRange(**r) for r in ranges]
            cfg.ring_hsv = merged
        return cfg

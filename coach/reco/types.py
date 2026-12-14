"""추천기(reco) 공용 데이터 타입 — DESIGN.md §4 계약.

`Recommendation` 은 DESIGN §4 의 필드를 그대로 앞에 두고, 계약 밖 보조 필드는
**기본값이 있는 뒤쪽 필드**로만 덧붙였다(기존 생성자 호출과 호환).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

# 표시 태그(DESIGN §4). 문자열을 흩뿌리지 않도록 상수로 둔다.
TAG_APPROX = "[근사]"       # 모델 밖 아이템/룬을 스탯만으로 근사
TAG_ASSUME = "[가정]"       # 저장소 가정(윤탈 치확, 스킬 오더 등)을 썼다
TAG_PARTIAL = "[partial]"   # 시간 예산 초과 — 미래 가치(score) 일부 생략
TAG_UNSUPPORTED = "[미지원]"  # 모델 밖 챔피언
# 엔진이 모르는 챔피언 — OP.GG 빌드 순서로 고른 추천(coach.reco.stats_fallback). DPS 계산 아님(mDPG·score 없음).
TAG_STATS = "[통계]"


@dataclass(frozen=True)
class Recommendation:
    """구매 추천 한 줄 (DESIGN §4 계약 + 뒤쪽 보조 필드).

    target_item_id: 목표 완성템 DDragon id(StaticData 가 없으면 -1).
    buy_now_ids:    지금 살 하위템/완성템 DDragon id(빈 튜플 = 저축). StaticData 없으면 -1 들.
    buy_now_cost:   지금 실제로 낼 골드(보유 하위템 반영, 도란 판매 환급은 빼기 전 금액).
    gold_after:     구매 후 남는 골드(도란 판매 환급 포함).
    mdpg_now:       목표 x 를 **지금 완성했다고 볼 때**의 마지널 DPG
                    = (D(S+x) − D(S)) / (완성까지 낼 골드/1000). "mdpg" 순위 규칙의 1차 지표
                    (유나라 기본은 score 단일 — recommender.resolve_rank_by).
    score:          receding.score_combo 규약의 할인 합 = h(x) + √γ·m_full(x) + γ·V(S+x).
    dps_now/dps_after: 대표 타깃 가중 DPS — 현재 / buy_now 구매 직후.
    per_target:     대표 타깃 라벨 → x 완성 시 ΔDPS%.
    defense:        방어 열(Δ생존시간/1000g 등). 점수와 합치지 않는다.
    tags/reason:    표시 태그, 한국어 한 줄 근거.
    """

    target_item_id: int
    target_name: str
    buy_now_ids: tuple[int, ...]
    buy_now_cost: int
    gold_after: int
    mdpg_now: float
    score: float
    dps_now: float
    dps_after: float
    per_target: dict[str, float]
    defense: dict | None
    tags: tuple[str, ...]
    reason: str
    # ── 계약 밖 보조 필드(기본값 있음) ─────────────────────────────────
    target_key: str = ""                       # adc_sim ITEMS 키
    buy_now_names: tuple[str, ...] = ()        # buy_now 를 사람이 읽는 이름(카탈로그명/ITEMS 키)
    sell_ids: tuple[int, ...] = ()             # 같이 팔 아이템(도란) DDragon id
    step_mdpg: float = 0.0                     # buy_now 한 스텝의 마지널 DPG
    stale: bool = False                        # 통계 추천([통계])이 지난 패치 캐시 자료로 만든 것(오버레이 buy.stale)


@dataclass(frozen=True)
class TargetSpec:
    """대표 타깃 하나 — 엔진 `Target` 을 만들 재료 + 혼합 가중.

    bonus_hp 가 None 이면 저장소 규약 max(0, hp − 1600) 을 쓴다.
    """

    label: str
    hp: float
    armor: float
    mr: float
    weight: float = 1.0
    bonus_hp: float | None = None
    champion: str = ""
    stale: bool = False      # 적 아이템이 오래 안 바뀜(안개 속 마지막 관측값일 수 있음) [미확인]


@dataclass(frozen=True)
class RecoInput:
    """추천기 입력 — GameState 와 독립(테스트에서 adc_sim 키로 직접 만든다).

    champion_key:   DDragon 챔피언 id(예 "KaiSa", "KogMaw").
    completed:      보유 완성템 ITEMS 키(구매 순서; 도란·신발 제외).
    components:     보유 하위템 ITEM_CATALOG 이름(모델 밖 완성템도 여기에 이름으로 — 스탯 근사).
    doran_key/boots_key: 보유 도란·신발 ITEMS 키(없으면 None).
    other_slots:    물약·와드 등 칸을 차지하는 기타 아이템 수(장신구 제외).
    abilities:      {"Q":lvl,...}. None 이면 챔피언 기본 스킬 오더로 계산 [가정].
    keystone:       라이브 키스톤 이름/ID 문자열(예 "치명적 속도", "8008").
    sub_rune:       보조 룬 클래스 이름("CutDown"/"CoupDeGrace"/None). 기본 CutDown [가정].
    purchase_times: ITEMS 키 → 구매 게임 시각(초). 윤탈 스택 추정용.
    enemies:        적 dict 들 {champion, role, hp, armor, mr, bonus_hp?, ad_gold, ap_gold}.
    quest_boots_slot: 26.1 원딜 역할 퀘스트 완료(신발이 퀘스트 칸으로 → 일반 6칸 + 신발).
                    None 이면 RecoConfig.quest_boots_slot 규칙(auto: 시각 기준 추정) [가정].
    extras:         어댑터 extras(shard_as, shard_ad, rune_as_bonus, target_count …).
    """

    champion_key: str
    level: int
    gold: float
    game_time: float = 0.0
    completed: tuple[str, ...] = ()
    components: tuple[str, ...] = ()
    doran_key: str | None = None
    boots_key: str | None = None
    other_slots: int = 0
    abilities: Mapping[str, int] | None = None
    keystone: str | None = None
    sub_rune: str | None = "CutDown"
    purchase_times: Mapping[str, float] | None = None
    enemies: tuple[Mapping, ...] = ()
    extras: Mapping[str, object] = field(default_factory=dict)
    quest_boots_slot: bool | None = None

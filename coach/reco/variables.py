# -*- coding: utf-8 -*-
"""추천 결과(list[Recommendation]) → 규칙 엔진 변수(dict).

규칙 엔진(`coach.live.rules`)은 reco 를 직접 부르지 않는다. 앱이 워커의 최신 결과를 이 함수로
변수화해서 `RuleEngine.on_state(state, extra=...)` 에 넘긴다. 그래서 "완성템 골드가 모였다",
"죽은 동안 이 하위템을 사라" 같은 알림을 rules.yaml 에서 문구·조건으로 자유롭게 바꿀 수 있다.
"""
from __future__ import annotations

from typing import Optional, Sequence

#: 이 모듈이 채우는 변수 이름과 설명(규칙 엔진 화이트리스트에 등록된다).
RECO_VARIABLES = {
    "gold_to_next_item": "1순위 목표 완성템까지 더 필요한 골드(reco)",
    "can_afford_component": "1순위 추천의 '지금 살 것'이 있고 살 수 있음(reco)",
    "can_complete_item": "1순위 목표 완성템을 지금 완성할 수 있음(reco)",
    "reco_target_name": "1순위 목표 완성템 이름(reco)",
    "reco_buy_now_name": "지금 살 것 이름(여러 개면 ' + ' 로 연결, reco)",
    "reco_buy_now_cost": "지금 살 것의 상점 지불액(reco)",
    "reco_age": "추천을 계산한 게임 시각으로부터 지난 초(reco)",
}


def empty_variables() -> dict:
    """추천 결과가 없을 때의 기본값(조건은 거짓으로 평가되도록 False/None)."""
    return {
        "gold_to_next_item": None,
        "can_afford_component": False,
        "can_complete_item": False,
        "reco_target_name": None,
        "reco_buy_now_name": None,
        "reco_buy_now_cost": None,
        "reco_age": None,
    }


def rule_variables(recs: Optional[Sequence], gold: Optional[float],
                   computed_at: Optional[float] = None, now: Optional[float] = None) -> dict:
    """1순위 추천을 규칙 변수로 바꾼다.

    recs        : 순위대로 정렬된 Recommendation 목록(없거나 비면 기본값).
    gold        : 현재 골드(완성까지 남은 골드 계산용). None 이면 gold_to_next_item 은 None.
    computed_at : 추천을 계산할 때의 게임 시각(있으면 reco_age 계산).
    now         : 현재 게임 시각.

    완성 판정: buy_now_ids 에 목표 완성템 id 가 들어 있으면 지금 완성할 수 있다고 본다.
    남은 골드: 지금 살 것을 산 뒤 남는 골드가 아니라 "목표 완성까지 부족한 골드"이며,
    buy_now 가 완성템이면 0 이다. 부분 구매 단계에서는 buy_now_cost 와 gold 의 차이로 근사한다 [근사].
    """
    v = empty_variables()
    if not recs:
        return v
    top = recs[0]
    tags = tuple(getattr(top, "tags", ()) or ())
    if "[미지원]" in tags:
        return v
    names = tuple(getattr(top, "buy_now_names", ()) or ())
    buy_ids = tuple(getattr(top, "buy_now_ids", ()) or ())
    target_id = getattr(top, "target_item_id", None)
    cost = int(getattr(top, "buy_now_cost", 0) or 0)
    v["reco_target_name"] = getattr(top, "target_name", None) or None
    v["can_complete_item"] = bool(buy_ids) and target_id is not None and target_id in buy_ids
    v["can_afford_component"] = bool(buy_ids) and (gold is None or cost <= float(gold) + 1e-6)
    if buy_ids:
        v["reco_buy_now_name"] = " + ".join(names) if names else v["reco_target_name"]
        v["reco_buy_now_cost"] = cost
    if gold is not None:
        if v["can_complete_item"]:
            v["gold_to_next_item"] = 0
        else:
            # 저축 권고(buy_now 비어 있음)면 reason 에 완성까지 상점가가 있지만 구조화돼 있지 않다.
            # gold_after 가 음수가 될 수 없으므로, 남은 골드는 "지금 살 것"을 기준으로 근사한다.
            v["gold_to_next_item"] = max(0, cost - int(gold)) if buy_ids else None
    if computed_at is not None and now is not None:
        v["reco_age"] = max(0.0, float(now) - float(computed_at))
    return v

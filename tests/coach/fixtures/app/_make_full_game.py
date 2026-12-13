# -*- coding: utf-8 -*-
"""합성 풀게임 리플레이 생성기 — 카이사 원딜 0:30~24:00, 5초 간격.

실제 게임 없이 코치 전체(타이머·규칙·추천·킬각·스펠·에이전트)를 끝까지 돌려 보기 위한 픽스처다.
템플릿은 ``fixtures/live/allgamedata_mid_1400.json``(나 = 카이사, ORDER 바텀).
시나리오(전부 각본이며 실제 게임 기록이 아니다):

- 골드: 1:30 부터 초당 약 7.5G(CS·패시브 근사) + 킬 300G. 시작 500G 로 도란검+물약.
- 구매(귀환 시각 고정): 6:10 곡궁, 9:40 구인수 완성 + 광전사, 14:20 곡괭이(무한 대검 하위),
  19:10 무한 대검 완성. 귀환 시각에는 체력을 회복한다.
- 오브젝트: 5:20 아군 용(화염), 11:20 적 용(대지), 17:00 아군 용(바람). 유충 8:30 처치.
- 나: 4:05 첫 킬, 15:30 사망(부활 25초), 체력은 교전 구간에서 출렁인다.
- 적 성장: 다리우스는 방어 아이템, 제드는 치명타 아이템을 산다(아이템 id 는 정적 데이터에서 이름으로 찾는다).

생성: ``python3 tests/coach/fixtures/app/_make_full_game.py`` → full_game_kaisa.jsonl.gz
"""
import copy
import sys
import gzip
import json
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[3]))  # repo 루트(coach 패키지) — 스크립트로 직접 실행할 때
TEMPLATE = HERE.parent / "live" / "allgamedata_mid_1400.json"
OUT = HERE / "full_game_kaisa.jsonl.gz"


def _ids():
    """이름 → DDragon id (스냅샷 기준). 테스트 픽스처가 패치마다 안 깨지도록 이름으로 찾는다."""
    from coach.data.static import StaticData
    sd = StaticData.load(allow_fetch=False)
    get = lambda n: sd.item_by_name(n).id  # noqa: E731
    return {
        "doran": get("도란의 검"), "pot": get("체력 물약"), "ward": get("투명 와드"),
        "bow": get("곡궁"), "guinsoo": get("구인수의 격노검"), "berserker": get("광전사의 군화"),
        "pickaxe": get("곡괭이"), "ie": get("무한의 대검"), "boots": get("장화"),
        "plate": get("쇠사슬 조끼"), "sunfire": get("태양불꽃 방패"), "tabis": get("판금 장화"),
        "bf": get("B. F. 대검"), "collector": get("징수의 총"),
    }


def _items(ids, keys):
    return [{"itemID": ids[k], "displayName": k, "count": 1, "slot": i, "canUse": False,
             "consumable": False, "price": 0, "rawDescription": "", "rawDisplayName": ""}
            for i, k in enumerate(keys)]


def _level(t):
    """게임 시각 → 대략적 레벨(원딜 평균 곡선 근사)."""
    table = [(0, 1), (100, 2), (160, 3), (230, 4), (300, 5), (370, 6), (450, 7), (530, 8), (610, 9),
             (700, 10), (790, 11), (880, 12), (980, 13), (1080, 14), (1180, 15), (1290, 16)]
    lv = 1
    for at, l in table:
        if t >= at:
            lv = l
    return lv


def build():
    """스냅샷 리스트를 만든다(각 원소는 allgamedata dict)."""
    base = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    ids = _ids()
    # 내 아이템 상태 전이(귀환 시각 → 보유 목록, 지출)
    my_plan = [
        (0, ["doran", "pot"], 450),
        (370, ["doran", "bow", "boots"], 1000 + 300),
        (580, ["doran", "guinsoo", "berserker"], 3000 - 1000 + 1000 - 300),
        (860, ["guinsoo", "berserker", "pickaxe"], 875),
        (1150, ["guinsoo", "berserker", "ie"], 3450 - 875),
    ]
    enemy_plan = {  # championName(ko) → [(시각, 아이템 키 목록)]
        "다리우스": [(0, ["doran"]), (500, ["plate", "boots"]), (900, ["sunfire", "tabis"])],
        "제드": [(0, ["doran"]), (600, ["bf"]), (1000, ["collector"])],
    }
    events_all = [
        {"EventID": 0, "EventName": "GameStart", "EventTime": 0.03},
        {"EventID": 1, "EventName": "MinionsSpawning", "EventTime": 30.02},
        {"EventID": 2, "EventName": "FirstBlood", "EventTime": 245.1, "Recipient": "나원딜"},
        {"EventID": 3, "EventName": "ChampionKill", "EventTime": 245.1, "KillerName": "나원딜",
         "VictimName": "적원딜", "Assisters": ["서포터"]},
        {"EventID": 4, "EventName": "DragonKill", "EventTime": 320.0, "DragonType": "Fire",
         "KillerName": "정글러", "Stolen": "False", "Assisters": []},
        {"EventID": 5, "EventName": "HordeKill", "EventTime": 510.0, "KillerName": "정글러",
         "Stolen": "False", "Assisters": []},
        {"EventID": 6, "EventName": "DragonKill", "EventTime": 680.0, "DragonType": "Earth",
         "KillerName": "적정글", "Stolen": "False", "Assisters": []},
        {"EventID": 7, "EventName": "ChampionKill", "EventTime": 930.0, "KillerName": "적미드",
         "VictimName": "나원딜", "Assisters": ["적정글"]},
        {"EventID": 8, "EventName": "DragonKill", "EventTime": 1020.0, "DragonType": "Air",
         "KillerName": "정글러", "Stolen": "False", "Assisters": []},
    ]
    snaps = []
    gold = 500.0
    plan_i = 0
    owned = []
    t = 30.0
    while t <= 1440.0:
        d = copy.deepcopy(base)
        # 골드: 90초부터 수입, 첫 킬 +300
        if t >= 90:
            gold += 7.5 * 5
        if abs(t - 245) < 2.5:
            gold += 300
        while plan_i < len(my_plan) and t >= my_plan[plan_i][0]:
            _, owned, spend = my_plan[plan_i]
            gold -= spend
            plan_i += 1
        gold = max(gold, 0.0)
        dead = 930 <= t < 955
        lv = _level(t)
        # 체력: 교전 구간(4:00 전후, 15:20~15:30)에서 깎이고, 귀환 직후 회복
        hp_max = 640 + 102 * (lv - 1)
        hp = hp_max
        if 230 <= t <= 250:
            hp = hp_max * 0.35
        if 915 <= t < 930:
            hp = hp_max * (0.6 - (t - 915) / 30)
        if dead:
            hp = 0.0
        a = d["activePlayer"]
        a["currentGold"] = round(gold, 1)
        a["level"] = lv
        a["championStats"]["currentHealth"] = round(hp, 1)
        a["championStats"]["maxHealth"] = round(hp_max, 1)
        for p in d["allPlayers"]:
            p["level"] = max(1, lv + (1 if p["position"] == "MIDDLE" else 0) - (1 if p["position"] == "UTILITY" else 0))
            if p["championName"] == "카이사":
                p["items"] = _items(ids, owned)
                p["isDead"] = dead
                p["respawnTimer"] = max(0.0, 955 - t) if dead else 0.0
            elif p["championName"] in enemy_plan:
                keys = [k for at, k in enemy_plan[p["championName"]] if t >= at][-1]
                p["items"] = _items(ids, keys)
        d["events"]["Events"] = [e for e in events_all if e["EventTime"] <= t]
        d["gameData"]["gameTime"] = float(t)
        snaps.append(d)
        t += 5.0
    return snaps


def main():
    """픽스처 파일을 쓴다(recorder 포맷: {v, wall_time, game_time, data} JSONL, gzip)."""
    snaps = build()
    with gzip.open(OUT, "wt", encoding="utf-8") as f:
        for i, d in enumerate(snaps):
            f.write(json.dumps({"v": 1, "wall_time": float(i) * 5.0, "game_time": d["gameData"]["gameTime"],
                                "data": d}, ensure_ascii=False) + "\n")
    print(f"{OUT} ({len(snaps)} snapshots, {OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()

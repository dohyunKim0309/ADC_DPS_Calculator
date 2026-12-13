"""Generate tests/coach/fixtures/live/* (authored synthetic allgamedata snapshots)."""
import copy, json, gzip, sys
from pathlib import Path
OUT = Path(sys.argv[1])

SPELL = {"SummonerFlash": "점멸", "SummonerHeal": "회복", "SummonerTeleport": "순간이동",
         "SummonerDot": "점화", "SummonerSmite": "강타", "SummonerBarrier": "방어막", "SummonerExhaust": "탈진"}
def sp(key):
    raw = key if key != "SummonerSmite" else "S5_SummonerSmitePlayerGanker"
    return {"displayName": SPELL[key], "rawDescription": f"GeneratedTip_SummonerSpell_{raw}_Description",
            "rawDisplayName": f"GeneratedTip_SummonerSpell_{raw}_DisplayName"}

TREES = {"정밀": 8000, "지배": 8100, "마법": 8200, "영감": 8300, "결의": 8400}
def player(name, tag, champ_ko, champ_key, team, pos, level, items, spells, keystone, k=0, d=0, a=0, cs=0, dead=False, rt=0.0, trees=("정밀", "영감")):
    return {"championName": champ_ko, "rawChampionName": f"game_character_displayname_{champ_key}",
            "isBot": False, "isDead": dead,
            "items": [{"canUse": False, "consumable": False, "count": c, "displayName": n, "itemID": i,
                       "price": 0, "rawDescription": f"GeneratedTip_Item_{i}_Description",
                       "rawDisplayName": f"Item_{i}_Name", "slot": s} for (i, n, c, s) in items],
            "level": level, "position": pos, "rawSkinName": "", "respawnTimer": rt,
            "riotId": f"{name}#{tag}", "riotIdGameName": name, "riotIdTagLine": tag,
            "runes": {"keystone": {"displayName": keystone, "id": 0, "rawDescription": "", "rawDisplayName": ""},
                      "primaryRuneTree": {"displayName": trees[0], "id": TREES[trees[0]]}, "secondaryRuneTree": {"displayName": trees[1], "id": TREES[trees[1]]}},
            "scores": {"assists": a, "creepScore": cs, "deaths": d, "kills": k, "wardScore": 0.0},
            "skinID": 0, "summonerName": f"{name}#{tag}",
            "summonerSpells": {"summonerSpellOne": sp(spells[0]), "summonerSpellTwo": sp(spells[1])},
            "team": team}

def active(name, tag, level, gold, hp, maxhp, mana, maxmana, ab):
    return {"abilities": {"Passive": {"displayName": "두 번째 피부", "id": "KaisaPassive"},
                          "Q": {"abilityLevel": ab[0], "displayName": "이케시아 폭우", "id": "KaisaQ"},
                          "W": {"abilityLevel": ab[1], "displayName": "공허추적자", "id": "KaisaW"},
                          "E": {"abilityLevel": ab[2], "displayName": "고조", "id": "KaisaE"},
                          "R": {"abilityLevel": ab[3], "displayName": "사냥본능", "id": "KaisaR"}},
            "championStats": {"abilityHaste": 0.0, "abilityPower": 0.0, "armor": 30.0, "armorPenetrationFlat": 0.0,
                              "attackDamage": 70.0, "attackRange": 525.0, "attackSpeed": 0.8, "critChance": 0.0,
                              "critDamage": 175.0, "currentHealth": hp, "healthRegenRate": 1.0, "lifeSteal": 0.0,
                              "magicResist": 30.0, "maxHealth": maxhp, "moveSpeed": 330.0,
                              "resourceMax": maxmana, "resourceType": "MANA", "resourceValue": mana},
            "currentGold": gold,
            "fullRunes": {"keystone": {"displayName": "치명적 속도", "id": 8008},
                          "primaryRuneTree": {"displayName": "정밀", "id": 8000},
                          "secondaryRuneTree": {"displayName": "영감", "id": 8300},
                          "generalRunes": [], "statRunes": []},
            "level": level, "riotId": f"{name}#{tag}", "riotIdGameName": name, "riotIdTagLine": tag,
            "summonerName": f"{name}#{tag}", "teamRelativeColors": True}

DORAN = (1055, "도란의 검", 1, 0); POT = (2003, "체력 물약", 1, 1); WARD = (3340, "투명 와드", 1, 6)
DORAN_SH = (1054, "도란의 방패", 1, 0); DORAN_RING = (1056, "도란의 반지", 1, 0)
SUPP = (3865, "세계 지도집", 1, 0); SWEEP = (3364, "예언자의 렌즈", 1, 6)
JG = (1101, "바람돌이 새끼", 1, 0)
IONIAN = (3158, "명석함의 아이오니아 장화", 1, 1)

def roster(lv, early=True):
    """10 players: ORDER = me side."""
    def L(x): return lv + x
    o = [player("탑솔러", "KR1", "가렌", "Garen", "ORDER", "TOP", L(0), [DORAN_SH, POT, WARD], ["SummonerFlash", "SummonerTeleport"], "정복자", cs=30 if early else 120),
         player("정글러", "KR1", "리 신", "LeeSin", "ORDER", "JUNGLE", L(0), [JG, WARD], ["SummonerFlash", "SummonerSmite"], "정복자"),
         player("미드라이너", "KR1", "아리", "Ahri", "ORDER", "MIDDLE", L(1), [DORAN_RING, POT, WARD], ["SummonerFlash", "SummonerDot"], "감전"),
         player("나원딜", "KR1", "카이사", "Kaisa", "ORDER", "BOTTOM", L(0), [DORAN, POT, WARD], ["SummonerFlash", "SummonerHeal"], "치명적 속도", cs=28 if early else 110),
         player("서포터", "KR1", "노틸러스", "Nautilus", "ORDER", "UTILITY", L(-1), [SUPP, WARD], ["SummonerFlash", "SummonerDot"], "여진")]
    c = [player("적탑", "KR2", "다리우스", "Darius", "CHAOS", "TOP", L(0), [DORAN_SH, POT, WARD], ["SummonerFlash", "SummonerTeleport"], "정복자"),
         player("적정글", "KR2", "녹턴", "Nocturne", "CHAOS", "JUNGLE", L(0), [JG, WARD], ["SummonerFlash", "SummonerSmite"], "정복자"),
         player("적미드", "KR2", "제드", "Zed", "CHAOS", "MIDDLE", L(1), [DORAN, POT, WARD], ["SummonerFlash", "SummonerDot"], "감전"),
         player("적원딜", "KR2", "징크스", "Jinx", "CHAOS", "BOTTOM", L(0), [DORAN, POT, WARD], ["SummonerFlash", "SummonerBarrier"], "치명적 속도", trees=("정밀", "마법")),
         player("적서폿", "KR2", "쓰레쉬", "Thresh", "CHAOS", "UTILITY", L(-1), [SUPP, WARD], ["SummonerFlash", "SummonerExhaust"], "여진", trees=("결의", "영감"))]
    return o + c

def ev(i, name, t, **kw):
    d = {"EventID": i, "EventName": name, "EventTime": t}; d.update(kw); return d

# ── early 3:30 ──
early = {"activePlayer": active("나원딜", "KR1", 3, 412.0, 380.0, 690.0, 210.0, 400.0, (2, 1, 0, 0)),
         "allPlayers": roster(3),
         "events": {"Events": [ev(0, "GameStart", 0.03), ev(1, "MinionsSpawning", 30.02)]},
         "gameData": {"gameMode": "CLASSIC", "gameTime": 210.5, "mapName": "Map11", "mapNumber": 11, "mapTerrain": "Default"}}

# ── mid 14:00 with dragon kills ──
mid = copy.deepcopy(early)
mid["activePlayer"] = active("나원딜", "KR1", 10, 1180.0, 1150.0, 1520.0, 300.0, 700.0, (5, 2, 2, 1))
mid["allPlayers"] = roster(10, early=False)
# my items: berserker + kraken partial + doran
mid["allPlayers"][3]["items"] = [
    {"canUse": False, "consumable": False, "count": 1, "displayName": "크라켄 학살자", "itemID": 6672, "price": 0, "rawDescription": "", "rawDisplayName": "", "slot": 0},
    {"canUse": False, "consumable": False, "count": 1, "displayName": "광전사의 군화", "itemID": 3006, "price": 0, "rawDescription": "", "rawDisplayName": "", "slot": 1},
    {"canUse": False, "consumable": False, "count": 1, "displayName": "도란의 검", "itemID": 1055, "price": 0, "rawDescription": "", "rawDisplayName": "", "slot": 2},
    {"canUse": False, "consumable": False, "count": 1, "displayName": "투명 와드", "itemID": 3340, "price": 0, "rawDescription": "", "rawDisplayName": "", "slot": 6}]
# enemy support has ionian boots
mid["allPlayers"][9]["items"].append({"canUse": False, "consumable": False, "count": 1, "displayName": "명석함의 아이오니아 장화", "itemID": 3158, "price": 0, "rawDescription": "", "rawDisplayName": "", "slot": 1})
mid["allPlayers"][7]["isDead"] = True; mid["allPlayers"][7]["respawnTimer"] = 18.4
mid["events"] = {"Events": [
    ev(0, "GameStart", 0.03), ev(1, "MinionsSpawning", 30.02), ev(2, "FirstBlood", 245.1, Recipient="나원딜"),
    ev(3, "ChampionKill", 245.1, KillerName="나원딜", VictimName="적원딜", Assisters=["서포터"]),
    ev(4, "DragonKill", 371.2, DragonType="Fire", KillerName="정글러", Stolen="False", Assisters=["나원딜", "서포터"]),
    ev(5, "HordeKill", 400.0, KillerName="정글러", Stolen="False", Assisters=[]),
    ev(6, "HordeKill", 404.0, KillerName="정글러", Stolen="False", Assisters=[]),
    ev(7, "HordeKill", 409.5, KillerName="정글러", Stolen="False", Assisters=[]),
    ev(8, "DragonKill", 720.4, DragonType="Water", KillerName="적정글", Stolen="False", Assisters=["적원딜"]),
    ev(9, "TurretKilled", 790.0, TurretKilled="Turret_T2_R_03_A", KillerName="나원딜", Assisters=[]),
    ev(10, "ChampionKill", 832.0, KillerName="나원딜", VictimName="적원딜", Assisters=[]),
]}
mid["gameData"]["gameTime"] = 840.2

# ── spectator 26:00, no activePlayer; CHAOS got soul ──
spec = copy.deepcopy(mid)
del spec["activePlayer"]
spec["allPlayers"] = roster(15, early=False)
spec["events"] = {"Events": mid["events"]["Events"][:8] + [
    ev(8, "DragonKill", 720.4, DragonType="Water", KillerName="적정글", Stolen="False", Assisters=[]),
    ev(9, "DragonKill", 1020.9, DragonType="Earth", KillerName="적정글", Stolen="False", Assisters=[]),
    ev(10, "DragonKill", 1322.0, DragonType="Water", KillerName="적원딜", Stolen="False", Assisters=[]),
    ev(11, "DragonKill", 1625.0, DragonType="Water", KillerName="적정글", Stolen="False", Assisters=[]),
    ev(12, "HeraldKill", 930.0, KillerName="정글러", Stolen="False", Assisters=[]),
    ev(13, "BaronKill", 1520.0, KillerName="적정글", Stolen="False", Assisters=[]),
]}
spec["gameData"]["gameTime"] = 1680.0

# ── minimal loading-ish snapshot (missing most fields) ──
loading = {"gameData": {"gameTime": 0.0}}

OUT.mkdir(parents=True, exist_ok=True)
for name, d in [("allgamedata_early_0330.json", early), ("allgamedata_mid_1400.json", mid),
                ("allgamedata_spectator_2800.json", spec), ("allgamedata_minimal.json", loading)]:
    (OUT / name).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")

# ── replay: 230 → 262 s every 2 s (dragon_recall window at 240..255) ──
lines = []
for i, t in enumerate(range(230, 264, 2)):
    d = copy.deepcopy(early)
    d["gameData"]["gameTime"] = float(t) + 0.25
    d["activePlayer"]["currentGold"] = 300.0 + 1.6 * (t - 230)
    lines.append({"v": 1, "wall_time": 1765600000.0 + 2.0 * i, "game_time": float(t) + 0.25, "data": d})
with gzip.open(OUT / "replay_early_0350.jsonl.gz", "wt", encoding="utf-8") as fh:
    for l in lines:
        fh.write(json.dumps(l, ensure_ascii=False) + "\n")
print("ok", len(lines))

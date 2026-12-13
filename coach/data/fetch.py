"""DDragon/CDragon 패치 데이터 받기 + 커밋용 정규화 스냅샷 빌드.

두 단계로 나뉜다.

1. **원본 캐시**(`fetch_raw`): DDragon `item.json`·`championFull.json`·`champion.json`·
   `summoner.json`(ko_KR, en_US)과 CDragon `items.json`, 챔피언 bin 의 `CharacterRecords/Root`
   (공속 계수·성장치 교차검증용)를 `<repo>/coach_data/<version>/` 에 저장한다.
   위치는 환경변수 `LOLCOACH_DATA_DIR` 로 바꿀 수 있다. **생성물이라 git 제외 대상.**
2. **정규화 스냅샷**(`build_snapshot` / `write_snapshot`): 원본에서 필요한 필드만 뽑아
   `coach/data/snapshot/<version>.json`(+ `latest.json` 포인터)로 쓴다. 이 파일은 **커밋**되며,
   앱·테스트는 네트워크 없이 이것만 읽는다.

CLI:
    python3 -m coach.data.fetch [--version X]               # 원본만 캐시
    python3 -m coach.data.fetch --build-snapshot [--version X] [--no-cdragon]

아이템 스탯 정규화 규약(adc_sim `STAT_KEYS`/`CATALOG_STAT_KEYS` 단위에 맞춤):
  · DDragon `stats` 필드에는 치명타 피해·물리 관통·물리 관통력·스킬 가속·마법 관통·
    모든 피해 흡혈 등이 **없다**. 그래서 en_US 설명문의 `<stats>` 블록을 파싱해 정본으로 쓰고,
    DDragon `stats` 필드는 교차검증(불일치 기록)에만 쓴다.
  · %값은 소수(0.25)로, 단 `health_regen_percent`/`mana_regen_percent` 는 ITEM_CATALOG 처럼
    퍼센트 숫자(100)로 둔다. 스킬 가속은 adc_sim 관례대로 `cdr` 키(가속 수치 그대로).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DDRAGON = "https://ddragon.leagueoflegends.com"
CDRAGON = "https://raw.communitydragon.org"
LANGS = ("ko_KR", "en_US")

REPO_ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_DIR = Path(__file__).resolve().parent / "snapshot"
SNAPSHOT_FORMAT = 1

_HEADERS = {"User-Agent": "lolcoach-static-data/0.1"}


# ── 경로 ──────────────────────────────────────────────────────────────────
def data_dir() -> Path:
    """원본 캐시 루트. 환경변수 `LOLCOACH_DATA_DIR` 우선, 없으면 `<repo>/coach_data`."""
    env = os.environ.get("LOLCOACH_DATA_DIR")
    return Path(env).expanduser() if env else REPO_ROOT / "coach_data"


def raw_dir(version: str) -> Path:
    """버전별 원본 캐시 디렉터리 `<data_dir>/<version>/`."""
    return data_dir() / version


# ── HTTP ──────────────────────────────────────────────────────────────────
def _get(url: str, timeout: float = 60.0):
    """GET → `requests.Response`. 실패(4xx/5xx)면 예외. requests 는 지연 import(오프라인 경로 보호)."""
    import requests

    resp = requests.get(url, headers=_HEADERS, timeout=timeout)
    resp.raise_for_status()
    return resp


def latest_version() -> str:
    """DDragon `versions.json` 의 첫 항목(최신 패치)."""
    return _get(f"{DDRAGON}/api/versions.json").json()[0]


def cdragon_patch(version: str) -> str:
    """DDragon 버전 '16.24.1' → CDragon 패치 경로 '16.24'."""
    return ".".join(version.split(".")[:2])


def _download_json(url: str, dest: Path, force: bool = False):
    """url 의 JSON 을 dest 에 캐시(이미 있으면 재사용)하고 파싱 결과를 반환한다."""
    if dest.exists() and not force:
        return json.loads(dest.read_text(encoding="utf-8"))
    data = _get(url).json()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def _cdragon_root(alias: str, patch: str):
    """CDragon 챔피언 bin 에서 `CharacterRecords/Root` 레코드의 스탯 필드만 추려 반환.

    patch 경로가 없으면 'latest' 로 한 번 재시도한다. 둘 다 실패면 None.
    반환: (dict | None, 실제 사용한 패치 경로)
    """
    for p in (patch, "latest"):
        url = f"{CDRAGON}/{p}/game/data/characters/{alias}/{alias}.bin.json"
        try:
            data = _get(url, timeout=60).json()
        except Exception:  # noqa: BLE001 — 네트워크/404 모두 동일 처리(폴백)
            continue
        for key, rec in data.items():
            if key.endswith("/CharacterRecords/Root") and isinstance(rec, dict):
                keep = {k: v for k, v in rec.items()
                        if k.endswith("Modifiable") or k in ("baseMR", "mrPerLevel",
                                                               "primaryAbilityResource",
                                                               "critDamageMultiplier")}
                return keep, p
    return None, None


def fetch_raw(version: str | None = None, *, with_cdragon: bool = True, force: bool = False) -> Path:
    """버전의 원본 파일을 캐시에 받는다. 반환: 캐시 디렉터리.

    version=None 이면 DDragon 최신. with_cdragon=False 면 DDragon 만(오프라인 대체 경로 단순화용).
    """
    version = version or latest_version()
    out = raw_dir(version)
    out.mkdir(parents=True, exist_ok=True)
    for lang in LANGS:
        base = f"{DDRAGON}/cdn/{version}/data/{lang}"
        for name in ("item", "champion", "championFull", "summoner"):
            _download_json(f"{base}/{name}.json", out / f"{name}_{lang}.json", force)
    if with_cdragon:
        patch = cdragon_patch(version)
        _download_json(f"{CDRAGON}/{patch}/plugins/rcp-be-lol-game-data/global/default/v1/items.json",
                       out / "cdragon_items.json", force)
        roots_path = out / "cdragon_champion_roots.json"
        if force or not roots_path.exists():
            full = json.loads((out / "championFull_en_US.json").read_text(encoding="utf-8"))
            aliases = sorted(full["data"])
            with ThreadPoolExecutor(max_workers=12) as pool:
                results = list(pool.map(lambda a: _cdragon_root(a.lower(), patch), aliases))
            roots = {a: {"patch": p, "root": r} for a, (r, p) in zip(aliases, results) if r}
            roots_path.write_text(json.dumps(roots, ensure_ascii=False), encoding="utf-8")
    (out / "meta.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    return out


# ── 아이템 스탯 파싱 ──────────────────────────────────────────────────────
# (en_US 라벨, % 여부) → (정규화 키, 배율). 배율 0.01 = 퍼센트를 소수로.
_STAT_LABELS = {
    ("Attack Damage", False): ("ad", 1.0),
    ("Ability Power", False): ("ap", 1.0),
    ("Attack Speed", True): ("as", 0.01),
    ("Critical Strike Chance", True): ("crit", 0.01),
    ("Critical Strike Damage", True): ("add_crit_damage", 0.01),
    ("Armor Penetration", True): ("armor_pen_percent", 0.01),
    ("Lethality", False): ("lethality", 1.0),
    ("Magic Penetration", True): ("magic_pen_percent", 0.01),
    ("Magic Penetration", False): ("magic_pen_flat", 1.0),
    ("Ability Haste", False): ("cdr", 1.0),
    ("Cooldown Reduction", True): ("cooldown_reduction", 0.01),
    ("Mana", False): ("mana", 1.0),
    ("Armor", False): ("armor", 1.0),
    ("Magic Resist", False): ("mr", 1.0),
    ("Health", False): ("hp", 1.0),
    ("Move Speed", True): ("ms_percent", 0.01),
    ("Move Speed", False): ("ms", 1.0),
    ("Life Steal", True): ("lifesteal", 0.01),
    ("Omnivamp", True): ("omnivamp", 0.01),
    ("Tenacity", True): ("tenacity", 0.01),
    ("Base Health Regen", True): ("health_regen_percent", 1.0),
    ("Base Mana Regen", True): ("mana_regen_percent", 1.0),
    ("Mana Regen per 5 seconds", False): ("mana_regen", 1.0),
    ("Health Regen per 5 seconds", False): ("hp_regen", 1.0),
    ("Heal and Shield Power", True): ("heal_shield_power", 0.01),
    ("Gold Per 10 Seconds", False): ("gold_per_10", 1.0),
    ("Adaptive Force", False): ("adaptive_force", 1.0),
}

# DDragon `stats` 필드 → 정규화 키(교차검증용).
_DDRAGON_STAT_FIELDS = {
    "FlatPhysicalDamageMod": ("ad", 1.0),
    "FlatMagicDamageMod": ("ap", 1.0),
    "PercentAttackSpeedMod": ("as", 1.0),
    "FlatCritChanceMod": ("crit", 1.0),
    "FlatHPPoolMod": ("hp", 1.0),
    "FlatMPPoolMod": ("mana", 1.0),
    "FlatArmorMod": ("armor", 1.0),
    "FlatSpellBlockMod": ("mr", 1.0),
    "FlatMovementSpeedMod": ("ms", 1.0),
    "PercentMovementSpeedMod": ("ms_percent", 1.0),
    "PercentLifeStealMod": ("lifesteal", 1.0),
}

_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")


def parse_stats_block(description: str) -> tuple[dict, list]:
    """설명문 `<stats>…</stats>` 블록을 정규화 스탯 dict 로 파싱.

    반환: (stats, unknown_lines). 모르는 라벨은 버리지 않고 unknown_lines 로 돌려준다.
    """
    m = re.search(r"<stats>(.*?)</stats>", description or "", re.S)
    stats: dict[str, float] = {}
    unknown: list[str] = []
    if not m:
        return stats, unknown
    for part in re.split(r"<br\s*/?>", m.group(1)):
        text = re.sub(r"<[^>]+>", "", part).strip()
        if not text:
            continue
        num = _NUM.search(text)
        if not num:
            unknown.append(text)
            continue
        is_pct = "%" in text[num.end():num.end() + 2]
        label = text[num.end():].lstrip("% ").strip()
        spec = _STAT_LABELS.get((label, is_pct))
        if spec is None:
            unknown.append(text)
            continue
        key, mult = spec
        stats[key] = round(stats.get(key, 0.0) + float(num.group()) * mult, 6)
    return stats, unknown


def ddragon_stat_fields(raw_stats: dict) -> dict:
    """DDragon `stats` 원본 필드를 정규화 키로 변환(교차검증용)."""
    out = {}
    for field, value in (raw_stats or {}).items():
        spec = _DDRAGON_STAT_FIELDS.get(field)
        if spec and value:
            out[spec[0]] = round(value * spec[1], 6)
    return out


# ── 스냅샷 빌드 ───────────────────────────────────────────────────────────
def _load(raw: Path, name: str):
    """캐시 디렉터리의 JSON 파일 로드."""
    return json.loads((raw / name).read_text(encoding="utf-8"))


def _norm_item(iid: str, ko: dict, en: dict, cd: dict | None) -> tuple[dict, dict]:
    """아이템 1개 정규화. 반환: (스냅샷 항목, 교차검증 메모 dict — 비면 문제 없음)."""
    stats, unknown = parse_stats_block(en.get("description", ""))
    dd = ddragon_stat_fields(en.get("stats", {}))
    notes = {}
    if not stats:
        # 설명문이 비어 있는 항목(예: 16.24.1 세계 지도집) — CDragon 설명문 → DDragon stats 필드 순 대체.
        cd_stats = parse_stats_block(cd.get("description", ""))[0] if cd else {}
        stats = dict(cd_stats or dd)
        if en.get("description", "").strip() == "":
            notes["empty_description"] = True
    for key, value in dd.items():
        if abs(stats.get(key, 0.0) - value) > 1e-6:
            notes.setdefault("ddragon_stats_field", {})[key] = [stats.get(key, 0.0), value]
    if cd is not None:
        cd_stats, _ = parse_stats_block(cd.get("description", ""))
        if cd_stats and cd_stats != stats:
            notes["cdragon"] = cd_stats
    if unknown:
        notes["unknown_stat_lines"] = unknown
    tags = en.get("tags", [])
    gold = en["gold"]
    item = {
        "id": int(iid),
        "name_ko": ko.get("name", en["name"]),
        "name_en": en["name"],
        "gold": [gold["total"], gold["base"], gold["sell"]],
        "purchasable": bool(gold.get("purchasable")),
        "from": [int(x) for x in en.get("from", [])],
        "into": [int(x) for x in en.get("into", [])],
        "stats": stats,
        "tags": tags,
        "maps": sorted(int(k) for k, v in en.get("maps", {}).items() if v),
    }
    # 기본값과 같은 선택 필드는 생략해 스냅샷을 작게 유지한다.
    if en.get("inStore") is False:
        item["in_store"] = False
    if en.get("hideFromAll"):
        item["hide"] = True
    if en.get("requiredChampion"):
        item["required_champion"] = en["requiredChampion"]
    if en.get("requiredAlly"):
        item["required_ally"] = en["requiredAlly"]
    if en.get("specialRecipe"):
        item["special_recipe"] = int(en["specialRecipe"])
    if en.get("depth"):
        item["depth"] = en["depth"]
    if "Boots" in tags:
        item["boots"] = True
    if "Consumable" in tags or en.get("consumed"):
        item["consumable"] = True
    if "Trinket" in tags:
        item["trinket"] = True
    colloq = (ko.get("colloq") or "").strip(";")
    if colloq:
        item["colloq"] = colloq
    return item, notes


def _mod(root: dict, key: str):
    """bin 레코드의 `{baseValue}` 래퍼에서 값을 꺼낸다(없으면 None). float32 잡음은 4자리 반올림."""
    v = root.get(key)
    if isinstance(v, dict) and "baseValue" in v:
        return round(float(v["baseValue"]), 4)
    return None


# 스냅샷 champion.stats 키 → (DDragon stats 키, CDragon root 키)
_CHAMP_STAT_SOURCES = {
    "hp": ("hp", "baseHPModifiable"),
    "hp_growth": ("hpperlevel", "hpPerLevelModifiable"),
    "mp": ("mp", None),
    "mp_growth": ("mpperlevel", None),
    "armor": ("armor", "baseArmorModifiable"),
    "armor_growth": ("armorperlevel", "armorPerLevelModifiable"),
    "mr": ("spellblock", "baseMR"),
    "mr_growth": ("spellblockperlevel", "mrPerLevel"),
    "ad": ("attackdamage", "baseDamageModifiable"),
    "ad_growth": ("attackdamageperlevel", "damagePerLevelModifiable"),
    "as_base": ("attackspeed", "attackSpeedModifiable"),
    "as_growth": ("attackspeedperlevel", "attackSpeedPerLevelModifiable"),
    "range": ("attackrange", "attackRangeModifiable"),
    "ms": ("movespeed", "baseMoveSpeedModifiable"),
    "hp5": ("hpregen", None),
    "hp5_growth": ("hpregenperlevel", None),
    "mp5": ("mpregen", None),
    "mp5_growth": ("mpregenperlevel", None),
}


def _norm_champion(cid: str, ko: dict, en: dict, root: dict | None) -> tuple[dict, dict]:
    """챔피언 1명 정규화. CDragon bin(게임 파일)이 있으면 그 값을 우선하고 DDragon 과 다르면 기록.

    반환: (스냅샷 항목, {스탯키: [ddragon, cdragon]} 불일치).
    """
    dd = en["stats"]
    stats, diffs = {}, {}
    for key, (dd_key, cd_key) in _CHAMP_STAT_SOURCES.items():
        dv = float(dd.get(dd_key, 0.0))
        cv = _mod(root, cd_key) if (root and cd_key) else None
        if cv is not None and abs(cv - dv) > 1e-3:
            diffs[key] = [dv, cv]
        stats[key] = cv if cv is not None else dv
    ratio = _mod(root, "attackSpeedRatioModifiable") if root else None
    if ratio is not None:
        stats["as_ratio"] = ratio
        stats["as_ratio_source"] = "cdragon"
    else:
        # [Hypothesis] 공속 계수를 모르면 기본 공속과 같다고 본다(대다수 챔피언이 실제로 그렇다).
        stats["as_ratio"] = stats["as_base"]
        stats["as_ratio_source"] = "fallback_base_as"
    spells = []
    for slot, sp_en, sp_ko in zip("QWER", en.get("spells", []), ko.get("spells", [])):
        spells.append({
            "slot": slot,
            "id": sp_en["id"],
            "name_ko": sp_ko.get("name", sp_en["name"]),
            "name_en": sp_en["name"],
            "cooldown": sp_en.get("cooldown", []),
            "cost": sp_en.get("cost", []),
            "maxrank": sp_en.get("maxrank", 0),
        })
    champ = {
        "key": cid,
        "id": int(en["key"]),
        "name_ko": ko.get("name", en["name"]),
        "name_en": en["name"],
        "tags": en.get("tags", []),
        "partype_en": en.get("partype", ""),
        "stats": stats,
        "spells": spells,
        "passive": {"name_ko": ko.get("passive", {}).get("name", ""),
                    "name_en": en.get("passive", {}).get("name", "")},
    }
    return champ, diffs


def build_snapshot(version: str, raw: Path | None = None) -> dict:
    """캐시된 원본 → 정규화 스냅샷 dict. 네트워크를 쓰지 않는다(원본은 fetch_raw 가 먼저 받아 둔다)."""
    raw = raw or raw_dir(version)
    items_ko = _load(raw, "item_ko_KR.json")["data"]
    items_en = _load(raw, "item_en_US.json")["data"]
    cd_items = {}
    if (raw / "cdragon_items.json").exists():
        cd_items = {str(x["id"]): x for x in _load(raw, "cdragon_items.json")}

    items, item_notes = {}, {}
    for iid, en in items_en.items():
        # SR(맵 11)에 존재하는 아이템만(구매 불가 변신템 — 무라마나·세라핀 등 — 도 Live Client 에
        # 나오므로 포함). 모드 전용 변형은 static.items_sr() 가 거른다.
        if not en.get("maps", {}).get("11"):
            continue
        item, notes = _norm_item(iid, items_ko.get(iid, {}), en, cd_items.get(iid))
        items[iid] = item
        if notes:
            item_notes[iid] = notes

    champs_ko = _load(raw, "championFull_ko_KR.json")["data"]
    champs_en = _load(raw, "championFull_en_US.json")["data"]
    roots = {}
    if (raw / "cdragon_champion_roots.json").exists():
        roots = _load(raw, "cdragon_champion_roots.json")
    champions, champ_diffs = {}, {}
    for cid, en in sorted(champs_en.items()):
        root = roots.get(cid, {}).get("root")
        champ, diffs = _norm_champion(cid, champs_ko.get(cid, {}), en, root)
        champions[cid] = champ
        if diffs:
            champ_diffs[cid] = diffs

    sum_ko = _load(raw, "summoner_ko_KR.json")["data"]
    sum_en = _load(raw, "summoner_en_US.json")["data"]
    summoners = {}
    for sid, en in sorted(sum_en.items()):
        modes = en.get("modes", [])
        summoners[sid] = {
            "key": sid,
            "id": int(en["key"]),
            "name_ko": sum_ko.get(sid, {}).get("name", en["name"]),
            "name_en": en["name"],
            "cooldown": float(en["cooldown"][0]) if en.get("cooldown") else 0.0,
            "classic": "CLASSIC" in modes,
        }

    return {
        "format": SNAPSHOT_FORMAT,
        "version": version,
        "sources": {
            "ddragon": f"{DDRAGON}/cdn/{version}",
            "cdragon_patch": cdragon_patch(version) if roots or cd_items else None,
            "cdragon_champion_roots": len(roots),
            # DDragon 16.24.1 은 전 챔피언 attackdamageperlevel=0 (데이터 버그) — CDragon bin 값으로 대체.
            # CDragon 없이 빌드하면 공격력 성장이 0 으로 남으므로 이 숫자를 확인할 것.
            "ddragon_zero_ad_growth": sum(1 for c in champs_en.values()
                                          if not c["stats"].get("attackdamageperlevel")),
        },
        "items": items,
        "champions": champions,
        "summoners": summoners,
        # 교차검증 메모 — 출처 간 수치가 다른 곳(패치 diff 확인용, 앱 동작에는 무관).
        "notes": {"items": item_notes, "champion_stat_ddragon_vs_cdragon": champ_diffs},
    }


def write_snapshot(snap: dict, out_dir: Path | None = None, set_latest: bool = True) -> Path:
    """스냅샷을 `<out_dir>/<version>.json` 로 쓰고(압축 JSON), set_latest 면 `latest.json` 갱신."""
    out_dir = out_dir or SNAPSHOT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{snap['version']}.json"
    path.write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
                    encoding="utf-8")
    if set_latest:
        (out_dir / "latest.json").write_text(
            json.dumps({"version": snap["version"]}, indent=1) + "\n", encoding="utf-8")
    return path


def main(argv=None) -> int:
    """CLI 진입점. 원본 캐시(기본) 또는 --build-snapshot 으로 커밋용 스냅샷까지 만든다."""
    ap = argparse.ArgumentParser(description="DDragon/CDragon 데이터 받기·스냅샷 빌드")
    ap.add_argument("--version", default=None, help="DDragon 버전(기본: 최신)")
    ap.add_argument("--build-snapshot", action="store_true", help="coach/data/snapshot/ 에 정규화 스냅샷 쓰기")
    ap.add_argument("--no-cdragon", action="store_true", help="CDragon 교차검증 데이터 생략")
    ap.add_argument("--force", action="store_true", help="캐시 무시하고 다시 받기")
    ap.add_argument("--no-latest", action="store_true", help="latest.json 포인터를 갱신하지 않음")
    args = ap.parse_args(argv)

    version = args.version or latest_version()
    raw = fetch_raw(version, with_cdragon=not args.no_cdragon, force=args.force)
    print(f"[fetch] {version} 원본 캐시: {raw}")
    if args.build_snapshot:
        snap = build_snapshot(version, raw)
        path = write_snapshot(snap, set_latest=not args.no_latest)
        print(f"[fetch] 스냅샷: {path} ({path.stat().st_size / 1024:.0f} KB) — "
              f"아이템 {len(snap['items'])}, 챔피언 {len(snap['champions'])}, "
              f"소환사 주문 {len(snap['summoners'])}, CDragon root {snap['sources']['cdragon_champion_roots']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

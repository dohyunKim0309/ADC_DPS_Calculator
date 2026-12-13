"""`StaticData` — 패치 고정 정적 데이터 조회 API (docs/coach/DESIGN.md §3).

커밋된 정규화 스냅샷(`coach/data/snapshot/<version>.json`)을 읽는다. 스냅샷이 없을 때만
원본 캐시(`coach.data.fetch`)를 쓰거나 받아서 메모리에 빌드한다 → 앱·테스트는 오프라인 동작.

버전은 게임 세션마다 고정(`sd.version`)한다. adc_sim 아이템 데이터와의 패치 차이 경고는
`sd.staleness()` / `sd.warn_if_stale()` (실제 계산은 item_map.py).
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Iterable, Mapping

from coach.data import fetch as _fetch

SR_MAP_ID = 11
# [Hypothesis] DDragon 이 맵 11 로 표기하는 6자리 id(32xxxx, 66xxxx 등)는 모드 전용 변형
# (같은 이름의 4자리 원본이 따로 있다)으로 보고 items_sr() 에서 뺀다. item(id) 조회는 된다.
SR_VARIANT_ID_MIN = 100000

_EMPTY = MappingProxyType({})


# ── 데이터클래스 ──────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ItemInfo:
    """아이템 1개. `name` 은 load 시 lang 의 이름, `stats` 는 adc_sim STAT_KEYS 단위로 정규화.

    gold_total = 완성 가격, gold_base = 조합비(하위템 제외), gold_sell = 판매가.
    from_ids/into_ids = DDragon 조합 트리(직계). maps_ok_sr = 소환사의 협곡(맵 11) 사용 가능.
    """
    id: int
    name: str
    name_ko: str
    name_en: str
    gold_total: int
    gold_base: int
    gold_sell: int
    purchasable: bool
    from_ids: tuple[int, ...]
    into_ids: tuple[int, ...]
    stats: Mapping[str, float]
    tags: tuple[str, ...]
    maps_ok_sr: bool
    maps: tuple[int, ...] = ()
    in_store: bool = True
    hidden: bool = False
    required_champion: str = ""
    required_ally: str = ""
    is_boots: bool = False
    is_consumable: bool = False
    is_trinket: bool = False
    depth: int = 1
    special_recipe: int = 0

    @property
    def is_sr_purchasable(self) -> bool:
        """상점에서 SR 기준으로 살 수 있는가(챔피언 전용·숨김·모드 변형 제외)."""
        return (self.purchasable and self.in_store and not self.hidden and self.maps_ok_sr
                and not self.required_champion and self.id < SR_VARIANT_ID_MIN)


@dataclass(frozen=True)
class AbilityInfo:
    """챔피언 스킬 1개(Q/W/E/R). cooldown/cost 는 랭크별 값."""
    slot: str
    id: str
    name: str
    name_ko: str
    name_en: str
    cooldown: tuple[float, ...]
    cost: tuple[float, ...]
    maxrank: int


@dataclass(frozen=True)
class ChampInfo:
    """챔피언 기본 스탯 + 레벨당 성장치(라이엇 성장 곡선 입력값 — adc_sim.growth 로 계산).

    key = DDragon id("KaiSa"), id = 숫자 키(145). as_growth 는 '레벨당 추가 공속 %' (예 3.0 = 3%).
    as_ratio_source: "cdragon"(게임 bin) | "fallback_base_as"([Hypothesis] 기본 공속으로 대체).
    hp5/mp5 = 5초당 재생(DDragon).
    """
    key: str
    id: int
    name: str
    name_ko: str
    name_en: str
    tags: tuple[str, ...]
    hp: float
    hp_growth: float
    mp: float
    mp_growth: float
    armor: float
    armor_growth: float
    mr: float
    mr_growth: float
    ad: float
    ad_growth: float
    as_base: float
    as_growth: float
    as_ratio: float
    as_ratio_source: str
    attack_range: float
    ms: float
    hp5: float
    hp5_growth: float
    mp5: float
    mp5_growth: float
    spells: tuple[AbilityInfo, ...] = ()
    passive_name: str = ""


@dataclass(frozen=True)
class SpellInfo:
    """소환사 주문. key = 안정 키("SummonerFlash"), name = load lang 표시명, cooldown = 기본 쿨(초)."""
    key: str
    id: int
    name: str
    name_ko: str
    name_en: str
    cooldown: float
    classic: bool = True


# ── 이름 정규화 ───────────────────────────────────────────────────────────
_PUNCT = re.compile(r"[\s'’`\".,:;!?()\[\]{}\-_&·]+")


def normalize_name(name: str) -> str:
    """이름 비교용 정규화: NFKC, 소문자, 공백·구두점 제거. ("Kai'Sa" → "kaisa", "B.F. 대검" → "bf대검")"""
    s = unicodedata.normalize("NFKC", str(name or "")).lower()
    return _PUNCT.sub("", s)


# ── 본체 ──────────────────────────────────────────────────────────────────
@dataclass
class StaticData:
    """정적 데이터 조회 API. `StaticData.load()` 로 만든다(생성자는 스냅샷 dict 를 받는다)."""
    version: str
    lang: str
    _items: dict[int, ItemInfo] = field(repr=False)
    _champs: dict[str, ChampInfo] = field(repr=False)
    _spells: dict[str, SpellInfo] = field(repr=False)
    _raw: dict = field(repr=False, default_factory=dict)

    # ── 생성 ──
    @classmethod
    def load(cls, version: str = "latest", lang: str = "ko_KR", *,
             snapshot_dir: Path | None = None, allow_fetch: bool = True) -> "StaticData":
        """스냅샷을 읽어 StaticData 를 만든다.

        version: "latest"(스냅샷 latest.json 포인터) 또는 "16.24.1".
        lang: "ko_KR" | "en_US" — `.name` 필드에 쓸 언어(조회는 두 언어 모두 지원).
        스냅샷이 없으면 원본 캐시에서 빌드하고, 캐시도 없으면 allow_fetch=True 일 때 받는다.
        """
        snap = load_snapshot_dict(version, snapshot_dir=snapshot_dir, allow_fetch=allow_fetch)
        return cls.from_snapshot(snap, lang=lang)

    @classmethod
    def from_snapshot(cls, snap: dict, lang: str = "ko_KR") -> "StaticData":
        """정규화 스냅샷 dict → StaticData."""
        ko = lang.lower().startswith("ko")
        items = {}
        for raw in snap["items"].values():
            total, base, sell = raw["gold"]
            items[raw["id"]] = ItemInfo(
                id=raw["id"], name=raw["name_ko"] if ko else raw["name_en"],
                name_ko=raw["name_ko"], name_en=raw["name_en"],
                gold_total=int(total), gold_base=int(base), gold_sell=int(sell),
                purchasable=raw["purchasable"],
                from_ids=tuple(raw["from"]), into_ids=tuple(raw["into"]),
                stats=MappingProxyType(dict(raw["stats"])), tags=tuple(raw["tags"]),
                maps_ok_sr=SR_MAP_ID in raw["maps"], maps=tuple(raw["maps"]),
                in_store=raw.get("in_store", True), hidden=raw.get("hide", False),
                required_champion=raw.get("required_champion", ""),
                required_ally=raw.get("required_ally", ""),
                is_boots=raw.get("boots", False), is_consumable=raw.get("consumable", False),
                is_trinket=raw.get("trinket", False), depth=raw.get("depth", 1),
                special_recipe=raw.get("special_recipe", 0),
            )
        champs = {}
        for raw in snap["champions"].values():
            st = raw["stats"]
            spells = tuple(
                AbilityInfo(slot=s["slot"], id=s["id"], name=s["name_ko"] if ko else s["name_en"],
                            name_ko=s["name_ko"], name_en=s["name_en"],
                            cooldown=tuple(s["cooldown"]), cost=tuple(s["cost"]), maxrank=s["maxrank"])
                for s in raw["spells"])
            champs[raw["key"]] = ChampInfo(
                key=raw["key"], id=raw["id"], name=raw["name_ko"] if ko else raw["name_en"],
                name_ko=raw["name_ko"], name_en=raw["name_en"], tags=tuple(raw["tags"]),
                hp=st["hp"], hp_growth=st["hp_growth"], mp=st["mp"], mp_growth=st["mp_growth"],
                armor=st["armor"], armor_growth=st["armor_growth"], mr=st["mr"], mr_growth=st["mr_growth"],
                ad=st["ad"], ad_growth=st["ad_growth"], as_base=st["as_base"], as_growth=st["as_growth"],
                as_ratio=st["as_ratio"], as_ratio_source=st["as_ratio_source"],
                attack_range=st["range"], ms=st["ms"], hp5=st["hp5"], hp5_growth=st["hp5_growth"],
                mp5=st["mp5"], mp5_growth=st["mp5_growth"], spells=spells,
                passive_name=raw["passive"]["name_ko"] if ko else raw["passive"]["name_en"],
            )
        spells = {}
        for raw in snap["summoners"].values():
            spells[raw["key"]] = SpellInfo(
                key=raw["key"], id=raw["id"], name=raw["name_ko"] if ko else raw["name_en"],
                name_ko=raw["name_ko"], name_en=raw["name_en"], cooldown=raw["cooldown"],
                classic=raw.get("classic", True))
        sd = cls(version=snap["version"], lang=lang, _items=items, _champs=champs,
                 _spells=spells, _raw={"notes": snap.get("notes", {}), "sources": snap.get("sources", {})})
        sd._build_indexes()
        return sd

    def _build_indexes(self) -> None:
        """이름 → id 색인. 같은 이름이 여럿이면 '대표'(SR 구매 가능 > 작은 id)를 남긴다."""
        def rank(it: ItemInfo):
            return (not it.is_sr_purchasable, it.id >= SR_VARIANT_ID_MIN, it.id)

        idx: dict[str, int] = {}
        for it in sorted(self._items.values(), key=rank):
            for nm in (it.name_ko, it.name_en):
                idx.setdefault(normalize_name(nm), it.id)
        self._item_name_idx = idx
        self._champ_name_idx = {}
        for c in self._champs.values():
            for nm in (c.name_ko, c.name_en, c.key):
                self._champ_name_idx.setdefault(normalize_name(nm), c.key)
        self._spell_name_idx = {}
        for s in sorted(self._spells.values(), key=lambda s: (not s.classic, "_" in s.key, s.id)):
            for nm in (s.name_ko, s.name_en, s.key):
                self._spell_name_idx.setdefault(normalize_name(nm), s.key)

    # ── 아이템 ──
    def item(self, item_id: int | str) -> ItemInfo:
        """id 로 아이템 조회. 없으면 KeyError."""
        return self._items[int(item_id)]

    def get_item(self, item_id: int | str) -> ItemInfo | None:
        """item() 의 None 반환 버전."""
        try:
            return self._items.get(int(item_id))
        except (TypeError, ValueError):
            return None

    def all_items(self) -> list[ItemInfo]:
        """스냅샷의 맵-11 아이템 전부(구매 불가 변신템·모드 변형 포함)."""
        return list(self._items.values())

    def items_sr(self) -> list[ItemInfo]:
        """소환사의 협곡 상점에서 살 수 있는 아이템(id 순)."""
        return sorted((it for it in self._items.values() if it.is_sr_purchasable), key=lambda it: it.id)

    def item_by_name(self, name: str, *, fuzzy: bool = True) -> ItemInfo | None:
        """한국어·영어 이름(공백·구두점 무시)으로 조회. fuzzy=True 면 근접 일치(0.85)까지 허용."""
        key = normalize_name(name)
        iid = self._item_name_idx.get(key)
        if iid is None and fuzzy and key:
            close = difflib.get_close_matches(key, self._item_name_idx.keys(), n=1, cutoff=0.85)
            iid = self._item_name_idx[close[0]] if close else None
        return self._items.get(iid) if iid is not None else None

    def recipe_purchase(self, target_id: int, owned_ids: Iterable[int]) -> tuple[int, tuple[int, ...]]:
        """보유 하위템을 반영해 target 을 살 때 (지불 골드, 소비되는 보유 아이템 id들)을 반환.

        실제 LoL 상점 규칙: 조합 트리를 **위에서부터** 내려가며, 직계 재료를 이미 갖고 있으면 그
        재료를 통째로 소비(그 가격만큼 할인)하고, 없으면 그 재료의 하위 트리로 내려가 다시 찾는다.
        owned_ids 는 **멀티셋**(롱소드 2개 등) — 각 보유품은 한 번만 소비된다. target 자체를
        이미 갖고 있어도 그것은 소비하지 않는다(같은 템 한 개 더 구매).
        반환 소비 목록은 멀티셋(중복 id 가능).
        """
        pool = Counter(int(x) for x in owned_ids)
        consumed: list[int] = []

        def cost(node_id: int, top: bool) -> int:
            if not top and pool[node_id] > 0:
                pool[node_id] -= 1
                consumed.append(node_id)
                return 0
            it = self._items.get(node_id)
            if it is None:
                return 0
            return it.gold_base + sum(cost(c, False) for c in it.from_ids)

        gold = cost(int(target_id), True)
        return gold, tuple(consumed)

    def recipe_cost(self, target_id: int, owned_ids: Iterable[int]) -> int:
        """보유 하위템(멀티셋) 반영 실제 지불액. 상세는 recipe_purchase."""
        return self.recipe_purchase(target_id, owned_ids)[0]

    def recipe_tree(self, item_id: int) -> dict:
        """조합 트리 중첩 dict `{id, name, gold_total, gold_base, children: [...]}`."""
        it = self.item(item_id)
        return {"id": it.id, "name": it.name, "gold_total": it.gold_total, "gold_base": it.gold_base,
                "children": [self.recipe_tree(c) for c in it.from_ids if c in self._items]}

    def components_closure(self, item_id: int) -> frozenset[int]:
        """재귀적 하위템 id 전체(자기 자신 제외)."""
        out: set[int] = set()
        stack = list(self.item(item_id).from_ids)
        while stack:
            c = stack.pop()
            if c in out:
                continue
            out.add(c)
            if c in self._items:
                stack.extend(self._items[c].from_ids)
        return frozenset(out)

    # ── 챔피언 ──
    def champion(self, query: str | int) -> ChampInfo | None:
        """DDragon 키("KaiSa", 대소문자 무시) / 숫자 id(145, "145") / 한·영 이름으로 조회."""
        if isinstance(query, int) or (isinstance(query, str) and query.strip().isdigit()):
            num = int(query)
            return next((c for c in self._champs.values() if c.id == num), None)
        if query in self._champs:
            return self._champs[query]
        key = self._champ_name_idx.get(normalize_name(query))
        return self._champs.get(key) if key else None

    def champion_by_display_name(self, name: str) -> ChampInfo | None:
        """Live Client API `championName`(클라이언트 언어의 표시명, 한/영) → ChampInfo."""
        return self.champion(name)

    def champions(self) -> list[ChampInfo]:
        """전체 챔피언(키 순)."""
        return [self._champs[k] for k in sorted(self._champs)]

    # ── 소환사 주문 ──
    def summoner(self, query: str | int) -> SpellInfo | None:
        """소환사 주문 조회: 안정 키("SummonerFlash"), 숫자 id, 한/영 표시명("점멸"/"Flash"),
        Live Client rawDisplayName("GeneratedTip_SummonerSpell_SummonerFlash_DisplayName")을 받는다.
        같은 이름의 모드 변형(_Jade 등)이 있으면 협곡(CLASSIC) 주문을 우선한다.
        강타 강화형처럼 키가 'SummonerSmite…' 로 시작하는 변형은 기본 키로 접는다.
        """
        if isinstance(query, int) or (isinstance(query, str) and query.strip().isdigit()):
            num = int(query)
            cands = [s for s in self._spells.values() if s.id == num]
            return min(cands, key=lambda s: (not s.classic, s.key)) if cands else None
        if query in self._spells:
            return self._spells[query]
        # rawDisplayName 안의 'SummonerSpell' 접두는 키가 아니므로 건너뛴다.
        for raw_key in re.findall(r"(Summoner[A-Za-z]+)", str(query)):
            if raw_key == "SummonerSpell":
                continue
            if raw_key in self._spells:
                return self._spells[raw_key]
            prefix = [k for k in self._spells if raw_key.startswith(k) and "_" not in k]
            if prefix:
                return self._spells[max(prefix, key=len)]
        key = self._spell_name_idx.get(normalize_name(query))
        return self._spells.get(key) if key else None

    def summoners(self, classic_only: bool = True) -> list[SpellInfo]:
        """소환사 주문 목록(기본: 협곡 CLASSIC 모드에서 쓰는 것만)."""
        return [s for s in self._spells.values() if s.classic or not classic_only]

    # ── adc_sim 매핑 (item_map 위임) ──
    def _mapping(self):
        """item_map.ItemMapping 지연 생성(캐시)."""
        if getattr(self, "_map_cache", None) is None:
            from coach.data.item_map import ItemMapping
            self._map_cache = ItemMapping(self)
        return self._map_cache

    def adc_key(self, item_id: int) -> str | None:
        """DDragon id → adc_sim ITEMS 대표 키(시뮬 모델된 완성템). 모델 밖이면 None."""
        return self._mapping().adc_key(item_id)

    def adc_keys(self, item_id: int) -> tuple[str, ...]:
        """DDragon id → 대응하는 adc_sim ITEMS 키 전부(예: 3153 → ('bot','bot_as18','botrk'))."""
        return self._mapping().adc_keys(item_id)

    def catalog_name(self, item_id: int) -> str | None:
        """DDragon id → adc_sim ITEM_CATALOG 이름(하위템/재료/시작템). 없으면 None."""
        return self._mapping().catalog_name(item_id)

    def item_id_for_adc_key(self, key: str) -> int | None:
        """adc_sim ITEMS 키 → DDragon id."""
        return self._mapping().item_id_for_key(key)

    def item_id_for_catalog_name(self, name: str) -> int | None:
        """adc_sim ITEM_CATALOG 이름 → DDragon id."""
        return self._mapping().item_id_for_catalog(name)

    # ── 패치 차이 ──
    def staleness(self):
        """adc_sim items_data.py 가 이 DDragon 패치와 얼마나 어긋났는지(item_map.StalenessReport)."""
        from coach.data.item_map import staleness_report
        return staleness_report(self)

    def warn_if_stale(self) -> str | None:
        """어긋나면 `warnings.warn` 으로 경고하고 메시지를 반환(아니면 None)."""
        import warnings
        rep = self.staleness()
        if rep.is_stale:
            warnings.warn(rep.message, stacklevel=2)
            return rep.message
        return None

    @property
    def notes(self) -> dict:
        """스냅샷 빌드 시 기록한 출처 간 교차검증 메모."""
        return self._raw.get("notes", {})


# ── 스냅샷 로딩 ───────────────────────────────────────────────────────────
def resolve_version(version: str = "latest", snapshot_dir: Path | None = None) -> str | None:
    """"latest" → 스냅샷 포인터 버전. 포인터가 없으면 None."""
    if version != "latest":
        return version
    ptr = (snapshot_dir or _fetch.SNAPSHOT_DIR) / "latest.json"
    if ptr.exists():
        return json.loads(ptr.read_text(encoding="utf-8"))["version"]
    return None


def load_snapshot_dict(version: str = "latest", *, snapshot_dir: Path | None = None,
                       allow_fetch: bool = True) -> dict:
    """스냅샷 dict 로드: 커밋 스냅샷 → 원본 캐시 빌드 → (허용 시) 네트워크 순으로 시도."""
    sdir = snapshot_dir or _fetch.SNAPSHOT_DIR
    ver = resolve_version(version, sdir)
    if ver:
        path = sdir / f"{ver}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        raw = _fetch.raw_dir(ver)
        if (raw / "item_en_US.json").exists():
            return _fetch.build_snapshot(ver, raw)
    if not allow_fetch:
        raise FileNotFoundError(f"스냅샷/캐시 없음: version={version} (dir={sdir})")
    ver = ver or _fetch.latest_version()
    raw = _fetch.fetch_raw(ver)
    return _fetch.build_snapshot(ver, raw)

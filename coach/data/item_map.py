"""DDragon item id ↔ adc_sim `ITEMS` 키 / `ITEM_CATALOG` 이름 매핑 + 패치 차이 리포트.

매칭 규칙:
  · adc_sim `ITEMS[key]["name"]` 은 **영문** 이름이라 DDragon en_US 이름과 정규화 비교
    (공백·구두점 무시). 이름이 바뀌었거나 변형 키인 것은 `ADC_NAME_OVERRIDES` 로 지정.
  · `ITEM_CATALOG` 키는 **한국어** 이름이라 DDragon ko_KR 이름과 정규화 비교
    (`CATALOG_NAME_OVERRIDES` 로 예외 지정).
  · 같은 이름의 DDragon 항목이 여럿이면 SR 구매 가능 > 4자리 id > 작은 id 순으로 하나를 고른다
    (`StaticData.item_by_name` 과 동일 규칙) → 각 키는 **정확히 하나의** id 로 간다.
  · 한 id 에 adc_sim 키가 여럿인 경우(변형 키): `bot`/`botrk`/`bot_as18` → 몰락한 왕의 검,
    `yuntal`/`yuntal25` → 윤탈. 대표 키는 `CANONICAL_KEYS`.
    `manamune`→마나무네(3004), `muramana`→무라마나(3042), `archangel`→대천사(3003),
    `seraph`→세라핀(3040) 은 서로 다른 DDragon id(변신 전후)다.

adc_sim 은 읽기 전용 — 여기서는 수치를 **비교·보고만** 한다(`numeric_diffs`, `coverage_report`).
CLI: `python3 -m coach.data.item_map` → 커버리지·수치 차이 리포트 출력.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from adc_sim.data import items_data as _items_data
from adc_sim.data.items_data import CATALOG_STAT_KEYS, ITEM_CATALOG, ITEMS, STAT_KEYS

from coach.data.static import normalize_name

# adc_sim 키 → DDragon en_US 이름(이름 불일치·변형 키). id 가 아니라 이름이라 패치가 바뀌어도 견고.
ADC_NAME_OVERRIDES = {
    "c44": "Hexoptics C44",                       # adc_sim 표기 'Hextech Scope C44' — 실제 이름 Hexoptics
    "bot_as18": "Blade of the Ruined King",       # 몰왕 AS+18% 가정 변형 키(같은 아이템)
    "berserker": "Berserker's Greaves",           # adc_sim 표기 'Berserker Greaves'
}

# ITEM_CATALOG 이름 → DDragon ko_KR 이름(불일치 시). 현재 16.24.1 에선 전부 이름 일치.
CATALOG_NAME_OVERRIDES: dict[str, str] = {}

# 한 DDragon id 에 키가 여럿일 때 adc_key() 가 돌려줄 대표 키(이름은 정규화 비교 — 16.24.1 은 'Blade of The Ruined King').
CANONICAL_KEYS = {
    "Blade of the Ruined King": "botrk",
    "Yun Tal Wildarrows": "yuntal",
}

# 의도적으로 DDragon 과 수치가 다른 변형 키 — numeric_diffs 에서 'intentional' 로 표시.
INTENTIONAL_VARIANTS = {
    "bot_as18": "몰왕 + 공속 18% 가정 변형(룬/패키지 가정), 실제 아이템 수치 아님",
    "yuntal": "치명타는 구매 코어별 런타임 주입(yuntal_crit) — base 에 crit 없음",
    "yuntal25": "치명타는 구매 코어별 런타임 주입(yuntal_crit) — base 에 crit 없음",
    "muramana": "adc_sim 은 마나무네 스탯을 그대로 재사용(변신 효과는 동작 클래스)",
    "seraph": "adc_sim 은 대천사 스탯 + 마나 1000 으로 근사",
}

# DDragon 매칭이 없어도 되는 adc_sim 키/카탈로그 이름(사유 필수). 테스트가 '실제로 미매칭인지'도 검사.
ALLOWED_UNMATCHED_KEYS: dict[str, str] = {}
ALLOWED_UNMATCHED_CATALOG: dict[str, str] = {}

# 수치 비교에서 '주요 스탯'으로 보는 키(이 밖의 차이는 보조로 분류).
MAIN_STATS = ("ad", "ap", "as", "crit", "add_crit_damage", "armor_pen_percent", "lethality",
              "magic_pen_flat", "magic_pen_percent", "cdr", "hp", "armor", "mr", "lifesteal",
              "omnivamp", "mana")


class ItemMapping:
    """StaticData 하나에 대한 양방향 매핑(생성 시 1회 계산)."""

    def __init__(self, sd):
        """sd: coach.data.static.StaticData."""
        self.sd = sd
        self.key_to_id: dict[str, int] = {}
        self.unmatched_keys: list[str] = []
        for key, spec in ITEMS.items():
            name = ADC_NAME_OVERRIDES.get(key, spec["name"])
            it = self._by_name(name)
            if it is None:
                self.unmatched_keys.append(key)
            else:
                self.key_to_id[key] = it.id
        self.catalog_to_id: dict[str, int] = {}
        self.unmatched_catalog: list[str] = []
        for name in ITEM_CATALOG:
            it = self._by_name(CATALOG_NAME_OVERRIDES.get(name, name))
            if it is None:
                self.unmatched_catalog.append(name)
            else:
                self.catalog_to_id[name] = it.id
        self.id_to_keys: dict[int, tuple[str, ...]] = {}
        for key, iid in self.key_to_id.items():
            self.id_to_keys[iid] = tuple(sorted(self.id_to_keys.get(iid, ()) + (key,)))
        self.id_to_catalog: dict[int, str] = {}
        for name, iid in self.catalog_to_id.items():
            self.id_to_catalog.setdefault(iid, name)

    def _by_name(self, name):
        """정확(정규화) 이름 매칭만 — 매핑에는 fuzzy 를 쓰지 않는다(오매칭 방지)."""
        return self.sd.item_by_name(name, fuzzy=False)

    def adc_key(self, item_id) -> str | None:
        """id → 대표 adc_sim 키(없으면 None)."""
        keys = self.id_to_keys.get(int(item_id))
        if not keys:
            return None
        if len(keys) == 1:
            return keys[0]
        target = normalize_name(self.sd.item(item_id).name_en)
        canon = next((v for k, v in CANONICAL_KEYS.items() if normalize_name(k) == target), None)
        return canon if canon in keys else keys[0]

    def adc_keys(self, item_id) -> tuple[str, ...]:
        """id → 대응 adc_sim 키 전부."""
        return self.id_to_keys.get(int(item_id), ())

    def catalog_name(self, item_id) -> str | None:
        """id → ITEM_CATALOG 이름."""
        return self.id_to_catalog.get(int(item_id))

    def item_id_for_key(self, key: str) -> int | None:
        """adc_sim 키 → id."""
        return self.key_to_id.get(key)

    def item_id_for_catalog(self, name: str) -> int | None:
        """ITEM_CATALOG 이름 → id."""
        return self.catalog_to_id.get(name)


# ── 커버리지 ──────────────────────────────────────────────────────────────
def is_completed_legendary(it) -> bool:
    """SR 구매 가능 '완성(전설급)' 아이템 판정: 상위 조합 없음 + 하위템 있음 + 신발·소모품·장신구 아님.

    [Hypothesis] DDragon 에 등급 필드가 없어 조합 구조로 근사한다. 2티어 신발은 별도 집계.
    """
    return (it.is_sr_purchasable and not it.into_ids and bool(it.from_ids)
            and not it.is_boots and not it.is_consumable and not it.is_trinket)


@dataclass
class CoverageReport:
    """매핑 커버리지 요약."""
    unmatched_keys: list[str]
    unmatched_catalog: list[str]
    unmodeled_legendaries: list[tuple[int, str, str]]   # (id, ko, en)
    unmodeled_boots: list[tuple[int, str, str]]
    modeled_count: int
    legendary_count: int


def coverage_report(sd) -> CoverageReport:
    """adc_sim 미매칭 키/카탈로그 이름 + adc_sim 에 없는 SR 완성템·2티어 신발 목록."""
    m = sd._mapping()
    modeled = set(m.id_to_keys)
    legend = [it for it in sd.items_sr() if is_completed_legendary(it)]
    boots = [it for it in sd.items_sr() if it.is_boots and it.from_ids and not it.into_ids]
    return CoverageReport(
        unmatched_keys=sorted(m.unmatched_keys),
        unmatched_catalog=sorted(m.unmatched_catalog),
        unmodeled_legendaries=[(it.id, it.name_ko, it.name_en) for it in legend if it.id not in modeled],
        unmodeled_boots=[(it.id, it.name_ko, it.name_en) for it in boots if it.id not in modeled],
        modeled_count=len(modeled),
        legendary_count=len(legend),
    )


# ── 수치 차이(adc_sim vs 현재 패치) ───────────────────────────────────────
@dataclass
class NumericDiff:
    """한 항목의 수치 차이. field='cost' 또는 스탯 키. kind: value|missing_in_adc|extra_in_adc."""
    source: str           # "ITEMS" | "ITEM_CATALOG"
    name: str             # adc_sim 키 또는 카탈로그 이름
    item_id: int
    field: str
    adc_value: float
    patch_value: float
    kind: str
    main: bool
    intentional: str = ""


def _stat_diffs(source, name, iid, adc_stats, patch_stats, keys, intentional=""):
    """스탯 dict 두 개를 keys 범위에서 비교해 NumericDiff 목록 반환."""
    out = []
    for k in sorted(set(adc_stats) | set(patch_stats)):
        if k not in keys:
            continue
        a, p = float(adc_stats.get(k, 0) or 0), float(patch_stats.get(k, 0) or 0)
        if abs(a - p) <= 1e-6:
            continue
        kind = "value" if a and p else ("missing_in_adc" if p else "extra_in_adc")
        out.append(NumericDiff(source, name, iid, k, a, p, kind, k in MAIN_STATS, intentional))
    return out


def numeric_diffs(sd) -> list[NumericDiff]:
    """adc_sim ITEMS/ITEM_CATALOG 의 가격·스탯을 현재 패치(DDragon 설명문 스탯)와 비교.

    adc_sim 은 바꾸지 않는다 — 패치 diff 정보로만 쓴다.
    """
    m = sd._mapping()
    out: list[NumericDiff] = []
    for key, iid in sorted(m.key_to_id.items()):
        it, spec = sd.item(iid), ITEMS[key]
        why = INTENTIONAL_VARIANTS.get(key, "")
        if int(spec["cost"]) != it.gold_total:
            out.append(NumericDiff("ITEMS", key, iid, "cost", spec["cost"], it.gold_total,
                                   "value", True, why))
        out += _stat_diffs("ITEMS", key, iid, spec.get("stats", {}), it.stats, set(STAT_KEYS), why)
    for name, iid in sorted(m.catalog_to_id.items()):
        it, spec = sd.item(iid), ITEM_CATALOG[name]
        if spec.get("tier") == "consumable" and not spec.get("stats"):
            # 소모품은 스탯이 없고 가격만 의미 있다.
            pass
        if int(spec.get("cost", 0)) != it.gold_total:
            out.append(NumericDiff("ITEM_CATALOG", name, iid, "cost", spec.get("cost", 0),
                                   it.gold_total, "value", True))
        out += _stat_diffs("ITEM_CATALOG", name, iid, spec.get("stats", {}), it.stats,
                           set(CATALOG_STAT_KEYS))
    return out


# ── 패치 고정/낡음 경고 ───────────────────────────────────────────────────
_PATCH_MARKER = re.compile(r"(?:patch|PATCH|패치)\s*[=:]?\s*['\"]?V?(\d{2})\.(\d{1,2})")


def _ddragon_major_minor(version: str) -> tuple[int, int]:
    """'16.24.1' → (16, 24)."""
    a, b = version.split(".")[:2]
    return int(a), int(b)


def adc_patch_marker() -> tuple[str | None, str]:
    """items_data.py 소스에서 패치 표기를 찾는다. 반환: (DDragon 식 'major.minor' | None, 근거 문자열).

    라이엇 시즌 패치 '26.13' 은 DDragon '16.13' 에 대응([Hypothesis] 연도-10 규칙, 2025→15·2026→16).
    현재 items_data.py 에는 패치 표기가 없고 날짜 표기(CATALOG_SOURCE_MODIFIED_AT)만 있다.
    """
    src = Path(_items_data.__file__).read_text(encoding="utf-8")
    found = [(int(a), int(b)) for a, b in _PATCH_MARKER.findall(src)]
    if not found:
        dates = getattr(_items_data, "CATALOG_SOURCE_MODIFIED_AT", {})
        recipe = getattr(_items_data, "ITEM_RECIPE_SOURCE_MODIFIED_AT", "")
        latest = max(list(dates.values()) + ([recipe] if recipe else []), default="")
        return None, f"패치 표기 없음(최근 소스 수정일 {latest or '미상'})"
    major, minor = max(found)
    if major >= 25:
        major -= 10
    return f"{major}.{minor}", f"items_data.py 패치 표기 {major + 10 if major < 25 else major}.{minor}"


@dataclass
class StalenessReport:
    """DDragon 패치 vs adc_sim items_data 기준 패치 비교 결과."""
    ddragon_version: str
    adc_patch: str | None
    marker_note: str
    n_cost_diffs: int
    n_main_stat_diffs: int
    n_all_diffs: int
    is_stale: bool
    message: str
    diffs: list = field(default_factory=list, repr=False)


def staleness_report(sd) -> StalenessReport:
    """패치 표기가 있으면 버전 비교, 없으면 **수치 차이 개수**를 낡음 신호로 쓴다.

    의도적 변형(INTENTIONAL_VARIANTS)과 '보조' 스탯 누락은 낡음 판정에서 뺀다.
    """
    diffs = numeric_diffs(sd)
    real = [d for d in diffs if not d.intentional]
    n_cost = sum(1 for d in real if d.field == "cost")
    n_main = sum(1 for d in real if d.field != "cost" and d.main and d.kind == "value")
    marker, note = adc_patch_marker()
    mm = "%d.%d" % _ddragon_major_minor(sd.version)
    if marker:
        stale = marker != mm
        msg = (f"adc_sim 아이템 데이터 기준 패치 {marker} ≠ DDragon {sd.version}"
               if stale else f"adc_sim 아이템 데이터 기준 패치 = DDragon {mm}")
    else:
        stale = (n_cost + n_main) > 0
        msg = (f"adc_sim items_data.py 에 패치 표기가 없음({note}). DDragon {sd.version} 대비 "
               f"가격 차이 {n_cost}건, 주요 스탯 값 차이 {n_main}건 — "
               "`python3 -m coach.data.item_map` 으로 상세 확인")
    return StalenessReport(sd.version, marker, note, n_cost, n_main, len(diffs), stale, msg, diffs)


# ── CLI ───────────────────────────────────────────────────────────────────
def _fmt(v):
    """수치 표시용 짧은 포맷."""
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def main() -> int:
    """커버리지 + adc_sim vs 패치 수치 차이 리포트를 출력한다."""
    from coach.data.static import StaticData

    sd = StaticData.load()
    cov = coverage_report(sd)
    print(f"== DDragon {sd.version} ↔ adc_sim 매핑 ==")
    print(f"모델된 DDragon id {cov.modeled_count}개 / SR 완성템 {cov.legendary_count}개")
    print("미매칭 ITEMS 키:", cov.unmatched_keys or "없음")
    print("미매칭 ITEM_CATALOG 이름:", cov.unmatched_catalog or "없음")
    print(f"adc_sim 미모델 SR 완성템 {len(cov.unmodeled_legendaries)}개:")
    for iid, ko, en in cov.unmodeled_legendaries:
        print(f"  {iid:>6} {ko} / {en}")
    print("adc_sim 미모델 2티어 신발:", [f"{iid} {ko}" for iid, ko, _ in cov.unmodeled_boots])
    rep = staleness_report(sd)
    print("\n== 낡음 판정 ==\n" + rep.message)
    print("\n== 수치 차이 (adc_sim → 패치) ==")
    for d in rep.diffs:
        tag = f"  [의도: {d.intentional}]" if d.intentional else ""
        sub = "" if d.main else " (보조)"
        print(f"  {d.source:12} {d.name:14} #{d.item_id:<6} {d.field:18} "
              f"{_fmt(d.adc_value):>7} → {_fmt(d.patch_value):<7} {d.kind}{sub}{tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""CDragon 챔피언 bin + DDragon 툴팁 → 스킬 피해 공식(선형 근사) 추출기. [Experimental]

목적: 적 챔피언 스킬 버스트 근사(enemy_burst)용으로, 각 스킬의 "1회 시전 주 피해"를
`base[rank] + Σ ratio_stat × stat (+ %체력 성분)` 형태로 뽑는다. 네트워크 없이 이미 받은 JSON 만
다룬다(받기는 build_spell_table.py). 실패는 숨기지 않고 `unsupported` 사유로 남긴다.

어떤 계산을 "피해"로 보는가 — 휴리스틱(검증 전 가정, [Hypothesis]):
  * DDragon 툴팁의 `<physicalDamage>…</physicalDamage>` / `<magicDamage>` / `<trueDamage>` 태그로
    감싼 **첫 번째 구간**이 그 스킬의 주 피해라고 본다(예: 제드 Q 의 '첫 대상 피해', 관통 피해는 무시).
  * 구간 안에 `{{ a }} to {{ b }}` 처럼 고정값이 여러 개면 **마지막(최대)** 를 쓴다(징크스 R 최대 피해).
  * `% max/current/missing Health` 문구가 붙은 자리표시자는 대상(=나) 체력 비례 성분으로 해석.
  * `per second` 가 붙은 구간은 지속 피해 → 콤보에서 제외(`per_second` 플래그).
  * 재시전·다단히트·조건부 강화(패시브 스택, 처형 배율 등)는 1회분만 잡힌다 → 과소평가 경향.

bin 공식 구조(CDragon, 2026-12 관찰):
  mSpellCalculations[name] = GameCalculation{mFormulaParts:[part…], mMultiplier?}
                           | GameCalculationModified{mModifiedGameCalculation, mMultiplier}
                           | GameCalculationConditional{mDefaultGameCalculation…}
  part 타입은 아래 `_eval_part` 참고. mStat 열거값은 실측 대조로 추정한 것이다([Hypothesis]):
  0(생략)=AP, 1=방어력, 2=AD, 4=공속, 6=마저, 7=이동 속도, 8=치명타 확률, 9=치명타 피해 배수,
  12=최대체력, 29=물리 관통력.
  mStatFormula: 생략=총량, 1=기본, 2=추가.
  8/9 근거(CDragon 16.24 bin, 2026-12-15 대조 — 예전 주석의 '9=치명타확률'은 틀렸다):
    · 8 = 확률: 진 패시브 TotalADPercent 의 mStat 8 × 0.35(위키 '치명타 확률 1%당 +0.35%'),
      트리스타나 E `CritChanceModifier`·신 짜오 W `CritChanceAmp` 가 mStat 8.
    · 9 = 배수: 야스오 Q `TotalDamageCrit` = AD × (mStat 9 × ADRatio), 코르키 `CriticalStrikeTOOLTIP`
      = 평타 × mStat 9, 그리고 시비르 Q·케이틀린 R·자야 E 등 8개 스킬 주 피해의 승수 `1 + 8 × k × (9 − 1)`.
    · 9 는 STAT_KEYS 에 넣지 않는다: 쓰이는 곳이 전부 확률×배수·AD×배수 같은 곱이라 선형식이 안 되고,
      enemy_burst 의 crit_damage 규약(2.0 + 증가분)과 bin 값의 척도가 같은지 확인하지 않았다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

N_LEVELS = 18

# (mStat, mStatFormula) → 정규화 스탯 키. 여기 없는 조합은 미지원(Unsupported).
STAT_KEYS = {
    (0, None): "ap", (0, 2): "ap", (0, 0): "ap",
    (2, None): "ad", (2, 0): "ad", (2, 2): "bonus_ad", (2, 1): "base_ad",
    (1, None): "armor", (1, 0): "armor", (1, 2): "bonus_armor",
    (6, None): "mr", (6, 0): "mr", (6, 2): "bonus_mr",
    (12, None): "hp", (12, 0): "hp", (12, 2): "bonus_hp",
    (29, None): "lethality",
    (8, None): "crit",  # 8 = 치명타 확률(9 는 치명타 피해 배수라 미지원 — 모듈 docstring 근거)
}


class Unsupported(Exception):
    """공식을 선형식으로 환원할 수 없을 때(미지원 파트·비선형 곱·참조 실패 등)."""


def fnv1a32(text: str) -> str:
    """CDragon 이 bin 필드명을 해시할 때 쓰는 FNV-1a 32bit(소문자 입력) → '{xxxxxxxx}' 표기."""
    h = 0x811C9DC5
    for ch in text.lower().encode("utf-8"):
        h ^= ch
        h = (h * 0x01000193) & 0xFFFFFFFF
    return "{%08x}" % h


@dataclass
class Lin:
    """선형식 const + lvl[챔피언 레벨] + Σ coefs[stat]·stat. lvl 은 18개 튜플 또는 None."""
    const: float = 0.0
    lvl: tuple | None = None
    coefs: dict = field(default_factory=dict)

    def is_const(self) -> bool:
        return not self.coefs

    def add(self, other: "Lin") -> "Lin":
        lvl = self.lvl
        if other.lvl is not None:
            lvl = other.lvl if lvl is None else tuple(a + b for a, b in zip(lvl, other.lvl))
        coefs = dict(self.coefs)
        for k, v in other.coefs.items():
            coefs[k] = coefs.get(k, 0.0) + v
        return Lin(self.const + other.const, lvl, coefs)

    def scale(self, k: float) -> "Lin":
        return Lin(self.const * k, None if self.lvl is None else tuple(x * k for x in self.lvl),
                   {s: v * k for s, v in self.coefs.items()})

    def mul(self, other: "Lin") -> "Lin":
        """곱은 한쪽이 순수 상수(레벨·스탯 무관)일 때만 선형으로 유지된다."""
        if other.is_const() and other.lvl is None:
            return self.scale(other.const)
        if self.is_const() and self.lvl is None:
            return other.scale(self.const)
        if self.is_const() and other.is_const():
            # 레벨 의존 × 레벨 의존 → 레벨별 곱(여전히 상수항만)
            a = self.level_values()
            b = other.level_values()
            return Lin(0.0, tuple(x * y for x, y in zip(a, b)), {})
        raise Unsupported("nonlinear product")

    def level_values(self) -> tuple:
        base = self.lvl if self.lvl is not None else (0.0,) * N_LEVELS
        return tuple(self.const + x for x in base)


def _lv_tuple(fn) -> tuple:
    return tuple(float(fn(level)) for level in range(1, N_LEVELS + 1))


class SpellContext:
    """한 SpellObject(mSpell) 의 DataValues/계산식을 이름(대소문자 무시·해시)으로 찾아 준다."""

    def __init__(self, spell: dict):
        self.spell = spell or {}
        self.values = {}
        for dv in (self.spell.get("DataValues") or self.spell.get("mDataValues") or []):
            name = dv.get("name") or dv.get("mName")
            if not name:
                continue
            vals = dv.get("values") or dv.get("mValues") or [0.0] * 7
            self.values[self._norm(name)] = vals
        self.calcs = {self._norm(k): v for k, v in (self.spell.get("mSpellCalculations") or {}).items()}

    @staticmethod
    def _norm(name: str) -> str:
        """비교 키: 해시 표기는 그대로, 일반 이름은 해시로 바꿔 둘 다 같은 공간에서 비교."""
        name = str(name)
        if name.startswith("{") and name.endswith("}"):
            return name.lower()
        return fnv1a32(name)

    def value(self, name: str, rank: int) -> float:
        vals = self.values.get(self._norm(name))
        if vals is None:
            raise Unsupported(f"datavalue {name} missing")
        if rank >= len(vals):
            return float(vals[-1])
        return float(vals[rank])

    def has_calc(self, name: str) -> bool:
        return self._norm(name) in self.calcs

    def has_value(self, name: str) -> bool:
        return self._norm(name) in self.values

    def calc(self, name: str) -> dict:
        c = self.calcs.get(self._norm(name))
        if c is None:
            raise Unsupported(f"calc {name} missing")
        return c


def _eval_part(part: dict, ctx: SpellContext, rank: int, depth: int) -> Lin:
    """bin 공식 파트 1개를 Lin 으로. 미지원 타입은 Unsupported."""
    if depth > 12:
        raise Unsupported("recursion")
    t = part.get("__type")
    if t == "NamedDataValueCalculationPart":
        return Lin(ctx.value(part["mDataValue"], rank))
    if t == "NumberCalculationPart":
        return Lin(float(part.get("mNumber", 0.0)))
    if t in ("StatByNamedDataValueCalculationPart", "StatByCoefficientCalculationPart",
             "StatBySubPartCalculationPart"):
        key = STAT_KEYS.get((part.get("mStat", 0), part.get("mStatFormula")))
        if key is None:
            raise Unsupported(f"stat {part.get('mStat')}/{part.get('mStatFormula')}")
        if t == "StatByNamedDataValueCalculationPart":
            coef = ctx.value(part["mDataValue"], rank)
        elif t == "StatByCoefficientCalculationPart":
            coef = float(part.get("mCoefficient", 0.0))
        else:
            sub = _eval_part(part["mSubpart"], ctx, rank, depth + 1)
            if not sub.is_const() or sub.lvl is not None:
                raise Unsupported("level-dependent ratio")
            coef = sub.const
        return Lin(0.0, None, {key: coef})
    if t == "SumOfSubPartsCalculationPart":
        out = Lin()
        for sp in part.get("mSubparts", []):
            out = out.add(_eval_part(sp, ctx, rank, depth + 1))
        return out
    if t == "ProductOfSubPartsCalculationPart":
        return _eval_part(part["mPart1"], ctx, rank, depth + 1).mul(
            _eval_part(part["mPart2"], ctx, rank, depth + 1))
    if t == "ByCharLevelInterpolationCalculationPart":
        a = float(part.get("mStartValue", 0.0))
        b = float(part.get("mEndValue", 0.0))
        return Lin(0.0, _lv_tuple(lambda lv: a + (b - a) * (lv - 1) / 17.0))
    if t == "{ee18a47b}":  # 레벨 보간(데이터값 시작/끝) — 해시 타입, 구조로 판별
        a = ctx.value(part["StartDataValue"], rank)
        b = ctx.value(part["EndDataValue"], rank)
        return Lin(0.0, _lv_tuple(lambda lv: a + (b - a) * (lv - 1) / 17.0))
    if t == "ByCharLevelBreakpointsCalculationPart":
        return Lin(0.0, _breakpoints(part))
    if t == "ByCharLevelFormulaCalculationPart":
        vals = part.get("values") or []
        if not vals:
            raise Unsupported("empty level formula")
        return Lin(0.0, tuple(float(vals[min(i, len(vals) - 1)]) for i in range(N_LEVELS)))
    if t == "{f3cbe7b2}":  # 다른 계산식 참조
        return eval_calc(ctx, part["mSpellCalculationKey"], rank, depth + 1)
    if t == "EffectValueCalculationPart":
        effs = ctx.spell.get("mEffectAmount") or []
        idx = int(part.get("mEffectIndex", 1)) - 1
        if 0 <= idx < len(effs):
            vals = effs[idx].get("value") or []
            if vals:
                return Lin(float(vals[min(rank, len(vals) - 1)]))
        raise Unsupported("effect value missing")
    raise Unsupported(f"part {t}")


def _breakpoints(part: dict) -> tuple:
    """ByCharLevelBreakpoints: 1레벨 값 + 각 브레이크포인트의 일시 가산 + 이후 레벨당 가산."""
    v = float(part.get("mLevel1Value", 0.0))
    per = float(part.get("{02deb550}", 0.0) or part.get("mInitialBonusPerLevel", 0.0))
    bps = {int(bp.get("mLevel", 0)): bp for bp in part.get("mBreakpoints", [])}
    out = [v]
    for lv in range(2, N_LEVELS + 1):
        bp = bps.get(lv)
        if bp is not None:
            v += float(bp.get("mAdditionalBonusAtThisLevel", 0.0))
            if "mBonusPerLevelAtAndAfter" in bp:
                per = float(bp["mBonusPerLevelAtAndAfter"])
        v += per
        out.append(v)
    return tuple(out)


def eval_calc(ctx: SpellContext, name: str, rank: int, depth: int = 0) -> Lin:
    """계산식 이름 → Lin. 이름이 계산식이 아니라 DataValue 면 그 값(상수)."""
    if depth > 12:
        raise Unsupported("recursion")
    if not ctx.has_calc(name):
        if ctx.has_value(name):
            return Lin(ctx.value(name, rank))
        raise Unsupported(f"calc {name} missing")
    c = ctx.calc(name)
    t = c.get("__type")
    if t == "GameCalculation":
        out = Lin()
        for part in c.get("mFormulaParts", []):
            out = out.add(_eval_part(part, ctx, rank, depth + 1))
        if "mMultiplier" in c:
            out = out.mul(_eval_part(c["mMultiplier"], ctx, rank, depth + 1))
        return out
    if t == "GameCalculationModified":
        base = eval_calc(ctx, c["mModifiedGameCalculation"], rank, depth + 1)
        if "mMultiplier" in c:
            base = base.mul(_eval_part(c["mMultiplier"], ctx, rank, depth + 1))
        return base
    if t == "GameCalculationConditional":
        key = c.get("mDefaultGameCalculation") or c.get("mConditionalGameCalculation")
        if not key:
            raise Unsupported("conditional without default")
        return eval_calc(ctx, key, rank, depth + 1)
    raise Unsupported(f"calc type {t}")


def display_as_percent(ctx: SpellContext, name: str) -> bool:
    """계산식에 mDisplayAsPercent 가 켜져 있으면 값이 분수(0.08)이고 툴팁은 %로 보여 준다."""
    if not ctx.has_calc(name):
        return False
    return bool(ctx.calc(name).get("mDisplayAsPercent"))


# ── 툴팁 파싱 ────────────────────────────────────────────────────────────
_SPAN_RE = re.compile(r"<(physical|magic|true)Damage>(.*?)</\1Damage>", re.S)
_PH_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*(\*\s*100)?\s*\}\}")
_DTYPE = {"physical": "physical", "magic": "magic", "true": "true"}


def parse_damage_spans(tooltip: str) -> list[dict]:
    """툴팁의 피해 구간들 → [{type, flat:[이름…], pct:[(이름, kind, x100)…], per_second}]."""
    out = []
    for m in _SPAN_RE.finditer(tooltip or ""):
        dtype, text = m.group(1), m.group(2)
        after = (tooltip[m.end():m.end() + 25]).lower()
        flat, pct = [], []
        phs = list(_PH_RE.finditer(text))
        for i, ph in enumerate(phs):
            name, x100 = ph.group(1), bool(ph.group(2))
            nxt = phs[i + 1].start() if i + 1 < len(phs) else len(text)
            tail = text[ph.end():nxt].lower()
            kind = None
            if "per 1%" in tail:
                kind = "amp"  # '잃은 체력 1%당 X% 증폭' — 피해량이 아니라 배율(코그모 R)
            elif "health" in tail:
                if "missing" in tail:
                    kind = "missing"
                elif "current" in tail:
                    kind = "current"
                elif "max" in tail:
                    kind = "max"
                else:
                    kind = "unknown_pct"
            elif tail.strip().startswith("%"):
                kind = "unknown_pct"
            if kind:
                pct.append((name, kind, x100))
            else:
                flat.append(name)
        lower = text.lower()
        # 같은 문장(직전 마침표/줄바꿈 이후)에서 구간 앞에 복수형 'Attacks' 가 있으면 평타당 효과
        before = (tooltip or "")[:m.start()]
        cut = max(before.rfind("."), before.rfind("<br"), before.rfind(":"))
        sentence = before[cut + 1:]
        per_attack = re.search(r"\bAttacks\b", sentence) is not None
        out.append({
            # 몬스터/미니언 전용: 바로 뒤 문구 또는 자리표시자 이름(monsterminiondamage 등)으로 판별
            "vs_monster": any(w in after.split(".")[0] for w in ("to monster", "against monster", "to minion",
                                                    "against minion", "to jungle"))
                          or any(w in n.lower() for n in flat + [p[0] for p in pct]
                                 for w in ("monster", "minion")),
            "per_attack": per_attack,
            "type": _DTYPE[dtype],
            "flat": flat,
            "pct": pct,
            "per_second": "per second" in lower or after.strip().startswith("per second")
                          or "per second" in after[:15],
            "range": " to " in lower or " - " in text,
            "text": re.sub(r"\s+", " ", text)[:120],
        })
    return out


# ── 챔피언 단위 추출 ──────────────────────────────────────────────────────
SLOTS = ("Q", "W", "E", "R")

# 그럴듯함 검사용 기준 스탯(11레벨 근처 전형값). 이 값으로 '최대 고정 피해' 선택·범위 검사만 한다.
REF_STATS = {
    "ap": 120.0, "ad": 160.0, "bonus_ad": 80.0, "base_ad": 80.0,
    "armor": 70.0, "bonus_armor": 30.0, "mr": 50.0, "bonus_mr": 15.0,
    "hp": 1800.0, "bonus_hp": 600.0, "lethality": 10.0, "crit": 0.4,
}
REF_LEVEL = 11
MAX_PLAUSIBLE_FLAT = 3000.0   # 한 번 시전으로 이보다 크면 해석 오류로 본다
MAX_PLAUSIBLE_RATIO = 6.0
MAX_PLAUSIBLE_PCT = 1.0       # 대상 체력의 100% 초과 분수는 해석 오류


def _root_record(bin_json: dict) -> dict | None:
    for key, val in bin_json.items():
        if isinstance(val, dict) and val.get("__type") == "CharacterRecord" and key.endswith("/Root"):
            return val
    return None


def _spell_objects(bin_json: dict) -> dict:
    return {k: v for k, v in bin_json.items()
            if isinstance(v, dict) and v.get("__type") == "SpellObject"}


def lin_value(lin: Lin, stats: dict, level: int) -> float:
    """Lin 을 실제 스탯·레벨로 평가. stats 에 없는 키는 0."""
    v = lin.const
    if lin.lvl is not None:
        v += lin.lvl[max(1, min(N_LEVELS, int(level))) - 1]
    for k, c in lin.coefs.items():
        v += c * float(stats.get(k, 0.0))
    return v


def _compact(lins: list[Lin]) -> dict:
    """랭크별 Lin 목록 → 표 항목 {base:[..], ratios:{stat: 값|[..]}, level?:[18]}."""
    lvls = {l.lvl for l in lins}
    if len(lvls) > 1:
        raise Unsupported("rank x level dependent base")
    out = {"base": [round(l.const, 4) for l in lins]}
    lvl = next(iter(lvls))
    if lvl is not None:
        out["level"] = [round(x, 4) for x in lvl]
    ratios = {}
    for key in sorted({k for l in lins for k in l.coefs}):
        vals = [round(l.coefs.get(key, 0.0), 5) for l in lins]
        if all(v == 0.0 for v in vals):
            continue
        ratios[key] = vals[0] if len(set(vals)) == 1 else vals
    out["ratios"] = ratios
    return out


def compact_value(entry: dict, rank: int, stats: dict, level: int) -> float:
    """_compact 결과(또는 spell_table 항목의 같은 모양)를 rank(1-기반)·스탯·레벨로 평가."""
    base = entry["base"]
    i = max(0, min(len(base) - 1, rank - 1))
    v = float(base[i])
    if entry.get("level"):
        v += float(entry["level"][max(1, min(N_LEVELS, int(level))) - 1])
    for key, r in entry.get("ratios", {}).items():
        coef = r[i] if isinstance(r, list) else r
        v += float(coef) * float(stats.get(key, 0.0))
    return v


def _find_ctx(name: str, contexts: list[SpellContext]) -> SpellContext | None:
    for ctx in contexts:
        if ctx.has_calc(name):
            return ctx
    for ctx in contexts:
        if ctx.has_value(name):
            return ctx
    return None


def extract_spell(slot: str, dd_spell: dict, main: dict, contexts: list[SpellContext]) -> dict:
    """한 스킬 추출. 성공이면 {'status':'ok', ...}, 아니면 {'status':'unsupported','reason':...}."""
    info = {"slot": slot, "id": dd_spell.get("id"), "name": dd_spell.get("name")}
    spans = parse_damage_spans(dd_spell.get("tooltip", ""))
    if not spans:
        return {**info, "status": "no_damage"}
    # 몬스터/미니언 전용 구간(누누 Q 등)은 챔피언 버스트가 아니므로 건너뛴다.
    champ_spans = [sp for sp in spans if not sp["vs_monster"]]
    if not champ_spans:
        return {**info, "status": "no_damage", "reason": "monster/minion-only damage"}
    span = champ_spans[0]
    flags = []
    if span["per_second"]:
        flags.append("per_second")
    if len(spans) > 1:
        flags.append("multi_span")
    if span["per_attack"]:
        # '공격(Attacks)이 …피해' = 평타마다 붙거나 평타를 강화/대체하는 효과(징크스 Q 로켓, 세트 Q,
        # 신짜오 Q 등). 값은 추출하되 플래그를 남기고, 콤보에서는 '강화 평타 1회분'으로만 센다. [Hypothesis]
        flags.append("per_attack")
    maxrank = int(dd_spell.get("maxrank") or (3 if slot == "R" else 5))
    ranks = range(1, maxrank + 1)
    try:
        # 고정 피해: 후보 중 기준 스탯·최대 랭크에서 가장 큰 것(범위 "a to b" 면 b)
        best, best_val, best_name = None, None, None
        errors = []
        for name in span["flat"]:
            if "cost" in name.lower():
                errors.append(f"{name}: resource cost, not damage")
                continue
            ctx = _find_ctx(name, contexts)
            if ctx is None:
                errors.append(f"{name}: not found")
                continue
            try:
                lins = [eval_calc(ctx, name, r) for r in ranks]
            except Unsupported as exc:
                errors.append(f"{name}: {exc}")
                continue
            if display_as_percent(ctx, name):
                continue  # 퍼센트 표시값(증폭률 등)은 고정 피해가 아니다
            val = lin_value(lins[-1], REF_STATS, REF_LEVEL)
            if best_val is None or val > best_val:
                best, best_val, best_name = lins, val, name
        pct_parts = []
        for name, kind, x100 in span["pct"]:
            if kind == "amp" or "cost" in name.lower():
                flags.append("amp_ignored" if kind == "amp" else "cost_ignored")
                continue  # 증폭 배율/자원 소모는 피해 성분이 아니다 → 기본 피해만(과소평가 쪽)
            if kind == "unknown_pct":
                raise Unsupported("percent component of unknown basis")
            ctx = _find_ctx(name, contexts)
            if ctx is None:
                raise Unsupported(f"pct calc {name} not found")
            lins = [eval_calc(ctx, name, r) for r in ranks]
            # 표시 규약: x100 또는 mDisplayAsPercent 면 이미 분수, 아니면 툴팁 숫자 그대로(%) → /100
            if not (x100 or display_as_percent(ctx, name)):
                ref = lin_value(lins[-1], REF_STATS, REF_LEVEL)
                if ref > 1.0:
                    lins = [l.scale(0.01) for l in lins]
            frac = lin_value(lins[-1], REF_STATS, REF_LEVEL)
            if not (0.0 < frac <= MAX_PLAUSIBLE_PCT):
                raise Unsupported(f"implausible pct {frac:.3f}")
            pct_parts.append({"kind": kind, "calc": name, **_compact(lins)})
        if best is None and not pct_parts:
            raise Unsupported("; ".join(errors) or "no resolvable damage value")
        cds = [round(float(x), 2) for x in (dd_spell.get("cooldown") or []) if x is not None]
        entry = {**info, "status": "ok", "damage_type": span["type"], "ranks": maxrank,
                 "flags": flags, "cooldown": cds, "tooltip_span": span["text"]}
        if best is not None:
            if not (0.0 < best_val <= MAX_PLAUSIBLE_FLAT):
                raise Unsupported(f"implausible flat {best_val:.1f}")
            comp = _compact(best)
            for k, r in comp["ratios"].items():
                vals = r if isinstance(r, list) else [r]
                if any(abs(v) > MAX_PLAUSIBLE_RATIO for v in vals):
                    raise Unsupported(f"implausible ratio {k}={r}")
            entry.update({"calc": best_name, **comp})
        else:
            entry.update({"base": [0.0] * maxrank, "ratios": {}})
        if pct_parts:
            entry["pct"] = pct_parts
        return entry
    except Unsupported as exc:
        return {**info, "status": "unsupported", "reason": str(exc)}


def extract_champion(bin_json: dict, dd_champ: dict) -> dict:
    """챔피언 1명: bin(CDragon) + DDragon championFull 항목 → {'key','name','spells':[...]}."""
    root = _root_record(bin_json) or {}
    objs = _spell_objects(bin_json)
    all_ctx = [SpellContext(v.get("mSpell")) for v in objs.values()]
    paths = root.get("spells") or []
    spells = []
    for i, dd_spell in enumerate(dd_champ.get("spells", [])[:4]):
        slot = SLOTS[i]
        path = paths[i] if i < len(paths) else None
        main = (objs.get(path) or {}).get("mSpell") if path else None
        contexts = []
        if main:
            contexts.append(SpellContext(main))
            ability_dir = path.rsplit("/", 1)[0]
            contexts += [SpellContext(v.get("mSpell")) for k, v in objs.items()
                         if k.startswith(ability_dir + "/") and k != path]
        contexts += all_ctx
        spells.append(extract_spell(slot, dd_spell, main, contexts))
    return {"key": dd_champ.get("id"), "name": dd_champ.get("name"), "spells": spells}

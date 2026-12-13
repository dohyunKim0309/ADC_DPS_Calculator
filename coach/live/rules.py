"""YAML 규칙 엔진(DESIGN §5).

규칙 = ``{id, enabled, description, when, say, priority, cooldown, once_per, tags, ttl}``.

* ``when`` 은 **안전한 식**: Python ``ast`` 로 파싱한 뒤 노드 종류를 화이트리스트로 검사한다
  (BoolOp and/or, UnaryOp not/-/+, BinOp + - * / %, Compare < <= > >= == !=, Name, Constant).
  호출·속성 접근·첨자·람다·컴프리헨션 등은 전부 거부. ``eval``/``exec`` 는 쓰지 않는다 — 검사된 AST 를
  이 모듈의 작은 인터프리터가 직접 계산한다. 변수 이름은 화이트리스트(``KNOWN_VARIABLES`` + 등록된
  extra)만 허용하고 ``_`` 로 시작하는 이름은 금지.
* 값이 None/누락인 변수는 "모름"으로 전파된다(3값 논리). 최종 결과가 모름이면 **거짓**. 평가 중 예외 없음.
* ``say`` 는 ``str.format`` 형식 템플릿이지만 필드 이름은 단순 식별자만(``.``/``[`` 금지), 변환(!r) 금지.
  형식 지정자 ``mmss`` 는 초를 "m:ss" 로 바꾼다(예 ``{dragon_spawn_in:mmss}``). None 은 "?".
* 엣지 트리거: 조건이 거짓→참으로 바뀌는 순간에만 발화, ``cooldown``(게임 시간 초) 동안 재발화 금지,
  ``once_per``(변수 이름 또는 "game")가 있으면 그 변수 값(회차)마다 최대 1회.
* 관리 API(LLM 에이전트·사용자용): list_rules / validate_rule / propose_change(+리플레이 드라이런) /
  apply_change(타임스탬프 백업 후 저장) / enable / disable.
"""
from __future__ import annotations

import ast
import copy
import datetime as _dt
import difflib
import re
import string
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

import yaml

from coach.live.spells import SummonerSpellTracker
from coach.live.state import Alert, GameState, parse_allgamedata
from coach.live.timers import TIMER_VARIABLES, GameTimers

# ───────────────────────── 변수 화이트리스트 ─────────────────────────
BASE_VARIABLES = {
    "game_time": "게임 시간(초)",
    "game_mode": "게임 모드 문자열(예 'CLASSIC')",
    "gold": "내 현재 골드(관전이면 None)",
    "level": "내 레벨",
    "is_dead": "내가 죽어 있는가",
    "my_hp": "내 현재 체력",
    "my_max_hp": "내 최대 체력",
    "my_hp_pct": "내 체력 %(0~100)",
    "my_resource_pct": "내 마나/자원 %(0~100)",
    "my_items_count": "내 아이템 칸 수(장신구 제외)",
    "my_kills": "내 킬", "my_deaths": "내 데스", "my_assists": "내 어시스트",
    "my_cs": "내 CS", "cs_per_min": "분당 CS",
    "allies_dead": "죽어 있는 아군 수(나 제외)",
    "enemies_dead": "죽어 있는 적 수",
    "lane_opponent_level": "같은 포지션 적 레벨",
    "level_diff": "내 레벨 − 같은 포지션 적 레벨",
    "enemy_adc_level": "적 원딜 레벨",
}
SPELL_VARIABLES = {
    "my_flash_up": "내 점멸 사용 가능(미추적이면 True 로 봄)",
    "enemy_flash_down_count": "점멸이 빠진(추적 중) 적 수",
    "enemy_spells_down_count": "빠진(추적 중) 적 소환사 주문 수",
}
# 다른 모듈(reco/vision/threat)이 extra 로 채우는 변수. 기본값.
EXTRA_VARIABLE_DEFAULTS = {
    "gold_to_next_item": None,          # reco: 다음 목표 완성템까지 필요한 골드
    "can_afford_component": False,      # reco: 추천 하위템을 지금 살 수 있음
    "can_complete_item": False,         # reco: 완성템을 지금 완성할 수 있음
    "reco_target_name": None,           # reco: 1순위 목표 완성템 이름
    "reco_buy_now_name": None,          # reco: 지금 살 것 이름
    "reco_buy_now_cost": None,          # reco: 지금 살 것 상점 지불액
    "reco_age": None,                   # reco: 추천 계산 후 경과 초
    "enemy_jungle_last_seen_zone": None,  # vision: 적 정글 마지막 목격 구역
    "enemy_jungle_last_seen_age": None,   # (구 이름, enemy_jungle_seen_ago 와 같은 값으로 채움)
    "enemy_jungle_last_seen_zone_ko": None,
    "enemy_jungle_seen_ago": None,
    "ally_jungle_zone": None,
    "my_zone": None,
    "enemies_visible_count": None,
    "enemies_near_bot": None,
    "missing_enemies": None,
    "vision_frame_age": None,
    "most_dangerous_enemy": None,
    "enemy_combo_pct_max": None,
    "enemy_danger_count": None,
}
EXTRA_VARIABLES = {
    "gold_to_next_item": "다음 목표 아이템까지 필요한 골드(reco)",
    "can_afford_component": "추천 하위템 구매 가능(reco)",
    "can_complete_item": "완성템 구매 가능(reco)",
    "reco_target_name": "1순위 목표 완성템 이름(reco)",
    "reco_buy_now_name": "지금 살 것 이름(reco)",
    "reco_buy_now_cost": "지금 살 것 상점 지불액(reco)",
    "reco_age": "추천 계산 후 경과 초(reco)",
    "enemy_jungle_last_seen_zone": "적 정글 마지막 목격 구역 코드(vision)",
    "enemy_jungle_last_seen_zone_ko": "적 정글 마지막 목격 구역 한국어 이름(vision)",
    "enemy_jungle_seen_ago": "적 정글 마지막 목격 후 초(vision)",
    "enemy_jungle_last_seen_age": "enemy_jungle_seen_ago 의 별칭(DESIGN 초안 이름)",
    "ally_jungle_zone": "아군 정글 현재 구역(vision)",
    "my_zone": "내 현재 구역(vision)",
    "enemies_visible_count": "미니맵에 보이는 적 수(vision)",
    "enemies_near_bot": "바텀 근처에 보이는 적 수(vision)",
    "missing_enemies": "미니맵에서 사라진 적 수(vision)",
    "vision_frame_age": "마지막 vision 프레임 경과 초(vision)",
    "most_dangerous_enemy": "가장 위협적인 적 챔피언(threat, [Experimental])",
    "enemy_combo_pct_max": "적 한 명의 콤보가 내 체력에서 차지하는 최대 %(threat, [Experimental])",
    "enemy_danger_count": "나를 위협할 수 있는 적 수(threat, [Experimental])",
}
# 별칭: extra 에 왼쪽 이름만 오면 오른쪽 이름도 같은 값으로 채운다(양방향).
VARIABLE_ALIASES = {"enemy_jungle_seen_ago": "enemy_jungle_last_seen_age"}
KNOWN_VARIABLES = {**BASE_VARIABLES, **TIMER_VARIABLES, **SPELL_VARIABLES, **EXTRA_VARIABLES}
CONSTANT_NAMES = {"true": True, "false": False, "null": None, "none": None}

RULE_FIELDS = {"id", "enabled", "description", "when", "say", "priority", "cooldown", "once_per", "tags", "ttl",
               "interruptible"}
MAX_EXPR_LEN = 500
MAX_EXPR_DEPTH = 30
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class RuleError(ValueError):
    """규칙/식 검증 오류."""


# ───────────────────────── 안전한 식 ─────────────────────────
_ALLOWED_BOOL = (ast.And, ast.Or)
_ALLOWED_UNARY = (ast.Not, ast.USub, ast.UAdd)
_ALLOWED_BIN = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod)
_ALLOWED_CMP = (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)


def _check(node: ast.AST, names: set, depth: int = 0) -> None:
    """AST 노드 화이트리스트 검사(재귀). 위반 시 RuleError. names 에 사용 변수 이름을 모은다."""
    if depth > MAX_EXPR_DEPTH:
        raise RuleError("expression too deeply nested")
    if isinstance(node, ast.Expression):
        _check(node.body, names, depth + 1)
    elif isinstance(node, ast.BoolOp):
        if not isinstance(node.op, _ALLOWED_BOOL):
            raise RuleError("bad boolean operator")
        for v in node.values:
            _check(v, names, depth + 1)
    elif isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _ALLOWED_UNARY):
            raise RuleError(f"operator not allowed: {type(node.op).__name__}")
        _check(node.operand, names, depth + 1)
    elif isinstance(node, ast.BinOp):
        if not isinstance(node.op, _ALLOWED_BIN):
            raise RuleError(f"operator not allowed: {type(node.op).__name__}")
        _check(node.left, names, depth + 1)
        _check(node.right, names, depth + 1)
    elif isinstance(node, ast.Compare):
        for op in node.ops:
            if not isinstance(op, _ALLOWED_CMP):
                raise RuleError(f"comparison not allowed: {type(op).__name__}")
        _check(node.left, names, depth + 1)
        for c in node.comparators:
            _check(c, names, depth + 1)
    elif isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            raise RuleError("assignment not allowed")
        if node.id.startswith("_"):
            raise RuleError(f"name not allowed: {node.id}")
        names.add(node.id)
    elif isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float, str, bool, type(None))):
            raise RuleError("constant type not allowed")
        if isinstance(node.value, str) and len(node.value) > 100:
            raise RuleError("string constant too long")
    else:
        raise RuleError(f"syntax not allowed: {type(node).__name__}")


@dataclass(frozen=True)
class CompiledExpr:
    """검사 통과한 식. ``names`` = 사용 변수 이름들."""
    source: str
    tree: ast.Expression
    names: frozenset


def compile_expr(src: str, allowed_names: Optional[Iterable[str]] = None) -> CompiledExpr:
    """식 문자열 → CompiledExpr. 문법/노드/이름 위반은 RuleError.

    allowed_names: None 이면 이름 화이트리스트 검사 생략(노드 검사는 항상).
    """
    if not isinstance(src, str) or not src.strip():
        raise RuleError("empty expression")
    if len(src) > MAX_EXPR_LEN:
        raise RuleError("expression too long")
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except SyntaxError as e:
        raise RuleError(f"syntax error: {e.msg}") from None
    names: set = set()
    _check(tree, names)
    if allowed_names is not None:
        allowed = set(allowed_names) | set(CONSTANT_NAMES)
        unknown = sorted(n for n in names if n not in allowed)
        if unknown:
            raise RuleError(f"unknown variable(s): {', '.join(unknown)}")
    return CompiledExpr(src, tree, frozenset(names - set(CONSTANT_NAMES)))


class _Unknown:
    """3값 논리의 '모름'."""
    __slots__ = ()

    def __repr__(self) -> str:
        """디버그 표기."""
        return "UNKNOWN"


UNKNOWN = _Unknown()


def _truth(v: Any):
    """값 → True/False/UNKNOWN."""
    if v is UNKNOWN or v is None:
        return UNKNOWN
    return bool(v)


def _eval(node: ast.AST, env: dict):
    """검사된 AST 해석(예외 없이 UNKNOWN 으로 흡수되도록 호출부에서 감싼다)."""
    if isinstance(node, ast.Expression):
        return _eval(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in CONSTANT_NAMES:
            return CONSTANT_NAMES[node.id]
        v = env.get(node.id)
        return UNKNOWN if v is None else v
    if isinstance(node, ast.BoolOp):
        is_and = isinstance(node.op, ast.And)
        saw_unknown = False
        for sub in node.values:
            t = _truth(_eval(sub, env))
            if t is UNKNOWN:
                saw_unknown = True
            elif is_and and t is False:
                return False
            elif not is_and and t is True:
                return True
        if saw_unknown:
            return UNKNOWN
        return is_and
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, env)
        if isinstance(node.op, ast.Not):
            t = _truth(v)
            return UNKNOWN if t is UNKNOWN else (not t)
        if v is UNKNOWN or isinstance(v, (str, bool)):
            return UNKNOWN
        return -v if isinstance(node.op, ast.USub) else +v
    if isinstance(node, ast.BinOp):
        a, b = _eval(node.left, env), _eval(node.right, env)
        if a is UNKNOWN or b is UNKNOWN:
            return UNKNOWN
        try:
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                if isinstance(a, str) or isinstance(b, str):
                    return UNKNOWN  # 문자열 반복으로 메모리 폭주 방지
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
            if isinstance(node.op, ast.Mod):
                if isinstance(a, str):
                    return UNKNOWN  # 문자열 포맷 연산 금지
                return a % b
        except (TypeError, ZeroDivisionError, ValueError, OverflowError):
            return UNKNOWN
        return UNKNOWN
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env)
        result = True
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, env)
            is_null_cmp = (isinstance(comp, ast.Constant) and comp.value is None) or \
                          (isinstance(comp, ast.Name) and comp.id in ("null", "none"))
            if is_null_cmp and isinstance(op, (ast.Eq, ast.NotEq)):
                # `x == null` / `x != null` 은 '값이 있는가' 검사로 허용
                isnull = left is UNKNOWN or left is None
                ok = isnull if isinstance(op, ast.Eq) else not isnull
            else:
                if left is UNKNOWN or right is UNKNOWN:
                    return UNKNOWN
                try:
                    if isinstance(op, ast.Lt):
                        ok = left < right
                    elif isinstance(op, ast.LtE):
                        ok = left <= right
                    elif isinstance(op, ast.Gt):
                        ok = left > right
                    elif isinstance(op, ast.GtE):
                        ok = left >= right
                    elif isinstance(op, ast.Eq):
                        ok = left == right
                    else:
                        ok = left != right
                except TypeError:
                    return UNKNOWN
            if not ok:
                result = False
            left = right
        return result
    return UNKNOWN


def evaluate_expr(expr: CompiledExpr, variables: dict) -> bool:
    """식 평가 → bool. 모름/예외는 False(절대 raise 하지 않음)."""
    try:
        v = _eval(expr.tree, variables)
    except Exception:
        return False
    t = _truth(v)
    return t is True


# ───────────────────────── 템플릿 ─────────────────────────
_FMT = string.Formatter()


def template_fields(template: str) -> set:
    """say 템플릿의 필드 이름 집합. 금지 형식이면 RuleError."""
    out = set()
    try:
        parsed = list(_FMT.parse(template))
    except ValueError as e:
        raise RuleError(f"bad template: {e}") from None
    for _lit, fname, spec, conv in parsed:
        if fname is None:
            continue
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", fname or ""):
            raise RuleError(f"template field not allowed: {{{fname}}}")
        if conv:
            raise RuleError("template conversion (!r/!s) not allowed")
        if spec and "{" in spec:
            raise RuleError("nested template spec not allowed")
        out.add(fname)
    return out


def _fmt_value(v: Any, spec: str) -> str:
    """단일 필드 값 서식. spec 'mmss' 지원, None → '?'."""
    if v is None:
        return "?"
    if spec == "mmss":
        try:
            s = max(0, int(round(float(v))))
        except (TypeError, ValueError):
            return "?"
        return f"{s // 60}:{s % 60:02d}"
    if spec:
        try:
            return format(v, spec)
        except (TypeError, ValueError):
            return str(v)
    if isinstance(v, float):
        return f"{v:.0f}"
    return str(v)


def render_template(template: str, variables: dict) -> str:
    """say 템플릿 렌더(실패해도 예외 없음 — 문제 필드는 '?')."""
    out = []
    try:
        parsed = list(_FMT.parse(template))
    except ValueError:
        return template
    for lit, fname, spec, _conv in parsed:
        out.append(lit)
        if fname is not None:
            out.append(_fmt_value(variables.get(fname), spec or ""))
    return "".join(out)


# ───────────────────────── 규칙 ─────────────────────────
@dataclass
class Rule:
    """검증·컴파일된 규칙."""
    id: str
    when: str
    say: str
    enabled: bool = True
    description: str = ""
    priority: int = 2
    cooldown: float = 60.0
    once_per: Optional[str] = None
    tags: tuple = ()
    ttl: float = 8.0
    interruptible: bool = True
    compiled: Optional[CompiledExpr] = field(default=None, repr=False)

    def to_dict(self) -> dict:
        """YAML 직렬화용 dict(기본값이 아닌 선택 필드만 포함하지 않고 전부 포함 — 명시성)."""
        d = {"id": self.id, "enabled": self.enabled, "description": self.description, "when": self.when,
             "say": self.say, "priority": self.priority, "cooldown": self.cooldown}
        if self.once_per is not None:
            d["once_per"] = self.once_per
        if self.tags:
            d["tags"] = list(self.tags)
        if self.ttl != 8.0:
            d["ttl"] = self.ttl
        if not self.interruptible:
            d["interruptible"] = False
        return d


def validate_rule_dict(d: Any, known_variables: Iterable[str], source: str = "user") -> list:
    """규칙 dict 검증 → 오류 문자열 목록(비면 OK). source="llm" 이면 priority 0 금지(DESIGN §6)."""
    errs = []
    if not isinstance(d, dict):
        return ["rule must be a mapping"]
    known = set(known_variables)
    extra = set(d) - RULE_FIELDS
    if extra:
        errs.append(f"unknown field(s): {', '.join(sorted(extra))}")
    rid = d.get("id")
    if not isinstance(rid, str) or not _ID_RE.match(rid):
        errs.append("id must match [a-z][a-z0-9_]* (≤64)")
    for req in ("when", "say"):
        if not isinstance(d.get(req), str) or not d.get(req, "").strip():
            errs.append(f"'{req}' is required (string)")
    if isinstance(d.get("when"), str) and d["when"].strip():
        try:
            compile_expr(d["when"], known)
        except RuleError as e:
            errs.append(f"when: {e}")
    if isinstance(d.get("say"), str):
        try:
            unknown = sorted(template_fields(d["say"]) - known)
            if unknown:
                errs.append(f"say: unknown variable(s): {', '.join(unknown)}")
        except RuleError as e:
            errs.append(f"say: {e}")
    pr = d.get("priority", 2)
    if not isinstance(pr, int) or isinstance(pr, bool) or not 0 <= pr <= 3:
        errs.append("priority must be int 0..3")
    elif source == "llm" and pr == 0:
        errs.append("priority 0 (urgent) is not allowed for LLM-proposed rules")
    for num in ("cooldown", "ttl"):
        if num in d and (not isinstance(d[num], (int, float)) or isinstance(d[num], bool) or d[num] < 0):
            errs.append(f"{num} must be a non-negative number")
    op = d.get("once_per")
    if op is not None and (not isinstance(op, str) or (op != "game" and op not in known)):
        errs.append("once_per must be 'game' or a known variable name")
    if "enabled" in d and not isinstance(d["enabled"], bool):
        errs.append("enabled must be bool")
    if "interruptible" in d and not isinstance(d["interruptible"], bool):
        errs.append("interruptible must be bool")
    tags = d.get("tags", [])
    if not isinstance(tags, (list, tuple)) or not all(isinstance(t, str) for t in tags):
        errs.append("tags must be a list of strings")
    if "description" in d and not isinstance(d["description"], str):
        errs.append("description must be a string")
    return errs


def rule_from_dict(d: dict, known_variables: Iterable[str]) -> Rule:
    """검증된 dict → Rule(컴파일 포함). 오류면 RuleError."""
    errs = validate_rule_dict(d, known_variables)
    if errs:
        raise RuleError(f"rule {d.get('id') if isinstance(d, dict) else '?'}: " + "; ".join(errs))
    r = Rule(id=d["id"], when=d["when"], say=d["say"], enabled=d.get("enabled", True),
             description=d.get("description", ""), priority=int(d.get("priority", 2)),
             cooldown=float(d.get("cooldown", 60.0)), once_per=d.get("once_per"),
             tags=tuple(d.get("tags", ()) or ()), ttl=float(d.get("ttl", 8.0)),
             interruptible=bool(d.get("interruptible", True)))
    r.compiled = compile_expr(r.when, known_variables)
    return r


# ───────────────────────── 변수 제공자 ─────────────────────────
def build_variables(state: GameState, timers: Optional[GameTimers] = None,
                    extra: Optional[dict] = None, spells: Optional[SummonerSpellTracker] = None) -> dict:
    """규칙 변수 dict 를 만든다: 기본(상태) + 타이머 + 소환사 주문 + extra 기본값 → extra 덮어쓰기.

    관전 모드(me None)면 내 관련 값은 None(→ 해당 규칙은 거짓).
    """
    v: dict = {k: None for k in KNOWN_VARIABLES}
    v.update(EXTRA_VARIABLE_DEFAULTS)
    gt = state.game_time
    v["game_time"] = gt
    v["game_mode"] = state.game_mode
    me = state.me
    mp = state.me_player()
    if me is not None:
        v["gold"] = me.current_gold
        v["level"] = me.level
        v["my_hp"] = me.current_health
        v["my_max_hp"] = me.max_health
        v["my_hp_pct"] = me.hp_pct
        v["my_resource_pct"] = (100.0 * me.resource_value / me.resource_max) if me.resource_max > 0 else None
    if mp is not None:
        v["is_dead"] = mp.is_dead
        v["my_items_count"] = sum(1 for it in mp.items if it.slot < 6 and it.id)
        v["my_kills"], v["my_deaths"], v["my_assists"], v["my_cs"] = mp.kills, mp.deaths, mp.assists, mp.cs
        v["cs_per_min"] = mp.cs / (gt / 60.0) if gt > 60 else None
        if v["level"] is None:
            v["level"] = mp.level
        if mp.position:
            opp = state.by_position("enemy", mp.position)
            if opp is not None:
                v["lane_opponent_level"] = opp.level
                v["level_diff"] = (v["level"] or mp.level) - opp.level
    v["allies_dead"] = sum(1 for p in state.allies() if p.is_dead and not p.is_me)
    v["enemies_dead"] = sum(1 for p in state.enemies() if p.is_dead)
    adc = state.by_position("enemy", "BOTTOM")
    v["enemy_adc_level"] = adc.level if adc else None
    if timers is not None:
        v.update(timers.variables(state))
    if spells is not None:
        v.update(spells.variables(state))
    if extra:
        v.update(extra)
        for a, b in VARIABLE_ALIASES.items():
            if extra.get(a) is not None and extra.get(b) is None:
                v[b] = extra[a]
            elif extra.get(b) is not None and extra.get(a) is None:
                v[a] = extra[b]
    return v


# ───────────────────────── 엔진 ─────────────────────────
YAML_HEADER = (
    "# coach 규칙 파일 — 사용자·LLM 이 수정한다(LLM 은 propose → 사용자 승인 → apply 경로로만).\n"
    "# 필드: id, enabled, description, when(안전한 식), say(템플릿), priority(0 긴급~3 정보),\n"
    "#       cooldown(초), once_per(변수명|game), tags, ttl. 변수 목록: coach/live/rules.py KNOWN_VARIABLES.\n"
    "# 저장 시 주석은 이 머리말만 보존된다 — 규칙 설명은 description 필드에 쓴다.\n"
)


@dataclass
class RuleProposal:
    """propose_change 결과. ok=False 면 errors 참조. dry_run = {rule_id: [발화 게임시간…]}."""
    ok: bool
    errors: list
    diff: str
    new_rules: list
    dry_run: Optional[dict] = None

    def to_dict(self) -> dict:
        """JSON 직렬화용."""
        return {"ok": self.ok, "errors": self.errors, "diff": self.diff, "dry_run": self.dry_run}


class RuleEngine:
    """규칙 로드·평가·관리.

    Parameters
    ----------
    path : rules.yaml 경로(None → 내장 기본). ``rules`` 를 주면 파일 대신 그 dict 목록을 쓴다(저장 불가).
    extra_variables : KNOWN_VARIABLES 밖에서 추가 허용할 변수 이름(vision 등 신규 제공자).
    backup_dir : apply_change 백업 폴더(None → 규칙 파일 옆 ``.backup/``).
    timers / spells : on_state 에서 변수 계산에 쓸 GameTimers / SummonerSpellTracker(선택).
    """

    def __init__(self, path=None, extra_variables: Iterable[str] = (), backup_dir=None,
                 rules: Optional[list] = None, timers: Optional[GameTimers] = None,
                 spells: Optional[SummonerSpellTracker] = None):
        """규칙 로드(검증 실패 규칙은 load_errors 에 기록하고 건너뜀)."""
        from coach.config import DEFAULT_RULES_PATH
        self.path = Path(path).expanduser() if path else (None if rules is not None else DEFAULT_RULES_PATH)
        self.backup_dir = Path(backup_dir).expanduser() if backup_dir else None
        self._extra_vars = set(extra_variables)
        self.timers = timers
        self.spells = spells
        self.rules: list = []
        self.load_errors: list = []
        self._raw: list = []
        self.reset_runtime()
        if rules is not None:
            self._set_raw(copy.deepcopy(rules))
        else:
            self.reload()

    # ── 로딩 ──
    @property
    def known_variables(self) -> set:
        """허용 변수 이름 전체."""
        return set(KNOWN_VARIABLES) | self._extra_vars

    def register_variables(self, names: Iterable[str]) -> None:
        """새 변수 이름 허용(이후 reload 시 그 변수를 쓰는 규칙이 유효해짐)."""
        self._extra_vars |= set(names)

    def reload(self) -> None:
        """규칙 파일 다시 읽기."""
        data = {}
        if self.path is not None and self.path.exists():
            with self.path.open("r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
        raw = data.get("rules", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        self._set_raw(raw if isinstance(raw, list) else [])

    def _set_raw(self, raw: list) -> None:
        """원본 dict 목록 → 컴파일된 Rule 목록(중복 id·오류 규칙 제외)."""
        self._raw = raw
        self.rules, self.load_errors = [], []
        seen = set()
        for d in raw:
            try:
                r = rule_from_dict(d, self.known_variables)
            except RuleError as e:
                self.load_errors.append(str(e))
                continue
            if r.id in seen:
                self.load_errors.append(f"duplicate rule id: {r.id}")
                continue
            seen.add(r.id)
            self.rules.append(r)

    def reset_runtime(self) -> None:
        """엣지/쿨다운/once_per 상태 초기화(새 게임)."""
        self._prev: dict = {}
        self._last_fire: dict = {}
        self._fired_epochs: dict = {}
        self._last_time: Optional[float] = None

    # ── 평가 ──
    def evaluate(self, state: Optional[GameState], variables: dict) -> list:
        """변수 dict 로 모든 활성 규칙 평가 → 새로 발화한 Alert 목록(우선순위 순).

        게임 시간이 5초 넘게 거꾸로 가면(새 게임/리플레이 되감기) 런타임 상태를 초기화한다.
        """
        gt = float(variables.get("game_time") if variables.get("game_time") is not None
                   else (state.game_time if state is not None else 0.0))
        if self._last_time is not None and gt + 5.0 < self._last_time:
            self.reset_runtime()
        self._last_time = gt
        out = []
        for r in self.rules:
            if not r.enabled or r.compiled is None:
                continue
            now_true = evaluate_expr(r.compiled, variables)
            was_true = self._prev.get(r.id, False)
            self._prev[r.id] = now_true
            if not now_true or was_true:
                continue
            last = self._last_fire.get(r.id)
            if last is not None and gt - last < r.cooldown:
                continue
            epoch = None
            if r.once_per:
                epoch = "game" if r.once_per == "game" else variables.get(r.once_per)
                fired = self._fired_epochs.setdefault(r.id, set())
                if epoch in fired:
                    continue
                fired.add(epoch)
            self._last_fire[r.id] = gt
            key = f"rule:{r.id}" + (f":{epoch}" if r.once_per else "")
            out.append(Alert(key=key, text=render_template(r.say, variables), priority=r.priority,
                             created_at=gt, ttl=r.ttl, source="rules", interruptible=r.interruptible))
        out.sort(key=lambda a: a.priority)
        return out

    def on_state(self, state: GameState, extra: Optional[dict] = None) -> list:
        """이벤트 버스 구독: 변수 계산(타이머·주문·extra) 후 evaluate."""
        if self.timers is None:
            self.timers = GameTimers()
        return self.evaluate(state, build_variables(state, self.timers, extra, self.spells))

    # ── 관리 API ──
    def list_rules(self) -> list:
        """현재 파일 기준 규칙 dict 목록(오류 규칙 포함, 각 항목에 'errors' 키)."""
        out = []
        for d in self._raw:
            item = copy.deepcopy(d) if isinstance(d, dict) else {"raw": d}
            item["errors"] = validate_rule_dict(d, self.known_variables)
            out.append(item)
        return out

    def get_rule(self, rule_id: str) -> Optional[Rule]:
        """id 로 컴파일된 규칙 조회."""
        return next((r for r in self.rules if r.id == rule_id), None)

    def validate_rule(self, rule: dict, source: str = "user") -> list:
        """규칙 dict 검증 → 오류 목록(비면 OK)."""
        return validate_rule_dict(rule, self.known_variables, source)

    def _apply_to_raw(self, change: dict) -> tuple:
        """change 를 원본 목록에 적용한 사본과 오류 목록을 돌려준다.

        change 형식:
          {"op": "add"|"replace"|"upsert", "rule": {...}}
          {"op": "patch", "id": "...", "patch": {...}}
          {"op": "delete"|"enable"|"disable", "id": "..."}
          또는 규칙 dict 그 자체(= upsert)
        """
        new = copy.deepcopy(self._raw)
        errs: list = []
        if not isinstance(change, dict):
            return new, ["change must be a mapping"]
        if "op" not in change and "id" in change and "when" in change:
            change = {"op": "upsert", "rule": change}
        op = change.get("op")
        ids = [d.get("id") for d in new if isinstance(d, dict)]
        source = change.get("source", "user")
        if op in ("add", "replace", "upsert"):
            rule = change.get("rule")
            if not isinstance(rule, dict):
                return new, ["'rule' mapping required"]
            rid = rule.get("id")
            if op == "add" and rid in ids:
                errs.append(f"rule id already exists: {rid}")
            elif op == "replace" and rid not in ids:
                errs.append(f"no such rule: {rid}")
            errs += validate_rule_dict(rule, self.known_variables, source)
            if rid in ids:
                new[ids.index(rid)] = copy.deepcopy(rule)
            else:
                new.append(copy.deepcopy(rule))
        elif op in ("patch", "delete", "enable", "disable"):
            rid = change.get("id")
            if rid not in ids:
                return new, [f"no such rule: {rid}"]
            i = ids.index(rid)
            if op == "delete":
                new.pop(i)
            elif op in ("enable", "disable"):
                new[i]["enabled"] = (op == "enable")
            else:
                patch = change.get("patch")
                if not isinstance(patch, dict):
                    return new, ["'patch' mapping required"]
                if "id" in patch and patch["id"] != rid:
                    errs.append("patch cannot change id")
                new[i].update(copy.deepcopy(patch))
                errs += validate_rule_dict(new[i], self.known_variables, source)
        else:
            errs.append(f"unknown op: {op}")
        return new, errs

    def _dump(self, raw: list) -> str:
        """원본 목록 → YAML 텍스트(머리말 포함)."""
        body = yaml.safe_dump({"version": 1, "rules": raw}, allow_unicode=True, sort_keys=False, width=1000)
        return YAML_HEADER + body

    def current_text(self) -> str:
        """현재 규칙을 저장 형식으로 직렬화한 텍스트(diff 기준선)."""
        return self._dump(self._raw)

    def propose_change(self, change: dict, replay=None) -> RuleProposal:
        """변경을 검증하고 diff 를 만든다(저장하지 않음). replay 를 주면 드라이런 결과도 첨부.

        replay: 녹화 파일 경로 | Snapshot 목록 | ReplaySource | allgamedata dict 목록.
        드라이런 = 변경 후 규칙 집합으로 리플레이를 처음부터 평가해 규칙별 발화 게임 시간 목록.
        """
        new, errs = self._apply_to_raw(change)
        diff = "".join(difflib.unified_diff(self.current_text().splitlines(True), self._dump(new).splitlines(True),
                                            fromfile="rules.yaml (current)", tofile="rules.yaml (proposed)"))
        dry = None
        if replay is not None and not errs:
            dry = dry_run(new, replay, extra_variables=self._extra_vars)
        return RuleProposal(ok=not errs, errors=errs, diff=diff, new_rules=new, dry_run=dry)

    def apply_change(self, change: dict) -> Optional[Path]:
        """변경 적용 → 기존 파일을 타임스탬프 백업 후 저장·재로딩. 백업 경로 반환(새 파일이면 None).

        검증 실패면 RuleError(파일 불변). 파일 없이 만든 엔진(rules=...)은 메모리에만 반영.
        """
        new, errs = self._apply_to_raw(change)
        if errs:
            raise RuleError("; ".join(errs))
        backup = None
        if self.path is not None:
            if self.path.exists():
                bdir = self.backup_dir or (self.path.parent / ".backup")
                bdir.mkdir(parents=True, exist_ok=True)
                stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                backup = bdir / f"{self.path.stem}.{stamp}{self.path.suffix}"
                backup.write_bytes(self.path.read_bytes())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(self._dump(new), encoding="utf-8")
            tmp.replace(self.path)  # 원자적 교체(Windows 에서도 동작)
            self.reload()
        else:
            self._set_raw(new)
        return backup

    def enable(self, rule_id: str) -> Optional[Path]:
        """규칙 켜기(저장)."""
        return self.apply_change({"op": "enable", "id": rule_id})

    def disable(self, rule_id: str) -> Optional[Path]:
        """규칙 끄기(저장)."""
        return self.apply_change({"op": "disable", "id": rule_id})


def _iter_replay_data(replay) -> Iterable[dict]:
    """드라이런 입력을 allgamedata dict 이터러블로 정규화."""
    from coach.live.recorder import Snapshot, load_recording
    if isinstance(replay, (str, Path)):
        replay = load_recording(replay)
    if hasattr(replay, "snapshots"):
        replay = replay.snapshots
    for item in replay:
        if isinstance(item, Snapshot):
            yield item.data
        elif isinstance(item, GameState):
            yield item
        elif isinstance(item, dict):
            yield item


def dry_run(rules: list, replay, extra_variables: Iterable[str] = (), timings: Optional[dict] = None,
            extra: Optional[dict] = None) -> dict:
    """규칙 dict 목록을 리플레이에 돌려 {rule_id: [발화 게임 시간…]} 을 돌려준다(새 엔진 상태로).

    extra: 모든 스냅샷에 공통으로 넣을 extra 변수(예 vision 값 가정).
    [Hypothesis] 리플레이 샘플 간격(보통 0.5~1초)보다 짧은 조건 구간은 놓칠 수 있다.
    """
    eng = RuleEngine(rules=rules, extra_variables=extra_variables)
    timers = GameTimers(timings)
    out = {r.id: [] for r in eng.rules if r.enabled}
    for d in _iter_replay_data(replay):
        st = d if isinstance(d, GameState) else parse_allgamedata(d)
        for a in eng.evaluate(st, build_variables(st, timers, extra)):
            rid = a.key.split(":")[1]
            out.setdefault(rid, []).append(round(a.created_at, 2))
    return out

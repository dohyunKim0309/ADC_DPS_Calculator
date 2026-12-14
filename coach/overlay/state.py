"""오버레이 상태 JSON(공유 계약 v1) — 허브 한 장면을 웹 화면용 dict 로 만든다.

계약 정본: docs/superpowers/plans/2026-12-14-coach-voice-overlay.md "공유 계약",
예시: tests/coach/fixtures/overlay/state_example.json(이 모듈의 실제 출력). 스펙 §6.3·§6.4·§6.8.

규약:
  · **읽기만 한다** — 허브·추적기·타이머 상태를 바꾸지 않는다(0.5초마다 메인 스레드에서 부른다).
  · **예외를 던지지 않는다** — 칸별로 실패를 삼키고 그 칸만 비운다(``buy``/``alert`` = null, ``timers``/``enemies`` = []).
    게임이 없으면(로비·로딩·Live Client 오류) 빈 상태를 돌려준다.
  · JSON 직렬화 가능(NaN/inf 없음). 숫자는 0.1 단위로 반올림.
  · 플랫폼 의존성 없음(AppKit 등은 오버레이 호스트 쪽).
"""
from __future__ import annotations

import logging
import math
from typing import Any, Callable, Optional

from coach.agent.summary import _reco
from coach.live.spells import POSITION_KO, normalize_spell
from coach.reco.types import TAG_STATS, TAG_UNSUPPORTED

log = logging.getLogger(__name__)

STATE_VERSION = 1

# 적 행 순서(포지션을 다 알 때).
POSITION_ORDER = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")

# gameData.mapTerrain → 드래곤 속성 한국어 이름.
# [Hypothesis] 값 목록(Infernal/Mountain/Ocean/Cloud/Hextech/Chemtech)은 커뮤니티 관찰(research.md §3 은
# "Default" 와 Chemtech·Mountain 만 확인). DragonType 식 이름(Fire/Earth/Water/Air)도 같은 뜻으로 받는다.
# 표에 없는 값은 속성 없이 "드래곤"만 쓴다(모르는 걸 지어내지 않는다).
TERRAIN_KO = {
    "Infernal": "화염", "Fire": "화염",
    "Mountain": "대지", "Earth": "대지",
    "Ocean": "바다", "Water": "바다",
    "Cloud": "바람", "Air": "바람",
    "Hextech": "마법공학",
    "Chemtech": "화학공학",
}

TIMER_LABELS = {"cannon": "대포 웨이브", "dragon": "드래곤", "grubs": "공허 유충", "herald": "협곡의 전령",
                "baron": "내셔 남작"}


def _num(x: Any, nd: int = 1) -> Optional[float]:
    """유한한 숫자면 nd 자리 반올림 float, 아니면(None·bool·문자열·NaN·inf) None."""
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return round(v, nd)


def _int(x: Any, default: Optional[int] = None) -> Optional[int]:
    """유한한 숫자면 반올림 int, 아니면 default."""
    v = _num(x, 6)
    return int(round(v)) if v is not None else default


# 이미 warning 으로 알린 칸 이름. 0.5초마다 불리므로 같은 칸의 반복 실패는 debug 로만 남긴다.
_WARNED: set = set()


def _safe(fn: Callable[[], Any], default: Any, what: str) -> Any:
    """fn() 결과, 예외면 default(오버레이 한 칸의 실패가 전체를 막지 않게).

    칸(what)마다 첫 실패는 warning(+traceback), 그 뒤 반복은 debug.
    """
    try:
        return fn()
    except Exception:
        if what in _WARNED:
            log.debug("overlay_state: %s 실패(반복)", what, exc_info=True)
        else:
            _WARNED.add(what)
            log.warning("overlay_state: %s 실패 — 이 칸은 비워 둔다(같은 실패는 이후 debug)", what, exc_info=True)
        return default


# ───────────────────────── 구매 ─────────────────────────
def _to_complete(hub, state, target_id: int, gold: int) -> Optional[int]:
    """보유 골드를 다 쓰고도 목표 완성에 더 필요한 골드(공유 계약, 시안 "완성까지 1,760g").

    = ``max(0, 목표의 남은 조합 비용 − gold)``. 남은 조합 비용 = ``hub.static.recipe_cost(목표, 내 보유 아이템)``
    (현재 패치 상점가, 보유 하위템 반영 — '지금 살 것'은 아직 안 산 것으로 본다).
    예: 크라켄 3000, 하위템 없음, 보유 1240 → 1760. 정적 데이터가 없거나 목표 id 를 모르면 None.
    """
    sd = getattr(hub, "static", None)
    if target_id <= 0 or sd is None or not hasattr(sd, "recipe_cost"):
        return None
    mp = state.me_player() if state is not None else None
    owned = []
    for it in (getattr(mp, "items", ()) or ()):
        owned += [int(it.id)] * max(1, int(getattr(it, "count", 1) or 1))
    remaining = _int(sd.recipe_cost(target_id, owned))
    return None if remaining is None else max(0, remaining - int(gold))


def _buy(hub, state) -> Optional[dict]:
    """최신 추천 1위 → 계약 ``buy``. 추천이나 게임 상태가 없으면 None.

    이름·비용·mDPG 는 LLM 요약과 같은 ``coach.agent.summary._reco`` 로, id 는 추천 객체에서 직접 꺼낸다.
    gold = 지금 보유 골드(나 없음=관전이면 0), affordable = 지금 살 것이 있고 비용 ≤ 보유 골드
    (추천은 백그라운드 계산이라 그 사이 골드가 바뀌었을 수 있다), to_complete = ``_to_complete`` 참조.
    source(2026-12-15 추가) = "engine" | "stats"(태그 [통계] — 엔진 미지원 챔피언의 OP.GG 통계 추천, mdpg 는 항상 null)
    | "none"(추천 데이터 없음 — 태그 [미지원], 또는 목표 id·이름이 다 없음. 살 것을 지어내지 않는다: now [],
    cost 0, affordable false, to_complete·mdpg null, 웹은 아이템 칸 대신 ``reason`` 을 보인다).
    stale = 통계 추천이 지난 패치 캐시 자료(웹 메타 "통계 · OP.GG (지난 패치)"). reason = source "none" 일 때 보일
    문장(추천기 근거), 그 밖에는 "".
    """
    if state is None:
        return None
    recos = hub.recos()
    if not recos:
        return None
    r = recos[0]
    g = (r.get if isinstance(r, dict) else lambda k, default=None: getattr(r, k, default))
    d = _reco(r)
    target_id = _int(g("target_item_id"), -1)
    now_ids = [_int(i, -1) for i in (g("buy_now_ids", None) or ())]
    cost = _int(d.get("cost"), 0) or 0
    me = getattr(state, "me", None)
    gold = _int(getattr(me, "current_gold", None), 0) or 0
    tags = d.get("tags") or ()
    if TAG_UNSUPPORTED in tags or (target_id <= 0 and not d.get("target")):
        return {"target": {"id": -1, "name": ""}, "now": [], "cost": 0, "gold": gold, "affordable": False,
                "to_complete": None, "mdpg": None, "source": "none", "stale": False,
                "reason": str(d.get("why") or "")}
    stats = TAG_STATS in tags
    return {
        "target": {"id": target_id, "name": str(d.get("target") or "")},
        "now": [{"id": i} for i in now_ids],
        "cost": cost,
        "gold": gold,
        "affordable": bool(now_ids) and cost <= gold,
        "to_complete": _safe(lambda: _to_complete(hub, state, target_id, gold), None, "to_complete"),
        "mdpg": None if stats else _num(d.get("mdpg"), 1),
        "source": "stats" if stats else "engine",
        "stale": bool(stats and g("stale", False)),
        "reason": "",
    }


# ───────────────────────── 타이머 ─────────────────────────
def _seconds(timers: dict, key: str) -> Optional[float]:
    """타이머 요약의 한 값 → 남은 초(0 이상) 또는 None. ``summary`` 형식({"seconds": …})과
    ``variables`` 형식(숫자) 둘 다 받는다."""
    v = timers.get(key)
    if isinstance(v, dict):
        v = v.get("seconds")
    s = _num(v, 1)
    return max(0.0, s) if s is not None else None


def _dragon_label(timers: dict, state) -> str:
    """드래곤 라벨: 장로면 "장로 드래곤", 협곡 지형을 알면 "드래곤 · 화염", 모르면 "드래곤"(스펙 §6.8)."""
    if timers.get("dragon_is_elder") is True:
        return "장로 드래곤"
    terrain = str(getattr(state, "map_terrain", "") or "")
    ko = TERRAIN_KO.get(terrain) if terrain not in ("", "Default") else None
    return f"드래곤 · {ko}" if ko else TIMER_LABELS["dragon"]


def _timers(hub, state) -> list:
    """대포·드래곤·유충(끝나면 전령)·바론 4칸. 타이머 모듈이나 상태가 없으면 []."""
    if state is None:
        return []
    t = hub.timers_summary()
    if not isinstance(t, dict) or not t:
        return []
    grubs = _seconds(t, "grubs_spawn_in")
    herald = _seconds(t, "herald_spawn_in")
    # 세 번째 칸: 유충이 남아 있으면(대기·출현) 유충, 유충이 끝나면(전멸·소멸) 전령(전령도 끝났으면 전령 null).
    third =("grubs", grubs) if grubs is not None else ("herald", herald)
    rows = [("cannon", TIMER_LABELS["cannon"], _seconds(t, "next_cannon_wave_in")),
            ("dragon", _dragon_label(t, state), _seconds(t, "dragon_spawn_in")),
            (third[0], TIMER_LABELS[third[0]], third[1]),
            ("baron", TIMER_LABELS["baron"], _seconds(t, "baron_spawn_in"))]
    return [{"key": k, "label": label, "seconds": secs} for k, label, secs in rows]


# ───────────────────────── 알림 ─────────────────────────
def _alert(last_alert) -> Optional[dict]:
    """Alert(또는 {"text","at"|"created_at"} dict) → 계약 ``alert``. 없거나 글이 비면 None."""
    if last_alert is None:
        return None
    if isinstance(last_alert, dict):
        text = last_alert.get("text")
        at = last_alert.get("at", last_alert.get("created_at"))
    else:
        text = getattr(last_alert, "text", None)
        at = getattr(last_alert, "created_at", None)
    if not text:
        return None
    return {"text": str(text), "at": _num(at, 1) or 0.0}


# ───────────────────────── 적 ─────────────────────────
def _spell_keys(p) -> list:
    """플레이어 주문 키(변형 키는 기본 키로 접기: SummonerSmitePlayerGanker → SummonerSmite). 모르면 ""."""
    return [(normalize_spell(k) or str(k)) if k else "" for k in (getattr(p, "summoner_spells", ()) or ())]


def _positions_known(enemies: list) -> bool:
    """적 전원의 포지션을 아는가("NONE"·"" 가 하나라도 있으면 False)."""
    return bool(enemies) and all(p.position in POSITION_ORDER for p in enemies)


def _order_enemies(enemies: list) -> list:
    """적 행 순서. 포지션을 다 알면 탑·정글·미드·원딜·서폿 순.

    포지션이 하나라도 없으면(신속 대전은 전부 "NONE") 강타 든 적을 맨 앞에, 나머지는 API 순서
    (계획 Task 1 — 스펙 §6.3 "강타 = 정글"). [Hypothesis] 강타 = 정글 배치로 충분하다(스펙 §13).
    """
    if _positions_known(enemies):
        return sorted(enemies, key=lambda p: POSITION_ORDER.index(p.position))
    smite = [p for p in enemies if "SummonerSmite" in _spell_keys(p)]
    return smite + [p for p in enemies if p not in smite]


def _phase(tr, player: str, key: str, now: float) -> tuple:
    """추적기 phase → (phase, remaining, total). 추적기·키가 없거나 실패·이상값이면 ready."""
    ready = ("ready", 0.0, 0.0)
    if tr is None or not key or not hasattr(tr, "phase"):
        return ready
    try:
        ph, rem, tot = tr.phase(player, key, now)
    except Exception:
        log.debug("overlay_state: phase(%s, %s) 실패", player, key, exc_info=True)
        return ready
    rem, tot = _num(rem, 1), _num(tot, 1)
    if ph not in ("cooldown", "maybe") or rem is None or tot is None:
        return ready
    return ph, max(0.0, rem), max(0.0, tot)


def _enemies(hub, state) -> list:
    """적 5명 → 계약 ``enemies``. champion = DDragon 키(모르면 "" → 웹이 이름 글자로 그림), name = 표시명.

    position 라벨은 적 전원의 포지션을 알 때만 채운다 — 하나라도 모르면 다섯 칸 모두 ""(스펙 §6.3
    "라벨은 비운다", 아는 것·모르는 것을 섞어 보이지 않는다).
    """
    if state is None:
        return []
    tr = hub.spells
    now = float(state.game_time)
    enemies = list(state.enemies())
    labels = _positions_known(enemies)
    out = []
    for p in _order_enemies(enemies):
        spells = []
        for key in _spell_keys(p):
            ph, rem, tot = _phase(tr, p.riot_id, key, now)
            spells.append({"key": key, "phase": ph, "remaining": rem, "total": tot})
        out.append({"id": str(p.riot_id or ""), "champion": str(p.champion_key or ""),
                    "name": str(p.champion or ""),
                    "position": POSITION_KO.get(p.position, "") if labels else "",
                    "spells": spells})
    return out


# ───────────────────────── 본체 ─────────────────────────
def overlay_state(hub, *, last_alert=None, mode: str = "live", icon_base: str = "") -> dict:
    """허브 → 오버레이 상태 dict(공유 계약 v1). 예외를 던지지 않는다.

    Parameters
    ----------
    hub : ``CoachHub``(state·recos()·timers_summary()·spells·static 을 읽는다).
    last_alert : 발화 큐에서 가장 최근에 말한 ``Alert``(또는 None) → ``alert`` 한 줄.
    mode : "live" | "replay"(웹이 표시에만 쓴다).
    icon_base : 아이콘 캐시 URL 접두(예 "file:///…/icons/16.24.1/"). 웹이 "champion/<Key>.png" 등을 붙인다.

    Returns
    -------
    ``{"v", "mode", "game_time", "icon_base", "buy", "timers", "alert", "enemies"}`` — 게임이 없으면
    game_time 0.0, buy·alert(last_alert 없을 때) null, timers·enemies 빈 목록.
    """
    state = _safe(lambda: hub.state, None, "state")
    return {
        "v": STATE_VERSION,
        "mode": str(mode),
        "game_time": _safe(lambda: _num(state.game_time, 1) or 0.0, 0.0, "game_time") if state is not None else 0.0,
        "icon_base": str(icon_base or ""),
        "buy": _safe(lambda: _buy(hub, state), None, "buy"),
        "timers": _safe(lambda: _timers(hub, state), [], "timers"),
        "alert": _safe(lambda: _alert(last_alert), None, "alert"),
        "enemies": _safe(lambda: _enemies(hub, state), [], "enemies"),
    }

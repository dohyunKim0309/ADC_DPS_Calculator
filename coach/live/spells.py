"""소환사 주문 쿨다운 추적기 + 한국어 짧은 명령 파서.

Live Client API 는 **소환사 주문 쿨다운을 주지 않는다**(아군·적 모두). 그래서 사용 시각은
사용자 입력("적 원딜 플"), 미니맵/화면 인식, LLM 도구가 ``mark_used`` 로 넣는다.

쿨다운 = 기본 쿨 × 100 / (100 + 소환사 주문 가속).
가속 소스: 명석함의 아이오니아 장화(아이템으로 감지) + 우주적 통찰력(룬 — 적 룬은 keystone 만
보이므로 **알 수 없음**). 우주적 통찰력은 플레이어별 3상태(unknown / assumed_yes / assumed_no)로 두고,
사용자가 설정하거나 ``report_observed_ready`` 로 관측된 실제 쿨에서 추론한다.

모든 기본 쿨·가속 수치는 timings.yaml(``summoner_spells``) — [Hypothesis], 검증 전.
StaticData(DESIGN §3, ``sd.summoner(name).cooldown``)가 주입되면 기본 쿨은 그쪽을 우선한다.
이 모듈은 import 시 state 모듈을 끌어오지 않는다(state 가 이 모듈의 정규화 함수를 쓴다).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

# ───────────────────────── 이름 정규화 ─────────────────────────
SPELL_KEYS = ("SummonerFlash", "SummonerTeleport", "SummonerDot", "SummonerHeal", "SummonerBarrier",
              "SummonerExhaust", "SummonerBoost", "SummonerHaste", "SummonerSmite")

# 한국어 표시명(음성 출력용)
SPELL_KO = {
    "SummonerFlash": "점멸", "SummonerTeleport": "순간이동", "SummonerDot": "점화",
    "SummonerHeal": "회복", "SummonerBarrier": "방어막", "SummonerExhaust": "탈진",
    "SummonerBoost": "정화", "SummonerHaste": "유체화", "SummonerSmite": "강타",
}

# 짧은 구어 표기(받기 문장·채팅 알림용: "케틀 노플", "다리우스 노플이라고 합니다"). "노" + 이 값으로 쓴다.
SPELL_SHORT_KO = {
    "SummonerFlash": "플", "SummonerTeleport": "텔", "SummonerDot": "점화",
    "SummonerHeal": "힐", "SummonerBarrier": "베리어", "SummonerExhaust": "탈진",
    "SummonerBoost": "정화", "SummonerHaste": "유체화", "SummonerSmite": "강타",
}


def josa_iga(word: str) -> str:
    """주격 조사를 붙인 말: 마지막 글자에 받침이 있으면 word + "이", 없으면 word + "가"("점멸이", "정화가").

    마지막 글자가 한글 음절이 아니면(영문 키 등) 받침을 알 수 없어 word + "이(가)" 를 그대로 돌려준다.
    받침 판정은 ``coach/io/voice_text.josa_yo`` · ``coach/io/commands._josa_eun`` 과 같다((ord-0xAC00) % 28 != 0).
    """
    w = str(word or "")
    code = ord(w[-1]) - 0xAC00 if w else -1
    if 0 <= code < 11172:
        return w + ("이" if code % 28 != 0 else "가")
    return w + "이(가)"


def josa_eunneun(word: str) -> str:
    """보조사를 붙인 말: 마지막 글자에 받침이 있으면 word + "은", 없으면 word + "는"("점멸은", "정화는").

    마지막 글자가 한글 음절이 아니면(영문 키 등) word + "은(는)" 을 그대로 돌려준다. 받침 판정은 ``josa_iga`` 와 같다.
    """
    w = str(word or "")
    code = ord(w[-1]) - 0xAC00 if w else -1
    if 0 <= code < 11172:
        return w + ("은" if code % 28 != 0 else "는")
    return w + "은(는)"


# 별칭(소문자) → 안정 키. 명령 파싱과 displayName 해석에 같이 쓴다.
SPELL_ALIASES = {
    "SummonerFlash": ["점멸", "플래시", "플", "flash"],
    "SummonerTeleport": ["순간이동", "순간 이동", "강화 순간이동", "텔레포트", "텔포", "텔", "teleport",
                         "unleashed teleport", "tp"],
    "SummonerDot": ["점화", "이그나이트", "이그", "ignite"],
    "SummonerHeal": ["회복", "힐", "heal"],
    "SummonerBarrier": ["방어막", "배리어", "베리어", "barrier"],
    "SummonerExhaust": ["탈진", "이그조스트", "exhaust"],
    "SummonerBoost": ["정화", "클렌즈", "cleanse"],
    "SummonerHaste": ["유체화", "유체", "고스트", "ghost"],
    "SummonerSmite": ["강타", "스마이트", "smite", "원시의 강타", "도전의 강타", "응징의 강타"],
}
_ALIAS_TO_KEY = {a.lower(): k for k, aliases in SPELL_ALIASES.items() for a in aliases}
for _k in SPELL_KEYS:
    _ALIAS_TO_KEY[_k.lower()] = _k

POSITION_KO = {"TOP": "탑", "JUNGLE": "정글", "MIDDLE": "미드", "BOTTOM": "원딜", "UTILITY": "서폿"}
POSITION_ALIASES = {
    "TOP": ["탑", "top"],
    "JUNGLE": ["정글러", "정글", "jg", "jungle"],
    "MIDDLE": ["미드", "mid"],
    "BOTTOM": ["원딜", "바텀", "봇", "adc"],
    "UTILITY": ["서포터", "서포트", "서폿", "폿", "sup", "support"],
}
TEAM_ALIASES = {
    "enemy": ["상대편", "상대", "적팀", "적", "enemy"],
    "ally": ["우리팀", "우리", "아군", "팀원", "ally"],
    "me": ["내"],
}
ACTION_ALIASES = {
    "used": ["빠짐", "빠졌", "빠져", "썼", "씀", "사용", "없음", "없어", "없다", "뺌", "뺐", "다운", "used", "down"],
    "ready": ["돌아옴", "돌아왔", "있음", "있어", "있다", "생김", "생겼", "올라옴", "ready", "up"],
    "query": ["언제", "몇초", "몇 초", "남았", "?"],
}


def spell_key_from_raw(raw: Optional[str]) -> Optional[str]:
    """``rawDisplayName``("GeneratedTip_SummonerSpell_SummonerFlash_DisplayName") → "SummonerFlash".

    형식이 다르면 None. 변형(S5_SummonerSmite..., SummonerTeleportUpgrade)은 기본 키로 접는다.
    """
    if not raw or not isinstance(raw, str):
        return None
    parts = raw.split("_")
    for p in parts:
        if p.startswith("Summoner") and p != "SummonerSpell":
            # 변형 키(SummonerSmitePlayerGanker, SummonerTeleportUpgrade 등)는 기본 키로 접는다
            for k in SPELL_KEYS:
                if p.startswith(k):
                    return k
            return p
    return None


def normalize_spell(name: Optional[str]) -> Optional[str]:
    """한/영 표시명·별칭·키 → 안정 키("SummonerFlash"). 모르면 None."""
    if not name:
        return None
    s = str(name).strip().lower()
    if s in _ALIAS_TO_KEY:
        return _ALIAS_TO_KEY[s]
    raw = spell_key_from_raw(str(name))
    if raw:
        return raw
    # 부분 일치(긴 별칭 우선)
    for alias in sorted(_ALIAS_TO_KEY, key=len, reverse=True):
        if len(alias) >= 2 and alias in s:
            return _ALIAS_TO_KEY[alias]
    return None


# ───────────────────────── 명령 파싱 ─────────────────────────
@dataclass(frozen=True)
class SpellCommand:
    """파싱된 짧은 명령. team: "enemy"|"ally"|"me". action: "used"|"ready"|"query"."""
    team: str
    position: Optional[str]
    champion: Optional[str]
    spell: Optional[str]
    action: str
    explicit_team: bool = False


def _is_ascii_alnum(ch: str) -> bool:
    """ASCII 영숫자인가(영어 별칭 단어 경계 판정용)."""
    return ch.isascii() and ch.isalnum()


def _tokenize_command(text: str, champion_names=()) -> list:
    """왼쪽부터 가장 긴 별칭을 탐욕적으로 매칭해 (category, value) 목록을 만든다.

    영어 별칭은 앞뒤가 영숫자가 아닐 때만 매칭(예 "tp" 가 단어 안에서 안 걸리게).
    "내" 는 뒤가 공백/끝일 때만(다른 단어의 일부 오인 방지).
    """
    pats = []
    for k, al in SPELL_ALIASES.items():
        pats += [(a.lower(), "spell", k) for a in al]
    for k, al in POSITION_ALIASES.items():
        pats += [(a.lower(), "pos", k) for a in al]
    for k, al in TEAM_ALIASES.items():
        pats += [(a.lower(), "team", k) for a in al]
    for k, al in ACTION_ALIASES.items():
        pats += [(a.lower(), "action", k) for a in al]
    for n in champion_names:
        if n:
            pats.append((str(n).lower(), "champ", str(n)))
    pats.sort(key=lambda x: len(x[0]), reverse=True)
    s = text.lower()
    out = []
    i = 0
    while i < len(s):
        matched = False
        for pat, cat, val in pats:
            if not s.startswith(pat, i):
                continue
            end = i + len(pat)
            if pat.isascii() and pat[0].isalnum():
                if (i > 0 and _is_ascii_alnum(s[i - 1])) or (end < len(s) and _is_ascii_alnum(s[end])):
                    continue
            if pat == "내" and end < len(s) and not s[end].isspace():
                continue
            out.append((cat, val))
            i = end
            matched = True
            break
        if not matched:
            i += 1
    return out


def parse_spell_command(text: str, champion_names=()) -> Optional[SpellCommand]:
    """"적 원딜 플", "탑 텔 빠짐", "서폿 점멸", "우리 정글 강타 있음", "카이사 플 언제" 등을 해석.

    팀 단어가 없으면 **적**이 기본. 동작 단어가 없으면 "used"(사용 기록)가 기본.
    주문과 대상(포지션 또는 챔피언) 중 하나라도 없으면 None.
    champion_names: 현재 게임의 챔피언 표시명들(챔피언 이름으로 지목할 때).
    """
    toks = _tokenize_command(text or "", champion_names)
    team, pos, champ, spell, action = "enemy", None, None, None, "used"
    explicit = False
    for cat, val in toks:
        if cat == "team":
            team, explicit = val, True
        elif cat == "pos" and pos is None:
            pos = val
        elif cat == "champ" and champ is None:
            champ = val
        elif cat == "spell" and spell is None:
            spell = val
        elif cat == "action":
            action = val
    if spell is None or (pos is None and champ is None and team != "me"):
        return None
    return SpellCommand(team=team, position=pos, champion=champ, spell=spell, action=action,
                        explicit_team=explicit)


# ───────────────────────── 채팅(게임이 쓴 남은 초) ─────────────────────────
# Tab 스코어보드에서 적 주문 아이콘을 클릭하면 게임이 팀 채팅에 남은 초를 쓴다(research.md §5.4).
# 프랑스어 예: "Joueur (Champion): Attendez Ahri Saut eclair - 245 sec."
# [미확인] 한국어 클라이언트 문구 — 아래 파서는 언어 무관하게 (챔피언 이름, 주문 별칭, 숫자+초 단위)만 찾는다.
CHAT_SPELL_EXTRA_ALIASES = {
    # 클라 언어별 주문 표시명(프랑스어 등, flashwatch 관찰). 별칭 표에 없는 것만.
    "SummonerFlash": ["saut éclair", "saut eclair"],
    "SummonerTeleport": ["téléportation", "teleportation"],
    "SummonerDot": ["embrasement"],
    "SummonerHeal": ["soins"],
    "SummonerBarrier": ["barrière", "barriere"],
    "SummonerExhaust": ["fatigue"],
    "SummonerBoost": ["purge"],
    "SummonerHaste": ["fantôme", "fantome"],
    "SummonerSmite": ["châtiment", "chatiment"],
}
# 줄 앞 타임스탬프: "m:ss" / "mm:ss" / 1시간 넘은 게임의 "h:mm:ss"(대괄호 선택).
_CHAT_TS = re.compile(r"^\s*\[?(?:\d{1,2}:)?\d{1,2}:\d{2}\]?\s+")
# 줄 앞 보낸 사람 "이름 (챔피언)" + 선택적 ':' — OCR 이 ': ' 를 빼먹어도(공백·콜론 누락) 잘라 낸다.
# 괄호 안이 이 게임의 챔피언 이름일 때만 자른다(본문이 "징크스 점멸 (245초)" 같은 모양이어도 안전하게).
# [Hypothesis] 한국어 클라이언트 줄도 "이름 (챔피언): 본문" 모양이다(문구 미확인, research.md §5.4).
_CHAT_SENDER = re.compile(r"^\s*[^()\n]{1,40}?\s*\(([^()\n]{1,30})\)\s*:?\s*")
_CHAT_SECS = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:초|secs?\b\.?|seconds?\b|s\b)", re.IGNORECASE)
_CHAT_MMSS = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")


@dataclass(frozen=True)
class ChatSpellTimer:
    """채팅 한 줄 해석 결과. remaining 이 None 이면 남은 초가 없는 줄(사용 알림 등)."""
    champion: Optional[str]
    spell: Optional[str]
    remaining: Optional[float]
    raw: str


def parse_chat_spell_timer(text: str, champion_names=()) -> Optional[ChatSpellTimer]:
    """게임이 쓴 '적 주문 남은 시간' 채팅 줄 파싱 → ChatSpellTimer(주문을 못 찾으면 None).

    처리: 앞의 "mm:ss "/"h:mm:ss " 타임스탬프 제거 → 보낸 사람 "이름 (챔피언)"(괄호 안이 champion_names 중
    하나면 ':' 있든 없든)을 버림 — 아니면 첫 ': ' 앞을 버림 → 본문에서 챔피언 이름(champion_names 중),
    주문 별칭(한/영/불), "N 초|sec|s" 또는 "m:ss" 를 찾는다. 보낸 사람을 먼저 잘라야 보낸 사람의 챔피언을
    대상으로 고르지 않는다.
    """
    if not text:
        return None
    body = _CHAT_TS.sub("", text)
    sender = _CHAT_SENDER.match(body)
    known = {str(n).strip().lower() for n in champion_names if n}
    if sender and sender.group(1).strip().lower() in known:
        body = body[sender.end():]
    elif ": " in body:
        body = body.split(": ", 1)[1]
    low = body.lower()
    spell = None
    best_len = 0
    aliases = {k: list(v) + CHAT_SPELL_EXTRA_ALIASES.get(k, []) for k, v in SPELL_ALIASES.items()}
    for key, al in aliases.items():
        for a in al:
            a_l = a.lower()
            if len(a_l) < 2 and a_l != "플":
                continue
            if a_l.isascii() and a_l.isalpha():
                if re.search(r"(?<![a-z])" + re.escape(a_l) + r"(?![a-z])", low) is None:
                    continue
            elif a_l not in low:
                continue
            if len(a_l) > best_len:
                spell, best_len = key, len(a_l)
    if spell is None:
        return None
    champ = None
    for n in sorted((c for c in champion_names if c), key=len, reverse=True):
        if n.lower() in low:
            champ = n
            break
    remaining = None
    m = _CHAT_SECS.search(body)
    if m:
        remaining = float(m.group(1).replace(",", "."))
    else:
        m2 = _CHAT_MMSS.search(body)
        if m2:
            remaining = int(m2.group(1)) * 60 + int(m2.group(2))
    return ChatSpellTimer(champ, spell, remaining, text)


# ───────────────────────── 추적기 ─────────────────────────
COSMIC_STATES = ("unknown", "assumed_yes", "assumed_no")


@dataclass
class _Use:
    """한 번의 사용 기록. base = 사용 시점 기본 쿨(강화 순간이동 반영), ready_at = 채팅 등으로 확정된 복귀 시각."""
    used_at: float
    source: str
    item_haste: float
    base: float = 0.0
    ready_at: Optional[float] = None
    alerted: bool = False


@dataclass(frozen=True)
class SpellStatus:
    """주문 상태 조회 결과. remaining 은 점 추정(초), [remaining_min, remaining_max] 는 불확실 범위."""
    player: str
    spell: str
    ready: bool
    remaining: float
    remaining_min: float
    remaining_max: float
    used_at: Optional[float]
    source: Optional[str]
    cosmic: str
    item_haste: float
    tracked: bool

    def to_dict(self) -> dict:
        """JSON 직렬화용 dict."""
        return dict(self.__dict__)


@dataclass(frozen=True)
class CommandResult:
    """handle_command 결과. message 는 한국어 확인 문장."""
    ok: bool
    message: str
    player: Optional[str] = None
    spell: Optional[str] = None
    action: Optional[str] = None
    status: Optional[SpellStatus] = None


def cooldown_with_haste(base: float, haste: float) -> float:
    """cd = base × 100 / (100 + haste)."""
    return base * 100.0 / (100.0 + max(0.0, haste))


class SummonerSpellTracker:
    """플레이어(riot_id) × 주문 키별 사용 시각과 쿨다운 추적.

    Parameters
    ----------
    timings : timings.yaml dict(None → 내장 로드). ``summoner_spells`` 섹션 사용.
    static_data : DESIGN §3 StaticData 유사 객체(``.summoner(name).cooldown``). 선택.
    cooldown_lookup : 키 → 기본 쿨(초) 콜러블. 선택(static_data 보다 우선).
    """

    def __init__(self, timings: Optional[dict] = None, static_data: Any = None,
                 cooldown_lookup: Optional[Callable[[str], Optional[float]]] = None):
        """설정 로드 + 빈 추적 상태."""
        if timings is None:
            from coach.config import load_timings
            timings = load_timings()
        self.cfg = (timings or {}).get("summoner_spells", {}) or {}
        self.static_data = static_data
        self.cooldown_lookup = cooldown_lookup
        self._uses: dict = {}            # (player, spell) -> _Use
        self._history: dict = {}         # (player, spell) -> list[_Use] (취소용)
        self._cosmic: dict = {}          # player -> tri-state
        self._items: dict = {}           # player -> tuple[(id, name)]
        self._labels: dict = {}          # player -> "적 원딜(카이사)"
        self._levels: dict = {}          # player -> level
        self._cosmic_src: dict = {}      # player -> "user"|"runes"|"observed"
        self._last_time = 0.0
        # (player, spell) -> (재사용으로 만든 기록, (직전 기록, 직전 통찰, 직전 통찰 출처)) — click 취소 시 복원용
        self._reuse_undo: dict = {}

    # ── 설정·상태 ──
    def update_state(self, state) -> None:
        """GameState 로 플레이어 아이템·라벨 갱신. 게임 시간이 크게 거꾸로 가면(새 게임) 초기화."""
        if state.game_time + 5.0 < self._last_time:
            self.reset()
        self._last_time = state.game_time
        for p in state.players:
            self._items[p.riot_id] = tuple((it.id, it.name) for it in p.items)
            side = "아군" if p.is_ally else "적"
            if p.is_me:
                side = "나"
            pos = POSITION_KO.get(p.position, "")
            self._labels[p.riot_id] = f"{side} {pos}({p.champion})".replace("  ", " ")
            self._levels[p.riot_id] = p.level
            trees = getattr(p, "rune_trees", ()) or ()
            if trees and self._cosmic_src.get(p.riot_id) not in ("user", "observed"):
                if not self._has_inspiration(trees):
                    # 영감 트리가 없으면 우주적 통찰력은 확실히 없다(research.md §1.5)
                    self._cosmic[p.riot_id] = "assumed_no"
                    self._cosmic_src[p.riot_id] = "runes"

    def _has_inspiration(self, trees) -> bool:
        """룬 트리 목록에 영감(8300)이 있는가."""
        h = self.cfg.get("haste") or {}
        tid = int(h.get("inspiration_tree_id", 8300))
        names = {str(n).lower() for n in (h.get("inspiration_tree_names") or ["영감", "Inspiration"])}
        return any(t[0] == tid or str(t[1]).lower() in names for t in trees)

    def reset(self) -> None:
        """모든 추적 상태 삭제."""
        self._uses.clear()
        self._history.clear()
        self._cosmic.clear()
        self._cosmic_src.clear()
        self._reuse_undo.clear()

    def base_cooldown(self, spell: str, at_time: Optional[float] = None, level: Optional[int] = None) -> float:
        """기본 쿨다운. 우선순위: cooldown_lookup → static_data(ignore_static_for 제외) → timings.yaml → 300.

        순간이동은 at_time ≥ unleashed_teleport.from_time 이면 레벨 기반 강화 순간이동 쿨
        (330→240 선형) — [미확인] flashwatch 구현값, [Hypothesis] 레벨 사이 선형 보간.
        """
        key = normalize_spell(spell) or spell
        if key == "SummonerTeleport" and at_time is not None:
            ut = self.cfg.get("unleashed_teleport") or {}
            if ut and at_time >= float(ut.get("from_time", 600.0)):
                lv = min(18, max(1, int(level or 1)))
                c1, c18 = float(ut.get("cd_level1", 330.0)), float(ut.get("cd_level18", 240.0))
                return c1 + (c18 - c1) * (lv - 1) / 17.0
        if self.cooldown_lookup is not None:
            try:
                v = self.cooldown_lookup(key)
                if v:
                    return float(v)
            except Exception:
                pass
        if self.static_data is not None and key not in (self.cfg.get("ignore_static_for") or ()):
            try:
                v = self.static_data.summoner(key).cooldown
                if v:
                    return float(v)
            except Exception:
                pass
        return float((self.cfg.get("base_cooldown") or {}).get(key, 300.0))

    def item_haste(self, player: str) -> float:
        """아이템 기반 소환사 주문 가속(아이오니아 장화 등). id 우선, 이름 패턴 보조, 최대값 1개만."""
        hcfg = self.cfg.get("haste") or {}
        by_id = {int(k): float(v) for k, v in (hcfg.get("items") or {}).items()}
        pats = hcfg.get("item_name_patterns") or []
        best = 0.0
        for iid, name in self._items.get(player, ()):
            if iid in by_id:
                best = max(best, by_id[iid])
                continue
            low = (name or "").lower()
            for p in pats:
                if str(p.get("pattern", "")).lower() in low and low:
                    best = max(best, float(p.get("haste", 0.0)))
        return best

    def cosmic_haste(self) -> float:
        """우주적 통찰력 가속값."""
        return float((self.cfg.get("haste") or {}).get("cosmic_insight", 18.0))

    def set_cosmic(self, player: str, value: str) -> None:
        """우주적 통찰력 3상태 설정("unknown"|"assumed_yes"|"assumed_no")."""
        if value not in COSMIC_STATES:
            raise ValueError(f"cosmic must be one of {COSMIC_STATES}")
        self._cosmic[player] = value
        self._cosmic_src[player] = "user"

    def cosmic(self, player: str) -> str:
        """플레이어의 우주적 통찰력 상태."""
        return self._cosmic.get(player, "unknown")

    # ── 기록 ──
    def mark_used(self, player: str, spell: str, at_game_time: float, source: str = "user") -> SpellStatus:
        """사용 기록. 같은 주문이 3초 이내 재기록되면 갱신만(멱등). 사용 시점 아이템 가속을 고정 저장."""
        key = normalize_spell(spell) or spell
        k = (player, key)
        prev = self._uses.get(k)
        if prev is not None and abs(prev.used_at - at_game_time) <= 3.0:
            prev.used_at = min(prev.used_at, at_game_time)
            prev.source = source
        else:
            if prev is not None:
                self._history.setdefault(k, []).append(prev)
            self._uses[k] = _Use(at_game_time, source, self.item_haste(player),
                                 base=self.base_cooldown(key, at_game_time, self._levels.get(player)))
        return self.status(player, key, at_game_time)

    def undo(self, player: str, spell: str) -> bool:
        """마지막 사용 기록 취소(직전 기록이 있으면 복원). 취소했으면 True.

        취소할 기록이 ``record_use`` 의 ? 구간 재사용이 만든 것이면 재사용 전 상태 — 직전 기록과 통찰 추론
        이전 값 — 까지 되돌린다. 클릭 취소·음성 "취소"·/undo·LLM undo 가 모두 이 경로라 똑같이 동작한다.
        """
        k = (player, normalize_spell(spell) or spell)
        if k not in self._uses:
            return False
        stash = self._reuse_undo.get(k)
        if stash is not None and stash[0] is self._uses[k]:
            del self._reuse_undo[k]
            prev_use, prev_cos, prev_src = stash[1]
            if prev_use is None:
                del self._uses[k]
            else:
                self._uses[k] = prev_use
            for store, val in ((self._cosmic, prev_cos), (self._cosmic_src, prev_src)):
                if val is None:
                    store.pop(player, None)
                else:
                    store[player] = val
            return True
        del self._uses[k]
        hist = self._history.get(k)
        if hist:
            self._uses[k] = hist.pop()
        return True

    def mark_ready(self, player: str, spell: str) -> None:
        """추론 없이 '돌아옴'으로 처리(기록 삭제)."""
        self._uses.pop((player, normalize_spell(spell) or spell), None)

    def _cd_range(self, base: float, item_haste: float, cosmic: str) -> tuple:
        """(점 추정 cd, 최소 cd, 최대 cd)."""
        no = cooldown_with_haste(base, item_haste)
        yes = cooldown_with_haste(base, item_haste + self.cosmic_haste())
        if cosmic == "assumed_yes":
            return yes, yes, yes
        if cosmic == "assumed_no":
            return no, no, no
        guess = (self.cfg.get("haste") or {}).get("cosmic_default_guess", "assumed_no")
        return (yes if guess == "assumed_yes" else no), yes, no

    def _infer_cosmic(self, player: str, use: _Use, observed_cd: float, tolerance: float) -> None:
        """관측된 실제 쿨(observed_cd)로 우주적 통찰력 여부를 추론해 저장(판정 불가면 그대로)."""
        base = use.base or 300.0
        cd_no = cooldown_with_haste(base, use.item_haste)
        cd_yes = cooldown_with_haste(base, use.item_haste + self.cosmic_haste())
        if abs(observed_cd - cd_yes) <= tolerance and observed_cd < cd_no - tolerance:
            self._cosmic[player], self._cosmic_src[player] = "assumed_yes", "observed"
        elif abs(observed_cd - cd_no) <= tolerance and observed_cd > cd_yes + tolerance:
            self._cosmic[player], self._cosmic_src[player] = "assumed_no", "observed"

    def report_observed_ready(self, player: str, spell: str, at_time: float,
                              tolerance: float = 5.0) -> str:
        """'주문이 at_time 에 돌아와 있었다' 관측으로 우주적 통찰력 여부를 추론해 저장하고 상태를 돌려준다.

        관측 쿨 = at_time − used_at. 통찰력 有 쿨 근처(±tol)이고 無 쿨보다 확실히 짧으면 assumed_yes,
        無 쿨 근처면 assumed_no. 그 밖(늦게 보고 등)은 추론 불가 → 기존 상태 유지.
        관측 후 기록은 삭제된다(돌아왔으므로).
        [Hypothesis] 사용자 보고 시각 ≈ 실제 복귀 시각(보고 지연이 tol 이내).
        """
        key = normalize_spell(spell) or spell
        use = self._uses.get((player, key))
        if use is None:
            return self.cosmic(player)
        self._infer_cosmic(player, use, at_time - use.used_at, tolerance)
        self.mark_ready(player, key)
        return self.cosmic(player)

    def set_remaining(self, player: str, spell: str, now: float, remaining: float, source: str = "chat",
                      tolerance: float = 3.0) -> SpellStatus:
        """게임이 알려 준 '남은 초'(Tab 클릭 채팅 등)로 복귀 시각을 확정한다.

        기존 사용 기록(사용 시각을 아는 경우)이 있으면 관측 총 쿨 = now + remaining − used_at 으로
        우주적 통찰력을 추론한다. [Hypothesis] 게임이 쓰는 남은 초는 실제 가속을 반영한 값(research.md §5.4).
        """
        key = normalize_spell(spell) or spell
        k = (player, key)
        ready_at = now + max(0.0, remaining)
        prev = self._uses.get(k)
        if prev is not None and prev.ready_at is None and prev.source != "chat":
            self._infer_cosmic(player, prev, ready_at - prev.used_at, tolerance)
            prev.ready_at, prev.source = ready_at, source
            return self.status(player, key, now)
        base = self.base_cooldown(key, now, self._levels.get(player))
        ih = self.item_haste(player)
        cd, _, _ = self._cd_range(base, ih, self.cosmic(player))
        self._uses[k] = _Use(used_at=ready_at - cd, source=source, item_haste=ih, base=base, ready_at=ready_at)
        return self.status(player, key, now)

    def apply_chat_message(self, text: str, state, now: Optional[float] = None) -> Optional[CommandResult]:
        """채팅 한 줄(게임이 쓴 적 주문 남은 초)을 해석해 적용. 해당 없으면 None."""
        now = state.game_time if now is None else now
        self.update_state(state)
        msg = parse_chat_spell_timer(text, [p.champion for p in state.players])
        if msg is None or msg.remaining is None or msg.spell is None or msg.champion is None:
            return None
        cands = [p for p in state.players if p.champion == msg.champion]
        cands.sort(key=lambda p: p.is_ally)  # 적 우선
        if not cands:
            return None
        pid = cands[0].riot_id
        st = self.set_remaining(pid, msg.spell, now, msg.remaining, source="chat")
        return CommandResult(True, f"{self.label(pid)} {SPELL_KO.get(msg.spell, msg.spell)} "
                                   f"{_mmss(st.remaining)} 남음(채팅).", pid, msg.spell, "chat", st)

    # ── 조회 ──
    def status(self, player: str, spell: str, now: float) -> SpellStatus:
        """주문 상태. 기록이 없으면 ready(tracked=False) — [Hypothesis] 미추적 = 사용 가능으로 본다."""
        key = normalize_spell(spell) or spell
        use = self._uses.get((player, key))
        cos = self.cosmic(player)
        if use is None:
            return SpellStatus(player, key, True, 0.0, 0.0, 0.0, None, None, cos, self.item_haste(player), False)
        if use.ready_at is not None:
            rem = max(0.0, use.ready_at - now)
            return SpellStatus(player, key, rem <= 0.0, rem, rem, rem, use.used_at, use.source, cos,
                               use.item_haste, True)
        base = use.base or self.base_cooldown(key)
        cd, cd_min, cd_max = self._cd_range(base, use.item_haste, cos)
        el = now - use.used_at
        rem = max(0.0, cd - el)
        return SpellStatus(player, key, rem <= 0.0, rem, max(0.0, cd_min - el), max(0.0, cd_max - el),
                           use.used_at, use.source, cos, use.item_haste, True)

    def phase(self, player: str, spell: str, now: float) -> tuple:
        """오버레이·음성 답용 3상태(스펙 §6.3) → ``(phase, remaining, total)``.

        - ``"ready"``: 늦게 잡아도(통찰 없다면 쿨) 돌아왔다, 또는 기록 없음 → ``(ready, 0.0, 0.0)``.
        - ``"cooldown"``: 통찰 있다면 쿨도 아직 안 끝났다 → remaining = 통찰 있다면 남은 초, total = 그 쿨.
          통찰 여부를 알거나 채팅으로 복귀 시각이 확정됐으면 범위가 없으므로 그 쿨 하나.
        - ``"maybe"``: 통찰 있다면 쿨은 지났고 통찰 없다면 쿨은 남았다(주황 ``?``)
          → remaining = 통찰 없다면 남은 초, total = 두 쿨의 차.
        ``status()`` 의 점 추정(cosmic_default_guess)과 달리 범위 양 끝을 쓴다.
        """
        key = normalize_spell(spell) or spell
        use = self._uses.get((player, key))
        if use is None:
            return "ready", 0.0, 0.0
        if use.ready_at is not None:
            rem = use.ready_at - now
            if rem <= 0.0:
                return "ready", 0.0, 0.0
            return "cooldown", rem, max(0.0, use.ready_at - use.used_at)
        base = use.base or self.base_cooldown(key)
        _, cd_min, cd_max = self._cd_range(base, use.item_haste, self.cosmic(player))
        el = now - use.used_at
        if cd_max - el <= 0.0:
            return "ready", 0.0, 0.0
        if cd_min - el > 0.0:
            return "cooldown", cd_min - el, cd_min
        return "maybe", cd_max - el, cd_max - cd_min

    def record_use(self, player: str, spell: str, now: float, source: str = "user") -> str:
        """사용 기록(음성·클릭 공용) → ``"used"`` | ``"reused"``.

        ``maybe`` 구간(통찰 있다면 이미 돌아왔을 시각)에 다시 썼다는 것은 직전 사용이 그때 돌아와 있었다는
        관찰이다 → ``report_observed_ready(now)`` 로 통찰을 추론한 뒤 새 사용을 ``mark_used`` 한다("reused").
        그 밖에는 기존 ``mark_used`` 그대로("used").
        [Hypothesis] 다시 쓴 시각 ≈ 돌아온 시각(돌아오자마자 썼다). 늦게 쓴 경우는 추론 허용치(5초) 밖이라
        통찰 상태가 바뀌지 않는다(report_observed_ready 규약).
        """
        key = normalize_spell(spell) or spell
        k = (player, key)
        if self.phase(player, key, now)[0] == "maybe":
            before = (self._uses.get(k), self._cosmic.get(player), self._cosmic_src.get(player))
            # [Hypothesis] ? 구간 끝(통찰 없다면 쿨 근처)에서 다시 쓰면 report_observed_ready 가 "통찰 없음"으로
            # 추론한다. 통찰 있음 쪽 추론(구간 시작 근처)은 확실하다 — 통찰이 없으면 아직 돌아왔을 수 없으니까.
            # 반면 끝 근처 재사용은 "통찰이 있었는데 적이 주문을 아껴 두다 늦게 썼다"와 구별되지 않는다.
            # 규칙을 대칭으로 두는 대가로 이 오추론을 받아들인다(늦게 쓰는 경우가 드물다는 가정; 잘못 추론되면
            # "케틀 통찰 있어"로 고치거나 취소하면 재사용 전 상태로 돌아간다). 리뷰 minor 2 — 규칙은 바꾸지 않았다.
            self.report_observed_ready(player, key, now)
            self.mark_used(player, key, now, source=source)
            self._reuse_undo[k] = (self._uses.get(k), before)
            return "reused"
        self.mark_used(player, key, now, source=source)
        return "used"

    def click(self, player: str, spell: str, now: float) -> str:
        """오버레이 주문 칸 클릭(스펙 §6.3 클릭 규칙) → ``"used"`` | ``"reused"`` | ``"cancelled"``.

        숫자 카운트다운 중(``cooldown``)이면 잘못 누른 것으로 보고 ``undo`` 로 취소한다(재사용이 만든 기록이면
        그 전 상태·통찰 추론까지 되돌림 — ``undo`` 참조). 그 밖(ready·maybe)은 ``record_use``.
        """
        key = normalize_spell(spell) or spell
        if self.phase(player, key, now)[0] != "cooldown":
            return self.record_use(player, key, now, source="click")
        self.undo(player, key)
        return "cancelled"

    def all_status(self, now: float) -> list:
        """추적 중인 모든 (플레이어, 주문) 상태."""
        return [self.status(p, s, now) for (p, s) in list(self._uses)]

    def label(self, player: str) -> str:
        """음성용 플레이어 라벨(예 "적 원딜(카이사)")."""
        return self._labels.get(player, player)

    def variables(self, state) -> dict:
        """규칙 변수: my_flash_up, enemy_flash_down_count, enemy_spells_down_count."""
        now = state.game_time
        me = state.me_player()
        my_flash = None
        if me is not None:
            my_flash = self.status(me.riot_id, "SummonerFlash", now).ready
        flash_down = 0
        any_down = 0
        for p in state.enemies():
            for sp in p.summoner_spells or ():
                if not sp:
                    continue
                st = self.status(p.riot_id, sp, now)
                if not st.ready:
                    any_down += 1
                    if sp == "SummonerFlash":
                        flash_down += 1
        return {"my_flash_up": my_flash, "enemy_flash_down_count": flash_down,
                "enemy_spells_down_count": any_down}

    # ── 명령 ──
    def resolve_player(self, cmd: SpellCommand, state) -> Optional[str]:
        """SpellCommand → riot_id. 챔피언 이름 > 포지션 > (team=me) 순."""
        if cmd.team == "me" and cmd.champion is None and cmd.position is None:
            mp = state.me_player()
            return mp.riot_id if mp else None
        if cmd.champion:
            cands = [p for p in state.players if p.champion.lower() == cmd.champion.lower()]
            if cmd.explicit_team and cmd.team in ("enemy", "ally"):
                cands = [p for p in cands if p.is_ally == (cmd.team == "ally")] or cands
            return cands[0].riot_id if cands else None
        if cmd.position:
            p = state.by_position("ally" if cmd.team in ("ally", "me") else "enemy", cmd.position)
            return p.riot_id if p else None
        return None

    def handle_command(self, text: str, state, now: Optional[float] = None) -> CommandResult:
        """짧은 한국어 명령 처리(사용 기록 / 돌아옴 보고 / 조회). now 기본 = state.game_time."""
        now = state.game_time if now is None else now
        self.update_state(state)
        cmd = parse_spell_command(text, [p.champion for p in state.players])
        if cmd is None:
            return CommandResult(False, "누구의 어떤 주문인지 못 알아들었습니다. 예: '적 원딜 플'")
        pid = self.resolve_player(cmd, state)
        if pid is None:
            return CommandResult(False, "해당 플레이어를 찾지 못했습니다(포지션 정보 없음?).", spell=cmd.spell,
                                 action=cmd.action)
        who = self.label(pid)
        sp_ko = SPELL_KO.get(cmd.spell, cmd.spell)
        pl = state.find_player(pid)
        if pl is not None and pl.summoner_spells and any(pl.summoner_spells) and cmd.spell not in pl.summoner_spells:
            return CommandResult(False, f"{who}에게는 {josa_iga(sp_ko)} 없습니다.", pid, cmd.spell, cmd.action)
        if cmd.action == "used":
            # 스펙 §6.3: ? 구간에서 다시 썼다고 하면 재사용으로 보고 통찰을 추론한다(record_use).
            how = self.record_use(pid, cmd.spell, now, source="user")
            st = self.status(pid, cmd.spell, now)
            if how == "reused":
                extra = {"assumed_yes": "(우주적 통찰력 보유로 추정)",
                         "assumed_no": "(우주적 통찰력 없음으로 추정)"}.get(self.cosmic(pid), "")
                msg = f"{who} {sp_ko} 다시 사용 기록{extra}. 약 {_mmss(st.remaining)} 뒤 돌아옵니다."
            else:
                msg = f"{who} {sp_ko} 기록. 약 {_mmss(st.remaining)} 뒤 돌아옵니다."
            return CommandResult(True, msg, pid, cmd.spell, "used", st)
        if cmd.action == "ready":
            inferred = self.report_observed_ready(pid, cmd.spell, now)
            st = self.status(pid, cmd.spell, now)
            extra = {"assumed_yes": " (우주적 통찰력 보유로 추정)",
                     "assumed_no": " (우주적 통찰력 없음으로 추정)"}.get(inferred, "")
            return CommandResult(True, f"{who} {sp_ko} 돌아온 것으로 처리했습니다.{extra}",
                                 pid, cmd.spell, "ready", st)
        # 조회 답은 phase 기준(스펙 §6.3, 선언된 동작 변경): 통찰 있다면 기준 숫자 + 통찰 모를 때만 "늦으면 n초 더".
        st = self.status(pid, cmd.spell, now)
        ph, rem, _total = self.phase(pid, cmd.spell, now)
        if ph == "ready":
            msg = f"{who} {josa_eunneun(sp_ko)} 있는 것으로 봅니다." if st.tracked else f"{who} {sp_ko} 기록이 없습니다."
        elif ph == "maybe":
            msg = f"{who} {sp_ko} 이미 돌아왔을 수 있음, 늦어도 {_mmss(rem)}"
        else:
            msg = f"{who} {sp_ko} {_mmss(rem)} 남음"
            spread = st.remaining_max - st.remaining_min
            if self.cosmic(pid) == "unknown" and spread >= 0.5:
                msg += f"(통찰이 없으면 {_mmss(spread)} 더)"
        return CommandResult(True, msg, pid, cmd.spell, "query", st)

    # ── 이벤트 버스 ──
    def on_state(self, state) -> list:
        """적 주문이 (점 추정으로) 돌아온 순간 1회 알림을 낸다."""
        from coach.live.state import Alert  # 지연 import(순환 방지)

        self.update_state(state)
        out = []
        now = state.game_time
        enemy_ids = {p.riot_id for p in state.enemies()}
        for (pid, sp), use in list(self._uses.items()):
            if pid not in enemy_ids or use.alerted:
                continue
            st = self.status(pid, sp, now)
            if st.ready:
                use.alerted = True
                out.append(Alert(key=f"spell_ready:{pid}:{sp}:{use.used_at:.0f}",
                                 text=f"{self.label(pid)} {josa_iga(SPELL_KO.get(sp, sp))} 돌아왔을 수 있습니다.",
                                 priority=2, created_at=now, source="spells"))
        return out


def _mmss(sec: float) -> str:
    """초 → "m분 s초" 한국어."""
    s = max(0, int(round(sec)))
    m, s = divmod(s, 60)
    return f"{m}분 {s}초" if m else f"{s}초"

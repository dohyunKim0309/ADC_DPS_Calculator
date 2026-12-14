"""받아쓰기 보정: 사용자 말투("케틀 노플")를 기존 주문 명령 파서가 읽는 문장("케이틀린 점멸 사용")으로 바꾼다.

스펙 §6.5(음성 입력). 별칭·말투 어휘는 데이터(``coach/config/aliases.yaml``)이고, 이 모듈은 규칙만 갖는다.

· ``normalize_utterance(text, champion_names)`` → 정규화 문장(``route``·``parse_spell_command`` 입력).
  - "노+주문"(노플·노텔·노점·노힐·노베·노정·노탈·노유) → "<주문> 사용"
  - 주문 뒤 "있음/돌아옴/생김" → "돌아옴"
  - 챔피언 줄임말(케틀·블츠·미포)·유일한 앞부분(다리 → 다리우스)·붙여 쓴 이름(리신 → 리 신) → 그 판의 챔피언 이름
  - 조사(케틀이 → 케이틀린), 군말(어, 음, 그), 끝 마침표 정리. "?" 는 조회 표시라 남긴다.
· ``interpret_utterance`` 는 같은 일을 하면서 **확신이 없는 부분**을 함께 돌려준다:
  ``guesses``(받아쓰기 오타를 그 판 어휘로 고친 것)와 ``confidence``(자모 유사도 ``jamo_similarity`` — 높으면 조용히
  적용, 중간이면 고친 뜻으로 되묻기), ``ambiguous``(한 말이 그 판의 두 챔피언에 걸림 — 되묻기).
  명령의 빈 자리(대상·주문)는 ``_fill_slots`` 가 그 판 챔피언·줄임말·포지션·주문·"노+주문" 말로 채운다(실게임 "가오스 설진
  없어" → 카서스 탈진). 되묻기 자체는 ``coach.io.commands`` 가 한다.
· ``ack_text(heard)`` → "오케이, " + 들은 말(사용자 말투 그대로 받기).
· ``hint_prompt(champion_names)`` → whisper ``initial_prompt``(그 판 챔피언 이름·줄임말 + 명령 어휘).

import 시 부작용 없음(YAML 은 처음 쓸 때 읽고 캐시).
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

ALIASES_PATH = Path(__file__).resolve().parents[1] / "config" / "aliases.yaml"

# 받아쓰기 보정 확신 단계(``jamo_similarity`` = 자모 가중 편집 거리를 0~1 로 정규화한 값). 2026-12-14 사용자 결정:
# 높은 확신은 조용히 고치고, 중간 확신은 고친 뜻으로 되묻고("카서스 탈진이요?"), 낮으면 예전 흐름.
# [Hypothesis] 0.85 / 0.6 — "케이트린"→케이틀린(0.90)·"노텐"→노텔(0.92)은 높음, 실게임의 "가오스"→카서스(0.67)·
# "설진"→탈진(0.75)은 중간, "라인"↔"라이즈"(0.67) 같은 일반어는 명령 자리가 비어 있을 때만 후보가 된다(``_fill_slots``).
FUZZY_HIGH = 0.85
FUZZY_MEDIUM = 0.6
# 한글 두 음절 이하의 말은 이 값 이상이어야 빈 자리를 채운다(리뷰 Fix C 1차: 쓸까→쓰렛·이제→이렐·우린→아리·다들→바드 가
# 0.60, 정말→정글 0.67 로 채워졌다). [Hypothesis] 0.75 — 실게임 "설진"→탈진(0.75)은 유지된다.
FUZZY_SHORT_MIN = 0.75
FUZZY_MIN = FUZZY_HIGH          # 예전 이름(이름 유사도로 바로 고치는 문턱) — 지금은 높은 확신과 같다
# 1·2위 유사도 차가 이보다 작으면 하나로 고르지 않고 되묻는다(이름) 또는 고치지 않는다(빈 자리 채우기).
FUZZY_MARGIN = 0.08

_DROP_TRAIL = ".,!~…。"               # 토큰 끝에서 지우는 문장부호("?" 는 조회 표시라 남긴다)
# 챔피언 이름 뒤에 붙는 조사(떼고 비교). 긴 것부터.
_PARTICLES = ("한테", "에게", "이요", "은", "는", "이", "가", "을", "를", "도", "의", "요")
# "노플이야", "노텔임" 의 어미(떼고 비교). 긴 것부터.
_NO_ENDINGS = ("이라고", "이래", "이야", "이요", "이네", "이다", "라고", "임", "야", "요", "네", "래", "다")

_cache: dict = {}
_cache_lock = threading.Lock()


# ───────────────────────── 데이터 ─────────────────────────
def _str_list(v) -> list:
    """YAML 값 → 문자열 리스트(None·단일 값 허용)."""
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v if x is not None]
    return [str(v)]


def load_aliases(path: Optional[str] = None) -> dict:
    """``aliases.yaml`` → 정리된 dict(프로세스 안에서 캐시).

    반환 키: champions{줄임말: 이름}, no_spell{말: 주문 키}, spell_fix{오타: 주문 말}, ready_words, fillers, stt_noise, yes_words,
    no_words(리스트), words{quiet|speak|undo|detail|cosmic: 리스트}, quick{buy: 리스트, question: 리스트,
    timers{종류: 리스트}}. 빠진 섹션은 빈 값.
    """
    p = Path(path) if path else ALIASES_PATH
    key = str(p)
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    import yaml

    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    quick = raw.get("quick") or {}
    data = {
        "champions": {str(k): str(v) for k, v in (raw.get("champions") or {}).items()},
        "no_spell": {str(k): str(v) for k, v in (raw.get("no_spell") or {}).items()},
        "spell_fix": {str(k): str(v) for k, v in (raw.get("spell_fix") or {}).items()},
        "ready_words": _str_list(raw.get("ready_words")),
        "fillers": _str_list(raw.get("fillers")),
        "stt_noise": _str_list(raw.get("stt_noise")),
        "yes_words": _str_list(raw.get("yes_words")),
        "no_words": _str_list(raw.get("no_words")),
        "words": {str(k): _str_list(v) for k, v in (raw.get("words") or {}).items()},
        "quick": {"buy": _str_list(quick.get("buy")), "question": _str_list(quick.get("question")),
                  "timers": {str(k): _str_list(v) for k, v in (quick.get("timers") or {}).items()}},
    }
    with _cache_lock:
        _cache[key] = data
    return data


def compact(text: str) -> str:
    """비교용: 소문자 + 공백·문장부호 제거("조용히 해 줘." → "조용히해줘")."""
    return re.sub(r"[\s.,!?~…。·'\"]+", "", str(text or "")).lower()


def clean_heard(text: str) -> str:
    """받기 문장에 쓸 '들은 말': 앞뒤 공백·끝 문장부호(?, . 등) 제거, 공백 하나로."""
    t = " ".join(str(text or "").split())
    return t.rstrip(_DROP_TRAIL + "? ").strip()


def ack_text(heard: str) -> str:
    """사용자 말투 그대로 받기: ``ack_text("케틀 노플") == "오케이, 케틀 노플"``."""
    return "오케이, " + clean_heard(heard)


def josa_yo(word: str) -> str:
    """되묻기 어미: 받침이 있으면 "이요", 없으면 "요"("점멸이요", "카이사요"). 한글이 아니면 "요"."""
    w = clean_heard(word)
    if not w:
        return "요"
    ch = w[-1]
    code = ord(ch) - 0xAC00
    if 0 <= code < 11172 and code % 28 != 0:
        return "이요"
    return "요"


# ───────────────────────── 자모 유사도 ─────────────────────────
_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_JONG = ("", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ",
         "ㅄ", "ㅅ", "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ")


def _jamo(text: str) -> str:
    """한글 음절을 초·중·종성 자모로 풀어 쓴다(그 밖의 글자는 그대로). 받아쓰기 오타 비교용."""
    out = []
    for ch in text:
        code = ord(ch) - 0xAC00
        if 0 <= code < 11172:
            out.append(_CHO[code // 588] + _JUNG[(code % 588) // 28] + _JONG[code % 28])
        else:
            out.append(ch)
    return "".join(out)


# 받아쓰기에서 서로 잘 바뀌는 자모(교체 비용 반값). [Hypothesis] 예사·거센·된소리 짝(ㄱ/ㅋ/ㄲ …), ㄴ/ㄹ,
# 가까운 모음(ㅐ/ㅔ, ㅓ/ㅗ, ㅗ/ㅜ, ㅜ/ㅡ, ㅏ/ㅓ …) — 실게임 "가오스"(카서스)·"설진"(탈진)·stt_bench "노테"(노텔)에서 고름.
_SIMILAR_JAMO_GROUPS = ("ㄱㅋㄲ", "ㄷㅌㄸ", "ㅂㅍㅃ", "ㅈㅊㅉ", "ㅅㅆ", "ㄴㄹ",
                        "ㅐㅔ", "ㅓㅗ", "ㅗㅜ", "ㅜㅡ", "ㅏㅓ", "ㅕㅛ", "ㅙㅚㅞ", "ㅢㅣ")
_SIMILAR_JAMO = frozenset((a, b) for g in _SIMILAR_JAMO_GROUPS for a in g for b in g if a != b)
SIMILAR_JAMO_COST = 0.5


def jamo_similarity(a: str, b: str) -> float:
    """자모 단위 유사도(0~1) = 1 − 가중 편집 거리 / 긴 쪽 자모 수.

    한글 음절을 초·중·종성으로 풀고(``_jamo``) 넣기·빼기·바꾸기 비용 1, 비슷한 소리끼리 바꾸기는
    ``SIMILAR_JAMO_COST``(0.5). 예: "케이트린"↔"케이틀린" 0.90, "가오스"↔"카서스" 0.67. 둘 중 하나가 비면 0.
    """
    ja, jb = _jamo(a or ""), _jamo(b or "")
    if not ja or not jb:
        return 0.0
    prev = [float(j) for j in range(len(jb) + 1)]
    for i, ca in enumerate(ja, 1):
        cur = [float(i)] + [0.0] * len(jb)
        for j, cb in enumerate(jb, 1):
            sub = 0.0 if ca == cb else (SIMILAR_JAMO_COST if (ca, cb) in _SIMILAR_JAMO else 1.0)
            cur[j] = min(prev[j] + 1.0, cur[j - 1] + 1.0, prev[j - 1] + sub)
        prev = cur
    return max(0.0, 1.0 - prev[-1] / max(len(ja), len(jb)))


_similarity = jamo_similarity     # 예전 이름(이름 유사도)


def known_champion_names() -> frozenset:
    """모든 챔피언의 한국어 이름(띄어쓰기 뺀 형태) — 커밋된 정적 스냅샷에서(프로세스 안에서 캐시).

    이 판에 없는 **진짜 챔피언 이름**("벡스")을 그 판의 비슷한 챔피언으로 고치지 않으려고 쓴다
    ("벡스는 이 판에 없어요"가 맞는 대답). 스냅샷을 못 읽으면 빈 집합(그때는 별칭표만으로 거른다).
    """
    key = ("known_champions",)
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    try:
        from coach.data.static import load_snapshot_dict
        snap = load_snapshot_dict(allow_fetch=False)
        names = frozenset(str(c.get("name_ko", "")).replace(" ", "") for c in (snap.get("champions") or {}).values()
                          if c.get("name_ko"))
    except Exception:
        names = frozenset()
    with _cache_lock:
        _cache[key] = names
    return names


# ───────────────────────── 해석 ─────────────────────────
@dataclass(frozen=True)
class Interpretation:
    """``interpret_utterance`` 결과.

    text : 정규화 문장(``route`` 입력). 되묻기 대상(ambiguous) 말은 고치지 않고 그대로 둔다.
    heard : 받아쓴 원문(끝 문장부호 제거) — 받기 문장용.
    guesses : ((들은 말, 고친 말), ...) — 비슷한 챔피언 이름·주문 말·포지션 말로 고친 것.
    ambiguous : ((들은 말, (후보 이름, ...)), ...) — 그 판의 둘 이상 챔피언에 걸린 말. 되묻는다.
    confidence : 고친 것들의 가장 낮은 유사도(고친 게 없으면 1.0). ``FUZZY_HIGH`` 이상이면 조용히 적용하고,
        그보다 낮으면 상태를 바꾸기 전에 고친 뜻으로 되묻는다(``coach.io.commands``).
    """
    text: str
    heard: str
    guesses: tuple = ()
    ambiguous: tuple = ()
    confidence: float = 1.0


def _vocab(al: dict) -> frozenset:
    """챔피언 이름으로 오인하면 안 되는 명령 어휘(주문·포지션·팀·동작·군말·즉답 단어)."""
    key = ("vocab", id(al))
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    from coach.live.spells import (ACTION_ALIASES, POSITION_ALIASES, SPELL_ALIASES, SPELL_KO,
                                   TEAM_ALIASES)
    words = set()
    for table in (SPELL_ALIASES, POSITION_ALIASES, TEAM_ALIASES, ACTION_ALIASES):
        for vs in table.values():
            words.update(str(v).lower() for v in vs)
    words.update(v.lower() for v in SPELL_KO.values())
    for k in ("ready_words", "fillers", "yes_words", "no_words"):
        words.update(w.lower() for w in al.get(k, ()))
    for vs in (al.get("words") or {}).values():
        words.update(compact(w) for w in vs)
    q = al.get("quick") or {}
    words.update(compact(w) for w in q.get("question", ()))
    for vs in (q.get("timers") or {}).values():
        words.update(compact(w) for w in vs)
    words.update({"사용", "언제", "지금", "뭐", "뭘", "다음", "몇", "초", "몰라", "모름", "있어", "없어",
                  "승인", "거절", "좀", "더", "알려줘", "말해줘"})
    # 챔피언·주문으로 고치면 안 되는 흔한 말(의문사·대명사·부사). 리뷰 Fix C 1차: 누구→누누(0.75)·정말→정글·이제→이렐.
    words.update({"누구", "누가", "누군가", "어디", "어디서", "왜", "어떻게", "다들", "우린", "이제", "정말", "진짜",
                  "방금", "아까", "벌써", "아직", "다시", "계속", "자꾸", "그냥", "같이", "먼저", "다", "또", "잘"})
    fs = frozenset(w for w in words if w)
    with _cache_lock:
        _cache[key] = fs
    return fs


def _split_trailing(tok: str) -> tuple:
    """토큰 끝 문장부호 분리 → (본문, 남길 꼬리). 마침표류는 버리고 "?" 는 꼬리로 남긴다."""
    core = tok.rstrip(_DROP_TRAIL + "?")
    tail = tok[len(core):]
    return core, ("?" if "?" in tail else "")


def _no_spell(core: str, al: dict) -> Optional[str]:
    """"노플"·"노텔이야"·"노점멸" → 주문 키. 아니면 None("노틸" 은 None)."""
    if len(core) < 2 or not core.startswith("노"):
        return None
    table = al.get("no_spell") or {}
    rest = core[1:]
    if rest in table:
        return table[rest]
    for e in _NO_ENDINGS:
        if rest.endswith(e) and rest[:-len(e)] in table:
            return table[rest[:-len(e)]]
    return None


def _split_glued_no_spell(core: str, al: dict) -> Optional[tuple]:
    """붙여 받아쓴 "케틀노플" → ("케틀", "노플"). "노" 앞이 두 글자 이상이고 뒤가 노+주문일 때만."""
    for k in range(2, len(core) - 1):
        if core[k] == "노" and _no_spell(core[k:], al):
            return core[:k], core[k:]
    return None


def _split_glued_spell(core: str, names: list, al: dict, vocab: frozenset) -> Optional[tuple]:
    """붙여 받아쓴 "케틀플" → ("케틀", "플"): 끝이 주문 말이고 앞(2자 이상)이 그 판 챔피언으로 확실히 읽힐 때만."""
    from coach.live.spells import SPELL_ALIASES
    words = sorted({str(a) for vs in SPELL_ALIASES.values() for a in vs if not str(a).isascii()},
                   key=len, reverse=True)
    for w in words:
        if core.endswith(w) and len(core) - len(w) >= 2:
            m = _match_champion(core[:-len(w)], names, al, vocab)
            if m is not None and m[0] == "exact":
                return core[:-len(w)], w
    return None


def _forms(core: str) -> list:
    """비교 후보: 원형 + 조사 뗀 형태(남는 글자 2자 이상일 때만)."""
    out = [core]
    for p in _PARTICLES:
        if core.endswith(p) and len(core) - len(p) >= 2:
            out.append(core[:-len(p)])
    return out


def _match_champion(core: str, names: list, al: dict, vocab: frozenset):
    """토큰 하나 → ("exact", 이름, 형태) | ("ambiguous", (후보,...), 형태) | ("guess", 이름, 형태, 유사도) | None.

    순서: 명령 어휘면 None → 정확히 같은 이름(붙여 쓴 이름 포함) → 별칭표 ∪ 유일한 앞부분 → 자모 유사도
    (``FUZZY_MIN`` 이상, 이 판에 없는 진짜 챔피언 이름은 고치지 않음). names 가 비어 있으면(게임 없음) 별칭표만 쓴다.
    """
    forms = _forms(core)
    if any(f.lower() in vocab for f in forms):
        return None
    for f in forms:
        for n in names:
            if f == n or f == n.replace(" ", ""):
                return "exact", n, f
    table = al.get("champions") or {}
    for f in forms:
        cands = []
        target = table.get(f)
        if target and (not names or target in names):
            cands.append(target)
        if len(f) >= 2:
            cands += [n for n in names if n.replace(" ", "").startswith(f) and n not in cands]
        if len(cands) == 1:
            return "exact", cands[0], f
        if len(cands) > 1:
            return "ambiguous", tuple(cands), f
    if not names:
        return None
    known = known_champion_names()
    for f in forms:
        if len(f) < 2 or f in known:
            continue
        scores: dict = {}
        for n in names:
            scores[n] = max(scores.get(n, 0.0), _similarity(f, n.replace(" ", "")))
        for short, target in table.items():
            if target in names:
                scores[target] = max(scores.get(target, 0.0), _similarity(f, short))
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        if not ranked or ranked[0][1] < FUZZY_MIN:
            continue
        close = tuple(n for n, s in ranked if s >= FUZZY_MIN and s >= ranked[0][1] - FUZZY_MARGIN)
        if len(close) == 1:
            return "guess", close[0], f, ranked[0][1]
        return "ambiguous", close, f
    return None


_READY_RE_CACHE: dict = {}


def _ready_re(al: dict):
    """'<주문 말> 있음|돌아왔어 …' → '<주문 말> 돌아옴' 정규식(주문 말은 coach.live.spells 별칭)."""
    key = id(al)
    if key in _READY_RE_CACHE:
        return _READY_RE_CACHE[key]
    from coach.live.spells import SPELL_ALIASES, SPELL_KO
    spells = {str(a) for vs in SPELL_ALIASES.values() for a in vs} | set(SPELL_KO.values())
    sp = "|".join(re.escape(s) for s in sorted(spells, key=len, reverse=True))
    rw = "|".join(re.escape(w) for w in sorted(al.get("ready_words", ()), key=len, reverse=True))
    rx = re.compile(rf"(?:^|(?<=\s))({sp})\s*(?:{rw})(?=$|\s|\?)") if rw else None
    _READY_RE_CACHE[key] = rx
    return rx


def interpret_utterance(text: str, champion_names: Iterable = (), aliases: Optional[dict] = None) -> Interpretation:
    """받아쓴 문장 → ``Interpretation``(정규화 문장 + 확인·되묻기가 필요한 부분).

    슬래시 명령("/ask …")과 빈 문장은 그대로 돌려준다.
    champion_names : 그 판 챔피언 표시명(``PlayerState.champion``). 비면 별칭표로만 바꾼다.
    """
    raw = (text or "").strip()
    heard = clean_heard(raw)
    if not raw or raw.startswith("/"):
        return Interpretation(raw, heard)
    al = aliases if aliases is not None else load_aliases()
    vocab = _vocab(al)
    names = [str(n) for n in champion_names if n]
    from coach.live.spells import SPELL_KO

    # 띄어쓴 이름("미스 포츈")이 그대로 있으면 토큰 분리 전에 보호한다
    s = " ".join(raw.split())
    protected: dict = {}
    for i, n in enumerate(sorted({n for n in names if " " in n}, key=len, reverse=True)):
        if n in s:
            ph = f"\x00{i}\x00"
            s = s.replace(n, f" {ph} ")
            protected[ph] = n
    tokens = s.split()
    out: list = []
    guesses: list = []
    scores: list = []           # guesses 와 같은 순서의 유사도
    ambiguous: list = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in protected:
            out.append(protected[tok])
            i += 1
            continue
        core, tail = _split_trailing(tok)
        core = (al.get("spell_fix") or {}).get(core, core)       # 받아쓰기 오타("풀" → "플")
        sp = _no_spell(core, al)
        if sp is None and core == "노" and i + 1 < len(tokens):   # "노 플"
            nxt, _ = _split_trailing(tokens[i + 1])
            sp = _no_spell("노" + nxt, al)
            if sp is not None:
                i += 1
        if sp is not None:
            # "노플?" 의 물음표는 억양일 뿐 — 사용 보고로 읽는다(조회로 바꾸지 않음)
            out.append(f"{SPELL_KO.get(sp, sp)} 사용")
            i += 1
            continue
        glued = _split_glued_no_spell(core, al) if names else None
        if glued is not None:
            tokens[i:i + 1] = [glued[0], glued[1] + tail]
            continue
        m = _match_champion(core, names, al, vocab) if core else None
        if m is None and core and names:
            glued2 = _split_glued_spell(core, names, al, vocab)
            if glued2 is not None:
                tokens[i:i + 1] = [glued2[0], glued2[1] + tail]
                continue
        if m is not None:
            kind, val, form = m[:3]
            if kind == "exact":
                out.append(val + tail)
            elif kind == "guess":
                out.append(val + tail)
                guesses.append((form, val))
                scores.append(m[3])
            else:
                out.append(core + tail)
                ambiguous.append((form, val))
            i += 1
            continue
        if core or tail:
            out.append(core + tail)
        i += 1
    norm = " ".join(out)
    rx = _ready_re(al)
    if rx is not None:
        norm = rx.sub(lambda m_: f"{m_.group(1)} 돌아옴", norm)
    fillers = {w.lower() for w in al.get("fillers", ())}
    toks = norm.split()
    kept = [t for t in toks if _split_trailing(t)[0].lower() not in fillers]
    if kept and len(kept) < len(toks):
        norm = " ".join(kept)
    if names and not ambiguous:
        fixed = _fill_slots(norm, names, al, vocab)
        if fixed is not None:
            norm, more, more_scores = fixed
            guesses += more
            scores += more_scores
    conf = min(scores) if scores else 1.0
    if len(guesses) >= 2:       # 대상과 주문을 둘 다 추정했다 → 문장 전체가 추정이니 확인을 거친다
        conf = min(conf, FUZZY_HIGH - 0.01)
    return Interpretation(norm, heard, tuple(guesses), tuple(ambiguous), conf)


# ───────────────────────── 빈 자리 채우기(받아쓰기 보정) ─────────────────────────
def _hangul_len(s: str) -> int:
    """한글 음절 수."""
    return sum(1 for ch in s if 0 <= ord(ch) - 0xAC00 < 11172)


def _recognized(core: str, names: list, al: dict, vocab: frozenset) -> bool:
    """고치지 않을 말인가: ``_known_word`` 이거나 한글이 두 음절 미만인 말(너무 짧아 유사도가 뜻이 없다)."""
    return _hangul_len(core) < 2 or _known_word(core, names, al, vocab)


def is_champion_word(word: str, aliases: Optional[dict] = None) -> bool:
    """진짜 챔피언 이름(스냅샷의 모든 챔피언, 띄어쓰기 무시)이거나 별칭표의 줄임말·이름인가.

    "케틀은 이 판에 없어요" 는 이런 말에만 한다(컨트롤러 판정 2026-12-14: "지금 점멸 써도 돼?" 의 '지금' 은 대상이 아니다).
    """
    al = aliases if aliases is not None else load_aliases()
    w = (word or "").replace(" ", "")
    if not w:
        return False
    table = al.get("champions") or {}
    return w in known_champion_names() or w in table or w in {v.replace(" ", "") for v in table.values()}


def _known_word(core: str, names: list, al: dict, vocab: frozenset) -> bool:
    """아는 말인가(조사 뗀 형태 포함): 명령 어휘·군말·흔한 말, 이 판 챔피언 이름, 별칭표의 줄임말·이름, 진짜 챔피언 이름."""
    table = al.get("champions") or {}
    known = known_champion_names()
    game = {n.replace(" ", "") for n in names}
    aliases = set(table) | {v.replace(" ", "") for v in table.values()}
    fillers = {w.lower() for w in al.get("fillers", ())}
    for f in _forms(core):
        if f.lower() in vocab or f.lower() in fillers or f in game or f in aliases or f in known:
            return True
    return False


def _slot_vocab(names: list, al: dict) -> dict:
    """빈 자리별 보정 후보: {"target": [(비교 말, 정규화 말, 묶음 키)], "spell": [...], "team": [...]}.

    target = 이 판 챔피언 이름(띄어쓰기 뺀 형태)·그 판 챔피언을 가리키는 줄임말·포지션 말. spell = 주문 말(한국어)과
    "노+주문"(정규화 말은 "<주문> 사용"). team = 적/우리 말. 묶음 키가 같은 후보끼리는 1·2위 차(``FUZZY_MARGIN``)를 따지지 않는다.
    """
    from coach.live.spells import POSITION_ALIASES, SPELL_ALIASES, SPELL_KO, TEAM_ALIASES
    target = [(n.replace(" ", ""), n, ("champ", n)) for n in names]
    target += [(short, full, ("champ", full)) for short, full in (al.get("champions") or {}).items() if full in names]
    target += [(w, w, ("pos", pos)) for pos, ws in POSITION_ALIASES.items() for w in ws if not w.isascii()]
    spell = [(w.replace(" ", ""), w, ("spell", k)) for k, ws in SPELL_ALIASES.items() for w in ws if not w.isascii()]
    spell += [("노" + w, f"{SPELL_KO.get(k, k)} 사용", ("spell", k)) for w, k in (al.get("no_spell") or {}).items()]
    team = [(w, w, ("team", side)) for side in ("enemy", "ally") for w in TEAM_ALIASES[side] if not w.isascii()]
    return {"target": target, "spell": spell, "team": team}


def _best_slot_match(core: str, cands: list):
    """토큰 하나를 후보 목록에 맞춘다 → (유사도, 비교 말, 정규화 말) 또는 None.

    조사 뗀 형태까지 비교해 가장 높은 후보를 고르고, 다른 묶음 키의 2위와 ``FUZZY_MARGIN`` 이상 차이 날 때만 돌려준다.
    """
    best: dict = {}
    for f in _forms(core):
        for surface, norm_word, group in cands:
            s = jamo_similarity(f, surface)
            if s > best.get(group, (0.0,))[0]:
                best[group] = (s, surface, norm_word)
    if not best:
        return None
    ranked = sorted(best.values(), key=lambda x: x[0], reverse=True)
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < FUZZY_MARGIN:
        return None
    return ranked[0]


def _fill_slots(norm: str, names: list, al: dict, vocab: frozenset):
    """주문 명령의 **빈 자리**(대상·주문)를 그 판 어휘와 자모 유사도로 채운다(스펙 §6.5, 두 번째 실게임 시험 2026-12-14).

    실게임: "카서스 탈진 없어" → "가오스 설진 없어" 로 받아써져 "잘 못 들었어요"가 됐다. 여기서는 모르는 말 하나가
    빈 자리 후보와 ``FUZZY_MEDIUM`` 이상 비슷하면 그 말로 바꾸고, **바꾼 문장이 주문 명령으로 읽힐 때만** 받아들인다.
    · 이미 있는 자리는 채우지 않는다("자꾸 미드 노텔" 의 '자꾸' 를 그 판 '자크' 로 바꾸면 미드가 아니라 자크가 된다).
    · 명령이 이미 읽히면 팀 말만 본다: 팀을 말하지 않았고 모르는 말이 적/우리 말과 ``FUZZY_HIGH`` 이상 비슷할 때.
    · 아는 말(``_recognized``)은 고치지 않는다 — 이 판에 없는 진짜 챔피언 이름은 "이 판에 없어요"로 간다.
    Returns (새 정규화 문장, ((들은 말, 고친 말), ...), [유사도, ...]) 또는 None(고칠 것 없음).
    """
    from coach.live.spells import parse_spell_command
    toks = norm.split()
    if not toks or len(toks) > 5 or len(compact(norm)) > 20:
        return None
    cands = _slot_vocab(names, al)
    sc = parse_spell_command(norm, names)
    if sc is not None:
        if sc.explicit_team:
            return None
        need = {"team": FUZZY_HIGH}
    else:
        need = {}
        if parse_spell_command(norm + " 점멸", names) is None:
            need["target"] = FUZZY_MEDIUM
        if parse_spell_command("적 원딜 " + norm, names) is None:
            need["spell"] = FUZZY_MEDIUM
        if not need:
            return None
    out, fixes, scores, fixed = list(toks), [], [], set()
    for i, tok in enumerate(toks):
        core, tail = _split_trailing(tok)
        if not need or _recognized(core, names, al, vocab):
            continue
        pick = None
        short = _hangul_len(core) <= 2
        for slot, floor in need.items():
            floor = max(floor, FUZZY_SHORT_MIN) if short else floor
            m = _best_slot_match(core, cands[slot])
            if m is not None and m[0] >= floor and (pick is None or m[0] > pick[1][0]):
                pick = (slot, m)
        if pick is None:
            continue
        slot, (score, surface, norm_word) = pick
        out[i] = norm_word + tail
        fixes.append((core, surface))
        scores.append(score)
        fixed.add(i)
        del need[slot]
    if not fixes:
        return None
    text = " ".join(out)
    if parse_spell_command(text, names) is None:
        return None
    # 고친 문장에 모르는 말이 남으면 받지 않는다(리뷰 Fix C 1차: "정말 점멸 아깝다" 의 '아깝다' — 명령이 아니라 말이다).
    for i, tok in enumerate(toks):
        core = _split_trailing(tok)[0]
        if i not in fixed and core and not _known_word(core, names, al, vocab):
            return None
    return text, fixes, scores


def normalize_utterance(text: str, champion_names: Iterable = ()) -> str:
    """받아쓴 문장 → 명령 파서가 읽는 문장. ``normalize_utterance("케틀 노플", ["케이틀린"]) == "케이틀린 점멸 사용"``.

    되묻기 대상(그 판의 두 챔피언에 걸리는 말)은 고치지 않고 남긴다 — 확인 규칙은 ``interpret_utterance`` 참조.
    """
    return interpret_utterance(text, champion_names).text


# ───────────────────────── 잡음·군말 ─────────────────────────
def is_stt_noise(text: str, aliases: Optional[dict] = None) -> bool:
    """무음·잡음에서 whisper 가 지어내는 문장("시청해 주셔서 감사합니다")인가(앞부분 일치)."""
    al = aliases if aliases is not None else load_aliases()
    c = compact(text)
    return bool(c) and any(c.startswith(compact(w)) for w in al.get("stt_noise", ()) if compact(w))


def is_unclear(text: str, aliases: Optional[dict] = None) -> bool:
    """되물어야 할 짧은 말인가: 글자가 없음 · 군말만 · 되묻기 없이 온 "응/어" · 받아쓰기 잡음."""
    al = aliases if aliases is not None else load_aliases()
    t = (text or "").strip()
    if not t:
        return False
    if not any(ch.isalnum() for ch in t):
        return True
    if is_stt_noise(t, al):
        return True
    fill = {compact(w) for w in al.get("fillers", ())}
    toks = [compact(x) for x in t.split()]
    toks = [x for x in toks if x]
    if toks and all(x in fill for x in toks):
        return True
    return compact(t) in {compact(w) for w in al.get("yes_words", ())}


# ───────────────────────── whisper 힌트 ─────────────────────────
_HINT_HEAD = ("롤 음성 명령. 적 원딜 노플, 노텔, 노점, 노힐, 노베, 노정, 노탈, 노유, 플 있음, 플 언제, "
              "통찰 있어, 용 언제, 바론 언제, 대포 언제, 지금 뭐 사, 자세히, 조용히, 말해, 승인, 취소.")


def hint_prompt(champion_names: Iterable = ()) -> str:
    """whisper ``initial_prompt``: 명령 어휘 + 그 판 챔피언 이름(줄임말 최대 2개 괄호).

    챔피언 이름을 **끝에** 둔다 — faster-whisper 는 긴 프롬프트의 앞부분을 잘라 낸다(마지막 223 토큰만 씀).
    [Hypothesis] 힌트가 그 판 이름·줄임말 받아쓰기를 돕는다(stt_bench 로 힌트 유무를 비교한다).
    """
    try:
        table = load_aliases().get("champions") or {}
    except Exception:
        table = {}
    rev: dict = {}
    for short, full in table.items():
        rev.setdefault(full, []).append(short)
    parts = []
    for n in champion_names:
        if not n:
            continue
        shorts = rev.get(str(n), [])[:2]
        parts.append(f"{n}({', '.join(shorts)})" if shorts else str(n))
    if not parts:
        return _HINT_HEAD
    return f"{_HINT_HEAD} 챔피언: {', '.join(parts)}."

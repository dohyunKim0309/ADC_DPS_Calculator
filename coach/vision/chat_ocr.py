"""채팅 영역 읽기 — 화면 캡처 + macOS Vision 문자 인식 (스펙 §6.9). [Experimental]

팀원이 Tab 스코어보드에서 적 소환사 주문을 누르면 게임이 팀 채팅에 한 줄을 쓴다(research.md §5.4 —
쿨 중이면 남은 초까지). 이 모듈은 그 줄을 **읽어 오기만** 한다:

    ChatReader: 약 1초마다 grab(region) → ocr(img) → LineDeduper(처음 보는 줄만) → on_line(line)

줄의 뜻은 해석하지 않는다. on_line 쪽(앱, Task 7)이 기존 ``SummonerSpellTracker.apply_chat_message``
(→ ``parse_chat_spell_timer``)로 넘긴다. 그래서 한국어 문구가 확정되면(Task 8) 파서의 별칭 표만 고치면 되고
이 모듈은 그대로다. ``chat_line_game_time`` 은 줄 앞 타임스탬프(사용자가 켜 둠)를 게임 시각으로 바꿔
``apply_chat_message(..., now=...)`` 에 넘길 수 있게 한다 — 오래된 줄을 늦게 읽어도 남은 초가 밀리지 않는다.

- 화면 원본은 저장하지 않는다(다른 플레이어 이름). 메모리에서만 쓰고 버린다.
- macOS 전용 import(Vision·Quartz·objc·cv2)는 함수 안에서 한다. 다른 플랫폼에서도 이 모듈은 import 되고,
  ``available()`` 이 (False, 사유)를 돌려 기능만 꺼진다.
- 진단: ``python -m coach.vision.chat_ocr [--region L T W H]`` — 한 번 캡처해 읽은 줄과 걸린 시간을 출력(저장 없음).

[Hypothesis] 한국어 채팅 문구, 채팅창 위치(``DEFAULT_CHAT_REGION``), 롤 채팅 글꼴·반투명 배경에서의 Vision
인식률은 미확인 → 첫 실게임에서 그런 줄이 찍힌 화면으로 보정한다(Task 8).
"""

from __future__ import annotations

import contextlib
import logging
import re
import sys
import threading
import time
import unicodedata
from collections import OrderedDict
from typing import Callable, Iterable, Optional, Sequence

import numpy as np

from coach.live.spells import SPELL_KO, SPELL_SHORT_KO, normalize_spell

from .capture import grab_screen

log = logging.getLogger(__name__)

# [Hypothesis] 1920×1080·HUD 기본 배율에서 왼쪽 아래 채팅창(메시지 줄 + 입력 줄)을 넉넉히 덮는 추정치.
# (left, top, w, h) 캡처 프레임 픽셀. 가운데 아래 챔피언 HUD(x≈580~) 는 피한다. 사람마다 HUD·채팅 배율이
# 달라 설정값(chat.region)으로 덮어쓴다 — 첫 실게임 화면으로 보정(Task 8).
DEFAULT_CHAT_REGION: tuple[int, int, int, int] = (0, 640, 580, 400)

OCR_LANGUAGES: tuple[str, ...] = ("ko-KR", "en-US")


class OcrUnavailable(RuntimeError):
    """Vision 문자 인식을 쓸 수 없는 환경(맥이 아님·pyobjc-framework-Vision 없음)."""


# ───────────────────────── 가용성 ─────────────────────────
def vision_support() -> tuple[bool, str]:
    """(Vision 문자 인식 가능?, 사유 한 줄). macOS + pyobjc-framework-Vision + 한국어 인식 지원(macOS 13+)."""
    if sys.platform != "darwin":
        return False, f"채팅 읽기(Vision 문자 인식)는 macOS 전용(platform={sys.platform})"
    try:
        import Quartz  # type: ignore  # noqa: F401
        import Vision  # type: ignore
    except Exception as e:  # noqa: BLE001 — ImportError 외 프레임워크 로드 오류도 포함
        return False, f"Vision 없음({type(e).__name__}) — `pip install pyobjc-framework-Vision`"
    try:
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        langs, _err = req.supportedRecognitionLanguagesAndReturnError_(None)
        if langs is not None and "ko-KR" not in list(langs):
            return False, "Vision 이 한국어(ko-KR) 인식을 지원하지 않음(macOS 13 이상 필요)"
    except Exception as e:  # noqa: BLE001
        return False, f"Vision 초기화 실패({type(e).__name__})"
    return True, "macOS Vision 문자 인식(ko-KR)"


def available() -> tuple[bool, str]:
    """(채팅 읽기 가능?, 사유) — Vision 문자 인식 + 화면 캡처(권한 포함)가 모두 될 때만 True.

    실제 캡처·인식은 하지 않는다(앱 자기 점검용). 기존 ``available()`` 규약: 안 되면 기능만 끈다.
    """
    ok, why = vision_support()
    if not ok:
        return False, why
    from .capture import capture_support

    ok2, why2 = capture_support()
    if not ok2:
        return False, why2
    return True, f"{why} + {why2}"


# ───────────────────────── OCR 줄 정리 ─────────────────────────
# 줄 앞 타임스탬프: "12:34", "[12:34]", OCR 흔들림 "12.34"/"12;34", 1시간 넘으면 "1:02:03".
_TS_LEAD = re.compile(r"^\s*\[?\s*(?:(\d{1,2})\s*[:;.,]\s*)?(\d{1,2})\s*[:;.,]\s*(\d{2})(?!\d)\s*\]?\s*")
_TS_CANON = re.compile(r"^(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?=\s|$)")
# 보낸 사람 "이름 (챔피언):본문" 에서 OCR 이 콜론 뒤 공백을 빼먹은 경우. 파서는 첫 ": " 로 보낸 사람을 자른다.
_SENDER_COLON = re.compile(r"\)\s*:(?=\S)")


def clean_ocr_line(text: str) -> str:
    """OCR 한 줄의 흔한 흔들림만 고친다(뜻은 바꾸지 않는다).

    - 유니코드 NFC, 겹친 공백 → 한 칸, 앞뒤 공백 제거
    - 줄 앞 타임스탬프를 ``mm:ss `` 로 통일(괄호·구분자 ``. ; ,`` 흔들림) — 파서의 타임스탬프 제거와 중복 제거 키가
      프레임마다 같아지도록
    - ``(챔피언):본문`` → ``(챔피언): 본문`` — 파서가 보낸 사람을 잘라 내도록(안 그러면 보낸 사람 챔피언이 잡힐 수 있다)

    [Hypothesis] 롤 채팅 실화면에서 어떤 흔들림이 실제로 나는지는 미확인(합성 이미지에선 Vision 이 원문 그대로 읽음).
    """
    s = " ".join(unicodedata.normalize("NFC", text or "").split())
    if not s:
        return ""
    m = _TS_LEAD.match(s)
    if m:
        h, mm, ss = m.groups()
        ts = f"{h}:{mm}:{ss}" if h else f"{mm}:{ss}"
        rest = s[m.end():]
        s = f"{ts} {rest}" if rest else ts
    return _SENDER_COLON.sub("): ", s)


def chat_line_game_time(line: str) -> Optional[float]:
    """줄 앞 타임스탬프 → 게임 시각(초). 타임스탬프가 없거나 이상하면 None.

    결과를 ``apply_chat_message(line, state, now=...)`` 의 now 로 쓰면(None 이면 ``state.game_time``), 남은 초가
    '그 줄이 쓰인 시각' 기준으로 적용된다(늦게 읽은 줄·다시 읽힌 줄도 같은 복귀 시각 → 멱등).
    [Hypothesis] 롤 채팅 타임스탬프는 게임 시계(mm:ss)다(벽시계가 아님) — 첫 실게임에서 확인. 확인 전에는
    받는 쪽이 ``0 <= game_time - 결과 <= 수십 초`` 처럼 그럴듯할 때만 쓰고, 아니면 game_time 으로 되돌아갈 것.
    """
    m = _TS_CANON.match(clean_ocr_line(line))
    if not m:
        return None
    h, mm, ss = m.groups()
    if int(ss) >= 60:
        return None
    return float(int(h or 0) * 3600 + int(mm) * 60 + int(ss))


def group_fragments(frags: Iterable[Sequence]) -> list[str]:
    """Vision 조각들을 화면 줄로 묶는다 → 위→아래 순서의 문자열 목록.

    frags: ``(text, x, y, w, h)`` — Vision ``boundingBox`` 정규화 좌표(0~1, **원점 왼쪽 아래**).
    Vision 은 한 줄 안에서 간격이 크면 조각을 나누고(예: 타임스탬프와 본문) 결과 순서도 위→아래가 아니다.
    세로 중심이 더 작은 조각 높이의 절반 안이면 같은 줄로 보고 x 순서로 한 칸 띄워 잇는다.
    """
    items = []
    for f in frags:
        text, x, y, w, h = f[0], float(f[1]), float(f[2]), float(f[3]), float(f[4])
        if text and str(text).strip():
            items.append((str(text).strip(), x, y + h / 2.0, h))
    items.sort(key=lambda it: -it[2])                 # 위(큰 y)부터
    rows: list[dict] = []
    for text, x, cy, h in items:
        row = rows[-1] if rows else None
        if row is not None and abs(row["cy"] - cy) <= 0.5 * min(row["h"], h):
            row["parts"].append((x, text))
        else:
            rows.append({"cy": cy, "h": h, "parts": [(x, text)]})
    return [" ".join(t for _, t in sorted(r["parts"], key=lambda p: p[0])) for r in rows]


# ───────────────────────── Vision OCR ─────────────────────────
def _as_bgr(img) -> np.ndarray:
    """캡처 프레임 → (h, w, 3) uint8 BGR. 회색(2차원)·BGRA 도 받는다."""
    a = np.asarray(img)
    if a.ndim == 2:
        a = np.repeat(a[:, :, None], 3, axis=2)
    elif a.ndim == 3 and a.shape[2] >= 4:
        a = a[:, :, :3]
    if a.dtype != np.uint8:
        a = np.clip(a, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(a)


def _bgr_to_cgimage(bgr: np.ndarray, Quartz):
    """BGR 배열 → CGImage. 메모리 B,G,R,X = 32비트 리틀엔디언 XRGB(알파 무시)로 넘긴다."""
    h, w = bgr.shape[:2]
    bgrx = np.empty((h, w, 4), np.uint8)
    bgrx[:, :, :3] = bgr
    bgrx[:, :, 3] = 255
    provider = Quartz.CGDataProviderCreateWithCFData(bgrx.tobytes())
    return Quartz.CGImageCreate(
        w, h, 8, 32, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(),
        Quartz.kCGBitmapByteOrder32Little | Quartz.kCGImageAlphaNoneSkipFirst,
        provider, None, False, Quartz.kCGRenderingIntentDefault)


def vision_ocr_lines(img, *, languages: Sequence[str] = OCR_LANGUAGES, upscale: float = 1.0,
                     language_correction: bool = True) -> list[str]:
    """캡처 프레임(BGR) → 읽은 줄 목록(위→아래, ``clean_ocr_line`` 적용). Vision ``VNRecognizeTextRequest`` 정확 모드.

    languages: 인식 언어 우선순위(기본 ``["ko-KR", "en-US"]``).
    upscale: 1 보다 크면 인식 전에 확대(작은 채팅 글꼴 대비 보정 손잡이). 합성 11~16px 글자에선 차이 없었다.
    language_correction: Vision 언어 교정. 켜면 느리지만(합성 기준 ~110ms vs ~55ms) 12px 에서 오독이 줄었다.
    맥이 아니거나 Vision 이 없으면 ``OcrUnavailable``. 이미지는 저장하지 않는다.
    """
    try:
        import objc  # type: ignore
        import Quartz  # type: ignore
        import Vision  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise OcrUnavailable(f"Vision 없음({type(e).__name__}) — macOS + pyobjc-framework-Vision 필요") from e
    bgr = _as_bgr(img)
    if bgr.size == 0:
        return []
    if upscale and upscale != 1.0:
        import cv2

        bgr = cv2.resize(bgr, None, fx=float(upscale), fy=float(upscale), interpolation=cv2.INTER_CUBIC)
    frags = []
    with objc.autorelease_pool():
        cg = _bgr_to_cgimage(bgr, Quartz)
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        req.setRecognitionLanguages_(list(languages))
        req.setUsesLanguageCorrection_(bool(language_correction))
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg, {})
        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise RuntimeError(f"Vision 문자 인식 실패: {err}")
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            bb = obs.boundingBox()
            frags.append((str(cands[0].string()), float(bb.origin.x), float(bb.origin.y),
                          float(bb.size.width), float(bb.size.height)))
    return [s for s in (clean_ocr_line(t) for t in group_fragments(frags)) if s]


# ───────────────────────── 중복 제거 ─────────────────────────
class LineDeduper:
    """처음 보는 줄만 통과시킨다. 키 = 타임스탬프+본문(정리 후 공백 전부 제거, 대소문자 무시).

    채팅창은 같은 줄을 여러 프레임 보여 주므로 키를 기억해 둔다. 같은 본문이라도 타임스탬프가 다르면 새 줄
    (같은 주문을 다른 시각에 다시 누른 경우). 기억은 최근에 본 순서로 ``max_keep`` 개 — 화면에 계속 보이는 줄은
    매 프레임 '최근'으로 갱신되어 밀려나지 않는다(``max_keep`` 는 화면에 보이는 줄 수보다 커야 한다).
    한계: OCR 이 같은 줄을 프레임마다 다른 글자로 읽으면(흐려지는 줄 등) 새 줄로 다시 나온다 — 받는 쪽이
    ``chat_line_game_time`` 을 now 로 쓰면 다시 적용해도 결과가 같다.
    """

    def __init__(self, max_keep: int = 200):
        self.max_keep = max(1, int(max_keep))
        self._seen: OrderedDict[str, None] = OrderedDict()

    @staticmethod
    def key(line: str) -> str:
        """중복 판정 키(정리 → 공백 제거 → casefold)."""
        return "".join(clean_ocr_line(line).split()).casefold()

    def feed(self, lines: Iterable[str]) -> list[str]:
        """이번 프레임의 줄들 → 처음 보는 줄만(들어온 순서 유지, 원문 그대로). 빈 줄은 무시."""
        new = []
        for line in lines:
            k = self.key(line or "")
            if not k:
                continue
            if k in self._seen:
                self._seen.move_to_end(k)
                continue
            self._seen[k] = None
            new.append(line)
        while len(self._seen) > self.max_keep:
            self._seen.popitem(last=False)
        return new

    def reset(self) -> None:
        """기억을 비운다(새 게임 등)."""
        self._seen.clear()


# ───────────────────────── 읽기 루프 ─────────────────────────
def _autorelease_pool():
    """macOS 면 objc 자동 해제 풀(워커 스레드에서 ObjC 객체가 쌓이지 않게), 아니면 빈 컨텍스트."""
    if sys.platform == "darwin":
        try:
            import objc  # type: ignore

            return objc.autorelease_pool()
        except Exception:  # noqa: BLE001
            pass
    return contextlib.nullcontext()


class ChatReader:
    """채팅 영역을 주기적으로 읽어 새 줄마다 ``on_line(line)`` 을 부른다.

    Args:
        region: (left, top, w, h) 캡처 프레임 픽셀(맥은 주 화면 기준 전역 픽셀). 리스트도 받는다(설정 YAML).
        on_line: 새 줄 콜백(위→아래 = 오래된 줄부터, ``clean_ocr_line`` 을 거친 줄). 예외는 삼키고 로그만.
        grab: ``grab(region) -> BGR 배열 | None``. 기본 ``capture.grab_screen``.
        ocr: ``ocr(img) -> list[str]``. 기본 ``vision_ocr_lines``.
        interval: 폴링 간격(초). 스펙 §6.9 "약 1초".
        enabled_fn: False 면 그 회차는 캡처도 하지 않는다(롤이 맨 앞인 게임 중에만 — §6.7). 예외는 False 로 본다.

    캡처·OCR 실패는 삼키고 ``errors``/``last_error`` 에 남긴다(같은 오류는 한 번만 경고 로그).
    """

    def __init__(self, region, on_line: Callable[[str], None], *,
                 grab: Optional[Callable] = None, ocr: Optional[Callable] = None,
                 interval: float = 1.0, enabled_fn: Callable[[], bool] = lambda: True):
        r = tuple(int(v) for v in region)
        if len(r) != 4 or r[2] <= 0 or r[3] <= 0:
            raise ValueError(f"region 은 (left, top, w, h) 이고 w·h > 0 이어야 한다: {region!r}")
        self.region: tuple[int, int, int, int] = r
        self.on_line = on_line
        self._grab = grab or grab_screen
        self._ocr = ocr or vision_ocr_lines
        self.interval = float(interval)
        self.enabled_fn = enabled_fn
        self.deduper = LineDeduper()
        self.errors = 0
        self.last_error: Optional[str] = None
        self._logged_error: Optional[str] = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _note_error(self, where: str, e: BaseException) -> None:
        self.errors += 1
        self.last_error = f"{where}: {type(e).__name__}: {e}"
        if self.last_error != self._logged_error:   # 1초마다 같은 경고를 찍지 않는다
            self._logged_error = self.last_error
            log.warning("[chat] %s", self.last_error)

    def _enabled(self) -> bool:
        try:
            return bool(self.enabled_fn())
        except Exception as e:  # noqa: BLE001
            self._note_error("enabled_fn", e)
            return False

    def poll_once(self) -> list[str]:
        """한 번 캡처·인식해 새 줄을 on_line 에 넘기고 그 목록을 돌려준다(꺼짐·실패면 [])."""
        with self._lock:
            if not self._enabled():
                return []
            try:
                img = self._grab(self.region)
            except Exception as e:  # noqa: BLE001 — 권한·검은 프레임·창 없음: 다음 회차에 다시
                self._note_error("캡처", e)
                return []
            if img is None:
                return []
            try:
                # 어떤 OCR 이 와도 정리 규칙을 거치게 한다(콜론 뒤 공백 누락 → 파서가 보낸 사람 챔피언을 잡는 문제 등)
                lines = [clean_ocr_line(s) for s in (self._ocr(img) or [])]
            except Exception as e:  # noqa: BLE001
                self._note_error("OCR", e)
                return []
            new = self.deduper.feed(lines)
        for line in new:
            try:
                self.on_line(line)
            except Exception as e:  # noqa: BLE001 — 받는 쪽 버그로 읽기를 멈추지 않는다
                self._note_error("on_line", e)
        return new

    def _run(self) -> None:
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                with _autorelease_pool():
                    self.poll_once()
            except Exception as e:  # noqa: BLE001
                self._note_error("poll", e)
            self._stop.wait(max(0.0, self.interval - (time.monotonic() - t0)))

    def start(self) -> "ChatReader":
        """데몬 스레드 시작(이미 돌고 있으면 그대로)."""
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="chat-ocr", daemon=True)
            self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        """스레드 정지(현재 회차가 끝날 때까지 최대 timeout 초 기다린다)."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)


# ───────────────────────── 알림 문장 ─────────────────────────
def _has_final_consonant(ch: str) -> bool:
    """한글 음절에 받침이 있으면 True. 한글이 아니면 True('이라고' 쪽)로 둔다."""
    if "가" <= ch <= "힣":
        return (ord(ch) - 0xAC00) % 28 != 0
    return True


def chat_announcement(champion_ko: str, spell_key: str) -> str:
    """채팅에서 읽은 적 주문 소식 → 말할 문장. 예: ("다리우스", "SummonerFlash") → "다리우스 노플이라고 합니다".

    '…이라고 합니다' 는 채팅 출처(남이 알려 준 정보)임을 드러내는 말투(스펙 §6.9). 받침 있으면 '이라고', 없으면 '라고'.
    spell_key 는 안정 키 또는 별칭("Flash", "점멸"). 짧은 표기가 없으면 한국어 이름, 그것도 없으면 받은 그대로.
    """
    key = normalize_spell(spell_key) or spell_key
    short = SPELL_SHORT_KO.get(key) or SPELL_KO.get(key) or str(spell_key)
    word = "노" + short
    particle = "이라고" if _has_final_consonant(word[-1]) else "라고"
    return f"{(champion_ko or '').strip()} {word}{particle} 합니다".strip()


# ───────────────────────── 진단 ─────────────────────────
def main(argv: Optional[Sequence[str]] = None) -> int:
    """한 번 캡처해 읽은 줄·걸린 시간을 출력한다(영역 보정용). 이미지는 저장하지 않는다."""
    import argparse

    p = argparse.ArgumentParser(prog="python -m coach.vision.chat_ocr", description="채팅 영역 OCR 진단(저장 없음)")
    p.add_argument("--region", type=int, nargs=4, metavar=("L", "T", "W", "H"), default=list(DEFAULT_CHAT_REGION))
    p.add_argument("--upscale", type=float, default=1.0)
    a = p.parse_args(argv)
    ok, why = available()
    print(f"채팅 읽기: {'가능' if ok else '불가'} — {why}")
    if not ok:
        return 1
    t0 = time.perf_counter()
    try:
        img = grab_screen(tuple(a.region))
    except Exception as e:  # noqa: BLE001 — 진단: 이유만 보여 준다
        print(f"캡처 실패: {type(e).__name__}: {e}")
        return 1
    t1 = time.perf_counter()
    lines = vision_ocr_lines(img, upscale=a.upscale)
    t2 = time.perf_counter()
    print(f"영역 {tuple(a.region)} → 프레임 {img.shape[1]}x{img.shape[0]}, 캡처 {1000 * (t1 - t0):.0f}ms, "
          f"인식 {1000 * (t2 - t1):.0f}ms, {len(lines)}줄")
    for line in lines:
        t = chat_line_game_time(line)
        print(f"  [{'--:--' if t is None else f'{int(t) // 60:02d}:{int(t) % 60:02d}'}] {line}")
    del img
    return 0


if __name__ == "__main__":
    sys.exit(main())

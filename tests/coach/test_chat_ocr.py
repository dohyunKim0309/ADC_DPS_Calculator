"""coach.vision.chat_ocr — 채팅 영역 OCR 줄 정리·중복 제거·읽기 루프·알림 문장 테스트.

Vision 이 필요한 테스트(`test_vision_ocr_renders_korean`)만 macOS + pyobjc-framework-Vision 에서 돈다.
나머지는 가짜 grab/ocr 로 게임·화면 없이 돈다. 화면 원본은 저장하지 않는다.
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

from coach.live.spells import SummonerSpellTracker, parse_chat_spell_timer
from coach.live.state import parse_allgamedata
from coach.vision import chat_ocr
from coach.vision.chat_ocr import (ChatReader, LineDeduper, chat_announcement, chat_line_game_time,
                                   clean_ocr_line, group_fragments)

FIX = Path(__file__).parent / "fixtures" / "live"


# ─────────────────────────── 중복 제거 ───────────────────────────
def test_dedupe_repeated_frames():
    """같은 줄이 3프레임 연속 보이면 한 번만 새 줄. 새 줄은 들어온 순서대로."""
    d = LineDeduper(max_keep=200)
    a = "12:34 홍길동 (애쉬): 다리우스 점멸 - 245초"
    b = "12:40 김철수 (쓰레쉬): 케이틀린 회복 - 120초"
    assert d.feed([a]) == [a]
    assert d.feed([a]) == []
    assert d.feed([a, b]) == [b]
    assert d.feed([a, b]) == []


def test_dedupe_key_is_timestamp_plus_body():
    """OCR 공백 흔들림은 같은 줄, 본문이 같아도 타임스탬프가 다르면 새 줄."""
    d = LineDeduper()
    assert d.feed(["12:34 다리우스 점멸 - 245초"]) == ["12:34 다리우스 점멸 - 245초"]
    assert d.feed(["12:34  다리우스 점멸 -245초 "]) == []
    assert d.feed(["15:10 다리우스 점멸 - 245초"]) == ["15:10 다리우스 점멸 - 245초"]
    assert d.feed(["", "   "]) == []                      # 빈 줄은 무시


def test_dedupe_max_keep_evicts_oldest_but_keeps_visible():
    """max_keep 를 넘으면 가장 오래 안 보인 줄부터 잊는다. 계속 보이는 줄은 다시 나오지 않는다."""
    d = LineDeduper(max_keep=2)
    assert d.feed(["00:01 a"]) == ["00:01 a"]
    assert d.feed(["00:02 b"]) == ["00:02 b"]
    assert d.feed(["00:01 a", "00:03 c"]) == ["00:03 c"]   # a 는 방금 다시 보여 남고 b 가 밀려남
    assert d.feed(["00:01 a"]) == []
    assert d.feed(["00:02 b"]) == ["00:02 b"]


# ─────────────────────────── OCR 줄 정리 ───────────────────────────
def test_group_fragments_into_lines():
    """Vision 조각(정규화 좌표, 원점 왼쪽 아래)을 위→아래 줄로 묶고, 같은 줄은 x 순서로 잇는다."""
    frags = [
        ("12:41 다리우스 점멸 사용 가능", 0.004, 0.139, 0.312, 0.167),
        ("케이틀린 회복 - 120초", 0.315, 0.417, 0.227, 0.194),   # 같은 줄인데 간격이 커서 따로 나온 조각
        ("12:34 홍길동 (애쉬): 다리우스 점멸 - 245초", 0.004, 0.694, 0.458, 0.222),
        ("12:40", 0.004, 0.444, 0.073, 0.167),
        ("  ", 0.5, 0.9, 0.1, 0.05),
    ]
    assert group_fragments(frags) == [
        "12:34 홍길동 (애쉬): 다리우스 점멸 - 245초",
        "12:40 케이틀린 회복 - 120초",
        "12:41 다리우스 점멸 사용 가능",
    ]
    assert group_fragments([]) == []


@pytest.mark.parametrize("raw, want", [
    ("12:34 홍길동 (애쉬): 다리우스 점멸 - 245초", "12:34 홍길동 (애쉬): 다리우스 점멸 - 245초"),
    ("[12.34]  홍길동 (애쉬):다리우스 점멸 - 245초", "12:34 홍길동 (애쉬): 다리우스 점멸 - 245초"),
    ("1:02:03 다리우스 점멸 4:05", "1:02:03 다리우스 점멸 4:05"),
    ("  gg  wp ", "gg wp"),
])
def test_clean_ocr_line(raw, want):
    """흔한 OCR 흔들림(타임스탬프 구분자·괄호, 콜론 뒤 공백 누락, 겹친 공백)만 고친다."""
    assert clean_ocr_line(raw) == want


def test_chat_line_game_time():
    """줄 앞 타임스탬프 → 게임 시각(초). 없으면 None."""
    assert chat_line_game_time("12:34 다리우스 점멸 - 245초") == 754.0
    assert chat_line_game_time("[03:20] 쓰레쉬 점멸") == 200.0
    assert chat_line_game_time("1:02:03 다리우스 점멸") == 3723.0
    assert chat_line_game_time("다리우스 점멸 4:05") is None
    assert chat_line_game_time("") is None


def test_ocr_line_feeds_existing_parser():
    """정리한 OCR 줄이 기존 parse_chat_spell_timer 로 그대로 읽힌다(콜론 뒤 공백 누락 보정)."""
    line = clean_ocr_line("12.34 홍길동 (애쉬):다리우스 점멸 - 245초")
    m = parse_chat_spell_timer(line, ["다리우스", "애쉬"])
    assert (m.champion, m.spell, m.remaining) == ("다리우스", "SummonerFlash", 245.0)


# ─────────────────────────── 읽기 루프 ───────────────────────────
class FakeScreen:
    """grab(region) 대체: 호출마다 다음 프레임 번호를 돌려주고 받은 region 을 기록한다."""

    def __init__(self):
        self.regions = []
        self.n = 0

    def __call__(self, region):
        self.regions.append(region)
        self.n += 1
        return self.n


def test_reader_pipeline_fake_ocr():
    """가짜 grab/ocr → 새 줄만, 위→아래 순서로 on_line 에 간다. poll_once 는 새 줄 목록을 돌려준다."""
    frames = {1: ["00:10 a", "00:11 b"], 2: ["00:10 a", "00:11 b"], 3: ["00:11 b", "00:12 c", "00:13 d"]}
    screen = FakeScreen()
    got = []
    r = ChatReader((0, 640, 580, 400), got.append, grab=screen, ocr=lambda img: frames[img])
    assert r.poll_once() == ["00:10 a", "00:11 b"]
    assert r.poll_once() == []
    assert r.poll_once() == ["00:12 c", "00:13 d"]
    assert got == ["00:10 a", "00:11 b", "00:12 c", "00:13 d"]
    assert screen.regions == [(0, 640, 580, 400)] * 3


def test_reader_disabled_does_not_grab():
    """enabled_fn 이 False(롤이 맨 앞이 아님)면 캡처도 하지 않는다. 판정 함수 예외도 '꺼짐'."""
    screen = FakeScreen()
    on = {"v": False}
    r = ChatReader((0, 0, 10, 10), lambda s: None, grab=screen, ocr=lambda img: ["00:01 x"],
                   enabled_fn=lambda: on["v"])
    assert r.poll_once() == [] and screen.regions == []
    on["v"] = True
    assert r.poll_once() == ["00:01 x"]

    def boom():
        raise RuntimeError("no state")
    r2 = ChatReader((0, 0, 10, 10), lambda s: None, grab=screen, ocr=lambda img: ["00:02 y"], enabled_fn=boom)
    assert r2.poll_once() == []


def test_reader_survives_errors():
    """캡처·OCR·on_line 예외는 삼키고 다음 줄·다음 프레임을 계속 처리한다."""
    calls = {"n": 0}

    def flaky_grab(region):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("캡처 결과가 검은 화면")
        return calls["n"]

    def ocr(img):
        if img == 2:
            raise RuntimeError("vision failed")
        return ["00:01 bad", "00:02 good"]

    got = []

    def on_line(s):
        if "bad" in s:
            raise ValueError("handler bug")
        got.append(s)

    r = ChatReader((0, 0, 10, 10), on_line, grab=flaky_grab, ocr=ocr)
    assert r.poll_once() == []          # grab 예외
    assert r.poll_once() == []          # ocr 예외
    assert r.poll_once() == ["00:01 bad", "00:02 good"]
    assert got == ["00:02 good"]
    assert r.errors == 3 and r.last_error


def test_reader_none_frame_is_skipped():
    """캡처가 None 을 주면 OCR 을 부르지 않는다."""
    seen = []
    r = ChatReader((0, 0, 10, 10), seen.append, grab=lambda region: None,
                   ocr=lambda img: pytest.fail("ocr called on None frame"))
    assert r.poll_once() == [] and seen == []


def test_reader_thread_start_stop():
    """start() 는 데몬 스레드로 interval 마다 poll, stop() 은 스레드를 끝낸다."""
    got = []
    done = threading.Event()

    def on_line(s):
        got.append(s)
        done.set()

    r = ChatReader((0, 0, 10, 10), on_line, grab=lambda region: 1, ocr=lambda img: ["00:05 hi"], interval=0.01)
    assert r.start() is r
    assert done.wait(2.0)
    r.stop()
    assert r._thread is not None and not r._thread.is_alive()
    assert got == ["00:05 hi"]


def test_reader_end_to_end_with_tracker():
    """OCR 줄 → 기존 apply_chat_message(now=줄 타임스탬프)로 적 주문 남은 초가 확정된다."""
    st = parse_allgamedata(json.loads((FIX / "allgamedata_early_0330.json").read_text(encoding="utf-8")))
    tr = SummonerSpellTracker()
    tr.update_state(st)
    th = st.by_position("enemy", "UTILITY").riot_id
    results = []

    def on_line(line):
        results.append(tr.apply_chat_message(line, st, now=chat_line_game_time(line)))

    r = ChatReader((0, 0, 10, 10), on_line, grab=lambda region: 1,
                   ocr=lambda img: ["03:20 나원딜 (카이사):쓰레쉬 점멸 - 154초", "03:21 gg"])
    r.poll_once()
    r.poll_once()                                          # 같은 화면 → 다시 적용하지 않음
    assert len(results) == 2 and results[1] is None
    assert results[0] is not None and results[0].player == th
    s = tr.status(th, "SummonerFlash", 200.0)
    assert s.remaining == pytest.approx(154.0)


# ─────────────────────────── 알림 문장 ───────────────────────────
def test_announcement():
    """'다리우스 노플이라고 합니다' — 받침 있으면 '이라고', 없으면 '라고'."""
    assert chat_announcement("다리우스", "SummonerFlash") == "다리우스 노플이라고 합니다"
    assert chat_announcement("케이틀린", "SummonerTeleport") == "케이틀린 노텔이라고 합니다"
    assert chat_announcement("애쉬", "SummonerDot") == "애쉬 노점화라고 합니다"
    assert chat_announcement("럭스", "SummonerBarrier") == "럭스 노베리어라고 합니다"
    assert chat_announcement("징크스", "SummonerExhaust") == "징크스 노탈진이라고 합니다"
    assert chat_announcement("징크스", "Flash") == "징크스 노플이라고 합니다"          # 별칭도 받는다


# ─────────────────────────── 가용성·실제 Vision ───────────────────────────
def test_available_off_darwin(monkeypatch):
    """macOS 가 아니면 (False, 사유) — import 에러 없이 기능만 끈다."""
    monkeypatch.setattr(sys, "platform", "linux")
    ok, why = chat_ocr.available()
    assert ok is False and "macOS" in why


def _vision_ok() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import AppKit  # noqa: F401
        import Vision  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _render_text_bgr(text: str, font_px: int = 14, width: int = 420, height: int = 30) -> np.ndarray:
    """AppKit 으로 어두운 배경 위 흰 글자 한 줄을 그려 BGR 배열로(채팅창 흉내). 파일로 저장하지 않는다."""
    import AppKit
    from Foundation import NSMakePoint, NSMakeRect

    rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
        None, width, height, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0)
    ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    AppKit.NSGraphicsContext.saveGraphicsState()
    try:
        AppKit.NSGraphicsContext.setCurrentContext_(ctx)
        AppKit.NSColor.colorWithDeviceRed_green_blue_alpha_(0.08, 0.09, 0.12, 1.0).set()
        AppKit.NSRectFill(NSMakeRect(0, 0, width, height))
        attrs = {AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_(font_px),
                 AppKit.NSForegroundColorAttributeName: AppKit.NSColor.whiteColor()}
        AppKit.NSAttributedString.alloc().initWithString_attributes_(text, attrs).drawAtPoint_(NSMakePoint(6, 6))
        ctx.flushGraphics()
    finally:
        AppKit.NSGraphicsContext.restoreGraphicsState()
    bpr = rep.bytesPerRow()
    rgba = np.frombuffer(rep.bitmapData(), np.uint8, count=bpr * height).reshape(height, bpr)[:, :width * 4]
    rgba = rgba.reshape(height, width, 4)
    return np.ascontiguousarray(rgba[:, :, 2::-1])        # RGBA → BGR


@pytest.mark.skipif(not _vision_ok(), reason="macOS Vision(pyobjc-framework-Vision) 전용")
def test_vision_ocr_renders_korean():
    """AppKit 으로 그린 '12:34 다리우스 점멸' 을 Vision 이 읽는다(숫자·'다리우스' 포함)."""
    ok, why = chat_ocr.vision_support()
    assert ok, why
    img = _render_text_bgr("12:34 다리우스 점멸")
    lines = chat_ocr.vision_ocr_lines(img)
    text = " ".join(lines)
    assert "다리우스" in text, lines
    assert "12" in text and "34" in text, lines

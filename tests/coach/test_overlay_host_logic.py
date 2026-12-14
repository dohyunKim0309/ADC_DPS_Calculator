"""오버레이 호스트의 순수 로직(coach.overlay.host) — 창을 띄우지 않는다.

창·WKWebView 동작은 단위 테스트가 불가하다 → `python -m coach.overlay.preview` 로 수동 확인.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

from coach.overlay import host
from coach.overlay.host import (DEFAULT_SPELLS_METRICS, HEADER_H, PANEL_SPECS, OverlayHost,
                                cocoa_rect_to_tl, count_rows, in_header, normalize_message,
                                parse_spells_metrics, read_root_allowed, resize_keep_top, screens_from_cocoa,
                                should_show, spells_panel_height, target_size, tl_rect_to_cocoa)
from coach.overlay.icons import IconCache
from coach.overlay.layout import PanelLayout


def test_should_show_live_replay():
    # 리플레이: 롤이 없으므로 항상
    assert should_show("replay", False, "") is True
    assert should_show("replay", True, "Finder") is True
    # 라이브: 게임 진행 중 + 롤이 맨 앞(실측 이름 "League Of Legends")
    assert should_show("live", True, "League Of Legends") is True
    assert should_show("live", True, "league of legends") is True
    assert should_show("live", True, "Terminal") is False
    assert should_show("live", False, "League Of Legends") is False   # 로비·로딩·API 오류
    assert should_show("live", True, None) is False                   # 맨 앞 앱을 모름


def test_coordinate_roundtrip():
    """좌상단 원점(layout 규약) ↔ Cocoa 좌하단 원점. 주 화면 높이 1080."""
    assert tl_rect_to_cocoa((36, 16, 290, 256), primary_h=1080) == (36, 808, 290, 256)
    assert cocoa_rect_to_tl((36, 808, 290, 256), primary_h=1080) == (36, 16, 290, 256)
    # 주 화면 위쪽에 놓인 보조 화면(음수 y)도 같은 식
    assert cocoa_rect_to_tl(tl_rect_to_cocoa((100, -500, 140, 26), 1080), 1080) == (100, -500, 140, 26)


def test_screens_from_cocoa():
    main = (0, 0, 1920, 1080)
    laptop_right_top_aligned = (1920, 98, 1512, 982)      # Cocoa: 위쪽 가장자리를 맞춤
    laptop_below = (0, -982, 1512, 982)                   # 주 화면 아래
    assert screens_from_cocoa([main, laptop_right_top_aligned, laptop_below]) == [
        (0, 0, 1920, 1080), (1920, 0, 1512, 982), (0, 1080, 1512, 982)]
    assert screens_from_cocoa([]) == []


def test_in_header():
    rect = (36, 16, 290, 256)                             # 좌상단 원점
    assert in_header((40, 20), rect) is True
    assert in_header((36 + 289, 16 + HEADER_H - 1), rect) is True
    assert in_header((40, 16 + HEADER_H + 1), rect) is False      # 본문 → 클릭 통과
    assert in_header((30, 20), rect) is False                       # 패널 밖
    assert in_header((40, 10), rect) is False


def test_resize_keep_top():
    """Cocoa 는 좌하단 원점이라 높이만 바꾸면 위쪽이 움직인다 → 위쪽 가장자리를 고정."""
    frame = (36, 808, 290, 256)                           # 위쪽 = 1064
    assert resize_keep_top(frame, 290, HEADER_H) == (36, 1064 - HEADER_H, 290, HEADER_H)
    assert resize_keep_top(frame, 140, 300) == (36, 764, 140, 300)


def test_target_size():
    assert target_size((290, 300), minimized=True, current=(290, 256)) == (290, HEADER_H)
    assert target_size((290, 300), minimized=False, current=(290, 256)) == (290, 300)
    assert target_size((0, 0), minimized=False, current=(140, 272)) == (140, 272)   # 측정 실패 → 유지
    assert target_size(None, minimized=False, current=(140, 272)) == (140, 272)
    assert target_size((140, 10), minimized=False, current=(140, 272)) == (140, HEADER_H)  # 머리줄보다 작게 X


def test_spells_panel_height_follows_rows():
    """주문 패널 높이 = 머리줄 + 행 + 바닥줄(스펙 §6.2: 빈 영역이 게임 클릭을 막지 않게).
    기본 지표는 웹 overlay.css 값(머리줄 1+25, 행 패딩 7/8, 행 38, 간격 6, 바닥줄 16+1) — 5행 = 페이지 meta 272."""
    m = DEFAULT_SPELLS_METRICS
    assert spells_panel_height(5, m) == 272 == PANEL_SPECS["spells"]["size"][1]
    assert spells_panel_height(1, m) == 26 + 7 + 38 + 8 + 17 == 96
    assert spells_panel_height(3, m) == 26 + 7 + 3 * 38 + 2 * 6 + 8 + 17
    assert spells_panel_height(0, m) == 26 + 7 + m["empty"] + 8 + 17           # "적 정보 없음" 한 줄
    hs = [spells_panel_height(n, m) for n in range(6)]
    assert hs[1:] == sorted(hs[1:]) and all(b - a == 44 for a, b in zip(hs[1:], hs[2:]))
    assert spells_panel_height(2) == spells_panel_height(2, m)                 # 기본값
    # 페이지에서 잰 지표를 쓰면 그 값으로(소수는 올림)
    measured = dict(m, row=40.4, gap=5.0)
    assert spells_panel_height(2, measured) == 144          # 26 + 7 + (2·40.4 + 5) + 8 + 17 = 143.8 → 올림
    assert spells_panel_height(-3, m) == spells_panel_height(0, m)


def test_parse_spells_metrics():
    good = {"top": 26, "pad_top": 7, "pad_bottom": 8, "row": 38, "gap": 6, "bottom": 17, "empty": 41}
    assert parse_spells_metrics(good) == {k: float(v) for k, v in good.items()}
    # 접힌 상태에서 재면 행이 0 → 버리고 기본값을 쓰게 None
    assert parse_spells_metrics(dict(good, row=0)) is None
    assert parse_spells_metrics(dict(good, top=float("nan"))) is None
    assert parse_spells_metrics(dict(good, gap=-1)) is None
    assert parse_spells_metrics({"top": 26}) is None
    assert parse_spells_metrics(None) is None
    assert parse_spells_metrics("junk") is None


def test_count_rows():
    assert count_rows({"enemies": [{"id": "a"}, {"id": "b"}]}) == 2
    assert count_rows({"enemies": []}) == 0
    assert count_rows({"enemies": None}) == 0
    assert count_rows({}) == 0
    assert count_rows(None) == 0


def test_normalize_message():
    assert normalize_message({"type": "minimize", "panel": "spells", "value": True}, "coach") == \
        {"type": "minimize", "panel": "spells", "value": True}
    # panel 이 없거나 이상하면 보낸 창 이름
    assert normalize_message({"type": "minimize", "value": 1}, "coach") == \
        {"type": "minimize", "panel": "coach", "value": True}
    assert normalize_message({"type": "minimize", "panel": "x", "value": False}, "spells")["panel"] == "spells"
    assert normalize_message({"type": "spell_click", "player": "P#1", "spell": "SummonerFlash"}, "spells") == \
        {"type": "spell_click", "player": "P#1", "spell": "SummonerFlash", "panel": "spells"}
    assert normalize_message("junk", "spells") is None
    assert normalize_message({"no_type": 1}, "spells") is None


def test_host_before_start_is_inert(tmp_path):
    """시작 전 push/set_visible/close 는 예외 없이 상태만 기억한다(앱 통합이 순서를 덜 신경 쓰게)."""
    got = []
    h = OverlayHost(got.append, PanelLayout.load(path=tmp_path / "o.json", screens=None),
                    IconCache("16.24.1", root=tmp_path, fetch=lambda u: None))
    h.push({"v": 1, "enemies": []})
    h.set_visible(False)
    h.call_every(0.5, lambda: None)
    h.close()
    h.close()
    assert got == []


def _web(tmp_path):
    web = tmp_path / "repo" / "web"
    web.mkdir(parents=True)
    (web / "coach.html").write_text("<html></html>", encoding="utf-8")
    (web / "spells.html").write_text("<html></html>", encoding="utf-8")
    (web / "overlay.js").write_text("//", encoding="utf-8")
    return web


def _host(web, icon_root):
    return OverlayHost(lambda m: None, PanelLayout.load(path=icon_root.parent / "o.json", screens=None),
                       IconCache("16.24.1", root=icon_root, fetch=lambda u: None), web_dir=web)


def test_stage_web_normal(tmp_path, monkeypatch):
    """정상: 웹 파일을 <아이콘 루트의 부모>/overlay-web 로 복사, 읽기 허용은 그 부모 하나(홈 아님)."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    web = _web(tmp_path)
    lc = tmp_path / "home" / ".lolcoach"
    page_dir, root = _host(web, lc / "icons")._stage_web()
    assert root == lc and page_dir == lc / "overlay-web"
    assert (page_dir / "spells.html").is_file() and (lc / "icons" / "16.24.1").is_dir()


def test_stage_web_copy_failure_falls_back_to_web_dir(tmp_path, monkeypatch, caplog):
    """복사가 실패하면 공통 조상(홈)으로 넓히지 않고 웹 폴더만 허용 — 아이콘은 막히고 웹이 이름 글자로 그린다."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    web = _web(tmp_path)

    def boom(*a, **k):
        raise OSError("디스크 가득")
    monkeypatch.setattr(host.shutil, "copytree", boom)
    with caplog.at_level("WARNING", logger="coach.overlay"):
        page_dir, root = _host(web, tmp_path / "home" / ".lolcoach" / "icons")._stage_web()
    assert (page_dir, root) == (web, web)
    assert any(r.levelname == "WARNING" and "복사" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("icon_rel", [
    "icons",                 # 부모 = 홈
    "../icons",              # 부모 = 홈의 조상
    ".pi/icons",             # 부모 = ~/.pi
    ".pi/agent/icons",       # 부모가 ~/.pi 안
])
def test_stage_web_refuses_home_and_pi(tmp_path, monkeypatch, caplog, icon_rel):
    """읽기 루트가 홈이거나 그 조상이거나 ~/.pi 와 겹치면 거부(키 파일 ~/.pi/agent/auth.json 보호)."""
    home = tmp_path / "home"
    (home / ".pi" / "agent").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    web = _web(tmp_path)
    icon_root = (home / icon_rel).resolve()
    with caplog.at_level("WARNING", logger="coach.overlay"):
        page_dir, root = _host(web, icon_root)._stage_web()
    assert (page_dir, root) == (web, web)
    assert not (icon_root.parent / "overlay-web").exists()          # 복사도 안 한다
    assert any(r.levelname == "WARNING" for r in caplog.records)


def test_read_root_allowed(tmp_path):
    home = tmp_path / "home"
    (home / ".pi").mkdir(parents=True)
    assert read_root_allowed(home / ".lolcoach", home=home) is True
    assert read_root_allowed(tmp_path / "elsewhere", home=home) is True
    assert read_root_allowed(home, home=home) is False
    assert read_root_allowed(tmp_path, home=home) is False
    assert read_root_allowed(Path("/"), home=home) is False
    assert read_root_allowed(home / ".pi", home=home) is False
    assert read_root_allowed(home / ".pi" / "agent", home=home) is False


def test_host_import_without_pyobjc(monkeypatch):
    """PyObjC 가 없어도 import 되고, available() 이 (False, 사유)."""
    for name in ("AppKit", "WebKit", "Quartz", "Foundation", "objc"):
        monkeypatch.setitem(sys.modules, name, None)          # import 시 ImportError
    mod = importlib.reload(host)
    try:
        ok, why = mod.OverlayHost.available()
        assert ok is False and why
    finally:
        monkeypatch.undo()
        importlib.reload(host)


def test_available_non_darwin(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    ok, why = OverlayHost.available()
    assert ok is False
    assert "macOS" in why


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 전용")
def test_available_on_this_mac_reports_reason_or_ok():
    ok, why = OverlayHost.available()
    assert isinstance(ok, bool) and isinstance(why, str)

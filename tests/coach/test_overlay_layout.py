"""오버레이 패널 위치·접힘 저장(coach.overlay.layout) — 순수 로직, GUI 없음.

좌표는 전역 '좌상단 원점' 포인트(y 아래로 증가, 주 화면 좌상단 = (0,0)) 규약이다.
"""
from __future__ import annotations

import json

import pytest

from coach.overlay.layout import (DEFAULT_COACH_HEIGHT, DEFAULT_GAP, DEFAULT_MARGIN_TOP,
                                  DEFAULT_MARGIN_X, PanelLayout)

MAIN = (0, 0, 1920, 1080)            # 외장 LG 1080p(주 화면)
LAPTOP = (1920, 0, 1512, 982)        # 오른쪽에 붙은 맥북 화면

COACH_DEFAULT = {"x": DEFAULT_MARGIN_X, "y": DEFAULT_MARGIN_TOP, "minimized": False}
SPELLS_DEFAULT = {"x": DEFAULT_MARGIN_X,
                  "y": DEFAULT_MARGIN_TOP + DEFAULT_COACH_HEIGHT + DEFAULT_GAP, "minimized": False}


def test_layout_defaults(tmp_path):
    lay = PanelLayout.load(path=tmp_path / "overlay.json", screens=[MAIN, LAPTOP])
    assert lay.get("coach") == {"x": 36, "y": 16, "minimized": False}
    assert lay.get("spells") == SPELLS_DEFAULT
    assert SPELLS_DEFAULT["y"] == 16 + DEFAULT_COACH_HEIGHT + 10   # 코치 아래 10px


def test_layout_roundtrip(tmp_path):
    path = tmp_path / "sub" / "overlay.json"          # 없는 폴더도 만든다
    lay = PanelLayout.load(path=path, screens=[MAIN, LAPTOP])
    lay.set("coach", x=2100.4, y=300)                  # 맥북 화면 위
    lay.set("spells", minimized=True)
    assert lay.save() is True

    again = PanelLayout.load(path=path, screens=[MAIN, LAPTOP])
    assert again.get("coach") == {"x": 2100, "y": 300, "minimized": False}
    assert again.get("spells") == {**SPELLS_DEFAULT, "minimized": True}
    # get 은 사본을 준다
    again.get("coach")["x"] = 0
    assert again.get("coach")["x"] == 2100
    # 파일 모양
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["panels"]["coach"] == {"x": 2100, "y": 300, "minimized": False}


def test_layout_offscreen_resets(tmp_path):
    path = tmp_path / "overlay.json"
    lay = PanelLayout.load(path=path, screens=[MAIN, LAPTOP])
    lay.set("coach", x=2100, y=300, minimized=True)    # 맥북 화면에 둠
    lay.set("spells", x=500, y=500)                    # 외장 화면에 둠
    lay.save()

    # 맥북 화면이 빠짐 → 코치만 기본 위치로(접힘 상태는 사용자 선택이라 유지)
    again = PanelLayout.load(path=path, screens=[MAIN])
    assert again.get("coach") == {**COACH_DEFAULT, "minimized": True}
    assert again.get("spells") == {"x": 500, "y": 500, "minimized": False}

    # 실행 중 화면 구성이 바뀌어도 같은 규칙(fit)
    live = PanelLayout.load(path=path, screens=[MAIN, LAPTOP])
    assert live.get("coach")["x"] == 2100
    assert live.fit([MAIN]) == ["coach"]
    assert live.get("coach")["x"] == DEFAULT_MARGIN_X


def test_layout_edge_positions(tmp_path):
    """머리줄의 잡는 점이 화면 안이면 일부가 밖이어도 그대로, 아니면 기본값."""
    lay = PanelLayout.load(path=tmp_path / "o.json", screens=[MAIN])
    lay.set("coach", x=1920 - 25, y=1080 - 20)         # 오른쪽 아래 구석, 잡는 점은 화면 안
    assert lay.fit([MAIN]) == []
    lay.set("coach", x=1920 - 5, y=100)                # 잡는 점이 화면 밖
    lay.set("spells", x=100, y=-40)                    # 위로 벗어남
    assert sorted(lay.fit([MAIN])) == ["coach", "spells"]
    assert lay.get("coach") == COACH_DEFAULT
    assert lay.get("spells") == SPELLS_DEFAULT


def test_layout_no_screens_keeps_saved(tmp_path):
    """화면 정보를 모르면(헤드리스·조회 실패) 저장값을 건드리지 않는다."""
    path = tmp_path / "o.json"
    lay = PanelLayout.load(path=path, screens=[MAIN, LAPTOP])
    lay.set("coach", x=2100, y=300)
    lay.save()
    assert PanelLayout.load(path=path, screens=None).get("coach")["x"] == 2100
    assert PanelLayout.load(path=path, screens=[]).get("coach")["x"] == 2100


def test_layout_corrupt_file(tmp_path):
    path = tmp_path / "o.json"
    path.write_text("{not json", encoding="utf-8")
    lay = PanelLayout.load(path=path, screens=[MAIN])
    assert lay.get("coach") == COACH_DEFAULT
    # 타입이 틀린 항목만 기본값, 나머지는 살린다
    path.write_text(json.dumps({"panels": {"coach": {"x": "a", "y": 5, "minimized": 1},
                                           "spells": {"x": 400, "y": 400, "minimized": True}}}),
                    encoding="utf-8")
    lay = PanelLayout.load(path=path, screens=[MAIN])
    assert lay.get("coach") == COACH_DEFAULT
    assert lay.get("spells") == {"x": 400, "y": 400, "minimized": True}
    # 저장하면 다시 정상 파일
    assert lay.save() is True
    assert json.loads(path.read_text(encoding="utf-8"))["panels"]["coach"]["x"] == DEFAULT_MARGIN_X


def test_layout_rejects_unknown(tmp_path):
    lay = PanelLayout.load(path=tmp_path / "o.json", screens=[MAIN])
    with pytest.raises(KeyError):
        lay.set("minimap", x=1)
    with pytest.raises(KeyError):
        lay.get("minimap")
    with pytest.raises(TypeError):
        lay.set("coach", width=10)


def test_layout_save_failure_is_reported_not_raised(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    lay = PanelLayout.load(path=blocker / "overlay.json", screens=[MAIN])   # 부모가 파일이라 저장 불가
    assert lay.save() is False

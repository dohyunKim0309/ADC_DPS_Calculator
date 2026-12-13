"""coach.data.fetch 순수 함수 테스트(네트워크 없음)."""

import json

import pytest

from coach.data import fetch


def test_parse_stats_block():
    """설명문 <stats> 파싱: %/고정 구분, 모르는 라벨 보고."""
    desc = ("<mainText><stats><attention>35</attention> Attack Damage<br>"
            "<attention>35%</attention> Armor Penetration<br><attention>12</attention> Magic Penetration"
            "<br><attention>8%</attention> Magic Penetration<br><attention>4%</attention> Move Speed"
            "<br><attention>45</attention> Move Speed<br><attention>3</attention> Weird Stat</stats></mainText>")
    stats, unknown = fetch.parse_stats_block(desc)
    assert stats == {"ad": 35, "armor_pen_percent": 0.35, "magic_pen_flat": 12,
                     "magic_pen_percent": 0.08, "ms_percent": 0.04, "ms": 45}
    assert unknown == ["3 Weird Stat"]


def test_cdragon_patch():
    """DDragon 버전 → CDragon 패치 경로."""
    assert fetch.cdragon_patch("16.24.1") == "16.24"


def test_data_dir_env(monkeypatch, tmp_path):
    """LOLCOACH_DATA_DIR 로 캐시 위치 변경."""
    monkeypatch.setenv("LOLCOACH_DATA_DIR", str(tmp_path))
    assert fetch.raw_dir("1.2.3") == tmp_path / "1.2.3"


def test_snapshot_committed_and_small():
    """커밋 스냅샷: latest 포인터가 존재하는 파일을 가리키고 1.5MB 미만."""
    ptr = json.loads((fetch.SNAPSHOT_DIR / "latest.json").read_text())
    path = fetch.SNAPSHOT_DIR / f"{ptr['version']}.json"
    assert path.exists()
    assert path.stat().st_size < 1.5 * 1024 * 1024
    snap = json.loads(path.read_text(encoding="utf-8"))
    assert snap["format"] == fetch.SNAPSHOT_FORMAT
    assert len(snap["champions"]) > 150 and len(snap["items"]) > 200

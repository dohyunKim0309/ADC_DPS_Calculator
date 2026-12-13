"""DDragon 아이콘 캐시(coach.overlay.icons) — 가짜 fetch 로 네트워크 없이."""
from __future__ import annotations

import threading

from coach.overlay.icons import DDRAGON_IMG, IconCache

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
VER = "16.24.1"

# 공유 계약 예시(Task 1 픽스처와 같은 모양)
STATE = {
    "v": 1, "mode": "live", "game_time": 872.5, "icon_base": "",
    "buy": {"target": {"id": 6672, "name": "크라켄 학살자"},
            "now": [{"id": 1043}, {"id": 1042}], "cost": 950, "gold": 1240,
            "affordable": True, "to_complete": 1760, "mdpg": 78.2},
    "timers": [{"key": "cannon", "label": "대포 웨이브", "seconds": 42.0}],
    "alert": None,
    "enemies": [{"id": "Player1#TEST", "champion": "Caitlyn", "name": "케이틀린", "position": "원딜",
                 "spells": [{"key": "SummonerFlash", "phase": "cooldown", "remaining": 128.0, "total": 254.2},
                            {"key": "SummonerHeal", "phase": "ready", "remaining": 0.0, "total": 0.0}]}],
}


def url(kind, key):
    return DDRAGON_IMG.format(ver=VER, kind=kind, key=key)


def test_icons_cache_and_offline(tmp_path):
    calls = []

    def ok(u):
        calls.append(u)
        return PNG

    ic = IconCache(VER, root=tmp_path, fetch=ok)
    p = ic.ensure("champion", "Caitlyn")
    assert p == tmp_path / VER / "champion" / "Caitlyn.png"
    assert p.read_bytes() == PNG
    assert calls == ["https://ddragon.leagueoflegends.com/cdn/16.24.1/img/champion/Caitlyn.png"]
    # 다시 부르면 받지 않는다
    assert ic.ensure("champion", "Caitlyn") == p
    assert len(calls) == 1

    # 실패(None) → None, 파일 없음
    ic_none = IconCache(VER, root=tmp_path, fetch=lambda u: None)
    assert ic_none.ensure("spell", "SummonerFlash") is None
    assert not (tmp_path / VER / "spell" / "SummonerFlash.png").exists()

    # 예외(오프라인) → None, 예외 없음
    def boom(u):
        raise OSError("offline")

    offline = IconCache(VER, root=tmp_path, fetch=boom)
    assert offline.ensure("item", 6672) is None
    # 이미 받아 둔 것은 오프라인이어도 경로를 준다
    assert offline.ensure("champion", "Caitlyn") == p


def test_icons_failure_backoff(tmp_path):
    """실패한 키는 retry_after 동안 다시 받지 않는다(0.5초 갱신마다 두드리지 않게)."""
    calls = []
    now = [100.0]

    def bad(u):
        calls.append(u)
        return None

    ic = IconCache(VER, root=tmp_path, fetch=bad, retry_after=60.0, clock=lambda: now[0])
    assert ic.ensure("item", "6672") is None
    assert ic.ensure("item", 6672) is None
    assert len(calls) == 1
    now[0] += 61.0
    assert ic.ensure("item", 6672) is None
    assert len(calls) == 2


def test_icons_rejects_non_png_and_bad_keys(tmp_path):
    calls = []

    def html(u):
        calls.append(u)
        return b"<html>404</html>"

    ic = IconCache(VER, root=tmp_path, fetch=html)
    assert ic.ensure("champion", "Ahri") is None                 # PNG 가 아니면 버린다
    assert not (tmp_path / VER / "champion" / "Ahri.png").exists()
    n = len(calls)
    for kind, key in [("champion", "../../etc/passwd"), ("champion", ""), ("champion", None),
                      ("weird", "Ahri"), ("spell", "a/b"), ("item", ".hidden")]:
        assert ic.ensure(kind, key) is None
    assert len(calls) == n                                        # 이상한 키는 받으러 가지도 않는다


def test_icons_base_url(tmp_path):
    ic = IconCache(VER, root=tmp_path, fetch=lambda u: None)
    base = ic.base_url()
    assert base == (tmp_path / VER).as_uri() + "/"
    assert base.startswith("file:///") and base.endswith("/16.24.1/")
    assert ic.dir == tmp_path / VER


def test_icons_ensure_for_state(tmp_path):
    calls = []

    def ok(u):
        calls.append(u)
        return PNG

    ic = IconCache(VER, root=tmp_path, fetch=ok)
    ic.ensure_for_state(STATE)
    assert set(calls) == {url("champion", "Caitlyn"), url("spell", "SummonerFlash"),
                          url("spell", "SummonerHeal"), url("item", "6672"),
                          url("item", "1043"), url("item", "1042")}
    assert (tmp_path / VER / "item" / "1043.png").exists()
    ic.ensure_for_state(STATE)                                    # 두 번째는 전부 캐시
    assert len(calls) == 6

    # 게임 없음·이상한 모양 → 예외 없이 아무것도 안 받음
    ic.ensure_for_state({"v": 1, "enemies": [], "timers": [], "buy": None, "alert": None})
    ic.ensure_for_state({"enemies": [{"champion": None, "spells": None}, "junk", {}],
                         "buy": {"target": None, "now": [None, {"id": None}]}})
    ic.ensure_for_state({})
    assert len(calls) == 6


def test_icons_ensure_for_state_from_threads(tmp_path):
    """백그라운드 스레드 여럿이 같은 상태를 넣어도 키마다 한 번만 받는다."""
    calls = []
    lock = threading.Lock()

    def ok(u):
        with lock:
            calls.append(u)
        return PNG

    ic = IconCache(VER, root=tmp_path, fetch=ok)
    ts = [threading.Thread(target=ic.ensure_for_state, args=(STATE,)) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 6
    assert sorted(IconCache.keys_for_state(STATE)) == sorted(
        [("champion", "Caitlyn"), ("spell", "SummonerFlash"), ("spell", "SummonerHeal"),
         ("item", "6672"), ("item", "1043"), ("item", "1042")])

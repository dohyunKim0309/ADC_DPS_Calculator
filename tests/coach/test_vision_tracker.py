"""coach.vision 추적기(규칙 변수·알림)와 비동기 워커 테스트 (오프라인)."""

import queue
from types import SimpleNamespace

import pytest

from coach.vision.tracker import MinimapTracker, flash_shape_factor, to_alert


def _player(key, team, is_ally, is_me=False, position="", spells=("SummonerFlash", "SummonerHeal")):
    return SimpleNamespace(champion=key, champion_key=key, team=team, is_ally=is_ally, is_me=is_me,
                           position=position, summoner_spells=spells)


def _state(t=600.0):
    players = [
        _player("Jinx", "ORDER", True, True, "BOTTOM"),
        _player("Thresh", "ORDER", True, False, "UTILITY"),
        _player("Ahri", "ORDER", True, False, "MIDDLE"),
        _player("LeeSin", "ORDER", True, False, "JUNGLE"),
        _player("Darius", "ORDER", True, False, "TOP"),
        _player("KaiSa", "CHAOS", False, False, "BOTTOM"),
        _player("Lulu", "CHAOS", False, False, "UTILITY"),
        # position 비어 있음 → 강타로 정글 판정
        _player("Viego", "CHAOS", False, False, "", ("SummonerSmite", "SummonerFlash")),
        _player("Syndra", "CHAOS", False, False, "MIDDLE"),
        _player("Aatrox", "CHAOS", False, False, "TOP"),
    ]
    return SimpleNamespace(game_time=t, players=tuple(players))


def _det(champ, team, x, y, conf=0.9):
    return {"champion": champ, "team": team, "x_map": x, "y_map": y, "confidence": conf}


@pytest.fixture
def tracker():
    tr = MinimapTracker()
    tr.set_roster_from_state(_state())
    return tr


def test_variables_none_without_frames(tracker):
    v = tracker.variables(100.0)
    assert v and all(val is None for val in v.values())


def test_rule_variables(tracker):
    tracker.update([_det("Viego", "enemy", 3800, 7900), _det("KaiSa", "enemy", 12500, 2500),
                    _det("Lulu", "enemy", 12000, 2000), _det("LeeSin", "ally", 11000, 7000),
                    _det("Jinx", "self", 11800, 1800)], t=600.0)
    v = tracker.variables(601.0)
    assert v["enemy_jungle_last_seen_zone"] == "ally_jungle_top"
    assert v["enemy_jungle_last_seen_zone_ko"] == "아군 윗정글"
    assert v["enemy_jungle_seen_ago"] == pytest.approx(1.0)
    assert v["ally_jungle_zone"] == "enemy_jungle_bot"
    assert v["my_zone"] == "bot_lane_center"
    assert v["enemies_visible_count"] == 3
    assert v["enemies_near_bot"] == 2
    assert v["missing_enemies"] == ["Aatrox", "Syndra"]
    # 시간이 지나면 '실종'에 합류, 봇 근처 카운트는 recent_window 밖이라 0
    v = tracker.variables(605.0)
    assert set(v["missing_enemies"]) == {"Aatrox", "Syndra", "Viego", "KaiSa", "Lulu"}
    assert v["enemies_near_bot"] == 0


def test_low_confidence_detections_ignored(tracker):
    tracker.update([_det("Viego", "enemy", 3800, 7900, conf=0.1)], t=10.0)
    assert tracker.variables()["enemy_jungle_last_seen_zone"] is None


def test_enemy_jungler_on_my_side_alert_once_per_zone(tracker):
    a = tracker.update([_det("Viego", "enemy", 3800, 7900)], t=300.0)
    kinds = [x["kind"] for x in a]
    assert kinds == ["enemy_jungle_my_side"]
    al = a[0]
    assert al["source"] == "vision" and al["created_at"] == 300.0 and "아군 윗정글" in al["text"]
    assert {"key", "text", "priority", "ttl", "interruptible", "dedupe_window"} <= set(al)
    # 같은 구역에 계속 있으면 다시 내지 않는다
    assert tracker.update([_det("Viego", "enemy", 3850, 7950)], t=300.2) == []
    # 적 정글은 내 쪽이 아니면 알림 없음
    assert tracker.update([_det("Viego", "enemy", 11000, 7000)], t=301.0) == []


def test_enemy_jungler_heading_to_bot(tracker):
    alerts = []
    # 적 아랫정글(11000,9000) → 봇 쪽으로 남하
    for i, (x, y) in enumerate([(11200, 9000), (11400, 8000), (11600, 7000), (11800, 6000)]):
        alerts += tracker.update([_det("Viego", "enemy", x, y)], t=400.0 + i)
    bot = [a for a in alerts if a["kind"] == "enemy_jungle_to_bot"]
    assert len(bot) == 1 and bot[0]["eta_s"] > 0
    # 반대 방향(북상)이면 알림 없음
    tr2 = MinimapTracker()
    tr2.set_roster_from_state(_state())
    alerts = []
    for i, (x, y) in enumerate([(11800, 6000), (11600, 7000), (11400, 8000), (11200, 9000)]):
        alerts += tr2.update([_det("Viego", "enemy", x, y)], t=400.0 + i)
    assert not [a for a in alerts if a["kind"] == "enemy_jungle_to_bot"]


def test_possible_flash_suggestion_needs_confirmation(tracker):
    a = tracker.update([_det("KaiSa", "enemy", 10000, 1500)], t=700.0)
    a += tracker.update([_det("KaiSa", "enemy", 10420, 1500)], t=700.2)   # 420 유닛 순간이동
    assert not [x for x in a if x["kind"] == "possible_flash"]           # 아직 확인 전
    a = tracker.update([_det("KaiSa", "enemy", 10440, 1510)], t=700.4)   # 새 위치 유지 → 확인
    fl = [x for x in a if x["kind"] == "possible_flash"]
    assert len(fl) == 1
    f = fl[0]
    assert f["suggestion"] is True and f["champion"] == "KaiSa" and f["created_at"] == pytest.approx(700.2)
    assert 0.3 <= f["confidence"] <= 1.0 and f["jump_distance"] == pytest.approx(420, abs=1)


def test_no_flash_when_frames_too_far_apart_or_jump_not_confirmed(tracker):
    tracker.update([_det("KaiSa", "enemy", 10000, 1500)], t=700.0)
    a = tracker.update([_det("KaiSa", "enemy", 10420, 1500)], t=700.6)   # 0.6s 간격 → 걸어갈 수도
    a += tracker.update([_det("KaiSa", "enemy", 10430, 1500)], t=700.8)
    assert not [x for x in a if x["kind"] == "possible_flash"]
    # 튐 후 원래 자리로 돌아옴(오식별 패턴) → 제안 안 함
    tracker.update([_det("Syndra", "enemy", 7000, 7000)], t=800.0)
    tracker.update([_det("Syndra", "enemy", 7500, 7000)], t=800.2)
    a = tracker.update([_det("Syndra", "enemy", 7010, 7000)], t=800.4)
    assert not [x for x in a if x["kind"] == "possible_flash"]


def test_flash_shape_factor():
    assert flash_shape_factor(300) == 0
    assert flash_shape_factor(400) == 1
    assert 0.4 <= flash_shape_factor(750) < 1
    assert flash_shape_factor(2000) == pytest.approx(0.2)


def test_snapshot_shape(tracker):
    tracker.update([_det("KaiSa", "enemy", 12500, 2500)], t=50.0)
    snap = tracker.snapshot(52.0)
    assert snap["champions"]["KaiSa"]["seen_ago"] == pytest.approx(2.0)
    assert snap["champions"]["Ahri"] is None
    assert snap["variables"]["enemies_visible_count"] == 1


def test_to_alert_builds_live_alert():
    pytest.importorskip("coach.live.state")
    tr = MinimapTracker()
    tr.set_roster_from_state(_state())
    d = tr.update([_det("Viego", "enemy", 3800, 7900)], t=1.0)[0]
    al = to_alert(d)
    assert al.source == "vision" and al.created_at == 1.0 and al.key == d["key"]


def test_worker_runs_on_image_source():
    """비동기 워커: ImageFileSource 프레임 → 검출 → 큐에 스냅샷/알림."""
    from coach.vision.assets import AssetStore
    from coach.vision.bench import FIXTURE_DIR
    from coach.vision.capture import ImageFileSource
    from coach.vision.minimap import MinimapDetector
    from coach.vision.synth import MinimapSynth
    from coach.vision.worker import VisionWorker

    store = AssetStore(offline=True, extra_dirs=[FIXTURE_DIR], cache_dir=FIXTURE_DIR / "_none")
    keys = [p.champion_key for p in _state().players]
    icons = {k: store.champion_icon(k) for k in keys}
    synth = MinimapSynth(store.minimap_background(), icons, seed=2)
    img, _ = synth.generate(300, keys[1:5], keys[5:], "Jinx",
                            positions={"Viego": (3800, 7900), "Jinx": (12000, 2000)}, clutter=False)
    q = queue.Queue()
    w = VisionWorker(ImageFileSource([img]), MinimapDetector(icons=icons), MinimapTracker(), q)
    assert w.step() is False  # 상태 전엔 아무것도 안 함(선택 기능)
    w.set_state(_state(t=500.0))
    assert w.step() is True
    items = [q.get_nowait() for _ in range(q.qsize())]
    assert any(i["type"] == "snapshot" for i in items)
    assert any(i["type"] == "alert" and i["alert"]["kind"] == "enemy_jungle_my_side" for i in items)
    assert w.latest()["variables"]["enemy_jungle_last_seen_zone"] == "ally_jungle_top"
    assert w.step() is False  # 프레임 소진

"""coach.reco.worker 테스트 — digest 재계산 조건, 인라인/스폰 프로세스 워커."""
import pytest

from coach.reco.types import RecoInput
from coach.reco import worker as W

ENEMIES = (dict(champion="Jhin", role="BOTTOM", hp=1650, armor=55, mr=35),
           dict(champion="Ornn", role="TOP", hp=2600, armor=140, mr=80))


def _inp(**kw):
    base = dict(champion_key="Ashe", level=9, gold=1250, game_time=500, completed=(),
                doran_key="doranblade", boots_key="berserker", keystone="LethalTempo",
                enemies=ENEMIES)
    base.update(kw)
    return RecoInput(**base)


def test_digest_buckets():
    """골드 100 버킷·내 아이템·레벨·적 스탯만 재계산을 일으킨다."""
    d = W.state_digest
    assert d(_inp(gold=1250)) == d(_inp(gold=1299))
    assert d(_inp(gold=1250)) != d(_inp(gold=1300))
    assert d(_inp()) != d(_inp(level=10))
    assert d(_inp()) != d(_inp(completed=("kraken",)))
    assert d(_inp()) != d(_inp(enemies=(dict(ENEMIES[0], armor=80), ENEMIES[1])))
    assert d(_inp(game_time=500)) == d(_inp(game_time=900))   # 시각만 바뀌면 재계산 없음


def test_inline_worker_recompute_only_on_change():
    w = W.InlineRecoWorker({"top_n": 3})
    assert w.submit(_inp(gold=1250))
    assert not w.submit(_inp(gold=1280))          # 같은 버킷
    assert w.computed == 1
    res = w.lookup(_inp(gold=1210))
    assert res is not None and res.recommendations and res.error is None
    assert w.submit(_inp(gold=1450))
    assert w.computed == 2
    assert not w.submit(_inp(gold=1250))          # 캐시된 상태 — 조회만
    assert w.latest().digest == W.state_digest(_inp(gold=1250))


def test_inline_worker_unsupported_champion():
    w = W.InlineRecoWorker()
    w.submit(_inp(champion_key="Caitlyn"))
    res = w.latest()
    assert res.error is None and "[미지원]" in res.recommendations[0].tags


def test_spawn_process_worker_roundtrip():
    """실제 spawn 프로세스(Windows 와 같은 시작 방식)로 계산하고 조회."""
    w = W.RecoWorker({"top_n": 2}).start()
    try:
        inp = _inp()
        assert w.submit(inp)
        res = w.wait(inp, timeout=90)
        assert res is not None, "worker produced no result"
        assert res.error is None and len(res.recommendations) == 2
        assert w.latest() is res
    finally:
        w.stop()

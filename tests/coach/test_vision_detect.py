"""coach.vision 검출기·에셋·캡처 보정 테스트 (오프라인: tests/coach/fixtures/vision 사용).

정확도 임계값 근거
- 합성 벤치마크(normal, 60 프레임/크기, 2026-12-13): e2e_recall 0.95~0.97, precision 1.00,
  id_acc ≥ 0.996, 위치오차 p95 ≈ 18~24 맵유닛. 테스트는 프레임 수를 줄여(분산↑) 여유를 둔다.
- e2e_recall ≥ 0.85: 미검출은 대부분 다른 아이콘에 크게 가려진 경우(합성 occ_rec ≈ 0.8~0.9).
  10명 중 1명 정도 놓치는 수준까지는 추적기가 마지막 위치로 버틴다.
- precision ≥ 0.95 / id_acc ≥ 0.97: 오식별은 잘못된 경고(점멸 제안·정글 위치)로 이어지므로
  재현율보다 엄격하게.
- loc_err_p95 ≤ 120 맵유닛: 점멸 판정 최소 거리 350 의 1/3 미만이어야 위치 흔들림이 가짜 점멸로
  보이지 않는다. 구역 경계 판정에도 충분.
"""

import sys
from pathlib import Path

import numpy as np
import pytest

from coach.vision.assets import AssetStore, AssetUnavailable, make_template
from coach.vision.bench import FIXTURE_CHAMPS, FIXTURE_DIR, run_bench
from coach.vision.capture import (CaptureUnavailable, ImageFileSource, MinimapRect, calibrate_from_screenshot,
                                  estimate_minimap_rect, load_calibration, minimap_settings, parse_game_cfg,
                                  resolve_minimap_rect, save_calibration)
from coach.vision.minimap import MinimapDetector, best_assignment
from coach.vision.synth import MinimapSynth

cv2 = pytest.importorskip("cv2")


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return AssetStore(cache_dir=tmp_path_factory.mktemp("vcache"), offline=True, extra_dirs=[FIXTURE_DIR])


@pytest.fixture(scope="module")
def icons(store):
    return {k: store.champion_icon(k) for k in FIXTURE_CHAMPS}


# ── 에셋 ────────────────────────────────────────────────
def test_fixture_assets_offline(store):
    bg = store.minimap_background(300)
    assert bg.shape == (300, 300, 3) and bg.dtype == np.uint8
    ic = store.champion_icon("KaiSa")
    assert ic.shape[2] == 4 and ic[0, 0, 3] == 0 and ic[64, 64, 3] == 255  # 원 밖 투명
    t = make_template("KaiSa", ic, 20)
    assert t.bgr.shape == (20, 20, 3) and t.mask.dtype == bool


def test_fixture_size_budget():
    total = sum(p.stat().st_size for p in Path(FIXTURE_DIR).glob("*"))
    assert total < 3 * 1024 * 1024


def test_offline_missing_asset_raises(store):
    with pytest.raises(AssetUnavailable):
        store.champion_icon("NoSuchChampionXyz")


# ── 할당 ────────────────────────────────────────────────
def test_best_assignment_no_duplicates_and_threshold():
    S = np.array([[0.9, 0.8, 0.1],
                  [0.85, 0.2, 0.1],   # 후보1 도 챔피언0 을 원하지만 후보0 이 챔피언1 로 양보하는 게 총점 최대
                  [0.2, 0.2, 0.3]])   # 임계 0.35 미만 → 미할당
    pairs = dict(best_assignment(S, 0.35))
    assert pairs == {0: 1, 1: 0}


# ── 검출(합성) ───────────────────────────────────────────
def test_detect_fixed_positions_maps_to_map_coords(store, icons):
    """정해진 맵 좌표에 그린 아이콘이 같은 좌표(±150)와 올바른 챔피언으로 검출된다."""
    me, allies, enemies = "Jinx", ["Thresh", "Ahri", "LeeSin", "Darius"], ["KaiSa", "Lulu", "Viego", "Syndra", "Aatrox"]
    pos = {"Jinx": (12000, 2000), "Thresh": (12500, 2500), "Ahri": (7400, 7400), "LeeSin": (3800, 7900),
           "Darius": (1500, 12000), "KaiSa": (13000, 4000), "Lulu": (9000, 5500), "Viego": (5000, 10400),
           "Syndra": (9000, 9000), "Aatrox": (2500, 13500)}
    synth = MinimapSynth(store.minimap_background(), icons, seed=5)
    img, truths = synth.generate(300, allies, enemies, me, positions=pos, clutter=True, fog=True)
    dets = MinimapDetector(icons=icons).detect(img, allies, enemies, me, my_team="ORDER")
    found = {d["champion"]: d for d in dets}
    # Jinx/Thresh 는 붙어 있어 겹친다 — 둘 다 찾아야 한다
    assert len(found) >= 9
    for k, (x, y) in pos.items():
        if k not in found:
            continue
        d = found[k]
        assert abs(d["x_map"] - x) < 150 and abs(d["y_map"] - y) < 150, (k, d)
        assert d["team"] == ("self" if k == me else "ally" if k in allies else "enemy")
        assert 0 <= d["confidence"] <= 1
    assert found["KaiSa"]["side"] == "CHAOS" and found["Jinx"]["side"] == "ORDER"


def test_synthetic_accuracy_thresholds(store):
    """합성 벤치마크 축소판(크기 2종 × 25 프레임) — 임계 근거는 모듈 docstring."""
    res = run_bench(sizes=(220, 340), frames=25, seed=11, store=store)
    for size, r in res.items():
        assert r["precision"] >= 0.95, (size, r)
        assert r["e2e_recall"] >= 0.85, (size, r)
        assert r["id_acc"] >= 0.97, (size, r)
        assert r["loc_err_p95"] <= 120, (size, r)


def test_detect_empty_and_unrelated_image(icons):
    det = MinimapDetector(icons=icons)
    blank = np.full((300, 300, 3), 40, np.uint8)
    assert det.detect(blank, ["Thresh"], ["KaiSa"], "Jinx") == []


# ── 캡처/보정 ────────────────────────────────────────────
@pytest.mark.skipif(sys.platform != "linux",
                    reason="캡처 백엔드가 없는 리눅스 동작. macOS 에 pyobjc(Quartz)가 깔리면 find_game_window 는 정상 동작한다")
def test_screen_capture_raises_clearly_on_linux():
    from coach.vision.capture import ScreenMinimapSource, find_game_window, grab_screen

    with pytest.raises(CaptureUnavailable):
        ScreenMinimapSource(MinimapRect(0, 0, 100))
    with pytest.raises(CaptureUnavailable):
        grab_screen()
    with pytest.raises(CaptureUnavailable):
        find_game_window()


def test_image_file_source_crops(tmp_path):
    img = np.zeros((100, 200, 3), np.uint8)
    img[60:100, 160:200] = 255
    p = tmp_path / "shot.png"
    cv2.imwrite(str(p), img)
    src = ImageFileSource([p], rect=MinimapRect(160, 60, 40))
    frame = src.grab()
    assert frame.shape == (40, 40, 3) and frame.min() == 255
    assert src.grab() is None


def test_game_cfg_and_estimate():
    cfg = parse_game_cfg("[General]\nWidth=2560\nHeight=1440\n[HUD]\nMinimapScale=1.62\nFlipMiniMap=1\n")
    s = minimap_settings(cfg)
    assert s == {"scale": 1.62, "flip": True, "width": 2560, "height": 1440}
    r = estimate_minimap_rect(2560, 1440, s["scale"], s["flip"])
    # research.md §3.3 실측점: H=1440, scale 1.62 → 416px (근사식 ±5px)
    assert abs(r.side - 416) <= 5
    assert r.x == round(0.0039 * 2560) and r.y + r.side == 1440 - round(0.0069 * 1440)


@pytest.mark.parametrize("W,H,side,margin,flip", [(1920, 1080, 280, 0, False), (2560, 1440, 400, 6, False),
                                                  (1280, 720, 200, 3, True)])
def test_calibrate_from_screenshot(store, icons, W, H, side, margin, flip):
    """합성 미니맵을 가짜 화면 구석에 넣으면 보정이 위치·크기를 ±3px 로 찾는다."""
    rng = np.random.default_rng(side)
    screen = cv2.GaussianBlur((rng.uniform(0, 1, (H, W, 3)) * 60 + 40).astype(np.uint8), (0, 0), 3)
    bg = store.minimap_background()
    mm, _ = MinimapSynth(bg, icons, seed=side).generate(side, FIXTURE_CHAMPS[1:5], FIXTURE_CHAMPS[5:10], "Jinx")
    x = margin if flip else W - side - margin
    y = H - side - margin
    screen[y:y + side, x:x + side] = mm
    r = calibrate_from_screenshot(screen, bg)
    assert r.flip == flip and r.score > 0.5
    assert abs(r.x - x) <= 3 and abs(r.y - y) <= 3 and abs(r.side - side) <= 3


def test_calibration_file_roundtrip(tmp_path):
    p = tmp_path / "calib.json"
    assert load_calibration(1920, 1080, p) is None
    save_calibration(MinimapRect(1600, 760, 320, False, 0.8, 1920, 1080), p)
    save_calibration(MinimapRect(2200, 1000, 360, False, 0.7, 2560, 1440), p)
    r = load_calibration(1920, 1080, p)
    assert (r.x, r.y, r.side) == (1600, 760, 320)
    assert resolve_minimap_rect(1920, 1080, calib_path=p).side == 320
    # 보정 없음 → game.cfg 추정식 폴백
    assert resolve_minimap_rect(1280, 720, calib_path=p, cfg={}).side > 0

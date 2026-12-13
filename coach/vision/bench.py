"""합성 미니맵 정확도/속도 벤치마크.

    python3 -m coach.vision.bench [--frames 100] [--sizes 220,300,420] [--seed 0] [--hard] [--online]

지표(미니맵 크기별)
- precision / recall : 검출(팀 일치 + 중심 거리 ≤ 0.6×아이콘 반지름)의 정밀도·재현율
- id_acc             : 위치가 맞은 검출 중 챔피언 식별이 맞은 비율
- e2e_recall         : 정답 아이콘 중 '올바른 챔피언 + 위치' 로 검출된 비율
- recall_occluded    : 다른 아이콘에 일부 가려진 정답만의 재현율
- loc_err            : 위치 오차 중앙값/95퍼센타일(맵 유닛)
- ms/frame           : 검출 1회 평균 시간(템플릿 캐시가 찬 뒤)

[Experimental] 합성 미니맵 기준이다 — 실제 화면 정확도의 상한으로 읽을 것.
기본은 오프라인 픽스처(tests/coach/fixtures/vision) 아이콘 12종을 쓴다.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np

from .assets import REPO_ROOT, AssetStore
from .config import VisionConfig
from .coords import map_units_per_px
from .minimap import MinimapDetector
from .synth import MinimapSynth

FIXTURE_DIR = REPO_ROOT / "tests" / "coach" / "fixtures" / "vision"
FIXTURE_CHAMPS = ["Jinx", "Thresh", "Ahri", "LeeSin", "Darius", "KaiSa", "Lulu", "Viego",
                  "Syndra", "Aatrox", "Ezreal", "Vi"]


def match_frame(dets: list[dict], truths, match_ratio: float = 0.6) -> dict:
    """한 프레임의 검출 ↔ 정답 매칭(팀 같고 거리 ≤ match_ratio·반지름, 거리순 탐욕)."""
    pairs = []
    for i, d in enumerate(dets):
        for j, g in enumerate(truths):
            if d["team"] != g.team:
                continue
            dist = float(np.hypot(d["px"] - g.px, d["py"] - g.py))
            if dist <= match_ratio * g.radius:
                pairs.append((dist, i, j))
    pairs.sort()
    used_d, used_g, matches = set(), set(), []
    for dist, i, j in pairs:
        if i in used_d or j in used_g:
            continue
        used_d.add(i)
        used_g.add(j)
        matches.append((i, j, dist))
    return {"matches": matches, "n_det": len(dets), "n_gt": len(truths)}


def run_bench(sizes=(220, 300, 420), frames: int = 100, seed: int = 0, hard: bool = False,
              store: AssetStore | None = None, champs: list[str] | None = None,
              config: VisionConfig | None = None) -> dict:
    """벤치마크 실행 → {size: 지표 dict}. 테스트에서도 호출한다(frames 작게)."""
    store = store or AssetStore(offline=True, extra_dirs=[FIXTURE_DIR])
    champs = champs or FIXTURE_CHAMPS
    cfg = config or VisionConfig()
    icons = {k: store.champion_icon(k) for k in champs}
    bg = store.minimap_background()
    out = {}
    for size in sizes:
        rng = np.random.default_rng(seed + size)
        synth = MinimapSynth(bg, icons, cfg, seed=seed + size)
        det = MinimapDetector(icons=icons, config=cfg)
        tp = n_det = n_gt = id_ok = e2e = 0
        occ_gt = occ_hit = 0
        errs, times = [], []
        upp = map_units_per_px(size)
        for f in range(frames):
            pick = list(rng.permutation(champs)[:10])
            me, allies, enemies = pick[0], pick[1:5], pick[5:10]
            img, truths = synth.generate(
                size, allies, enemies, me,
                overlap_prob=0.5 if hard else 0.3,
                blur=float(rng.uniform(0.3, 0.9)) if hard else float(rng.uniform(0.0, 0.5)),
                noise=6.0 if hard else 3.0,
                size_jitter=0.08 if hard else 0.04)
            if f == 0:
                det.detect(img, allies, enemies, me)  # 템플릿 캐시 워밍업
            t0 = time.perf_counter()
            dets = det.detect(img, allies, enemies, me)
            times.append(time.perf_counter() - t0)
            m = match_frame(dets, truths)
            tp += len(m["matches"])
            n_det += m["n_det"]
            n_gt += m["n_gt"]
            hit_gt = set()
            for i, j, dist in m["matches"]:
                ok = dets[i]["champion"] == truths[j].champion
                id_ok += ok
                if ok:
                    e2e += 1
                    hit_gt.add(j)
                errs.append(dist * upp)
            for j, g in enumerate(truths):
                if g.occluded_by:
                    occ_gt += 1
                    occ_hit += j in hit_gt
        errs_a = np.array(errs) if errs else np.array([np.nan])
        out[size] = {
            "frames": frames, "gt": n_gt, "det": n_det,
            "precision": tp / max(n_det, 1), "recall": tp / max(n_gt, 1),
            "id_acc": id_ok / max(tp, 1), "e2e_recall": e2e / max(n_gt, 1),
            "recall_occluded": occ_hit / max(occ_gt, 1), "n_occluded": occ_gt,
            "loc_err_median": float(np.nanmedian(errs_a)), "loc_err_p95": float(np.nanpercentile(errs_a, 95)),
            "ms_per_frame": 1000 * float(np.mean(times)),
        }
    return out


def format_table(res: dict) -> str:
    """결과 dict → 사람이 읽는 표."""
    hdr = f"{'size':>5} {'prec':>6} {'recall':>6} {'id_acc':>6} {'e2e':>6} {'occ_rec':>7} " \
          f"{'err_med':>7} {'err_p95':>7} {'ms':>6}"
    lines = [hdr]
    for s, r in res.items():
        lines.append(f"{s:>5} {r['precision']:6.3f} {r['recall']:6.3f} {r['id_acc']:6.3f} {r['e2e_recall']:6.3f} "
                     f"{r['recall_occluded']:7.3f} {r['loc_err_median']:7.1f} {r['loc_err_p95']:7.1f} "
                     f"{r['ms_per_frame']:6.1f}")
    return "\n".join(lines)


def main(argv=None) -> None:
    """CLI 진입점."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--frames", type=int, default=100)
    ap.add_argument("--sizes", default="220,300,420")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--hard", action="store_true", help="겹침·블러·노이즈·크기 흔들림 강화")
    ap.add_argument("--online", action="store_true", help="픽스처 대신 캐시/네트워크 에셋 사용")
    a = ap.parse_args(argv)
    store = AssetStore(extra_dirs=[FIXTURE_DIR]) if a.online else None
    sizes = tuple(int(s) for s in a.sizes.split(","))
    res = run_bench(sizes, a.frames, a.seed, a.hard, store)
    print(f"synthetic minimap bench ({'hard' if a.hard else 'normal'}, frames={a.frames}/size, "
          "loc err in map units) [Experimental: synthetic upper bound]")
    print(format_table(res))


if __name__ == "__main__":
    main()

"""오버레이 수동 확인 도구: 픽스처 상태를 0.5초마다 넣어 두 패널을 띄운다(게임 없이, 바탕화면에서).

    .venv/bin/python -m coach.overlay.preview [--seconds 60] [--state 상태.json] [--opacity 0.8]

확인할 것: 두 패널이 보이는가 · 주문 아이콘 클릭 시 콘솔에 메시지가 찍히는가(클릭은 미리보기 안에서
쿨 시작/취소로 흉내) · 머리줄을 끌어 옮길 수 있는가 · 오른쪽 끝 버튼으로 접히고 펼쳐지는가 ·
다시 실행하면 위치·접힘이 복원되는가(`~/.lolcoach/overlay.json`). 게임 위 확인은 실게임(Task 8)에서.

상태 출처: `tests/coach/fixtures/overlay/state_example.json`(Task 1). 없으면 공유 계약 예시를 쓴다.
아이콘은 DDragon 에서 `~/.lolcoach/icons/<버전>/` 로 받는다(처음 한 번, 오프라인이면 이름 글자).
터미널에서 띄우므로 롤이 맨 앞일 때는 게임 모드 감속이 걸린다(스펙 §5 함정 4) — 바탕화면 확인용.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import threading
from pathlib import Path
from typing import Optional

from coach.overlay.host import PANEL_SPECS, WEB_DIR, OverlayHost, current_screens
from coach.overlay.icons import IconCache
from coach.overlay.layout import PanelLayout

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "coach" / "fixtures" / "overlay" / "state_example.json"
DEFAULT_VERSION = "16.24.1"
TICK = 0.5

# 공유 계약 예시(픽스처가 없을 때만)
BUILTIN_STATE = {
    "v": 1, "mode": "live", "game_time": 872.5, "icon_base": "",
    "buy": {"target": {"id": 6672, "name": "크라켄 학살자"},
            "now": [{"id": 1043}, {"id": 1042}], "cost": 950, "gold": 1240,
            "affordable": True, "to_complete": 1760, "mdpg": 78.2},
    "timers": [{"key": "cannon", "label": "대포 웨이브", "seconds": 42.0},
               {"key": "dragon", "label": "드래곤 · 화염", "seconds": 95.0},
               {"key": "grubs", "label": "공허 유충", "seconds": None},
               {"key": "baron", "label": "내셔 남작", "seconds": 328.0}],
    "alert": {"text": "대포 웨이브 20초 전", "at": 860.0},
    "enemies": [
        {"id": "Player1#TEST", "champion": "Darius", "name": "다리우스", "position": "탑",
         "spells": [{"key": "SummonerFlash", "phase": "ready", "remaining": 0.0, "total": 0.0},
                    {"key": "SummonerTeleport", "phase": "cooldown", "remaining": 174.0, "total": 300.0}]},
        {"id": "Player2#TEST", "champion": "LeeSin", "name": "리 신", "position": "정글",
         "spells": [{"key": "SummonerFlash", "phase": "ready", "remaining": 0.0, "total": 0.0},
                    {"key": "SummonerSmite", "phase": "ready", "remaining": 0.0, "total": 0.0}]},
        {"id": "Player3#TEST", "champion": "Ahri", "name": "아리", "position": "미드",
         "spells": [{"key": "SummonerFlash", "phase": "maybe", "remaining": 30.0, "total": 45.8},
                    {"key": "SummonerDot", "phase": "cooldown", "remaining": 62.0, "total": 180.0}]},
        {"id": "Player4#TEST", "champion": "Caitlyn", "name": "케이틀린", "position": "원딜",
         "spells": [{"key": "SummonerFlash", "phase": "cooldown", "remaining": 128.0, "total": 254.2},
                    {"key": "SummonerHeal", "phase": "ready", "remaining": 0.0, "total": 0.0}]},
        {"id": "Player5#TEST", "champion": "Thresh", "name": "쓰레쉬", "position": "서폿",
         "spells": [{"key": "SummonerFlash", "phase": "cooldown", "remaining": 23.0, "total": 300.0},
                    {"key": "SummonerExhaust", "phase": "ready", "remaining": 0.0, "total": 0.0}]},
    ],
}
# 클릭 흉내용 쿨(초) — 실제 계산은 SummonerSpellTracker 몫. 여기는 화면 확인용 대략값.
PREVIEW_COOLDOWN = {"SummonerFlash": 300.0, "SummonerTeleport": 300.0, "SummonerDot": 180.0,
                    "SummonerHeal": 240.0, "SummonerBarrier": 180.0, "SummonerExhaust": 240.0,
                    "SummonerBoost": 210.0, "SummonerHaste": 240.0, "SummonerSmite": 15.0}


def load_state(path: Optional[Path]) -> tuple[dict, str]:
    """(상태, 출처 설명). 파일이 없거나 깨졌으면 내장 예시."""
    p = path or FIXTURE
    try:
        return json.loads(p.read_text(encoding="utf-8")), str(p)
    except (OSError, ValueError) as e:
        return copy.deepcopy(BUILTIN_STATE), f"내장 예시(픽스처를 못 읽음: {e})"


def snapshot_version() -> str:
    """정적 데이터 스냅샷의 DDragon 버전(없으면 기본값)."""
    try:
        from coach.data.static import resolve_version

        return resolve_version("latest") or DEFAULT_VERSION
    except Exception:
        return DEFAULT_VERSION


def advance(state: dict, dt: float) -> None:
    """dt 초 흐르게: 게임 시계 +dt, 타이머·주문 남은 초 −dt(0 이 되면 주문은 ready)."""
    state["game_time"] = float(state.get("game_time") or 0.0) + dt
    for t in state.get("timers") or []:
        if isinstance(t, dict) and isinstance(t.get("seconds"), (int, float)):
            t["seconds"] = max(0.0, t["seconds"] - dt)
    for e in state.get("enemies") or []:
        for s in (e.get("spells") or []) if isinstance(e, dict) else []:
            if isinstance(s, dict) and s.get("phase") in ("cooldown", "maybe"):
                s["remaining"] = max(0.0, float(s.get("remaining") or 0.0) - dt)
                if s["remaining"] <= 0:
                    s.update(phase="ready", remaining=0.0, total=0.0)


def apply_click(state: dict, msg: dict) -> str:
    """주문 클릭 흉내: 쿨 중이면 취소(ready), 아니면 쿨 시작. 결과 한 줄."""
    for e in state.get("enemies") or []:
        if not isinstance(e, dict) or e.get("id") != msg.get("player"):
            continue
        for s in e.get("spells") or []:
            if isinstance(s, dict) and s.get("key") == msg.get("spell"):
                if s.get("phase") == "cooldown":
                    s.update(phase="ready", remaining=0.0, total=0.0)
                    return f"{e.get('name')} {s['key']} 취소"
                cd = PREVIEW_COOLDOWN.get(s["key"], 300.0)
                s.update(phase="cooldown", remaining=cd, total=cd)
                return f"{e.get('name')} {s['key']} 사용({cd:.0f}초)"
    return "대상 없음"


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m coach.overlay.preview",
                                 description="오버레이 두 패널을 픽스처 상태로 띄워 보는 수동 확인 도구")
    ap.add_argument("--seconds", type=float, default=60.0, help="자동 종료까지 초(기본 60, Ctrl+C 로도 종료)")
    ap.add_argument("--state", type=Path, help="상태 JSON(기본: 테스트 픽스처)")
    ap.add_argument("--opacity", type=float, default=0.8, help="바탕 알파(기본 0.8)")
    args = ap.parse_args(argv)

    ok, why = OverlayHost.available()
    if not ok:
        print(f"[preview] 오버레이를 띄울 수 없습니다: {why}")
        return 2
    missing = [PANEL_SPECS[n]["html"] for n in PANEL_SPECS if not (WEB_DIR / PANEL_SPECS[n]["html"]).is_file()]
    if missing:
        print(f"[preview] 웹 화면 파일이 없습니다: {', '.join(missing)} (폴더 {WEB_DIR}) — "
              "웹 화면 작업(coach/overlay/web)이 끝난 뒤 다시 실행하세요.")
        return 2
    if not (WEB_DIR / "overlay.js").is_file():
        print("[preview] 주의: overlay.js 가 없어 데이터가 그려지지 않을 수 있습니다(웹 화면 작업 진행 중?).")

    state, source = load_state(args.state)
    icons = IconCache(snapshot_version())
    state["icon_base"] = icons.base_url()
    print(f"[preview] 상태: {source}")
    print(f"[preview] 아이콘: {icons.dir} (처음이면 DDragon 에서 받습니다)")
    t = threading.Thread(target=icons.ensure_for_state, args=(state,), daemon=True)
    t.start()
    t.join(timeout=8.0)

    layout = PanelLayout.load(screens=current_screens())
    for name in ("coach", "spells"):
        print(f"[preview] {name} 시작 위치 {layout.get(name)} (저장 파일 {layout.path})")
    lock = threading.Lock()

    def on_message(msg: dict) -> None:
        if msg.get("type") == "perf":
            return
        extra = ""
        if msg.get("type") == "spell_click":
            with lock:
                extra = " → " + apply_click(state, msg)
        print(f"[preview] 메시지 {json.dumps(msg, ensure_ascii=False)}{extra}", flush=True)

    host = OverlayHost(on_message, layout, icons, opacity=args.opacity, log_fn=lambda m: print(m, flush=True))
    elapsed = [0.0]

    def tick() -> None:
        with lock:
            advance(state, TICK)
            snap = copy.deepcopy(state)
        host.push(snap)
        elapsed[0] += TICK
        if args.seconds > 0 and elapsed[0] >= args.seconds:
            host.close()

    host.call_every(TICK, tick)
    host.push(copy.deepcopy(state))
    print(f"[preview] {args.seconds:.0f}초 동안 띄웁니다. 머리줄을 끌어 옮기고, 오른쪽 끝 버튼으로 접어 보세요. "
          "주문을 누르면 메시지가 찍힙니다. Ctrl+C 로 종료.", flush=True)
    host.start()
    for name in ("coach", "spells"):
        print(f"[preview] {name} 저장 위치 {layout.get(name)}")
    print("[preview] 종료" + (" (중단)" if host.interrupted else ""), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

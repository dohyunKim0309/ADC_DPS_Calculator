"""맥 오버레이 호스트 — 두 패널(코치·적 주문)을 게임 위에 띄우고 상태를 밀어 넣는다(스펙 §5, §6.2).

창 설정은 시험 창으로 확인한 값 그대로다(스펙 §5):
- `NSPanel`(Borderless | NonactivatingPanel), `canBecomeKeyWindow/MainWindow = False`, 뷰 `acceptsFirstMouse_ = True`,
  `setHidesOnDeactivate_(False)`, 컬렉션 동작 `CanJoinAllSpaces | FullScreenAuxiliary | Stationary | IgnoresCycle`.
- 레벨 `CGShieldingWindowLevel() + 1` 을 **맨 마지막에**(`setFloatingPanel_` 이 레벨을 3 으로 덮어쓴다, 함정 1).
  레벨은 비동기로 반영되므로 띄운 뒤 0.6초에 한 번 확인하고 다르면 다시 넣는다(함정 2).
- 띄우기 직전 맨 앞 앱을 기억했다가, 띄운 뒤 우리가 활성이면 그 앱을 다시 활성화한다(함정 3).

패널 동작(스펙 §6.2, §9 구현자 몫 — 여기서 정한 방식):
- **코치 패널**: 본문은 클릭 통과. 30Hz 타이머가 커서 위치를 보고 커서가 머리줄(위 26px) 위에 있을 때만
  `ignoresMouseEvents=False` 로 바꾼다(창이 마우스를 무시하는 동안에는 이동 이벤트를 못 받으므로 폴링).
- **적 주문 패널**: 전체가 클릭을 받는다. 폭은 페이지의 `<meta name="coach-panel-size" content="WxH">`,
  **높이는 넣은 상태의 적 행 수(0~5)** 로 계산한다(`spells_panel_height` — 머리줄 + 행 + 바닥줄, 지표는 페이지
  로드 때 DOM 에서 잰 값, 못 재면 overlay.css 기본값). 빈 영역이 게임 클릭을 막지 않게(스펙 §6.2), 위쪽 고정.
  코치 패널은 meta 크기 그대로(본문이 클릭 통과라 빈 영역이 문제 되지 않는다).
- **끌기**: 머리줄(최소화 버튼 22px 제외) 위에 투명 네이티브 띠를 얹어 mouseDown 을 `performWindowDragWithEvent_`
  로 넘긴다. 이동이 끝나면(`windowDidMove_`, 0.4초 디바운스) 위치를 `PanelLayout` 에 저장.
- **접기**: 웹이 `{"type":"minimize","panel":…,"value":bool}` 를 보내면 창 높이를 26px 로(펼치면 원래 크기로)
  바꾸고 저장한다. 위쪽 가장자리는 고정.
- 웹 → 파이썬 메시지는 전부(`spell_click`·`minimize`·`perf` …) 정리해서 `on_message` 로 넘긴다(메인 스레드).
- 아이콘: 상태에 없는 아이콘이 있으면 백그라운드 스레드가 `IconCache.ensure_for_state` 로 받고, 새로 받은 게
  있으면 마지막 상태를 다시 넣는다. WKWebView 는 읽기 허용 폴더 밖의 파일 그림을 못 읽으므로(2026-12-14 실측)
  웹 파일을 `~/.lolcoach/overlay-web/` 로 복사해 아이콘 캐시와 같은 루트(`~/.lolcoach`)만 읽기 허용한다.
  그 루트가 홈·홈의 조상이거나 `~/.pi`(키 파일)와 겹치거나 복사가 실패하면 넓히지 않고 웹 폴더만 허용한다
  (아이콘 대신 이름 글자, WARNING 로그).

스레드: `start()`·창 조작은 메인 스레드. `push`·`set_visible`·`close` 는 아무 스레드에서 불러도 된다(메인으로 넘김).
오버레이 쪽 예외는 삼키고 `[overlay]` 로그만 남긴다(오버레이가 죽어도 코치는 계속, 스펙 §6.1).

AppKit·WebKit·Quartz 는 함수 안에서만 import 한다 — 다른 플랫폼·테스트에서 이 모듈 import 는 안전하고,
`OverlayHost.available()` 이 `(False, 사유)` 를 돌려준다.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import signal
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from coach.overlay.layout import HEADER_H, PANELS, PanelLayout

log = logging.getLogger("coach.overlay")

WEB_DIR = Path(__file__).resolve().parent / "web"
MINIMIZE_BTN_W = 22           # 머리줄 오른쪽 끝 최소화 버튼 폭(공유 계약) — 끌기 띠에서 뺀다
GATE_INTERVAL = 1.0 / 30      # 코치 패널 머리줄 클릭 게이트 폴링 주기
LEVEL_CHECK_DELAY = 0.6       # 레벨·포커스 확인(함정 2·3)
MOVE_SAVE_DELAY = 0.4         # 이동 끝 판정 디바운스
STAGE_DIR_NAME = "overlay-web"

# 패널별: 페이지, 기본 창 크기(시안 값 — 페이지 meta 를 읽기 전까지), 본문 클릭 여부
PANEL_SPECS = {
    "coach": {"html": "coach.html", "size": (290, 256), "body_clicks": False},
    "spells": {"html": "spells.html", "size": (140, 272), "body_clicks": True},
}

# 페이지가 원하는 창 크기: <meta name="coach-panel-size" content="WxH">, 없으면 body 자식들의 경계 합집합.
MEASURE_JS = r"""(function(){
  var m = document.querySelector('meta[name="coach-panel-size"]');
  if (m) { var r = /^\s*(\d+)\s*[xX]\s*(\d+)\s*$/.exec(m.getAttribute('content') || '');
           if (r) return [parseInt(r[1], 10), parseInt(r[2], 10)]; }
  var b = document.body; if (!b) return [0, 0];
  var w = 0, h = 0, k = b.children;
  for (var i = 0; i < k.length; i++) { var e = k[i];
    if (e.tagName === 'SCRIPT' || e.tagName === 'STYLE') continue;
    var q = e.getBoundingClientRect(); if (!q.width && !q.height) continue;
    if (q.right > w) w = q.right; if (q.bottom > h) h = q.bottom; }
  return [Math.ceil(w), Math.ceil(h)];
})()"""

# 적 주문 패널 높이 지표(px). 기본값 = 웹 overlay.css(border-box): 위 = 패널 테두리 1 + 머리줄 25,
# 행 목록 패딩 7/8, 행 38(초상화), 행 간격 6, 아래 = 바닥줄 16 + 패널 테두리 1, 적 없음 문구 줄 40(실측).
# 5행 = 26+7+5·38+4·6+8+17 = 272 = spells.html meta 높이(테스트로 고정). 로드 때 페이지에서 다시 잰다.
DEFAULT_SPELLS_METRICS = {"top": 26.0, "pad_top": 7.0, "pad_bottom": 8.0, "row": 38.0, "gap": 6.0,
                          "bottom": 17.0, "empty": 40.0}

# 페이지에서 지표 재기: 행·"적 없음" 줄은 #rows 에 숨긴 시험 요소를 잠깐 넣어(같은 JS 작업 안이라 그려지지 않음)
# 높이를 잰다. 접힌 상태면 본문이 display:none 이라 0 이 나오므로 호스트가 버린다(parse_spells_metrics).
SPELLS_METRICS_JS = r"""(function(){
  var p = document.getElementById('panel'), rows = document.getElementById('rows');
  if (!p || !rows) return null;
  var hdr = p.querySelector('.hdr'), foot = p.querySelector('.foot');
  var cs = getComputedStyle(p), rs = getComputedStyle(rows);
  function probe(cls, html) { var d = document.createElement('div'); d.className = cls; d.innerHTML = html;
    d.style.visibility = 'hidden'; rows.appendChild(d); var h = d.getBoundingClientRect().height;
    rows.removeChild(d); return h; }
  return {top: parseFloat(cs.borderTopWidth) + (hdr ? hdr.getBoundingClientRect().height : 0),
          pad_top: parseFloat(rs.paddingTop), pad_bottom: parseFloat(rs.paddingBottom),
          gap: parseFloat(rs.rowGap || rs.gap) || 0,
          row: probe('row', '<div class="champ"></div><div class="sp"></div><div class="sp"></div>'),
          empty: probe('empty', '적 정보 없음'),
          bottom: (foot ? foot.getBoundingClientRect().height : 0) + parseFloat(cs.borderBottomWidth)};
})()"""


# ───────────────────────────── 순수 로직(테스트 대상) ─────────────────────────────
def should_show(mode: str, game_live: bool, frontmost: Optional[str]) -> bool:
    """오버레이를 보일지(스펙 §6.7).

    Args:
        mode: "replay" 면 롤이 없으므로 항상 True. 그 밖(live)은 아래 조건.
        game_live: Live Client API 가 게임 진행 중으로 응답하는가(로비·로딩·오류면 False).
        frontmost: 맨 앞 앱 이름(`frontmost_app_name()`, 실측 "League Of Legends"). 모르면 None/"".
    """
    if mode == "replay":
        return True
    return bool(game_live) and "league of legends" in (frontmost or "").lower()


def tl_rect_to_cocoa(rect: Sequence[float], primary_h: float) -> tuple:
    """좌상단 원점 (x, y, w, h) → Cocoa 좌하단 원점 (x, y, w, h). primary_h = 주 화면 높이."""
    x, y, w, h = rect
    return (x, primary_h - y - h, w, h)


def cocoa_rect_to_tl(rect: Sequence[float], primary_h: float) -> tuple:
    """Cocoa 좌하단 원점 (x, y, w, h) → 좌상단 원점 (x, y, w, h). (자기 역함수와 같은 식)"""
    x, y, w, h = rect
    return (x, primary_h - y - h, w, h)


def screens_from_cocoa(frames: Sequence[Sequence[float]]) -> list[tuple]:
    """NSScreen 프레임들(Cocoa, 첫 번째 = 주 화면) → 좌상단 원점 화면 목록(`PanelLayout` 규약)."""
    if not frames:
        return []
    primary_h = frames[0][3]
    return [cocoa_rect_to_tl(f, primary_h) for f in frames]


def in_header(point: Sequence[float], rect: Sequence[float], header_h: float = HEADER_H) -> bool:
    """좌상단 원점 점이 패널(좌상단 원점 rect)의 머리줄 안인가."""
    px, py = point
    x, y, w, _h = rect
    return x <= px < x + w and y <= py < y + header_h


def resize_keep_top(frame: Sequence[float], w: float, h: float) -> tuple:
    """Cocoa 프레임의 크기를 바꾸되 위쪽 가장자리를 고정한 새 프레임."""
    x, y, _w, old_h = frame
    top = y + old_h
    return (x, top - h, w, h)


def target_size(measured: Optional[Sequence[float]], minimized: bool,
                current: Sequence[float]) -> tuple:
    """창 크기 결정: 측정값(없거나 0 이면 현재 유지), 접힘이면 높이 = 머리줄, 높이는 머리줄보다 작게 안 함."""
    w, h = current
    if measured and len(measured) >= 2 and measured[0] and measured[1] and measured[0] > 0 and measured[1] > 0:
        w, h = measured[0], measured[1]
    if minimized:
        h = HEADER_H
    return (w, max(h, HEADER_H))


def read_root_allowed(root: os.PathLike | str, home: Optional[os.PathLike | str] = None) -> bool:
    """WebView 읽기 허용 루트로 써도 되는가. 홈이나 그 조상(`/` 포함)이면, 또는 `~/.pi`(LLM 키 파일이 있는 곳)와
    겹치면(같음·안·위) False — WebView 가 키 파일을 읽을 수 있게 되기 때문.

    Args:
        root: 허용하려는 폴더. home: 홈 폴더(기본 `Path.home()`, 테스트 주입용).
    """
    r = Path(root).resolve()
    h = Path(home if home is not None else Path.home()).resolve()
    if r == h or r in h.parents:
        return False
    for pi in {h / ".pi", (h / ".pi").resolve()}:       # 심볼릭 링크여도 실제 위치까지
        if r == pi or pi in r.parents or r in pi.parents:
            return False
    return True


def count_rows(state: Any) -> int:
    """상태의 적 행 수(`enemies` 길이). 모양이 이상하면 0."""
    if not isinstance(state, dict):
        return 0
    enemies = state.get("enemies")
    return len(enemies) if isinstance(enemies, list) else 0


def parse_spells_metrics(raw: Any) -> Optional[dict]:
    """페이지에서 잰 지표(dict) 검증: 키가 다 있고 유한한 0 이상 수, 행·위 > 0. 아니면 None(기본값 사용)."""
    if not isinstance(raw, dict):
        return None
    out = {}
    for k in DEFAULT_SPELLS_METRICS:
        v = raw.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            return None
        out[k] = float(v)
    if out["row"] <= 0 or out["top"] <= 0:
        return None
    return out


def spells_panel_height(n_rows: int, metrics: Optional[dict] = None) -> int:
    """적 주문 패널 창 높이(px, 올림) = 위(테두리+머리줄) + 행 목록 패딩 + 행들(+간격) + 아래(바닥줄+테두리).
    행이 0 이면 "적 정보 없음" 한 줄 높이. metrics 기본값은 `DEFAULT_SPELLS_METRICS`."""
    m = metrics or DEFAULT_SPELLS_METRICS
    n = max(0, int(n_rows))
    inner = m["empty"] if n == 0 else n * m["row"] + (n - 1) * m["gap"]
    return int(math.ceil(m["top"] + m["pad_top"] + inner + m["pad_bottom"] + m["bottom"] - 1e-6))


def normalize_message(body: Any, panel: str) -> Optional[dict]:
    """웹 메시지를 정리: dict 이고 문자열 `type` 이 있어야 한다. `panel` 은 올바르면 그대로, 아니면 보낸 창 이름.
    `minimize` 의 `value` 는 bool 로. 모양이 틀리면 None."""
    if not isinstance(body, dict) or not isinstance(body.get("type"), str):
        return None
    out = dict(body)
    if out.get("panel") not in PANELS:
        out["panel"] = panel
    if out["type"] == "minimize":
        out["value"] = bool(out.get("value"))
    return out


def _to_py(o: Any) -> Any:
    """PyObjC 값(NSDictionary/NSArray/NSString/NSNumber) → 순수 파이썬."""
    if o is None or isinstance(o, (bool, int, float)):
        return o
    if isinstance(o, str):
        return str(o)
    if hasattr(o, "items"):
        return {str(k): _to_py(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)) or hasattr(o, "__iter__"):
        return [_to_py(v) for v in o]
    return o


# ───────────────────────────── AppKit 헬퍼(지연 import) ─────────────────────────────
def frontmost_app_name() -> str:
    """맨 앞 앱 이름(예 "League Of Legends"). 모르면 ""."""
    try:
        import AppKit

        a = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(a.localizedName() or "") if a is not None else ""
    except Exception:
        return ""


def current_screens() -> list[tuple]:
    """현재 화면 목록(좌상단 원점, 첫 번째 = 주 화면). AppKit 이 없거나 실패하면 []."""
    try:
        import AppKit

        frames = []
        for s in AppKit.NSScreen.screens() or []:
            f = s.frame()
            frames.append((f.origin.x, f.origin.y, f.size.width, f.size.height))
        return screens_from_cocoa(frames)
    except Exception:
        return []


_OBJC: dict = {}


def _objc_classes() -> dict:
    """PyObjC 서브클래스를 한 번만 만든다(같은 이름의 Objective-C 클래스는 프로세스에 하나뿐이라 캐시)."""
    if _OBJC:
        return _OBJC
    import AppKit
    import objc
    import WebKit
    from Foundation import NSObject

    def existing(name):
        try:
            return objc.lookUpClass(name)
        except objc.nosuchclass_error:
            return None

    Panel = existing("LoLCoachOverlayPanel")
    if Panel is None:
        class LoLCoachOverlayPanel(AppKit.NSPanel):
            """키·메인 창이 되지 않는 패널 — 클릭해도 롤이 맨 앞을 유지한다(스펙 §5)."""

            def canBecomeKeyWindow(self):
                return False

            def canBecomeMainWindow(self):
                return False
        Panel = LoLCoachOverlayPanel

    WebView = existing("LoLCoachOverlayWebView")
    if WebView is None:
        class LoLCoachOverlayWebView(WebKit.WKWebView):
            """첫 클릭부터 받는 WKWebView(비활성 앱이어도 한 번에 눌린다)."""

            def acceptsFirstMouse_(self, event):
                return True
        WebView = LoLCoachOverlayWebView

    DragStrip = existing("LoLCoachDragStrip")
    if DragStrip is None:
        class LoLCoachDragStrip(AppKit.NSView):
            """머리줄 위 투명 띠: mouseDown 을 네이티브 창 끌기로. host·panel 은 파이썬 속성으로 붙인다."""

            def acceptsFirstMouse_(self, event):
                return True

            def mouseDown_(self, event):
                host = getattr(self, "host", None)
                try:
                    self.window().performWindowDragWithEvent_(event)
                except Exception as e:  # 끌기 실패가 앱을 죽이지 않게
                    if host is not None:
                        host._warn("drag", f"끌기 실패: {e}")
                if host is not None:
                    host._safe(host._on_moved, getattr(self, "panel", ""), True)
        DragStrip = LoLCoachDragStrip

    Handler = existing("LoLCoachScriptHandler")
    if Handler is None:
        class LoLCoachScriptHandler(NSObject, protocols=[objc.protocolNamed("WKScriptMessageHandler")]):
            """웹 → 파이썬 메시지(`window.webkit.messageHandlers.coach.postMessage`)."""

            def userContentController_didReceiveScriptMessage_(self, ucc, msg):
                host = getattr(self, "host", None)
                if host is not None:
                    host._safe(host._on_js_message, getattr(self, "panel", ""), msg.body())
        Handler = LoLCoachScriptHandler

    NavDelegate = existing("LoLCoachNavDelegate")
    if NavDelegate is None:
        class LoLCoachNavDelegate(NSObject, protocols=[objc.protocolNamed("WKNavigationDelegate")]):
            """페이지 로드 완료·실패·웹 프로세스 종료."""

            def webView_didFinishNavigation_(self, wv, nav):
                host = getattr(self, "host", None)
                if host is not None:
                    host._safe(host._on_loaded, getattr(self, "panel", ""))

            def webView_didFailProvisionalNavigation_withError_(self, wv, nav, err):
                host = getattr(self, "host", None)
                if host is not None:
                    host._warn("load:" + getattr(self, "panel", ""), f"페이지를 열지 못했습니다: {err}")

            def webView_didFailNavigation_withError_(self, wv, nav, err):
                self.webView_didFailProvisionalNavigation_withError_(wv, nav, err)

            def webViewWebContentProcessDidTerminate_(self, wv):
                host = getattr(self, "host", None)
                if host is not None:
                    host._safe(host._on_web_crash, getattr(self, "panel", ""))
        NavDelegate = LoLCoachNavDelegate

    WinDelegate = existing("LoLCoachWindowDelegate")
    if WinDelegate is None:
        class LoLCoachWindowDelegate(NSObject):
            """창 이동 알림 → 위치 저장(디바운스)."""

            def windowDidMove_(self, note):
                host = getattr(self, "host", None)
                if host is not None:
                    host._safe(host._on_moved, getattr(self, "panel", ""), False)
        WinDelegate = LoLCoachWindowDelegate

    AppDelegate = existing("LoLCoachAppDelegate")
    if AppDelegate is None:
        class LoLCoachAppDelegate(NSObject):
            """종료 요청(종료 Apple Event 등)을 런루프 정지로 바꾸고, 화면 구성 변화를 알린다."""

            def applicationShouldTerminate_(self, sender):
                host = getattr(self, "host", None)
                if host is not None:
                    host.interrupted = True
                    host._safe(host.close)
                    return AppKit.NSTerminateCancel     # exit() 대신 start() 가 돌아오게(정리 기회)
                return AppKit.NSTerminateNow

            def applicationDidChangeScreenParameters_(self, note):
                host = getattr(self, "host", None)
                if host is not None:
                    host._safe(host._on_screens_changed)
        AppDelegate = LoLCoachAppDelegate

    _OBJC.update(Panel=Panel, WebView=WebView, DragStrip=DragStrip, Handler=Handler,
                 NavDelegate=NavDelegate, WinDelegate=WinDelegate, AppDelegate=AppDelegate)
    return _OBJC


class _Panel:
    """패널 하나의 창·뷰·대리자와 상태(메인 스레드 전용)."""

    def __init__(self, name: str):
        self.name = name
        self.window = None
        self.webview = None
        self.strip = None
        self.refs: list = []          # 약한 참조로만 잡히는 대리자들을 살려 둔다
        self.loaded = False
        self.expanded_size = PANEL_SPECS[name]["size"]   # 펼쳤을 때 창 크기(측정되면 갱신)
        self.accepting = PANEL_SPECS[name]["body_clicks"]
        self.move_timer = None
        self.rows: Optional[int] = None      # 주문 패널: 마지막 상태의 적 행 수(높이 계산용)
        self.metrics: Optional[dict] = None  # 주문 패널: 페이지에서 잰 높이 지표


class OverlayHost:
    """두 패널을 띄우고 상태를 넣는 호스트.

    Args:
        on_message: 웹 메시지 콜백(메인 스레드에서 정리된 dict 로 — `spell_click`·`minimize`·`perf` 등 전부).
            예외는 삼키고 로그만 남긴다. 접기는 호스트가 먼저 처리(창 높이·저장)한 뒤 넘긴다.
        layout: 위치·접힘 저장소(`PanelLayout.load(...)`).
        icons: 아이콘 캐시. 상태에 필요한 아이콘을 백그라운드로 받고, 웹에 그 폴더 읽기를 허용한다. None 이면 아이콘 없음.
        opacity: 바탕 알파(웹 CSS 변수 `--panel-alpha`, 기본 0.8 — 시안 2차).
        web_dir: 웹 화면 폴더(기본 `coach/overlay/web`).
        log_fn: 로그 함수(기본 logging). 앱 통합에서 `print` 를 넣으면 콘솔에 나온다.
    """

    def __init__(self, on_message: Callable[[dict], None], layout: PanelLayout, icons=None,
                 opacity: float = 0.8, *, web_dir: Optional[os.PathLike | str] = None,
                 log_fn: Optional[Callable[[str], None]] = None):
        self.on_message = on_message
        self.layout = layout
        self.icons = icons
        self.opacity = float(opacity)
        self.web_dir = Path(web_dir) if web_dir is not None else WEB_DIR
        self._log_fn = log_fn
        self.interrupted = False          # Ctrl+C·종료 요청으로 멈췄으면 True
        self._lock = threading.Lock()
        self._state: Optional[dict] = None
        self._visible = True
        self._periodic: list[tuple[float, Callable[[], None]]] = []
        self._timers: list = []
        self._panels: dict[str, _Panel] = {}
        self._started = False
        self._running = False
        self._closed = False
        self._prev_app = None
        self._primary_h = 0.0
        self._warned: dict[str, int] = {}
        self._app_delegate = None
        self._icon_event = threading.Event()
        self._icon_state: Optional[dict] = None
        self._icon_thread: Optional[threading.Thread] = None

    # ── 공개 API ─────────────────────────────────────────
    @staticmethod
    def available() -> tuple[bool, str]:
        """(사용 가능, 사유). macOS + PyObjC(Cocoa·WebKit·Quartz) 가 있어야 한다."""
        if sys.platform != "darwin":
            return False, "오버레이는 macOS 전용입니다"
        try:
            import AppKit  # noqa: F401
            import Quartz  # noqa: F401
            import WebKit  # noqa: F401
        except ImportError as e:
            return False, (f"PyObjC 가 없습니다({e.name or e}) — pip install pyobjc-framework-Cocoa "
                           "pyobjc-framework-Quartz pyobjc-framework-WebKit")
        return True, "사용 가능"

    def call_every(self, interval: float, fn: Callable[[], None]) -> None:
        """메인 런루프에서 `interval` 초마다 `fn()` 을 부른다(시작 전·후 모두 가능, 예외는 로그만).
        앱 통합의 0.5초 갱신(`push(overlay_state(...))`·`set_visible(should_show(...))`)용."""
        if self._closed:
            return
        if not self._started:
            self._periodic.append((float(interval), fn))
            return
        self._on_main(lambda: self._schedule(float(interval), lambda: self._safe(fn), True))

    def start(self, *, block: bool = True) -> None:
        """패널을 만들어 띄운다(메인 스레드). block=True 면 `close()` 까지 AppKit 런루프를 돈다.
        block=False 면 패널만 만들고 돌아온다 — 런루프는 호출자 몫이고 `close()` 는 그 런루프를 멈추지 않는다.

        Ctrl+C(SIGINT)와 종료 요청은 `close()` 로 바꿔 런루프를 멈추고 `interrupted=True` 로 표시한다
        (`NSApp.terminate_` 의 즉시 exit 대신 호출자가 정리할 수 있게).

        Raises:
            RuntimeError: macOS/PyObjC 가 없거나 메인 스레드가 아님, 또는 두 번 시작.
        """
        if self._closed:
            return
        if self._started:
            raise RuntimeError("OverlayHost 는 한 번만 시작할 수 있습니다")
        ok, why = self.available()
        if not ok:
            raise RuntimeError(why)
        import AppKit
        from Foundation import NSThread

        if not NSThread.isMainThread():
            raise RuntimeError("OverlayHost.start() 는 메인 스레드에서 불러야 합니다")
        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)   # Dock 아이콘 없음
        C = _objc_classes()
        if app.delegate() is None:
            self._app_delegate = C["AppDelegate"].alloc().init()
            self._app_delegate.host = self
            app.setDelegate_(self._app_delegate)

        self._prev_app = self._remember_frontmost()
        self._refresh_screens(reposition=False)
        page_dir, read_root = self._stage_web()
        for name in PANELS:
            html = page_dir / PANEL_SPECS[name]["html"]
            if not html.is_file():
                self._warn("missing:" + name, f"웹 화면 파일이 없습니다: {html} — 이 패널은 띄우지 않습니다")
                continue
            try:
                self._panels[name] = self._make_panel(name, html, read_root)
            except Exception as e:
                self._warn("make:" + name, f"패널 생성 실패({name}): {type(e).__name__}: {e}")
        self._started = True
        self._schedule(GATE_INTERVAL, lambda: self._safe(self._gate_tick), True)
        for interval, fn in self._periodic:
            self._schedule(interval, (lambda f=fn: self._safe(f)), True)
        self._schedule(LEVEL_CHECK_DELAY, lambda: self._safe(self._settle), False)
        self._start_icon_worker()
        self._log(f"패널 {len(self._panels)}개 시작({', '.join(self._panels) or '없음'}), 투명도 {self.opacity:.2f}")
        if block:
            self._run_loop(app)

    def push(self, state: dict) -> None:
        """상태 JSON(공유 계약)을 두 패널에 넣는다. 아무 스레드에서나. 시작 전이면 기억만 했다가 로드 후 넣는다."""
        if self._closed:
            return
        with self._lock:
            self._state = state
        if self._started:
            self._on_main(self._flush)

    def set_visible(self, visible: bool) -> None:
        """패널 보이기/숨기기. 바뀔 때만 창을 건드린다(0.5초마다 불려도 깜빡임 없음 — 다시 앞으로 X)."""
        visible = bool(visible)
        with self._lock:
            changed = visible != self._visible
            self._visible = visible
        if self._started and changed and not self._closed:
            self._on_main(self._apply_visible)

    def close(self) -> None:
        """패널을 내리고 런루프를 멈춘다(여러 번 불러도 안전, 아무 스레드에서나)."""
        if self._closed:
            return
        self._closed = True
        self._icon_event.set()
        if self._started:
            self._on_main(self._close_main)

    # ── 메인 스레드 내부 ─────────────────────────────────
    def _run_loop(self, app) -> None:
        prev = None
        if threading.current_thread() is threading.main_thread():
            try:
                prev = signal.signal(signal.SIGINT, self._on_sigint)
            except (ValueError, OSError):
                prev = None
        self._running = True
        try:
            if not self._closed:
                app.run()
        finally:
            self._running = False
            self._closed = True               # 어떤 이유로 런루프가 끝났든 이후 push 등은 무시
            self._icon_event.set()
            if prev is not None:
                signal.signal(signal.SIGINT, prev)
            self._close_main()

    def _on_sigint(self, signum, frame) -> None:
        # 파이썬 신호 처리기는 파이썬 코드가 돌 때 실행된다 — 30Hz 게이트 타이머가 늦어도 33ms 안에 부른다.
        self.interrupted = True
        self._log("중단 요청(Ctrl+C) — 오버레이를 닫습니다")
        self.close()

    def _close_main(self) -> None:
        import AppKit

        for t in self._timers:
            try:
                t.invalidate()
            except Exception:
                pass
        self._timers.clear()
        for p in self._panels.values():
            try:
                if p.move_timer is not None:
                    p.move_timer.invalidate()
                p.window.orderOut_(None)
                p.webview.configuration().userContentController().removeScriptMessageHandlerForName_("coach")
            except Exception:
                pass
        if self._running:
            app = AppKit.NSApplication.sharedApplication()
            app.stop_(None)
            # stop_ 은 다음 이벤트를 처리한 뒤에야 런루프를 빠져나간다 → 빈 이벤트로 깨운다
            ev = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                AppKit.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0)
            app.postEvent_atStart_(ev, True)

    def _make_panel(self, name: str, html: Path, read_root: Path) -> _Panel:
        import AppKit
        import Quartz
        import WebKit
        from Foundation import NSURL

        C = _objc_classes()
        spec = PANEL_SPECS[name]
        ent = self.layout.get(name)
        p = _Panel(name)
        w, h = spec["size"]
        if ent["minimized"]:
            h = HEADER_H
        x, y, cw, ch = tl_rect_to_cocoa((ent["x"], ent["y"], w, h), self._primary_h)
        rect = AppKit.NSMakeRect(x, y, cw, ch)
        style = AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel
        win = C["Panel"].alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, AppKit.NSBackingStoreBuffered, False)
        win.setFloatingPanel_(True)                 # 레벨을 3 으로 덮어쓴다 → setLevel_ 은 맨 마지막(함정 1)
        win.setOpaque_(False)
        win.setBackgroundColor_(AppKit.NSColor.clearColor())
        win.setHasShadow_(False)
        win.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                   | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                                   | AppKit.NSWindowCollectionBehaviorStationary
                                   | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
        win.setBecomesKeyOnlyIfNeeded_(True)
        win.setHidesOnDeactivate_(False)
        # 명시적 False = 투명한 곳까지 클릭을 받는다. 코치 패널은 True 로 시작해 게이트가 머리줄에서만 False 로.
        win.setIgnoresMouseEvents_(not spec["body_clicks"])
        win.setReleasedWhenClosed_(False)

        container = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, cw, ch))
        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        ucc = cfg.userContentController()
        handler = C["Handler"].alloc().init()
        handler.host, handler.panel = self, name
        ucc.addScriptMessageHandler_name_(handler, "coach")
        wv = C["WebView"].alloc().initWithFrame_configuration_(AppKit.NSMakeRect(0, 0, cw, ch), cfg)
        wv.setValue_forKey_(False, "drawsBackground")          # 투명 배경(스펙 §5 확인)
        try:
            wv.setUnderPageBackgroundColor_(AppKit.NSColor.clearColor())
        except Exception:
            pass
        wv.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
        nav = C["NavDelegate"].alloc().init()
        nav.host, nav.panel = self, name
        wv.setNavigationDelegate_(nav)
        container.addSubview_(wv)
        strip = C["DragStrip"].alloc().initWithFrame_(
            AppKit.NSMakeRect(0, ch - HEADER_H, max(cw - MINIMIZE_BTN_W, 0), HEADER_H))
        strip.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewMinYMargin)   # 위쪽에 붙고 폭만 따라감
        strip.host, strip.panel = self, name
        container.addSubview_(strip)                            # 웹 위에(머리줄 클릭을 가로챔)
        win.setContentView_(container)
        wdel = C["WinDelegate"].alloc().init()
        wdel.host, wdel.panel = self, name
        win.setDelegate_(wdel)

        p.window, p.webview, p.strip = win, wv, strip
        p.refs = [handler, nav, wdel, container]
        wv.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(str(html)),
                                                NSURL.fileURLWithPath_isDirectory_(str(read_root), True))
        win.setLevel_(Quartz.CGShieldingWindowLevel() + 1)    # 맨 마지막(함정 1)
        if self._visible:
            win.orderFrontRegardless()
        return p

    def _stage_web(self) -> tuple[Path, Path]:
        """(페이지 폴더, 읽기 허용 루트). 아이콘이 있으면 웹 파일을 `<아이콘 루트의 부모>/overlay-web` 로 복사해
        읽기 허용을 그 부모 하나로 좁힌다(아이콘 캐시와 페이지가 같은 루트 아래).
        그 부모가 홈·홈의 조상이거나 ~/.pi 와 겹치면(`read_root_allowed`), 또는 복사가 실패하면 **넓히지 않고**
        웹 폴더만 허용한다 — 아이콘은 막히고 웹이 이름 글자로 그린다(경고 수준 로그)."""
        src = self.web_dir
        if self.icons is None:
            return src, src
        icon_dir = Path(self.icons.dir)
        base = Path(self.icons.root).parent
        if not read_root_allowed(base):
            self._warn("stage", f"아이콘 폴더의 부모({base})가 홈이거나 그 조상, 또는 ~/.pi 와 겹쳐 읽기 허용을 주지 "
                                "않습니다 — 웹 폴더만 허용(아이콘 대신 이름 글자)")
            return src, src
        stage = base / STAGE_DIR_NAME
        try:
            icon_dir.mkdir(parents=True, exist_ok=True)
            tmp = base / (STAGE_DIR_NAME + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("__pycache__", "*.py", "*.pyc"))
            shutil.rmtree(stage, ignore_errors=True)
            os.replace(tmp, stage)
            return stage, base
        except OSError as e:
            self._warn("stage", f"웹 파일 복사 실패({e}) — 웹 폴더만 읽기 허용(아이콘 대신 이름 글자)")
            return src, src

    def _js(self, p: _Panel, script: str, done: Optional[Callable[[Any, Any], None]] = None) -> None:
        try:
            p.webview.evaluateJavaScript_completionHandler_(script, done)
        except Exception as e:
            self._warn("js:" + p.name, f"JS 실행 실패({p.name}): {e}")

    def _call_page(self, p: _Panel, call: str) -> None:
        """`window.coach.<call>` 을 부르고 실패만 로그(같은 오류는 드물게)."""
        script = ("(function(){try{if(!window.coach)return 'no-coach';" + call +
                  ";return 'ok';}catch(e){return 'err:'+e;}})()")

        def done(res, err):
            if err is not None or res != "ok":
                self._warn("page:" + p.name, f"웹 호출 실패({p.name}): {res or err}")
        self._js(p, script, done)

    def _flush(self) -> None:
        """마지막 상태를 로드된 패널에 넣고 크기를 다시 잰다. 아이콘 받기도 깨운다."""
        with self._lock:
            state = self._state
        if state is None or self._closed:
            return
        try:
            payload = json.dumps(state, ensure_ascii=True)
        except (TypeError, ValueError) as e:
            self._warn("json", f"상태를 JSON 으로 바꾸지 못했습니다: {e}")
            return
        sp = self._panels.get("spells")
        if sp is not None:
            sp.rows = count_rows(state)          # 높이는 행 수를 따른다(스펙 §6.2)
        for p in self._panels.values():
            if p.loaded:
                self._call_page(p, f"window.coach.update({payload})")
                if p is sp:
                    self._apply_size(p, None)    # 같은 차례에 높이부터 맞춘다(측정은 폭용)
                self._measure(p)
        self._wake_icons(state)

    def _measure(self, p: _Panel) -> None:
        def done(res, err):
            if err is not None or res is None:
                return
            vals = _to_py(res)
            if isinstance(vals, list) and len(vals) >= 2:
                self._safe(self._apply_size, p, (float(vals[0] or 0), float(vals[1] or 0)))
        self._js(p, MEASURE_JS, done)

    def _apply_size(self, p: _Panel, measured: Optional[tuple]) -> None:
        import AppKit

        minimized = self.layout.get(p.name)["minimized"]
        if measured and measured[0] > 0 and measured[1] > 0 and not minimized:
            p.expanded_size = (measured[0], max(measured[1], HEADER_H))
        if p.name == "spells" and p.rows is not None:
            p.expanded_size = (p.expanded_size[0], spells_panel_height(p.rows, p.metrics))
        f = p.window.frame()
        cur = (f.size.width, f.size.height)
        w, h = target_size(p.expanded_size, minimized, cur)
        if abs(w - cur[0]) < 0.5 and abs(h - cur[1]) < 0.5:
            return
        x, y, nw, nh = resize_keep_top((f.origin.x, f.origin.y, cur[0], cur[1]), w, h)
        p.window.setFrame_display_(AppKit.NSMakeRect(x, y, nw, nh), True)

    def _apply_visible(self) -> None:
        with self._lock:
            visible = self._visible
        for p in self._panels.values():
            try:
                if visible:
                    p.window.orderFrontRegardless()
                else:
                    p.window.orderOut_(None)
            except Exception as e:
                self._warn("visible", f"보이기 전환 실패: {e}")

    def _on_loaded(self, name: str) -> None:
        p = self._panels.get(name)
        if p is None or self._closed:
            return
        p.loaded = True
        # 투명도는 CSS 변수라 window.coach 없이도 넣는다(웹 overlay.css 의 --panel-alpha)
        self._js(p, f"document.documentElement.style.setProperty('--panel-alpha', '{self.opacity:.3f}');0")
        if name == "spells":
            # 접기 전에 잰다(접히면 본문이 display:none 이라 행 높이가 0). 같은 페이지에서 JS 는 순서대로 돈다.
            def got(res, err):
                m = parse_spells_metrics(_to_py(res)) if err is None else None
                if m is not None:
                    p.metrics = m
                    self._safe(self._apply_size, p, None)
                else:
                    self._warn("metrics", "주문 패널 지표를 못 재서 overlay.css 기본값을 씁니다")
            self._js(p, SPELLS_METRICS_JS, got)
        minimized = self.layout.get(name)["minimized"]
        self._call_page(p, f"window.coach.setMinimized({'true' if minimized else 'false'})")
        self._measure(p)
        self._flush()

    def _on_web_crash(self, name: str) -> None:
        p = self._panels.get(name)
        if p is None or self._closed:
            return
        self._warn("crash:" + name, f"웹 화면 프로세스가 죽어 다시 엽니다({name})")
        p.loaded = False
        p.webview.reload()

    def _on_js_message(self, sender: str, body: Any) -> None:
        msg = normalize_message(_to_py(body), sender)
        if msg is None:
            return
        if msg["type"] == "minimize":
            self._set_minimized(msg["panel"], msg["value"])
        try:
            self.on_message(msg)
        except Exception as e:
            self._warn("on_message", f"메시지 처리 오류({msg.get('type')}): {type(e).__name__}: {e}")

    def _set_minimized(self, name: str, value: bool) -> None:
        p = self._panels.get(name)
        self.layout.set(name, minimized=value)
        self.layout.save()
        if p is None:
            return
        if p.loaded:
            self._call_page(p, f"window.coach.setMinimized({'true' if value else 'false'})")
        self._apply_size(p, None)
        if not value and p.loaded:
            self._measure(p)

    def _on_moved(self, name: str, drag_ended: bool) -> None:
        """창이 움직였다: 위치를 layout 에 반영하고, 끝난 뒤(디바운스) 저장."""
        p = self._panels.get(name)
        if p is None:
            return
        f = p.window.frame()
        x, y, _w, _h = cocoa_rect_to_tl((f.origin.x, f.origin.y, f.size.width, f.size.height), self._primary_h)
        self.layout.set(name, x=x, y=y)
        if p.move_timer is not None:
            p.move_timer.invalidate()
            p.move_timer = None
        if drag_ended:
            self.layout.save()
            return

        def save():
            p.move_timer = None
            self.layout.save()
        p.move_timer = self._schedule(MOVE_SAVE_DELAY, lambda: self._safe(save), False, keep=False)

    def _gate_tick(self) -> None:
        """코치 패널: 커서가 머리줄 위일 때만 클릭을 받는다(본문은 게임으로 통과)."""
        p = self._panels.get("coach")
        if p is None or not self._visible or PANEL_SPECS["coach"]["body_clicks"]:
            return
        import AppKit

        m = AppKit.NSEvent.mouseLocation()
        f = p.window.frame()
        rect = cocoa_rect_to_tl((f.origin.x, f.origin.y, f.size.width, f.size.height), self._primary_h)
        pt = (m.x, self._primary_h - m.y)
        inside = in_header(pt, rect)
        if inside != p.accepting:
            p.window.setIgnoresMouseEvents_(not inside)
            p.accepting = inside

    def _settle(self) -> None:
        """띄운 뒤 한 번: 레벨 확인(함정 2), 우리가 활성이면 이전 앱 재활성(함정 3)."""
        import AppKit
        import Quartz

        want = Quartz.CGShieldingWindowLevel() + 1
        info = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []
        layers = {d.get("kCGWindowNumber"): d.get("kCGWindowLayer") for d in info}
        for p in self._panels.values():
            got = layers.get(p.window.windowNumber())
            if got is not None and int(got) != int(want):
                self._log(f"레벨 불일치({p.name}: {got} ≠ {want}) — 다시 설정")
                p.window.setLevel_(want)
        me = AppKit.NSRunningApplication.currentApplication()
        if me.isActive():
            prev = self._prev_app
            if prev is not None and not prev.isTerminated():
                self._log(f"시작 직후 코치가 활성 — 이전 앱({prev.localizedName()})을 다시 앞으로")
                prev.activateWithOptions_(0)
            else:
                # [Hypothesis] 이전 앱을 모를 때 deactivate 로 포커스를 돌려준다(스펙 §5: 한 번은 듣지 않았음).
                self._log("시작 직후 코치가 활성인데 이전 앱을 모름 — deactivate 시도")
                AppKit.NSApplication.sharedApplication().deactivate()

    def _on_screens_changed(self) -> None:
        self._refresh_screens(reposition=True)

    def _refresh_screens(self, reposition: bool) -> None:
        """주 화면 높이 갱신 + 화면 밖 패널을 기본 위치로(외장 모니터를 뺐을 때)."""
        import AppKit

        screens = AppKit.NSScreen.screens() or []
        if screens:
            self._primary_h = float(screens[0].frame().size.height)
        moved = self.layout.fit(current_screens())
        if moved:
            self.layout.save()
        if not reposition:
            return
        for name in moved:
            p = self._panels.get(name)
            if p is None:
                continue
            ent = self.layout.get(name)
            f = p.window.frame()
            x, y, w, h = tl_rect_to_cocoa((ent["x"], ent["y"], f.size.width, f.size.height), self._primary_h)
            p.window.setFrame_display_(AppKit.NSMakeRect(x, y, w, h), True)
            self._log(f"화면 구성이 바뀌어 {name} 패널을 기본 위치로 옮김")

    def _remember_frontmost(self):
        import AppKit

        a = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if a is None or int(a.processIdentifier()) == os.getpid():
            return None
        return a

    # ── 아이콘(백그라운드) ─────────────────────────────────
    def _start_icon_worker(self) -> None:
        if self.icons is None or self._icon_thread is not None:
            return
        self._icon_thread = threading.Thread(target=self._icon_loop, name="overlay-icons", daemon=True)
        self._icon_thread.start()

    def _wake_icons(self, state: dict) -> None:
        if self.icons is None:
            return
        try:
            missing = self.icons.missing_for_state(state)
        except Exception:
            return
        if missing:
            with self._lock:
                self._icon_state = state
            self._icon_event.set()

    def _icon_loop(self) -> None:
        while not self._closed:
            self._icon_event.wait()
            self._icon_event.clear()
            if self._closed:
                return
            with self._lock:
                state, self._icon_state = self._icon_state, None
            if state is None:
                continue
            try:
                before = len(self.icons.missing_for_state(state))
                self.icons.ensure_for_state(state)
                after = len(self.icons.missing_for_state(state))
            except Exception as e:
                self._warn("icons", f"아이콘 받기 오류: {e}")
                continue
            if after < before and not self._closed:
                self._on_main(self._flush)       # 새 그림이 생겼으니 다시 그리게

    # ── 공통 ───────────────────────────────────────────
    def _schedule(self, interval: float, fn: Callable[[], None], repeat: bool, keep: bool = True):
        """NSTimer 를 공통 런루프 모드로(끌기 같은 이벤트 추적 중에도 돈다)."""
        from Foundation import NSRunLoop, NSRunLoopCommonModes, NSTimer

        t = NSTimer.timerWithTimeInterval_repeats_block_(interval, repeat, lambda _t: fn())
        NSRunLoop.mainRunLoop().addTimer_forMode_(t, NSRunLoopCommonModes)
        if keep:
            self._timers.append(t)
        return t

    def _on_main(self, fn: Callable[[], None]) -> None:
        """메인 스레드에서 fn 실행(이미 메인이면 바로)."""
        from Foundation import NSThread

        if NSThread.isMainThread():
            self._safe(fn)
            return
        from PyObjCTools import AppHelper

        AppHelper.callAfter(self._safe, fn)

    def _safe(self, fn: Callable, *args) -> Any:
        """콜백 예외를 삼키고 로그(파이썬 예외가 Objective-C 런루프로 새면 앱이 죽는다)."""
        try:
            return fn(*args)
        except Exception as e:
            self._warn("cb:" + getattr(fn, "__name__", "?"), f"오류: {type(e).__name__}: {e}")
            return None

    def _log(self, msg: str, level: int = logging.INFO) -> None:
        """`[overlay]` 한 줄. log_fn 이 있으면 그쪽(콘솔), 없으면 logging(경고는 WARNING 수준)."""
        line = f"[overlay] {msg}"
        if self._log_fn is not None:
            try:
                self._log_fn(line)
                return
            except Exception:
                pass
        log.log(level, line)

    def _warn(self, key: str, msg: str) -> None:
        """같은 종류 경고는 처음과 100번째마다만(0.5초 갱신 오류가 콘솔을 덮지 않게)."""
        n = self._warned.get(key, 0) + 1
        self._warned[key] = n
        if n == 1 or n % 100 == 0:
            self._log(msg + (f" (×{n})" if n > 1 else ""), logging.WARNING)

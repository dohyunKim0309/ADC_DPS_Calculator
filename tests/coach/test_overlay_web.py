"""오버레이 웹 화면(`coach/overlay/web/`) 점검.

· 문자열 계약(항상): 두 페이지가 공용 JS/CSS 를 쓰고, JS 가 공유 계약의 함수·메시지 이름을 갖는다.
· 미리보기 데이터(항상): `preview_state.js` 의 예시 상태가 공유 계약(common-context §공유 계약)과 같은 모양이다.
  작업 1 의 실제 픽스처(`fixtures/overlay/state_example.json`)가 있으면 웹이 읽는 필드를 모두 갖는지도 본다.
· 실제 렌더(크롬이 있을 때만): 헤드리스 크롬에서 페이지를 띄워 예시 상태를 넣고, 그려진 글자·클래스·크기·
  보낸 메시지를 확인한다. 네트워크는 쓰지 않는다(아이콘 경로를 비워 이름 글자로 그린다).
"""
from __future__ import annotations

import html as html_lib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "coach" / "overlay" / "web"
FIXTURE = ROOT / "tests" / "coach" / "fixtures" / "overlay" / "state_example.json"
PAGES = {"coach": "coach.html", "spells": "spells.html"}

# 공유 계약(common-context.md §공유 계약)의 키 집합. 웹은 이 키만 읽는다.
TOP_KEYS = {"v", "mode", "game_time", "icon_base", "buy", "timers", "alert", "enemies"}
BUY_KEYS = {"target", "now", "cost", "gold", "affordable", "to_complete", "mdpg"}
TIMER_KEYS = {"key", "label", "seconds"}
ALERT_KEYS = {"text", "at"}
ENEMY_KEYS = {"id", "champion", "name", "position", "spells"}
SPELL_KEYS = {"key", "phase", "remaining", "total"}
PHASES = {"ready", "cooldown", "maybe"}


def _read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def _preview_states() -> dict[str, dict]:
    """`preview_state.js` 의 `window.PREVIEW_* = {...};` 대입을 JSON 으로 읽는다(이름 → 상태)."""
    text = _read("preview_state.js")
    found = {m.group(1): json.loads(m.group(2))
             for m in re.finditer(r"^window\.(PREVIEW_\w+)\s*=\s*(\{.*?\n\});", text, re.S | re.M)}
    assert found, "preview_state.js 에 window.PREVIEW_* = {...}; 대입이 없다"
    return found


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _check_contract(state: dict, exact: bool) -> None:
    """상태 하나가 공유 계약 모양인지 본다. exact=False 면 키가 더 있어도 된다(웹이 읽는 키만 필수)."""
    def keys_ok(d: dict, want: set[str], where: str) -> None:
        have = set(d)
        if exact:
            assert have == want, f"{where}: {sorted(have ^ want)}"
        else:
            assert want <= have, f"{where}: 빠진 키 {sorted(want - have)}"

    keys_ok(state, TOP_KEYS, "top")
    assert state["v"] == 1
    assert _is_num(state["game_time"]) or state["game_time"] is None
    assert isinstance(state["icon_base"], str)
    if state["buy"] is not None:
        keys_ok(state["buy"], BUY_KEYS, "buy")
        assert {"id", "name"} <= set(state["buy"]["target"])
        assert all("id" in it for it in state["buy"]["now"])
    for t in state["timers"]:
        keys_ok(t, TIMER_KEYS, "timer")
        assert t["seconds"] is None or _is_num(t["seconds"])
    if state["alert"] is not None:
        keys_ok(state["alert"], ALERT_KEYS, "alert")
    for e in state["enemies"]:
        keys_ok(e, ENEMY_KEYS, "enemy")
        for s in e["spells"]:
            keys_ok(s, SPELL_KEYS, "spell")
            assert s["phase"] in PHASES
            assert _is_num(s["remaining"]) and _is_num(s["total"])


# ─────────────────────────── 문자열 계약 ───────────────────────────
def test_pages_define_api():
    for name in PAGES.values():
        page = _read(name)
        assert 'href="overlay.css"' in page, name
        assert 'src="overlay.js"' in page, name
    js = _read("overlay.js")
    for needle in ("window.coach", "update", "setMinimized", "spell_click", "minimize", '"perf"'):
        assert needle in js, needle
    css = _read("overlay.css")
    assert "--panel-alpha" in css  # 호스트가 투명도를 바꾸는 손잡이


def test_preview_uses_fixture():
    page = _read("preview.html")
    assert 'src="preview_state.js"' in page        # 예시 상태를 불러
    assert 'src="coach.html"' in page and 'src="spells.html"' in page  # 두 패널을 나란히(iframe) 그린다
    assert "coachPreview" in page                   # iframe 에 상태를 넣는 통로(overlay.js 와 같은 이름)
    assert "coachPreview" in _read("overlay.js")


def test_preview_state_matches_contract():
    states = _preview_states()
    assert "PREVIEW_STATE" in states
    for name, st in states.items():
        _check_contract(st, exact=True)
    main = states["PREVIEW_STATE"]
    assert len(main["enemies"]) == 5 and all(len(e["spells"]) == 2 for e in main["enemies"])
    # 시각 규칙을 미리보기 한 장에서 다 보이게: 준비·쿨(≥60초, ≤30초)·통찰 모름(?)
    phases = [s["phase"] for e in main["enemies"] for s in e["spells"]]
    assert {"ready", "cooldown", "maybe"} <= set(phases)
    left = [s["remaining"] for e in main["enemies"] for s in e["spells"] if s["phase"] == "cooldown"]
    assert any(x >= 60 for x in left) and any(0 < x <= 30 for x in left)


def test_fixture_has_fields_web_reads():
    """작업 1 의 실제 overlay_state() 출력 픽스처가 웹이 읽는 키를 모두 가진다(없으면 건너뜀)."""
    if not FIXTURE.exists():
        pytest.skip("작업 1 픽스처가 아직 없다")
    _check_contract(json.loads(FIXTURE.read_text(encoding="utf-8")), exact=False)


# ─────────────────────────── 헤드리스 크롬 렌더 ───────────────────────────
_CHROME_PATHS = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 "google-chrome", "google-chrome-stable", "chromium", "chromium-browser")


def _chrome() -> str | None:
    for c in _CHROME_PATHS:
        p = c if Path(c).is_file() else shutil.which(c)
        if p:
            return p
    return None


_PROBE = r"""
<script>
(function () {
  var S = __STATE__;
  window.coach.update(S);
  var out = {errs: window.__errs};
  setTimeout(function () {
    var body = document.body.getBoundingClientRect();
    var hdr = document.querySelector(".hdr").getBoundingClientRect();
    var btn = document.querySelector(".min").getBoundingClientRect();
    var bottom = 0;
    document.querySelectorAll(".body > *").forEach(function (e) {
      bottom = Math.max(bottom, e.getBoundingClientRect().bottom - body.top);
    });
    out.w = body.width; out.h = body.height;
    out.hdr_bottom = hdr.bottom - body.top;
    out.btn = [btn.left - body.left, btn.right - body.left, btn.width, btn.top - body.top, btn.bottom - body.top];
    out.content_bottom = bottom;
    out.text = document.querySelector(".panel").innerText;
    var nowRow = document.querySelector(".now"), coin = document.querySelector(".now .coin"),
        gold = document.querySelector(".now .gold");
    out.now_text = nowRow ? nowRow.innerText : null;
    out.coin_shown = coin ? getComputedStyle(coin).display !== "none" : null;
    out.gold_text = gold ? gold.textContent : null;
    out.sp = Array.prototype.map.call(document.querySelectorAll(".sp"), function (e) { return e.className; });
    out.champ_src = Array.prototype.map.call(document.querySelectorAll(".champ img"), function (e) { return e.getAttribute("src"); });
    var sp = document.querySelector(".sp");
    if (sp) {
      sp.dispatchEvent(new MouseEvent("mousedown", {bubbles: true, button: 0}));
      out.pressed = sp.classList.contains("pressed");
      window.dispatchEvent(new MouseEvent("mouseup", {bubbles: true, button: 0}));
    }
    document.querySelector(".min").dispatchEvent(new MouseEvent("mousedown", {bubbles: true, button: 0}));
    out.min_h = document.querySelector(".panel").getBoundingClientRect().height;
    window.coach.setMinimized(false);
    out.unmin_h = document.querySelector(".panel").getBoundingClientRect().height;
  }, 400);
  setTimeout(function () {
    out.msgs = window.__msgs;
    out.errs = window.__errs;
    document.body.setAttribute("data-probe", JSON.stringify(out));
  }, 5600);
})();
</script>
"""


_DBLCLICK_PROBE = r"""
<script>
(function () {
  window.coach.update(__STATE__);
  var out = {};
  function clicks() { return window.__msgs.filter(function (m) { return m.type === "spell_click"; }).length; }
  function down(e) {
    e.dispatchEvent(new MouseEvent("mousedown", {bubbles: true, button: 0}));
    window.dispatchEvent(new MouseEvent("mouseup", {bubbles: true, button: 0}));
  }
  setTimeout(function () {
    var ready = Array.prototype.filter.call(document.querySelectorAll(".sp"), function (e) {
      return !e.classList.contains("cd") && !e.classList.contains("maybe");
    });
    var a = ready[0], b = ready[1];
    down(a);
    out.cd1 = a.classList.contains("cd"); out.n1 = clicks();
    down(a);                                  // 습관적 더블클릭(같은 칸, 300ms 안)
    out.cd2 = a.classList.contains("cd"); out.n2 = clicks();
    down(b);                                  // 다른 칸은 바로 눌러도 받는다
    out.n_other = clicks();
    setTimeout(function () {
      down(a);                                // 300ms 넘어서 다시 = 정상 클릭(취소)
      out.cd3 = a.classList.contains("cd"); out.n3 = clicks();
    }, 400);
  }, 400);
  setTimeout(function () {
    out.errs = window.__errs;
    document.body.setAttribute("data-probe", JSON.stringify(out));
  }, 1500);
})();
</script>
"""


def _render(tmp_path: Path, page: str, state: dict, probe: str = _PROBE) -> dict:
    """페이지를 헤드리스 크롬에 띄워 상태를 넣고, 잰 값(dict)을 돌려준다.

    머리 쪽에 `<base>`(상대 경로를 web/ 로)·오류 수집·가짜 `webkit.messageHandlers.coach` 를,
    끝에 상태 주입 + 측정 스크립트(``probe``, 기본 ``_PROBE``)를 끼운 사본을 tmp 에 만든다. 창 크기는 페이지의
    `<meta name="coach-panel-size">` 값으로 body 를 고정해 흉내 낸다.
    """
    chrome = _chrome()
    if chrome is None:
        pytest.skip("크롬 없음 — 렌더 테스트 건너뜀")
    src = _read(PAGES[page])
    m = re.search(r'name="coach-panel-size" content="(\d+)x(\d+)"', src)
    assert m, "coach-panel-size meta 없음"
    w, h = int(m.group(1)), int(m.group(2))
    head = ('<base href="%s/"><script>window.__errs=[];window.__msgs=[];'
            'addEventListener("error",function(e){__errs.push(String(e.message))});'
            'window.webkit={messageHandlers:{coach:{postMessage:function(m){__msgs.push(m)}}}};</script>'
            % WEB.as_uri())
    style = "<style>body{position:relative;width:%dpx;height:%dpx}</style>" % (w, h)
    doc = (src.replace("<head>", "<head>" + head, 1)
              .replace("</head>", style + "</head>", 1)
              .replace("</body>", probe.replace("__STATE__", json.dumps(state)) + "</body>", 1))
    f = tmp_path / f"probe_{page}.html"
    f.write_text(doc, encoding="utf-8")
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           "--disable-background-networking", "--disable-component-update", "--disable-extensions",
           f"--user-data-dir={tmp_path / 'chrome-profile'}", "--virtual-time-budget=6000",
           "--dump-dom", f.as_uri()]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=90).stdout
    except subprocess.TimeoutExpired:
        pytest.skip("헤드리스 크롬 시간 초과(환경 문제)")
    pm = re.search(r'data-probe="([^"]*)"', out)
    assert pm, "측정 결과가 DOM 에 없다(스크립트 오류?)\n" + out[-2000:]
    probe = json.loads(html_lib.unescape(pm.group(1)))
    probe["size"] = (w, h)
    return probe


def _no_icons(state: dict) -> dict:
    s = json.loads(json.dumps(state))
    s["icon_base"] = ""
    return s


def _common_layout(p: dict) -> None:
    w, h = p["size"]
    assert p["errs"] == []
    assert p["hdr_bottom"] == 26                       # 머리줄 26px(창 위 끝부터, 호스트 끌기 영역)
    left, right, bw, top, bottom = p["btn"]
    assert bw == 22 and right == w - 1                 # 최소화 버튼 22px, 오른쪽 끝(테두리 1px 안쪽)
    assert top <= 1 and bottom >= 25
    assert p["content_bottom"] <= h - 1                # 내용이 창 크기 안에 들어간다(아래 테두리 1px)
    assert p["min_h"] == 26 and p["unmin_h"] == h      # 접기 = 머리줄만, 펼치기 = 창 전체


def test_render_spells_page(tmp_path):
    st = _preview_states()["PREVIEW_STATE"]
    p = _render(tmp_path, "spells", _no_icons(st))
    _common_layout(p)
    assert len(p["sp"]) == 10
    n_cd = sum(1 for e in st["enemies"] for s in e["spells"] if s["phase"] == "cooldown")
    assert sum("cd" in c.split() for c in p["sp"]) == n_cd
    assert sum("maybe" in c.split() for c in p["sp"]) == 1
    assert sum("soon" in c.split() for c in p["sp"]) >= 1           # ≤30초 청록
    assert re.search(r"\b2:0[3-8]\b", p["text"])                    # 128초 → 2:08 (가상 시간 몇 초 흐름)
    assert "?" in p["text"]
    assert "다리" in p["text"] and "플" in p["text"]                 # 아이콘 없으면 이름 글자
    assert re.search(r"1[34]:\d\d", p["text"])                      # 게임 시계
    assert p["pressed"] is True                                      # 누름 = scale(.93) 클래스
    first = st["enemies"][0]
    clicks = [m for m in p["msgs"] if m.get("type") == "spell_click"]
    assert clicks[0] == {"type": "spell_click", "player": first["id"], "spell": first["spells"][0]["key"]}
    assert {"type": "minimize", "panel": "spells", "value": True} in p["msgs"]
    perf = [m for m in p["msgs"] if m.get("type") == "perf"]
    assert perf and perf[0]["page"] == "spells" and isinstance(perf[0]["fps"], (int, float))


def test_render_spells_icon_paths(tmp_path):
    st = _preview_states()["PREVIEW_STATE"]
    s = json.loads(json.dumps(st))
    s["icon_base"] = (tmp_path / "no-icons").as_uri() + "/"
    p = _render(tmp_path, "spells", s)
    assert p["errs"] == []
    assert p["champ_src"][0] == s["icon_base"] + "champion/" + st["enemies"][0]["champion"] + ".png"
    assert "다리" in p["text"]                                       # 파일이 없으면 이름 글자


def test_render_coach_page(tmp_path):
    st = _preview_states()["PREVIEW_STATE"]
    p = _render(tmp_path, "coach", _no_icons(st))
    _common_layout(p)
    for t in (st["buy"]["target"]["name"], "950", "1,240", "1,760", "78.2", "대포 웨이브", "드래곤 · 화염",
              "내셔 남작", st["alert"]["text"]):
        assert t in p["text"], t
    assert re.search(r"\b0:(3[6-9]|4[0-2])\b", p["text"])            # 대포 42초 → 0:42 부근
    assert {"type": "minimize", "panel": "coach", "value": True} in p["msgs"]
    assert not [m for m in p["msgs"] if m.get("type") == "spell_click"]
    assert p["coin_shown"] is True and p["gold_text"] == "950"        # 살 것이 있으면 동전 + 비용
    assert "골드 모으기" not in p["text"]


def test_render_buy_saving(tmp_path):
    """저축 추천(buy.now 비어 있음, cost 0) → 동전과 "0" 대신 '골드 모으기'. 보유·완성까지 줄은 그대로."""
    st = _no_icons(_preview_states()["PREVIEW_STATE"])
    st["buy"] = dict(st["buy"], now=[], cost=0, affordable=False)
    p = _render(tmp_path, "coach", st)
    assert p["errs"] == []
    assert "골드 모으기" in p["now_text"]
    assert p["coin_shown"] is False and not p["gold_text"]
    assert "보유 1,240g" in p["text"] and "완성까지 1,760g" in p["text"]


def test_render_spell_double_click_ignored(tmp_path):
    """같은 칸을 300ms 안에 다시 누르면(습관적 더블클릭) 메시지도 미리 바꾼 모양도 없다 — 기록 직후 취소되지 않게.
    다른 칸은 바로 받고, 300ms 가 지나면 같은 칸도 다시 받는다(취소)."""
    st = _no_icons(_preview_states()["PREVIEW_STATE"])
    p = _render(tmp_path, "spells", st, probe=_DBLCLICK_PROBE)
    assert p["errs"] == []
    assert p["cd1"] is True and p["n1"] == 1                          # 첫 클릭 = 사용 기록(쿨 모양 먼저)
    assert p["cd2"] is True and p["n2"] == 1                          # 두 번째(300ms 안) = 무시
    assert p["n_other"] == 2                                          # 다른 칸은 받는다
    assert p["cd3"] is False and p["n3"] == 3                         # 300ms 뒤 = 취소


def test_render_buy_complete_now(tmp_path):
    """to_complete = 0(보유 골드로 목표 완성 가능) → 숫자 대신 '완성 가능'."""
    st = _no_icons(_preview_states()["PREVIEW_STATE"])
    st["buy"] = dict(st["buy"], gold=3100, to_complete=0)
    p = _render(tmp_path, "coach", st)
    assert p["errs"] == []
    assert "완성 가능" in p["text"] and "완성까지" not in p["text"]
    assert "보유 3,100g" in p["text"]


def test_render_task1_fixture(tmp_path):
    """작업 1 의 실제 overlay_state() 출력을 두 페이지가 예외 없이 창 안에 그린다(없으면 건너뜀)."""
    if not FIXTURE.exists():
        pytest.skip("작업 1 픽스처가 아직 없다")
    st = _no_icons(json.loads(FIXTURE.read_text(encoding="utf-8")))
    for page in PAGES:
        p = _render(tmp_path, page, st)
        _common_layout(p)
        if page == "spells":
            assert len(p["sp"]) == sum(len(e["spells"]) for e in st["enemies"])
        elif st["buy"]:
            assert st["buy"]["target"]["name"] in p["text"]


def test_render_sparse_state(tmp_path):
    """완성까지·mDPG null, 알림 없음, 모르는 챔피언·주문 변형 키·포지션 없음 → 예외 없이 그린다.
    구매가 통째로 null 이어도, 적이 0명이어도 그린다."""
    sparse = _preview_states().get("PREVIEW_STATE_SPARSE")
    assert sparse is not None
    assert sparse["buy"]["to_complete"] is None and sparse["buy"]["mdpg"] is None
    for page in PAGES:
        p = _render(tmp_path, page, sparse)
        assert p["errs"] == [], page
        assert p["content_bottom"] <= p["size"][1] - 1, page
        if page == "coach":
            assert "보유 640g" in p["text"] and "mDPG" not in p["text"] and "완성까지" not in p["text"]
            assert "출현" in p["text"] and "알림 없음" in p["text"]
        else:
            assert "강타" in p["text"] and "텔" in p["text"] and "Zz" in p["text"]
    empty = dict(sparse, buy=None, enemies=[], timers=[], game_time=None)
    for page in PAGES:
        p = _render(tmp_path, page, empty)
        assert p["errs"] == [], page
        assert ("추천 대기 중" if page == "coach" else "적 정보 없음") in p["text"]
        assert "--:--" in p["text"]


def test_render_buy_stats_source(tmp_path):
    """통계 추천(buy.source "stats", mdpg null) → 메타 줄의 mDPG 자리에 '통계 · OP.GG'. 보유 줄은 그대로."""
    st = _no_icons(_preview_states()["PREVIEW_STATE"])
    st["buy"] = dict(st["buy"], mdpg=None, source="stats")
    p = _render(tmp_path, "coach", st)
    assert p["errs"] == []
    assert "통계 · OP.GG" in p["text"] and "mDPG" not in p["text"]
    assert "보유 1,240g" in p["text"]
    eng = _no_icons(_preview_states()["PREVIEW_STATE"])
    eng["buy"] = dict(eng["buy"], source="engine")
    p = _render(tmp_path, "coach", eng)
    assert "mDPG 78.2" in p["text"] and "OP.GG" not in p["text"]
    stale = _no_icons(_preview_states()["PREVIEW_STATE"])
    stale["buy"] = dict(stale["buy"], mdpg=None, source="stats", stale=True)    # 지난 패치 캐시(스펙 §3 실패 시)
    p = _render(tmp_path, "coach", stale)
    assert "통계 · OP.GG (지난 패치)" in p["text"]


def test_render_buy_no_data(tmp_path):
    """추천 데이터 없음(buy.source "none") → 아이템 칸 대신 이유 문장 한 줄. '골드 모으기'·'목표'·빈 아이콘을 그리지 않는다.
    긴 이유도 한 줄(말줄임)이라 창 안에 들어간다."""
    st = _no_icons(_preview_states()["PREVIEW_STATE"])
    for reason in ("이 챔피언은 추천 데이터가 없어요", "MissFortune: adc_sim 미지원 챔피언 — 추천 없음 " * 3):
        st["buy"] = {"target": {"id": -1, "name": ""}, "now": [], "cost": 0, "gold": 1240, "affordable": False,
                     "to_complete": None, "mdpg": None, "source": "none", "stale": False, "reason": reason}
        p = _render(tmp_path, "coach", st)
        _common_layout(p)
        assert "골드 모으기" not in p["text"] and "목표" not in p["text"] and "추천 대기 중" not in p["text"]
        assert p["now_text"] is None and p["coin_shown"] is None          # 아이템 줄 자체가 없다
        assert reason.split()[0] in p["text"]

/* 코치 오버레이 웹 화면 로직 — coach.html(원딜 코치) · spells.html(적 주문) 공용.
 *
 * 공유 계약(스펙 §6.4, 계획 §공유 계약):
 *   파이썬 → 웹  window.coach.update(state)        상태 JSON(객체 또는 JSON 문자열), 약 0.5초마다
 *               window.coach.setMinimized(bool)   접기/펼치기(호스트가 저장된 상태를 되돌릴 때). 메시지를 되돌려 보내지 않는다.
 *   웹 → 파이썬  window.webkit.messageHandlers.coach.postMessage(msg)
 *               {"type":"spell_click","player":<id>,"spell":<key>}
 *               {"type":"minimize","panel":"coach"|"spells","value":bool}
 *               {"type":"perf","page":"coach"|"spells","fps":<rAF 초당 횟수>}   5초마다(게임 중 60fps 확인용, 스펙 §11-4)
 *
 * 갱신 사이에는 받은 남은 시간을 스스로 줄인다(200ms 틱) — 파이썬이 바빠도 숫자·덮개가 계속 움직인다.
 * DOM 은 구조(적 목록·주문 키·아이콘 경로)가 바뀔 때만 다시 만들고, 평소에는 글자·클래스·CSS 변수만 바꾼다
 * (애니메이션이 끊기지 않고, 0.5초마다 이미지를 다시 읽지 않게).
 *
 * 미리보기(preview.html 의 iframe)에서는 webkit 이 없으므로 부모 창과 postMessage 로 주고받는다
 * ({coachPreview:{update|setMinimized}} 받기, {coachMessage:msg} 보내기). 최상위 창(WKWebView)에서는 켜지지 않는다.
 */
(function () {
  "use strict";

  var PAGE = document.body.getAttribute("data-page") === "spells" ? "spells" : "coach";
  var TICK_MS = 200;        // 자체 카운트다운 간격
  var PERF_MS = 5000;       // perf 메시지 간격
  var SOON_S = 30;          // 이 초 이하로 남으면 청록
  var HOLD_MS = 1500;       // 클릭 직후 먼저 바꿔 둔 모양을 호스트 확인 전까지 유지하는 최대 시간
  var SILENT_MS = 2000;     // 쿨이 끝났는데 갱신이 이만큼 없으면(호스트 멈춤) 준비로 본다
  var FLASH_LEFT_S = 2;     // 남은 시간이 이 이하에서 준비로 바뀌어야 '자연히 돌아옴'(반짝)으로 본다
  var PRESS_MIN_MS = 90;    // 빠른 클릭도 눌림이 보이도록 최소 유지
  var DOUBLE_MS = 300;      // 같은 주문 칸을 이 안에 다시 누르면 무시(습관적 더블클릭이 기록 직후 취소가 되지 않게)
  var STALE_ALERT_S = 30;   // 알림이 이 초보다 오래되면 흐리게
  var ICON_RETRY_MS = 3000; // 아이콘이 아직 안 받아졌을 수 있다(호스트가 뒤에서 받는다) → 다시 시도 간격
  var ICON_RETRY_MAX = 40;
  // 타이머 막대의 기준 길이(초). [Hypothesis] 표시용 근사 — 대포 웨이브 주기 90초, 용 재생성 5분,
  // 유충·전령 4분, 바론 6분. 막대는 '주기 안에서 얼마나 왔나'만 보여 주므로 정확할 필요는 없다.
  var TIMER_SPAN = {cannon: 90, dragon: 300, grubs: 240, herald: 240, baron: 360};
  // 아이콘이 없을 때 주문 칸에 쓰는 글자(SPELL_SHORT_KO 를 칸에 맞게 2자 이내로). 변형 키는 포함 여부로 찾는다.
  var SPELL_LETTERS = [
    ["SummonerFlash", "플"], ["SummonerTeleport", "텔"], ["SummonerDot", "점화"], ["SummonerHeal", "힐"],
    ["SummonerBarrier", "베리"], ["SummonerExhaust", "탈진"], ["SummonerBoost", "정화"],
    ["SummonerHaste", "유체"], ["SummonerSmite", "강타"], ["SummonerMana", "명석"], ["SummonerSnowball", "눈"]
  ];

  var state = null;         // 마지막으로 받은 상태
  var recvAt = 0;           // 받은 시각(performance.now, ms)
  var folded = false;
  var clockText = null;

  var panel = document.getElementById("panel");
  var clkEl = document.getElementById("clk");
  var minEl = document.getElementById("min");

  function now() { return performance.now(); }
  function isNum(x) { return typeof x === "number" && isFinite(x); }
  function num(x) { return isNum(x) ? x : 0; }

  /** 호스트로 메시지를 보낸다. WKWebView 가 아니면(미리보기 iframe) 부모 창으로, 둘 다 없으면 버린다. */
  function post(msg) {
    try { window.webkit.messageHandlers.coach.postMessage(msg); return; } catch (e) { /* 호스트 없음 */ }
    if (window.parent !== window) {
      try { window.parent.postMessage({coachMessage: msg}, "*"); } catch (e2) { /* 무시 */ }
    }
  }

  /** 요소 하나 만들기(글자는 textContent 로만 넣는다 — 데이터에 든 문자열을 HTML 로 해석하지 않게). */
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  // ── 형식 ──
  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  /** 게임 시계: 내림 m:ss */
  function fmtClock(t) { t = Math.max(0, Math.floor(t)); return Math.floor(t / 60) + ":" + pad2(t % 60); }
  /** 주문 남은 시간: 올림, 60초 이상이면 m:ss, 아니면 초만 */
  function fmtLeft(t) { t = Math.max(0, Math.ceil(t)); return t >= 60 ? Math.floor(t / 60) + ":" + pad2(t % 60) : String(t); }
  /** 타이머 남은 시간: 올림 m:ss */
  function fmtMmss(t) { t = Math.max(0, Math.ceil(t)); return Math.floor(t / 60) + ":" + pad2(t % 60); }
  function comma(n) { return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ","); }
  /** 이름 앞 두 글자(공백 제외) — 아이콘 대신 쓰는 글자 */
  function letters(name) { return String(name || "").replace(/\s+/g, "").slice(0, 2) || "?"; }
  function spellLetters(key) {
    key = String(key || "");
    for (var i = 0; i < SPELL_LETTERS.length; i++) {
      if (key.indexOf(SPELL_LETTERS[i][0]) >= 0) return SPELL_LETTERS[i][1];
    }
    return letters(key.replace(/^.*Summoner/, ""));
  }

  /** 지금 게임 시간(초). 상태에 없으면 null. 받은 뒤 흐른 시간을 더한다. */
  function gameTime(t) {
    return state && isNum(state.game_time) ? state.game_time + (t - recvAt) / 1000 : null;
  }

  // ── 아이콘: 이름 글자를 깔고 그림이 덮는다. 실패하면 글자만 남기고 나중에 다시 시도한다 ──
  var failedIcons = [];

  function iconUrl(base, kind, key) {
    if (!base || key === undefined || key === null || key === "") return "";
    if (base.charAt(base.length - 1) !== "/") base += "/";
    return base + kind + "/" + encodeURIComponent(String(key)) + ".png";
  }

  /** 아이콘 칸(div.cls) — 글자(.fb) 위에 그림(img.ico). url 이 비면 글자만. */
  function iconBox(cls, url, fallback) {
    var box = el("div", cls);
    box.appendChild(el("span", "fb", fallback));
    if (url) {
      var img = document.createElement("img");
      img.className = "ico";
      img.alt = "";
      img.addEventListener("error", function () { iconFailed(img, url); });
      img.src = url;
      box.appendChild(img);
    }
    return box;
  }

  function iconFailed(img, url) {
    img.classList.add("bad");
    var r = img._retry || (img._retry = {img: img, url: url, tries: 0});
    r.tries++;
    r.next = now() + ICON_RETRY_MS;
    if (r.tries <= ICON_RETRY_MAX && failedIcons.indexOf(r) < 0) failedIcons.push(r);
  }

  /** 실패한 아이콘을 간격마다 다시 읽어 본다(호스트가 뒤에서 받아 두면 그때 보인다).
   *  WKWebView 에서 확인(2026-12-14): 실패한 file:// 이미지는 캐시되지 않아, 파일이 생긴 뒤 다시 읽으면 보인다. */
  function retryIcons(t) {
    for (var i = failedIcons.length - 1; i >= 0; i--) {
      var r = failedIcons[i];
      if (!r.img.isConnected) { failedIcons.splice(i, 1); continue; }
      if (t < r.next) continue;
      failedIcons.splice(i, 1);
      (function (r) {
        var probe = new Image();
        probe.onload = function () { r.img.classList.remove("bad"); r.img.src = r.url; };
        probe.onerror = function () { iconFailed(r.img, r.url); };
        probe.src = r.url;
      })(r);
    }
  }

  // ── 눌림 ──
  var pressedEls = [];
  function press(node) {
    node.classList.add("pressed");
    node._pressAt = now();
    pressedEls.push(node);
  }
  function release() {
    pressedEls.forEach(function (node) {
      var wait = Math.max(0, PRESS_MIN_MS - (now() - node._pressAt));
      setTimeout(function () { node.classList.remove("pressed"); }, wait);
    });
    pressedEls = [];
  }
  window.addEventListener("mouseup", release);
  window.addEventListener("blur", release);
  document.documentElement.addEventListener("mouseleave", release);
  // 게임 중 우클릭(이동)이 패널에 떨어져도 메뉴가 뜨지 않게
  document.addEventListener("contextmenu", function (ev) { ev.preventDefault(); });

  // ── 접기 ──
  /** 접기/펼치기를 화면에 반영한다(메시지는 보내지 않는다). */
  function setFolded(v) {
    folded = !!v;
    panel.classList.toggle("folded", folded);
    minEl.setAttribute("aria-label", folded ? "펼치기" : "접기");   // title 은 안 쓴다(게임 위에 툴팁이 뜰 수 있음)
    if (!folded) render(now());
  }
  minEl.addEventListener("mousedown", function (ev) {
    if (ev.button !== 0) return;
    ev.preventDefault();
    ev.stopPropagation();
    press(minEl);
    setFolded(!folded);
    post({type: "minimize", panel: PAGE, value: folded});
  });

  // ═════════════════════════ 적 주문 패널 ═════════════════════════
  var rowsEl = document.getElementById("rows");
  var spells = [];          // 주문 칸 모델(화면 순서)
  var spellSig = null;

  /** 적 목록·주문 키·아이콘 경로가 바뀌었을 때만 행을 다시 만든다. 칸별 클릭 상태는 id|key 로 이어 받는다. */
  function spellsStructure(st) {
    var enemies = st.enemies || [];
    var base = st.icon_base || "";
    var sig = JSON.stringify([base, enemies.map(function (e) {
      return [e.id, e.champion, e.name, e.position, (e.spells || []).map(function (s) { return s.key; })];
    })]);
    if (sig === spellSig) return;
    spellSig = sig;
    var old = {};
    spells.forEach(function (m) { old[m.id] = m; });
    spells = [];
    rowsEl.textContent = "";
    if (!enemies.length) { rowsEl.appendChild(el("div", "empty", "적 정보 없음")); return; }
    enemies.forEach(function (e) {
      var row = el("div", "row");
      var champ = iconBox("champ", iconUrl(base, "champion", e.champion), letters(e.name || e.champion));
      champ.appendChild(el("span", "role", e.position || ""));
      row.appendChild(champ);
      (e.spells || []).forEach(function (s) {
        var id = e.id + "|" + s.key;
        var node = el("div", "sp");
        var box = iconBox("box", iconUrl(base, "spell", s.key), spellLetters(s.key));
        box.appendChild(el("div", "sweep"));
        node.appendChild(box);
        var t = el("span", "t");
        node.appendChild(t);
        node.addEventListener("animationend", function () { node.classList.remove("flash"); });
        var m = old[id] || {id: id, player: e.id, key: s.key, override: null, lastClick: -1e9};
        m.el = node; m.t = t;
        m.look = ""; m.text = null; m.q = null; m.soon = false; m.lastLeft = Infinity;   // 새 요소 → 다시 그림
        bindSpell(m);
        spells.push(m);
        row.appendChild(node);
      });
      rowsEl.appendChild(row);
    });
  }

  /** 받은 주문 상태를 칸 모델에 넣는다(구조가 같으므로 순서로 맞춘다). 호스트가 클릭을 반영했으면 임시 모양을 푼다. */
  function spellsData(st) {
    var i = 0;
    (st.enemies || []).forEach(function (e) {
      (e.spells || []).forEach(function (s) {
        var m = spells[i++];
        if (!m) return;
        m.phase = s.phase;
        m.remaining = num(s.remaining);
        m.total = num(s.total);
        if (m.override && s.phase === m.override.expect) m.override = null;
      });
    });
  }

  /**
   * 지금 보여 줄 모양.
   * ready = 준비 / cd = 숫자 카운트다운 / settle = 내 계산으론 끝났고 호스트 확인 대기(준비인지 ? 인지 모름)
   * maybe = 통찰 모름(주황 ?) / used = 방금 클릭해 사용으로 먼저 바꿔 둠(호스트 숫자 대기).
   */
  function spellLook(m, t) {
    if (m.override) {
      if (t < m.override.until) return {look: m.override.look, left: 0};
      m.override = null;
    }
    var left = m.remaining - (t - recvAt) / 1000;
    if (m.phase === "cooldown") {
      if (left > 0) return {look: "cd", left: left};
      return {look: t - recvAt > SILENT_MS ? "ready" : "settle", left: 0};
    }
    if (m.phase === "maybe") return left > 0 ? {look: "maybe", left: left} : {look: "ready", left: 0};
    return {look: "ready", left: 0};
  }

  function flash(node) {
    node.classList.remove("flash");
    void node.offsetWidth;          // 애니메이션을 처음부터 다시
    node.classList.add("flash");
  }

  /** 칸 하나를 그린다. 바뀐 것만 DOM 에 쓴다. */
  function drawSpell(m, t) {
    var L = spellLook(m, t);
    var look = L.look;
    if (look !== m.look) {
      var prev = m.look;
      m.el.classList.toggle("cd", look === "cd" || look === "settle" || look === "used");
      m.el.classList.toggle("maybe", look === "maybe");
      // 준비 순간 한 번 반짝 — 자연히 돌아왔을 때만(클릭 취소·말로 '돌아옴' 은 제외)
      var natural = prev === "settle" || prev === "maybe" || (prev === "cd" && m.lastLeft <= FLASH_LEFT_S);
      if (look === "ready" && natural && t - m.lastClick > HOLD_MS) flash(m.el);
      m.look = look;
    }
    if (look === "cd") m.lastLeft = L.left;
    var soon = look === "cd" && L.left <= SOON_S;
    if (soon !== m.soon) { m.el.classList.toggle("soon", soon); m.soon = soon; }
    var text = look === "cd" ? fmtLeft(L.left) : (look === "maybe" ? "?" : "");
    if (text !== m.text) { m.t.textContent = text; m.text = text; }
    // 덮개: 12시부터 시계 방향으로 걷힌다. q = 걷힌 각도(0 = 전부 덮임, 360 = 전부 걷힘), 0.5° 단위.
    var q;
    if (look === "cd") q = m.total > 0 ? Math.round((1 - Math.min(1, L.left / m.total)) * 720) / 2 : 0;
    else q = look === "used" ? 0 : 360;
    if (q !== m.q) { m.el.style.setProperty("--q", q + "deg"); m.q = q; }
  }

  /** 클릭 = 호스트에 spell_click(뜻은 호스트가 정한다: 준비→사용, 숫자→취소, ?→다시 씀).
   *  호스트 갱신(최대 0.5초)을 기다리지 않도록 예상 모양을 먼저 보여 준다.
   *  같은 칸의 두 번째 누름이 DOUBLE_MS 안이면 무시한다(메시지·미리 바꾼 모양·눌림 없음). 창은 받아들인 클릭부터 재므로
   *  연타해도 300ms 뒤의 누름은 받는다(잘못 누른 걸 바로 취소할 수 있게). */
  function bindSpell(m) {
    m.el.addEventListener("mousedown", function (ev) {
      if (ev.button !== 0) return;
      ev.preventDefault();
      var t = now();
      if (t - m.lastClick < DOUBLE_MS) return;
      press(m.el);
      if (m.look === "cd" || m.look === "used") m.override = {look: "ready", expect: "ready", until: t + HOLD_MS};
      else m.override = {look: "used", expect: "cooldown", until: t + HOLD_MS};
      m.lastClick = t;
      post({type: "spell_click", player: m.player, spell: m.key});
      drawSpell(m, t);
    });
  }

  // ═════════════════════════ 원딜 코치 패널 ═════════════════════════
  var buyEl = document.getElementById("buy");
  var timersEl = document.getElementById("timers");
  var alertEl = document.getElementById("alert");
  var buySig = null, buyParts = null;
  var timerSig = null, timerRows = [];
  var alertSig = null, alertAt = null, hasAlert = false, alertStale = true;

  /** 지금 구매: 아이콘 구조가 바뀔 때만 다시 만들고, 골드·비용·메타 글자는 제자리에서 바꾼다.
   *  저축 추천(계약: buy.now 가 비어 있음, cost 0)이면 동전·"0" 대신 '골드 모으기'를 쓴다. */
  function coachBuy(st) {
    var b = st.buy;
    var base = st.icon_base || "";
    // source "none" = 추천 데이터 없음(계약) → 아이템 칸·"골드 모으기" 대신 이유 문장 한 줄(긴 문장은 말줄임).
    var none = !!(b && b.source === "none");
    var ok = !!(b && b.target) && !none;
    var sig = none ? JSON.stringify(["none", b.reason || ""])
            : ok ? JSON.stringify([base, b.target.id, b.target.name, (b.now || []).map(function (it) { return [it.id, it.name]; })]) : "";
    if (sig !== buySig) {
      buySig = sig;
      buyEl.textContent = "";
      buyParts = null;
      if (none) {
        var why = el("div", "idle", b.reason || "추천 데이터가 없어요");
        why.style.whiteSpace = "nowrap"; why.style.overflow = "hidden"; why.style.textOverflow = "ellipsis";
        buyEl.appendChild(why);
        return;
      }
      if (!ok) { buyEl.appendChild(el("div", "idle", "추천 대기 중")); return; }
      var saving = !(b.now && b.now.length);   // now 는 구조 서명에 들어 있으므로 저축↔구매가 바뀌면 다시 만든다
      var wrap = el("div", "buy");
      var target = iconBox("target", iconUrl(base, "item", b.target.id), letters(b.target.name));
      target.appendChild(el("span", "tag", "목표"));
      wrap.appendChild(target);
      var info = el("div", "binfo");
      info.appendChild(el("div", "name", b.target.name || ""));
      var row = el("div", "now");
      if (saving) row.appendChild(el("span", "save", "골드 모으기"));
      (b.now || []).forEach(function (it, i) {
        if (i) row.appendChild(el("span", "plus", "+"));
        row.appendChild(iconBox("it", iconUrl(base, "item", it.id), it.name ? letters(it.name) : "?"));
      });
      var coin = el("span", "coin");
      var cost = el("span", "gold");
      row.appendChild(coin);
      row.appendChild(cost);
      info.appendChild(row);
      var meta = el("div", "meta");
      info.appendChild(meta);
      wrap.appendChild(info);
      buyEl.appendChild(wrap);
      buyParts = {coin: coin, cost: cost, meta: meta, metaSig: null, saving: saving};
    }
    if (!buyParts) return;
    var hasCost = !buyParts.saving && isNum(b.cost);
    buyParts.coin.style.display = hasCost ? "" : "none";
    buyParts.cost.textContent = hasCost ? comma(b.cost) : "";
    var metaSig = [b.gold, b.affordable, b.to_complete, b.mdpg, b.source, b.stale].join("|");
    if (metaSig === buyParts.metaSig) return;
    buyParts.metaSig = metaSig;
    var meta = buyParts.meta;
    meta.textContent = "";
    var parts = [];
    if (isNum(b.gold)) parts.push(el("span", b.affordable ? "ok" : "", "보유 " + comma(b.gold) + "g" + (b.affordable ? " ✓" : "")));
    // to_complete = 보유 골드를 다 쓰고도 더 필요한 골드(계약). 0 이면 지금 골드로 목표까지 완성 가능, null 이면 생략.
    if (isNum(b.to_complete)) {
      parts.push(b.to_complete > 0 ? document.createTextNode("완성까지 " + comma(b.to_complete) + "g")
                                   : el("span", "ok", "완성 가능"));
    }
    // source "stats" = 엔진 미지원 챔피언의 OP.GG 통계 추천(mdpg 없음) → mDPG 자리에 출처(지난 패치 캐시면 표시).
    // 없거나 "engine" 이면 mDPG.
    if (b.source === "stats") parts.push(document.createTextNode("통계 · OP.GG" + (b.stale ? " (지난 패치)" : "")));
    else if (isNum(b.mdpg)) parts.push(document.createTextNode("mDPG " + b.mdpg.toFixed(1)));
    parts.forEach(function (p, i) {
      if (i) meta.appendChild(document.createTextNode(" · "));
      meta.appendChild(p);
    });
  }

  /** 타이머 행: 키·이름이 바뀔 때만 다시 만든다. 남은 초는 틱마다 drawTimers 가 줄인다. */
  function coachTimers(st) {
    var list = st.timers || [];
    var sig = JSON.stringify(list.map(function (x) { return [x.key, x.label]; }));
    if (sig !== timerSig) {
      timerSig = sig;
      timersEl.textContent = "";
      timerRows = list.map(function (x) {
        var row = el("div", "tm");
        var key = String(x.key || "").replace(/[^a-z0-9_-]/gi, "");
        row.appendChild(el("span", "ic " + key));
        row.appendChild(el("span", "nm", x.label || x.key || ""));
        var b = el("b");
        row.appendChild(b);
        var bar = el("i", "bar");
        var u = el("u");
        bar.appendChild(u);
        row.appendChild(bar);
        timersEl.appendChild(row);
        return {el: row, b: b, u: u, key: key, seconds: null, cls: null, text: null, frac: null};
      });
    }
    list.forEach(function (x, i) { if (timerRows[i]) timerRows[i].seconds = isNum(x.seconds) ? x.seconds : null; });
  }

  function drawTimers(t) {
    var dt = (t - recvAt) / 1000;
    timerRows.forEach(function (r) {
      var cls, text, frac;
      if (r.seconds === null) {
        cls = "tm unknown"; text = "—"; frac = 0;                 // 모름/해당 없음
      } else {
        var left = r.seconds - dt;
        if (left <= 0) { cls = "tm up"; text = "출현"; frac = 1; }
        else {
          cls = left <= SOON_S ? "tm soon" : "tm";
          text = fmtMmss(left);
          frac = 1 - Math.min(1, left / (TIMER_SPAN[r.key] || 300));
        }
      }
      if (cls !== r.cls) { r.el.className = cls; r.cls = cls; }
      if (text !== r.text) { r.b.textContent = text; r.text = text; }
      frac = Math.round(frac * 400) / 400;
      if (frac !== r.frac) { r.u.style.transform = "scaleX(" + frac + ")"; r.frac = frac; }
    });
  }

  /** 알림 한 줄: 새 알림이면 글자 요소를 갈아 끼워 미끄러져 들어오는 애니메이션을 한 번 돌린다. */
  function coachAlert(st) {
    var a = st.alert;
    var text = a && a.text ? String(a.text) : "";
    var sig = text + "|" + (a && a.at);
    if (sig === alertSig) return;
    alertSig = sig;
    hasAlert = !!text;
    alertAt = a && isNum(a.at) ? a.at : null;
    var old = alertEl.querySelector(".txt");
    var span = el("span", "txt", text || "알림 없음");
    if (old) alertEl.replaceChild(span, old); else alertEl.appendChild(span);
  }

  function drawAlert(gt) {
    var stale = !hasAlert || (alertAt !== null && gt !== null && gt - alertAt > STALE_ALERT_S);
    if (stale !== alertStale) { alertEl.classList.toggle("stale", stale); alertStale = stale; }
  }

  // ═════════════════════════ 공통 ═════════════════════════
  /** 틱마다(그리고 갱신 직후) 시계와 본문을 그린다. 접힌 동안은 본문을 건너뛴다. */
  function render(t) {
    var gt = gameTime(t);
    var c = gt === null ? "--:--" : fmtClock(gt);
    if (c !== clockText) { clkEl.textContent = c; clockText = c; }
    if (folded) return;
    if (PAGE === "spells") {
      for (var i = 0; i < spells.length; i++) drawSpell(spells[i], t);
    } else {
      drawTimers(t);
      drawAlert(gt);
    }
  }

  /** 호스트가 부른다: 새 상태를 받아 그린다. 잘못된 값은 건너뛰고, 그리다 난 오류는 콘솔에만 남긴다. */
  function update(st) {
    if (typeof st === "string") {
      try { st = JSON.parse(st); } catch (e) { return; }
    }
    if (!st || typeof st !== "object") return;
    state = st;
    recvAt = now();
    try {
      if (PAGE === "spells") { spellsStructure(st); spellsData(st); }
      else { coachBuy(st); coachTimers(st); coachAlert(st); }
      render(recvAt);
    } catch (e) {
      if (window.console) console.error("coach.update", e);
    }
  }

  window.coach = {update: update, setMinimized: setFolded};

  setInterval(function () {
    var t = now();
    try { render(t); retryIcons(t); } catch (e) { if (window.console) console.error("coach.tick", e); }
  }, TICK_MS);

  // 프레임 측정: rAF 가 1초에 몇 번 도는지 5초마다 보고(게임 모드에서 웹 화면이 느려지는지 확인용)
  (function () {
    var frames = 0, since = now();
    function frame() { frames++; requestAnimationFrame(frame); }
    requestAnimationFrame(frame);
    setInterval(function () {
      var t = now(), sec = (t - since) / 1000;
      post({type: "perf", page: PAGE, fps: sec > 0 ? Math.round(frames / sec * 10) / 10 : 0});
      frames = 0;
      since = t;
    }, PERF_MS);
  })();

  // 미리보기 다리: iframe 안에서만 부모 창의 {coachPreview:{update|setMinimized}} 를 받는다.
  if (window.parent !== window) {
    window.addEventListener("message", function (ev) {
      if (ev.source !== window.parent) return;
      var d = ev.data && ev.data.coachPreview;
      if (!d) return;
      if ("update" in d) update(d.update);
      if ("setMinimized" in d) setFolded(d.setMinimized);
    });
  }

  render(now());
})();

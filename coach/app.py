"""코치 메인 앱 — 상태 폴링 → 구독자 → 발화 큐, 비동기 생산자(추천·미니맵·LLM), 입력, 자기 점검.

실행(저장소 루트에서)::

    python -m coach --live                       # 실게임(Live Client Data API 폴링)
    python -m coach --replay rec.jsonl.gz --speed 8
    python -m coach --live --record out.jsonl.gz # 폴 결과 녹화
    옵션: --no-llm  --no-vision  --text-only  --config my.yaml  --no-input

구조(DESIGN §2 이벤트 버스):
  · 폴링 루프(메인 스레드): ``src.poll(interval, callback)`` → ``parse_allgamedata`` → ``hub.set_state``
    → **동기 구독자** timers / spells / rules 의 ``on_state(state) -> list[Alert]`` → 발화 큐.
  · **비동기 생산자**: 추천 워커(상태 변화 시 선계산, 결과는 허브가 조회), 미니맵 워커(선택), LLM 에이전트
    (자기 스레드, 문장 단위 출력 → Alert(source="agent") → 발화 큐). 폴링 루프를 막지 않는다.
  · 발화 큐: 우선순위·TTL·중복·교전 억제(``coach.io.speech``). 교전 플래그는 ``FightDetector`` [Hypothesis]
    또는 ``/fight on``.
  · 입력: 콘솔 스레드 + 푸시투토크(선택) → ``coach.io.commands.Commands``.

다른 에이전트 모듈은 전부 **지연 탐색**한다(``_probe_*``). 없으면 그 기능만 꺼지고 자기 점검에 이유가 찍힌다.
"""
from __future__ import annotations

import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from coach.agent.tools import CoachHub
from coach.io.speech import SpeechQueue, make_sink


@dataclass
class AppOptions:
    """명령줄 옵션.

    mode: "live" | "replay". replay_path: 녹화 파일. speed: 재생 배속(0 = 대기 없이).
    record_path: 녹화 출력. no_llm/no_vision/text_only: 기능 끄기. no_input: 콘솔 입력 스레드 안 띄움(테스트·서비스).
    threaded_speech: False 면 발화 워커 스레드 대신 매 상태마다 동기로 말한다(테스트용 결정적 동작).
    max_polls: 폴 횟수 상한(테스트). print_fn: 콘솔 출력 함수.
    """

    mode: str = "live"
    replay_path: Optional[str] = None
    speed: float = 1.0
    record_path: Optional[str] = None
    no_llm: bool = False
    no_vision: bool = False
    text_only: bool = False
    no_input: bool = False
    no_reco: bool = False
    config_path: Optional[str] = None
    threaded_speech: bool = True
    max_polls: Optional[int] = None
    agent_client: Any = None          # 테스트: FakeClient 주입(네트워크 없이 에이전트 경로 검증)
    print_fn: Callable[[str], None] = field(default=lambda s: print(s, flush=True))


@dataclass
class Feature:
    """자기 점검 한 줄."""

    name: str
    on: bool
    detail: str

    def line(self) -> str:
        """자기 점검 출력 한 줄."""
        return f"  [{'ON ' if self.on else 'OFF'}] {self.name}: {self.detail}"


# ─────────────────────────────── 교전 감지 ───────────────────────────────
class FightDetector:
    """교전 중 여부 [Hypothesis — 휴리스틱, 실게임 보정 전].

    신호(하나라도 있으면 ``hold`` 초 동안 교전으로 본다):
      · 내 체력이 ``window`` 초 안에 최대 체력의 ``hp_drop_frac`` 이상 줄었다.
      · 최근 ``kill_window`` 초 안에 ChampionKill 이벤트가 있었고 처치자/희생자가 나 또는 아군 원딜·서폿.
    가정: 피격·킬 이벤트가 교전의 좋은 대리 지표다(포킹 한 대로도 켜질 수 있음 — 그래도 말을 미루는 쪽이 안전).
    """

    def __init__(self, hp_drop_frac: float = 0.15, window: float = 3.0, hold: float = 6.0,
                 kill_window: float = 6.0):
        self.hp_drop_frac = hp_drop_frac
        self.window = window
        self.hold = hold
        self.kill_window = kill_window
        self._hp: list = []
        self._until = -1.0

    def update(self, state) -> bool:
        """상태 하나로 갱신하고 교전 여부를 돌려준다."""
        t = float(state.game_time)
        if self._hp and t + 5 < self._hp[-1][0]:      # 새 게임
            self._hp.clear()
            self._until = -1.0
        me = state.me
        mp0 = state.me_player()
        if (mp0 is not None and mp0.is_dead) or (me is not None and me.max_health > 0 and me.current_health <= 0):
            # 죽어 있는 동안은 교전이 아니다(부활 대기 = 상점·브리핑 시간). 체력 기록도 끊는다.
            self._hp.clear()
            self._until = -1.0
            return False
        if me is not None and me.max_health > 0:
            self._hp.append((t, me.current_health, me.max_health))
            self._hp = [h for h in self._hp if t - h[0] <= self.window]
            hi = max(h[1] for h in self._hp)
            if hi - me.current_health >= self.hp_drop_frac * me.max_health:
                self._until = t + self.hold
        mp = state.me_player()
        names = set()
        if mp is not None:
            names.add(mp.riot_id.split("#")[0])
        for e in state.events_named("ChampionKill"):
            if t - e.time <= self.kill_window and e.time <= t:
                k = str(e.data.get("KillerName", "")).split("#")[0]
                v = str(e.data.get("VictimName", "")).split("#")[0]
                if not names or k in names or v in names:
                    self._until = max(self._until, e.time + self.hold)
        return t < self._until


# ─────────────────────────────── 모듈 탐색 ───────────────────────────────
def _probe_config(path: Optional[str]):
    """coach.config.load_config → (Config|None, Feature)."""
    try:
        from coach.config import load_config
        cfg = load_config(user_path=path)
        return cfg, Feature("설정", True, ", ".join(Path(s).name for s in cfg.sources))
    except Exception as e:
        return None, Feature("설정", False, f"coach.config 로드 실패({type(e).__name__}: {e}) — 기본값 사용")


def _cfg_get(cfg, dotted: str, default=None):
    """설정이 없어도 안전한 점 표기 조회."""
    if cfg is None:
        return default
    try:
        return cfg.get(dotted, default)
    except Exception:
        return default


def _probe_static(cfg):
    """StaticData 로드(커밋된 스냅샷 우선) + 패치 불일치 경고 → (StaticData|None, Feature)."""
    try:
        from coach.data.static import StaticData
        sd = StaticData.load(version=str(_cfg_get(cfg, "data.version", "latest")),
                             lang=str(_cfg_get(cfg, "data.lang", "ko_KR")))
        warn = None
        try:
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                warn = sd.warn_if_stale()
        except Exception:
            pass
        detail = f"패치 {getattr(sd, 'version', '?')}" + (f" — 경고: {warn}" if warn else "")
        return sd, Feature("정적 데이터", True, detail)
    except Exception as e:
        return None, Feature("정적 데이터", False, f"{type(e).__name__}: {e}")


def _probe_timers(cfg):
    """GameTimers + timings dict → (timers|None, timings|None, Feature)."""
    try:
        from coach.config import load_timings
        from coach.live.timers import GameTimers
        tpath = None
        try:
            tpath = cfg.rules.timings_path if cfg is not None else None
        except Exception:
            pass
        timings = load_timings(tpath)
        t = GameTimers(timings)
        pv = timings.get("patch_verified", False)
        return t, timings, Feature("타이머", True, "웨이브/오브젝트" + ("" if pv else " [Hypothesis: 패치 미검증 수치]"))
    except Exception as e:
        return None, None, Feature("타이머", False, f"{type(e).__name__}: {e}")


def _probe_spells(timings, sd):
    """SummonerSpellTracker → (tracker|None, Feature)."""
    try:
        from coach.live.spells import SummonerSpellTracker
        return SummonerSpellTracker(timings, static_data=sd), Feature("소환사 주문 추적", True, "텍스트/음성 명령")
    except Exception as e:
        return None, Feature("소환사 주문 추적", False, f"{type(e).__name__}: {e}")


def _probe_rules(cfg, timers, spells):
    """규칙 엔진(coach.live.rules.RuleEngine: on_state / list_rules / propose_change / apply_change)."""
    try:
        from coach.live.rules import RuleEngine
    except Exception as e:
        return None, Feature("규칙 엔진", False, f"coach.live.rules 없음({type(e).__name__}: {e})")
    try:
        path = backup = None
        if cfg is not None:
            path, backup = cfg.rules.path, cfg.rules.backup_dir
        eng = RuleEngine(path, backup_dir=backup, timers=timers, spells=spells)
        n = len(eng.rules)
        errs = len(getattr(eng, "load_errors", []) or [])
        detail = f"규칙 {n}개 ({eng.path})" + (f", 로드 오류 {errs}건 — /rules 로 확인" if errs else "")
        return eng, Feature("규칙 엔진", True, detail)
    except Exception as e:
        return None, Feature("규칙 엔진", False, f"생성 실패({type(e).__name__}: {e})")


def _probe_reco(cfg, sd, opts):
    """추천 워커(coach.reco.worker.RecoWorker: 별도 프로세스, submit(RecoInput) / latest()).

    반환 (worker|None, get_fn|None, feature). GameState → RecoInput 변환은 ``CoachApp._feed_reco``.
    """
    if getattr(opts, "no_reco", False):
        return None, None, Feature("아이템 추천", False, "--no-reco")
    if sd is None:
        return None, None, Feature("아이템 추천", False, "정적 데이터 없음(아이템 id 매핑 불가)")
    try:
        from coach.reco.worker import RecoWorker
        import coach.reco.recommender  # noqa: F401  (input_from_state 존재 확인)
    except Exception as e:
        return None, None, Feature("아이템 추천", False, f"coach.reco 로드 실패({type(e).__name__}: {e})")
    try:
        rcfg = dict(_cfg_get(cfg, "reco", {}) or {})
        w = RecoWorker(config=rcfg)

        def get():
            r = w.latest()
            if r is None or getattr(r, "error", None):
                return []
            return list(r.recommendations or [])
        return w, get, Feature("아이템 추천", True, "백그라운드 프로세스(낮은 우선순위)")
    except Exception as e:
        return None, None, Feature("아이템 추천", False, f"생성 실패({type(e).__name__}: {e})")


def _probe_threat(sd):
    """킬각(coach.threat.api.threat_fn: (state, player, sd) -> dict) [Experimental]."""
    try:
        from coach.threat.api import threat_fn, threat_summary
    except Exception as e:
        return None, None, Feature("킬각", False, f"coach.threat.api 없음({type(e).__name__})")

    def fn(state, player):
        return threat_fn(state, player, sd)

    def summ(state):
        s = threat_summary(state, sd)
        return {k: s.get(k) for k in ("most_dangerous_enemy", "enemy_combo_pct_max", "danger_count")
                if s.get(k) is not None} or None
    return fn, summ, Feature("킬각", True, "내 버스트(엔진) + 적 버스트 [Experimental]")


def _probe_vision(cfg, opts):
    """미니맵 워커(coach.vision.worker.VisionWorker) — 선택 기능, Windows/macOS 캡처 [Experimental].

    macOS 는 화면 기록 권한까지 미리 확인해(`capture_support`) 꺼진 이유를 자기 점검에 한국어로 보여 주고,
    게임 창이 이미 떠 있으면 ROI 계산 해상도를 설정값 대신 **창의 실제 픽셀 크기**(Retina 배율 반영)로 쓴다.
    """
    if opts.no_vision:
        return None, None, Feature("미니맵", False, "--no-vision")
    if not bool(_cfg_get(cfg, "vision.enabled", False)):
        return None, None, Feature("미니맵", False, "설정 vision.enabled=false [Experimental]")
    try:
        from coach.vision.capture import capture_support
        ok, why = capture_support()
    except Exception as e:
        ok, why = False, f"coach.vision.capture 없음({type(e).__name__})"
    if not ok:
        return None, None, Feature("미니맵", False, why)
    try:
        from coach.vision.assets import AssetStore
        from coach.vision.capture import ScreenMinimapSource, find_game_window, resolve_minimap_rect
        from coach.vision.minimap import MinimapDetector
        from coach.vision.tracker import MinimapTracker
        from coach.vision.worker import VisionWorker
        w, h = (list(_cfg_get(cfg, "vision.resolution", [1920, 1080]) or [1920, 1080]) + [1080])[:2]
        res_note = ""
        if sys.platform == "darwin":
            win = find_game_window()
            if win is not None:
                w, h = win[2], win[3]
                res_note = f", 창 {w}x{h}px"
            else:
                res_note = f", 게임 창 못 찾음 → 설정 해상도 {w}x{h}"
        rect = resolve_minimap_rect(int(w), int(h))
        fps = float(_cfg_get(cfg, "vision.fps", 2.0) or 2.0)
        worker = VisionWorker(ScreenMinimapSource(rect), MinimapDetector(AssetStore()), MinimapTracker(),
                              interval=1.0 / max(0.5, fps))

        def get():
            t = worker.game_time()
            v = worker.tracker.variables(t)
            return {k: x for k, x in v.items() if x not in (None, [], 0)} or None
        return worker, get, Feature("미니맵", True, f"[Experimental] 보정 전, {fps:g} fps, {why}{res_note}")
    except Exception as e:
        return None, None, Feature("미니맵", False, f"{type(e).__name__}: {e}")


# ─────────────────────────────── 앱 ───────────────────────────────
class CoachApp:
    """코치 앱. ``build()`` → 자기 점검 출력 → ``run()``(블로킹) → ``shutdown()``."""

    def __init__(self, opts: AppOptions):
        self.opts = opts
        self.print = opts.print_fn
        self.features: list = []
        self.stop_event = threading.Event()
        self.cfg = None
        self.sd = None
        self.hub: Optional[CoachHub] = None
        self.speech: Optional[SpeechQueue] = None
        self.agent = None
        self.commands = None
        self.rules = None
        self.reco_worker = None
        self.vision_worker = None
        self.subscribers: list = []
        self.fight = FightDetector()
        self.src = None
        self.recorder = None
        self._console = None
        self._ptt = None
        self.states_seen = 0
        self.alerts_pushed = 0
        self._agent_n = 0
        self._champ_checked = False
        self._resolver = None
        self._purchase_times: dict = {}
        self._reco_disabled = False
        self._threat_summary = None      # (state) -> dict | None, 규칙 변수용(스로틀)
        self._threat_at = -1e9
        self._threat_vars: dict = {}

    # ── 구성 ──
    def build(self) -> list:
        """모든 구성요소를 만들고 자기 점검 줄 리스트를 돌려준다."""
        F = self.features
        self.cfg, f = _probe_config(self.opts.config_path)
        F.append(f)
        self.sd, f = _probe_static(self.cfg)
        F.append(f)
        if self.sd is not None:
            sd = self.sd

            def _res(name):
                c = sd.champion_by_display_name(name)
                return c.key if c is not None else None
            self._resolver = _res
        timers, timings, f = _probe_timers(self.cfg)
        F.append(f)
        spells, f = _probe_spells(timings, self.sd)
        F.append(f)
        self.vision_worker, vision_get, fv = _probe_vision(self.cfg, self.opts)
        self.rules, f = _probe_rules(self.cfg, timers, spells)
        F.append(f)
        self.reco_worker, reco_get, f = _probe_reco(self.cfg, self.sd, self.opts)
        F.append(f)
        threat_fn, threat_summ, f = _probe_threat(self.sd)
        self._threat_summary = threat_summ
        F.append(f)
        F.append(fv)
        self.hub = CoachHub(timers=timers, spells=spells, rules=self.rules, reco_get=reco_get,
                            reco_request=None, threat_fn=threat_fn, threat_get=threat_summ, vision_get=vision_get,
                            static=self.sd, dry_run_replay=self.opts.replay_path)
        self.subscribers = [s for s in (timers, spells, self.rules) if s is not None and hasattr(s, "on_state")]

        tts_cfg = {"enabled": bool(_cfg_get(self.cfg, "voice.tts", True)),
                   "engine": str(_cfg_get(self.cfg, "voice.tts_engine", "auto") or "auto")}
        for src, dst in (("voice.tts_voice", "voice"), ("voice.tts_rate", "rate")):
            v = _cfg_get(self.cfg, src, None)
            if v not in (None, ""):          # 지정했을 때만 넘긴다(없으면 엔진별 기본값 유지)
                tts_cfg[dst] = v
        sink, why = make_sink(self.opts.text_only, tts_cfg, print_fn=self.print)
        F.append(Feature("출력", True, why))
        self.speech = SpeechQueue(sink, now_fn=self.hub.game_time)

        if self.opts.no_llm:
            F.append(Feature("LLM 코치", False, "--no-llm"))
        else:
            from coach.agent.coach_agent import CoachAgent
            acfg = dict(_cfg_get(self.cfg, "agent", {}) or {})
            self.agent = CoachAgent(self.hub, self._agent_say, config=acfg, client=self.opts.agent_client,
                                    log=lambda m: self.print(f"[agent] {m}"))
            if self.agent.enabled:
                F.append(Feature("LLM 코치", True,
                                 f"{self.agent.cfg['model']} effort={self.agent.cfg['effort']}, "
                                 f"게임당 {self.agent.cfg['calls_per_game']}회"))
            else:
                F.append(Feature("LLM 코치", False, self.agent.disabled_reason or "?"))
                self.agent = None

        from coach.io.commands import Commands
        self.commands = Commands(self.hub, self.agent, self.speech, on_quit=self.stop,
                                 status_fn=self.status_lines, say=None)
        self._build_inputs()
        self._build_source()
        return self.status_lines()

    def _build_inputs(self) -> None:
        """콘솔 입력 스레드 + (설정 시) 푸시투토크/승인 핫키."""
        if self.opts.no_input:
            self.features.append(Feature("입력", False, "--no-input"))
            return
        from coach.io.input import ConsoleInput, PushToTalk
        self._console = ConsoleInput(self._on_line, on_eof=None)
        hotkey = str(_cfg_get(self.cfg, "voice.hotkey", "") or "")
        approve_key = str(_cfg_get(self.cfg, "voice.approve_hotkey", "") or "")
        detail = "콘솔 텍스트"
        if hotkey or approve_key:
            self._ptt = PushToTalk(
                hotkey, on_text=self._on_line,
                on_press_no_stt=(lambda: self._on_line("/shop")),
                approve_hotkey=approve_key, on_approve=lambda: self._on_line("/approve"),
                use_stt=bool(_cfg_get(self.cfg, "voice.stt", False)),
                log=self.print)
            ok, why = self._ptt.start()
            detail += f" + {why}" if ok else f" (핫키 꺼짐: {why})"
            if not ok:
                self._ptt = None
        self.features.append(Feature("입력", True, detail))

    def _build_source(self) -> None:
        """상태 소스: ReplaySource(--replay) 또는 LiveClient(--live), 녹화기(--record)."""
        if self.opts.mode == "replay":
            from coach.live.client import ReplaySource
            if not self.opts.replay_path:
                raise ValueError("--replay 에는 파일 경로가 필요합니다")
            self.src = ReplaySource(self.opts.replay_path, speed=self.opts.speed)
            self.features.append(Feature("상태 소스", True,
                                         f"리플레이 {Path(self.opts.replay_path).name} ×{self.opts.speed} "
                                         f"({len(self.src)} 스냅샷)"))
            if self.opts.record_path:
                from coach.live.recorder import Recorder
                self.recorder = Recorder(self.opts.record_path)
        else:
            from coach.live.client import LiveClient
            rec = None
            if self.opts.record_path:
                from coach.live.recorder import Recorder
                rec = self.recorder = Recorder(self.opts.record_path)
            if self.cfg is not None:
                self.src = LiveClient.from_config(self.cfg, recorder=rec)
            else:
                self.src = LiveClient(recorder=rec)
            self.features.append(Feature("상태 소스", True, f"Live Client API {self.src.base_url}"
                                         + (f", 녹화 → {self.opts.record_path}" if rec else "")))

    def status_lines(self) -> list:
        """자기 점검 줄."""
        return ["코치 자기 점검:"] + [f.line() for f in self.features]

    # ── 출력 ──
    def _agent_say(self, sentence: str, trigger) -> None:
        """에이전트 문장 → Alert(source="agent") → 발화 큐."""
        from coach.live.state import Alert
        self._agent_n += 1
        ttl = 30.0 if not trigger.auto else 20.0
        a = Alert(key=f"agent:{self._agent_n}", text=sentence, priority=2 if not trigger.auto else 3,
                  created_at=self.hub.game_time(), ttl=ttl, source="agent", dedupe_window=0.0)
        self.speech.push(a)
        if not self.opts.threaded_speech:
            self.speech.speak_pending()

    def _on_line(self, line: str) -> None:
        """입력 한 줄(콘솔·STT) 처리."""
        for out in self.commands.handle(line):
            self.print(out)

    # ── 상태 처리 ──
    def on_data(self, data: dict) -> None:
        """폴 결과 하나 처리(폴링 스레드). 예외는 삼키고 로그만(루프 유지)."""
        try:
            from coach.live.state import parse_allgamedata
            state = parse_allgamedata(data, champion_resolver=self._resolver)
        except Exception as e:
            self.print(f"[app] parse error: {type(e).__name__}: {e}")
            return
        if self.recorder is not None and self.opts.mode == "replay":
            self.recorder.record(data)
        self.on_state(state)

    def on_state(self, state) -> None:
        """GameState 하나를 모든 구독자·생산자에 전달."""
        self.states_seen += 1
        self.hub.set_state(state)
        self._check_champion(state)
        in_fight = self.fight.update(state) or bool(self.hub.flags.get("fight_manual"))
        if in_fight != self.speech.in_fight:
            self.speech.set_in_fight(in_fight)
        self.hub.flags["fight"] = in_fight
        vis = self.hub.vision() if self.vision_worker is not None else None
        extra = self._rule_extra(state, vis)
        for sub in self.subscribers:
            try:
                if sub is self.rules:
                    alerts = sub.on_state(state, extra=extra) or []
                else:
                    alerts = sub.on_state(state) or []
            except Exception as e:
                self.print(f"[app] {type(sub).__name__}.on_state error: {type(e).__name__}: {e}")
                continue
            for a in alerts:
                if self.speech.push(a):
                    self.alerts_pushed += 1
        if self.vision_worker is not None:
            try:
                self.vision_worker.set_state(state)
            except Exception:
                pass
            for a in self._drain_vision_alerts():
                if self.speech.push(a):
                    self.alerts_pushed += 1
        if self.reco_worker is not None:
            self._feed_reco(state)
        if self.agent is not None:
            try:
                self.agent.on_state(state)
            except Exception as e:
                self.print(f"[app] agent.on_state error: {e}")
        if not self.opts.threaded_speech:
            self.speech.speak_pending()

    #: 킬각 요약(적 콤보 근사)을 다시 계산하는 최소 간격(게임 초). 산술만이라 가볍지만 매 폴은 낭비다.
    THREAT_INTERVAL = 5.0

    def _rule_extra(self, state, vis) -> dict:
        """규칙 엔진에 넘길 extra 변수: vision(있으면) + reco 최신 결과 + 킬각 요약(스로틀).

        각 제공자가 없거나 실패해도 해당 변수는 기본값(None/False)으로 남고 규칙은 거짓으로 평가된다.
        """
        extra: dict = dict(vis) if isinstance(vis, dict) else {}
        try:
            from coach.reco.variables import rule_variables
            recs = []
            if self.reco_worker is not None and not self._reco_disabled:
                r = self.reco_worker.latest()
                if r is not None and not getattr(r, "error", None):
                    recs = list(r.recommendations or [])
            gold = state.me.current_gold if state.me is not None else None
            extra.update(rule_variables(recs, gold))
        except Exception as e:
            self.print(f"[app] reco 변수 오류: {type(e).__name__}: {e}")
        if self._threat_summary is not None and state.me is not None:
            t = float(state.game_time)
            if t - self._threat_at >= self.THREAT_INTERVAL or t < self._threat_at:
                self._threat_at = t
                try:
                    s = self._threat_summary(state) or {}
                    self._threat_vars = {
                        "most_dangerous_enemy": s.get("most_dangerous_enemy"),
                        "enemy_combo_pct_max": s.get("enemy_combo_pct_max"),
                        "enemy_danger_count": s.get("danger_count"),
                    }
                except Exception:
                    self._threat_vars = {}
            extra.update(self._threat_vars)
        return extra

    def _feed_reco(self, state) -> None:
        """GameState → RecoInput(coach.reco.recommender.input_from_state) → 워커 submit(digest 같으면 무시).

        구매 시각(윤탈 스택 추정용)은 아이템이 처음 보인 게임 시간으로 추정한다 [가정].
        미지원 챔피언·관전 모드면 조용히 건너뛴다(자기 점검에 표시).
        """
        if self._reco_disabled or state.me is None:
            return
        mp = state.me_player()
        if mp is None:
            return
        for it in mp.items:
            try:
                key = self.sd.adc_key(it.id)
            except Exception:
                key = None
            if key and key not in self._purchase_times:
                self._purchase_times[key] = float(state.game_time)
        try:
            from coach.reco.recommender import input_from_state
            inp = input_from_state(state, self.sd, purchase_times=self._purchase_times)
        except ValueError as e:      # UnsupportedChampion 포함(ValueError 하위)
            self._reco_disabled = True
            self.print(f"[app] 아이템 추천 끔: {e}")
            return
        except Exception as e:
            self.print(f"[app] reco input error: {type(e).__name__}: {e}")
            return
        try:
            self.reco_worker.submit(inp)
        except Exception as e:
            self.print(f"[app] reco submit error: {e}")

    def _drain_vision_alerts(self) -> list:
        """미니맵 워커 큐의 알림 dict → Alert. 스냅샷 항목은 버린다(최신값은 worker.latest()/tracker)."""
        q = getattr(self.vision_worker, "queue", None)
        if q is None:
            return []
        out = []
        try:
            from coach.vision.tracker import to_alert
        except Exception:
            return []
        while True:
            try:
                item = q.get_nowait()
            except Exception:
                return out
            if isinstance(item, dict) and item.get("type") == "alert":
                try:
                    out.append(to_alert(item["alert"]))
                except Exception:
                    pass

    def _check_champion(self, state) -> None:
        """첫 상태에서 내 챔피언 지원 여부 확인(미지원이면 한 번 알림)."""
        if self._champ_checked:
            return
        mp = state.me_player()
        if mp is None:
            return
        self._champ_checked = True
        try:
            from coach.reco.adapter import resolve_champion
            resolve_champion(mp.champion_key or mp.champion)
            self.features.append(Feature("챔피언", True, f"{mp.champion} 엔진 지원"))
        except ImportError:
            pass
        except Exception as e:
            msg = f"{mp.champion}: 엔진 미지원 — 아이템 추천/내 버스트는 [미지원] ({type(e).__name__})"
            self.features.append(Feature("챔피언", False, msg))
            self.print(f"[app] {msg}")

    # ── 실행 ──
    def run(self) -> int:
        """폴링 루프(블로킹). 리플레이는 끝나면 반환. 반환값 = 처리한 상태 수."""
        if self.opts.threaded_speech:
            self.speech.start()
        if self.agent is not None:
            self.agent.start()
        for w in (self.reco_worker, self.vision_worker):
            f = getattr(w, "start", None) if w is not None else None
            if callable(f):
                try:
                    f()
                except Exception as e:
                    self.print(f"[app] worker start error: {e}")
        if self._console is not None:
            self._console.start()
        interval = float(_cfg_get(self.cfg, "live.poll_interval", 0.5) or 0.5)
        try:
            kw = {"stop_event": self.stop_event, "max_polls": self.opts.max_polls}
            if self.opts.mode != "replay":
                kw["max_backoff"] = float(_cfg_get(self.cfg, "live.max_backoff", 5.0) or 5.0)
            self.src.poll(interval, self.on_data, **kw)
        except KeyboardInterrupt:
            self.print("\n중단 요청 — 종료합니다.")
        return self.states_seen

    def stop(self) -> None:
        """루프 정지 요청(입력 스레드·시그널에서)."""
        self.stop_event.set()

    def shutdown(self, drain_s: float = 2.0) -> None:
        """정리: 남은 발화·에이전트 응답을 잠깐 기다린 뒤 스레드·녹화·핫키 종료."""
        self.stop_event.set()
        if self.agent is not None:
            deadline = time.monotonic() + drain_s
            while (self.agent.busy or not self.agent._q.empty()) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.agent.stop()
        if self.speech is not None:
            if self.opts.threaded_speech:
                deadline = time.monotonic() + drain_s
                while self.speech.pending() and time.monotonic() < deadline:
                    time.sleep(0.05)
            else:
                self.speech.speak_pending()
            self.speech.stop()
        for w in (self.reco_worker, self.vision_worker):
            f = getattr(w, "stop", None) if w is not None else None
            if callable(f):
                try:
                    f()
                except Exception:
                    pass
        if self._ptt is not None:
            self._ptt.stop()
        if self.recorder is not None:
            try:
                self.recorder.close()
            except Exception:
                pass


def main(argv: Optional[list] = None) -> int:
    """CLI 진입점. 종료 코드 반환."""
    import argparse

    ap = argparse.ArgumentParser(prog="python -m coach", description="LoL 실시간 원딜 코치")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--live", action="store_true", help="실게임 Live Client API 폴링")
    g.add_argument("--replay", metavar="JSONL", help="녹화 파일 재생(.jsonl / .jsonl.gz)")
    ap.add_argument("--speed", type=float, default=1.0, help="재생 배속(0=대기 없이)")
    ap.add_argument("--record", metavar="OUT", help="폴 결과 녹화 파일(.jsonl[.gz])")
    ap.add_argument("--no-llm", action="store_true", help="LLM 코치 끄기")
    ap.add_argument("--no-vision", action="store_true", help="미니맵 인식 끄기")
    ap.add_argument("--no-reco", action="store_true", help="아이템 추천(백그라운드 엔진 계산) 끄기")
    ap.add_argument("--text-only", action="store_true", help="TTS 대신 콘솔 출력")
    ap.add_argument("--no-input", action="store_true", help="콘솔 입력 스레드 끄기")
    ap.add_argument("--config", metavar="YAML", help="사용자 설정 오버라이드 파일")
    a = ap.parse_args(argv)
    opts = AppOptions(mode="replay" if a.replay else "live", replay_path=a.replay, speed=a.speed,
                      record_path=a.record, no_llm=a.no_llm, no_vision=a.no_vision, text_only=a.text_only,
                      no_input=a.no_input, no_reco=a.no_reco, config_path=a.config)
    app = CoachApp(opts)
    try:
        for line in app.build():
            opts.print_fn(line)
    except Exception as e:
        opts.print_fn(f"시작 실패: {type(e).__name__}: {e}")
        return 2
    opts.print_fn("입력: 질문을 치거나 '적 원딜 플' 같은 명령, /help. 종료: /quit 또는 Ctrl+C")
    try:
        n = app.run()
    finally:
        app.shutdown()
    opts.print_fn(f"종료(상태 {n}개 처리, 알림 {app.alerts_pushed}개).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

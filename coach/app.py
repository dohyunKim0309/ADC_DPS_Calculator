"""코치 메인 앱 — 상태 폴링 → 구독자 → 발화 큐, 비동기 생산자(추천·미니맵·LLM), 입력, 자기 점검.

실행(저장소 루트에서)::

    python -m coach --live                       # 실게임(Live Client Data API 폴링)
    python -m coach --replay rec.jsonl.gz --speed 8
    python -m coach --live --record out.jsonl.gz # 폴 결과 녹화
    python -m coach --reset-usage                # LLM 비용 장부 초기화(코치를 끈 상태에서)
    옵션: --no-llm  --no-vision  --text-only  --config my.yaml  --no-input
          --no-overlay  --no-chat  --llm-model MODEL

오버레이 모드(스펙 docs/superpowers/specs/2026-12-14-coach-voice-overlay-design.md §6.1):
  · 오버레이가 켜지면(macOS + PyObjC, 설정 overlay.enabled, ``--no-overlay`` 아님) **메인 스레드 = AppKit 런루프**
    (``OverlayHost.start()``), 아래 폴링 루프(``run()``)는 워커 스레드에서 돈다(``run_with_overlay``). 0.5초마다
    메인 스레드 타이머가 ``overlay_state(hub)`` 를 밀어 넣고 보이기(게임 중 + 롤이 맨 앞, §6.7)를 정한다.
  · ``--live`` 는 LSUIElement 앱 묶음(``~/.lolcoach/LoLCoach.app``)으로 자기 자신을 다시 띄운다(게임 모드 감속 회피,
    §5 함정 4). 리플레이·테스트·``--no-overlay`` 는 묶음 없이 이 프로세스에서.
  · 오버레이가 꺼져 있으면 지금까지처럼 ``run()`` 이 메인 스레드에서 돈다(기존 테스트 경로).
  · 오버레이·PTT·채팅 쪽 예외는 삼키고 ``[overlay]``/``[voice]``/``[chat]`` 로그만 남긴다(음성 코치는 계속).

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

import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from coach.agent.tools import CoachHub
from coach.io.speech import SpeechQueue, make_sink

REPO_ROOT = Path(__file__).resolve().parents[1]

# ── 오버레이·음성·채팅 통합(Task 7) 상수 ──
OVERLAY_TICK_S = 0.5          # 오버레이 상태 갱신 주기(스펙 §6.1)
GAME_LIVE_STALE_S = 3.0       # 마지막 폴 성공 뒤 이만큼 응답이 없으면 '게임 없음'(로비·로딩·오류)으로 본다(§6.7)
SHOW_CACHE_S = 0.5            # PTT·채팅 스레드용 보이기 판정 캐시(맨 앞 앱 조회를 매번 하지 않게)
PERF_MIN_FPS = 30.0           # 웹 rAF fps 가 이보다 낮으면 로그(스펙 §11-4 60fps 확인)
PERF_GRACE_S = 6.0            # 숨김 → 보임 직후 perf 무시(웹 측정 창 5초에 rAF 가 멈춘 숨김 구간이 섞인다)
PERF_LOG_EVERY_S = 60.0       # 같은 패널의 느림 로그는 이 간격으로만(게임 중 콘솔 도배 방지)
ACK_TTL = 5.0                 # 받기·채팅 알림 TTL(게임 초)
# [Hypothesis] 채팅 타임스탬프는 게임 시계다(chat_ocr.chat_line_game_time). 지금 게임 시각보다 이 초 이내 과거인
# 줄만 반영한다 — 첫 폴이 화면에 남은 옛 줄을 다 내보내고, OCR 이 "13:50" 을 "3.50" 으로 읽을 수 있어서다.
CHAT_FRESH_S = 30.0
# 하한: '지금'은 마지막 폴 시각(최대 폴 간격만큼 과거)이고 타임스탬프는 초 단위라, 방금 찍힌 줄이 지금보다 조금 '미래'로
# 보일 수 있다 — 그 줄을 버리면 중복 제거 때문에 다시 오지 않는다. 이만큼 미래까지는 받는다(더 먼 미래 = OCR 오독, 버림).
CHAT_FUTURE_TOL_S = 2.0
# 이미 쿨 중인 주문은 채팅 복귀 시각이 지금 기록보다 이 초 넘게 늦을 때만 새 소식(다시 썼다)으로 말한다.
# 그보다 이르거나 이 안이면 같은 사용(내가 늦게 기록·OCR 재방출·타임스탬프 반올림) → 시각만 조용히 고친다(§6.9).
CHAT_SAME_TOL_S = 3.0
CHAT_ANNOUNCE_PRIORITY = 0    # 채팅 소식 발화 우선순위(계획 Task 7: 받기와 같이 0 — 팀원 주문 소식은 교전 중에 가장 중요)
WORKER_JOIN_S = 5.0           # 오버레이를 닫은 뒤 폴링 스레드를 기다리는 시간
RESET_USAGE_HINT = "초기화: 코치를 끈 뒤 python -m coach --reset-usage"
STT_FALLBACK_LINE = "음성 인식을 CPU 로 바꿨어요"


@dataclass
class AppOptions:
    """명령줄 옵션.

    mode: "live" | "replay". replay_path: 녹화 파일. speed: 재생 배속(0 = 대기 없이).
    record_path: 녹화 출력. no_llm/no_vision/text_only: 기능 끄기. no_input: 콘솔 입력 스레드 안 띄움(테스트·서비스).
    threaded_speech: False 면 발화 워커 스레드 대신 매 상태마다 동기로 말한다(테스트용 결정적 동작).
    max_polls: 폴 횟수 상한(테스트). print_fn: 콘솔 출력 함수.
    no_overlay / no_chat: 오버레이·채팅 읽기 끄기(CLI ``--no-overlay``/``--no-chat``).
    llm_model: 설정 agent.model 대신 쓸 모델(CLI ``--llm-model``, 예 "claude-haiku-5-5").
    usage_ledger: 비용 장부 주입(테스트). None 이면 설정 agent.max_usd_total 로 ``~/.lolcoach/usage.json`` 장부를
        만든다 — 단 ``agent_client`` 를 주입했으면(테스트 클라이언트) 실제 장부 파일을 건드리지 않게 장부 없이.
    stats_reco: 통계 추천기 주입(테스트 — ``ensure``/``recommendations`` 를 가진 가짜, 네트워크 없이). None 이면
        엔진 미지원 챔피언일 때 판마다 새 ``coach.reco.stats_fallback.StatsReco(sd)`` 를 만든다(주입값은 판이 바뀌어도
        같은 객체).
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
    no_overlay: bool = False
    no_chat: bool = False
    llm_model: Optional[str] = None
    usage_ledger: Any = None
    stats_reco: Any = None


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


def _cfg_user_set(cfg, dotted: str) -> bool:
    """사용자 오버라이드 파일(내장 default.yaml 말고)에 이 키를 직접 적었는지. 설정이 없거나 읽기 실패면 False.

    ``Config.sources`` 의 첫 항목은 내장 기본값, 나머지가 사용자 파일이다(``coach.config.load_config``).
    기본값과 같은 값을 적어도(예 stt_model: medium) '직접 정함'으로 본다.
    """
    if cfg is None:
        return False
    try:
        from coach.config import load_yaml
        for src in tuple(getattr(cfg, "sources", ()) or ())[1:]:
            cur: Any = load_yaml(src)
            for part in dotted.split("."):
                if not isinstance(cur, dict) or part not in cur:
                    break
                cur = cur[part]
            else:
                return True
    except Exception:
        return False
    return False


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

    반환 (worker|None, feature). GameState → RecoInput 변환은 ``CoachApp._feed_reco``, 추천 읽기는 모두
    ``CoachApp.recommendations``(허브 reco_get·규칙 변수 공통 — 엔진 미지원 챔피언이면 통계 추천, 2026-12-15).
    """
    if getattr(opts, "no_reco", False):
        return None, Feature("아이템 추천", False, "--no-reco")
    if sd is None:
        return None, Feature("아이템 추천", False, "정적 데이터 없음(아이템 id 매핑 불가)")
    try:
        from coach.reco.worker import RecoWorker
        import coach.reco.recommender  # noqa: F401  (input_from_state 존재 확인)
    except Exception as e:
        return None, Feature("아이템 추천", False, f"coach.reco 로드 실패({type(e).__name__}: {e})")
    try:
        rcfg = dict(_cfg_get(cfg, "reco", {}) or {})
        return RecoWorker(config=rcfg), Feature("아이템 추천", True, "백그라운드 프로세스(낮은 우선순위)")
    except Exception as e:
        return None, Feature("아이템 추천", False, f"생성 실패({type(e).__name__}: {e})")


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


def _tristate(v) -> Any:
    """설정 값 → ``"auto"`` | True | False. None·"auto" → "auto", 문자열 true/false 계열도 받는다."""
    if v is None or isinstance(v, bool):
        return "auto" if v is None else v
    s = str(v).strip().lower()
    if s == "auto":
        return "auto"
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off", ""):
        return False
    return bool(v)


def _overlay_decision(cfg, opts) -> tuple:
    """오버레이를 켤지 → (켬?, 사유 한 줄). 스펙 §6.1: 기본(auto) = macOS + PyObjC(Cocoa·Quartz·WebKit) 있으면 켬.

    auto 에서 배속 0 리플레이는 끈다 — 대기 없이 끝나 볼 틈이 없고, 테스트·CLI 스모크가 창을 띄우지 않게.
    """
    if getattr(opts, "no_overlay", False):
        return False, "--no-overlay"
    v = _tristate(_cfg_get(cfg, "overlay.enabled", "auto"))
    if v is False:
        return False, "설정 overlay.enabled=false"
    if v == "auto" and opts.mode == "replay" and float(opts.speed or 0) <= 0:
        return False, "리플레이 배속 0(대기 없이 끝남) — 볼 틈이 없어 띄우지 않음"
    try:
        from coach.overlay.host import OverlayHost
        ok, why = OverlayHost.available()
    except Exception as e:
        ok, why = False, f"coach.overlay 로드 실패({type(e).__name__}: {e})"
    return (True, "사용 가능") if ok else (False, why)


def _overlay_opacity(cfg) -> float:
    """설정 overlay.opacity(바탕 알파, 기본 0.8 — 시안 2차). 숫자가 아니면 0.8, 0.1~1.0 으로 자른다."""
    try:
        v = float(_cfg_get(cfg, "overlay.opacity", 0.8))
    except (TypeError, ValueError):
        return 0.8
    return min(1.0, max(0.1, v))


def ptt_block_reason(mode: str, game_live: bool, frontmost: Optional[str]) -> str:
    """마우스 PTT·오버레이가 꺼진 이유(스펙 §6.7 ``should_show`` 와 같은 조건, 로그용). 켜져 있으면 "".

    mode: "replay" 면 항상 켜짐. game_live: Live Client 가 게임 진행 중으로 응답하는가. frontmost: 맨 앞 앱 이름.
    """
    if mode == "replay":
        return ""
    if not game_live:
        return "게임 아님(Live Client 응답 없음)"
    if "league of legends" not in (frontmost or "").lower():
        return f"롤이 맨 앞 아님(맨 앞: {frontmost or '알 수 없음'})"
    return ""


def _in_bundle(environ=None) -> bool:
    """지금 앱 묶음 안에서 도는가(``coach.overlay.bundle.in_bundle``). 모듈을 못 읽으면 False."""
    try:
        from coach.overlay.bundle import in_bundle
        return in_bundle(environ)
    except Exception:
        return False


class AppHub(CoachHub):
    """CoachHub + LLM 요약에서 음성 입력 내부 플래그를 뺀다(task-7 결정).

    ``Commands`` 가 ``hub.flags`` 에 쓰는 ``pending_confirm``(되묻기 대기)·``quiet_until``("조용히" 끝 시각)은 앱
    내부 상태라 LLM 상태 요약(``summary()["flags"]``)에 넣지 않는다. 허브의 flags 자체는 그대로 둔다.
    [제안] 같은 필터를 ``CoachHub.summary`` 에 두는 편이 자연스럽다(tools.py 는 이 작업 소유가 아니라 여기 둠).
    """

    SUMMARY_HIDDEN_FLAGS = ("pending_confirm", "quiet_until")

    def summary(self, *args, **kw) -> dict:
        """``CoachHub.summary`` 결과에서 숨길 플래그를 뺀 사본 flags 로 바꾼다(남는 게 없으면 flags 키 삭제)."""
        s = super().summary(*args, **kw)
        flags = s.get("flags") if isinstance(s, dict) else None
        if isinstance(flags, dict):
            kept = {k: v for k, v in list(flags.items()) if k not in self.SUMMARY_HIDDEN_FLAGS}
            if kept:
                s["flags"] = kept
            else:
                s.pop("flags", None)
        return s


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
        self.stats_reco = None           # 엔진 미지원 챔피언의 통계 추천기(StatsReco) — 통계 모드에서만
        self._stats_mode = False         # True 면 recommendations() 가 엔진 워커 대신 stats_reco 를 읽는다
        self._reco_off_line = None       # 추천을 못 낼 때 빈 목록 대신 낼 [미지원] 한 줄(이유) — 이번 판만
        self._champ_feature: Optional[Feature] = None   # 자기 점검 '챔피언' 줄(판이 바뀌면 지우고 새로)
        self._game_time: Optional[float] = None         # 새 게임 감지(_maybe_new_game): 직전 게임 시간
        self._game_champ: Optional[str] = None          # 〃 직전 내 챔피언 키
        self._threat_summary = None      # (state) -> dict | None, 규칙 변수용(스로틀)
        self._threat_at = -1e9
        self._threat_vars: dict = {}
        # ── 오버레이·음성·채팅·비용 장부(Task 7) ──
        self.overlay_enabled = False     # build() 가 정한다. main() 이 True 면 run_with_overlay()
        self._overlay_opacity = 0.8
        self._host = None                # 오버레이 호스트(run_with_overlay 동안)
        self._icon_base = ""
        self._overlay_visible = False
        self._visible_since = 0.0
        self._perf_logged: dict = {}     # 패널 → 마지막 느림 로그 시각(monotonic)
        self._show_cache = (-1e9, False)  # (monotonic, 보이기) — PTT·채팅 스레드용
        self._last_data_at: Optional[float] = None   # 마지막 폴 성공 시각(monotonic) → game_live
        self._replay_sleep: Optional[Callable[[float], Any]] = None   # 오버레이 모드: 종료 신호로 깨는 대기
        self.chat = None                 # ChatReader(채팅 읽기)
        self.ledger = None               # UsageLedger(비용 장부)
        self._ledger_feature: Optional[Feature] = None
        self._notice: Optional[dict] = None   # 오버레이 알림 줄에 올릴 앱 공지({"text","at"}) — 비용 상한 등
        self._cap_noted = False
        self._alert_n = 0
        self._alert_lock = threading.Lock()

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
        self.reco_worker, f = _probe_reco(self.cfg, self.sd, self.opts)
        F.append(f)
        reco_get = self.recommendations if self.reco_worker is not None else None   # 추천 읽기는 이 접근자 하나로
        threat_fn, threat_summ, f = _probe_threat(self.sd)
        self._threat_summary = threat_summ
        F.append(f)
        F.append(fv)
        self.hub = AppHub(timers=timers, spells=spells, rules=self.rules, reco_get=reco_get,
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
        self.speech = SpeechQueue(sink, now_fn=self.hub.game_time, log=lambda m: self.print(f"[speech] {m}"))

        if self.opts.no_llm:
            F.append(Feature("LLM 코치", False, "--no-llm"))
        else:
            from coach.agent.coach_agent import CAP_REASON, CoachAgent
            acfg = dict(_cfg_get(self.cfg, "agent", {}) or {})
            if self.opts.llm_model:
                acfg["model"] = str(self.opts.llm_model)
            self.ledger = self._make_ledger(acfg)
            self.agent = CoachAgent(self.hub, self._agent_say, config=acfg, client=self.opts.agent_client,
                                    log=lambda m: self.print(f"[agent] {m}"), ledger=self.ledger,
                                    timing_log=lambda m: self.print(f"[agent] {m}"))
            if self.agent.enabled:
                F.append(Feature("LLM 코치", True,
                                 f"{self.agent.cfg['model']} effort={self.agent.cfg['effort']}, "
                                 f"게임당 {self.agent.cfg['calls_per_game']}회"))
            else:
                reason = self.agent.disabled_reason or "?"
                F.append(Feature("LLM 코치", False, reason))
                self.agent = None
                if reason == CAP_REASON:
                    self._note_cap()
        self._ledger_feature = Feature("비용 장부", False, "")
        F.append(self._ledger_feature)

        from coach.io.commands import NO_LLM_CAP_REPLY, Commands
        self.commands = Commands(self.hub, self.agent, self.speech, on_quit=self.stop,
                                 status_fn=self.status_lines, say=None, ack=self._ack)
        if self._cap_noted:                      # 시작 때 이미 비용 상한 → 질문에 "꺼져 있어요" 대신 상한이라고 말한다
            self.commands.no_llm_reply = NO_LLM_CAP_REPLY
        self._build_inputs()
        self._build_overlay_feature()
        self._build_chat()
        self._build_source()
        return self.status_lines()

    def _make_ledger(self, acfg: dict):
        """비용 장부(스펙 §6.6): 주입값 → 그대로, 테스트 클라이언트 주입 → None(실제 파일 보호), 아니면
        ``UsageLedger(cap_usd=agent.max_usd_total)``(기본 10달러, 파일 ``~/.lolcoach/usage.json``). 실패하면 None."""
        if self.opts.usage_ledger is not None:
            return self.opts.usage_ledger
        if self.opts.agent_client is not None:
            return None
        try:
            from coach.agent.usage_ledger import UsageLedger
            cap = acfg.get("max_usd_total", 10.0)
            return UsageLedger(cap_usd=10.0 if cap is None else float(cap))
        except Exception as e:
            self.print(f"[agent] 비용 장부를 만들지 못했습니다({type(e).__name__}: {e}) — 비용을 세지 않습니다")
            return None

    def _refresh_ledger_feature(self) -> None:
        """자기 점검의 '비용 장부' 줄을 지금 누적액으로 갱신(상한 알림이 교전·TTL 로 묻혀도 /status 로 보이게)."""
        f = self._ledger_feature
        if f is None:
            return
        led = self.ledger
        if led is None:
            f.on, f.detail = False, ("쓰지 않음(LLM 꺼짐)" if self.opts.no_llm or self.agent is None
                                     else "쓰지 않음(테스트 클라이언트)")
            return
        try:
            total, cap = float(led.total), float(led.cap_usd)
            where = str(led.path).replace(str(Path.home()), "~", 1)
        except Exception as e:
            f.on, f.detail = False, f"읽기 실패({type(e).__name__})"
            return
        if total >= cap:
            f.on, f.detail = False, f"상한 도달 — 누적 ${total:.2f} ≥ ${cap:g}, LLM 꺼짐 ({where}). {RESET_USAGE_HINT}"
        else:
            f.on, f.detail = True, f"누적 ${total:.2f} / 상한 ${cap:g} ({where}). {RESET_USAGE_HINT}"

    def _note_cap(self) -> None:
        """비용 상한 도달을 한 번 알린다: 콘솔 + 오버레이 알림 줄(발화는 교전 억제·TTL 로 묻힐 수 있다)."""
        if self._cap_noted:
            return
        self._cap_noted = True
        cap = getattr(self.ledger, "cap_usd", None)
        text = f"LLM 비용 상한{'' if cap is None else f' {cap:g}달러'} 도달 — 코치 답변 꺼짐"
        self._notice = {"text": text, "at": self.hub.game_time() if self.hub is not None else 0.0}
        for f in self.features:                 # 실행 중 상한 도달이면 /status 의 LLM 줄도 꺼짐으로
            if f.name == "LLM 코치" and f.on:
                from coach.agent.coach_agent import CAP_REASON
                f.on, f.detail = False, CAP_REASON
        self.print(f"[agent] {text}. {RESET_USAGE_HINT}")

    def _build_overlay_feature(self) -> None:
        """오버레이를 켤지 정하고 자기 점검 줄을 단다(실제 창은 ``run_with_overlay`` 가 띄운다)."""
        on, why = _overlay_decision(self.cfg, self.opts)
        self.overlay_enabled = on
        self._overlay_opacity = _overlay_opacity(self.cfg)
        if not on:
            self.features.append(Feature("오버레이", False, why))
            return
        if self.opts.mode == "replay":
            where = "리플레이 — 롤 없이 항상 표시"
        elif _in_bundle():
            where = "앱 묶음 실행, 게임 중·롤이 맨 앞일 때만 표시"
        else:
            where = "이 프로세스에서 직접(롤이 맨 앞이면 게임 모드로 감속될 수 있음), 게임 중·롤이 맨 앞일 때만 표시"
        self.features.append(Feature("오버레이", True, f"투명도 {self._overlay_opacity:.2f}, {where}"))

    def _build_chat(self) -> None:
        """채팅 읽기(스펙 §6.9, [Experimental]): ChatReader 를 만든다(시작은 ``run()``).

        auto = 실게임(--live) + macOS Vision·화면 기록 권한이 있을 때. 리플레이는 롤 화면이 없어 auto 에서 끈다
        (true 로 켜면 리플레이에서도 바탕화면의 그 영역을 읽는다). 캡처는 ``_should_show()`` 일 때만(§6.7).
        실게임 + macOS 면 시작 때 화면 기록 권한을 확인하고 없으면 한 번 요청한다(``request_mac_screen_recording`` —
        캡처가 게임 중에만 돌아 대화상자가 게임 위에 뜨지 않게). 요청했으면 이번 실행은 끄고 '허용 뒤 다시 켜기'를 찍는다.
        리플레이는 캡처가 시작 즉시 돌아 대화상자가 어차피 게임 전에 뜨므로 요청하지 않는다.
        """
        name = "채팅 읽기"
        if self.opts.no_chat:
            self.features.append(Feature(name, False, "--no-chat"))
            return
        v = _tristate(_cfg_get(self.cfg, "chat.enabled", "auto"))
        if v is False:
            self.features.append(Feature(name, False, "설정 chat.enabled=false"))
            return
        if v == "auto" and self.opts.mode == "replay":
            self.features.append(Feature(name, False, "리플레이(롤 채팅 화면 없음) — 켜려면 chat.enabled: true"))
            return
        try:
            from coach.vision import chat_ocr
            granted = ""
            if self.opts.mode == "live" and sys.platform == "darwin":
                vok, vwhy = chat_ocr.vision_support()
                if not vok:                     # 문자 인식이 안 되면 화면 기록 권한을 물을 이유가 없다
                    self.features.append(Feature(name, False, vwhy))
                    return
                from coach.vision.capture import request_mac_screen_recording
                sok, swhy = request_mac_screen_recording()
                if not sok:
                    self.features.append(Feature(name, False, swhy))
                    return
                granted = f"{swhy}, "
            ok, why = chat_ocr.available()
            if not ok:
                self.features.append(Feature(name, False, why))
                return
            why = granted + why
            region = _cfg_get(self.cfg, "chat.region", None) or chat_ocr.DEFAULT_CHAT_REGION
            interval = float(_cfg_get(self.cfg, "chat.interval", 1.0) or 1.0)
            self.chat = chat_ocr.ChatReader(region, self.on_chat_line, interval=interval,
                                            enabled_fn=self._should_show)
        except Exception as e:
            self.chat = None
            self.features.append(Feature(name, False, f"{type(e).__name__}: {e}"))
            return
        r = self.chat.region
        self.features.append(Feature(
            name, True, f"[Experimental] 영역 ({r[0]}, {r[1]}, {r[2]}, {r[3]}), {interval:g}초마다, 게임 중·롤이 맨 앞일 "
                        f"때만 — [Hypothesis] 타임스탬프 켬 + 게임 시각 {CHAT_FRESH_S:g}초 이내 줄만, {why}"))

    def _build_inputs(self) -> None:
        """콘솔 입력 스레드 + (설정 시) 푸시투토크/승인 핫키."""
        if self.opts.no_input:
            self.features.append(Feature("입력", False, "--no-input"))
            return
        from coach.io.input import ConsoleInput
        # 앱 묶음 안에서는 콘솔 EOF(터미널이 닫힘·Ctrl+D)에 멈춘다 — Dock·메뉴가 없는(LSUIElement) 코치가 오버레이·
        # 마우스 탭·마이크를 쥔 채 남지 않게. 밖(터미널 직접 실행)은 기존대로 EOF 를 무시한다.
        self._console = ConsoleInput(self._on_line, on_eof=self.stop if _in_bundle() else None)
        hotkey = str(_cfg_get(self.cfg, "voice.hotkey", "") or "")
        approve_key = str(_cfg_get(self.cfg, "voice.approve_hotkey", "") or "")
        ptt = str(_cfg_get(self.cfg, "voice.ptt", "") or "").strip()
        detail = "콘솔 텍스트"
        if hotkey or approve_key or ptt:
            ok, why = self._start_ptt(hotkey, approve_key, ptt)
            detail += f" + {why}" if ok else f" (핫키 꺼짐: {why})"
        self.features.append(Feature("입력", True, detail))

    def _stt_wanted(self) -> bool:
        """설정 voice.stt: auto = faster-whisper·sounddevice 가 다 있으면 켬(스펙 §6.5), true/false 는 그대로."""
        v = _tristate(_cfg_get(self.cfg, "voice.stt", False))
        if v != "auto":
            return bool(v)
        try:
            from coach.io.input import STT
            return bool(STT.available()[0])
        except Exception:
            return False

    def _start_ptt(self, hotkey: str, approve_key: str, ptt: str) -> tuple:
        """푸시투토크 시작 → (성공, 자기 점검 설명). 성공하면 ``self._ptt``.

        ptt 가 마우스 버튼("mouse4")이면 macOS 에서 마우스 PTT(듣기 전용 탭, 게임 중·롤이 맨 앞일 때만 — §6.7)를
        먼저 시도하고, macOS 가 아니거나 실패하면(입력 모니터링 권한 등) 키보드 핫키(voice.hotkey)로 물러난다
        (스펙 §6.5 "기존 키보드 핫키 설정도 계속 지원"). ptt 가 핫키 문자열이면 그 핫키.
        받아쓰기: voice.stt_model(기본 medium)·voice.stt_device(기본 mps, macOS 가 아니면 auto), 그 판 챔피언 이름 힌트.
        macOS 가 아니면 mps 가 없어 medium 이 CPU 로 돈다(문장당 약 2.7초, stt_bench) — 사용자가 voice.stt_model 을
        직접 적지 않았으면 small 로 낮춘다(스펙 §3: 다른 플랫폼은 예전 동작 = small).
        macOS 면 시작 때 마이크를 한 번 열었다 닫는다(``mic_check`` — 권한 대화상자를 게임 전에, 결과는 '입력' 줄에).
        다른 OS 는 예전처럼 첫 누름에 처음 연다(스펙 §3).
        첫 실게임 시험(2026-12-14) 뒤: 받아쓴 말은 ``_on_voice``(항상 말로 대답), 명령까지 못 간 누름은
        ``on_feedback=_ack``, 녹음 시작 때 누름 소리(``voice.ptt_cue``), macOS 마우스 PTT 는 시작 때 입력 모니터링
        확인·요청(``input_check`` — 결과는 '입력' 줄에), 무시한 누름의 이유(``_ptt_block_reason``)를 로그에.
        """
        from coach.io.input import PushToTalk
        from coach.io.ptt_mouse import mouse_button_from_spec
        device = str(_cfg_get(self.cfg, "voice.stt_device", "auto") or "auto")
        model = str(_cfg_get(self.cfg, "voice.stt_model", "small") or "small")
        if sys.platform != "darwin":
            if device == "mps":
                device = "auto"                 # mps 는 Apple GPU 전용 — 다른 OS 에서 매번 CPU 대체 알림이 나지 않게
            if model == "medium" and not _cfg_user_set(self.cfg, "voice.stt_model"):
                model = "small"                 # 내장 기본 medium 은 맥(mps) 측정값 — CPU 에서는 small(0.85초)
        common = dict(on_text=self._on_voice, on_press_no_stt=(lambda: self._on_line("/shop")),
                      approve_hotkey=approve_key, on_approve=lambda: self._on_line("/approve"),
                      use_stt=self._stt_wanted(), log=self.print, hint_fn=self._stt_hint,
                      model_size=model, stt_device=device, on_device_fallback=self._on_stt_fallback,
                      mic_check=(sys.platform == "darwin"), on_feedback=self._ack, press_cue=self._press_cue(),
                      input_check=(sys.platform == "darwin"))
        notes = []
        stt = None
        if mouse_button_from_spec(ptt) is not None:
            if sys.platform == "darwin":
                p = PushToTalk(hotkey, ptt=ptt, enabled_fn=self._should_show,
                               blocked_reason_fn=self._ptt_block_reason, **common)
                ok, why = p.start()
                if ok:
                    self._ptt = p
                    return True, f"{why}, 게임 중·롤이 맨 앞일 때만"
                stt = getattr(p, "stt", None)
                notes.append(f"마우스 버튼 꺼짐: {why}")
            else:
                notes.append("마우스 버튼 푸시투토크는 macOS 전용")
            ptt = ""                            # 키보드 핫키로 물러남
        if not (hotkey or approve_key or ptt):
            return False, "; ".join(notes) or "꺼짐"
        p = PushToTalk(hotkey, ptt=ptt, stt=stt, **common)
        ok, why = p.start()
        prefix = ("; ".join(notes) + " → ") if notes else ""
        if ok:
            self._ptt = p
            return True, prefix + why
        return False, prefix + why

    def _press_cue(self):
        """설정 voice.ptt_cue(기본 켬)면 누름 소리(``coach.io.input.PressCue``, macOS 시스템 소리). 끄거나 못 쓰면 None.

        macOS 에서 켜 두었는데 못 쓰면 이유를 한 줄 남긴다(다른 OS 는 원래 없는 기능이라 조용히).
        """
        if _tristate(_cfg_get(self.cfg, "voice.ptt_cue", True)) is False:
            return None
        try:
            from coach.io.input import PressCue
            cue = PressCue()
            ok, why = cue.available()
        except Exception as e:
            ok, why = False, f"{type(e).__name__}: {e}"
        if ok:
            return cue
        if sys.platform == "darwin":
            self.print(f"[voice] 누름 소리 꺼짐: {why}")
        return None

    def _ptt_block_reason(self) -> str:
        """옆 버튼 누름을 무시한 이유(``[voice] 버튼 눌림 — 무시: …`` 로그용, 탭 스레드에서 불린다).

        ``_should_show`` 와 같은 판정을 지금 다시 해 이유를 문장으로 만든다. 지금은 켜져 있다고 나오면 누름 때 본 값이
        0.5초 캐시였다는 뜻이라 그렇게 적는다. 실패는 "판정 실패(…)".
        """
        try:
            if self.opts.mode == "replay":
                why = ptt_block_reason("replay", True, None)
            else:
                from coach.overlay.host import frontmost_app_name
                why = ptt_block_reason("live", self._game_live(), frontmost_app_name())
        except Exception as e:
            return f"판정 실패({type(e).__name__})"
        return why or f"직전 판정({SHOW_CACHE_S:g}초 캐시)"

    def _stt_hint(self) -> str:
        """받아쓰기 힌트(whisper initial_prompt): 명령 어휘 + 그 판 챔피언 이름(``voice_text.hint_prompt``)."""
        from coach.io.voice_text import hint_prompt
        s = self.hub.state if self.hub is not None else None
        return hint_prompt([p.champion for p in s.players] if s is not None else ())

    def _on_stt_fallback(self, why: str) -> None:
        """STT 가 mps → CPU 로 바뀜(한 번): 짧게 말한다(로그 한 줄은 PushToTalk 가 남긴다)."""
        self._push_alert(STT_FALLBACK_LINE, priority=1, source="voice", ttl=30.0)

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
        """자기 점검 줄(비용 장부 줄은 부를 때마다 지금 누적액으로)."""
        self._refresh_ledger_feature()
        return ["코치 자기 점검:"] + [f.line() for f in self.features]

    # ── 출력 ──
    def _agent_say(self, sentence: str, trigger) -> None:
        """에이전트 문장 → Alert(source="agent") → 발화 큐.

        우선순위: 음성 질문의 답 1(말로 물었으니 규칙 알림·콘솔 답보다 먼저 — 두 번째 실게임 시험 2026-12-14) ·
        콘솔 질문 2 · 자동 브리핑 3. LLM 은 0 을 낼 수 없다. 음성 질문의 답은 교전 중에도 바로 말한다(``through_fight``,
        2026-12-14 사용자 결정 — 짧게 답하도록 요청에 덧붙인다); 콘솔 답·자동 브리핑은 교전 억제를 그대로 받는다.
        """
        from coach.live.state import Alert
        self._agent_n += 1
        ttl = 30.0 if not trigger.auto else 20.0
        pri = 3 if trigger.auto else (1 if trigger.kind == "voice" else 2)
        a = Alert(key=f"agent:{self._agent_n}", text=sentence, priority=pri,
                  created_at=self.hub.game_time(), ttl=ttl, source="agent", dedupe_window=0.0)
        self.speech.push(a, through_fight=(trigger.kind == "voice"))
        if not self.opts.threaded_speech:
            self.speech.speak_pending()

    def _push_alert(self, text: str, *, priority: int, source: str, ttl: float, key: Optional[str] = None,
                    dedupe_window: float = 0.0) -> bool:
        """앱이 직접 내는 짧은 문장 → Alert → 발화 큐. 받아들였으면 True(빈 문장·중복이면 False).

        created_at 은 지금 게임 시간(발화 큐 TTL 규약). 동기 발화 모드(테스트)면 바로 말한다.
        """
        if not text or self.speech is None:
            return False
        from coach.live.state import Alert
        with self._alert_lock:
            self._alert_n += 1
            n = self._alert_n
        a = Alert(key=key or f"{source}:{n}", text=text, priority=priority, created_at=self.hub.game_time(),
                  ttl=ttl, source=source, dedupe_window=dedupe_window)
        ok = self.speech.push(a)
        if not self.opts.threaded_speech:
            self.speech.speak_pending()
        return ok

    def _ack(self, text: str) -> None:
        """받기·즉답·되묻기(``Commands(ack=…)``)·음성 누름 안내(``PushToTalk(on_feedback=…)``)
        → Alert(priority 0, source "ack", ttl 5). 교전 중에도 짧게 말한다(스펙 §6.5)."""
        self._push_alert(text, priority=0, source="ack", ttl=ACK_TTL)

    def _on_line(self, line: str) -> None:
        """입력 한 줄(콘솔, 그리고 STT 없는 핫키의 "/shop"·승인 핫키) 처리 — 예전 그대로."""
        for out in self.commands.handle(line):
            self.print(out)

    def _on_voice(self, text: str) -> None:
        """받아쓴 말 한 줄(푸시투토크 STT) 처리 — 콘솔과 같은 명령 경로 + 말 대답을 정확히 한 번
        (``Commands.handle_voice``, 첫 실게임 시험 2026-12-14). 출력 줄은 콘솔(과 세션 로그)에."""
        for out in self.commands.handle_voice(text):
            self.print(out)

    # ── 채팅 읽기(채팅 스레드) ──
    def on_chat_line(self, line: str) -> None:
        """채팅 새 줄 → 적 주문 기록 반영 + 새 소식이면 "다리우스 노플이라고 합니다"(스펙 §6.9). [Experimental]

        - 줄 앞 타임스탬프(``chat_line_game_time``)가 지금 게임 시각 기준 ``CHAT_FUTURE_TOL_S``초 미래 ~
          ``CHAT_FRESH_S``초 과거 안일 때만 반영한다(첫 폴의 옛 줄·먼 미래로 읽힌 OCR 오독·타임스탬프 없음은 버린다).
          반영은 그 시각 기준(``apply_chat_message(now=…)``).
        - 스펙 §6.9 "이미 기록한 것과 같으면 조용히 갱신": 그 주문이 **이미 쿨 중으로 기록돼 있고** 채팅의 복귀 시각이
          지금 기록보다 ``CHAT_SAME_TOL_S``초 넘게 늦지 않으면 말하지 않는다(채팅의 더 정확한 시각은 그대로 반영).
          몇 초 늦게 기록한 주문을 팀원이 찍어도(채팅이 더 이름) 다시 말하지 않기 위해서다. 말하는 건 새 소식뿐 —
          기록 없음·이미 돌아옴·채팅이 3초 넘게 더 늦음(다시 썼다).
        예외는 삼키고 ``[chat]`` 로그만(읽기 스레드가 죽지 않게).
        """
        try:
            self._on_chat_line(line)
        except Exception as e:
            self.print(f"[chat] 채팅 줄 처리 오류: {type(e).__name__}: {e}")

    def _on_chat_line(self, line: str) -> None:
        """``on_chat_line`` 본체(예외를 던질 수 있다). 규칙은 ``on_chat_line`` docstring."""
        from coach.live.spells import normalize_spell
        from coach.vision.chat_ocr import chat_announcement, chat_line_game_time
        hub = self.hub
        state = hub.state if hub is not None else None
        tr = getattr(hub, "spells", None)
        if state is None or tr is None or not hasattr(tr, "apply_chat_message"):
            return
        now = float(state.game_time)
        t = chat_line_game_time(line)
        if t is None or not (-CHAT_FUTURE_TOL_S <= now - t <= CHAT_FRESH_S):
            return
        keys = {(p.riot_id, normalize_spell(k) or k) for p in state.players for k in (p.summoner_spells or ()) if k}
        before = {pk: self._ready_at(tr, pk[0], pk[1], now) for pk in keys}
        res = tr.apply_chat_message(line, state, now=t)
        if res is None or not getattr(res, "ok", False) or not res.player or not res.spell:
            return
        prev = before.get((res.player, res.spell))
        after = self._ready_at(tr, res.player, res.spell, now)
        if after is None:
            return                                  # 채팅도 '돌아옴'(0초) → 말할 소식 없음
        if prev is not None and after - prev <= CHAT_SAME_TOL_S:
            if abs(after - prev) > CHAT_SAME_TOL_S:     # 같은 사용인데 시각이 꽤 고쳐졌다 → 로그만(실게임 확인용)
                self.print(f"[chat] {res.message} — 이미 쿨 중이라 조용히 고침({after - prev:+.0f}초)")
            return                                  # 이미 쿨 중 + 채팅이 더 늦지 않음 → 조용히 갱신(§6.9)
        self.print(f"[chat] {res.message}")
        p = state.find_player(res.player)
        text = chat_announcement(getattr(p, "champion", "") or "", res.spell)
        self._push_alert(text, priority=CHAT_ANNOUNCE_PRIORITY, source="chat", ttl=ACK_TTL,
                         key=f"chat:{res.player}:{res.spell}:{int(after if after is not None else now)}")

    @staticmethod
    def _ready_at(tr, player: str, spell: str, now: float) -> Optional[float]:
        """그 주문이 돌아오는 게임 시각(점 추정). 기록이 없거나 이미 돌아왔으면 None. 조회 실패도 None."""
        try:
            st = tr.status(player, spell, now)
        except Exception:
            return None
        if not st.tracked or st.ready:
            return None
        return now + float(st.remaining)

    # ── 오버레이(메인 스레드) ──
    def on_overlay_message(self, msg: dict) -> None:
        """웹 → 파이썬 메시지(호스트가 메인 스레드에서 부른다). 예외는 삼키고 ``[overlay]`` 로그만.

        - ``spell_click`` → ``hub.spell_click`` → 바로 상태 다시 넣기(말 대답 없음 — 2026-12-14 사용자 결정).
        - ``perf`` → 보이는 동안 fps < 30 일 때만 로그(앱 묶음이 아니면 게임 모드 감속 안내).
        - ``minimize`` → 호스트가 창 높이·위치 파일 저장을 이미 했다(여기선 할 일 없음).
        """
        try:
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "spell_click":
                self._on_spell_click(msg)
            elif kind == "perf":
                self._on_perf(msg)
        except Exception as e:
            self.print(f"[overlay] 메시지 처리 오류({type(e).__name__}: {e})")

    def _on_spell_click(self, msg: dict) -> None:
        """주문 칸 클릭(스펙 §6.3 클릭 규칙) — 기록·취소는 허브가, 화면은 바로 다시 넣는다. 콘솔 로그 한 줄.

        말로 받지 않는다(사용자 결정 2026-12-14: 클릭은 조용히, "오케이, …" 받기는 음성 입력에만).
        """
        res = self.hub.spell_click(str(msg.get("player") or ""), str(msg.get("spell") or ""))
        label = str(res.get("label") or "") if isinstance(res, dict) else ""
        if label:
            self.print(f"[overlay] 주문 클릭: {label}")
        else:
            self.print("[overlay] 주문 클릭 무시(대상·주문을 모르거나 게임 상태 없음)")
        self._overlay_push()                    # 화면이 바로 맞게(다음 0.5초 틱을 기다리지 않음)

    def _on_perf(self, msg: dict) -> None:
        """웹 rAF fps 보고. 숨김 중·보인 직후(측정 창에 멈춘 구간이 섞임)는 무시, 같은 패널은 드물게만."""
        if not self._overlay_visible or time.monotonic() - self._visible_since < PERF_GRACE_S:
            return
        fps = msg.get("fps")
        if isinstance(fps, bool) or not isinstance(fps, (int, float)) or fps >= PERF_MIN_FPS:
            return
        page = str(msg.get("page") or msg.get("panel") or "?")
        now = time.monotonic()
        if now - self._perf_logged.get(page, -1e9) < PERF_LOG_EVERY_S:
            return
        self._perf_logged[page] = now
        hint = "" if _in_bundle() else (" — 앱 묶음이 아니라 롤이 맨 앞이면 macOS 게임 모드로 감속됩니다"
                                        "(터미널에서 python -m coach --live 로 실행하면 앱 묶음으로 다시 뜹니다)")
        self.print(f"[overlay] fps={fps:g} ({page}){hint}")

    def _last_alert(self):
        """오버레이 알림 줄: 발화 큐가 마지막으로 말한 Alert, 단 앱 공지(비용 상한 등)가 더 최근이면 그 공지."""
        spoken = None
        try:
            if self.speech is not None and self.speech.spoken:
                spoken = self.speech.spoken[-1]
        except IndexError:
            spoken = None
        n = self._notice
        if n is not None and (spoken is None or float(n["at"]) >= float(getattr(spoken, "created_at", 0.0))):
            return n
        return spoken

    def _overlay_state(self) -> dict:
        """지금 허브 → 오버레이 상태 JSON(공유 계약 v1)."""
        from coach.overlay.state import overlay_state
        return overlay_state(self.hub, last_alert=self._last_alert(),
                             mode="replay" if self.opts.mode == "replay" else "live", icon_base=self._icon_base)

    def _overlay_push(self) -> None:
        """호스트가 있으면 지금 상태를 넣는다(아무 스레드에서나 — 호스트가 메인으로 넘긴다)."""
        host = self._host
        if host is None:
            return
        try:
            host.push(self._overlay_state())
        except Exception as e:
            self.print(f"[overlay] 상태 넣기 실패: {type(e).__name__}: {e}")

    def _overlay_tick(self) -> None:
        """0.5초마다(메인 스레드): 보이기 판정(게임 중 + 롤이 맨 앞, 리플레이는 항상) → 보이면 상태 넣기."""
        host = self._host
        if host is None:
            return
        try:
            vis = self._should_show(max_age=0.0)
            if vis and not self._overlay_visible:
                self._visible_since = time.monotonic()
            self._overlay_visible = vis
            host.set_visible(vis)
            if vis:
                host.push(self._overlay_state())
        except Exception as e:
            self.print(f"[overlay] 갱신 실패: {type(e).__name__}: {e}")

    def _game_live(self) -> bool:
        """Live Client 가 게임 진행 중으로 응답하는가(마지막 폴 성공이 ``GAME_LIVE_STALE_S`` 초 안)."""
        t = self._last_data_at
        return (t is not None and time.monotonic() - t <= GAME_LIVE_STALE_S
                and self.hub is not None and self.hub.state is not None)

    def _should_show(self, max_age: float = SHOW_CACHE_S) -> bool:
        """오버레이 보이기·마우스 PTT·채팅 캡처를 켤지(스펙 §6.7, ``overlay.host.should_show``).

        리플레이는 항상 True. 실게임은 게임 진행 중 + 맨 앞 앱이 롤일 때만. PTT 탭·채팅 스레드에서도 부르므로
        ``max_age`` 초 동안은 마지막 판정을 쓴다(메인 스레드 틱은 0 으로 매번 새로). 실패는 False.
        """
        now = time.monotonic()
        at, val = self._show_cache
        if now - at < max_age:
            return val
        try:
            from coach.overlay.host import frontmost_app_name, should_show
            if self.opts.mode == "replay":
                val = should_show("replay", True, None)
            else:
                val = should_show("live", self._game_live(), frontmost_app_name())
        except Exception:
            val = False
        self._show_cache = (now, bool(val))
        return bool(val)

    # ── 상태 처리 ──
    def on_data(self, data: dict) -> None:
        """폴 결과 하나 처리(폴링 스레드). 예외는 삼키고 로그만(루프 유지)."""
        try:
            from coach.live.state import parse_allgamedata
            state = parse_allgamedata(data, champion_resolver=self._resolver)
        except Exception as e:
            self.print(f"[app] parse error: {type(e).__name__}: {e}")
            return
        self._last_data_at = time.monotonic()      # 게임 진행 중 판정(오버레이·PTT·채팅 게이트, §6.7)
        if self.recorder is not None and self.opts.mode == "replay":
            self.recorder.record(data)
        self.on_state(state)

    def _quiet(self, state) -> bool:
        """"조용히"(``hub.flags["quiet_until"]``, 게임 초) 가 아직 유효한가. "말해" 가 키를 지우므로 ``.get``."""
        q = self.hub.flags.get("quiet_until")
        try:
            return q is not None and float(q) > float(state.game_time)
        except (TypeError, ValueError):
            return False

    #: 게임 시간이 이만큼(초) 넘게 거꾸로 가면 새 게임으로 본다(``coach_agent.CoachAgent.on_state`` 와 같은 규칙).
    NEW_GAME_REWIND_S = 30.0

    def _maybe_new_game(self, state) -> bool:
        """새 게임이면 판마다 정하는 추천 상태를 되돌린다(최종 리뷰 C1, 2026-12-15). 되돌렸으면 True.

        새 게임 = 내 챔피언 키가 바뀌었거나, 게임 시간이 ``NEW_GAME_REWIND_S`` 넘게 거꾸로 갔다. 첫 상태·내 챔피언을
        모르는 상태(관전)는 기준만 적는다. 되돌리는 것: 엔진 추천 끔·통계 모드·통계 추천기(다음 판은 새 객체)·
        [미지원] 이유 줄·챔피언 확인·구매 시각·자기 점검 '챔피언' 줄. 이 앱 한 실행 안에서 판을 여러 번 해도
        앞 판 챔피언의 OP.GG 빌드가 남지 않게 한다.
        """
        try:
            t = float(state.game_time)
        except (TypeError, ValueError):
            return False
        mp = state.me_player()
        champ = (mp.champion_key or mp.champion) if mp is not None else None
        prev_t, prev_c = self._game_time, self._game_champ
        self._game_time = t
        if champ:
            self._game_champ = champ
        new = prev_t is not None and (t + self.NEW_GAME_REWIND_S < prev_t
                                      or (bool(champ) and prev_c is not None and champ != prev_c))
        if not new:
            return False
        self._stats_mode = False          # 다른 스레드의 recommendations() 가 먼저 엔진 경로로 가게 순서대로
        self.stats_reco = None
        self._reco_off_line = None
        self._reco_disabled = False
        self._champ_checked = False
        self._purchase_times = {}
        if self._champ_feature is not None and self._champ_feature in self.features:
            self.features.remove(self._champ_feature)
        self._champ_feature = None
        self.print(f"[app] 새 게임({prev_c} → {champ or '?'}, 게임 시간 {prev_t:.0f} → {t:.0f}초) — 아이템 추천을 처음부터")
        return True

    def on_state(self, state) -> None:
        """GameState 하나를 모든 구독자·생산자에 전달. 새 게임이면 먼저 추천 상태를 되돌린다(``_maybe_new_game``)."""
        self.states_seen += 1
        self._maybe_new_game(state)
        self.hub.set_state(state)
        self._check_champion(state)
        in_fight = (self.fight.update(state) or bool(self.hub.flags.get("fight_manual"))
                    or self._quiet(state))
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
            if not self._cap_noted and self.ledger is not None:
                from coach.agent.coach_agent import CAP_REASON
                if getattr(self.agent, "disabled_reason", None) == CAP_REASON:
                    self._note_cap()        # 이번 실행 중 상한 도달 → 콘솔·오버레이 알림 줄에 남긴다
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
            recs = self.recommendations()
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

    def recommendations(self) -> list:
        """앱의 추천 접근자 — 오버레이·규칙 변수·LLM 요약·"지금 뭐 사?" 가 모두 이것으로 읽는다(허브 ``reco_get``).

        통계 모드(엔진 미지원 챔피언, ``_start_stats``)면 ``stats_reco.recommendations(지금 보유 아이템 id, 골드)``,
        추천을 못 내는 판(통계 추천을 안 하는 모드·통계 추천기 시작 실패)이면 이유가 담긴 [미지원] 한 줄,
        아니면 엔진 워커의 최신 결과(오류·없음이면 []). 블로킹 없음 — 여러 스레드(폴링·오버레이·명령·LLM)에서 불린다.
        """
        sr = self.stats_reco if self._stats_mode else None   # 한 번만 읽는다(새 게임 되돌리기와 경합)
        off = self._reco_off_line
        if off is not None:
            return [off]
        if sr is not None:
            state = self.hub.state if self.hub is not None else None
            mp = state.me_player() if state is not None else None
            me = getattr(state, "me", None)
            if mp is None or me is None:
                return []
            owned: list = []
            for it in mp.items:
                owned += [int(it.id)] * max(1, int(getattr(it, "count", 1) or 1))
            return list(sr.recommendations(owned, float(me.current_gold)) or [])
        w = self.reco_worker
        if w is None or self._reco_disabled:
            return []
        r = w.latest()
        if r is None or getattr(r, "error", None):
            return []
        return list(r.recommendations or [])

    def _stats_wanted(self, state) -> bool:
        """엔진 미지원 챔피언에게 통계 추천을 쓸 판인가 — 추천이 켜져 있고(워커·정적 데이터 있음) 소환사의 협곡
        일반·신속·연습 모드(``stats_fallback.is_sr_mode``)일 때."""
        if self.reco_worker is None or self.sd is None:
            return False
        try:
            from coach.reco.stats_fallback import is_sr_mode
        except Exception:
            return False
        return is_sr_mode(state.game_mode, state.map_number)

    @staticmethod
    def _off_line(kind: str, game_mode: str = ""):
        """빈 목록 대신 낼 [미지원] 한 줄. 만들지 못하면 None(그때는 예전처럼 빈 목록) — 예외를 내지 않는다.

        kind: "mode" = 통계 추천을 안 하는 모드("이 모드는 통계 추천을 하지 않아요 (gameMode)"),
        "start" = 통계 추천기를 시작하지 못함("통계 추천을 시작하지 못했어요").
        """
        try:
            from coach.reco import stats_fallback as SF
            reason = SF.mode_off_reason(game_mode) if kind == "mode" else SF.START_FAILED_REASON
            return SF.no_data_recommendation(reason)
        except Exception:
            return None

    def _start_stats(self, state, mp, why) -> None:
        """엔진 추천을 끄고(이미 ``_reco_disabled``) 통계 추천으로 바꾼다(스펙 2026-12-15 §3).

        협곡이 아니면 바꾸지 않고, 추천은 "이 모드는 통계 추천을 하지 않아요 (gameMode)" [미지원] 한 줄이 된다.
        StatsReco(주입값 우선, 아니면 이 판의 새 객체)를 만들고 ``ensure`` 로 OP.GG 로드를 백그라운드에서
        시작한다 — 폴링 루프는 기다리지 않는다. 포지션은 Live Client 값 그대로(빈 값이면 로더가 최다 포지션).
        시작에 실패하면 자기 점검 '챔피언' 줄을 실패로 고치고 추천은 "통계 추천을 시작하지 못했어요" 한 줄이 된다.
        """
        if not self._stats_wanted(state):
            self.print(f"[app] 아이템 추천 끔: {why} — 통계 추천은 소환사의 협곡 일반·연습 모드만"
                       f"({state.game_mode}, 맵 {state.map_number})")
            if self.reco_worker is not None and self.sd is not None:
                self._reco_off_line = self._off_line("mode", state.game_mode)
            return
        try:
            sr = self.opts.stats_reco
            if sr is None:
                from coach.reco.stats_fallback import StatsReco
                sr = StatsReco(self.sd)
            sr.ensure(mp.champion_key or mp.champion, mp.position, state.game_mode, state.map_number)
        except Exception as e:
            self.print(f"[app] 통계 추천 시작 실패: {type(e).__name__}: {e}")
            if self._champ_feature is not None:      # 자기 점검 줄이 "통계 추천(OP.GG)" 이라고 하지 않게
                self._champ_feature.detail = f"{mp.champion}: 엔진 미지원 — 통계 추천 시작 실패({type(e).__name__})"
            self._reco_off_line = self._off_line("start")
            return
        self.stats_reco = sr
        self._stats_mode = True
        self.print(f"[app] 엔진 미지원({why}) — OP.GG 통계 추천으로 바꿈")

    def _feed_reco(self, state) -> None:
        """GameState → RecoInput(coach.reco.recommender.input_from_state) → 워커 submit(digest 같으면 무시).

        구매 시각(윤탈 스택 추정용)은 아이템이 처음 보인 게임 시간으로 추정한다 [가정].
        엔진 미지원 챔피언이면 엔진 추천을 끄고 통계 추천으로 바꾼다(``_start_stats``, 판마다 한 번). 관전 모드면 끈다.
        통계 모드에서는 OP.GG 로드가 실패했으면 간격(60초)을 두고 다시 받게 한다(``_retry_stats``).
        """
        if self._reco_disabled or state.me is None:
            if self._stats_mode:
                self._retry_stats()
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
        except ValueError as e:      # UnsupportedChampion 포함(ValueError 하위), 관전/리플레이(내 챔피언 없음)
            self._reco_disabled = True
            from coach.reco.adapter import UnsupportedChampion   # recommender 가 이미 불러 둔 모듈
            if isinstance(e, UnsupportedChampion):
                self._start_stats(state, mp, e)       # 엔진 미지원 → 통계 추천(협곡이면)
            else:
                self.print(f"[app] 아이템 추천 끔: {e}")
            return
        except Exception as e:
            self.print(f"[app] reco input error: {type(e).__name__}: {e}")
            return
        try:
            self.reco_worker.submit(inp)
        except Exception as e:
            self.print(f"[app] reco submit error: {e}")

    def _retry_stats(self) -> None:
        """통계 추천기의 다시 받기를 민다(``StatsReco.retry_if_due`` — 실패 뒤 60초, 3번까지, 로드는 뒤 스레드).

        그 메서드가 없는 대역(테스트 가짜)은 건너뛴다. 예외는 삼킨다(게임 루프 유지).
        """
        sr = self.stats_reco
        retry = getattr(sr, "retry_if_due", None)
        if not callable(retry):
            return
        try:
            if retry():
                self.print(f"[app] OP.GG 통계 다시 받는 중: {getattr(sr, 'status', '')}")
        except Exception as e:
            self.print(f"[app] 통계 추천 다시 받기 실패: {type(e).__name__}: {e}")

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
        """판의 첫 상태에서 내 챔피언 지원 여부 확인(미지원이면 한 번 알림). 자기 점검 '챔피언' 줄은
        ``_champ_feature`` 로 들고 있다 — 통계 추천 시작 실패면 ``_start_stats`` 가 고치고, 새 게임이면 지운다."""
        if self._champ_checked:
            return
        mp = state.me_player()
        if mp is None:
            return
        self._champ_checked = True
        try:
            from coach.reco.adapter import resolve_champion
            resolve_champion(mp.champion_key or mp.champion)
            self._champ_feature = Feature("챔피언", True, f"{mp.champion} 엔진 지원")
            self.features.append(self._champ_feature)
        except ImportError:
            pass
        except Exception as e:
            if self._stats_wanted(state):      # 아이템 추천은 OP.GG 통계로 대신한다(_feed_reco → _start_stats)
                msg = f"{mp.champion}: 엔진 미지원 — 통계 추천(OP.GG)"
            elif self.reco_worker is not None:
                msg = (f"{mp.champion}: 엔진 미지원 — 이 모드는 통계 추천 없음"
                       f"({state.game_mode}, 맵 {state.map_number}), 내 버스트는 [미지원]")
            else:
                msg = f"{mp.champion}: 엔진 미지원 — 아이템 추천/내 버스트는 [미지원] ({type(e).__name__})"
            self._champ_feature = Feature("챔피언", False, msg)
            self.features.append(self._champ_feature)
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
        if self.chat is not None:
            try:
                self.chat.start()
            except Exception as e:
                self.print(f"[chat] 채팅 읽기 시작 실패: {type(e).__name__}: {e}")
        if self._console is not None:
            self._console.start()
        interval = float(_cfg_get(self.cfg, "live.poll_interval", 0.5) or 0.5)
        try:
            kw = {"stop_event": self.stop_event, "max_polls": self.opts.max_polls}
            if self.opts.mode != "replay":
                kw["max_backoff"] = float(_cfg_get(self.cfg, "live.max_backoff", 5.0) or 5.0)
            elif self._replay_sleep is not None:
                kw["sleep"] = self._replay_sleep     # 오버레이 모드: 스냅샷 사이 대기를 종료 신호로 깬다
            self.src.poll(interval, self.on_data, **kw)
        except KeyboardInterrupt:
            self.print("\n중단 요청 — 종료합니다.")
        return self.states_seen

    def run_with_overlay(self, host_factory: Optional[Callable] = None) -> int:
        """오버레이 모드(스펙 §6.1): 메인 스레드 = 오버레이 호스트(AppKit 런루프), 워커 스레드 = ``run()``.

        Args:
            host_factory: ``host_factory(on_message) -> host``. host 는 ``call_every(interval, fn)``·``start()``
                (close 까지 블록)·``push(state)``·``set_visible(bool)``·``close()`` 를 가진다(선택 속성 ``interrupted``,
                ``icons``). None 이면 실제 ``OverlayHost``(위치 저장 ``~/.lolcoach/overlay.json``, DDragon 아이콘 캐시).
                테스트는 가짜 호스트를 넣는다.
        Returns:
            처리한 상태 수(``run()`` 과 같다).

        흐름: 0.5초 틱(``_overlay_tick``)을 등록 → 폴링 워커 시작 → ``host.start()``(블록). 리플레이가 끝나거나
        /quit 이면 워커가 호스트를 닫고, Ctrl+C·종료 요청으로 호스트가 닫히면 종료 신호로 워커를 멈춘다.
        호스트를 만들거나 띄우지 못하면 ``[overlay]`` 로그를 남기고 폴링만 계속한다(음성 코치는 계속).
        """
        factory = host_factory or self._default_host_factory
        try:
            host = factory(self.on_overlay_message)
        except Exception as e:
            self.print(f"[overlay] 오버레이를 만들지 못해 콘솔 모드로 계속합니다: {type(e).__name__}: {e}")
            return self.run()
        self._host = host
        try:
            icons = getattr(host, "icons", None)
            self._icon_base = icons.base_url() if icons is not None else ""
        except Exception:
            self._icon_base = ""
        self._replay_sleep = self.stop_event.wait
        result = {"n": 0}

        def work() -> None:
            """폴링 워커: run() 이 끝나면(리플레이 끝·/quit·종료 신호) 오버레이를 닫아 메인의 start() 를 풀어 준다."""
            try:
                result["n"] = self.run()
            except Exception as e:  # run() 은 예외를 삼키지만 마지막 방어선(호스트가 영원히 떠 있지 않게)
                self.print(f"[app] 폴링 스레드 오류: {type(e).__name__}: {e}")
            finally:
                if not self.stop_event.is_set():
                    self._overlay_push()        # 리플레이 끝: 마지막 장면을 넣고 닫는다
                try:
                    host.close()
                except Exception as e:
                    self.print(f"[overlay] 닫기 실패: {type(e).__name__}: {e}")

        host.call_every(OVERLAY_TICK_S, self._overlay_tick)
        self._overlay_tick()                    # 첫 상태(시작 전이면 호스트가 기억했다가 로드 후 넣는다)
        worker = threading.Thread(target=work, name="coach-poll", daemon=True)
        worker.start()
        try:
            host.start()
        except Exception as e:
            self.print(f"[overlay] 오버레이를 띄우지 못했습니다 — 음성 코치는 계속합니다: {type(e).__name__}: {e}")
            self._host = None
            try:
                while worker.is_alive():
                    worker.join(0.5)
            except KeyboardInterrupt:
                self.print("\n중단 요청 — 종료합니다.")
        if getattr(host, "interrupted", False):
            self.print("\n중단 요청 — 종료합니다.")
        self.stop_event.set()
        worker.join(WORKER_JOIN_S)
        if worker.is_alive():
            self.print("[app] 폴링 스레드가 아직 끝나지 않았습니다 — 그대로 종료합니다")
        self._host = None
        return result["n"]

    def _default_host_factory(self, on_message: Callable[[dict], None]):
        """실제 오버레이 호스트: 저장된 패널 위치(화면 밖이면 기본 위치) + DDragon 아이콘 캐시 + 설정 투명도."""
        from coach.overlay.host import OverlayHost, current_screens
        from coach.overlay.layout import PanelLayout
        layout = PanelLayout.load(screens=current_screens())
        icons = None
        try:
            from coach.overlay.icons import IconCache
            ver = getattr(self.sd, "version", None)
            if not ver:
                from coach.data.static import resolve_version
                ver = resolve_version("latest")
            icons = IconCache(str(ver))
        except Exception as e:
            self.print(f"[overlay] 아이콘 캐시 없이 띄웁니다(이름 글자로 표시): {type(e).__name__}: {e}")
        return OverlayHost(on_message, layout, icons, opacity=self._overlay_opacity, log_fn=self.print)

    def stop(self) -> None:
        """루프 정지 요청(입력 스레드·시그널에서)."""
        self.stop_event.set()

    def shutdown(self, drain_s: float = 2.0) -> None:
        """정리: 남은 발화·에이전트 응답을 잠깐 기다린 뒤 스레드·녹화·핫키 종료."""
        self.stop_event.set()
        if self.agent is not None:
            deadline = time.monotonic() + drain_s
            while not self.agent.idle() and time.monotonic() < deadline:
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
        for w in (self.reco_worker, self.vision_worker, self.chat):
            f = getattr(w, "stop", None) if w is not None else None
            if callable(f):
                try:
                    f()
                except Exception:
                    pass
        if self._host is not None:
            try:
                self._host.close()
            except Exception:
                pass
        if self._ptt is not None:
            self._ptt.stop()
        if self.recorder is not None:
            try:
                self.recorder.close()
            except Exception:
                pass


# ─────────────────────────────── 앱 묶음 재실행(스펙 §6.1, §5 함정 4) ───────────────────────────────
_PATH_OPTIONS = ("--config", "--record")


def _absolute_path_args(argv: list, cwd: Optional[str] = None) -> list:
    """``--config``/``--record`` 경로를 절대 경로로(앱 묶음 안 코치는 시작하자마자 저장소로 chdir 한다 —
    ``_enter_repo_in_bundle``). 다른 인자는 그대로."""
    base = cwd or os.getcwd()

    def ab(p: str) -> str:
        return os.path.abspath(os.path.join(base, os.path.expanduser(p)))
    out, i = [], 0
    while i < len(argv):
        a = str(argv[i])
        if a in _PATH_OPTIONS and i + 1 < len(argv):
            out += [a, ab(str(argv[i + 1]))]
            i += 2
            continue
        for o in _PATH_OPTIONS:
            if a.startswith(o + "="):
                a = f"{o}={ab(a[len(o) + 1:])}"
                break
        out.append(a)
        i += 1
    return out


def _enter_repo_in_bundle(environ=None, *, chdir: Callable[[str], Any] = os.chdir) -> Optional[str]:
    """앱 묶음 안에서 시작했으면 작업 폴더를 저장소 루트(``LOLCOACH_REPO``)로 옮긴다.

    LaunchServices 로 뜬 앱의 작업 폴더는 ``/`` 다. 예전 sh 실행 파일은 ``cd <repo>`` 를 했지만, 지금 묶음 실행 파일은
    인터프리터 자체라(TCC 가 LoLCoach 서명을 보게 — ``coach.overlay.bundle``) 여기서 대신한다. 묶음 밖이거나 경로를
    못 받았거나 옮기지 못하면 아무것도 하지 않는다(예외 없음 — 경로 인자는 부모가 이미 절대 경로로 바꿔 넘긴다).

    Args:
        environ: 환경(기본 ``os.environ``). chdir: ``os.chdir`` 대역(테스트 주입).
    Returns:
        옮긴 경로, 옮기지 않았으면 None.
    """
    env = os.environ if environ is None else environ
    repo = env.get("LOLCOACH_REPO") or ""
    if not repo or not _in_bundle(env):
        return None
    try:
        chdir(repo)
    except OSError as e:
        print(f"[overlay] 저장소 폴더로 옮기지 못했습니다({type(e).__name__}: {e}) — 지금 폴더에서 계속합니다.",
              flush=True)
        return None
    return repo


def _relaunch_in_bundle(opts: AppOptions, argv: list, *, platform: Optional[str] = None, environ=None,
                        tty_fn: Optional[Callable[[], Optional[str]]] = None, ensure: Optional[Callable] = None,
                        runner: Optional[Callable] = None) -> Optional[int]:
    """live + 오버레이 켬 + macOS + 앱 묶음 밖이면 LSUIElement 앱 묶음으로 다시 띄우고 그 종료 코드를 돌려준다.

    해당하지 않으면(리플레이·``--no-overlay``·다른 OS·이미 묶음 안·오버레이 불가) None — 호출자는 이 프로세스에서
    그대로 실행한다. 터미널(tty)이 아니거나 묶음을 못 만들면 알리고 None(이 프로세스에서 띄움 — 게임 모드 감속 가능).
    ``open`` 명령에는 API 키 값이 들어 있으므로 화면에는 ``redact_command`` 결과만 찍는다.

    Args:
        opts: 명령줄 옵션(설정 파일 경로·mode·no_overlay 를 본다). argv: 코치에 넘길 원래 인자.
        platform / environ / tty_fn / ensure / runner: 테스트 주입(기본 ``sys.platform`` / ``os.environ`` /
            ``bundle.current_tty`` / ``bundle.ensure_bundle`` / ``_run_bundle``).
    """
    if opts.mode != "live" or opts.no_overlay or (platform or sys.platform) != "darwin":
        return None
    env = os.environ if environ is None else environ
    if _in_bundle(env):
        return None
    cfg, _f = _probe_config(opts.config_path)
    on, _why = _overlay_decision(cfg, opts)
    if not on:
        return None
    from coach.overlay import bundle
    say = opts.print_fn
    tty = (tty_fn or bundle.current_tty)()
    if not tty:
        say("[overlay] 표준 입력이 터미널(tty)이 아니라 앱 묶음으로 다시 띄우지 않고 이 프로세스에서 오버레이를 띄웁니다 "
            "— 롤이 맨 앞이면 게임 모드로 감속될 수 있습니다(터미널에서 실행하세요).")
        return None
    try:
        # 묶음 실행 파일 = 이 인터프리터의 복사본(TCC 가 LoLCoach 서명을 보게). 다시 만들면 권한 안내 한 줄을 찍는다.
        (ensure or bundle.ensure_bundle)(sys.executable, str(REPO_ROOT), say=say)
    except OSError as e:
        say(f"[overlay] 앱 묶음을 만들지 못해 이 프로세스에서 띄웁니다: {type(e).__name__}: {e}")
        return None
    cmd = bundle.relaunch_command(_absolute_path_args(list(argv)), tty, repo=str(REPO_ROOT), environ=env)
    say(f"[overlay] 앱 묶음({bundle.BUNDLE_PATH.name})으로 다시 띄웁니다(게임 모드 감속 회피). 종료: Ctrl+C 또는 /quit")
    say("[overlay] " + " ".join(bundle.redact_command(cmd)))
    return (runner or _run_bundle)(cmd, say)


def _bundle_apps() -> list:
    """실행 중인 코치 앱 묶음 인스턴스 [(pid, NSRunningApplication)]. AppKit 이 없거나 실패하면 []."""
    try:
        import AppKit
        from coach.overlay.bundle import BUNDLE_ID
        apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID) or []
        return [(int(a.processIdentifier()), a) for a in apps]
    except Exception:
        return []


def _pid_alive(pid: int) -> bool:
    """프로세스가 살아 있는가(``kill(pid, 0)``)."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


# 부모(터미널 쪽)가 받는 '멈춤' 신호: Ctrl+C·터미널 창 닫힘·종료 요청. 셋 다 앱 묶음에는 가지 않는다(LaunchServices 가
# 띄운 앱은 터미널 프로세스 그룹 밖) → 부모가 받아서 앱 묶음을 끈다. 이유 문구는 콘솔 안내용.
_STOP_SIGNALS = {"SIGINT": "중단 요청(Ctrl+C)", "SIGHUP": "터미널이 닫힘(SIGHUP)", "SIGTERM": "종료 신호(SIGTERM)"}


def _quiet_say(say: Callable[[str], None]) -> Callable[[str], None]:
    """출력이 실패해도(닫힌 터미널에 쓰기 — SIGHUP 뒤 EIO 등) 삼키는 say. 정리 경로가 출력 때문에 멈추지 않게."""
    def f(s: str) -> None:
        try:
            say(s)
        except Exception:
            pass
    return f


def _stop_bundle_apps(targets: dict, say: Callable[[str], None], *, alive_fn: Callable[[int], bool] = _pid_alive,
                      sleep: Callable[[float], Any] = time.sleep, exit_s: float = 8.0,
                      hurry: Callable[[], bool] = lambda: False) -> list:
    """앱 묶음 인스턴스들(``{pid: NSRunningApplication}``)에 종료 요청(``terminate``)을 보내고 끝날 때까지 기다린다.

    앱 쪽은 종료 요청을 오버레이 닫기 → 정리(shutdown) 로 받는다(``applicationShouldTerminate_``). ``exit_s`` 안에
    안 끝나거나 기다리는 중 ``hurry()`` 가 참이면(멈춤 신호를 또 받음) ``forceTerminate``. 강제 종료한 pid 목록을 돌려준다.
    """
    for app in targets.values():
        try:
            app.terminate()
        except Exception:
            pass
    deadline = time.monotonic() + exit_s
    try:
        while any(alive_fn(pid) for pid in targets) and time.monotonic() < deadline and not hurry():
            sleep(0.1)
    except KeyboardInterrupt:
        pass
    left = [pid for pid in targets if alive_fn(pid)]
    for pid in left:
        try:
            targets[pid].forceTerminate()
        except Exception:
            pass
    if left:
        say("[overlay] 앱 묶음 코치가 제때 끝나지 않아 강제 종료했습니다.")
    return left


def _terminate_new_bundle_apps(before: set, say: Callable[[str], None], *, apps_fn: Callable = _bundle_apps,
                               alive_fn: Callable[[int], bool] = _pid_alive, sleep: Callable[[float], Any] = time.sleep,
                               appear_s: float = 3.0, exit_s: float = 8.0,
                               hurry: Callable[[], bool] = lambda: False) -> None:
    """이번에 띄운 앱 묶음 인스턴스(``before`` 에 없던 pid)를 끈다(``_stop_bundle_apps``). 막 띄워 아직 안 보이면
    ``appear_s`` 동안 찾는다."""
    targets: dict = {}
    deadline = time.monotonic() + appear_s
    while True:
        targets = {pid: app for pid, app in apps_fn() if pid not in before}
        if targets or time.monotonic() >= deadline:
            break
        sleep(0.1)
    if not targets:
        say("[overlay] 끌 앱 묶음 코치를 찾지 못했습니다.")
        return
    _stop_bundle_apps(targets, say, alive_fn=alive_fn, sleep=sleep, exit_s=exit_s, hurry=hurry)


def _run_bundle(cmd: list, say: Callable[[str], None], *, popen: Callable = subprocess.Popen,
                apps_fn: Callable = _bundle_apps, alive_fn: Callable[[int], bool] = _pid_alive,
                sleep: Callable[[float], Any] = time.sleep) -> int:
    """``open -W …`` 를 실행하고 끝날 때까지 기다린다. 종료 코드(``open`` 의 것, 멈춤 신호면 128+신호 번호)를 돌려준다.

    - 시작 전: 같은 번들 ID 의 옛 인스턴스(부모가 Ctrl+C 외 경로로 죽어 남은, 보이지 않는 코치)가 있으면 한 줄 알리고
      끈다 — ``open -n`` 이 매번 새 인스턴스를 띄워 겹치지 않게(코치는 한 번에 하나).
    - 기다리는 동안: Ctrl+C(SIGINT)·터미널 닫힘(SIGHUP)·종료(SIGTERM)는 터미널 쪽(이 프로세스·``open``)에만 가고 앱 묶음
      에는 가지 않는다(Task 3 확인). 그래서 셋을 '기록만 하는' 처리기로 받아, 오면 이번에 띄운 앱 묶음 인스턴스를
      ``terminate`` 한다(정리 중 또 오면 강제 종료). ``open`` 이 신호로 먼저 끝나도 같은 경로. 처리기는 끝에 원래대로
      돌려놓는다(메인 스레드가 아니면 처리기 없이 KeyboardInterrupt 로만 받는다).
    - 출력 실패(닫힌 터미널)는 삼킨다.
    """
    say = _quiet_say(say)
    leftover = dict(apps_fn())
    if leftover:
        say(f"[overlay] 이전 코치(앱 묶음, pid {', '.join(str(p) for p in sorted(leftover))})가 남아 있어 끕니다.")
        _stop_bundle_apps(leftover, say, alive_fn=alive_fn, sleep=sleep)
    before = {pid for pid, _app in apps_fn()}        # 끄지 못한 것은 이후에도 건드리지 않는다
    got: list = []                                    # 받은 멈춤 신호 번호(순서대로)
    prev: dict = {}
    for name in _STOP_SIGNALS:
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            prev[sig] = signal.signal(sig, lambda signum, frame: got.append(int(signum)))
        except (ValueError, OSError):
            pass
    proc = None
    rc: Optional[int] = None
    try:
        try:
            proc = popen(cmd)
            while not got:
                try:
                    rc = proc.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if rc is not None and rc < 0 and not got:
                got.append(-rc)                  # open 이 신호로 먼저 끝남 — 앱은 아직 돌 수 있다
        except KeyboardInterrupt:
            got.append(int(signal.SIGINT))
        if not got:
            return int(rc or 0)
        sig = got[0]
        names = {int(getattr(signal, n)): why for n, why in _STOP_SIGNALS.items() if hasattr(signal, n)}
        say(f"\n{names.get(sig, f'신호 {sig}')} — 앱 묶음 코치를 끕니다.")
        try:
            _terminate_new_bundle_apps(before, say, apps_fn=apps_fn, alive_fn=alive_fn, sleep=sleep,
                                       hurry=lambda: len(got) > 1)
        except KeyboardInterrupt:
            pass
        if proc is not None:
            try:
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return 128 + sig
    finally:
        for s, h in prev.items():
            try:
                signal.signal(s, h)
            except (ValueError, OSError, TypeError):
                pass


# ─────────────────────────────── 세션 로그(첫 실게임 시험 2026-12-14) ───────────────────────────────
SESSION_LOG_KEEP = 10                         # 남길 세션 로그 파일 수(가장 최근 것부터)
_SECRET_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")          # Anthropic API 키 모양
_SECRET_ENV_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH", "CREDENTIAL")
_SECRET_ENV_MIN = 8                           # 이보다 짧은 환경 변수 값은 가리지 않는다(흔한 낱말까지 지워지지 않게)


def _env_secrets(environ=None) -> list:
    """이름에 KEY·TOKEN·SECRET 등이 든 환경 변수 값(로그에서 가릴 것). 긴 것부터."""
    env = os.environ if environ is None else environ
    vals = {str(v) for k, v in env.items()
            if v and len(str(v)) >= _SECRET_ENV_MIN and any(h in str(k).upper() for h in _SECRET_ENV_HINTS)}
    return sorted(vals, key=len, reverse=True)


class SessionLog:
    """세션 로그: 앱이 찍는 모든 줄(자기 점검·``[나]``·``[voice]``·``[agent]``·``[overlay]``·``[chat]``·명령 결과·
    말한 문장 ``[코치·…]``)을 ``~/.lolcoach/logs/coach-YYYYMMDD-HHMMSS.log`` 에도 남긴다(로컬 전용, 파일 권한 600).

    목적: 첫 실게임 시험에서 콘솔을 볼 수 없어 음성 입력이 어디서 끊겼는지 몰랐다 — 다음 시험은 이 파일 하나로 단계를 짚는다.
    ``tee(print_fn)`` 이 돌려주는 함수를 ``AppOptions.print_fn`` 으로 쓴다(화면 출력은 예전 그대로, 파일에만 시각 머리를 붙인다).
    비밀은 남기지 않는다: Anthropic 키 모양(``sk-ant-…``)과 이름에 KEY·TOKEN·SECRET 등이 든 환경 변수 값은 ``***`` 로 가린다
    (pi 키 파일 값은 환경 변수가 아니라 키 모양으로 가린다). 쓰기 실패는 삼킨다(코치는 계속). 스레드 안전.
    """

    def __init__(self, path: Path, fh, secrets=()):
        self.path = Path(path)
        self._fh = fh
        self._secrets = list(secrets)
        self._lock = threading.Lock()

    @classmethod
    def open(cls, directory=None, now: Optional[datetime] = None, keep: int = SESSION_LOG_KEEP,
             environ=None) -> "SessionLog":
        """새 로그 파일을 만들고(같은 초에 이미 있으면 ``_1``, ``_2`` …) 오래된 ``coach-*.log`` 를 ``keep`` 개만 남긴다.

        directory : 기본 ``~/.lolcoach/logs``(부를 때의 HOME 기준). now : 파일 이름 시각(테스트 주입).
        environ : 가릴 환경 변수를 읽을 곳(기본 ``os.environ``). 실패하면 OSError 를 던진다.
        """
        d = Path(directory) if directory is not None else Path.home() / ".lolcoach" / "logs"
        d.mkdir(parents=True, exist_ok=True)
        stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
        path, n = d / f"coach-{stamp}.log", 0
        while True:
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                break
            except FileExistsError:
                n += 1
                path = d / f"coach-{stamp}_{n}.log"     # '_' 는 '.' 보다 뒤라 이름순 = 시간순이 유지된다
        log = cls(path, os.fdopen(fd, "w", encoding="utf-8"), _env_secrets(environ))
        for old in sorted(d.glob("coach-*.log"))[:-max(1, int(keep))]:
            try:
                old.unlink()
            except OSError:
                pass
        return log

    def redact(self, text: str) -> str:
        """비밀로 보이는 값을 ``***`` 로."""
        out = _SECRET_RE.sub("***", str(text))
        for v in self._secrets:
            out = out.replace(v, "***")
        return out

    def write(self, text: str) -> None:
        """한 줄(여러 줄이면 첫 줄에) 시각 머리 ``[HH:MM:SS.mmm]`` 를 붙여 쓰고 바로 flush. 닫혔거나 실패면 조용히."""
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        line = f"[{stamp}] {self.redact(text)}\n"
        with self._lock:
            if self._fh is None:
                return
            try:
                self._fh.write(line)
                self._fh.flush()
            except Exception:
                pass

    def tee(self, print_fn: Callable[[str], None]) -> Callable[[str], None]:
        """``print_fn`` 과 이 로그에 함께 쓰는 출력 함수(로그 먼저 — 화면 쓰기가 실패해도 기록은 남게)."""
        def f(s: str) -> None:
            self.write(s)
            print_fn(s)
        return f

    def close(self) -> None:
        """파일을 닫는다(이후 write 는 무시). 여러 번 불러도 안전."""
        with self._lock:
            fh, self._fh = self._fh, None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass


def _start_session_log(opts: AppOptions) -> Optional[SessionLog]:
    """세션 로그를 열고 ``opts.print_fn`` 을 tee 로 바꾼다(``CoachApp`` 을 만들기 전에 불러야 한다). 실패하면 None + 한 줄."""
    try:
        log = SessionLog.open()
    except Exception as e:
        opts.print_fn(f"[app] 세션 로그를 만들지 못했습니다({type(e).__name__}: {e}) — 화면에만 찍습니다")
        return None
    opts.print_fn = log.tee(opts.print_fn)
    opts.print_fn(f"[app] 세션 로그: {str(log.path).replace(str(Path.home()), '~', 1)}")
    return log


def _reset_usage(say: Callable[[str], None]) -> int:
    """LLM 비용 장부(``~/.lolcoach/usage.json``)를 0 으로. 코치를 끈 상태에서 쓴다(도는 코치는 재시작해야 LLM 이 다시 켜진다)."""
    from coach.agent.usage_ledger import UsageLedger
    led = UsageLedger()
    before = led.total
    led.reset()
    where = str(led.path).replace(str(Path.home()), "~", 1)
    if led.last_error:
        say(f"비용 장부: {led.last_error}")
        return 1
    say(f"비용 장부를 초기화했습니다: ${before:.2f} → $0.00 ({where}). 코치가 돌고 있었다면 다시 실행하세요.")
    return 0


def main(argv: Optional[list] = None) -> int:
    """CLI 진입점. 종료 코드 반환."""
    import argparse

    _enter_repo_in_bundle()                      # 앱 묶음 안이면 저장소로 chdir(작업 폴더가 `/` 로 시작한다)

    ap = argparse.ArgumentParser(prog="python -m coach", description="LoL 실시간 원딜 코치")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--live", action="store_true", help="실게임 Live Client API 폴링")
    g.add_argument("--replay", metavar="JSONL", help="녹화 파일 재생(.jsonl / .jsonl.gz)")
    g.add_argument("--reset-usage", action="store_true",
                   help="LLM 비용 장부(~/.lolcoach/usage.json)를 0 으로 초기화하고 끝낸다(코치를 끈 상태에서)")
    ap.add_argument("--speed", type=float, default=1.0, help="재생 배속(0=대기 없이)")
    ap.add_argument("--record", metavar="OUT", help="폴 결과 녹화 파일(.jsonl[.gz])")
    ap.add_argument("--no-llm", action="store_true", help="LLM 코치 끄기")
    ap.add_argument("--no-vision", action="store_true", help="미니맵 인식 끄기")
    ap.add_argument("--no-reco", action="store_true", help="아이템 추천(백그라운드 엔진 계산) 끄기")
    ap.add_argument("--text-only", action="store_true", help="TTS 대신 콘솔 출력")
    ap.add_argument("--no-input", action="store_true", help="콘솔 입력 스레드 끄기")
    ap.add_argument("--config", metavar="YAML", help="사용자 설정 오버라이드 파일")
    ap.add_argument("--no-overlay", action="store_true", help="게임 위 오버레이 끄기(macOS)")
    ap.add_argument("--no-chat", action="store_true", help="채팅 읽기(화면 OCR) 끄기")
    ap.add_argument("--llm-model", metavar="MODEL", help="LLM 모델(설정 agent.model 대신, 예 claude-haiku-5-5)")
    a = ap.parse_args(argv)
    if a.reset_usage:
        return _reset_usage(lambda s: print(s, flush=True))
    opts = AppOptions(mode="replay" if a.replay else "live", replay_path=a.replay, speed=a.speed,
                      record_path=a.record, no_llm=a.no_llm, no_vision=a.no_vision, text_only=a.text_only,
                      no_input=a.no_input, no_reco=a.no_reco, config_path=a.config,
                      no_overlay=a.no_overlay, no_chat=a.no_chat, llm_model=a.llm_model)
    rc = _relaunch_in_bundle(opts, list(sys.argv[1:] if argv is None else argv))
    if rc is not None:
        return rc
    # 세션 로그는 실제로 앱을 돌리는 프로세스(앱 묶음 안 또는 묶음 없이 띄운 --live)에서만 연다 — 묶음을 띄우고 기다리는
    # 터미널 쪽은 위에서 이미 돌아갔다. 리플레이는 만들지 않는다(개발·테스트 실행이 실게임 로그를 밀어내지 않게).
    slog = _start_session_log(opts) if opts.mode == "live" else None
    try:
        app = CoachApp(opts)
        try:
            for line in app.build():
                opts.print_fn(line)
        except Exception as e:
            opts.print_fn(f"시작 실패: {type(e).__name__}: {e}")
            return 2
        opts.print_fn("입력: 질문을 치거나 '적 원딜 플' 같은 명령, /help. 종료: /quit 또는 Ctrl+C")
        try:
            n = app.run_with_overlay() if app.overlay_enabled else app.run()
        finally:
            app.shutdown()
        opts.print_fn(f"종료(상태 {n}개 처리, 알림 {app.alerts_pushed}개).")
        return 0
    finally:
        if slog is not None:
            slog.close()


if __name__ == "__main__":
    sys.exit(main())

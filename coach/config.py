"""coach 설정 로딩: 내장 ``coach/config/default.yaml`` + 사용자 오버라이드 깊은 병합.

오버라이드 위치(우선순위 높은 순):
  1. ``load_config(user_path=...)`` 인자
  2. 환경변수 ``LOLCOACH_CONFIG`` (YAML 파일 경로)
  3. ``~/.lolcoach/config.yaml``

주의: 같은 디렉터리에 ``coach/config/``(YAML 데이터 폴더, ``__init__.py`` 없음)가 있지만
일반 모듈 ``config.py`` 가 네임스페이스 패키지보다 우선하므로 ``import coach.config`` 는 이 파일이다.
``coach/config/`` 에 ``__init__.py`` 를 만들지 말 것.
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

CONFIG_DIR = Path(__file__).resolve().parent / "config"
DEFAULT_CONFIG_PATH = CONFIG_DIR / "default.yaml"
DEFAULT_RULES_PATH = CONFIG_DIR / "rules.yaml"
DEFAULT_TIMINGS_PATH = CONFIG_DIR / "timings.yaml"
USER_DIR = Path("~/.lolcoach").expanduser()
USER_CONFIG_PATH = USER_DIR / "config.yaml"
ENV_VAR = "LOLCOACH_CONFIG"


def deep_merge(base: dict, override: dict) -> dict:
    """``override`` 를 ``base`` 위에 재귀 병합한 새 dict 를 돌려준다(입력 불변).

    dict 끼리는 재귀, 그 외(리스트 포함)는 override 값으로 교체.
    """
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_yaml(path) -> dict:
    """YAML 파일을 dict 로 읽는다(없거나 비면 {}). safe_load 만 사용."""
    p = Path(path).expanduser()
    if not p.exists():
        return {}
    with p.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def load_timings(path=None) -> dict:
    """timings.yaml 을 읽는다(path None 이면 내장 파일)."""
    return load_yaml(path or DEFAULT_TIMINGS_PATH)


@dataclass(frozen=True)
class LiveConfig:
    """live 섹션 타입 뷰."""
    base_url: str
    poll_interval: float
    max_backoff: float
    connect_timeout: float
    read_timeout: float
    verify: Any
    cert_url: str
    cert_cache: str
    record: bool
    record_dir: str


@dataclass(frozen=True)
class RecoConfig:
    """reco 섹션 타입 뷰."""
    lambda_: float
    gamma: Optional[float]
    rank_by: Optional[str]          # None = 저장소 설정(settings.RANKING_RULE_OVERRIDES)을 따름
    budget_s: float
    target_weights: tuple


@dataclass(frozen=True)
class AgentConfig:
    """agent 섹션 타입 뷰."""
    enabled: bool
    model: str
    effort: str
    max_tokens: int
    max_tool_loops: int


@dataclass(frozen=True)
class VoiceConfig:
    """voice 섹션 타입 뷰."""
    tts: bool
    tts_engine: str
    stt: bool
    hotkey: str


@dataclass(frozen=True)
class VisionConfig:
    """vision 섹션 타입 뷰."""
    enabled: bool
    fps: float
    minimap_scale: int
    resolution: tuple


@dataclass(frozen=True)
class RulesConfig:
    """rules 섹션 타입 뷰(경로는 해석 완료된 Path)."""
    path: Path
    timings_path: Path
    backup_dir: Optional[Path]


class Config:
    """병합된 설정 dict 래퍼. ``get("live.poll_interval")`` 와 섹션별 타입 뷰를 제공한다."""

    def __init__(self, data: dict, sources: tuple = ()):
        """data: 병합 결과 dict. sources: 병합에 쓰인 파일 경로(디버그용)."""
        self.data = data
        self.sources = sources

    def get(self, dotted: str, default: Any = None) -> Any:
        """점 표기 경로로 값 조회. 없으면 default."""
        cur: Any = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def get_float(self, dotted: str, default: float = 0.0) -> float:
        """float 조회(변환 실패 시 default)."""
        try:
            return float(self.get(dotted, default))
        except (TypeError, ValueError):
            return default

    def get_int(self, dotted: str, default: int = 0) -> int:
        """int 조회(변환 실패 시 default)."""
        try:
            return int(self.get(dotted, default))
        except (TypeError, ValueError):
            return default

    def get_bool(self, dotted: str, default: bool = False) -> bool:
        """bool 조회. 문자열 "true/1/yes/on" 도 True."""
        v = self.get(dotted, default)
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on")
        return bool(v)

    def get_str(self, dotted: str, default: str = "") -> str:
        """str 조회(None 이면 default)."""
        v = self.get(dotted, None)
        return default if v is None else str(v)

    @property
    def live(self) -> LiveConfig:
        """live 섹션."""
        return LiveConfig(
            base_url=self.get_str("live.base_url", "https://127.0.0.1:2999"),
            poll_interval=self.get_float("live.poll_interval", 0.5),
            max_backoff=self.get_float("live.max_backoff", 5.0),
            connect_timeout=self.get_float("live.connect_timeout", 0.5),
            read_timeout=self.get_float("live.read_timeout", 1.0),
            verify=self.get("live.verify", "auto"),
            cert_url=self.get_str("live.cert_url"),
            cert_cache=self.get_str("live.cert_cache", "~/.lolcoach/riotgames.pem"),
            record=self.get_bool("live.record", False),
            record_dir=self.get_str("live.record_dir", "~/.lolcoach/recordings"),
        )

    @property
    def reco(self) -> RecoConfig:
        """reco 섹션."""
        g = self.get("reco.gamma")
        rb = self.get("reco.rank_by")
        return RecoConfig(
            lambda_=self.get_float("reco.lambda", 0.5),
            gamma=None if g is None else float(g),
            rank_by=None if rb is None else str(rb),
            budget_s=self.get_float("reco.budget_s", 3.0),
            target_weights=tuple(float(x) for x in (self.get("reco.target_weights") or ())),
        )

    @property
    def agent(self) -> AgentConfig:
        """agent 섹션."""
        return AgentConfig(
            enabled=self.get_bool("agent.enabled", True),
            model=self.get_str("agent.model", "claude-opus-5-5"),
            effort=self.get_str("agent.effort", "low"),
            max_tokens=self.get_int("agent.max_tokens", 400),
            max_tool_loops=self.get_int("agent.max_tool_loops", 3),
        )

    @property
    def voice(self) -> VoiceConfig:
        """voice 섹션."""
        return VoiceConfig(
            tts=self.get_bool("voice.tts", True),
            tts_engine=self.get_str("voice.tts_engine", "auto"),
            stt=self.get_bool("voice.stt", False),
            hotkey=self.get_str("voice.hotkey", ""),
        )

    @property
    def vision(self) -> VisionConfig:
        """vision 섹션."""
        return VisionConfig(
            enabled=self.get_bool("vision.enabled", False),
            fps=self.get_float("vision.fps", 2.0),
            minimap_scale=self.get_int("vision.minimap_scale", 33),
            resolution=tuple(self.get("vision.resolution") or (1920, 1080)),
        )

    @property
    def rules(self) -> RulesConfig:
        """rules 섹션(경로 None → 내장 파일)."""
        p = self.get("rules.path")
        t = self.get("rules.timings_path")
        b = self.get("rules.backup_dir")
        return RulesConfig(
            path=Path(p).expanduser() if p else DEFAULT_RULES_PATH,
            timings_path=Path(t).expanduser() if t else DEFAULT_TIMINGS_PATH,
            backup_dir=Path(b).expanduser() if b else None,
        )


def load_config(user_path=None, *, default_path=None, use_env: bool = True,
                use_home: bool = True) -> Config:
    """기본 설정 + 사용자 오버라이드를 병합해 Config 를 만든다.

    user_path: 명시 오버라이드 파일(최우선, 있으면 env/home 은 보지 않음).
    use_env / use_home: 테스트에서 실제 사용자 환경을 무시하려면 False.
    """
    base_p = Path(default_path) if default_path else DEFAULT_CONFIG_PATH
    data = load_yaml(base_p)
    sources = [str(base_p)]
    override_p = None
    if user_path:
        override_p = Path(user_path).expanduser()
    elif use_env and os.environ.get(ENV_VAR):
        override_p = Path(os.environ[ENV_VAR]).expanduser()
    elif use_home and USER_CONFIG_PATH.exists():
        override_p = USER_CONFIG_PATH
    if override_p is not None and override_p.exists():
        data = deep_merge(data, load_yaml(override_p))
        sources.append(str(override_p))
    return Config(data, tuple(sources))

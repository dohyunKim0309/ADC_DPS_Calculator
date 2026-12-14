"""coach.config — 기본 설정 로드, 사용자 오버라이드 깊은 병합, 타입 접근자."""
from pathlib import Path

import yaml

from coach.config import (DEFAULT_RULES_PATH, DEFAULT_TIMINGS_PATH, deep_merge, load_config, load_timings)


def test_defaults():
    """내장 default.yaml 값."""
    c = load_config(use_env=False, use_home=False)
    assert c.live.poll_interval == 0.5 and c.live.base_url == "https://127.0.0.1:2999"
    assert c.agent.model == "claude-opus-5-5" and c.agent.effort == "low" and c.agent.enabled
    assert c.reco.gamma is None and c.reco.target_weights == (0.5, 0.3, 0.2)
    assert c.reco.rank_by is None          # null = 저장소 설정(settings.RANKING_RULE_OVERRIDES)을 따름
    assert c.vision.enabled is False and c.vision.resolution == (1920, 1080)
    assert c.voice.tts is True and c.voice.hotkey
    assert c.rules.path == DEFAULT_RULES_PATH and c.rules.timings_path == DEFAULT_TIMINGS_PATH
    assert c.get("nope.nothing", 7) == 7


def test_user_override_deep_merge(tmp_path):
    """오버라이드 파일은 지정 키만 바꾼다."""
    p = tmp_path / "user.yaml"
    p.write_text(yaml.safe_dump({"live": {"poll_interval": 1.0}, "agent": {"enabled": "false"},
                                 "rules": {"path": str(tmp_path / "my_rules.yaml")}}), encoding="utf-8")
    c = load_config(p)
    assert c.live.poll_interval == 1.0 and c.live.max_backoff == 5.0
    assert c.agent.enabled is False and c.agent.model == "claude-opus-5-5"
    assert c.rules.path == tmp_path / "my_rules.yaml"
    assert str(p) in c.sources


def test_env_override(tmp_path, monkeypatch):
    """LOLCOACH_CONFIG 환경변수 경로."""
    p = tmp_path / "env.yaml"
    p.write_text("vision:\n  enabled: true\n  fps: 5\n", encoding="utf-8")
    monkeypatch.setenv("LOLCOACH_CONFIG", str(p))
    c = load_config(use_home=False)
    assert c.vision.enabled is True and c.vision.fps == 5.0


def test_deep_merge_does_not_mutate():
    """입력 dict 불변, 리스트는 통째 교체."""
    a = {"x": {"y": 1, "z": [1, 2]}}
    b = {"x": {"z": [3]}}
    m = deep_merge(a, b)
    assert m == {"x": {"y": 1, "z": [3]}} and a == {"x": {"y": 1, "z": [1, 2]}}


def test_missing_files_are_empty(tmp_path):
    """없는 파일은 빈 dict; 내장 timings 로드."""
    c = load_config(tmp_path / "none.yaml", default_path=tmp_path / "none2.yaml")
    assert c.data == {} and c.live.poll_interval == 0.5
    assert "waves" in load_timings()

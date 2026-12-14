"""LSUIElement 앱 묶음 도구(coach.overlay.bundle) — 실제 codesign·open 없이.

진짜 묶음은 `~/.lolcoach/LoLCoach.app` 에만 만든다. 테스트는 임시 폴더에 `.app` 이 아닌 이름으로
같은 구조를 쓰고(LaunchServices 등록 방지), 서명은 가짜 함수로 흉내 낸다.
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from coach.overlay import bundle
from coach.overlay.bundle import (BUNDLE_ID, BUNDLE_PATH, ensure_bundle, in_bundle,
                                  relaunch_command)


class FakeCodesign:
    """codesign 흉내: 호출을 기록하고 _CodeSignature 를 만든다."""

    def __init__(self, ok=True):
        self.calls = []
        self.ok = ok

    def __call__(self, path: Path) -> bool:
        self.calls.append(Path(path))
        if self.ok:
            sig = Path(path) / "Contents" / "_CodeSignature"
            sig.mkdir(parents=True, exist_ok=True)
            (sig / "CodeResources").write_text("fake", encoding="utf-8")
        return self.ok


def test_bundle_plist_and_command(tmp_path):
    sign = FakeCodesign()
    target = tmp_path / "LoLCoachTest"
    out = ensure_bundle("/venv/bin/python", "/my repo/ADC", path=target, codesign=sign)
    assert out == target

    info = plistlib.loads((target / "Contents" / "Info.plist").read_bytes())
    assert info["LSUIElement"] is True
    assert info["CFBundleIdentifier"] == BUNDLE_ID == "local.lolcoach.coach"
    assert info["CFBundleExecutable"] == "run"
    assert info["CFBundlePackageType"] == "APPL"
    assert info["NSMicrophoneUsageDescription"]          # 앱 묶음이 마이크를 쓰려면 필요

    run = target / "Contents" / "MacOS" / "run"
    assert os.access(run, os.X_OK)
    text = run.read_text(encoding="utf-8")
    assert "LOLCOACH_IN_BUNDLE=1" in text
    assert "'/my repo/ADC'" in text                        # 공백 경로는 따옴표
    assert "-m coach" in text and '"$@"' in text
    assert sign.calls == [target]

    assert BUNDLE_PATH == Path("~/.lolcoach/LoLCoach.app").expanduser()
    tty = "/dev/ttys003"
    # -g: 앱을 앞으로 가져오지 않는다(롤 포커스 유지). 넘길 환경변수가 없으면 --env 도 없다.
    assert relaunch_command(["--live", "--no-llm"], tty, environ={}) == [
        "open", "-W", "-n", "-g", "--stdin", tty, "--stdout", tty, "--stderr", tty,
        str(BUNDLE_PATH), "--args", "--live", "--no-llm"]
    assert relaunch_command([], tty, environ={})[-2:] == [str(BUNDLE_PATH), "--args"]


def test_relaunch_passes_whitelisted_env(monkeypatch):
    """`open` 으로 뜬 앱은 터미널 환경을 안 받는다 → LOLCOACH_*·ANTHROPIC_* 만 --env 로 넘긴다."""
    env = {"LOLCOACH_DATA_DIR": "/data dir", "ANTHROPIC_API_KEY": "sk-test-secret",
           "ANTHROPIC_BASE_URL": "https://x/?a=b", "PATH": "/usr/bin", "HOME": "/Users/u",
           "OPENAI_API_KEY": "nope", "MY_LOLCOACH_X": "nope", "lolcoach_lower": "nope",
           "XANTHROPIC_Y": "nope"}
    tty = "/dev/ttys009"
    cmd = relaunch_command(["--live"], tty, environ=env)
    pairs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--env"]
    assert pairs == ["ANTHROPIC_API_KEY=sk-test-secret", "ANTHROPIC_BASE_URL=https://x/?a=b",
                     "LOLCOACH_DATA_DIR=/data dir"]                       # 이름순, 값 그대로(셸 없이 argv)
    for bad in ("PATH", "HOME", "OPENAI_API_KEY", "MY_LOLCOACH_X", "lolcoach_lower", "XANTHROPIC_Y"):
        assert not any(a.startswith(bad + "=") for a in cmd)
    # --env 는 open 옵션 자리(묶음 경로·--args 앞)에 있다
    assert cmd.index("--env") < cmd.index(str(BUNDLE_PATH)) < cmd.index("--args")
    assert cmd[:4] == ["open", "-W", "-n", "-g"] and cmd[-2:] == ["--args", "--live"]
    # 기본 환경(os.environ)에서도 같은 규칙
    monkeypatch.setenv("LOLCOACH_ENVTEST", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "nope")
    default = relaunch_command([], tty)
    assert "LOLCOACH_ENVTEST=1" in default and not any(a.startswith("OPENAI_API_KEY=") for a in default)
    # 로그용 가림: 값은 어디에도 남지 않는다
    shown = " ".join(bundle.redact_command(cmd))
    assert "sk-test-secret" not in shown and "/data dir" not in shown
    assert "ANTHROPIC_API_KEY=***" in shown and "--args --live" in shown


def test_bundle_rewrites_only_on_change(tmp_path):
    sign = FakeCodesign()
    target = tmp_path / "b"
    ensure_bundle("/venv/bin/python", "/repo", path=target, codesign=sign)
    plist = target / "Contents" / "Info.plist"
    run = target / "Contents" / "MacOS" / "run"
    before = (plist.stat().st_mtime_ns, run.stat().st_mtime_ns)

    ensure_bundle("/venv/bin/python", "/repo", path=target, codesign=sign)
    assert len(sign.calls) == 1                              # 같으면 다시 쓰지도 서명하지도 않는다
    assert (plist.stat().st_mtime_ns, run.stat().st_mtime_ns) == before

    ensure_bundle("/other/python", "/repo", path=target, codesign=sign)
    assert len(sign.calls) == 2                              # 바뀌면 다시 쓰고 다시 서명
    assert "/other/python" in run.read_text(encoding="utf-8")


def test_bundle_resigns_when_signature_missing(tmp_path):
    bad = FakeCodesign(ok=False)
    target = tmp_path / "b"
    ensure_bundle("/venv/bin/python", "/repo", path=target, codesign=bad)   # 서명 실패해도 예외 없음
    good = FakeCodesign()
    ensure_bundle("/venv/bin/python", "/repo", path=target, codesign=good)  # 내용은 같지만 서명이 없으니 다시
    assert good.calls == [target]


def test_in_bundle(monkeypatch):
    monkeypatch.setenv("LOLCOACH_IN_BUNDLE", "1")
    assert in_bundle() is True
    monkeypatch.setenv("LOLCOACH_IN_BUNDLE", "0")
    assert in_bundle() is False
    monkeypatch.delenv("LOLCOACH_IN_BUNDLE", raising=False)
    assert in_bundle() is False


@pytest.mark.skipif(sys.platform == "win32", reason="sh 실행 스크립트")
def test_bundle_run_script_executes(tmp_path):
    """실행 스크립트가 환경변수·작업 폴더·인자를 그대로 넘기는지 가짜 python 으로 확인."""
    fakepy = tmp_path / "fake python"
    fakepy.write_text('#!/bin/sh\necho "$LOLCOACH_IN_BUNDLE|$(pwd -P)|$*"\n', encoding="utf-8")
    fakepy.chmod(0o755)
    repo = tmp_path / "repo dir"
    repo.mkdir()
    target = tmp_path / "b"
    ensure_bundle(str(fakepy), str(repo), path=target, codesign=FakeCodesign())
    out = subprocess.run([str(target / "Contents" / "MacOS" / "run"), "--live", "a b"],
                         capture_output=True, text=True, timeout=10, env={"PATH": "/usr/bin:/bin"})
    assert out.returncode == 0, out.stderr
    flag, cwd, args = out.stdout.strip().split("|")
    assert flag == "1"
    assert Path(cwd) == repo.resolve()
    assert args == "-u -m coach --live a b"


def test_current_tty_without_terminal():
    """터미널이 아니면(파이프·닫힌 fd) None — 예외 없이."""
    assert bundle.current_tty(fd=10_000) is None           # 열리지 않은 fd
    r, w = os.pipe()
    try:
        assert bundle.current_tty(fd=r) is None
    finally:
        os.close(r)
        os.close(w)

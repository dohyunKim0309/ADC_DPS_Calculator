"""LSUIElement 앱 묶음 도구(coach.overlay.bundle) — 실제 codesign·open 없이.

진짜 묶음은 `~/.lolcoach/LoLCoach.app` 에만 만든다. 테스트는 임시 폴더에 `.app` 이 아닌 이름으로
같은 구조를 쓰고(LaunchServices 등록 방지), 서명은 가짜 함수로 흉내 낸다.

묶음의 실행 파일은 인터프리터 바이너리의 **복사본**이다(스크립트가 python 을 exec 하면 TCC 가 python 의 서명을
보고 LoLCoach 권한을 쓰지 못한다 — 2026-12-14 컨트롤러 확인). 테스트는 가짜 '인터프리터' 파일과 venv 모양
폴더를 만들어 복사·설정 파일을 확인하고, 진짜 인터프리터 복사본이 실제로 도는지는 macOS 에서 한 번 돌려 본다.
"""
from __future__ import annotations

import json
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


def _fake_python(tmp_path: Path, name: str = "real", payload: bytes = b"\xcf\xfa\xed\xfe fake interpreter"):
    """가짜 인터프리터: `<name>/bin/python3.10`(진짜 바이너리 자리) + venv `venv/bin/python` → 그 파일로의 심볼릭 링크,
    venv 의 `lib/python3.10/site-packages`. (venv 파이썬 경로, 진짜 파일, site-packages) 를 돌려준다."""
    real = tmp_path / name / "bin" / "python3.10"
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_bytes(payload)
    real.chmod(0o755)
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    link = venv / "bin" / "python"
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(real)
    sp = venv / "lib" / "python3.10" / "site-packages"
    sp.mkdir(parents=True, exist_ok=True)
    return link, real, sp


def _pyvenv(cfg: Path) -> dict:
    out = {}
    for line in cfg.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def test_bundle_layout_copies_interpreter(tmp_path):
    """실행 파일 = 진짜 인터프리터 바이너리의 복사본(심볼릭 링크를 따라감), venv 연결은 pyvenv.cfg + .pth."""
    py, real, sp = _fake_python(tmp_path)
    sign = FakeCodesign()
    target = tmp_path / "LoLCoachTest"
    out = ensure_bundle(str(py), "/my repo/ADC", path=target, codesign=sign, version="3.10.21",
                        site_packages=str(sp))
    assert out == target
    contents = target / "Contents"

    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert info["LSUIElement"] is True
    assert info["CFBundleIdentifier"] == BUNDLE_ID == "local.lolcoach.coach"
    assert info["CFBundleExecutable"] == "LoLCoach"
    assert info["CFBundlePackageType"] == "APPL"
    assert info["NSMicrophoneUsageDescription"]          # 앱 묶음이 마이크를 쓰려면 필요

    exe = contents / "MacOS" / "LoLCoach"
    assert exe.is_file() and not exe.is_symlink() and os.access(exe, os.X_OK)
    assert exe.read_bytes() == real.read_bytes()            # 스크립트가 아니라 인터프리터 자체
    assert sorted(p.name for p in (contents / "MacOS").iterdir()) == ["LoLCoach"]

    cfg = _pyvenv(contents / "pyvenv.cfg")                  # site.py 가 실행 파일 폴더의 부모에서 찾는다
    assert cfg == {"home": str(real.parent), "include-system-site-packages": "false", "version": "3.10.21"}

    site_dir = contents / "lib" / "python3.10" / "site-packages"
    assert site_dir.is_dir() and not site_dir.is_symlink()  # 묶음 밖을 가리키는 링크는 codesign --strict 가 거부
    pth = site_dir / "lolcoach-venv.pth"
    line = pth.read_text(encoding="utf-8").strip()
    assert line == f"import site; site.addsitedir({str(sp)!a})"
    assert sign.calls == [target]


def test_relaunch_command_runs_interpreter_args():
    """`--args` 뒤는 인터프리터 인자(-u -m coach) + 코치 인자. 묶음 안 설정은 --env 로 고정해서 넘긴다."""
    assert BUNDLE_PATH == Path("~/.lolcoach/LoLCoach.app").expanduser()
    tty = "/dev/ttys003"
    cmd = relaunch_command(["--live", "--no-llm"], tty, repo="/my repo/ADC", environ={})
    # -g: 앱을 앞으로 가져오지 않는다(롤 포커스 유지).
    assert cmd == [
        "open", "-W", "-n", "-g",
        "--env", "LOLCOACH_IN_BUNDLE=1", "--env", "LOLCOACH_REPO=/my repo/ADC",
        "--env", "PYTHONIOENCODING=utf-8", "--env", "PYTHONPATH=/my repo/ADC", "--env", "PYTHONUNBUFFERED=1",
        "--stdin", tty, "--stdout", tty, "--stderr", tty,
        str(BUNDLE_PATH), "--args", "-u", "-m", "coach", "--live", "--no-llm"]
    assert relaunch_command([], tty, repo="/r", environ={})[-5:] == [
        str(BUNDLE_PATH), "--args", "-u", "-m", "coach"]


def test_relaunch_passes_whitelisted_env(monkeypatch):
    """`open` 으로 뜬 앱은 터미널 환경을 안 받는다 → LOLCOACH_*·ANTHROPIC_* 만 --env 로 넘긴다(고정 값이 우선)."""
    env = {"LOLCOACH_DATA_DIR": "/data dir", "ANTHROPIC_API_KEY": "sk-test-secret",
           "ANTHROPIC_BASE_URL": "https://x/?a=b", "PATH": "/usr/bin", "HOME": "/Users/u",
           "OPENAI_API_KEY": "nope", "MY_LOLCOACH_X": "nope", "lolcoach_lower": "nope",
           "XANTHROPIC_Y": "nope", "PYTHONPATH": "/elsewhere", "PYTHONHOME": "/nope",
           "LOLCOACH_REPO": "/stale", "LOLCOACH_IN_BUNDLE": "0"}
    tty = "/dev/ttys009"
    cmd = relaunch_command(["--live"], tty, repo="/repo", environ=env)
    pairs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--env"]
    assert pairs == ["ANTHROPIC_API_KEY=sk-test-secret", "ANTHROPIC_BASE_URL=https://x/?a=b",
                     "LOLCOACH_DATA_DIR=/data dir", "LOLCOACH_IN_BUNDLE=1", "LOLCOACH_REPO=/repo",
                     "PYTHONIOENCODING=utf-8", "PYTHONPATH=/repo", "PYTHONUNBUFFERED=1"]  # 이름순, 이름당 하나
    for bad in ("PATH", "HOME", "OPENAI_API_KEY", "MY_LOLCOACH_X", "lolcoach_lower", "XANTHROPIC_Y", "PYTHONHOME"):
        assert not any(a.startswith(bad + "=") for a in cmd)
    # --env 는 open 옵션 자리(묶음 경로·--args 앞)에 있다
    assert cmd.index("--env") < cmd.index(str(BUNDLE_PATH)) < cmd.index("--args")
    assert cmd[:4] == ["open", "-W", "-n", "-g"] and cmd[-5:] == ["--args", "-u", "-m", "coach", "--live"]
    # 기본 환경(os.environ)·기본 저장소(이 저장소)에서도 같은 규칙
    monkeypatch.setenv("LOLCOACH_ENVTEST", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "nope")
    default = relaunch_command([], tty)
    repo_root = str(Path(bundle.__file__).resolve().parents[2])
    assert "LOLCOACH_ENVTEST=1" in default and not any(a.startswith("OPENAI_API_KEY=") for a in default)
    assert f"PYTHONPATH={repo_root}" in default and f"LOLCOACH_REPO={repo_root}" in default
    # 로그용 가림: 값은 어디에도 남지 않는다
    shown = " ".join(bundle.redact_command(cmd))
    assert "sk-test-secret" not in shown and "/data dir" not in shown
    assert "ANTHROPIC_API_KEY=***" in shown and "--args -u -m coach --live" in shown


def test_bundle_rewrites_only_on_change(tmp_path):
    """입력(인터프리터 경로·내용, 버전, site-packages, plist)이 같으면 아무것도 다시 쓰거나 서명하지 않는다 —
    다시 서명하면 cdhash 가 바뀌어 macOS 가 준 권한을 잊는다. 바뀌었을 때만 다시 만들고, 그때 한 줄 알린다."""
    py, real, sp = _fake_python(tmp_path)
    sign = FakeCodesign()
    said = []
    target = tmp_path / "b"
    kw = dict(path=target, codesign=sign, version="3.10.21", site_packages=str(sp), say=said.append)
    ensure_bundle(str(py), "/repo", **kw)
    assert len(sign.calls) == 1 and len(said) == 1           # 처음 만들 때도 한 줄(권한을 줘야 한다)
    assert "권한" in said[0]
    contents = target / "Contents"
    files = [contents / "Info.plist", contents / "MacOS" / "LoLCoach", contents / "pyvenv.cfg",
             contents / "lib" / "python3.10" / "site-packages" / "lolcoach-venv.pth"]
    before = [f.stat().st_mtime_ns for f in files]

    ensure_bundle(str(py), "/repo", **kw)
    assert len(sign.calls) == 1 and len(said) == 1           # 같으면 다시 쓰지도 서명하지도 않는다
    assert [f.stat().st_mtime_ns for f in files] == before

    real.write_bytes(b"\xcf\xfa\xed\xfe interpreter v2")      # 같은 경로, 내용만 바뀜(uv 재설치 등)
    ensure_bundle(str(py), "/repo", **kw)
    assert len(sign.calls) == 2 and len(said) == 2
    assert (contents / "MacOS" / "LoLCoach").read_bytes() == b"\xcf\xfa\xed\xfe interpreter v2"
    assert "다시" in said[1] and "권한" in said[1]

    py2, real2, _ = _fake_python(tmp_path, name="other")      # 다른 인터프리터
    ensure_bundle(str(py2), "/repo", **kw)
    assert len(sign.calls) == 3
    assert _pyvenv(contents / "pyvenv.cfg")["home"] == str(real2.parent)

    ensure_bundle(str(py2), "/repo", **{**kw, "version": "3.10.22"})  # 버전(pyvenv.cfg) 바뀜
    assert len(sign.calls) == 4 and _pyvenv(contents / "pyvenv.cfg")["version"] == "3.10.22"
    ensure_bundle(str(py2), "/repo", **kw)
    assert len(sign.calls) == 5


def test_bundle_replaces_old_script_bundle(tmp_path):
    """옛 묶음(실행 파일 = sh 스크립트 `run`)을 새 구조로 바꾸고 스크립트는 지운다."""
    py, real, sp = _fake_python(tmp_path)
    target = tmp_path / "b"
    macos = target / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    (macos / "run").write_text("#!/bin/sh\nexec python -m coach\n", encoding="utf-8")
    old = plistlib.loads(bundle.info_plist())
    old["CFBundleExecutable"] = "run"
    (target / "Contents" / "Info.plist").write_bytes(plistlib.dumps(old, sort_keys=True))
    FakeCodesign()(target)                                    # 옛 서명이 있는 상태
    sign = FakeCodesign()
    ensure_bundle(str(py), "/repo", path=target, codesign=sign, version="3.10.21", site_packages=str(sp))
    assert not (macos / "run").exists()
    assert sorted(p.name for p in macos.iterdir()) == ["LoLCoach"]
    assert plistlib.loads((target / "Contents" / "Info.plist").read_bytes())["CFBundleExecutable"] == "LoLCoach"
    assert sign.calls == [target]


def test_bundle_resigns_when_signature_missing(tmp_path):
    py, real, sp = _fake_python(tmp_path)
    kw = dict(version="3.10.21", site_packages=str(sp))
    bad = FakeCodesign(ok=False)
    target = tmp_path / "b"
    ensure_bundle(str(py), "/repo", path=target, codesign=bad, **kw)   # 서명 실패해도 예외 없음
    good = FakeCodesign()
    ensure_bundle(str(py), "/repo", path=target, codesign=good, **kw)  # 내용은 같지만 서명이 없으니 다시
    assert good.calls == [target]


def test_bundle_failed_sign_retries_next_time(tmp_path):
    """서명 있음 → 입력 변경 + 서명 실패 → 다음 호출에서 다시 서명. 옛 `_CodeSignature/CodeResources` 가 남아
    '서명됨'으로 고착되면 묶음이 서명 없는(=권한이 안 붙는) 상태로 조용히 남는다(리뷰 Fix B-1)."""
    py, real, sp = _fake_python(tmp_path)
    target = tmp_path / "b"
    said = []
    kw = dict(path=target, version="3.10.21", site_packages=str(sp), say=said.append)
    ensure_bundle(str(py), "/repo", codesign=FakeCodesign(), **kw)
    sig = target / "Contents" / "_CodeSignature" / "CodeResources"
    assert sig.is_file()

    real.write_bytes(b"\xcf\xfa\xed\xfe interpreter v2")
    ensure_bundle(str(py), "/repo", codesign=FakeCodesign(ok=False), **kw)
    assert not sig.exists()                                   # 실패하면 서명 표시를 지운다
    assert "다음 실행에서 다시 서명" in said[-1]

    good = FakeCodesign()
    ensure_bundle(str(py), "/repo", codesign=good, **kw)      # 내용은 이미 새것 — 서명만 다시
    assert good.calls == [target] and sig.is_file()
    assert "서명만" in said[-1] and "만들고" not in said[-1]
    again = FakeCodesign()
    ensure_bundle(str(py), "/repo", codesign=again, **kw)
    assert again.calls == [] and len(said) == 3


def test_bundle_interrupted_before_sign_retries(tmp_path):
    """쓰기와 서명 사이에 끊겨도(Ctrl+C·kill) 다음 호출이 다시 서명한다 — 첫 변경을 쓰기 전에 서명 표시를 지운다."""
    py, real, sp = _fake_python(tmp_path)
    target = tmp_path / "b"
    kw = dict(path=target, version="3.10.21", site_packages=str(sp))
    ensure_bundle(str(py), "/repo", codesign=FakeCodesign(), **kw)
    sig = target / "Contents" / "_CodeSignature" / "CodeResources"
    real.write_bytes(b"\xcf\xfa\xed\xfe interpreter v3")

    def interrupted(path):
        assert not sig.exists()                               # 서명 직전에는 이미 지워져 있다
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        ensure_bundle(str(py), "/repo", codesign=interrupted, **kw)
    good = FakeCodesign()
    ensure_bundle(str(py), "/repo", codesign=good, **kw)
    assert good.calls == [target] and sig.is_file()


def test_bundle_ignores_ds_store(tmp_path):
    """Finder 가 남긴 `.DS_Store` 는 변경이 아니다(codesign 도 무시) — 지우지도, 다시 서명하지도 않는다."""
    py, real, sp = _fake_python(tmp_path)
    target = tmp_path / "b"
    kw = dict(path=target, version="3.10.21", site_packages=str(sp))
    ensure_bundle(str(py), "/repo", codesign=FakeCodesign(), **kw)
    ds = target / "Contents" / "MacOS" / ".DS_Store"
    ds.write_bytes(b"finder")
    assert bundle.bundle_changes(str(py), **kw) == []
    sign = FakeCodesign()
    ensure_bundle(str(py), "/repo", codesign=sign, **kw)
    assert sign.calls == [] and ds.is_file()


def test_bundle_site_packages_realpath(tmp_path):
    """site-packages 경로는 realpath 로 맞춰 쓴다 — 같은 폴더를 다른 별칭(심볼릭 링크)으로 넘겨도 다시 서명하지 않는다."""
    py, real, sp = _fake_python(tmp_path)
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path / "venv")
    via = alias / "lib" / "python3.10" / "site-packages"
    target = tmp_path / "b"
    sign = FakeCodesign()
    kw = dict(path=target, codesign=sign, version="3.10.21")
    ensure_bundle(str(py), "/repo", site_packages=str(via), **kw)
    pth = target / "Contents" / "lib" / "python3.10" / "site-packages" / "lolcoach-venv.pth"
    assert pth.read_text(encoding="utf-8").strip() == f"import site; site.addsitedir({os.path.realpath(sp)!a})"
    ensure_bundle(str(py), "/repo", site_packages=str(sp), **kw)
    assert len(sign.calls) == 1


def test_bundle_changes_dry_run(tmp_path):
    """`bundle_changes` 는 ensure_bundle 이 할 일을 쓰지 않고 돌려준다([] = 다시 만들기·서명 없음)."""
    py, real, sp = _fake_python(tmp_path)
    target = tmp_path / "b"
    kw = dict(path=target, version="3.10.21", site_packages=str(sp))
    assert bundle.bundle_changes(str(py), **kw) and not target.exists()       # 아무것도 쓰지 않는다
    ensure_bundle(str(py), "/repo", codesign=FakeCodesign(), **kw)
    assert bundle.bundle_changes(str(py), **kw) == []
    exe = target / "Contents" / "MacOS" / "LoLCoach"
    real.write_bytes(b"\xcf\xfa\xed\xfe interpreter v2")
    assert "MacOS/LoLCoach" in bundle.bundle_changes(str(py), **kw)
    assert exe.read_bytes() != real.read_bytes()                               # 여전히 옛 복사본
    real.write_bytes(b"\xcf\xfa\xed\xfe fake interpreter")                     # 원래대로
    assert bundle.bundle_changes(str(py), **kw) == []
    (target / "Contents" / "_CodeSignature" / "CodeResources").unlink()
    assert bundle.bundle_changes(str(py), **kw) == ["_CodeSignature"]


def test_bundle_missing_interpreter_raises(tmp_path):
    """인터프리터를 못 읽으면 OSError — 호출자(_relaunch_in_bundle)는 묶음 없이 이 프로세스에서 띄운다."""
    with pytest.raises(OSError):
        ensure_bundle(str(tmp_path / "nope" / "python"), "/repo", path=tmp_path / "b", codesign=FakeCodesign(),
                      version="3.10.21", site_packages=str(tmp_path))


def test_codesign_adhoc_commands(tmp_path):
    """서명: Contents 바로 아래 pyvenv.cfg 는 codesign 이 '중첩 코드'로 보므로 먼저 따로 서명하고, 그다음 묶음 전체를
    번들 ID 를 식별자로 서명한다(`codesign -dv` → Identifier=local.lolcoach.coach)."""
    target = tmp_path / "b"
    (target / "Contents").mkdir(parents=True)
    (target / "Contents" / "pyvenv.cfg").write_text("home = /x\n", encoding="utf-8")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    assert bundle.codesign_adhoc(target, run=run) is True
    assert calls == [
        ["codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID + ".pyvenv",
         str(target / "Contents" / "pyvenv.cfg")],
        ["codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID, str(target)]]

    def fail(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, "", "boom")
    assert bundle.codesign_adhoc(target, run=fail) is False


def test_in_bundle(monkeypatch):
    monkeypatch.setenv("LOLCOACH_IN_BUNDLE", "1")
    assert in_bundle() is True
    monkeypatch.setenv("LOLCOACH_IN_BUNDLE", "0")
    assert in_bundle() is False
    monkeypatch.delenv("LOLCOACH_IN_BUNDLE", raising=False)
    assert in_bundle() is False


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 인터프리터 복사본(정적 링크 uv python) 확인")
def test_bundle_copied_interpreter_runs(tmp_path):
    """지금 인터프리터로 묶음을 만들어(서명은 가짜) 복사본을 직접 돌린다: sys.prefix = Contents, 표준 라이브러리는
    원래 설치(base_prefix), venv 패키지(yaml)를 import 할 수 있다."""
    target = tmp_path / "b"
    ensure_bundle(sys.executable, "/repo", path=target, codesign=FakeCodesign())
    exe = target / "Contents" / "MacOS" / "LoLCoach"
    code = "import sys, json, yaml; print(json.dumps([sys.prefix, sys.base_prefix, sys.executable]))"
    out = subprocess.run([str(exe), "-c", code], capture_output=True, text=True, timeout=60,
                         env={"PATH": "/usr/bin:/bin"})
    assert out.returncode == 0, out.stderr
    prefix, base, executable = json.loads(out.stdout.strip().splitlines()[-1])
    assert Path(prefix) == target / "Contents"
    assert Path(base).resolve() == Path(sys.base_prefix).resolve()
    assert Path(executable) == exe


def test_current_tty_without_terminal():
    """터미널이 아니면(파이프·닫힌 fd) None — 예외 없이."""
    assert bundle.current_tty(fd=10_000) is None           # 열리지 않은 fd
    r, w = os.pipe()
    try:
        assert bundle.current_tty(fd=r) is None
    finally:
        os.close(r)
        os.close(w)

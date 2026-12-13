"""LSUIElement 앱 묶음으로 코치를 다시 띄우는 도구(스펙 §5 함정 4, §6.1).

왜: 롤이 맨 앞이면 macOS 게임 모드가 터미널에서 띄운 python 을 백그라운드로 취급해 타이머 8~14Hz,
WKWebView 2.5fps 로 떨어진다. LSUIElement `.app` 묶음을 `open`(LaunchServices)으로 실행하면 앱으로
분류되어 60Hz/60fps 가 나온다(2026-12-14 시험 창 측정 + 사용자 확인).

- 묶음은 고정 경로 `~/.lolcoach/LoLCoach.app` 하나. 내용이 바뀔 때만 다시 쓰고 ad-hoc 서명(`codesign -s -`)한다.
  [Hypothesis] 경로·번들 ID·내용이 같으면 서명(cdhash)이 같아 TCC 권한(화면 기록·입력 모니터링·마이크)이
  다시 묻지 않고 유지된다(스펙 §13).
- 실행 파일 `Contents/MacOS/run` 은 sh 스크립트: `LOLCOACH_IN_BUNDLE=1` 을 켜고 저장소로 cd 한 뒤
  `.venv` python 으로 `-m coach "$@"` 를 exec 한다(시험 묶음과 같은 구조).
- 터미널 입출력은 `open -W --stdin/--stdout/--stderr <tty>` 로 잇는다(`relaunch_command`).
  [Hypothesis] 이 방식으로도 게임 모드에서 `app<…>` 로 분류된다(스펙 §13 — Task 8 실게임 확인).
  `-g` 로 앱을 앞으로 가져오지 않는다(롤 포커스 유지 — 호스트의 0.6초 포커스 되돌리기는 대비책으로 남김).
- `open` 으로 뜬 앱은 터미널의 환경변수를 물려받지 않는다. `LOLCOACH_*`·`ANTHROPIC_*` 만 `--env NAME=VALUE`
  로 넘긴다(컨트롤러 결정 2026-12-14). 명령에 키 값이 들어가므로 **명령 자체를 출력·기록하지 말 것** —
  보여 줘야 하면 `redact_command` 를 쓴다.
"""

from __future__ import annotations

import logging
import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping, Optional

log = logging.getLogger("coach.overlay")

BUNDLE_PATH = Path("~/.lolcoach/LoLCoach.app").expanduser()
BUNDLE_ID = "local.lolcoach.coach"
BUNDLE_NAME = "LoLCoach"
EXECUTABLE = "run"
IN_BUNDLE_ENV = "LOLCOACH_IN_BUNDLE"
# 앱 묶음으로 넘길 환경변수 이름 접두어(대소문자 구분). 값은 출력·로그 금지.
ENV_PASS_PREFIXES = ("LOLCOACH_", "ANTHROPIC_")
MIC_USAGE = "푸시투토크 음성 명령을 받아쓰려면 마이크가 필요합니다."


def info_plist() -> bytes:
    """Info.plist 바이트(고정 내용 — 같은 입력이면 같은 바이트라 '바뀔 때만 다시 쓰기'가 성립)."""
    info = {
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleName": BUNDLE_NAME,
        "CFBundleDisplayName": BUNDLE_NAME,
        "CFBundleExecutable": EXECUTABLE,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "0.1",
        "CFBundleVersion": "1",
        "LSUIElement": True,                       # Dock 아이콘 없음 + 앱으로 분류(게임 모드 감속 회피)
        "NSHighResolutionCapable": True,
        # 앱 묶음이 '책임 프로세스'가 되므로 마이크 사용 설명이 없으면 TCC 가 마이크를 막는다
        "NSMicrophoneUsageDescription": MIC_USAGE,
    }
    return plistlib.dumps(info, sort_keys=True)


def run_script(python: str, repo: str) -> str:
    """실행 파일 내용. python·repo 는 따옴표 처리(공백 경로 허용)."""
    return (
        "#!/bin/sh\n"
        "# LoLCoach 앱 묶음 실행 파일 — coach/overlay/bundle.py 가 만든다(손으로 고치지 말 것).\n"
        f"export {IN_BUNDLE_ENV}=1\n"
        "export PYTHONUNBUFFERED=1\n"
        "export PYTHONIOENCODING=utf-8\n"
        f"cd {shlex.quote(str(repo))} || exit 1\n"
        f'exec {shlex.quote(str(python))} -u -m coach "$@"\n'
    )


def codesign_adhoc(path: Path) -> bool:
    """`codesign --force --sign - <path>` (ad-hoc). 성공 여부만 돌려준다(예외 없음)."""
    try:
        r = subprocess.run(["codesign", "--force", "--sign", "-", str(path)],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("[overlay] 앱 묶음 서명 실패: %s", e)
        return False
    if r.returncode != 0:
        log.warning("[overlay] 앱 묶음 서명 실패(%s): %s", r.returncode, (r.stderr or "").strip())
        return False
    return True


def _write_if_changed(p: Path, data: bytes, mode: Optional[int] = None) -> bool:
    """내용이 다를 때만 원자적으로 쓴다. 바꿨으면 True."""
    try:
        if p.is_file() and p.read_bytes() == data and (mode is None or (p.stat().st_mode & 0o777) == mode):
            return False
    except OSError:
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, p)
    return True


def ensure_bundle(python: str, repo: str, *, path: Optional[Path] = None,
                  codesign: Optional[Callable[[Path], bool]] = None) -> Path:
    """앱 묶음을 만들거나 갱신한다. 내용이 같고 서명돼 있으면 아무것도 하지 않는다.

    Args:
        python: 앱 묶음이 실행할 python(보통 `.venv/bin/python` 의 절대 경로).
        repo: 저장소 루트(작업 폴더 — `-m coach` 가 import 되는 곳).
        path: 묶음 경로(기본 `BUNDLE_PATH`). 테스트 전용 인자 — 실제 실행에서는 바꾸지 말 것(TCC 권한이 경로에 붙는다).
        codesign: 서명 함수 `path -> 성공 여부`(기본 `codesign_adhoc`).
    Returns:
        묶음 경로. 서명에 실패해도 경로는 돌려준다(실행은 되지만 권한이 매번 다시 물을 수 있다).
    Raises:
        OSError: 묶음 파일을 쓸 수 없을 때(호출자는 묶음 없이 실행으로 물러나면 된다).
    """
    root = Path(path) if path is not None else BUNDLE_PATH
    sign = codesign or codesign_adhoc
    contents = root / "Contents"
    changed = _write_if_changed(contents / "Info.plist", info_plist())
    changed |= _write_if_changed(contents / "MacOS" / EXECUTABLE,
                                 run_script(python, repo).encode("utf-8"), mode=0o755)
    signed = (contents / "_CodeSignature" / "CodeResources").is_file()
    if changed or not signed:
        log.info("[overlay] 앱 묶음 %s: %s", "갱신" if changed else "서명", root)
        sign(root)
    return root


def passthrough_env(environ: Optional[Mapping[str, str]] = None) -> list[tuple[str, str]]:
    """앱 묶음으로 넘길 (이름, 값) — `ENV_PASS_PREFIXES` 로 시작하는 변수만, 이름순."""
    env = os.environ if environ is None else environ
    return sorted((k, v) for k, v in env.items() if k.startswith(ENV_PASS_PREFIXES))


def relaunch_command(argv: list[str], tty: str, *, bundle: Optional[Path] = None,
                     environ: Optional[Mapping[str, str]] = None) -> list[str]:
    """앱 묶음으로 다시 띄우는 `open` 명령. 끝날 때까지 기다리고(-W) 매번 새 인스턴스(-n), 앞으로 가져오지
    않으며(-g), `LOLCOACH_*`·`ANTHROPIC_*` 환경변수를 `--env` 로 넘기고, 표준 입출력은 지금 터미널(tty)로 잇는다.

    돌려준 목록에는 API 키 같은 값이 그대로 들어 있다 — 출력·로그에는 `redact_command(cmd)` 를 쓸 것.

    Args:
        argv: 코치에 넘길 인자(보통 `sys.argv[1:]`).
        tty: 터미널 장치 경로(`current_tty()`), 예 `/dev/ttys003`.
        bundle: 묶음 경로(기본 `BUNDLE_PATH`).
        environ: 넘길 변수를 고를 환경(기본 `os.environ`, 테스트 주입용).
    """
    b = str(bundle if bundle is not None else BUNDLE_PATH)
    env_args: list[str] = []
    for k, v in passthrough_env(environ):
        env_args += ["--env", f"{k}={v}"]
    return ["open", "-W", "-n", "-g", *env_args,
            "--stdin", tty, "--stdout", tty, "--stderr", tty, b, "--args", *argv]


def redact_command(cmd: list[str]) -> list[str]:
    """`relaunch_command` 결과에서 `--env` 값을 `NAME=***` 로 가린 사본(로그·화면 표시용)."""
    out = list(cmd)
    for i, a in enumerate(out[:-1]):
        if a == "--env":
            out[i + 1] = out[i + 1].split("=", 1)[0] + "=***"
    return out


def in_bundle(environ: Optional[Mapping[str, str]] = None) -> bool:
    """지금 앱 묶음 안에서 도는가(`LOLCOACH_IN_BUNDLE=1`)."""
    env = os.environ if environ is None else environ
    return env.get(IN_BUNDLE_ENV) == "1"


def current_tty(fd: Optional[int] = None) -> Optional[str]:
    """표준 입력(또는 fd)의 터미널 장치 경로. 터미널이 아니면(파이프·리다이렉트·닫힌 fd) None."""
    try:
        f = fd if fd is not None else sys.stdin.fileno()
        return os.ttyname(f) if os.isatty(f) else None
    except (OSError, ValueError, AttributeError):
        return None

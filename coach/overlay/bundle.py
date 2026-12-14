"""LSUIElement 앱 묶음으로 코치를 다시 띄우는 도구(스펙 §5 함정 4, §6.1).

왜: 롤이 맨 앞이면 macOS 게임 모드가 터미널에서 띄운 python 을 백그라운드로 취급해 타이머 8~14Hz,
WKWebView 2.5fps 로 떨어진다. LSUIElement `.app` 묶음을 `open`(LaunchServices)으로 실행하면 앱으로
분류되어 60Hz/60fps 가 나온다(2026-12-14 시험 창 측정 + 사용자 확인).

- 묶음은 고정 경로 `~/.lolcoach/LoLCoach.app` 하나. 입력(인터프리터 경로·내용, 버전, site-packages, Info.plist)이
  바뀔 때만 다시 쓰고 번들 ID 를 식별자로 ad-hoc 서명(`codesign -s - --identifier local.lolcoach.coach`)한다.
  다시 서명하면 cdhash 가 바뀌어 macOS 가 준 권한을 잊으므로 필요 없이 다시 만들지 않는다(다시 만들면 한 줄 알림).
  [Hypothesis] 경로·번들 ID·내용이 같으면 서명(cdhash)이 같아 TCC 권한(화면 기록·입력 모니터링·마이크)이
  다시 묻지 않고 유지된다(스펙 §13).
- **실행 파일 `Contents/MacOS/LoLCoach` = 인터프리터 바이너리의 복사본**(`.venv/bin/python` 의 심볼릭 링크를 따라간 진짜
  파일 — uv 빌드는 정적 링크라 복사만으로 돈다). 예전에는 sh 스크립트가 `.venv` python 을 exec 했는데, 그러면 도는
  이미지가 uv python(서명 식별자 "-")이라 TCC 가 LoLCoach 가 아니라 python 의 권한을 봤다 — 입력 모니터링을
  LoLCoach 에 허용해도 `IOHIDCheckAccess` 가 1(거부)이었다(2026-12-14 컨트롤러 확인). 자식 python 을 띄우는 런처도
  안 된다 — 자식은 `anon<python3.10>` 로 분류돼 게임 모드 감속을 받는다(스펙 §5 함정 4).
- venv 연결: `Contents/pyvenv.cfg`(home = 진짜 인터프리터 폴더 → 표준 라이브러리, site.py 가 sys.prefix = Contents)
  + `Contents/lib/pythonX.Y/site-packages/lolcoach-venv.pth`(`site.addsitedir(<저장소 .venv site-packages>)` — 하위
  `.pth` 까지 처리). site-packages 를 묶음 밖으로의 심볼릭 링크로 두면 `codesign --verify --strict` 가 "invalid
  destination for symbolic link in bundle" 로 거부해서 .pth 로 바꿨다(2026-12-14 측정). `Contents/` 바로 아래 파일은
  codesign 이 중첩 코드로 보므로 pyvenv.cfg 는 따로 먼저 서명한다(`codesign_adhoc`).
- 묶음 안 실행: `open … --args -u -m coach <인자>` 로 인터프리터 인자를 넘기고, `--env` 로 `LOLCOACH_IN_BUNDLE=1`·
  `LOLCOACH_REPO`·`PYTHONPATH`(=저장소)·`PYTHONUNBUFFERED`·`PYTHONIOENCODING` 을 준다. LaunchServices 로 뜬 앱의
  작업 폴더는 `/` 라서 `coach.app.main` 이 시작하자마자 `LOLCOACH_REPO` 로 chdir 한다(옛 스크립트의 `cd repo`).
- 터미널 입출력은 `open -W --stdin/--stdout/--stderr <tty>` 로 잇는다(`relaunch_command`).
  [Hypothesis] 이 방식으로도 게임 모드에서 `app<…>` 로 분류된다(스펙 §13 — Task 8 실게임 확인).
  `-g` 로 앱을 앞으로 가져오지 않는다(롤 포커스 유지 — 호스트의 0.6초 포커스 되돌리기는 대비책으로 남김).
- `open` 으로 뜬 앱은 터미널의 환경변수를 물려받지 않는다. `LOLCOACH_*`·`ANTHROPIC_*` 만 `--env NAME=VALUE`
  로 넘긴다(컨트롤러 결정 2026-12-14). 위의 고정 값이 같은 이름의 터미널 값보다 우선한다. 명령에 키 값이 들어가므로 **명령 자체를 출력·기록하지 말 것** —
  보여 줘야 하면 `redact_command` 를 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

log = logging.getLogger("coach.overlay")

BUNDLE_PATH = Path("~/.lolcoach/LoLCoach.app").expanduser()
BUNDLE_ID = "local.lolcoach.coach"
BUNDLE_NAME = "LoLCoach"
EXECUTABLE = "LoLCoach"                     # Contents/MacOS/LoLCoach = 인터프리터 복사본
IN_BUNDLE_ENV = "LOLCOACH_IN_BUNDLE"
REPO_ENV = "LOLCOACH_REPO"                  # 묶음 안에서 chdir 할 저장소 루트(coach.app._enter_repo_in_bundle)
REPO_ROOT = Path(__file__).resolve().parents[2]
PYVENV_CFG = "pyvenv.cfg"                   # Contents/pyvenv.cfg — 실행 파일 폴더(MacOS)의 부모
SITE_PTH = "lolcoach-venv.pth"
STAMP = "lolcoach-bundle.json"              # Contents/Resources/ — 복사한 인터프리터가 무엇이었나(다시 만들기 판단)
LAYOUT = 2                                  # 묶음 구조 판(1 = sh 스크립트). 구조를 바꾸면 올린다 → 한 번 다시 만든다
INTERPRETER_ARGS = ("-u", "-m", "coach")    # open --args 맨 앞(묶음 실행 파일이 곧 인터프리터)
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


def pyvenv_cfg(home: str, version: str) -> bytes:
    """`Contents/pyvenv.cfg` 내용.

    파이썬은 실행 파일 폴더(`Contents/MacOS`)와 그 부모(`Contents`)에서 이 파일을 찾는다: `home` 으로 표준 라이브러리를
    찾고(getpath), site.py 는 sys.prefix 를 `Contents` 로 두고 `Contents/lib/pythonX.Y/site-packages` 를 읽는다.

    Args:
        home: 진짜 인터프리터 바이너리가 있는 폴더(심볼릭 링크를 따라간 경로).
        version: 인터프리터 버전 `x.y.z`(정보용 — venv 와 같은 형식).
    """
    return (f"home = {home}\n"
            "include-system-site-packages = false\n"
            f"version = {version}\n").encode("utf-8")


def site_pth(site_packages: str) -> bytes:
    """`Contents/lib/pythonX.Y/site-packages/lolcoach-venv.pth` 내용 — 저장소 venv 의 site-packages 를 `site.addsitedir`
    로 붙인다(그 폴더의 .pth 까지 처리 → venv 와 같은 import 환경). 경로는 `ascii()` 리터럴(비ASCII 도 안전)."""
    return f"import site; site.addsitedir({ascii(str(site_packages))})\n".encode("ascii")


def interpreter_stamp(real: Path) -> bytes:
    """복사한 인터프리터의 지문(묶음 구조 판·경로·sha256). `Contents/Resources/` 에 두고 다음 실행 때 비교한다 —
    codesign 이 복사본 바이너리를 고쳐 쓰므로 바이트 비교로는 '바뀌었나'를 알 수 없다."""
    h = hashlib.sha256()
    with open(real, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return json.dumps({"layout": LAYOUT, "interpreter": str(real), "sha256": h.hexdigest()},
                      sort_keys=True).encode("utf-8")


def codesign_adhoc(path: Path, *, run: Callable[..., Any] = subprocess.run) -> bool:
    """묶음을 ad-hoc 서명한다. 성공 여부만 돌려준다(예외 없음).

    1) `Contents/pyvenv.cfg` 가 있으면 먼저 따로 서명한다 — codesign 은 `Contents/` 바로 아래 파일을 중첩 코드로 보고,
       서명 안 된 채면 묶음 서명이 "code object is not signed at all" 로 실패한다(2026-12-14 측정).
    2) 묶음 전체를 `--identifier local.lolcoach.coach` 로 서명한다(`codesign -dv` 의 Identifier — TCC 가 보는 이름).

    Args:
        path: 묶음 경로.
        run: `subprocess.run` 대역(테스트 주입).
    """
    root = Path(path)
    cmds = []
    cfg = root / "Contents" / PYVENV_CFG
    if cfg.is_file():
        cmds.append(["codesign", "--force", "--sign", "-", "--identifier", f"{BUNDLE_ID}.pyvenv", str(cfg)])
    cmds.append(["codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID, str(root)])
    for cmd in cmds:
        try:
            r = run(cmd, capture_output=True, text=True, timeout=120)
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


def _copy_atomic(src: Path, dst: Path, mode: int) -> None:
    """src 를 dst 로 복사(임시 파일 → rename). 새 inode 라 이 묶음으로 돌고 있는 옛 인스턴스의 실행 이미지를 건드리지
    않는다(제자리 덮어쓰기는 도는 프로세스를 코드 서명 오류로 죽일 수 있다)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.copyfile(src, tmp)
    os.chmod(tmp, mode)
    os.replace(tmp, dst)


IGNORED_NAMES = {".DS_Store"}               # Finder 가 남기는 파일 — codesign 도 무시한다. 변경으로 보지 않는다
SIGNATURE_MARK = Path("_CodeSignature") / "CodeResources"   # Contents/ 기준. 있으면 '서명됨'으로 본다


def _strays(folder: Path, keep: set) -> list:
    """folder 안에서 keep 이름도 `IGNORED_NAMES` 도 아닌 항목(옛 sh 실행 파일 `run`, 남은 `.tmp`)."""
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.name not in keep and p.name not in IGNORED_NAMES),
                  key=lambda p: p.name)


def _remove_strays(folder: Path, keep: set) -> bool:
    """`_strays` 를 지운다. 지웠으면 True. `Contents/MacOS` 의 서명 안 된 파일은 묶음 서명을 깨므로 남기지 않는다
    (`.DS_Store` 는 codesign 이 무시하므로 그대로 둔다)."""
    removed = False
    for p in _strays(folder, keep):
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink()
        removed = True
    return removed


def _read_or_none(p: Path) -> Optional[bytes]:
    try:
        return p.read_bytes()
    except OSError:
        return None


def _bundle_inputs(python: str, version: Optional[str], site_packages: Optional[str]) -> tuple:
    """(진짜 인터프리터 경로, {Contents 기준 상대 경로: 바이트}) — 묶음 내용을 정하는 입력 전부(쓰지 않는다).

    site-packages 는 `os.path.realpath` 로 맞춘다 — 같은 폴더를 다른 별칭으로 넘겨도 .pth 바이트가 같아야 필요 없는
    다시 서명(=권한 잃음)이 생기지 않는다. 지문은 실행 파일보다 뒤에 쓰도록 사전 순서를 지킨다(`ensure_bundle`).

    Raises:
        OSError: 인터프리터가 없거나 파일이 아닐 때.
    """
    real = Path(python).resolve(strict=True)            # .venv/bin/python → uv 의 진짜 바이너리(없으면 OSError)
    if not real.is_file():
        raise FileNotFoundError(2, "인터프리터 파일이 아님", str(real))
    ver = version or platform.python_version()
    sp = os.path.realpath(site_packages or sysconfig.get_path("purelib"))
    pyxy = "python" + ".".join(ver.split(".")[:2])
    files = {
        Path("Resources") / STAMP: interpreter_stamp(real),
        Path("Info.plist"): info_plist(),
        Path(PYVENV_CFG): pyvenv_cfg(str(real.parent), ver),
        Path("lib") / pyxy / "site-packages" / SITE_PTH: site_pth(sp),
    }
    return real, files


def _content_changes(contents: Path, files: dict) -> list:
    """묶음 내용 중 입력과 다른 것(상대 경로 문자열). 실행 파일은 지문이 다르거나 없을 때 바뀐 것으로 본다 —
    codesign 이 복사본을 고쳐 쓰므로 바이트 비교는 못 쓴다."""
    out = []
    stamp_rel = Path("Resources") / STAMP
    if (not (contents / "MacOS" / EXECUTABLE).is_file()
            or _read_or_none(contents / stamp_rel) != files[stamp_rel]):
        out.append(f"MacOS/{EXECUTABLE}")
    out += [str(rel) for rel, data in files.items() if _read_or_none(contents / rel) != data]
    out += [f"MacOS/{p.name} (지움)" for p in _strays(contents / "MacOS", {EXECUTABLE})]
    return out


def bundle_changes(python: str, *, path: Optional[Path] = None, version: Optional[str] = None,
                   site_packages: Optional[str] = None) -> list:
    """`ensure_bundle` 이 할 일을 **쓰지 않고** 돌려준다(진단용 dry-run). 빈 목록 = 다시 만들기·서명 없음(권한 유지).

    항목은 바뀔 파일의 `Contents` 기준 경로, 지울 파일 `MacOS/<이름> (지움)`, 서명 표시가 없으면 `_CodeSignature`.
    인자는 `ensure_bundle` 과 같다.
    """
    root = Path(path) if path is not None else BUNDLE_PATH
    contents = root / "Contents"
    _real, files = _bundle_inputs(python, version, site_packages)
    out = _content_changes(contents, files)
    if not out and not (contents / SIGNATURE_MARK).is_file():
        out.append(str(SIGNATURE_MARK.parent))
    return out


def _unlink_quiet(p: Path) -> None:
    try:
        p.unlink()
    except FileNotFoundError:
        pass


def _rebuild_message(first: bool, rebuilt: bool, signed_ok: bool) -> str:
    """서명했을 때(또는 실패했을 때) 터미널에 찍을 한 줄.

    Args:
        first: 묶음을 처음 만들었다. rebuilt: 내용이 바뀌어 다시 썼다(False 면 서명만 다시 — 지난번 서명이 실패·중단).
        signed_ok: 서명 성공 여부(실패면 다음 실행에서 다시 시도한다는 문구).
    """
    if not signed_ok:
        return ("[overlay] 앱 묶음(LoLCoach) 서명에 실패했습니다 — 다음 실행에서 다시 서명을 시도합니다"
                "(서명 전에는 LoLCoach 권한이 적용되지 않을 수 있습니다).")
    if first:
        return ("[overlay] 앱 묶음(LoLCoach)을 만들고 서명했습니다 — 처음 한 번 시스템 설정에서 LoLCoach 에 "
                "입력 모니터링·마이크·화면 기록 권한을 허용해야 합니다(자기 점검 참고).")
    if rebuilt:
        return ("[overlay] 앱 묶음(LoLCoach)을 다시 만들고 서명했습니다(인터프리터·설정이 바뀜) — 서명이 바뀌어 "
                "macOS 가 이전에 준 권한을 잊었을 수 있습니다. 자기 점검에서 꺼진 항목이 있으면 시스템 설정에서 "
                "LoLCoach 의 입력 모니터링·마이크·화면 기록을 다시 허용하세요.")
    return ("[overlay] 지난번 서명이 끝나지 않아(실패·중단) 앱 묶음(LoLCoach)의 서명만 다시 했습니다 — 자기 점검에서 "
            "꺼진 항목이 있으면 시스템 설정에서 LoLCoach 의 입력 모니터링·마이크·화면 기록을 다시 허용하세요.")


def ensure_bundle(python: str, repo: Optional[str] = None, *, path: Optional[Path] = None,
                  codesign: Optional[Callable[[Path], bool]] = None, version: Optional[str] = None,
                  site_packages: Optional[str] = None, say: Optional[Callable[[str], None]] = None) -> Path:
    """앱 묶음을 만들거나 갱신한다. 입력이 같고 서명돼 있으면 아무것도 하지 않는다(다시 서명 = 권한 잃음).

    구조: `Contents/MacOS/LoLCoach`(인터프리터 복사본) · `Contents/pyvenv.cfg` · `Contents/lib/pythonX.Y/site-packages/
    lolcoach-venv.pth` · `Contents/Resources/lolcoach-bundle.json`(인터프리터 지문) · `Info.plist`. 옛 sh 실행 파일은 지운다.

    서명 표시(`_CodeSignature/CodeResources`)는 **첫 변경을 쓰기 전에 지우고**, 서명이 실패해도 지운다 — 쓰는 도중
    끊기거나(Ctrl+C·kill) 서명이 실패해도 옛 서명 표시가 남아 '서명됨'으로 고착되지 않고 다음 실행이 다시 서명한다.

    Args:
        python: 복사할 인터프리터(보통 `sys.executable` = `.venv/bin/python` — 심볼릭 링크를 따라가 진짜 파일을 복사).
        repo: 저장소 루트. 묶음 내용에는 들어가지 않는다(묶음 안 작업 폴더·PYTHONPATH 는 `relaunch_command` 가
            `--env` 로 넘긴다) — 예전 호출 모양을 지키려고 받기만 한다.
        path: 묶음 경로(기본 `BUNDLE_PATH`). 테스트 전용 인자 — 실제 실행에서는 바꾸지 말 것(TCC 권한이 경로에 붙는다).
        codesign: 서명 함수 `path -> 성공 여부`(기본 `codesign_adhoc`).
        version: 인터프리터 버전 `x.y.z`(기본: 지금 도는 인터프리터 — python 이 `sys.executable` 일 때 맞다).
        site_packages: 붙일 venv site-packages(기본: 지금 인터프리터의 purelib = `.venv/lib/pythonX.Y/site-packages`).
            realpath 로 맞춰 쓴다.
        say: 서명했을(또는 서명이 실패했을) 때 알릴 한 줄을 받을 함수(권한 안내). None 이면 로그만.
    Returns:
        묶음 경로. 서명에 실패해도 경로는 돌려준다(다음 실행에서 다시 서명을 시도한다).
    Raises:
        OSError: 인터프리터를 읽거나 묶음 파일을 쓸 수 없을 때(호출자는 묶음 없이 실행으로 물러나면 된다).
    """
    root = Path(path) if path is not None else BUNDLE_PATH
    sign = codesign or codesign_adhoc
    real, files = _bundle_inputs(python, version, site_packages)
    contents = root / "Contents"
    mark = contents / SIGNATURE_MARK
    first = not (contents / "Info.plist").exists()
    changes = _content_changes(contents, files)
    if changes:
        _unlink_quiet(mark)                              # 쓰기 전에 — 중간에 끊겨도 다음 실행이 다시 서명한다
        if f"MacOS/{EXECUTABLE}" in changes:
            _copy_atomic(real, contents / "MacOS" / EXECUTABLE, 0o755)   # 지문(Resources)보다 먼저
        for rel, data in files.items():
            _write_if_changed(contents / rel, data)
        _remove_strays(contents / "MacOS", {EXECUTABLE})
    if changes or not mark.is_file():
        log.info("[overlay] 앱 묶음 %s: %s (%s)", "갱신" if changes else "서명", root, ", ".join(changes) or "서명 없음")
        ok = bool(sign(root))
        if not ok:
            _unlink_quiet(mark)                          # 반쯤 된 서명을 '서명됨'으로 보지 않게
        if say is not None:
            say(_rebuild_message(first, bool(changes), ok))
    return root


def passthrough_env(environ: Optional[Mapping[str, str]] = None) -> list[tuple[str, str]]:
    """앱 묶음으로 넘길 (이름, 값) — `ENV_PASS_PREFIXES` 로 시작하는 변수만, 이름순."""
    env = os.environ if environ is None else environ
    return sorted((k, v) for k, v in env.items() if k.startswith(ENV_PASS_PREFIXES))


def bundle_env(repo: str) -> dict:
    """묶음 안 인터프리터에 고정으로 넘길 환경(옛 sh 실행 파일이 하던 일).

    `LOLCOACH_IN_BUNDLE=1`(묶음 안 표시) · `LOLCOACH_REPO`(시작하자마자 chdir 할 곳) · `PYTHONPATH`(작업 폴더가 `/` 인
    채로 `-m coach` 를 찾게) · `PYTHONUNBUFFERED=1` · `PYTHONIOENCODING=utf-8`(터미널 한국어 출력).
    """
    return {IN_BUNDLE_ENV: "1", REPO_ENV: repo, "PYTHONPATH": repo,
            "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}


def relaunch_command(argv: list[str], tty: str, *, repo: Optional[str] = None, bundle: Optional[Path] = None,
                     environ: Optional[Mapping[str, str]] = None) -> list[str]:
    """앱 묶음으로 다시 띄우는 `open` 명령. 끝날 때까지 기다리고(-W) 매번 새 인스턴스(-n), 앞으로 가져오지
    않으며(-g), `LOLCOACH_*`·`ANTHROPIC_*` 환경변수와 `bundle_env(repo)` 를 `--env` 로 넘기고(같은 이름이면 고정 값이
    우선, 이름순), 표준 입출력은 지금 터미널(tty)로 잇는다. `--args` 뒤는 인터프리터 인자 `-u -m coach` + argv.

    돌려준 목록에는 API 키 같은 값이 그대로 들어 있다 — 출력·로그에는 `redact_command(cmd)` 를 쓸 것.

    Args:
        argv: 코치에 넘길 인자(보통 `sys.argv[1:]`).
        tty: 터미널 장치 경로(`current_tty()`), 예 `/dev/ttys003`.
        repo: 저장소 루트(기본: 이 패키지가 있는 저장소).
        bundle: 묶음 경로(기본 `BUNDLE_PATH`).
        environ: 넘길 변수를 고를 환경(기본 `os.environ`, 테스트 주입용).
    """
    b = str(bundle if bundle is not None else BUNDLE_PATH)
    env = dict(passthrough_env(environ))
    env.update(bundle_env(str(repo if repo is not None else REPO_ROOT)))
    env_args: list[str] = []
    for k, v in sorted(env.items()):
        env_args += ["--env", f"{k}={v}"]
    return ["open", "-W", "-n", "-g", *env_args,
            "--stdin", tty, "--stdout", tty, "--stderr", tty, b, "--args", *INTERPRETER_ARGS, *argv]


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

# -*- coding: utf-8 -*-
"""문서 구조 검사 — 허브 길이, 챔피언 문서의 틀, 문서에 적힌 경로·모듈의 실재.

CLAUDE.md 는 매 세션 실리는 허브라 짧아야 하고, 상세는 폴더별 CLAUDE.md 와 챔피언 문서에 있다
(설계: docs/superpowers/specs/2026-12-14-claude-md-restructure-design.md).
문서가 없는 파일을 가리키는 채로 낡는 것을 막는 게 이 테스트의 목적이다 — 재구성 전 CLAUDE.md 는
이미 없어진 `items.py` 를 설명하고 있었다.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CHAMPIONS = ["ashe", "jinx", "yunara", "kaisa", "corki", "ezreal", "cogmaw", "vayne", "azir", "tristana", "jhin"]
SECTIONS = ["## 한눈에", "## 모델", "## 가정과 가설", "## 탐색 설정", "## 결론", "## 함정", "## 이력"]
HUB_MAX_LINES = 200          # Claude Code 권장: CLAUDE.md 파일당 200줄 이하

HUBS = [ROOT / "CLAUDE.md", ROOT / "adc_sim" / "CLAUDE.md", ROOT / "coach" / "CLAUDE.md"]
CHAMPION_DOCS = [ROOT / "docs" / "champions" / f"{name}.md" for name in CHAMPIONS]
CHECKED_DOCS = HUBS + CHAMPION_DOCS + [ROOT / "docs" / "champions" / "README.md"]

# 저장소 경로로 보는 첫 폴더. 이 밖의 백틱 토큰(설정 키, 코드 조각)은 검사하지 않는다.
TOP_DIRS = ("adc_sim", "tools", "coach", "tests", "docs", "_to_delete", "experiments", "Archive")
# 생성물은 깨끗한 체크아웃에 없다 — 적어 둘 수는 있지만 실재 검사는 건너뛴다.
GENERATED = (
    re.compile(r"^docs/reports/[^/]+_(table|explorer)\.json$"),
    re.compile(r"^docs/reports/[^/]+_report\.html$"),
)
PATH_TOKEN = re.compile(r"^[A-Za-z0-9_.\-/]+$")
MODULE_CMD = re.compile(r"python -m ([A-Za-z_][\w.]*)")
SKIP_MODULES = ("pytest", "pip", "venv")


def _text(path):
    return path.read_text(encoding="utf-8")


def _backticked(text):
    """코드 블록(```)을 뺀 본문에서 백틱 안의 토큰들."""
    body = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.findall(r"`([^`\n]+)`", body)


def _repo_paths(text):
    out = []
    for token in _backticked(text):
        token = token.strip()
        if "/" not in token or not PATH_TOKEN.match(token):
            continue
        if token.split("/")[0] not in TOP_DIRS:
            continue
        if any(pattern.match(token) for pattern in GENERATED):
            continue
        out.append(token)
    return out


def _modules(text):
    out = []
    for token in _backticked(text):
        for name in MODULE_CMD.findall(token):
            if name.split(".")[0] in SKIP_MODULES or name.split(".")[0] not in TOP_DIRS:
                continue
            out.append(name)
    return out


def _module_exists(name):
    base = ROOT.joinpath(*name.split("."))
    return base.with_suffix(".py").exists() or (base / "__main__.py").exists() or (base / "__init__.py").exists()


@pytest.mark.parametrize("path", HUBS, ids=lambda p: str(p.relative_to(ROOT)))
def test_hub_documents_stay_short(path):
    lines = _text(path).splitlines()
    assert len(lines) <= HUB_MAX_LINES, f"{path.relative_to(ROOT)}: {len(lines)}줄 — 상세는 챔피언 문서로 내릴 것"


def test_root_hub_imports_agents_md_outside_code_spans():
    """CLAUDE.md 가 있으면 AGENTS.md 는 자동으로 읽히지 않는다 — `@AGENTS.md` 가져오기가 있어야 한다."""
    body = re.sub(r"```.*?```", "", _text(ROOT / "CLAUDE.md"), flags=re.S)
    body = re.sub(r"`[^`\n]*`", "", body)
    assert re.search(r"(^|\s)@AGENTS\.md(\s|$)", body)
    assert (ROOT / "AGENTS.md").exists()


def test_root_hub_points_to_every_champion_document():
    hub = _text(ROOT / "CLAUDE.md")
    index = _text(ROOT / "docs" / "champions" / "README.md")
    for name in CHAMPIONS:
        assert f"`docs/champions/{name}.md`" in hub, name
        assert f"`docs/champions/{name}.md`" in index, name


def test_no_champion_document_is_missing_from_the_list():
    found = sorted(p.stem for p in (ROOT / "docs" / "champions").glob("*.md") if p.name != "README.md")
    assert found == sorted(CHAMPIONS)


@pytest.mark.parametrize("path", CHAMPION_DOCS, ids=lambda p: p.stem)
def test_champion_document_follows_the_template(path):
    lines = _text(path).splitlines()
    assert lines[0].startswith("# ") and " — " in lines[0], "첫 줄: '# <챔피언> — 한 줄 정의'"
    headings = [line.strip() for line in lines if line.startswith("## ")]
    assert headings == SECTIONS, f"절 순서가 틀과 다르다: {headings}"
    for section in SECTIONS:
        start = lines.index(section)
        body = [l for l in lines[start + 1:] if l.strip()]
        assert body and not body[0].startswith("## "), f"{section} 가 비어 있다(없으면 '해당 없음')"


@pytest.mark.parametrize("path", CHECKED_DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_paths_written_in_documents_exist(path):
    missing = sorted({token for token in _repo_paths(_text(path)) if not (ROOT / token.rstrip("/")).exists()})
    assert not missing, f"{path.relative_to(ROOT)} 가 없는 경로를 가리킨다: {missing}"


@pytest.mark.parametrize("path", CHECKED_DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_modules_in_run_commands_exist(path):
    missing = sorted({name for name in _modules(_text(path)) if not _module_exists(name)})
    assert not missing, f"{path.relative_to(ROOT)} 의 실행 명령이 없는 모듈을 가리킨다: {missing}"


def test_path_check_catches_a_dead_reference():
    """검사 자체가 죽은 경로를 잡는지 — 재구성 전 문서의 `adc_sim/items.py` 가 그 예다."""
    sample = "동작 클래스는 `adc_sim/items.py` 에, 숫자는 `adc_sim/data/items_data.py` 에 있다. `reco.rank_by` 는 설정 키."
    assert _repo_paths(sample) == ["adc_sim/items.py", "adc_sim/data/items_data.py"]
    assert not (ROOT / "adc_sim/items.py").exists()
    assert _modules("`python -m adc_sim.simulations.nope` 와 `python -m pytest tests -q`") == ["adc_sim.simulations.nope"]
    assert not _module_exists("adc_sim.simulations.nope")

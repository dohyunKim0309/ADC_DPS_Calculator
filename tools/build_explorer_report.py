# -*- coding: utf-8 -*-
"""탐색기 리포트 빌드 — 공용 템플릿 + 챔피언 데이터 → 배포용 단일 HTML.

실행: `python -m tools.build_explorer_report [yunara|kaisa|all] [출력경로]`  (repo 루트)

템플릿이 두 세대다(2026-12-14):
  · **v2** (`explorer_v2.template.html`, 유나라) — 전체 상태표(`<champ>_table.json`)를 gzip+base64 로
    임베드하고, 계산부(`explorer_core.js`)를 그대로 끼워 넣는다. 페이지가 그 표에서 score·추천
    경로·기준선·곡선을 직접 계산한다. 데이터는 `python -m tools.yunara_state_table` 로 만든다.
  · **기존** (`explorer.template.html`, 카이사) — 아래 설명 그대로. 건드리지 않았다.

왜 나눠 두는가: 탐색기 데이터가 3MB 다. 템플릿에 박아 둔 채로 커밋하면 CSS 한 줄만
고쳐도 diff 가 수백만 자로 뜨고 리뷰가 불가능해진다. 그래서 **편집 대상(템플릿)과 생성
데이터(JSON)를 갈라 두고**, 배포 직전에만 합친다. 빌드 산출물은 .gitignore 대상이다.

템플릿(`docs/reports/explorer.template.html`)은 **챔피언 중립**이다. 챔피언마다 다른 것은
전부 탐색기 JSON 의 `copy` 블록에서 온다(제목·리드·시나리오 라벨·측정 방식·캐비엇).
곡선 JSON(`*_curves.json`)은 **선택 사항** — 없으면 완성 트리 비교 섹션(파워 곡선·5코어
막대·수치 표)이 숨고 탐색기·규칙·KPI 만 나온다.

새 챔피언을 붙이려면:
  1) `tools/<champ>_explorer_data.py` 로 노드 JSON 을 만든다(유나라/카이사 도구 미러).
     그 안 `build()` 의 `copy` 블록에 챔피언별 문구를 넣는다.
  2) 아래 REPORTS 에 한 줄 추가한다. 템플릿은 건드릴 일이 없다.

데이터를 다시 뽑으려면 `python -m tools.yunara_state_table`(유나라 v2),
`python -m tools.kaisa_explorer_data`(카이사 탐색기).

배포: 산출된 HTML 을 Artifact 도구로 기존 URL 에 publish 한다(새로 만들지 말 것).
"""
import base64
import gzip
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "docs" / "reports"
TEMPLATE = REPORTS_DIR / "explorer.template.html"

V2_TEMPLATE_NAME = "explorer_v2.template.html"
CORE_JS_NAME = "explorer_core.js"

# 챔피언 → 빌드 설정. v2 는 상태표 하나(data), 기존은 탐색기 JSON + 선택적 곡선 JSON.
REPORTS = {
    "yunara": {"v2": True, "data": "yunara_table.json", "out": "yunara_report.html",
               "make": "python -m tools.yunara_state_table",
               "source_extra": ("tools/yunara_state_table.py",)},
    "kaisa": {"v2": False, "explorer": "kaisa_explorer.json", "curves": None,
              "out": "kaisa_report.html"},
    "tristana": {"v2": False, "explorer": "tristana_explorer.json", "curves": None,
                 "out": "tristana_report.html"},
}

CURVES_PLACEHOLDER = "__CURVES_JSON__"
EXPLORER_PLACEHOLDER = "__EXPLORER_JSON__"
TITLE_PLACEHOLDER = "__TITLE__"
EXPLORER_TAG = '<script type="application/json" id="explorer">__EXPLORER_JSON__'
EXPLORER_TAG_GZIP = '<script type="application/json" id="explorer" data-encoding="gzip-base64">__EXPLORER_JSON__'
GZIP_THRESHOLD_BYTES = 12 * 1024 * 1024   # 이보다 크면 압축 — Artifact 페이지 한도 16MB
CORE_PLACEHOLDER = "__CORE_JS__"
DATA_PLACEHOLDER = "__DATA_GZ_B64__"

# 템플릿은 Artifact publish 기준으로 쓴 **조각**이라 doctype·charset 이 없다
# (Artifact 호스트가 감싸 준다). 파일로 받아 file:// 로 열면 브라우저가 인코딩을 지역
# 기본값으로 찍어 한글이 깨지고 쿼크 모드로 떨어진다 → 빌드가 문서 껍데기를 씌운다.
DOC_HEAD = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
"""
DOC_TAIL = "\n</body>\n</html>\n"
BODY_ANCHOR = '<div class="wrap">'      # 여기부터가 본문 — 앞은 head 로 들어간다


def _wrap_document(html):
    """조각이면 완전한 HTML 문서로 감싼다(이미 doctype 이 있으면 그대로).

    브라우저가 알아서 head/body 를 갈라 주긴 하지만, 나중에 본문 앞에 <script> 나
    주석이 붙으면 소리 없이 head 로 빨려 들어간다. 경계를 명시해 둔다.
    """
    if html.lstrip()[:15].lower().startswith("<!doctype"):
        return html
    if BODY_ANCHOR in html:
        head, body = html.split(BODY_ANCHOR, 1)
        html = head + "</head>\n<body>\n" + BODY_ANCHOR + body
    return DOC_HEAD + html + DOC_TAIL


def _compact(path):
    return json.dumps(json.loads(path.read_text(encoding="utf-8")),
                      ensure_ascii=False, separators=(",", ":"))


def source_fingerprint(extra=()):
    """시뮬 소스(adc_sim/**/*.py + extra)의 지문.

    데이터 도구가 생성 시점의 지문을 `meta.source` 에 적고, 빌드가 지금 지문과 비교한다 —
    상수 하나 고치고 데이터를 안 다시 뽑은 채 낡은 숫자를 배포하는 사고를 막는다.
    주석만 고쳐도 달라지지만(2분 재생성) 안전한 쪽으로 틀리게 둔다.
    """
    digest = hashlib.sha256()
    files = sorted((ROOT / "adc_sim").rglob("*.py")) + [ROOT / name for name in extra]
    for path in files:
        digest.update(str(path.relative_to(ROOT)).encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def _build_v2(champion, cfg, out_path=None, allow_stale=False):
    """v2 리포트 — 템플릿에 계산부 JS 와 gzip+base64 데이터를 끼워 넣는다.

    데이터는 원본이 14MB 안팎이라 그대로 넣으면 Artifact 한도(16MB)에 걸린다. gzip 하면 2MB 대.
    `mtime=0` 으로 압축해 같은 입력이면 산출물이 바이트 단위로 같다.
    """
    data_path = REPORTS_DIR / cfg["data"]
    if not data_path.exists():
        raise SystemExit(f"{cfg['data']} 이 없다 — 먼저 `{cfg['make']}` 을 돌릴 것")
    template = (REPORTS_DIR / V2_TEMPLATE_NAME).read_text(encoding="utf-8")
    for marker in (TITLE_PLACEHOLDER, CORE_PLACEHOLDER, DATA_PLACEHOLDER):
        if marker not in template:
            raise SystemExit(f"템플릿에 {marker} 자리가 없다: {V2_TEMPLATE_NAME}")
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{cfg['data']} 을 읽지 못했다({exc.msg}) — `{cfg['make']}` 로 다시 만들 것")
    made_from = (data.get("meta") or {}).get("source")
    if made_from and not allow_stale:
        now = source_fingerprint(cfg.get("source_extra", ()))
        if made_from != now:
            raise SystemExit(
                f"{cfg['data']} 이 시뮬 코드보다 낡았다(데이터 {made_from} ≠ 코드 {now}) — "
                f"`{cfg['make']}` 로 다시 만들 것. 그대로 빌드하려면 --stale-ok")
    title = (data.get("copy") or {}).get("title") or f"{champion} 코어 결정 탐색기"
    packed = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    blob = base64.b64encode(gzip.compress(packed, compresslevel=9, mtime=0)).decode("ascii")
    core = (REPORTS_DIR / CORE_JS_NAME).read_text(encoding="utf-8")

    # 데이터·코드에 자리표시자 글자가 우연히 들어 있어도 다시 치환되지 않게 한 번에 갈아 끼운다.
    parts = {TITLE_PLACEHOLDER: title, CORE_PLACEHOLDER: core, DATA_PLACEHOLDER: blob}
    html = template
    for marker in (TITLE_PLACEHOLDER, CORE_PLACEHOLDER, DATA_PLACEHOLDER):
        head, tail = html.split(marker, 1)
        html = head + parts[marker] + tail.replace(marker, parts[marker])
    out = Path(out_path) if out_path else REPORTS_DIR / cfg["out"]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_wrap_document(html), encoding="utf-8")
    return out


def build(champion, out_path=None, allow_stale=False):
    """챔피언 하나의 리포트를 만든다 — 반환은 산출 경로.

    allow_stale: v2 데이터의 소스 지문이 지금 코드와 달라도 빌드한다(문구·화면만 고칠 때).
    """
    if champion not in REPORTS:
        raise SystemExit(f"모르는 챔피언: {champion} (가능: {', '.join(REPORTS)})")
    cfg = REPORTS[champion]
    if cfg["v2"]:
        return _build_v2(champion, cfg, out_path, allow_stale)
    explorer_name, curves_name, default_out = cfg["explorer"], cfg["curves"], cfg["out"]
    template = (REPORTS_DIR / TEMPLATE.name).read_text(encoding="utf-8")
    for marker in (CURVES_PLACEHOLDER, EXPLORER_PLACEHOLDER, TITLE_PLACEHOLDER):
        if marker not in template:
            raise SystemExit(f"템플릿에 {marker} 자리가 없다: {TEMPLATE}")

    explorer_path = REPORTS_DIR / explorer_name
    explorer = json.loads(explorer_path.read_text(encoding="utf-8"))
    title = (explorer.get("copy") or {}).get("title") or f"{champion} 코어 결정 탐색기"

    curves = _compact(REPORTS_DIR / curves_name) if curves_name else "null"
    html = template.replace(CURVES_PLACEHOLDER, curves)
    explorer_json = _compact(explorer_path)
    if len(explorer_json.encode("utf-8")) > GZIP_THRESHOLD_BYTES:
        # Artifact 페이지 한도(16MB)를 넘는 데이터는 gzip+base64 로 싣고 템플릿 로더가 푼다.
        packed = base64.b64encode(gzip.compress(explorer_json.encode("utf-8"), 9)).decode("ascii")
        if EXPLORER_TAG not in html:
            raise SystemExit(f"템플릿에 {EXPLORER_TAG} 가 없다 — 압축 인코딩 속성을 붙일 수 없다")
        html = html.replace(EXPLORER_TAG, EXPLORER_TAG_GZIP.replace(EXPLORER_PLACEHOLDER, packed))
    else:
        html = html.replace(EXPLORER_PLACEHOLDER, explorer_json)
    html = html.replace(TITLE_PLACEHOLDER, title)
    html = _wrap_document(html)

    out = Path(out_path) if out_path else REPORTS_DIR / default_out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    stale_ok = "--stale-ok" in args
    args = [a for a in args if a != "--stale-ok"]
    who = args[0] if args else "all"
    dest = args[1] if len(args) > 1 else None
    targets = list(REPORTS) if who == "all" else [who]
    if dest and len(targets) > 1:
        raise SystemExit("출력 경로를 지정하려면 챔피언 하나만 빌드할 것")
    for champ in targets:
        built = build(champ, dest, allow_stale=stale_ok)
        print(f"built {champ} -> {built}  ({built.stat().st_size / 1024:.0f}KB)")

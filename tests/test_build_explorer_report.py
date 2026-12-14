# -*- coding: utf-8 -*-
"""빌드 도구 — v2(코어 JS + gzip 데이터 임베드)와 데이터 누락 처리."""
import base64
import gzip
import json

import pytest

from tools import build_explorer_report as B

TEMPLATE = ("<!DOCTYPE html><title>__TITLE__</title><script>__CORE_JS__</script>"
            "<script id=d>__DATA_GZ_B64__</script>")


def _stage(tmp_path, monkeypatch, data=None):
    monkeypatch.setattr(B, "REPORTS_DIR", tmp_path)
    (tmp_path / "explorer_v2.template.html").write_text(TEMPLATE, encoding="utf-8")
    (tmp_path / "explorer_core.js").write_text("var ExplorerCore={v:1};", encoding="utf-8")
    if data is not None:
        (tmp_path / "yunara_table.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_missing_data_exits_with_instruction(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as err:
        B.build("yunara")
    assert "tools.yunara_state_table" in str(err.value)


def test_v2_embeds_core_and_gzipped_data(tmp_path, monkeypatch):
    data = {"copy": {"title": "시험 제목"}, "tables": {}}
    _stage(tmp_path, monkeypatch, data)
    out = B.build("yunara")
    assert out == tmp_path / "yunara_report.html"
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert "<title>시험 제목</title>" in html and "var ExplorerCore={v:1};" in html
    assert "__" not in html.split("<script id=d>")[0]           # 자리표시자가 남지 않는다
    blob = html.split("<script id=d>")[1].split("</script>")[0]
    assert json.loads(gzip.decompress(base64.b64decode(blob)).decode("utf-8")) == data


def test_v2_build_is_reproducible(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch, {"copy": {"title": "t"}, "tables": {"a": [1, 2, 3]}})
    first = B.build("yunara").read_bytes()
    assert B.build("yunara").read_bytes() == first              # gzip 헤더에 시각이 안 들어간다


def test_unknown_champion_is_refused():
    with pytest.raises(SystemExit):
        B.build("nobody")


def test_stale_data_is_refused_unless_allowed(tmp_path, monkeypatch):
    """데이터가 시뮬 코드보다 낡았으면(지문이 다르면) 빌드를 멈추고 다시 만들라고 알린다."""
    _stage(tmp_path, monkeypatch, {"copy": {"title": "t"}, "meta": {"source": "old-fingerprint"}, "tables": {}})
    monkeypatch.setattr(B, "source_fingerprint", lambda extra=(): "new-fingerprint")
    with pytest.raises(SystemExit) as err:
        B.build("yunara")
    assert "낡았다" in str(err.value) and "tools.yunara_state_table" in str(err.value)
    assert B.build("yunara", allow_stale=True).exists()


def test_matching_fingerprint_builds(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch, {"copy": {"title": "t"}, "meta": {"source": "same"}, "tables": {}})
    monkeypatch.setattr(B, "source_fingerprint", lambda extra=(): "same")
    assert B.build("yunara").exists()


def test_truncated_data_exits_with_instruction(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch)
    (tmp_path / "yunara_table.json").write_text('{"copy": {"title": "t"}, "tables": {', encoding="utf-8")
    with pytest.raises(SystemExit) as err:
        B.build("yunara")
    assert "tools.yunara_state_table" in str(err.value)


def test_source_fingerprint_changes_with_source(tmp_path, monkeypatch):
    (tmp_path / "adc_sim").mkdir()
    (tmp_path / "adc_sim" / "a.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setattr(B, "ROOT", tmp_path)
    first = B.source_fingerprint()
    assert first == B.source_fingerprint()
    (tmp_path / "adc_sim" / "a.py").write_text("X = 2\n", encoding="utf-8")
    assert B.source_fingerprint() != first

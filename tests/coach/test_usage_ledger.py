"""LLM 비용 장부(스펙 §6.6) — 단가·캐시 배수·모르는 모델·실행 간 누적·상한·깨진 파일.

모든 테스트는 임시 경로를 쓴다(실제 ``~/.lolcoach/usage.json`` 은 건드리지 않는다).
"""
import json
from types import SimpleNamespace

import pytest

from coach.agent.usage_ledger import PRICES, UsageLedger, usage_cost


def test_ledger_prices_and_persist(tmp_path):
    assert PRICES["opus-5-5"] == (4, 20)
    assert PRICES["sonnet-5-5"] == (2, 10)
    assert PRICES["haiku-5-5"] == (0.10, 0.50)
    path = tmp_path / "usage.json"
    led = UsageLedger(path)
    assert led.total == 0.0 and not path.exists()          # 열기만 해서는 파일을 만들지 않는다
    cost = led.add("claude-haiku-5-5", SimpleNamespace(input_tokens=1000, output_tokens=500))
    assert cost == pytest.approx(0.00035)                   # 1000×0.10/1M + 500×0.50/1M
    assert led.total == pytest.approx(0.00035)
    again = UsageLedger(path)                               # 다시 열면 누적 유지
    assert again.total == pytest.approx(0.00035)
    again.add("claude-haiku-5-5", {"input_tokens": 1000, "output_tokens": 500})   # dict usage 도 받는다
    assert UsageLedger(path).total == pytest.approx(0.0007)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["total_usd"] == pytest.approx(0.0007) and data["calls"] == 2
    assert data["by_model"]["claude-haiku-5-5"]["output_tokens"] == 1000


def test_cache_multipliers_and_unknown_model():
    # 캐시 쓰기 ×1.25, 읽기 ×0.1 (입력 단가 기준) — Opus 5.5 입력 $4/1M
    u = {"input_tokens": 0, "output_tokens": 0,
         "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 1000}
    assert usage_cost("claude-opus-5-5", u) == pytest.approx(1000 * 4 * 1.25 / 1e6 + 1000 * 4 * 0.1 / 1e6)
    # 모르는 모델·모델 없음은 표의 가장 비싼 단가($5/$25)로 센다
    u2 = {"input_tokens": 1000, "output_tokens": 1000}
    worst = 1000 * 5 / 1e6 + 1000 * 25 / 1e6
    assert usage_cost("claude-mystery-9", u2) == pytest.approx(worst)
    assert usage_cost(None, u2) == pytest.approx(worst)
    assert usage_cost("claude-sonnet-5-5", u2) == pytest.approx(1000 * 2 / 1e6 + 1000 * 10 / 1e6)


def test_fallback_models_priced():
    """서버 폴백이 답할 수 있는 모델은 자기 단가로 센다(Opus 5·4.8·4.7 $5/$25, Sonnet 5 $2/$10).

    'opus-5' 가 'claude-opus-5-5' 에 부분 문자열로 들어 있어도 5.5 는 5.5 단가($4/$20)로 남아야 한다.
    """
    u = {"input_tokens": 1000, "output_tokens": 1000}
    five_25 = 1000 * 5 / 1e6 + 1000 * 25 / 1e6
    for m in ("claude-opus-4-8", "claude-opus-4-7", "claude-opus-5"):
        assert usage_cost(m, u) == pytest.approx(five_25), m
    assert usage_cost("claude-sonnet-5", u) == pytest.approx(1000 * 2 / 1e6 + 1000 * 10 / 1e6)
    assert usage_cost("claude-opus-5-5", u) == pytest.approx(1000 * 4 / 1e6 + 1000 * 20 / 1e6)
    assert usage_cost("claude-haiku-5-5", u) == pytest.approx(1000 * 0.10 / 1e6 + 1000 * 0.50 / 1e6)
    # 날짜 접미사·플랫폼 접두사가 붙어도 같은 모델
    assert usage_cost("claude-opus-4-8-20260101", u) == pytest.approx(five_25)
    assert usage_cost("anthropic.claude-haiku-5-5", u) == pytest.approx(1000 * 0.10 / 1e6 + 1000 * 0.50 / 1e6)
    for key, price in (("opus-5", (5, 25)), ("opus-4-8", (5, 25)), ("opus-4-7", (5, 25)), ("sonnet-5", (2, 10))):
        assert PRICES[key] == price
    # 토큰 필드가 None 이어도(SDK 선택 필드) 0 으로 본다
    assert usage_cost("claude-haiku-5-5", SimpleNamespace(input_tokens=10, output_tokens=0,
                                                         cache_creation_input_tokens=None,
                                                         cache_read_input_tokens=None)) == pytest.approx(1e-6)


def test_usage_none_is_free_and_not_written(tmp_path):
    path = tmp_path / "usage.json"
    led = UsageLedger(path)
    assert led.add("claude-opus-5-5", None) == 0.0
    assert led.total == 0.0 and not path.exists()


def test_ledger_cap(tmp_path):
    path = tmp_path / "usage.json"
    led = UsageLedger(path, cap_usd=0.0005)
    hk = {"input_tokens": 1000, "output_tokens": 500}
    led.add("claude-haiku-5-5", hk)
    assert not led.over_cap                                 # 0.00035 < 0.0005
    led.add("claude-haiku-5-5", hk)
    assert led.over_cap                                     # 0.0007 ≥ 0.0005
    assert UsageLedger(path, cap_usd=0.0005).over_cap       # 다음 실행에서도 상한 유지
    led.reset()                                             # 수동 초기화
    assert led.total == 0.0 and not led.over_cap
    assert UsageLedger(path, cap_usd=0.0005).total == 0.0   # 초기화도 파일에 남는다


def test_ledger_corrupt_file(tmp_path):
    path = tmp_path / "usage.json"
    path.write_text("{not json", encoding="utf-8")
    led = UsageLedger(path, cap_usd=0.001)
    assert led.total == 0.0 and not led.over_cap            # 0 에서 시작
    bak = tmp_path / "usage.json.bak"
    assert bak.read_text(encoding="utf-8") == "{not json"   # 깨진 원본은 .bak 로 보존
    led.add("claude-haiku-5-5", {"input_tokens": 1000, "output_tokens": 500})
    assert json.loads(path.read_text(encoding="utf-8"))["total_usd"] == pytest.approx(0.00035)
    led.add("claude-haiku-5-5", {"input_tokens": 4000, "output_tokens": 2000})
    assert led.over_cap                                     # 상한은 계속 지킨다
    # 형식은 JSON 이지만 내용이 이상해도(음수 합계·리스트) 깨진 파일로 본다. 기존 .bak 는 덮지 않는다.
    path.write_text(json.dumps({"total_usd": -5}), encoding="utf-8")
    assert UsageLedger(path).total == 0.0
    assert bak.read_text(encoding="utf-8") == "{not json"
    assert len(list(tmp_path.glob("usage.json.bak*"))) == 2
    path.write_text("[1, 2]", encoding="utf-8")
    assert UsageLedger(path).total == 0.0


def test_ledger_two_runs_accumulate(tmp_path):
    """같은 장부를 연 두 실행(예: 코치 + 구현 중 확인 스크립트)의 비용이 서로 덮어쓰지 않고 합쳐진다."""
    path = tmp_path / "usage.json"
    a, b = UsageLedger(path), UsageLedger(path)
    hk = {"input_tokens": 1000, "output_tokens": 500}
    a.add("claude-haiku-5-5", hk)
    b.add("claude-haiku-5-5", hk)                           # b 는 a 가 쓴 뒤의 파일 위에 더한다
    assert b.total == pytest.approx(0.0007)
    assert UsageLedger(path).total == pytest.approx(0.0007)


def _fail_mkstemp(*a, **k):
    raise PermissionError("denied")


def test_write_failure_keeps_memory_total_and_reports(tmp_path, monkeypatch):
    """쓰기에 실패해도 이번 실행의 합계·상한은 유지되고, 실패는 last_error 로 드러난다."""
    import coach.agent.usage_ledger as ul
    path = tmp_path / "usage.json"
    led = UsageLedger(path, cap_usd=0.0005)
    assert led.last_error is None
    monkeypatch.setattr(ul.tempfile, "mkstemp", _fail_mkstemp)
    hk = {"input_tokens": 1000, "output_tokens": 500}
    assert led.add("claude-haiku-5-5", hk) == pytest.approx(0.00035)
    led.add("claude-haiku-5-5", hk)
    assert led.total == pytest.approx(0.0007) and led.over_cap
    assert "쓰기 실패" in led.last_error and not path.exists()
    assert list(tmp_path.iterdir()) == []                   # 임시 파일 찌꺼기 없음


def test_read_failure_reports(tmp_path):
    path = tmp_path / "usage.json"
    path.mkdir()                                            # 파일 자리에 폴더 → 읽기 OSError
    led = UsageLedger(path)
    assert led.total == 0.0 and "읽기 실패" in led.last_error


def test_corruption_during_run_keeps_memory_total(tmp_path):
    """실행 도중 장부가 깨지면 .bak 로 보존하고, 메모리 합계를 유지한 채 다시 쓴다(상한이 0 으로 풀리지 않음)."""
    path = tmp_path / "usage.json"
    led = UsageLedger(path, cap_usd=0.0006)
    hk = {"input_tokens": 1000, "output_tokens": 500}
    led.add("claude-haiku-5-5", hk)
    path.write_text("{garbage", encoding="utf-8")
    led.add("claude-haiku-5-5", hk)
    assert led.total == pytest.approx(0.0007) and led.over_cap
    assert (tmp_path / "usage.json.bak").read_text(encoding="utf-8") == "{garbage"
    assert json.loads(path.read_text(encoding="utf-8"))["total_usd"] == pytest.approx(0.0007)
    assert "usage.json.bak" in led.last_error and "유지" in led.last_error

"""LLM 비용 장부 — 응답 ``usage`` 로 달러를 계산해 실행 간에 누적하고 상한을 지킨다 (스펙 §6.6).

· 장부 파일 기본 위치 ``~/.lolcoach/usage.json``. 여러 번 실행·구현 중 확인 스크립트의 호출을 모두 합친다.
· 단가는 **응답의 ``model`` 기준**(서버 폴백으로 다른 모델이 답해도 그 모델 단가). 폴백이 답할 수 있는 모델
  (Opus 5·4.8·4.7, Sonnet 5)도 표에 있다. 모르는 모델은 표의 가장 비싼 단가.
· 캐시 쓰기 ×1.25, 캐시 읽기 ×0.1 (입력 단가 기준).
· 파일이 없으면 0 에서 시작, 깨졌으면 ``.bak`` 로 보존하고 0 에서 시작한다. 상한(``cap_usd``)은 계속 지킨다.
· 초기화는 수동(``reset``). 코치가 돌고 있지 않을 때 하는 것을 전제로 한다(아래 ``add`` 의 병합 규칙 참조).
· 파일 읽기·쓰기 문제(못 읽음·깨짐·못 씀)는 ``last_error`` 에 남는다. ``CoachAgent`` 가 새 오류를 한 번씩 로그로 알린다
  — 장부를 못 쓰면 다음 실행이 0 에서 시작해 실행 간 상한이 약해지므로 조용히 넘기지 않는다.
· 프로세스 간 잠금은 없다(스레드 잠금만). 두 실행이 **동시에** 쓰면 읽기→쓰기 사이에 끼어든 쪽의 몫이 빠져
  적게 셀 수 있다. 코치는 한 번에 하나만 돈다는 전제.

이 장부는 **추정치**다. 실제 청구와 다를 수 있는 지점:
  [Hypothesis] 캐시 읽기 ×0.1 은 스펙 값. 2026-11 문서 기준 Opus 5.5($0.20)·Sonnet 5.5($0.10) 캐시 읽기는
  입력 단가의 0.05 배라 이 장부가 **더 크게** 센다(상한 쪽으로 안전).
  [Hypothesis] Haiku 5.5 단가는 100K 토큰 이하 프롬프트 기준(넘으면 $0.50/$2.50). 코치 프롬프트는 수천 토큰이라
  넘지 않는다고 본다.
  [Hypothesis] 서버 폴백 턴은 전부 최종 응답 모델 단가로 센다(거절된 원래 모델 몫을 따로 나누지 않음, 스펙 결정).
  알려진 한계: 스트림 **도중** 오류(연결 끊김·중간 오류 이벤트)로 최종 메시지를 받지 못한 호출은 장부에 들어가지 않는다
  (이미 청구된 토큰이 있으면 그만큼 적게 센다).
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

DEFAULT_LEDGER_PATH = "~/.lolcoach/usage.json"

# 1M 토큰당 (입력, 출력) 달러. 키 = 모델 ID 에서 "claude-" 와 날짜 접미사를 뺀 것("claude-haiku-5-5" → "haiku-5-5").
# 뒤의 네 모델은 서버 폴백(fallbacks="default")이 대신 답할 수 있는 모델(컨트롤러 결정 2026-12-14).
PRICES: dict[str, tuple[float, float]] = {
    "opus-5-5": (4.0, 20.0),
    "sonnet-5-5": (2.0, 10.0),
    "haiku-5-5": (0.10, 0.50),
    "opus-5": (5.0, 25.0),
    "opus-4-8": (5.0, 25.0),
    "opus-4-7": (5.0, 25.0),
    "sonnet-5": (2.0, 10.0),
}
CACHE_WRITE_MULT = 1.25
CACHE_READ_MULT = 0.1

_TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")

# "claude-<계열>-<주>[-<부>]" + 선택적 날짜 접미사(-YYYYMMDD). 앞의 플랫폼 접두사("anthropic." 등)는 무시.
# 부분 문자열 매칭을 쓰지 않는 이유: "opus-5" 가 "claude-opus-5-5" 안에도 들어 있다.
_MODEL_RE = re.compile(r"claude-([a-z]+-\d{1,2}(?:-\d{1,2})?)(?:-\d{8})?$")


def price_for(model: Optional[str]) -> tuple[float, float]:
    """모델 ID → (입력, 출력) 1M 토큰당 달러. 모르는 모델(None·형식 다름 포함)은 표의 가장 비싼 입력·출력 단가."""
    m = _MODEL_RE.search(str(model or "").strip().lower())
    p = PRICES.get(m.group(1)) if m else None
    if p is not None:
        return p
    return (max(p[0] for p in PRICES.values()), max(p[1] for p in PRICES.values()))


def _tok(usage: Any, name: str) -> int:
    """usage(SDK 객체 또는 dict)에서 토큰 수 하나. 없거나 None·숫자 아님·음수는 0."""
    v = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
    try:
        n = int(v or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, n)


def usage_cost(model: Optional[str], usage: Any) -> float:
    """응답 1개의 비용(달러). ``usage`` 가 None 이면 0."""
    if usage is None:
        return 0.0
    p_in, p_out = price_for(model)
    t = {k: _tok(usage, k) for k in _TOKEN_FIELDS}
    return (t["input_tokens"] * p_in
            + t["cache_creation_input_tokens"] * p_in * CACHE_WRITE_MULT
            + t["cache_read_input_tokens"] * p_in * CACHE_READ_MULT
            + t["output_tokens"] * p_out) / 1_000_000


def _now_iso() -> str:
    """지금 시각(UTC, 초 단위 ISO-8601 ``YYYY-MM-DDTHH:MM:SSZ``) — 장부의 ``updated`` 칸."""
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty() -> dict:
    """빈 장부 dict(합계 0). 파일이 없거나 깨졌을 때·``reset`` 때 쓴다."""
    return {"v": 1, "total_usd": 0.0, "calls": 0, "by_model": {}, "updated": None}


class UsageLedger:
    """실행 간에 누적되는 LLM 비용 장부.

    Parameters
    ----------
    path : 장부 JSON 경로(``~`` 확장). 열기만 해서는 파일을 만들지 않는다 — 첫 ``add``/``reset`` 때 쓴다.
    cap_usd : 누적 상한(달러). ``total >= cap_usd`` 이면 ``over_cap``.

    ``last_error`` 에 마지막 파일 읽기/쓰기 오류를 남긴다(쓰기에 실패해도 메모리 합계는 늘어 이번 실행의 상한은 지킨다).
    여러 스레드에서 불러도 된다(잠금).
    """

    def __init__(self, path=DEFAULT_LEDGER_PATH, cap_usd: float = 10.0):
        self.path = Path(os.path.expanduser(str(path)))
        self.cap_usd = float(cap_usd)
        self.last_error: Optional[str] = None
        self._lock = threading.Lock()
        self._data = self._load(in_run=False)

    # ── 조회 ──
    @property
    def total(self) -> float:
        """누적 비용(달러)."""
        return float(self._data["total_usd"])

    @property
    def over_cap(self) -> bool:
        """누적 비용이 상한 이상이면 True."""
        return self.total >= self.cap_usd

    # ── 기록 ──
    def add(self, model: Optional[str], usage: Any) -> float:
        """응답 1개의 사용량을 더하고 파일에 남긴다. 이번 비용(달러)을 돌려준다.

        ``usage`` 가 None(가짜 클라이언트 등)이면 아무것도 쓰지 않고 0.
        더하기 전에 파일을 다시 읽어, 다른 실행이 그사이 더 쓴 합계가 있으면 그 위에 더한다
        (파일이 지워졌거나 깨졌으면 메모리 합계를 유지 — 실행 도중 상한이 풀리지 않게).
        """
        if usage is None:
            return 0.0
        cost = usage_cost(model, usage)
        key = str(model or "unknown")
        with self._lock:
            disk = self._load(in_run=True)
            if float(disk["total_usd"]) > self.total:
                self._data = disk
            d = self._data
            d["total_usd"] = float(d["total_usd"]) + cost
            d["calls"] = int(d.get("calls", 0)) + 1
            rows = d.setdefault("by_model", {})
            row = rows.get(key)
            if not isinstance(row, dict):
                row = rows[key] = {"usd": 0.0, "calls": 0}
            row["usd"] = float(row.get("usd", 0.0)) + cost
            row["calls"] = int(row.get("calls", 0)) + 1
            for f in _TOKEN_FIELDS:
                row[f] = int(row.get(f, 0)) + _tok(usage, f)
            d["updated"] = _now_iso()
            self._save()
        return cost

    def reset(self) -> None:
        """장부를 0 으로 초기화하고 파일에 남긴다(수동 명령용)."""
        with self._lock:
            self._data = _empty()
            self._data["updated"] = _now_iso()
            self._save()

    # ── 파일 ──
    def _load(self, in_run: bool) -> dict:
        """파일 → 장부 dict. 없으면 빈 장부, 깨졌으면 ``.bak`` 로 옮기고 빈 장부, 못 읽으면 빈 장부 + last_error.

        in_run: ``add`` 도중 다시 읽는 경우 True — 빈 장부가 돌아와도 ``add`` 가 메모리 합계를 유지하므로
        오류 문구를 그에 맞게 쓴다(시작 때는 "0 에서 시작").
        """
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _empty()
        except OSError as e:
            after = "이번 실행 합계로 계속" if in_run else "0 에서 시작(이전 실행 누적액 모름)"
            self.last_error = f"장부 읽기 실패({type(e).__name__}: {e}) — {after}"
            return _empty()
        try:
            data = json.loads(raw)
            total = float(data["total_usd"])
            calls = int(data.get("calls", 0))
            if not math.isfinite(total) or total < 0 or not isinstance(data.get("by_model", {}), dict):
                raise ValueError("bad total_usd/by_model")
        except Exception:
            self._backup_corrupt(in_run)
            return _empty()
        out = _empty()
        out.update(data)
        out["total_usd"] = total
        out["calls"] = calls
        return out

    def _backup_corrupt(self, in_run: bool) -> None:
        """깨진 장부를 ``<이름>.bak`` 로 옮긴다(이미 있으면 시각을 붙여 덮지 않는다). 결과는 last_error 에 남긴다."""
        bak = self.path.with_name(self.path.name + ".bak")
        if bak.exists():
            bak = self.path.with_name(f"{self.path.name}.bak.{time.time_ns()}")
        after = "이번 실행 합계는 유지" if in_run else "0 에서 시작"
        try:
            os.replace(self.path, bak)
            self.last_error = f"깨진 장부를 {bak} 로 보존 — {after}"
        except OSError as e:
            self.last_error = f"깨진 장부 보존 실패({type(e).__name__}: {e}) — {after}"

    def _save(self) -> None:
        """원자적 쓰기(같은 폴더 임시 파일 → os.replace). 실패는 last_error 에 남긴다(CoachAgent 가 로그로 알림)."""
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=f".{self.path.name}.", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
            tmp = None
        except OSError as e:
            self.last_error = (f"장부 쓰기 실패({type(e).__name__}: {e}) — 이번 실행의 상한은 지키지만 "
                               "다음 실행에 누적액이 남지 않을 수 있음")
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

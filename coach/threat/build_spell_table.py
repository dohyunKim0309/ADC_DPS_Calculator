"""spell_table.json / spell_coverage.json 생성기. [Experimental]

실행(repo 루트):  python -m coach.threat.build_spell_table [--version 16.24.1] [--cache DIR]

입력: DDragon championFull.json(툴팁·랭크 수) + CDragon `latest` 챔피언 bin(계산식).
출력(커밋 대상, 런타임은 네트워크 없이 이 파일만 읽는다):
  coach/threat/spell_table.json     챔피언별 스킬 피해 공식(선형 근사) — status ok 만 수치 포함
  coach/threat/spell_coverage.json  상태 집계 + 챔피언별 미지원 사유(정직한 커버리지 보고)
주의: CDragon 'latest' 와 DDragon 버전이 한 패치 어긋날 수 있다(메타에 둘 다 기록).
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import json
import os
from pathlib import Path

import requests

from coach.threat.spell_extract import extract_champion

HERE = Path(__file__).resolve().parent
TABLE_PATH = HERE / "spell_table.json"
COVERAGE_PATH = HERE / "spell_coverage.json"
DD = "https://ddragon.leagueoflegends.com/cdn/{ver}/data/en_US/championFull.json"
CD_BIN = "https://raw.communitydragon.org/latest/game/data/characters/{n}/{n}.bin.json"
CD_META = "https://raw.communitydragon.org/latest/content-metadata.json"


def _get_json(url: str, cache: Path | None, name: str) -> dict:
    """URL JSON 을 받아 cache/name 에 저장(있으면 재사용)."""
    if cache is not None:
        p = cache / name
        if p.exists() and p.stat().st_size > 0:
            return json.loads(p.read_text(encoding="utf-8"))
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    data = r.json()
    if cache is not None:
        (cache / name).write_text(json.dumps(data), encoding="utf-8")
    return data


def build(version: str, cache: Path | None) -> tuple[dict, dict]:
    """전 챔피언 추출 → (table, coverage)."""
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
    dd = _get_json(DD.format(ver=version), cache, f"championFull_{version}.json")["data"]
    try:
        cd_version = requests.get(CD_META, timeout=30).json().get("version")
    except Exception:  # 메타만 실패해도 표는 만든다
        cd_version = None

    def one(key):
        try:
            b = _get_json(CD_BIN.format(n=key.lower()), cache, f"{key.lower()}.bin.json")
        except Exception as exc:
            return key, None, str(exc)
        return key, extract_champion(b, dd[key]), None

    champs, cov_champs = {}, {}
    status = collections.Counter()
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        results = list(ex.map(one, sorted(dd)))
    for key, res, err in results:
        if res is None:
            cov_champs[key] = {"error": err}
            status["bin_error"] += 1
            continue
        spells = []
        for s in res["spells"]:
            status[s["status"]] += 1
            if s["status"] == "ok":
                spells.append(s)
            else:
                spells.append({k: s[k] for k in ("slot", "id", "name", "status") if k in s}
                              | ({"reason": s["reason"]} if "reason" in s else {}))
        champs[key] = {"name": res["name"], "spells": spells}
        n_dmg = sum(1 for s in spells if s["status"] != "no_damage")
        n_ok = sum(1 for s in spells if s["status"] == "ok")
        cov_champs[key] = {"damaging": n_dmg, "ok": n_ok,
                           "coverage": round(n_ok / n_dmg, 3) if n_dmg else None,
                           "problems": {s["slot"]: s.get("reason", s["status"])
                                        for s in spells if s["status"] == "unsupported"}}
    meta = {"ddragon_version": version, "cdragon_version": cd_version,
            "generator": "coach.threat.build_spell_table", "tag": "[Experimental]"}
    table = {"meta": meta, "champions": champs}
    full = sum(1 for c in cov_champs.values() if c.get("coverage") == 1.0)
    any_ok = sum(1 for c in cov_champs.values() if c.get("ok"))
    coverage = {"meta": meta,
                "summary": {"champions": len(dd), "champions_full": full,
                            "champions_any": any_ok, "spells": dict(status),
                            "damaging_spells": sum(v for k, v in status.items()
                                                   if k not in ("no_damage", "bin_error")),
                            },
                "champions": cov_champs}
    return table, coverage


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", default="16.24.1")
    ap.add_argument("--cache", default=os.environ.get("COACH_THREAT_CACHE"))
    args = ap.parse_args()
    table, coverage = build(args.version, Path(args.cache) if args.cache else None)
    TABLE_PATH.write_text(json.dumps(table, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    COVERAGE_PATH.write_text(json.dumps(coverage, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(coverage["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()

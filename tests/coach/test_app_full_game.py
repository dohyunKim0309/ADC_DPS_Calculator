# -*- coding: utf-8 -*-
"""합성 풀게임 리플레이(카이사, 0:30~24:00) 종단 테스트.

픽스처: ``fixtures/app/full_game_kaisa.jsonl.gz`` (생성기 ``_make_full_game.py`` 의 각본 — 실제 게임 기록 아님).
추천은 결정적 결과를 위해 ``InlineRecoWorker`` 로 바꿔 끼운다(앱 기본은 별도 프로세스).

검증하는 것(통합 리플레이에서 실제로 발견·수정한 결함의 회귀 방지 포함):
- 용 1분 전 알림이 첫 스폰(5:00)·리스폰(처치 + 5:00) 1분 전에 나온다.
- 완성 알림은 골드가 실제로 모였을 때만 나온다(워커에 StaticData 가 없어 id 가 -1 로 일치하던 오탐 회귀).
- 죽은 동안 상점 추천이 나온다(사망 중 교전 판정으로 억제되던 회귀).
- 상점 추천은 가진 골드를 충분히 쓴다(골드 효율 비율만 보고 단검 250G 만 권하던 회귀).
"""
import re
from pathlib import Path

import pytest

from coach.app import AppOptions, CoachApp
from coach.reco.worker import InlineRecoWorker

FIX = Path(__file__).parent / "fixtures" / "app" / "full_game_kaisa.jsonl.gz"


@pytest.fixture(scope="module")
def timeline():
    """[(게임 시각, 출력 줄)] 과 게임 시각별 내 골드."""
    lines, times, gold = [], [], {}
    app = CoachApp(AppOptions(mode="replay", replay_path=str(FIX), speed=0.0, text_only=True, no_input=True,
                              no_vision=True, threaded_speech=False, no_llm=True, print_fn=lines.append))
    app.build()
    app.reco_worker = InlineRecoWorker(config=app.reco_worker.config)
    orig = app.on_state

    def on_state(s):
        n = len(lines)
        orig(s)
        gold[s.game_time] = s.me.current_gold
        times.extend([s.game_time] * (len(lines) - n))
    app.on_state = on_state
    n = app.run()
    app.shutdown()
    assert n == 283
    head = len(lines) - len(times)
    return list(zip(times, lines[head:])), gold


def _at(tl, pattern):
    return [t for t, l in tl if re.search(pattern, l)]


def test_dragon_recall_one_minute_before_each_spawn(timeline):
    tl, _ = timeline
    # 첫 용 5:00, 처치 5:20/11:20/17:00 → 리스폰 10:20/16:20/22:00
    assert _at(tl, "용 1분 전") == [240.0, 560.0, 920.0, 1260.0]


def test_complete_alert_only_when_affordable(timeline):
    tl, gold = timeline
    hits = [(t, l) for t, l in tl if "완성 골드가 모였습니다" in l]
    assert hits, "완성 알림이 한 번도 없다"
    assert all(gold[t] >= 1500 for t, _ in hits), hits   # 2:05 에 300G 로 크라켄 완성이라던 오탐 회귀
    assert min(t for t, _ in hits) > 300


def test_shop_advice_while_dead_spends_gold(timeline):
    tl, gold = timeline
    hits = [(t, l) for t, l in tl if "부활 대기 중" in l]
    assert hits and 930 <= hits[0][0] < 955
    cost = int(re.search(r"\((\d+)골드\)", hits[0][1]).group(1))
    assert cost >= 0.5 * gold[hits[0][0]], (cost, gold[hits[0][0]])


def test_no_error_lines(timeline):
    tl, _ = timeline
    assert not [l for _, l in tl if "error" in l.lower() or "오류" in l]

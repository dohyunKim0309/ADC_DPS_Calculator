# -*- coding: utf-8 -*-
"""랭크별 마나 비용이 라이브(DDragon 16.24.1 `cost`)와 같은지.

2026-12-13 패치 반영 때 CDragon bin 의 `mana` 배열을 쿨다운 배열처럼 "0랭크부터"로 읽어 한 칸씩 밀려
들어갔다(실제로 `mana` 는 1랭크부터다). 카이사 W·징크스 W 와 같은 실수이고, 여기서는 나머지 네 스킬을 본다.
"""
from adc_sim.champion import Azir, CogMaw, Ezreal


def test_ezreal_q_mana_by_rank():
    assert [Ezreal(level=18, q_level=r).mana_cost["q"] for r in range(1, 6)] == [28.0, 31.0, 34.0, 37.0, 40.0]


def test_cogmaw_e_mana_by_rank():
    assert [CogMaw(level=18, e_level=r).mana_cost["e"] for r in range(1, 6)] == [40.0, 55.0, 70.0, 85.0, 100.0]


def test_azir_q_and_w_mana_by_rank():
    assert Azir.Q_MANA == [70.0, 80.0, 90.0, 100.0, 110.0]
    assert Azir.W_MANA == [40.0, 35.0, 30.0, 25.0, 20.0]

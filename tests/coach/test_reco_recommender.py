"""coach.reco.recommender 테스트.

핵심 골든: 라이브 상태 = 저장소 코어 티어(유나라, 브루저 아키타입, 패키지 A, TC1)이고 미래 상태도
저장소 레벨·타깃 표로 투영하면, 추천 score 가 receding.solve 의 같은 슬롯 점수와 같고 첫 선택도
같아야 한다. 슬롯 1(아무것도 없음)은 저장소가 앵커를 (DPS 0, 골드 0)으로 두는 반면 라이브는
도란+신발 상태 D(S) 를 앵커로 쓰므로 맞출 수 없다 — 슬롯 2·3 으로 검증한다.
"""
import math

import pytest

from adc_sim.data.items_data import ARMOR_PEN_EXCLUSIVE, ADC_PACKAGES
from adc_sim.data.recipe_states import partial_states
from adc_sim.settings import DEFAULT_DISCOUNT_GAMMA, discount_gamma
from adc_sim.simulations import receding
from adc_sim.simulations import yunara as Y
from adc_sim.simulations.target_archetypes import bonus_hp, core_target_stats, half_target_stats
from coach.reco import adapter as A
from coach.reco import recommender as R
from coach.reco.targets import archetype_targets
from coach.reco.types import RecoInput, TargetSpec

ENEMIES = (
    dict(champion="Ornn", role="TOP", hp=2600, armor=140, mr=80, ad_gold=0, ap_gold=3000),
    dict(champion="LeeSin", role="JUNGLE", hp=2100, armor=90, mr=50, ad_gold=5000, ap_gold=0),
    dict(champion="Ahri", role="MIDDLE", hp=1700, armor=60, mr=40, ad_gold=0, ap_gold=6000),
    dict(champion="Jhin", role="BOTTOM", hp=1650, armor=55, mr=35, ad_gold=7000, ap_gold=0),
    dict(champion="Nautilus", role="UTILITY", hp=2300, armor=110, mr=60, ad_gold=0, ap_gold=2000),
)
BRUISER_T3 = [TargetSpec("bruiser", 2650, 125, 50, 1.0)]


def _repo_yunara_context(archetype="bruiser"):
    """저장소 SimCache 와 같은 투영: 완성 n개 = 코어 n 레벨·타깃, 하프 = 하프 레벨·보간 타깃."""
    tiers = core_target_stats(archetype)

    def ctx(n, half):
        if half:
            lvl = Y.HALF_TIER_LEVELS[n]
            cfg = Y.CORE_YUNARA_LEVELS[n]
            r_guard = 1 if lvl < 11 else (2 if lvl < 16 else 3)
            ab = {"Q": cfg["q_level"], "W": cfg["w_level"], "R": min(cfg["r_level"], r_guard)}
            st = half_target_stats(n, archetype)
        else:
            cfg = Y.CORE_YUNARA_LEVELS[n]
            lvl = cfg["level"]
            ab = {"Q": cfg["q_level"], "W": cfg["w_level"], "R": cfg["r_level"]}
            st = tiers[n]
        t = TargetSpec("arch", st["hp"], st["armor"], st["mr"], 1.0, bonus_hp(st["hp"]))
        return R.Context(lvl, ab, (t,))
    return ctx


@pytest.mark.parametrize("slot", [2, 3])
def test_golden_matches_receding_solve(slot):
    """라이브 상태 = 저장소 코어 (slot−1) → score 와 첫 선택이 receding.solve 와 일치."""
    pkg = ADC_PACKAGES[0]   # 도란검 + 광전사
    cache = Y.SimCache(pkg, 1)
    horizon = slot + 2     # 라이브 룩어헤드 2 = 저장소 horizon slot+2
    out = receding.solve(Y.build_spec(horizon=horizon), cache, horizon=horizon)
    fixed = tuple(out["trajectory"][:slot - 1])
    step = out["steps"][slot - 1]

    inp = RecoInput("Yunara", Y.CORE_YUNARA_LEVELS[slot - 1]["level"], gold=99999,
                    completed=fixed, doran_key=pkg["doran"], boots_key=pkg["boots"],
                    keystone="LethalTempo", quest_boots_slot=False)
    cfg = R.RecoConfig(rank_by="score", quantize=False, score_top=None, budget_s=120, top_n=50)
    res = R.recommend_detailed(inp, cfg, targets=BRUISER_T3, context_fn=_repo_yunara_context(),
                               memo=A.DpsMemo())
    assert res.gamma == pytest.approx(discount_gamma("yunara"))   # 저장소 설정을 그대로 따른다
    top = res.rows[0]
    assert top["item"] == step["item"]
    assert top["score"] == pytest.approx(step["score"], rel=1e-9)
    mine = {r["item"]: r["score"] for r in res.rows}
    for alt in step["alternatives"]:
        assert mine[alt["item"]] == pytest.approx(alt["score"], rel=1e-9)


def _inp(**kw):
    base = dict(champion_key="Yunara", level=11, gold=1300, game_time=600,
                completed=("kraken",), doran_key="doranblade", boots_key="berserker",
                keystone="LethalTempo", abilities={"Q": 5, "W": 3, "E": 1, "R": 2},
                enemies=ENEMIES)
    base.update(kw)
    return RecoInput(**base)


def test_gamma_zero_ranks_by_pure_mdpg():
    """γ=0 ⇒ score = 첫 스텝의 순수 마지널 DPG(미래 항 0), 순위 = 그 mDPG 순위.

    receding.score_combo 규약상 첫 스텝은 x 의 **하프(하위템) 스텝**이다(0**0 = 1, 나머지 γ^k = 0).
    하프 후보가 없는 아이템(조합식 미보유)은 select_half 가 완성 상태를 돌려주므로 완성 mDPG 와 같다.
    """
    cfg = R.RecoConfig(gamma=0.0, rank_by="score", score_top=None, budget_s=60, top_n=50)
    res = R.recommend_detailed(_inp(), cfg, memo=A.DpsMemo())
    for r in res.rows:
        assert r["score"] == pytest.approx(r["half_mdpg"], rel=1e-12, abs=1e-12)
    by_score = [r["item"] for r in res.rows]
    by_mdpg = [r["item"] for r in sorted(res.rows, key=lambda r: -r["half_mdpg"])]
    assert by_score == by_mdpg
    # 하프 없는 형태(완성만 산다)를 보려면 rank_by="mdpg"(완성 mDPG 1차) — 그 순위는 mdpg 내림차순.
    # 유나라 기본 규칙은 score 단일이므로 명시한다.
    res2 = R.recommend_detailed(_inp(), R.RecoConfig(gamma=0.0, rank_by="mdpg", tie_pct=0.0,
                                                     top_n=50),
                                memo=A.DpsMemo())
    m = [r.mdpg_now for r in res2.recommendations]
    assert m == sorted(m, reverse=True)


def test_gamma_precedence(monkeypatch):
    """reco.gamma > RANKING_GAMMA_OVERRIDES > DEFAULT.

    유나라는 상시 0.7(2026-12-14 확정)이라 구분이 안 되므로, 오버라이드 경로는 카이사에 임시로 하나 넣어 검사한다.
    """
    assert R.resolve_gamma("Yunara") == pytest.approx(discount_gamma("yunara"))
    assert R.resolve_gamma("KaiSa") == pytest.approx(DEFAULT_DISCOUNT_GAMMA)
    monkeypatch.setitem(R.RANKING_GAMMA_OVERRIDES, "kaisa", 0.6)
    assert R.resolve_gamma("KaiSa") == pytest.approx(0.6)
    assert R.resolve_gamma("Yunara", 0.3) == pytest.approx(0.3)


def test_rank_mdpg_first_with_tie_on_score():
    """기본 순위: 1차 mDPG, 최고치 0.5% 안 동률 묶음만 score."""
    rows = [{"item": "a", "mdpg": 100.0, "score": 1.0},
            {"item": "b", "mdpg": 99.8, "score": 5.0},
            {"item": "c", "mdpg": 99.0, "score": 9.0}]
    assert [r["item"] for r in R._order(rows, "mdpg", 0.5)] == ["b", "a", "c"]
    assert [r["item"] for r in R._order(rows, "score", 0.5)] == ["c", "b", "a"]


def test_rank_rule_precedence(monkeypatch):
    """순위 규칙 우선순위는 γ 와 같다: reco.rank_by > settings.RANKING_RULE_OVERRIDES[챔프] > 기본 "mdpg".

    저장소 설정상 유나라는 score 단일(2026-12-14 확정), 카이사는 기본(mDPG 1차).
    """
    assert R.resolve_rank_by("Yunara") == "score"
    assert R.resolve_rank_by("KaiSa") == "mdpg"
    assert R.resolve_rank_by("Yunara", "mdpg") == "mdpg"      # 명시 설정 > 저장소 예외
    assert R.resolve_rank_by("KaiSa", "score") == "score"     # 명시 설정 > 저장소 기본
    monkeypatch.setitem(R.RANKING_RULE_OVERRIDES, "kaisa", "score")
    assert R.resolve_rank_by("KaiSa") == "score"
    monkeypatch.delitem(R.RANKING_RULE_OVERRIDES, "yunara")
    assert R.resolve_rank_by("Yunara") == "mdpg"


def test_shipped_config_follows_repository_rank_rule(tmp_path):
    """배포 default.yaml 의 reco.rank_by = null(저장소 설정을 따름). 사용자 설정의 명시값은 양방향으로 이긴다."""
    from coach.config import load_config
    shipped = R.RecoConfig.from_mapping(load_config(use_env=False, use_home=False).get("reco"))
    assert shipped.rank_by is None and R.RecoConfig().rank_by is None
    assert R.resolve_rank_by("Yunara", shipped.rank_by) == "score"
    assert R.resolve_rank_by("KaiSa", shipped.rank_by) == "mdpg"
    for value, champ in (("mdpg", "Yunara"), ("score", "KaiSa")):
        p = tmp_path / f"{value}.yaml"
        p.write_text(f"reco:\n  rank_by: {value}\n", encoding="utf-8")
        user = R.RecoConfig.from_mapping(load_config(p).get("reco"))
        assert R.resolve_rank_by(champ, user.rank_by) == value


def test_rank_rules_disagree_champion_default_picks_rule():
    """두 규칙이 1순위를 다르게 고르는 행: 유나라 기본 = score 단일, 카이사 기본 = mDPG 1차."""
    rows = [{"item": "a", "mdpg": 100.0, "score": 1.0},
            {"item": "b", "mdpg": 90.0, "score": 9.0}]
    assert [r["item"] for r in R._order(rows, R.resolve_rank_by("Yunara"), 0.5)] == ["b", "a"]
    assert [r["item"] for r in R._order(rows, R.resolve_rank_by("KaiSa"), 0.5)] == ["a", "b"]


def test_yunara_default_scores_every_candidate():
    """유나라 기본(score 단일)은 "mDPG 상위 score_top 개만 score" 가지치기를 쓰지 않는다 —
    mDPG 는 낮아도 score 가 높은 후보가 계산조차 안 돼 순위에서 가려지면 안 된다.
    명시 rank_by="mdpg" 는 기존 동작(가지치기 + mDPG 1차)을 그대로 낸다."""
    memo = A.DpsMemo()
    inp = _inp(components=("곡궁",))
    cfg = R.RecoConfig(budget_s=60)
    res = R.recommend_detailed(inp, cfg, memo=memo)
    assert not res.partial
    assert len(res.rows) > max(cfg.score_top, cfg.top_n)       # 가지치기가 있었다면 잘렸을 후보 수
    assert all(r["score"] is not None for r in res.rows)
    scores = [r["score"] for r in res.rows]
    assert scores == sorted(scores, reverse=True)
    explicit = R.recommend_detailed(inp, R.RecoConfig(rank_by="mdpg", budget_s=60), memo=memo)
    assert any(r["score"] is None for r in explicit.rows)
    best = max(r["mdpg"] for r in explicit.rows)
    assert explicit.rows[0]["mdpg"] >= best * (1.0 - 0.5 / 100.0)


def test_other_champion_default_keeps_mdpg_first():
    """유나라 외(카이사) 기본은 그대로 1차 mDPG(0.5% 동률만 score) + mDPG 상위만 score 계산."""
    res = R.recommend_detailed(_inp(champion_key="KaiSa", components=("곡궁",)),
                               R.RecoConfig(budget_s=60), memo=A.DpsMemo())
    assert not res.partial
    assert any(r["score"] is None for r in res.rows)
    best = max(r["mdpg"] for r in res.rows)
    assert res.rows[0]["mdpg"] >= best * (1.0 - 0.5 / 100.0)


def test_buy_now_only_on_path_affordable_superset():
    """지금 살 것 = 목표 x 의 부분상태 중 보유 하위템을 전부 흡수하고 골드로 살 수 있는 것."""
    inp = _inp(components=("곡궁",), gold=900)
    res = R.recommend_detailed(inp, R.RecoConfig(top_n=10), memo=A.DpsMemo())
    assert res.recommendations
    for rec in res.recommendations:
        assert rec.buy_now_cost <= inp.gold
        if not rec.buy_now_names:
            continue
        x = rec.target_key
        if rec.buy_now_names == (x,):
            continue          # 완성 구매
        states = {names for _c, names in partial_states(x)}
        assert rec.buy_now_names in states
        absorbed, _ = R.absorb(inp.components, (x,))
        took, _ = R.absorb(absorbed, rec.buy_now_names, targets_are_roots=False)
        assert len(took) == len(absorbed)        # 보유 곡궁을 버리지 않는다
    # 곡궁이 들어가는 크라켄 이외 목표(구인수 등)는 곡궁 포함 상태만 낸다
    gui = next(r for r in res.recommendations if r.target_key == "guinsoo")
    assert "곡궁" in gui.buy_now_names or gui.buy_now_names == ()


def test_buy_now_cost_uses_owned_components():
    """완성 비용 = 가격 − 보유 하위템 가격(실제 상점 규칙)."""
    inp = _inp(components=("곡궁",), gold=5000, completed=())
    cache = R.LiveCache(inp, "Yunara", R._static_context_fn(inp, BRUISER_T3), None, 2, True,
                        A.DpsMemo())
    d0, g0 = cache.sim(())
    opts = R.buy_now_options(inp, cache, "guinsoo", d0, g0)
    full = next(o for o in opts if o["complete"])
    assert full["pay"] == 3000 - 700


def test_save_when_nothing_affordable():
    """골드가 어떤 경로 위 상태도 못 사면 저축(빈 buy_now)."""
    res = R.recommend_detailed(_inp(gold=100), R.RecoConfig(top_n=3), memo=A.DpsMemo())
    assert res.recommendations
    assert all(r.buy_now_ids == () and r.buy_now_cost == 0 for r in res.recommendations)
    assert all(r.gold_after == 100 for r in res.recommendations)


def test_pen_exclusivity_in_candidates():
    """방관 배타: 도미닉 보유 시 필멸자/경계는 후보가 아니다(보유 하위템 최후의 속삭임도 슬롯 차지)."""
    res = R.recommend_detailed(_inp(completed=("kraken", "ldr"), level=13),
                               R.RecoConfig(top_n=50), memo=A.DpsMemo())
    items = {r["item"] for r in res.rows}
    assert not items & (ARMOR_PEN_EXCLUSIVE - {"ldr"})
    res2 = R.recommend_detailed(_inp(components=("최후의 속삭임",)), R.RecoConfig(top_n=50),
                                memo=A.DpsMemo())
    items2 = {r["item"] for r in res2.rows}
    assert "terminus" not in items2           # 최후의 속삭임을 흡수 못 하는 방관 아이템
    assert "ldr" in items2 or "mortal" in items2


def test_doran_sold_only_when_slots_full():
    """칸이 넘칠 때만 도란 판매, 그 외엔 도란 유지."""
    cfg = R.RecoConfig(top_n=3, quest_boots_slot=False)
    full = _inp(completed=("kraken", "guinsoo", "terminus", "pd"), level=15, gold=4000)
    res = R.recommend_detailed(full, cfg, memo=A.DpsMemo())
    bought = [r for r in res.recommendations if r.buy_now_names]
    assert bought and all("도란 판매" in r.reason for r in bought)
    not_full = _inp(completed=("kraken",), gold=4000)
    res2 = R.recommend_detailed(not_full, cfg, memo=A.DpsMemo())
    assert all("도란 판매" not in r.reason for r in res2.recommendations)


def test_quest_boots_slot_gives_seventh_slot():
    """26.1 원딜 퀘스트 완료면 신발이 칸 밖 — 완성템 6개까지 가능."""
    five = ("kraken", "guinsoo", "terminus", "pd", "ie")
    no_q = R.recommend_detailed(_inp(completed=five, doran_key=None, level=17, gold=4000),
                                R.RecoConfig(quest_boots_slot=False), memo=A.DpsMemo())
    assert no_q.recommendations == []
    q = R.recommend_detailed(_inp(completed=five, doran_key=None, level=17, gold=4000,
                                  quest_boots_slot=True), R.RecoConfig(), memo=A.DpsMemo())
    assert q.recommendations


def test_yuntal_tagged_assumption_and_purchase_time():
    """윤탈 후보는 [가정] 태그; 보유 윤탈 구매 시각이 있으면 경과 시간으로 치확 추정."""
    res = R.recommend_detailed(_inp(completed=(), level=9, gold=3000), R.RecoConfig(top_n=20),
                               memo=A.DpsMemo())
    yun = [r for r in res.recommendations if r.target_key == "yuntal25"]
    for r in yun:
        assert "[가정]" in r.tags
    model = A.champion_model("Yunara")
    inp = _inp(completed=("yuntal25",), purchase_times={"yuntal25": 0.0}, game_time=150.0)
    assert R._owned_yuntal_crit(inp, model, 300.0) == pytest.approx(0.125)


def test_defense_column_separate_from_score():
    """방어 열은 별도 dict — score/mdpg 와 섞이지 않는다. 방어템 후보는 생존시간 순."""
    res = R.recommend_detailed(_inp(), R.RecoConfig(), memo=A.DpsMemo())
    for r in res.recommendations:
        assert "d_survival_s_per_1000g" in r.defense
        assert r.defense["basis"] == "gold_split"
    surv = [d.defense["d_survival_s_per_1000g"] for d in res.defense]
    assert surv == sorted(surv, reverse=True)
    assert all(math.isnan(d.score) for d in res.defense)
    # 위협 콜백: 순수 물리 위협이면 마저 아이템보다 방어 아이템 쪽이 생존 이득
    res_t = R.recommend_detailed(_inp(), R.RecoConfig(),
                                 threat=lambda: {"physical": 800.0, "magic": 0.0},
                                 memo=A.DpsMemo())
    assert all(r.defense["basis"] == "threat" for r in res_t.recommendations)


def test_unsupported_champion_error():
    """모델 밖 챔피언은 예외, 표시용 [미지원] 한 줄 제공."""
    with pytest.raises(A.UnsupportedChampion):
        R.recommend(_inp(champion_key="Caitlyn"))
    rec = R.unsupported_recommendation("Caitlyn")
    assert "[미지원]" in rec.tags


def test_budget_partial():
    """예산 0 이면 score 를 못 채우고 [partial] — mDPG 순위는 그대로 나온다."""
    res = R.recommend_detailed(_inp(), R.RecoConfig(budget_s=0.0), memo=A.DpsMemo())
    assert res.partial
    assert res.recommendations and all("[partial]" in r.tags for r in res.recommendations)
    mdpgs = [r.mdpg_now for r in res.recommendations]
    assert mdpgs == sorted(mdpgs, reverse=True)


def test_stale_enemy_noted_in_reason():
    """적 아이템이 오래 안 바뀐(안개) 타깃은 근거에 표시만 한다."""
    enemies = tuple(dict(e, stale=(e["champion"] == "Jhin")) for e in ENEMIES)
    res = R.recommend_detailed(_inp(enemies=enemies), R.RecoConfig(top_n=1), memo=A.DpsMemo())
    assert "오래된 관측값" in res.recommendations[0].reason


def test_archetype_fallback_when_no_enemies():
    """적 정보가 없으면 저장소 아키타입 타깃 + [가정]."""
    res = R.recommend_detailed(_inp(enemies=()), R.RecoConfig(top_n=1), memo=A.DpsMemo())
    assert res.targets[0].label.startswith("아키타입")
    assert "[가정]" in res.recommendations[0].tags


def test_timing_budget_typical():
    """전형 상태(적 5명 → 대표 3, 콜드 메모) 3초 예산 안 — 측정값을 출력한다."""
    memo = A.DpsMemo()
    res = R.recommend_detailed(_inp(components=("곡궁",)), R.RecoConfig(), memo=memo)
    print(f"\n[timing] Yunara sims={res.sims} seconds={res.seconds:.2f} partial={res.partial}")
    assert not res.partial
    assert res.seconds < 3.0

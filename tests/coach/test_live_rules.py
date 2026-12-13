"""coach.live.rules — 안전한 식 평가기, 엣지 트리거·쿨다운·once_per, 규칙 관리 API, 리플레이 드라이런."""
import json
from pathlib import Path

import pytest
import yaml

from coach.live.rules import (KNOWN_VARIABLES, RuleEngine, RuleError, build_variables, compile_expr,
                              dry_run, evaluate_expr, render_template)
from coach.live.spells import SummonerSpellTracker
from coach.live.state import parse_allgamedata
from coach.live.timers import GameTimers

FIX = Path(__file__).parent / "fixtures" / "live"
REPLAY = FIX / "replay_early_0350.jsonl.gz"


def ev(src, **v):
    """식 하나 평가(변수 이름 검사 없이)."""
    return evaluate_expr(compile_expr(src), v)


# ── 식 평가기 안전성 ──
@pytest.mark.parametrize("src", [
    "__import__('os')", "__import__", "x.__class__", "gold.real", "open('f')", "f(1)", "a[0]",
    "lambda: 1", "[x for x in y]", "x if y else z", "(x := 1)", "{1: 2}", "x is None", "'a' in b",
    "2 ** 1000", "x << 2", "~x", "f'{x}'", "import os", "gold; game_time", "",
])
def test_rejects_unsafe(src):
    """호출·속성·첨자·람다·컴프리헨션·대입·is/in·거듭제곱·비트연산 등 거부."""
    with pytest.raises(RuleError):
        compile_expr(src, KNOWN_VARIABLES)


def test_rejects_unknown_and_private_names():
    """화이트리스트 밖 이름, _ 시작 이름 거부."""
    with pytest.raises(RuleError, match="unknown variable"):
        compile_expr("gold > 1 and banana", KNOWN_VARIABLES)
    with pytest.raises(RuleError):
        compile_expr("_secret > 1")
    with pytest.raises(RuleError):
        compile_expr("x" * 600)


def test_arithmetic_logic_and_chains():
    """산술/비교 체인/논리/상수."""
    assert ev("a + b * 2 > 10", a=1, b=5)
    assert ev("1 < a <= 3", a=3) and not ev("1 < a <= 3", a=4)
    assert ev("not (a > 1) or b == 'x'", a=5, b="x")
    assert ev("a % 3 == 1 and -a < 0", a=4)
    assert ev("flag == true", flag=True) and ev("v == null", v=None) and ev("v != null", v=0)
    assert ev("zone == 'river_bot'", zone="river_bot")


def test_unknown_three_valued_logic_never_raises():
    """None/누락 → 모름 → 최종 거짓. 단 or 의 다른 쪽이 참이면 참. 예외 없음."""
    assert not ev("dragon_spawn_in <= 60")
    assert not ev("dragon_spawn_in <= 60", dragon_spawn_in=None)
    assert ev("dragon_spawn_in <= 60 or gold > 1", gold=5)
    assert not ev("not dragon_spawn_in")
    assert not ev("a / b > 1", a=1, b=0)
    assert not ev("a < 'x'", a=1)
    assert not ev("a * 'x' == 'xx'", a=2)


def test_template_safety_and_mmss():
    """say 템플릿: 단순 필드만, mmss 지원, None → '?'."""
    assert render_template("용 {dragon_spawn_in:mmss} 남음", {"dragon_spawn_in": 75.4}) == "용 1:15 남음"
    assert render_template("{gold} 골드 {x}", {"gold": 1234.6, "x": None}) == "1235 골드 ?"
    eng = RuleEngine(rules=[])
    base = {"id": "t", "when": "gold > 1", "say": ""}
    assert eng.validate_rule({**base, "say": "{gold.__class__}"})
    assert eng.validate_rule({**base, "say": "{gold!r}"})
    assert eng.validate_rule({**base, "say": "{banana}"})
    assert eng.validate_rule({**base, "say": "ok {gold:mmss}"}) == []


# ── 엔진 ──
def mk(**kw):
    """테스트용 단일 규칙 엔진."""
    rule = {"id": "r", "when": "gold >= 1000", "say": "골드 {gold}", "priority": 2, "cooldown": 30}
    rule.update(kw)
    return RuleEngine(rules=[rule])


def run(eng, seq):
    """(game_time, gold) 시퀀스 평가 → 발화 시각 목록."""
    out = []
    for t, g in seq:
        out += [a.created_at for a in eng.evaluate(None, {"game_time": t, "gold": g})]
    return out


def test_edge_trigger():
    """거짓→참 순간에만 발화(참 유지 중엔 조용)."""
    eng = mk(cooldown=0)
    assert run(eng, [(1, 500), (2, 1200), (3, 1300), (4, 900), (5, 1100)]) == [2, 5]


def test_cooldown_suppresses_rising_edge():
    """쿨다운 안의 재상승은 무시."""
    eng = mk(cooldown=30)
    assert run(eng, [(1, 1200), (2, 500), (10, 1200), (20, 500), (40, 1200)]) == [1, 40]


def test_once_per_epoch_and_alert_fields():
    """once_per 변수 값마다 1회; Alert 필드(created_at, key, source, ttl)."""
    eng = RuleEngine(rules=[{"id": "d", "when": "dragon_spawn_in <= 60", "say": "용 {dragon_spawn_in:mmss}",
                             "priority": 1, "cooldown": 0, "once_per": "dragon_epoch", "ttl": 9}])
    out = []
    for t, d, e in [(1, 59, 0), (2, 100, 0), (3, 58, 0), (4, 100, 1), (5, 59, 1), (6, 50, 1)]:
        out += eng.evaluate(None, {"game_time": t, "dragon_spawn_in": d, "dragon_epoch": e})
    assert [a.created_at for a in out] == [1, 5]   # t=3 은 같은 회차라 억제
    a = out[0]
    assert a.key == "rule:d:0" and a.source == "rules" and a.ttl == 9 and a.priority == 1 and a.text == "용 0:59"


def test_time_rewind_resets_runtime():
    """게임 시간이 크게 되감기면(새 게임) 런타임 상태 초기화."""
    eng = mk(cooldown=1000)
    assert run(eng, [(100, 1200), (200, 500), (10, 1200)]) == [100, 10]


def test_disabled_rule_and_load_errors(tmp_path):
    """비활성 규칙은 평가 안 함; 잘못된 규칙은 load_errors 로 빠지고 나머지는 동작."""
    p = tmp_path / "rules.yaml"
    p.write_text(yaml.safe_dump({"rules": [
        {"id": "ok", "when": "gold > 1", "say": "a"},
        {"id": "bad", "when": "__import__('os')", "say": "b"},
        {"id": "off", "enabled": False, "when": "gold > 1", "say": "c"},
        {"id": "ok", "when": "gold > 2", "say": "dup"}]}, allow_unicode=True), encoding="utf-8")
    eng = RuleEngine(p)
    assert [r.id for r in eng.rules] == ["ok", "off"] and len(eng.load_errors) == 2
    assert [a.key for a in eng.evaluate(None, {"game_time": 1, "gold": 5})] == ["rule:ok"]


def test_default_rules_file_valid_and_documented():
    """내장 rules.yaml: 전부 유효, 설명 있음, 필수 기본 규칙 존재."""
    eng = RuleEngine()
    assert eng.load_errors == []
    ids = {r.id for r in eng.rules}
    assert {"dragon_recall", "baron_prep", "cannon_wave_push", "can_complete_item", "level6_spike"} <= ids
    assert all(r.description for r in eng.rules)
    assert eng.get_rule("dragon_recall").say.startswith("용 1분 전입니다.")


def test_build_variables_and_on_state():
    """상태+타이머+주문+extra 변수; 관전이면 내 값 None."""
    st = parse_allgamedata(json.loads((FIX / "allgamedata_mid_1400.json").read_text("utf-8")))
    tr = SummonerSpellTracker()
    v = build_variables(st, GameTimers(), {"can_complete_item": True, "enemy_jungle_seen_ago": 4.0}, tr)
    assert set(KNOWN_VARIABLES) <= set(v)
    assert v["gold"] == 1180.0 and v["level"] == 10 and v["is_dead"] is False
    assert v["my_hp_pct"] == pytest.approx(100 * 1150 / 1520) and v["my_items_count"] == 3
    assert v["enemies_dead"] == 1 and v["lane_opponent_level"] == 10 and v["level_diff"] == 0
    assert v["can_complete_item"] is True and v["enemy_jungle_last_seen_age"] == 4.0
    assert v["my_flash_up"] is True and v["enemy_flash_down_count"] == 0
    for name in ("enemy_jungle_last_seen_zone_ko", "ally_jungle_zone", "my_zone", "enemies_visible_count",
                 "enemies_near_bot", "missing_enemies", "vision_frame_age", "gold_to_next_item",
                 "can_afford_component", "most_dangerous_enemy", "enemy_combo_pct_max", "enemy_danger_count"):
        assert name in v
    eng = RuleEngine(timers=GameTimers(), spells=tr)
    keys = [a.key for a in eng.on_state(st, {"can_complete_item": True})]
    assert "rule:can_complete_item" in keys and "rule:level6_spike:game" in keys
    spec = parse_allgamedata(json.loads((FIX / "allgamedata_spectator_2800.json").read_text("utf-8")))
    vs = build_variables(spec, GameTimers())
    assert vs["gold"] is None and vs["my_hp_pct"] is None and vs["dragon_is_elder"] is True


def test_dragon_recall_fires_once_on_replay():
    """녹화 리플레이(3:50~4:22)에서 dragon_recall 은 4:00(240.25) 한 번만."""
    eng = RuleEngine()
    res = dry_run([r.to_dict() for r in eng.rules], REPLAY)
    assert res["dragon_recall"] == [240.25]
    assert res["level6_spike"] == []                    # 3레벨
    # 대포 직전 웨이브 도착(앵커 30.02: 7번 210.02 스폰 → bot 도착 242.02; 다음 8번 일반, 9번 대포)
    # 8번 도착 272.02 는 리플레이 밖이므로 이 구간에서는 대포 힌트 없음
    assert res["cannon_wave_push"] == []


# ── 관리 API ──
@pytest.fixture
def eng_file(tmp_path):
    """임시 rules.yaml 사본으로 만든 엔진."""
    from coach.config import DEFAULT_RULES_PATH
    p = tmp_path / "rules.yaml"
    p.write_text(DEFAULT_RULES_PATH.read_text("utf-8"), encoding="utf-8")
    return RuleEngine(p, backup_dir=tmp_path / "bk")


def test_list_and_validate(eng_file):
    """list_rules 는 errors 키 포함; LLM 제안은 priority 0 금지."""
    rules = eng_file.list_rules()
    assert rules and all(r["errors"] == [] for r in rules)
    r = {"id": "x", "when": "gold > 3000", "say": "부자", "priority": 0}
    assert eng_file.validate_rule(r) == []
    assert eng_file.validate_rule(r, source="llm")
    assert eng_file.validate_rule({"id": "Bad Id", "when": "gold>1", "say": "s", "zzz": 1})


def test_propose_change_diff_and_dry_run(eng_file):
    """propose_change: 파일 불변, diff 텍스트, 리플레이 드라이런 결과."""
    before = eng_file.path.read_text("utf-8")
    prop = eng_file.propose_change({"op": "patch", "id": "dragon_recall",
                                    "patch": {"when": "dragon_spawn_in <= 50 and dragon_spawn_in > 30"}},
                                   replay=REPLAY)
    assert prop.ok and "-  when: dragon_spawn_in <= 60" in prop.diff and "+  when: dragon_spawn_in <= 50" in prop.diff
    assert prop.dry_run["dragon_recall"] == [250.25]
    assert eng_file.path.read_text("utf-8") == before
    bad = eng_file.propose_change({"op": "add", "rule": {"id": "dragon_recall", "when": "x(", "say": "s"}})
    assert not bad.ok and len(bad.errors) >= 2 and bad.dry_run is None
    assert not eng_file.propose_change({"op": "patch", "id": "nope", "patch": {}}).ok
    assert not eng_file.propose_change({"op": "explode"}).ok


def test_apply_change_backup_and_reload(eng_file, tmp_path):
    """apply_change: 백업 생성, 저장, 재로딩; enable/disable; delete; 잘못된 변경은 RuleError + 파일 불변."""
    n = len(eng_file.rules)
    bk = eng_file.apply_change({"id": "gold_3k", "when": "gold >= 3000", "say": "3천 골드입니다.", "priority": 2})
    assert bk is not None and bk.exists() and bk.parent == tmp_path / "bk"
    assert len(eng_file.rules) == n + 1 and eng_file.get_rule("gold_3k")
    assert RuleEngine(eng_file.path).get_rule("gold_3k") is not None      # 디스크에 저장됨
    eng_file.disable("gold_3k")
    assert eng_file.get_rule("gold_3k").enabled is False
    eng_file.enable("gold_3k")
    assert eng_file.get_rule("gold_3k").enabled is True
    eng_file.apply_change({"op": "delete", "id": "gold_3k"})
    assert eng_file.get_rule("gold_3k") is None
    text = eng_file.path.read_text("utf-8")
    with pytest.raises(RuleError):
        eng_file.apply_change({"op": "patch", "id": "low_hp", "patch": {"when": "open('x')"}})
    assert eng_file.path.read_text("utf-8") == text
    assert text.startswith("# coach 규칙 파일") and len(list((tmp_path / "bk").iterdir())) >= 4


def test_register_extra_variables():
    """vision 등 새 제공자 변수 등록."""
    eng = RuleEngine(rules=[])
    assert eng.validate_rule({"id": "v", "when": "new_var > 1", "say": "s"})
    eng.register_variables(["new_var"])
    assert eng.validate_rule({"id": "v", "when": "new_var > 1", "say": "s"}) == []


def test_cannon_push_hint_when_pre_cannon_wave_arrives():
    """대포 직전 웨이브(8번, bot 도착 272.02)가 막 도착한 순간에만 cannon_wave_push 발화."""
    raw = json.loads((FIX / "allgamedata_early_0330.json").read_text("utf-8"))
    eng = RuleEngine()
    timers = GameTimers()
    fired = []
    for t in (268.0, 270.0, 272.5, 274.0, 276.0, 279.0, 300.0, 303.0):
        raw["gameData"]["gameTime"] = t
        st = parse_allgamedata(raw)
        fired += [(a.key, t) for a in eng.evaluate(st, build_variables(st, timers)) if a.key == "rule:cannon_wave_push"]
    assert fired == [("rule:cannon_wave_push", 272.5)]

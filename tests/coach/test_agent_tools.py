"""coach.agent.tools — strict 스키마 유효성, 디스패치, 주문 멱등·취소, 규칙 제안(절대 쓰지 않음)·승인."""
import json

import pytest

from coach.agent import tools as T
from tests.coach.test_agent_summary import make_state


def _walk(schema, path="root"):
    """모든 object 노드를 순회."""
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield path, schema
        for k, v in schema.items():
            if isinstance(v, (dict, list)):
                yield from _walk(v, f"{path}.{k}")
    elif isinstance(schema, list):
        for i, v in enumerate(schema):
            yield from _walk(v, f"{path}[{i}]")


FORBIDDEN = {"minimum", "maximum", "minLength", "maxLength", "multipleOf", "pattern"}


def test_tool_schemas_strict_compatible():
    names = [t["name"] for t in T.TOOL_SCHEMAS]
    assert names == sorted(names)
    assert set(names) == {"recommend_items", "get_timers", "get_spell_status", "mark_spell_used",
                          "estimate_kill", "list_rules", "propose_rule_change"}
    for t in T.TOOL_SCHEMAS:
        assert t["description"] and t["input_schema"]["type"] == "object"
        for path, obj in _walk(t["input_schema"], t["name"]):
            assert obj.get("additionalProperties") is False, path
            assert sorted(obj.get("required", [])) == sorted(obj["properties"]), path
        blob = json.dumps(t)
        for bad in FORBIDDEN:
            assert f'"{bad}"' not in blob, (t["name"], bad)


def test_api_tools_deterministic_and_strict():
    a, b = T.api_tools(), T.api_tools()
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert all(t["strict"] is True for t in a)
    a[0]["input_schema"]["properties"]["x"] = 1          # 사본이어야 한다
    assert "x" not in T.TOOL_SCHEMAS[0]["input_schema"]["properties"]


def test_dispatch_validation_errors():
    hub = T.CoachHub()
    out, err = T.dispatch(hub, "get_spell_status", {"team": "nobody"})
    assert err and "team" in out
    out, err = T.dispatch(hub, "get_timers", {"x": 1})
    assert err
    out, err = T.dispatch(hub, "nope", {})
    assert err
    out, err = T.dispatch(hub, "recommend_items", {"top_n": 2})
    assert not err and json.loads(out)["status"] == "unavailable"


def _hub_with_spells():
    from coach.live.spells import SummonerSpellTracker
    tr = SummonerSpellTracker(timings={})
    hub = T.CoachHub(spells=tr)
    st = make_state(t=600.0)
    tr.update_state(st)
    hub.set_state(st)
    return hub, tr


def test_mark_spell_idempotent_and_undo():
    hub, tr = _hub_with_spells()
    args = {"target": "적 원딜", "spell": "플래시", "undo": False}
    r1 = json.loads(T.dispatch(hub, "mark_spell_used", args)[0])
    assert r1["status"] == "marked"
    r2 = json.loads(T.dispatch(hub, "mark_spell_used", args)[0])
    assert r2["status"] == "already_marked"
    enemy_adc = hub.state.by_position("enemy", "BOTTOM")
    assert tr.status(enemy_adc.riot_id, "SummonerFlash", 600.0).ready is False
    st = json.loads(T.dispatch(hub, "get_spell_status", {"team": "enemy"})[0])
    assert any(v.get("점멸", "").count(":") for v in st["spells"].values())
    r3 = json.loads(T.dispatch(hub, "mark_spell_used", {"target": "", "spell": "", "undo": True})[0])
    assert r3["status"] == "undone"
    assert tr.status(enemy_adc.riot_id, "SummonerFlash", 600.0).ready is True
    r4 = json.loads(T.dispatch(hub, "mark_spell_used", {"target": "", "spell": "", "undo": True})[0])
    assert r4["status"] == "nothing_to_undo"


def test_mark_spell_rejects_spell_not_owned():
    hub, _ = _hub_with_spells()
    r = json.loads(T.dispatch(hub, "mark_spell_used", {"target": "적 원딜", "spell": "강타", "undo": False})[0])
    assert r["status"] == "error"
    assert r["reason"].endswith("강타가 없음") and "이(가)" not in r["reason"]   # 받침 없는 말엔 "가"


RULES_YAML = """version: 1
rules:
- id: dragon_recall
  enabled: true
  when: "dragon_spawn_in <= 60 and dragon_spawn_in > 45"
  say: "용 1분 전입니다."
  priority: 1
  cooldown: 60
"""


@pytest.fixture
def rule_hub(tmp_path):
    from coach.live.rules import RuleEngine
    p = tmp_path / "rules.yaml"
    p.write_text(RULES_YAML, encoding="utf-8")
    eng = RuleEngine(p, backup_dir=tmp_path / "bk")
    hub = T.CoachHub(rules=eng)
    return hub, p, tmp_path


def test_propose_rule_change_never_writes(rule_hub):
    hub, p, tmp = rule_hub
    before = p.read_bytes()
    args = {"action": "modify", "rule_id": "dragon_recall",
            "rule": {"when": "dragon_spawn_in <= 90 and dragon_spawn_in > 75", "say": "용 1분 30초 전입니다.",
                     "priority": 1, "cooldown": 60, "enabled": True},
            "reason": "더 일찍 알려달라는 요청"}
    out, err = T.dispatch(hub, "propose_rule_change", args)
    r = json.loads(out)
    assert not err and r["status"] == "proposed" and r["proposal_id"] == "r1"
    assert "dragon_spawn_in <= 90" in r["diff"]
    assert p.read_bytes() == before                       # 제안은 파일을 건드리지 않는다
    assert not (tmp / "bk").exists()
    # 사용자 승인 경로에서만 적용
    msg = hub.approve()
    assert "적용 완료" in msg
    assert b"dragon_spawn_in <= 90" in p.read_bytes()
    assert list((tmp / "bk").iterdir())                    # 백업 생성
    assert hub.approve() == "승인할 제안이 없습니다."


def test_propose_rule_change_rejects_priority0_and_invalid(rule_hub):
    hub, p, _ = rule_hub
    before = p.read_bytes()
    body = {"when": "gold >= 1300", "say": "골드 충분", "priority": 0, "cooldown": 30, "enabled": True}
    r = json.loads(T.dispatch(hub, "propose_rule_change",
                              {"action": "add", "rule_id": "gold_back", "rule": body, "reason": "x"})[0])
    assert r["status"] == "invalid"
    body["priority"] = 2
    body["when"] = "__import__('os')"
    r = json.loads(T.dispatch(hub, "propose_rule_change",
                              {"action": "add", "rule_id": "gold_back", "rule": body, "reason": "x"})[0])
    assert r["status"] == "invalid"
    assert hub.proposals.pending() == []
    assert p.read_bytes() == before


def test_propose_with_replay_dry_run(rule_hub):
    from pathlib import Path
    hub, p, _ = rule_hub
    hub.dry_run_replay = str(Path(__file__).parent / "fixtures" / "app" / "mini_replay.jsonl.gz")
    r = json.loads(T.dispatch(hub, "propose_rule_change", {
        "action": "add", "rule_id": "rich", "reason": "x",
        "rule": {"when": "gold >= 1000", "say": "골드 {gold}", "priority": 2, "cooldown": 30, "enabled": True}})[0])
    assert r["status"] == "proposed"
    assert r["dry_run"]["fires_per_rule"]["rich"] >= 1
    assert hub.reject("r1").startswith("제안 r1")

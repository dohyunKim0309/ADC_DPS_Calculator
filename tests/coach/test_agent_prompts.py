"""시스템 프롬프트 고정성(캐시 접두부) 검사."""
import re

from coach.agent import prompts


def test_system_prompt_is_frozen_and_has_no_time_values():
    a = prompts.build_system()
    b = prompts.build_system()
    assert a == b and a[-1]["cache_control"] == {"type": "ephemeral"}
    txt = prompts.SYSTEM_PROMPT
    assert not re.search(r"\d{4}-\d{2}-\d{2}", txt)      # 날짜
    assert not re.search(r"\d{1,2}:\d{2}:\d{2}", txt)    # 시각
    assert "{" not in txt.replace("{id,", "")             # 포맷 자리표시자 없음(규칙 필드 설명 제외)


def test_system_prompt_covers_required_policies():
    txt = prompts.SYSTEM_PROMPT
    for must in ("[가정]", "[근사]", "[Experimental]", "propose_rule_change", "승인", "1~2", "교전"):
        assert must in txt

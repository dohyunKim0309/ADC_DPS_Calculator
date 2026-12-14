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
    for must in ("[가정]", "[근사]", "[Experimental]", "propose_rule_change", "승인", "교전"):
        assert must in txt
    # 답 길이(스펙 §4): 평소 2~3문장, 교전 중(사용자 턴의 음성 힌트가 알림)이면 한 문장. 예전 "1~2" 는 없다.
    assert "평소에는 2~3개의 짧은 문장" in txt and "교전 중이라고 알리면 한 문장" in txt and "1~2" not in txt

"""coach.agent — LLM 코치 에이전트(Claude Messages API + 로컬 도구 루프) [에이전트 E2].

하위 모듈:
  summary      GameState + 타이머·주문·추천·킬각·미니맵 → 압축 JSON 상태 요약(≈600 토큰 이하)
  tools        도구 스키마(strict) + 디스패치 + 규칙 변경 제안 보관소(승인은 사용자만)
  prompts      한국어 시스템 프롬프트(고정 — 시각·세션 값 없음, 캐시 접두부)
  coach_agent  CoachAgent: 이벤트 기반 트리거, 예산·제한, 스트리밍 → 문장 단위 출력, 오류 처리, FakeClient

DESIGN §6 이 정본. ``anthropic`` 는 coach_agent 안에서 지연 import 한다(없어도 나머지 코치는 동작).
"""

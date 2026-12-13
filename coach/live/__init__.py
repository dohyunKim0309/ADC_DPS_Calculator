"""coach.live — Live Client Data API 수집·상태·타이머·소환사 주문·규칙 엔진.

하위 모듈:
  state     GameState/Alert 데이터클래스 + allgamedata 파서 (DESIGN §2)
  client    LiveClient(실게임 폴러) / ReplaySource(녹화 재생) — 같은 인터페이스
  recorder  폴 결과 JSONL(.gz) 녹화·로드
  timers    웨이브/대포/오브젝트 타이머 → 규칙 변수
  spells    소환사 주문 쿨 추적기 + 한국어 짧은 명령 파서
  rules     YAML 규칙 엔진(안전한 식 평가기, 엣지 트리거, 규칙 관리 API) (DESIGN §5)

import 시 네트워크·파일 부작용이 없도록 여기서는 아무것도 import 하지 않는다.
"""

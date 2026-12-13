"""coach.io — 출력(콘솔/TTS + 발화 큐)과 입력(텍스트 명령, 푸시투토크 핫키, 선택적 STT) [에이전트 E2].

하위 모듈:
  speech    발화 큐(SpeechQueue: Alert 우선순위·TTL·중복 억제·교전 중 억제) + 출력 싱크(콘솔/TTS)
  commands  텍스트 명령 라우팅("적 원딜 플" → 주문 추적기, "/ask …"·평문 질문 → 에이전트, "/approve" …)
  input     콘솔 입력 스레드, 푸시투토크 핫키(`keyboard` 설치 시), STT(`faster-whisper` 설치 시)

선택 의존성(pyttsx3 / keyboard / faster-whisper / sounddevice)은 **모두 지연 import** 한다.
없으면 콘솔로 조용히 대체되고 `features()` 가 이유를 돌려준다. import 시 부작용 없음.
"""

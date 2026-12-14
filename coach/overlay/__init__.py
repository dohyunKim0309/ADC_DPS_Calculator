"""게임 위 오버레이(스펙 docs/superpowers/specs/2026-12-14-coach-voice-overlay-design.md §6.2~§6.4).

- ``state``: 허브 → 오버레이 상태 JSON(공유 계약 v1, 순수 함수, 플랫폼 무관).
- 맥 전용 부분(창 호스트·앱 묶음 등)은 같은 패키지의 다른 모듈이 맡고, AppKit 같은 의존성은 그 모듈의
  함수 안에서만 import 한다. 이 ``__init__`` 은 아무것도 import 하지 않는다(다른 플랫폼·테스트에서 안전).
"""

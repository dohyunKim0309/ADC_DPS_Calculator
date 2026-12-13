"""미니맵 캡처·인식 서브시스템 (`coach.vision`) — DESIGN.md §7.

**선택 기능 [Experimental]**: 실제 게임 화면에서의 정확도는 사용자 PC 에서 보정(calibration)
하기 전까지 검증되지 않았다. 모든 소비자는 vision 출력이 ``None`` 이어도 동작해야 한다
(`MinimapTracker.variables()` 는 프레임이 없으면 전 값이 ``None``).

경계(사용자 합의): 화면에 보이는 픽셀만 읽는다. 메모리 읽기·입력 자동화 없음.

모듈 구성
- ``coords``   : 미니맵 픽셀 ↔ 협곡 맵 좌표(0~14870) 변환
- ``config``   : 팀 링 색(HSV)·아이콘 크기 비율 등 조정 가능한 파라미터
- ``assets``   : 미니맵 배경·챔피언 원형 아이콘 다운로드/캐시 + 템플릿 생성
- ``capture``  : 화면 캡처(Windows: dxcam/mss, macOS: Quartz+mss), 게임 창·미니맵 ROI, 보정 루틴
- ``minimap``  : 검출기(링 색 매치드 필터 → 팀별 템플릿 매칭 → 최적 할당)
- ``zones``    : 맵 좌표 → 구역 이름(아군/적 기준, 한국어 라벨)
- ``tracker``  : 시간축 추적, 규칙 변수, Alert 형태 dict
- ``synth``    : 합성 미니맵(테스트·벤치마크)
- ``bench``    : ``python3 -m coach.vision.bench`` 정확도/속도 벤치마크
- ``worker``   : 비동기 생산자 스레드(캡처→검출→추적→큐)

무거운/윈도우 전용 의존성은 전부 지연 import 한다 — 이 패키지는 Linux 에서도 import 된다.
"""

from .coords import MAP_MAX, MAP_MIN, map_to_px, px_to_map  # noqa: F401
from .zones import zone_label, zone_of  # noqa: F401

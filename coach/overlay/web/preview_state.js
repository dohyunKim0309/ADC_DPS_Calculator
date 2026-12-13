// 미리보기(preview.html) 전용 예시 상태 — 공유 계약(스펙 §6.4, 계획 §공유 계약) 모양 그대로.
// 실제 overlay_state() 출력 픽스처는 작업 1 의 tests/coach/fixtures/overlay/state_example.json 이다.
// 이 파일은 브라우저가 file:// 에서 JSON 을 읽지 못해서 둔 사본이며, 모양은 tests/coach/test_overlay_web.py 가 계약과 대조한다.
// 각 대입의 오른쪽은 순수 JSON 이어야 한다(테스트가 json.loads 로 읽는다). 플레이어 id 는 가짜(PlayerN#TEST).
// icon_base 는 DDragon CDN — 경로 구조(champion/·spell/·item/)가 호스트의 로컬 캐시와 같다. 오프라인이면 이름 글자로 그린다.

// 기본 예시: 시각 규칙이 한 장에 다 보이게(준비 · 쿨 ≥60초 · ≤30초 청록 · 통찰 모름 ?).
window.PREVIEW_STATE = {
  "v": 1,
  "mode": "replay",
  "game_time": 872.5,
  "icon_base": "https://ddragon.leagueoflegends.com/cdn/16.24.1/img/",
  "buy": {"target": {"id": 6672, "name": "크라켄 학살자"},
          "now": [{"id": 1043}, {"id": 1042}], "cost": 950, "gold": 1240,
          "affordable": true, "to_complete": 1760, "mdpg": 78.2},
  "timers": [{"key": "cannon", "label": "대포 웨이브", "seconds": 42.0},
             {"key": "dragon", "label": "드래곤 · 화염", "seconds": 95.0},
             {"key": "grubs", "label": "공허 유충", "seconds": null},
             {"key": "baron", "label": "내셔 남작", "seconds": 328.0}],
  "alert": {"text": "대포 웨이브 20초 전", "at": 860.0},
  "enemies": [
    {"id": "Player1#TEST", "champion": "Darius", "name": "다리우스", "position": "탑",
     "spells": [{"key": "SummonerFlash", "phase": "ready", "remaining": 0.0, "total": 0.0},
                {"key": "SummonerTeleport", "phase": "cooldown", "remaining": 174.0, "total": 330.0}]},
    {"id": "Player2#TEST", "champion": "LeeSin", "name": "리 신", "position": "정글",
     "spells": [{"key": "SummonerFlash", "phase": "ready", "remaining": 0.0, "total": 0.0},
                {"key": "SummonerSmite", "phase": "ready", "remaining": 0.0, "total": 0.0}]},
    {"id": "Player3#TEST", "champion": "Ahri", "name": "아리", "position": "미드",
     "spells": [{"key": "SummonerFlash", "phase": "maybe", "remaining": 31.0, "total": 45.8},
                {"key": "SummonerDot", "phase": "cooldown", "remaining": 62.0, "total": 180.0}]},
    {"id": "Player4#TEST", "champion": "Caitlyn", "name": "케이틀린", "position": "원딜",
     "spells": [{"key": "SummonerFlash", "phase": "cooldown", "remaining": 128.0, "total": 254.2},
                {"key": "SummonerHeal", "phase": "ready", "remaining": 0.0, "total": 0.0}]},
    {"id": "Player5#TEST", "champion": "Thresh", "name": "쓰레쉬", "position": "서폿",
     "spells": [{"key": "SummonerFlash", "phase": "cooldown", "remaining": 23.0, "total": 300.0},
                {"key": "SummonerExhaust", "phase": "ready", "remaining": 0.0, "total": 0.0}]}
  ]
};

// 빈칸·이상한 값 예시: 구매의 완성까지·mDPG 없음(null)·골드 부족, 알림 없음, 아이콘 경로 없음(이름 글자),
// 포지션 없음(신속 대전), 모르는 챔피언 키, 주문 변형 키(강타·순간이동), 타이머 출현(0)·모름(null), 유충 대신 전령.
// buy 가 통째로 null 인 경우는 테스트(test_render_sparse_state)가 따로 넣어 본다.
window.PREVIEW_STATE_SPARSE = {
  "v": 1,
  "mode": "live",
  "game_time": 302.0,
  "icon_base": "",
  "buy": {"target": {"id": 3031, "name": "무한의 대검"},
          "now": [{"id": 1038}], "cost": 1300, "gold": 640,
          "affordable": false, "to_complete": null, "mdpg": null},
  "timers": [{"key": "cannon", "label": "대포 웨이브", "seconds": 12.0},
             {"key": "dragon", "label": "드래곤", "seconds": 0.0},
             {"key": "herald", "label": "협곡의 전령", "seconds": null},
             {"key": "baron", "label": "내셔 남작", "seconds": null}],
  "alert": null,
  "enemies": [
    {"id": "Player6#TEST", "champion": "Zzzunknown", "name": "", "position": "",
     "spells": [{"key": "SummonerSmitePlayerGanker", "phase": "ready", "remaining": 0.0, "total": 0.0},
                {"key": "SummonerFlash", "phase": "cooldown", "remaining": 200.0, "total": 300.0}]},
    {"id": "Player7#TEST", "champion": "Garen", "name": "가렌", "position": "",
     "spells": [{"key": "SummonerTeleportUpgrade", "phase": "cooldown", "remaining": 45.0, "total": 330.0},
                {"key": "SummonerFlash", "phase": "maybe", "remaining": 12.0, "total": 45.8}]},
    {"id": "Player8#TEST", "champion": "Lux", "name": "럭스", "position": "",
     "spells": [{"key": "SummonerFlash", "phase": "ready", "remaining": 0.0, "total": 0.0},
                {"key": "SummonerBarrier", "phase": "ready", "remaining": 0.0, "total": 0.0}]},
    {"id": "Player9#TEST", "champion": "Jinx", "name": "징크스", "position": "",
     "spells": [{"key": "SummonerFlash", "phase": "ready", "remaining": 0.0, "total": 0.0},
                {"key": "SummonerCherryHold", "phase": "ready", "remaining": 0.0, "total": 0.0}]},
    {"id": "Player10#TEST", "champion": "Nautilus", "name": "노틸러스", "position": "",
     "spells": [{"key": "SummonerFlash", "phase": "cooldown", "remaining": 8.0, "total": 300.0},
                {"key": "SummonerDot", "phase": "ready", "remaining": 0.0, "total": 0.0}]}
  ]
};

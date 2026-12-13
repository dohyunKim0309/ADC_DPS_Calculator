"""코치 정적 데이터 계층 — DDragon/CDragon 패치 데이터 받기·정규화·조회 [에이전트 C].

구성(docs/coach/DESIGN.md §3):
  · fetch.py    — DDragon/CDragon 원본 다운로드(캐시) + 커밋용 정규화 스냅샷 빌드
  · static.py   — `StaticData` 조회 API(아이템/챔피언/소환사 주문/조합 비용)
  · item_map.py — DDragon item id ↔ adc_sim ITEMS 키 / ITEM_CATALOG 이름 매핑 + 패치 차이 리포트
  · stats.py    — 챔피언 레벨+아이템 총 스탯, 적 → adc_sim 타깃 dict 변환

앱·테스트는 커밋된 스냅샷(`coach/data/snapshot/<version>.json`)만으로 오프라인 동작한다.
`from coach.data import StaticData` 는 지연 import 다(`python -m coach.data.fetch` 실행 시
runpy 이중 import 경고를 피하려고 패키지 import 시점엔 하위 모듈을 읽지 않는다).
"""

_LAZY = {"StaticData", "ItemInfo", "ChampInfo", "SpellInfo", "AbilityInfo"}


def __getattr__(name):
    """`StaticData` 등 static.py 공개 이름을 처음 접근할 때 import 한다."""
    if name in _LAZY:
        from coach.data import static
        return getattr(static, name)
    raise AttributeError(name)

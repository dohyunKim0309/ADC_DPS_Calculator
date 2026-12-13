"""coach.data.static 오프라인 테스트 — 커밋된 16.24.1 스냅샷만 사용(네트워크 금지)."""

import pytest

from coach.data.static import StaticData, normalize_name

VERSION = "16.24.1"


@pytest.fixture(scope="module")
def sd():
    """16.24.1 스냅샷(한국어). allow_fetch=False 로 오프라인 보장."""
    return StaticData.load(VERSION, lang="ko_KR", allow_fetch=False)


def test_version_pinned(sd):
    """로드한 버전이 고정되어 노출된다."""
    assert sd.version == VERSION


def test_latest_pointer_loads():
    """'latest' 포인터로도 오프라인 로드된다."""
    assert StaticData.load("latest", allow_fetch=False).version


def test_normalize_name():
    """공백·구두점·대소문자 무시."""
    assert normalize_name("Kai'Sa") == "kaisa"
    assert normalize_name("B.F. 대검") == normalize_name("bf 대검")


# ── 아이템 조회 ──
def test_item_lookup_and_stats(sd):
    """무한의 대검: 가격·조합·정규화 스탯(설명문 파싱 — 치명타 피해 포함)."""
    ie = sd.item(3031)
    assert ie.name == "무한의 대검" and ie.name_en == "Infinity Edge"
    assert (ie.gold_total, ie.gold_base) == (3500, 725)
    assert ie.from_ids == (1038, 1037, 1018)
    assert ie.stats["ad"] == 75 and ie.stats["crit"] == 0.25
    assert ie.stats["add_crit_damage"] == pytest.approx(0.30)
    assert ie.maps_ok_sr and ie.is_sr_purchasable


def test_stats_ddragon_field_lacks(sd):
    """DDragon stats 필드에 없는 관통·물관·가속도 설명문에서 나온다."""
    assert sd.item(3036).stats["armor_pen_percent"] == pytest.approx(0.35)  # 도미닉
    assert sd.item(3142).stats["lethality"] == 18                          # 요우무
    assert sd.item(3135).stats["magic_pen_percent"] == pytest.approx(0.40)  # 공허
    assert sd.item(3020).stats["magic_pen_flat"] == 12                      # 마법사의 신발


@pytest.mark.parametrize("name,iid", [
    ("무한의 대검", 3031), ("무한의대검", 3031), ("Infinity Edge", 3031), ("infinity edge", 3031),
    ("크라켄 학살자", 6672), ("Kraken Slayer", 6672), ("Lord Dominiks Regards", 3036),
    ("롱소드", 1036), ("B.F. 대검", 1038), ("bf대검", 1038),
])
def test_item_by_name(sd, name, iid):
    """한·영, 공백·구두점 무시 이름 조회."""
    assert sd.item_by_name(name).id == iid


def test_item_by_name_fuzzy_and_miss(sd):
    """근접 오타 허용, 엉뚱한 이름은 None."""
    assert sd.item_by_name("Infinty Edge").id == 3031
    assert sd.item_by_name("존재하지않는아이템xyz") is None


def test_duplicate_names_resolve_to_sr_item(sd):
    """모드 변형(323004 등)과 이름이 겹치면 4자리 SR 원본을 고른다."""
    assert sd.item_by_name("마나무네").id == 3004
    assert all(it.id < 100000 for it in sd.items_sr())


def test_items_sr(sd):
    """SR 구매 목록: 구매 불가 변신템(무라마나)·챔피언 전용 제외, 핵심 원딜템 포함."""
    ids = {it.id for it in sd.items_sr()}
    assert {3031, 6672, 3124, 3085, 3302, 3036, 3153, 3046, 1036, 1055} <= ids
    assert 3042 not in ids           # 무라마나(변신)
    assert 3599 not in ids           # 칼리스타 창(챔피언 전용)
    assert sd.item(3042).name == "무라마나"   # 조회는 된다


# ── 조합 비용 ──
def test_recipe_cost_nothing_owned(sd):
    """아무것도 없으면 완성 가격."""
    assert sd.recipe_cost(3031, []) == 3500


def test_recipe_cost_one_component(sd):
    """곡괭이(875) 보유 → 무한의 대검 3500−875."""
    gold, used = sd.recipe_purchase(3031, [1037])
    assert gold == 2625 and used == (1037,)


def test_recipe_cost_all_components(sd):
    """직계 재료 전부 보유 → 조합비만."""
    assert sd.recipe_purchase(3031, [1038, 1037, 1018, 1036]) == (725, (1038, 1037, 1018))


def test_recipe_cost_multiset_deep(sd):
    """도미닉(3300) = 최후의 속삭임(롱소드×2 + 750) + 절정의 화살(롱소드 + 망토 + 350) + 550.
    롱소드 2개 보유 → 둘 다 소비(깊은 단계), 3개면 절정의 화살 쪽 롱소드까지 소비."""
    assert sd.recipe_purchase(3036, [1036]) == (2950, (1036,))
    assert sd.recipe_purchase(3036, [1036, 1036]) == (2600, (1036, 1036))
    assert sd.recipe_purchase(3036, [1036, 1036, 1036]) == (2250, (1036, 1036, 1036))


def test_recipe_cost_intermediate_consumed_whole(sd):
    """중간 재료(최후의 속삭임) 보유 시 통째로 소비 — 그 아래 롱소드를 또 찾지 않는다."""
    gold, used = sd.recipe_purchase(3036, [3035, 1036])
    assert gold == 3300 - 1450 - 350
    assert sorted(used) == [1036, 3035]


def test_recipe_cost_unrelated_and_self_ignored(sd):
    """조합과 무관한 보유품·같은 완성템은 할인하지 않는다."""
    assert sd.recipe_cost(3031, [1055, 3031]) == 3500


def test_recipe_tree_and_closure(sd):
    """트리 구조와 재귀 하위템 집합."""
    tree = sd.recipe_tree(3036)
    assert [c["id"] for c in tree["children"]] == [3035, 6670]
    assert sd.components_closure(3036) == frozenset({3035, 6670, 1036, 1018})


# ── 챔피언 ──
@pytest.mark.parametrize("query", ["Kaisa", "kaisa", "Kai'Sa", "카이사", 145, "145"])
def test_champion_lookup(sd, query):
    """키·숫자 id·한/영 표시명 모두."""
    assert sd.champion(query).key == "Kaisa"


@pytest.mark.parametrize("name,key", [
    ("Nunu & Willump", "Nunu"), ("누누와 윌럼프", "Nunu"), ("Wukong", "MonkeyKing"),
    ("오공", "MonkeyKing"), ("Yunara", "Yunara"), ("유나라", "Yunara"),
])
def test_champion_by_display_name(sd, name, key):
    """Live Client championName(클라이언트 언어 표시명)."""
    assert sd.champion_by_display_name(name).key == key


def test_champion_base_stats_cdragon(sd):
    """DDragon 16.24.1 은 공격력 성장이 전부 0(데이터 버그) → CDragon bin 값으로 채워졌는지."""
    ashe = sd.champion("Ashe")
    assert (ashe.ad, ashe.ad_growth, ashe.as_base, ashe.as_ratio) == (59, 3.0, 0.658, 0.658)
    assert ashe.as_ratio_source == "cdragon"
    assert sd.champion("Vayne").as_ratio == pytest.approx(0.67)   # 기본 공속과 다른 계수
    assert len(sd.champion("Kaisa").spells) == 4


# ── 소환사 주문 ──
@pytest.mark.parametrize("query", [
    "SummonerFlash", "점멸", "Flash", "flash", 4,
    "GeneratedTip_SummonerSpell_SummonerFlash_DisplayName",
])
def test_summoner_lookup(sd, query):
    """안정 키·숫자 id·한/영 표시명·rawDisplayName."""
    s = sd.summoner(query)
    assert s.key == "SummonerFlash" and s.cooldown == 300


def test_summoner_prefers_classic_and_folds_smite(sd):
    """같은 이름의 모드 변형(_Jade)보다 협곡 주문, 강화 강타 키는 기본 강타로."""
    assert sd.summoner("방어막").key == "SummonerBarrier"
    assert sd.summoner("SummonerSmiteAvatarOffensive").key == "SummonerSmite"
    keys = {s.key for s in sd.summoners()}
    assert {"SummonerFlash", "SummonerHeal", "SummonerTeleport"} <= keys
    assert not any("_Jade" in k for k in keys)


def test_lang_en(sd):
    """lang=en_US 면 name 이 영문."""
    en = StaticData.load(VERSION, lang="en_US", allow_fetch=False)
    assert en.item(3031).name == "Infinity Edge"
    assert en.champion("카이사").name == "Kai'Sa"
    assert en.summoner("점멸").name == "Flash"

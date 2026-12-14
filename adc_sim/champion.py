# import matplotlib.pyplot as plt

# 레벨 성장 곡선의 단일 출처. 이 모듈은 의존성 없는 리프라 순환 참조가 없다.
# 성장 수식(0.7025 / 0.0175)을 바꿀 일이 있으면 adc_sim/growth.py 한 곳만 고칠 것.
from adc_sim.growth import growth_at_level, stat_at_level


# 1. 적 챔피언 (타겟) 클래스
# 평타 캔슬 상수: 스킬 활성 직후 평타 딜레이를 캔슬해 다음 평타 간격(1/AS)을
# 이 값으로 상한 클리핑(초). 애쉬(Q)·베인(벽 Q)이 쓴다. 유나라는 쓰지 않는다 —
# 스킬이 전부 평타캔슬 불가라 시전 시간만 가산한다 [H-YUNARA-CAST-1].
ANIM_CANCEL_CLIP = 0.33

# 루난의 허리케인 '바람의 분노' 볼트 AD 계수 (숫자의 단일 출처).
# **0.60** — 패치 26.20(2026-10-06, 공식 패치노트) 너프 0.65 → 0.60. CDragon 16.24 `Items/3085` 의
#    `BoltDamage` = 0.6 × AD 로 확인(2026-12-14, 사용자 확정). 이력: 2026-08-11 버프 0.55 → 0.65.
# ⚠️ `namu_wiki/item_legendary` §3.9 덤프의 "공격력 55%"는 **08-11 버프 이전 스냅샷**이다
#    (같은 문서의 이동 속도가 4% = 버프 전 값). 그 덤프를 근거로 이 상수를 0.55 로 내리지
#    말 것 — 2026-09-16 에 한 번 그렇게 내렸다가 되돌렸다. 값을 바꿀 때는 CDragon bin 을 볼 것.
RUNAAN_BOLT_AD_RATIO = 0.60

# 유나라 Q(초월) 확산이 **루난 볼트에도 터져** 서브 타겟 → 메인 타겟으로 되돌아오는 비율
# 사용자 확정 2026-09-16 (기본·온힛 둘 다 0.30).
#   · 서브 타겟이 실제로 받는 피해(기본 60%(RUNAAN_BOLT_AD_RATIO) + 온힛 100%)는 **이 모델의 집계 대상이 아니다** —
#     이 시뮬은 어디까지나 메인 타겟에 꽂히는 DPS 만 잰다.
#   · 되돌아오는 분량만 메인 타겟 피해에 가산한다:
#       기본딜  = 볼트 60% × 확산 30%  = 서브당 +18% (치명타·유나라 패시브 적용)
#       온힛   = 볼트 100% × 확산 30% = 서브당 +30%
#   · 서브 타겟 수(최대 2)에 선형 비례한다고 가정한다.
# ⚠️ 이 두 계수는 "적 몇 명부터 루난이냐"의 경계선을 직접 움직인다 — 3코어 루난−도미닉 차가
#    온힛 계수 0.3 일 때 적2 −0.4%, 0.5 로 올리면 +1.7% 로 부호가 뒤집힌다. 건드리기 전에
#    사용자 확인부터 받을 것(2026-09-16 에 0.5 로 올렸다가 되돌렸다).
YUNARA_Q_SPLASH_BASE_RETURN = 0.30
YUNARA_Q_SPLASH_ONHIT_RETURN = 0.30


class Target:
    def __init__(self, hp, armor, magic_resist, bonus_hp=0):
        self.max_hp = hp
        self.bonus_hp = bonus_hp
        self.current_hp = hp
        self.armor = armor
        self.magic_resist = magic_resist

    def reset(self):
        self.current_hp = self.max_hp

    # ── 유효 체력 (사용자 정의 2026-08-11) ─────────────────────────────
    # 공식은 engine.effective_hp 가 정본이며, 여기서는 코어 모듈 간 import 금지 규칙
    # (CLAUDE.md 아키텍처) 때문에 같은 한 줄 식을 그대로 둔다. 수정 시 둘 다 갱신할 것.
    #   유효체력 = 체력 × (100 + 저항)/100  ← 실피해 = raw × 100/(100+저항) 의 역함수
    def effective_hp(self, damage_type="physical", current=False):
        """고정 피해 기준 유효 체력.

        damage_type: "physical"(방어력) | "magic"(마법저항) | "true"(저항 무시).
        current=True 면 현재 체력 기준, False(기본)면 최대 체력 기준.
        관통은 공격자 스탯이라 여기 반영되지 않는다 — engine.effective_hp_after_penetration 사용.
        """
        hp = self.current_hp if current else self.max_hp
        if damage_type == "magic":
            resist = self.magic_resist
        elif damage_type == "true":
            resist = 0.0
        else:
            resist = self.armor
        return hp * (100.0 + resist) / 100.0

    def effective_hp_all(self, current=False):
        """물리/마법/고정 세 축의 유효 체력을 한 번에 반환한다."""
        return {
            "physical": self.effective_hp("physical", current),
            "magic": self.effective_hp("magic", current),
            "true": self.effective_hp("true", current),
        }


# 2. 챔피언 부모 클래스 (Base Class)
class Champion:
    def __init__(self, name, base_ad, base_as, as_ratio, as_growth, base_range, level=1, ad_growth=0):
        self.name = name
        self.level = level

        # 기본 능력치
        self.range = base_range
        self.base_ad = base_ad
        self.base_as = base_as
        self.as_ratio = as_ratio         # 공격 속도 계수
        self.as_growth = as_growth       # 레벨당 공속 증가량 (%)
        self.ad_growth = ad_growth       # 레벨당 공격력 증가량

        self.crit_chance = 0             # 치명타 확률

        # 방어 기본 스탯 — 유효 체력(EHP) 계산용. 서브클래스가 챔피언별 값으로 덮어쓴다.
        # 출처: DDragon 16.16.1 (hp/hpperlevel/armor/armorperlevel/spellblock/spellblockperlevel).
        # 딜 계산에는 전혀 관여하지 않는다(EHP 전용).
        self.base_hp = 0
        self.hp_growth = 0
        self.base_armor = 0
        self.armor_growth = 0
        self.base_mr = 0
        self.mr_growth = 0
        self.bonus_hp = 0                # 아이템/효과로 얻은 추가 체력
        self.bonus_armor = 0             # 아이템/효과(경계 빛 스택 등) 방어력
        self.bonus_mr = 0                # 아이템/효과 마법저항

        # 인벤토리 및 상태
        self.inventory = []  # Item 객체들이 저장될 리스트
        self.hit_count = 0  # 평타 횟수 (구인수, 크라켄 등 카운팅용)
        self.rune = None    # 메인 룬
        self.sub_rune = None # 보조 룬

        # 동적 스탯 (아이템으로 인해 변함)
        self.bonus_ad = 0
        self.bonus_ap = 0
        self.bonus_mana = 0
        self.bonus_as_percent = 0
        self.crit_chance = 0.0
        self.crit_damage_modifier = 2.00  # 기본 치명타 피해 200%
        self.armor_pen_percent = 0.0  # 방관 %
        self.magic_pen_percent = 0.0  # 마관 %
        self.lethality = 0  # 물리 관통력 (고정)
        self.magic_pen_flat = 0 # 마법 관통력 (고정)
        self.ability_haste = 0.0 # 스킬 가속
        self._combat_time = 0.0
        self.unseen_since = None  # 비노출 시작 시각. 기본 챔피언은 비노출 상태를 만들지 않는다.
        self.attack_timer_override_pending = None  # 스킬이 다음 평타 타이머를 직접 지정할 때 사용.
        self._last_damage_amp = 1.0  # [H-VAYNE-W] 직전 평타의 일반 대미지증폭(mod_factor). 은화살 true 증폭용 stash.

        # 마나 자원 (Phase 0). total_mana = 풀; current_mana = 전투 중 현재값.
        self.current_mana = 0.0
        self.base_mp5 = 0.0      # 5초당 기본 마나재생 (챔프별 데이터, Task 6)
        self.mp5_growth = 0.0    # 레벨당 MP5 성장

        # 시뮬레이션 설정
        self.target_count = 1 # 적 수 (루난 효율 계산용)

    # 아이템 장착 함수
    def add_item(self, item):
        self.inventory.append(item)

        # 1. 스탯 단순 합산
        self.bonus_ad += item.stats.get('ad', 0)
        self.bonus_ap += item.stats.get('ap', 0)
        self.bonus_mana += item.stats.get('mana', 0)
        self.bonus_as_percent += item.stats.get('as', 0)
        self.crit_chance = min(1.0, self.crit_chance + item.stats.get('crit', 0))  # 치명타 100% 캡(초과분 무효)
        self.armor_pen_percent = 1 - (1 - self.armor_pen_percent) * (
                    1 - item.stats.get('armor_pen_percent', 0))  # 방관은 곱연산 적용이 정확하나 여기선 단순화 가능
        self.lethality += item.stats.get('lethality', 0)
        self.crit_damage_modifier += item.stats.get('add_crit_damage', 0)
        self.magic_pen_flat += item.stats.get('magic_pen_flat', 0)
        self.magic_pen_percent = 1 - (1 - self.magic_pen_percent) * (
                    1 - item.stats.get('magic_pen_percent', 0))  # %마법관통(공허 등): 곱연산 합성
        self.ability_haste += item.stats.get('cdr', 0)
        # 방어 스탯 — 유효 체력(EHP) 계산용. 딜 계산엔 관여하지 않는다.
        self.bonus_hp += item.stats.get('hp', 0)
        self.bonus_armor += item.stats.get('armor', 0)
        self.bonus_mr += item.stats.get('mr', 0)

    # ── 방어 스탯 / 유효 체력 (사용자 정의 2026-08-11) ──────────────────
    # 성장 곡선은 실 LoL 공식 g×(n-1)×(0.7025+0.0175(n-1)) 을 쓴다.
    # 계산은 adc_sim.growth 단일 출처 — 2026-08-11 선형 근사에서 전환.
    @property
    def total_hp(self):
        """현재 레벨 기본 체력 + 아이템 체력."""
        return stat_at_level(self.base_hp, self.hp_growth, self.level) + self.bonus_hp

    @property
    def total_armor(self):
        """현재 레벨 기본 방어력 + 아이템/효과 방어력."""
        return stat_at_level(self.base_armor, self.armor_growth, self.level) + self.bonus_armor

    @property
    def total_mr(self):
        """현재 레벨 기본 마법저항 + 아이템/효과 마법저항."""
        return stat_at_level(self.base_mr, self.mr_growth, self.level) + self.bonus_mr

    def passive_bonus_hp(self, damage_type="physical"):
        """방어 패시브(수호천사 부활·철갑궁 방어막 등)를 체력 상당분으로 환산한 합.

        속성별로 값이 다를 수 있다 — 멜모셔스 생명선은 마법 피해만 흡수한다.
        """
        return sum(item.get_bonus_ehp(self, damage_type) for item in self.inventory)

    def effective_hp(self, damage_type="physical", include_passives=True):
        """자기 자신의 유효 체력 — 이만큼의 해당 속성 원시 피해를 받아야 죽는다.

        유효체력 = (체력 + 방어패시브 환산) × (100 + 저항)/100.
        damage_type: "physical"(방어력) | "magic"(마법저항) | "true"(저항 무시).
        include_passives=False 면 순수 스탯 기준(부활·방어막 제외)만 계산한다.
        """
        if damage_type == "magic":
            resist = self.total_mr
        elif damage_type == "true":
            resist = 0.0
        else:
            resist = self.total_armor
        hp = self.total_hp + (self.passive_bonus_hp(damage_type) if include_passives else 0.0)
        return hp * (100.0 + resist) / 100.0

    def effective_hp_all(self, include_passives=True):
        """물리/마법/고정 유효 체력과 그 근거 스탯을 함께 반환한다."""
        return {
            "hp": self.total_hp,
            "armor": self.total_armor,
            "mr": self.total_mr,
            "passive_hp": self.passive_bonus_hp("physical"),
            "passive_hp_magic": self.passive_bonus_hp("magic"),
            "physical": self.effective_hp("physical", include_passives),
            "magic": self.effective_hp("magic", include_passives),
            "true": self.effective_hp("true", include_passives),
        }

    # 룬 장착 함수
    def set_rune(self, rune):
        self.rune = rune
        
    def set_sub_rune(self, rune):
        self.sub_rune = rune
        
    def set_target_count(self, count):
        self.target_count = count
        
    def cast_spell(self, time):
        """스킬 사용 시 호출 (주문검 활성화 등)"""
        for item in self.inventory:
            if hasattr(item, 'on_spell_cast'):
                item.on_spell_cast(self, time)

    def on_basic_attack(self, time):
        """기본 공격 1회 완료 시 엔진이 호출(평타당 1회). 기본은 no-op.
        서브클래스가 평타-트리거 효과(예: 나보리 스킬 쿨감)를 여기서 처리."""
        pass
                
    def cast_ultimate(self, time):
        """궁극기 사용 시 호출 (아이템 효과 활성화 등)"""
        for item in self.inventory:
            if hasattr(item, 'on_ult_cast'):
                item.on_ult_cast(self, time)

    @property
    def base_attack_ad(self):
        # 현재 레벨 기준 "기본 공격력" (아이템 AD 제외)
        growth_ad = growth_at_level(self.ad_growth, self.level)
        return self.base_ad + growth_ad

    @property
    def total_ad(self):
        dynamic_bonus_ad = 0.0
        for item in self.inventory:
            if hasattr(item, "get_bonus_ad"):
                dynamic_bonus_ad += item.get_bonus_ad(self)
        rune_bonus_ad = 0.0
        if self.rune and hasattr(self.rune, "get_bonus_ad"):
            rune_bonus_ad += self.rune.get_bonus_ad(self)
        if self.sub_rune and hasattr(self.sub_rune, "get_bonus_ad"):
            rune_bonus_ad += self.sub_rune.get_bonus_ad(self)
        return self.base_attack_ad + self.bonus_ad + dynamic_bonus_ad + rune_bonus_ad

    @property
    def total_ap(self):
        # 라바돈의 죽음모자 확인
        has_rabadon = any(item.name == "Rabadon's Deathcap" for item in self.inventory)
        multiplier = 1.30 if has_rabadon else 1.0
        return self.bonus_ap * multiplier

    @property
    def total_mana(self):
        base_mana = getattr(self, "base_mana", 0.0)
        mana_growth = getattr(self, "mana_growth", 0.0)
        growth_mana = growth_at_level(mana_growth, self.level)

        dynamic_bonus_mana = 0.0
        for item in self.inventory:
            if hasattr(item, "get_bonus_mana"):
                dynamic_bonus_mana += item.get_bonus_mana(self)
        return base_mana + growth_mana + self.bonus_mana + dynamic_bonus_mana

    @property
    def mana_regen_per_sec(self):
        """초당 마나 재생 = (기본 MP5 + 성장 + 아이템 MP5)/5. [H-MANA-1] 복합 패시브 무시."""
        base = stat_at_level(self.base_mp5, self.mp5_growth, self.level)
        item_mp5 = 0.0
        for item in self.inventory:
            item_mp5 += getattr(item, "stats", {}).get("mana_regen", 0.0)
        return (base + item_mp5) / 5.0

    def can_afford(self, cost):
        """[H-MANA-2] 하드 바운드: 현재 마나로 cost를 감당 가능한가."""
        return self.current_mana + 1e-9 >= cost

    def spend_mana(self, cost):
        """마나 차감(0 미만 클램프)."""
        self.current_mana = max(0.0, self.current_mana - cost)

    def regen_mana(self, dt):
        """dt초 동안 마나 재생(total_mana 상한 클램프)."""
        if dt > 0:
            self.current_mana = min(self.total_mana, self.current_mana + self.mana_regen_per_sec * dt)

    def _afford_in(self, cost):
        """cost를 감당할 때까지 남은 시간(초). 0=즉시, inf=재생 0이라 영영 불가. [0-dt 스핀 방지용]"""
        if self.can_afford(cost):
            return 0.0
        rps = self.mana_regen_per_sec
        if rps <= 0:
            return float("inf")
        return (cost - self.current_mana) / rps

    def get_total_bonus_as_percent(self):
        """총 추가 공격 속도(%) 반환 (아이템 + 성장 + 룬)"""
        level_bonus = growth_at_level(self.as_growth, self.level) / 100
        rune_bonus = self.rune.get_bonus_as() if self.rune else 0.0
        return level_bonus + self.bonus_as_percent + rune_bonus

    @property
    def current_attack_speed(self):
        # 추가 공격속도 = (레벨업 보너스) + (아이템 보너스) + (룬 보너스)
        total_bonus = self.get_total_bonus_as_percent()

        # 공식: 기본공속 + (공속계수 * 추가공속)
        final_as = self.base_as + (self.as_ratio * total_bonus)
        
        # 공격 속도 상한 3.0 적용
        final_as = min(final_as, 3.0)

        return round(final_as, 3)  # 소수점 3자리 반올림

    def get_attack_interval(self):
        # 초당 공격 횟수의 역수 = 공격 간격 (초)
        # 공속이 0이면 무한대 방지
        current_as = self.current_attack_speed
        if current_as <= 0: return 9999
        return 1.0 / current_as

    def get_attack_delay_extension(self, skill_name):
        """Return cast time added to the pending basic-attack delay for a skill."""
        return 0.0

    @property
    def cooldown_multiplier(self):
        # 스킬가속(AH): 최종 쿨타임 = 기본쿨 * (100 / (100 + AH))
        return 100.0 / (100.0 + max(0.0, self.ability_haste))

    @property
    def total_ability_haste(self):
        return self.ability_haste

    def apply_haste_to_cooldown(self, base_cooldown):
        return base_cooldown * (100.0 / (100.0 + max(0.0, self.total_ability_haste)))

    def get_champion_onhit(self, target):
        """챔피언 고유 스킬에 의한 온힛 대미지 (구인수 적용 대상)"""
        return 0, 0
    
    def on_shadowflame_crit(self, target):
        """그림자불꽃 발동 시 추가 효과 (챔피언별 오버라이딩)"""
        return 0, 0
        
    # 엔진 주도 이벤트 인터페이스 (기본: 스킬 이벤트 없음)
    def init_combat_state(self, skill_plan=None):
        self._combat_time = 0.0
        self.unseen_since = None
        self.attack_timer_override_pending = None
        self.current_mana = self.total_mana   # 전투 시작 시 풀충전
        # 시전 시간 → 평타 지연. 기본 0 → 시전 시간 미모델 챔피언은 동작 불변.
        #  · cast_lockout_until: 캔슬 가능(흡수형) — 이 시각까지 평타 불가.
        #  · cast_delay_pending: 캔슬 불가(가산형) — 다음 평타 간격에 가산.
        self.cast_lockout_until = 0.0
        self.cast_delay_pending = 0.0

    def advance_combat_time(self, delta_time, current_time, target):
        self._combat_time = current_time
        self.regen_mana(delta_time)           # [H-MANA-1] 중앙집중 재생; 서브클래스는 super() 호출로 상속

    def get_time_to_next_skill_event(self, current_time):
        return float("inf")

    def get_time_to_next_state_event(self, current_time):
        return float("inf")

    def pop_due_skill_events(self, current_time, target):
        # event tuple: (skill_name, raw_phys, raw_magic, is_skill_hit)
        return []

    def get_on_skill_hit_damage(self, target, time=0.0):
        phys = 0.0
        magic = 0.0
        true = 0.0
        for item in self.inventory:
            if hasattr(item, "on_skill_hit"):
                p, m, t = item.on_skill_hit(target, self, time)
                phys += p
                magic += m
                true += t
        return phys, magic, true

    # [핵심] 챔피언별로 오버라이딩 할 메서드
    # 반환값: (물리_기본, 마법_기본, 물리_온힛, 마법_온힛, 물리_고정_기본, 물리_고정_온힛)
    def get_one_hit_damage(self, target, time=0):
        """Return one attack's damage split and retain BotRK provenance for sustain metrics."""
        self._combat_time = time
        # ---------------------------------------------------------
        # 0. 룬 효과 발동 (공격 시)
        # ---------------------------------------------------------
        if self.rune:
            self.rune.on_attack(self)
        if self.sub_rune:
            self.sub_rune.on_attack(self)

        # ---------------------------------------------------------
        # 1. 기본 물리 피해 계산
        # ---------------------------------------------------------
        phys_base = self.total_ad * self.crit_damage_modifier * self.crit_chance + self.total_ad * (
                    1 - self.crit_chance)
        magic_base = 0
        phys_true_base = 0 # 평타 고정 피해
        phys_true_onhit = 0 # 온힛 고정 피해

        # ---------------------------------------------------------
        # 2. 아이템 및 챔피언 온힛 대미지 처리 (구인수 적용)
        # ---------------------------------------------------------

        # 2.0 내부 함수: 현재 인벤토리의 모든 온힛 효과를 한 번 실행하고 합산
        def get_all_onhit():
            p_sum = 0
            m_sum = 0
            botrk_p_sum = 0
            botrk_m_sum = 0
            botrk_true_sum = 0
            pt_base_sum = 0 # 평타 고정 피해 합산
            pt_onhit_sum = 0 # 온힛 고정 피해 합산
            
            # 아이템 온힛
            for item in self.inventory:
                p, m, pt_b, pt_o = item.on_hit(target, self) # 4개 반환
                p_sum += p
                m_sum += m
                if item.name == "Blade of the Ruined King":
                    botrk_p_sum += p
                    botrk_m_sum += m
                    botrk_true_sum += pt_b + pt_o
                pt_base_sum += pt_b
                pt_onhit_sum += pt_o
            
            # 룬 온힛 (메인 룬)
            if self.rune:
                rp, rm = self.rune.get_on_hit_damage(target, self)
                p_sum += rp
                m_sum += rm
                
            # 챔피언 스킬 온힛 (추가됨)
            cp, cm = self.get_champion_onhit(target)
            p_sum += cp
            m_sum += cm

            return (
                p_sum, m_sum, pt_base_sum, pt_onhit_sum,
                botrk_p_sum, botrk_m_sum, botrk_true_sum,
            )

        # 2.1 실행 횟수(proc_count) 결정
        # 아이템이 온힛 처리 횟수를 확장할 수 있도록 훅 제공 (예: 구인수 = max 2회)
        proc_count = 1
        for item in self.inventory:
            if hasattr(item, "get_onhit_proc_count"):
                proc_count = max(proc_count, item.get_onhit_proc_count(self))

        # 2.1b 추가 온힛 적용(가산) — 주문검류 '온힛 1회 추가'는 proc_count(max)에 합산돼야
        # 구인수(2회)와 겹쳐도 시너지가 유지된다(예: 황혼과 새벽 강화평타 = 구인수2 + 주문검1 = 3회).
        # armed 상태에서 읽고(아래 루프의 on_hit 이 버스트를 1회 소비), 미보유 빌드는 0이라 기존 동작 불변. [H-DAWN-1]
        extra_applications = 0
        for item in self.inventory:
            if hasattr(item, "get_extra_onhit_applications"):
                extra_applications += item.get_extra_onhit_applications(self)
        total_applications = proc_count + extra_applications
        self._last_onhit_applications = total_applications  # [H-VAYNE-W-GUI] 값 저장만(반환 불변). Vayne 은화살이 읽어 구인수 팬텀히트로 스택 가속.

        # 2.2 결정된 횟수만큼 온힛 루프 실행
        total_phys_onhit = 0
        total_magic_onhit = 0
        total_true_base = 0
        total_true_onhit = 0
        total_botrk_phys = 0
        total_botrk_magic = 0
        total_botrk_true = 0

        for _ in range(total_applications):
            p, m, pt_b, pt_o, botrk_p, botrk_m, botrk_true = get_all_onhit()
            total_phys_onhit += p
            total_magic_onhit += m
            total_true_base += pt_b
            total_true_onhit += pt_o
            total_botrk_phys += botrk_p
            total_botrk_magic += botrk_m
            total_botrk_true += botrk_true

        # ---------------------------------------------------------
        # 3. 대미지 증폭(Multiplier) 적용 (거인 학살자, 룬 등)
        # ---------------------------------------------------------
        # 실 LoL 규칙: 서로 다른 대미지증폭 소스는 곱연산으로 스택 = ∏(1+mod_i).
        # 예: PtA 8% × CutDown 8% × LDR 15% → 1.08 × 1.08 × 1.15 = 1.3411 (34.11% 증폭).
        # (이전 구현은 이들을 단순 가산 → 1 + 0.08 + 0.08 + 0.15 = 1.31 이었음 — 버그.
        #  사용자 확인 2026-07-20: PtA/CutDown/LDR 는 인게임에서 서로 곱연산.)
        # C44 는 원래도 별도 층(평타 물리 기본딜에만 곱연산), Shadowflame 도 별도 층(§4).
        mod_factor = 1.0
        c44_multiplier = 0.0  # C44는 별도 층

        # 아이템 증폭 — 각자 독립 곱연산 층
        for item in self.inventory:
            if hasattr(item, 'get_damage_modifier'):
                modifier = item.get_damage_modifier(target, self)
                if item.name == "Hextech Scope C44":
                    c44_multiplier += modifier
                else:
                    mod_factor *= (1.0 + modifier)

        # 룬 증폭 (메인 룬 + 보조 룬) — 각자 독립 곱연산 층
        if self.rune:
            mod_factor *= (1.0 + self.rune.get_damage_modifier(target, self))
        if self.sub_rune:
            mod_factor *= (1.0 + self.sub_rune.get_damage_modifier(target, self))

        self._last_damage_amp = mod_factor  # [H-VAYNE-W] 값 저장만(반환 불변). Vayne 은화살이 읽어 true 증폭.

        phys_base *= mod_factor
        magic_base *= mod_factor
        total_phys_onhit *= mod_factor
        total_magic_onhit *= mod_factor
        total_botrk_phys *= mod_factor
        total_botrk_magic *= mod_factor
        total_botrk_true *= mod_factor
        
        # C44 증폭 — 평타 물리 기본딜에만 적용(룬·아이템 온힛/마법 미적용, 사용자 확인 2026-07-06).
        # 베인 W 은화살·Q 추가딜에도 미적용(사용자 확인 2026-07-14) — 순수 기본 AA 물리만.
        # 예외: 코그모 W 온힛의 C44 증폭(인게임 일시적 버그)은 CogMaw.get_champion_onhit 에서 처리.
        if c44_multiplier > 0:
            phys_base *= (1.0 + c44_multiplier)
        
        # ---------------------------------------------------------
        # 4. 그림자불꽃 (Shadowflame) 적용
        # ---------------------------------------------------------
        has_shadowflame = any(item.name == "Shadowflame" for item in self.inventory)
        if has_shadowflame and (target.current_hp / target.max_hp) <= 0.40:
            # 잿덩이꽃: 마법 피해 20% 증폭, 치명타 피해량에 영향 받음
            # 기본 20% 증폭 + 20% × bonus_crit_damage(IE +30% 등). SF 크리는 chip 이 아니라
            # magic_base 및 total_magic_onhit(Guinsoo/Terminus/Nashor 등 아이템 AP 온힛 포함) 에 곱연산.
            bonus_crit_damage = self.crit_damage_modifier - 2.0
            shadowflame_multiplier = 1.20 + (0.20 * bonus_crit_damage)

            # 유나라 패시브 재귀 적용 — 사용자 확정 2026-08-02 (기존 [Hypothesis] 태그 제거).
            # SF crit 이 아이템 AP 온힛에 걸리면 그 crit 이 다시 유나라 passive 를 트리거하고,
            # 그 트리거된 passive 도 SF-with-IE multiplier 하에 부풀어 오른다.
            # 사용자 파일 "Yunara Mechanism Test.py" 의 h2 수식(실측 788/838/947 과 ±2 이내 일치).
            recursive_multiplier = 1.0
            if self.name == "Yunara":
                recursive_multiplier = 1.1 + (0.001 * self.total_ap)

            final_multiplier = shadowflame_multiplier * recursive_multiplier

            magic_base *= final_multiplier
            total_magic_onhit *= final_multiplier
            total_botrk_magic *= final_multiplier

        # 5. 평타 횟수 증가
        self.hit_count += 1

        # 피흡 집계가 몰왕 추가 피해만 식별하도록 기존 6튜플 반환 밖에 출처를 보존한다.
        self._last_botrk_onhit_raw = (
            total_botrk_phys, total_botrk_magic, total_botrk_true,
        )
        
        # 6. 최종 반환
        return phys_base, magic_base, total_phys_onhit, total_magic_onhit, phys_true_base, total_true_onhit


# 3. 개별 챔피언 구현 (예: 애쉬, 케이틀린)
class Ashe(Champion):
    def __init__(self, level=1, q_level=5):
        # 성장 공속 3% (26.01 너프 3.33 → 3), 성장 공격력 3.0 (26.20 너프 3.5 → 3)
        super().__init__(name="Ashe", base_ad=59, base_as=0.658, as_ratio=0.658, as_growth=3.0, base_range=600, level=level, ad_growth=3.0)  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): AD성장 3.5→3.0, 공속성장 3.33→3.0

        # 방어 스탯 (EHP 전용, DDragon 16.16.1) — 딜 계산 무관
        self.base_hp = 610; self.hp_growth = 101
        self.base_armor = 26; self.armor_growth = 4.6
        self.base_mr = 33; self.mr_growth = 1.1
        
        # 스킬 레벨 설정
        self.q_level = q_level
        # Q 준비 스택(전용 카운터): 시작 2부터 → 평-평-Q평. 활성 시 0으로 리셋되어
        # Q 만료 후 평타로 재적립해야 재사용(전역 hit_count 와 분리).
        self.q_stacks = 2
        
        # Q 상태 관리
        self.q_active = False
        self.q_start_time = 0.0
        self.q_as_buff_applied = False # 공속 버프 중복 적용 방지
        self.q_attack_reset_pending = False  # Q 활성화 직후 다음 평타 간격을 ANIM_CANCEL_CLIP(0.33초) 이하로 자른다(평타 캔슬 가정)
        
        # 마나 (Task 5 확정). [데이터 출처: spec §3.5]
        self.base_mana = 280.0
        self.mana_growth = 35.0
        self.base_mp5 = 7.0
        self.mp5_growth = 0.65
        self.q_mana_cost = 30.0  # Ranger's Focus, 확정 §3.5. [H-MANA-3]

        # Q 데이터 (레벨별) — 사용자 확정 2026-08-02 너프 반영
        # 공격 속도 배수: 20 / 30 / 40 / 50 / 60%
        self.q_as_amounts = [0.20, 0.30, 0.40, 0.50, 0.60]
        # 물리 피해 계수 (총 AD 대비): 1.1 / 1.15 / 1.2 / 1.25 / 1.3
        # (구 값 1.1 / 1.175 / 1.25 / 1.325 / 1.4 에서 너프)
        self.q_dmg_multipliers = [1.1, 1.15, 1.20, 1.25, 1.3]

    def get_one_hit_damage(self, target, time=0):
        # 1. Q 지속시간 확인 및 해제 (6초)
        if self.q_active:
            if time - self.q_start_time > 6.0:
                self.deactivate_q()

        # 2. Q 활성화 조건: 전용 스택 4 이상 (평타로 적립; 활성 후 0 리셋 → 재적립 필요)
        if not self.q_active and self.q_stacks >= 4:
            self.activate_q(time)

        # 3. 부모 클래스의 기본 대미지 계산 (기댓값 로직 포함)
        p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit = super().get_one_hit_damage(target, time)

        # 3.5 Q 비활성 시 평타로 스택 적립(활성 중엔 안 쌓임)
        if not self.q_active:
            self.q_stacks += 1

        # 4. Q 활성화 시 기본 공격 피해 증폭
        if self.q_active:
            idx = self.q_level - 1
            multiplier = self.q_dmg_multipliers[idx]
            
            # 기본 물리 피해에 계수 곱연산 (예: 165 * 1.325)
            p_base *= multiplier
            
            # (선택) 온힛 대미지는 Q의 "다발 공격"에 의해 여러 번 적용되지 않고 1회만 적용됨(설명 참조).
            # 다만 Q 자체 계수가 온힛까지 증폭시키진 않으므로 p_base만 증폭하는 것이 일반적임.
            # 만약 "강화된 기본 공격" 전체가 증폭된다면 아래 주석 해제.
            # p_onhit *= multiplier 

        return p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit

    def get_attack_interval(self):
        # Q 활성(평캔) 직후 다음 평타 간격을 0.33초로 클리핑(상한)
        if self.q_attack_reset_pending:
            self.q_attack_reset_pending = False
            return min(super().get_attack_interval(), ANIM_CANCEL_CLIP)
        return super().get_attack_interval()

    def activate_q(self, time):
        # [H-MANA-3] 마나 부족 시 활성 지연(버프 효과는 보존, 활성만 게이트)
        if not self.can_afford(self.q_mana_cost):
            return
        self.spend_mana(self.q_mana_cost)

        self.q_active = True
        self.q_start_time = time
        self.q_attack_reset_pending = True
        self.q_stacks = 0  # 활성 시 스택 리셋 → 만료 후 재적립 필요
        
        # 공속 버프 적용
        if not self.q_as_buff_applied:
            idx = self.q_level - 1
            as_bonus = self.q_as_amounts[idx]
            self.bonus_as_percent += as_bonus
            self.q_as_buff_applied = True
            # print(f"[{time:.2f}s] Ashe Q Activated! (AS +{as_bonus*100:.0f}%, Dmg x{self.q_dmg_multipliers[idx]})")
            
            # 주문검 활성화 (정수 약탈자)
            self.cast_spell(time)
            
            # 궁극기 사용 (악마사냥꾼의 화살)
            self.cast_ultimate(time)

    def deactivate_q(self):
        self.q_active = False
        self.q_attack_reset_pending = False
        
        # 공속 버프 해제
        if self.q_as_buff_applied:
            idx = self.q_level - 1
            as_bonus = self.q_as_amounts[idx]
            self.bonus_as_percent -= as_bonus
            self.q_as_buff_applied = False
            # print(f"Ashe Q Expired.")
            
    def cast_w(self, target):
        # W: 일제 사격 (단순 대미지 계산용)
        # 200 (+1.0 추가 AD) - 5레벨 기준 (26.01 너프 1.1 → 1.0)
        base_dmg = 200
        scaling = 1.0 * self.bonus_ad
        
        # 주문검 활성화 (정수 약탈자)
        self.cast_spell(0) # time 인자가 없으므로 0 전달 (단순 활성화용)
        
        return base_dmg + scaling


class Jinx(Champion):
    # W 재장전(Zap!) — 순수 스킬 넛지(물리, 크리·평타온힛 미적용). [검증 patch16.13: CDragon raw + Wiki V26.04 + Meraki]
    W_BASE = [10.0, 60.0, 110.0, 160.0, 210.0]   # 랭크별 기본 물리피해
    # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): CDragon 16.24 bin `ADRatio`(mStatFormula 없음) = **총** AD. 옛 값은 추가 AD 1.4.
    W_TOTAL_AD_RATIO = 1.40                        # +140% 총AD [Hypothesis: mStatFormula 생략 = 총 AD]
    W_CD = [8.0, 7.0, 6.0, 5.0, 4.0]               # 랭크별 쿨다운(초, AH 적용)
    # 랭크별 마나. 2026-12-13 갱신 때 bin `mana` 배열(1랭크부터 시작)을 0랭크부터로 읽어 45~65 로 밀렸던 것을
    # 라이브 값으로 되돌렸다(사용자 승인 2026-12-15. 근거: DDragon 16.24.1 `JinxW.cost`, CDragon bin `JinxW.mana[0..4]`).
    W_MANA = [40.0, 45.0, 50.0, 55.0, 60.0]

    def __init__(self, level=1, q_level=5, w_level=5, minigun_stacks=3, q_mode="minigun"):
        # 검증값(패치16.13 · CDragon raw + Wiki V26.04 + Meraki 3중교차, 16.24 갱신): AD 59(+3.0), AS 0.625(+1% — V26.01 너프)
        super().__init__(
            name="Jinx",
            base_ad=59,
            base_as=0.625,
            as_ratio=0.625,
            as_growth=1.0,
            base_range=525,
            level=level,
            ad_growth=3.0,   # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 3.25→3.0
        )

        # 방어 스탯 (EHP 전용, DDragon 16.16.1) — 딜 계산 무관
        self.base_hp = 610; self.hp_growth = 105  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 체력 630→610
        self.base_armor = 26; self.armor_growth = 4.2
        self.base_mr = 33; self.mr_growth = 1.1

        self.q_level = max(1, min(5, q_level))
        self.w_level = max(1, min(5, w_level))
        self.q_mode = q_mode
        self.minigun_stacks = max(0, min(3, minigun_stacks))
        self.minigun_stack_duration = 2.5
        self.last_minigun_hit_time = -999.0
        # Q 최대 3중첩 기준 총 공속 증가량
        self.q_max_as_bonus = [0.30, 0.55, 0.80, 1.05, 1.30]
        self.fishbones_ad_multiplier = 1.10
        self.fishbones_bonus_as_multiplier = 0.90

        # 마나 (Task 5 확정). [데이터 출처: spec §3.5]
        self.base_mana = 260.0
        self.mana_growth = 50.0
        self.base_mp5 = 6.7
        self.mp5_growth = 1.0
        # W(Zap!) 마나 게이트 — 엔진 스킬 인터페이스가 소비.
        self.mana_cost = {"w": self.W_MANA[self.w_level - 1]}

    def get_total_bonus_as_percent(self):
        # 파워스파이크 비교에서는 유지딜 기준으로 Q 모드를 고정 반영.
        base_bonus = super().get_total_bonus_as_percent()
        max_bonus = self.q_max_as_bonus[self.q_level - 1]
        stack_bonus = max_bonus * (self.minigun_stacks / 3.0)
        if self.q_mode == "fishbones":
            # 생선 대가리: "추가 공격 속도"에 곱연산 -10%
            # 요청 반영: Fishbones에서는 Q 스택 공속 증가 미적용
            return base_bonus * self.fishbones_bonus_as_multiplier

        # 미니건: 스택에 비례한 공속 보너스
        return base_bonus + stack_bonus

    def get_one_hit_damage(self, target, time=0):
        # 미니건 스택은 마지막 미니건 적중 후 2.5초 유지
        if self.q_mode == "minigun" and (time - self.last_minigun_hit_time > self.minigun_stack_duration):
            self.minigun_stacks = 0

        p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit = super().get_one_hit_damage(target, time)

        # 미니건 평타 적중 시 스택 증가 (최대 3)
        if self.q_mode == "minigun":
            self.minigun_stacks = min(3, self.minigun_stacks + 1)
            self.last_minigun_hit_time = time

        if self.q_mode == "fishbones":
            p_base *= self.fishbones_ad_multiplier
        return p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit

    # ── 엔진 스킬 인터페이스: W(Zap!) 주기 넛지 (마나+쿨 게이트, Ezreal 미러) ──
    # Get Excited! 패시브는 미모델(OFF, 사용자 합의): 처치 조건이라 더미 시뮬엔 안 뜸.
    def init_combat_state(self, skill_plan=None):
        super().init_combat_state(skill_plan)
        self.cooldowns_remaining = {"w": 0.0}
        plan = skill_plan or {}
        auto_cfg = plan.get("auto_cast", {})
        self.auto_skill_enabled = {"w": auto_cfg.get("w", True)}

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)
        if delta_time > 0:
            for k in self.cooldowns_remaining:
                self.cooldowns_remaining[k] = max(0.0, self.cooldowns_remaining[k] - delta_time)

    def _can_cast(self, name):
        if not self.can_afford(self.mana_cost.get(name, 0.0)):
            return False
        return self.cooldowns_remaining.get(name, float("inf")) <= 1e-9

    def get_time_to_next_skill_event(self, current_time):
        eps = 1e-9
        candidates = []
        for name, enabled in self.auto_skill_enabled.items():
            if enabled:
                candidates.append(max(0.0, self.cooldowns_remaining.get(name, float("inf")),
                                      self._afford_in(self.mana_cost.get(name, 0.0))))
        valid = [dt for dt in candidates if dt >= -eps]
        return max(0.0, min(valid)) if valid else float("inf")

    def pop_due_skill_events(self, current_time, target):
        events = []
        for name, enabled in self.auto_skill_enabled.items():
            if enabled and self._can_cast(name):
                events.append(self._cast_skill(name, target, current_time))
        return events

    def _cast_skill(self, name, target, time):
        self.spend_mana(self.mana_cost.get(name, 0.0))
        if name == "w":
            p, m = self._cast_w(time)
            return ("w", p, m, True)
        return (name, 0.0, 0.0, False)

    def _cast_w(self, time):
        """W Zap! — 순수 물리 넛지. 계수 140% **총** AD. 크리·평타온힛 미적용
        (get_on_skill_hit_damage 미오버라이드 → base가 manamune류 스킬훅만 처리).
        방어/방관 경감은 엔진 calculate_mitigation.

        [Hypothesis] 총 AD: CDragon 16.24 bin `ADRatio` 에 `mStatFormula` 가 없어 총 AD 로 읽었다(16.24 갱신,
        사용자 승인 2026-12-13). 옛 모델은 추가 AD 였다. 반환 (phys, magic=0.0)."""
        self._combat_time = time
        idx = self.w_level - 1
        phys = self.W_BASE[idx] + (self.W_TOTAL_AD_RATIO * self.total_ad)
        self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.W_CD[idx])
        self.cast_spell(time)   # 주문검 장전(있으면); 없으면 no-op
        return phys, 0.0


class Yunara(Champion):
    def __init__(self, level=1, q_level=5, w_level=5, r_level=3, w_enabled=True):
        # 기본 AD 55(+3.0), 공속 0.65(ratio 0.65), 공속 성장 2.0(16.24, 이전 2.75). CDragon 16.24 캐릭터 레코드와 일치.
        super().__init__(name="Yunara", base_ad=55, base_as=0.650, as_ratio=0.650, as_growth=2.0,  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 공속성장 2.75→2.0
            base_range=575, level=level, ad_growth=3.0)

        # 방어 스탯 (EHP 전용, DDragon 16.16.1) — 딜 계산 무관
        self.base_hp = 590; self.hp_growth = 110
        self.base_armor = 25; self.armor_growth = 4.4
        self.base_mr = 33; self.mr_growth = 1.1

        self.q_level = q_level

        # Q 상태 관리
        self.q_active = False
        self.q_start_time = 0.0
        self.q_as_buff_applied = False
        self.q_stacks = 0 # 방출 스택 (최대 8)
        # Q 활성 지속(초). 스택 8 로 켠 Q = 5초(CDragon YunaraQ Buff_Duration 5).
        # R(초월)이 켠 Q = 초월 지속 15초(CDragon YunaraR Buff_Duration 15) — activate_r 참조.
        self.q_buff_duration = 5.0
        self.r_duration = 15.0
        self.q_active_duration = self.q_buff_duration   # 지금 켜진 Q 의 지속(활성할 때 정해진다)

        # R 초월 상태(Transcendent State). 켜는 곳 activate_r, 끄는 곳 _end_r.
        self.r_active = False
        self.r_start_time = 0.0
        # 초월 진입·종료 때 남은 W 쿨을 80% 줄인다 — CDragon YunaraR RW_CDR 0.8, LoL Wiki "has its remaining
        # cooldown reduced by 80% upon both entering and exiting the state"(사용자 승인 2026-12-15).
        self.r_w_cdr = 0.8

        # 마나 (Task 5 확정). [데이터 출처: spec §3.5]
        self.base_mana = 275.0
        self.mana_growth = 45.0
        self.base_mp5 = 7.5
        self.mp5_growth = 0.75
        self.q_mana_cost = 30.0  # Cultivation of Spirit, 확정 §3.5. [H-MANA-3]

        # Q 데이터 (레벨별)
        # 추가 공속: 20 / 30 / 40 / 50 / 60%
        self.q_as_amounts = [0.20, 0.30, 0.40, 0.50, 0.60]
        # 적중 시 마법 피해: 3 / 8 / 13 / 18 / 23 (+0.2 AP)
        self.q_onhit_base = [3, 8, 13, 18, 23]  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 5~25→3~23, AP 0.1→0.2

        # ---------------------------------------------------------
        # W: 심판의 궤적(기본) / 파멸의 궤적(궁 강화)
        # 출처는 나무위키. 2026-12-15 CDragon 16.24 yunara.bin 대조: 적중 55~215 · AP 0.5 · 초당 DoT = 적중 × 0.6
        #   (DPS_Modifier) · 파멸 160/320/480 + 추가AD 1.2 + AP 0.75 는 일치, 기본 W 적중 AD 는 추가 AD 로 정정.
        #   잔류 지속은 나무위키 6초 → bin Linger_Duration 1.0 + LoL Wiki 0.25초 틱으로 정정(2026-12-15, 아래).
        # 사용자 합의(2026-06, 형태 판정은 2026-12-15 승인으로 변경):
        #   · 초월(r_active) 중에는 강화 W(파멸의 궤적, 궁 레벨 색인), 아니면 기본 W(심판의 궤적, W 레벨 색인).
        #     초월이 끝난 뒤 스택으로 켠 Q 중에도 심판의 궤적이다(LoL Wiki: 파멸은 "the upgraded version of
        #     Arc of Judgment during Transcendent State"). 이전에는 q_active 로 골라 그때도 파멸이 나갔다.
        #   · 평타는 안 끊김(엔진상 스킬/평타 타이머 독립 → 스킬 이벤트로 두면 자동 충족).
        #   · w_enabled=False 면 W 추가 이전 동작으로 복귀(검증/AB용).
        self.w_enabled = w_enabled
        self.w_level = w_level  # 기본 W 스킬 레벨(1~5)
        self.r_level = r_level  # 궁 레벨(1~3) → 강화 W 색인

        # 기본 W 심판의 궤적 (W 스킬 레벨 색인, 5랭크)
        self.base_w_impact = [55.0, 95.0, 135.0, 175.0, 215.0]  # 적중 마법피해
        # +추가 공격력 — 사용자 판정 2026-12-15(이전 총 공격력). CDragon YunaraW Calc_Damage_Initial 의
        # ADRatio 항이 mStatFormula 2(= 추가 AD, 강화 W RW_ADRatio 와 같은 표기), LoL Wiki "85% bonus AD".
        self.base_w_impact_ad_ratio = 0.85
        self.base_w_impact_ap_ratio = 0.50   # +주문력
        # 잔류 피해 초당 값 = 적중 × 0.6(CDragon YunaraW DPS_Modifier 0.6 → Calc_Damage_Per_Second).
        self.base_w_dot = [33.0, 57.0, 81.0, 105.0, 129.0]      # 초당 마법피해
        self.base_w_dot_ad_ratio = 0.51      # +추가 공격력
        self.base_w_dot_ap_ratio = 0.30      # +주문력
        # 잔류 1초(CDragon YunaraW Linger_Duration 1.0), 0.25초마다 적중의 15%(LoL Wiki "every 0.25 seconds",
        # "Total Expanded Damage" = 틱 × 4) → 4틱, 합계 = 적중 × 0.6. 사용자 승인 2026-12-15(이전 1초 간격 6틱 =
        # 적중 × 3.6, 근거 없던 나무위키 6초).
        # [Hypothesis] 메인 타깃이 잔류 1초를 한 번 온전히 맞는다고 본다. 위키상 잔류는 두 곳에서 생긴다 —
        #   ① 비행 중 적과 겹치면 느려지며(150/초) 잔류하고 남은 지속을 초기화, ② 최대 사거리(1150)에서 펼쳐져
        #   1초 머문다. ①은 타깃 크기·이동에 따라 1초보다 길 수도, ②는 사거리 밖이라 안 맞을 수도 있다(기하 미모델).
        self.base_w_linger_duration = 1.0    # 초
        self.base_w_linger_tick = 0.25       # 틱 간격(초)
        self.base_w_cd = 10.0                # 쿨다운(초)

        # 강화 W 파멸의 궤적 (궁 레벨 색인, 3랭크) — 단일 마법피해
        self.ult_w_base = [160.0, 320.0, 480.0]
        self.ult_w_bonus_ad_ratio = 1.20     # +추가 공격력
        self.ult_w_ap_ratio = 0.75           # +주문력
        # 쿨다운(초) 10 — 사용자 판정 2026-12-15(이전 5). DDragon 16.24.1 W cooldown 10(전 랭크),
        # LoL Wiki 파멸의 궤적 10. CDragon bin 은 YunaraW·YunaraW2 에 cooldownTime 이 없고
        # (W2 = mDoesNotConsumeCooldown) YunaraR 의 RW_CDR 0.8(초월 진입·종료 시 남은 W 쿨 80% 감소)만
        # 있다 — 그 감소는 2026-12-15 부터 모델(activate_r·_end_r). "궁 가속 적용"(Wiki)은 미모델.
        self.ult_w_cd = 10.0

        # 로테이션: 첫 평타 → 궁(초월: Q 15초 무료 활성) → 평타 → 이후 평타+W(쿨마다).
        #   · R(초월): 15초 동안 Q 활성(마나·방출 스택 없이), 그동안 W 는 파멸의 궤적(쿨 10초). activate_r.
        #     진입·종료 때 남은 W 쿨 80% 감소. 종료는 정확히 15초 뒤(상태 이벤트, _expire_states_if_due).
        #   · 초월이 끝나면 Q 는 방출 8스택(=4평타)마다 마나 30 으로 정확히 5초씩 켜진다(activate_q).
        #     초월 밖의 W 는 Q 가 켜져 있어도 심판의 궤적(적중 + 잔류 1초, 쿨 10초)이다.
        # (유나라 스킬은 전부 평타캔슬 불가 → 0.33 클립 없음; 시전 시간만 가산형으로 반영.)

        # --- 스킬 시전 시간(cast time) [H-YUNARA-CAST-1] ---
        # [Hypothesis] LoL Wiki: 모든 유나라 스킬 평타캔슬 불가(사용자 확정) → 시전 시간이
        #   평타 간격에 그대로 가산(두 시간의 합). 엔진 cast_delay_pending 사용, 0.33 클립 없음.
        #  · 기본 W(심판의 궤적, Arc of Judgment): 0.45→0.225s (추가공속 비례)
        #  · 강화 W(파멸의 궤적, Arc of Ruin, 초월 중): 0.6→0.45s (추가공속 비례) — 기본보다 김.
        #    교전 대부분이 초월 15초 안에서 끝나 W 는 거의 강화 W 다.
        #  · R(초월, Transcend One's Self): 시전 시간 없음(0).
        #  · Q(정신 수양): 즉발 자가버프(시전 0). 활성 중 평타 윈드업 캔슬 불가 → 평캔(0.33) 없음.
        #  · E(칸메이의 발걸음): 이동기, 미모델.
        self.w_cast_base = 0.45          # 기본 W
        self.w_cast_floor = 0.225
        self.w_ult_cast_base = 0.6       # 강화 W(파멸의 궤적)
        self.w_ult_cast_floor = 0.45
        self.w_cancelable = False        # 평타캔슬 불가 → 가산형(cast_delay_pending)

    def get_champion_onhit(self, target):
        """유나라 Q 스킬 온힛 대미지 (구인수 적용)"""
        idx = self.q_level - 1
        base_q_dmg = self.q_onhit_base[idx] + (0.2 * self.total_ap)
        
        # Q 활성화 시 추가 피해 적용 (기본 + 추가 = 2배)
        if self.q_active:
            return 0, base_q_dmg * 2
        else:
            return 0, base_q_dmg

    def on_shadowflame_crit(self, target):
        """그림자불꽃 발동 시 유나라 패시브 추가 발동 (재귀 로직으로 통합되어 사용 안 함)"""
        return 0, 0

    def get_one_hit_damage(self, target, time=0):
        # 1. Q·초월 만료. 엔진 안에서는 advance_combat_time 이 정확한 만료 시각에 이미 껐다(상태 이벤트,
        #    2026-12-15). 여기서 한 번 더 부르는 건 엔진 없이 직접 부르는 경우용이다 — 이미 꺼졌으면 아무 일 없다.
        self._expire_states_if_due(time)

        # 2. Q 활성화 조건 확인 (8스택 이상)
        if not self.q_active and self.q_stacks >= 8:
            self.activate_q(time)

        # 3. 부모 클래스의 기본 대미지 계산 (여기서 get_champion_onhit이 호출됨)
        p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit = super().get_one_hit_damage(target, time)

        # 4. 패시브: 치명타 시 추가 마법 피해 = (0.10 + 0.001·AP) × 총AD × 치확 × 치피배수
        #    (CDragon YunaraPassive Calc_Damage_Amp = 0.10 + 0.001·AP)
        # 치명타가 터졌는지 여부는 확률적으로 결정되지만, 여기서는 기댓값(평균)으로 계산
        # 치명타 확률만큼의 비율로 추가 마법 피해 적용
        # [H-C44-YUNPASSIVE-1] C44 '확대' 증폭이 유나라 패시브 마법 피해에도 적용됨(사용자 확인 2026-08-02).
        # 베이스 파이프라인은 C44 를 평타 물리 기본딜에만 적용하므로 여기서 별도 곱연산.
        # (mod_factor(PtA/CutDown/LDR 등) 는 super() 에서 m_base 에만 적용되고 이 passive 가산분엔 미적용 —
        # 별도 확인 있을 때까지 기존 동작 유지.)
        passive_dmg = (0.10 + 0.001 * self.total_ap) * self.total_ad
        passive_add = passive_dmg * self.crit_chance * self.crit_damage_modifier
        c44_item = next((it for it in self.inventory if getattr(it, "name", "") == "Hextech Scope C44"), None)
        if c44_item is not None:
            passive_add *= (1.0 + c44_item.get_damage_modifier(target, self))
        m_base += passive_add

        # 5. 스택 관리 (공격 시 2스택 증가 - 챔피언 대상)
        # Q 활성화 중에는 스택이 쌓이지 않음
        if not self.q_active and self.q_stacks < 8:
            self.q_stacks = min(8, self.q_stacks + 2)
            
        # 6. Q 활성화 시 다중 타겟 로직 (크라켄 가속 & 루난 확산)
        if self.q_active and self.target_count >= 2:
            # 6-1. 크라켄 스택 가속 (루난 없어도 적용)
            kraken = next((item for item in self.inventory if item.name == "Kraken Slayer"), None)
            if kraken:
                # 크라켄 대미지 계산 (KrakenSlayer.on_hit 참조)
                lvl = self.level
                min_dmg = 120
                max_dmg = 160
                if lvl < 8: base_dmg = min_dmg
                elif lvl >= 18: base_dmg = max_dmg
                else:
                    ratio = (lvl - 8) / (18 - 8)
                    base_dmg = min_dmg + (ratio * (max_dmg - min_dmg))
                
                current_hp_ratio = target.current_hp / target.max_hp
                missing_hp_ratio = 1.0 - current_hp_ratio
                saturation_point = 0.7
                max_bonus = 0.75
                if missing_hp_ratio >= saturation_point:
                    damage_multiplier = 1.0 + max_bonus
                else:
                    current_bonus = (missing_hp_ratio / saturation_point) * max_bonus
                    damage_multiplier = 1.0 + current_bonus
                
                kraken_dmg = base_dmg * damage_multiplier
                
                # 추가 빈도 계산
                extra_proc_rate = (min(3, self.target_count) - 1) / 3.0
                
                p_onhit += kraken_dmg * extra_proc_rate

            # 6-2. 루난 확산 대미지 (루난 있을 때만)
            has_runaan = any(item.name == "Runaan's Hurricane" for item in self.inventory)
            if has_runaan:
                sub_targets = min(2, self.target_count - 1)

                # 서브 타겟에게 들어간 피해는 집계하지 않는다(이 시뮬 = 메인 타겟 DPS).
                # 여기서 더하는 건 **Q 확산이 볼트에서 메인 타겟으로 되돌린 분량**뿐이다.
                # 기본딜: 볼트 60%(RUNAAN_BOLT_AD_RATIO) × 확산 30% = 서브당 +18%. p_base/m_base 를 곱하므로
                #   치명타 기대값과 유나라 패시브가 그대로 실린다(사용자 확정 2026-09-16).
                ad_multiplier = 1.0 + (RUNAAN_BOLT_AD_RATIO
                                       * YUNARA_Q_SPLASH_BASE_RETURN * sub_targets)
                p_base *= ad_multiplier
                m_base *= ad_multiplier

                # 온힛: 볼트가 온힛을 온전히(100%) 옮기고, 그중 확산 비율만 되돌아온다.
                onhit_multiplier = 1.0 + (YUNARA_Q_SPLASH_ONHIT_RETURN * sub_targets)
                p_onhit *= onhit_multiplier
                m_onhit *= onhit_multiplier

            # 6-3. Q 확산 → Terminus 스택 가속 [H-YUN-Q-TERMINUS-STACK] (사용자 확정 2026-08-02)
            # 유나라 Q 확산은 각 target 별로 Terminus 온힛 발동 → 각 target 마다 dark/light 스택.
            # 딜 자체는 side target 로 감 (primary DPS 무영향; Runaan 있으면 별도 처리 6-2 에서 완료).
            # 여기서는 스택만 가속(리턴 딜 discard) 해 이후 평타 mitigation 계산에 영향.
            # proc_count: super() 가 stash 한 `_last_onhit_applications`(Guinsoo 3타/풀스택 등 동적 반영)
            # 를 그대로 사용 — Q 확산에도 동일한 온힛 적용 규칙 (사용자 확정: Guinsoo 규칙 등 동일 적용).
            # 루난/크라켄 확산은 스택 무영향 (사용자 확정) — 순수 Q 확산만 target 명수배.
            terminus = next((it for it in self.inventory if it.name == "Terminus"), None)
            if terminus is not None:
                extra_targets = self.target_count - 1
                proc_count = getattr(self, "_last_onhit_applications", 1)
                for _ in range(extra_targets * proc_count):
                    terminus.on_hit(target, self)  # 스택 업데이트 side effect 만 반영

        # 첫 평타 직후 궁극기(초월) 시전 → 15초 동안 Q 무료 활성(activate_r).
        # 유나라 스킬은 전부 평타캔슬 불가라 다음 평타 간격을 자르지 않는다(R 시전 시간 0, 0.33 클립 없음).
        # [Hypothesis] 사용자 지정 로테이션(평타→궁→평타→W). super()가 hit_count를
        # 막 +1 했으므로 hit_count==1 == 방금 첫 평타를 마친 시점.
        if getattr(self, "_ult_pending", False) and self.hit_count >= 1:
            self._ult_pending = False
            self.activate_r(time)

        return p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit

    def activate_r(self, time):
        """R 초월(Transcendent State) — 15초 동안 Q 를 무료로 켠다(사용자 판정 2026-12-15).

        근거: CDragon yunara.bin YunaraR `Buff_Duration` 15 · DDragon 16.24.1 Q 툴팁 "Transcendent State:
        This Ability is instantly activated for {{ spell.yunarar:buff_duration }} seconds" · LoL Wiki
        "automatically becomes active at no cost, with the duration increased to Transcendent State's".
        그래서 Q 마나 30 [H-MANA-3] 과 방출 스택 8 조건을 거치지 않는다. 이전 모델은 R 을 스택 Q 와 같은
        `activate_q` 로 처리해 5초·마나 30 이었다.
        미모델: R 자체 마나 100(CDragon YunaraR mana — 걸어 봐도 DPS 변화 0, 2026-12-15 아키타입 3종 합계 180회),
        R 재시전(쿨 100/90/80초 — 교전보다 훨씬 김), R 의 평타 초기화.
        W 형태는 `r_active` 로 고른다(w_is_arc_of_ruin) — 초월 중에만 파멸의 궤적(2026-12-15, 이전 q_active).
        진입·종료 때 남은 W 쿨 × (1 − RW_CDR 0.8).
        """
        self.r_active = True
        self.r_start_time = time
        self._cut_w_cooldown()                 # 진입 때 남은 W 쿨 80% 감소(RW_CDR)
        self.q_active = True
        self.q_start_time = time
        self.q_active_duration = self.r_duration
        self.q_stacks = 0
        if not self.q_as_buff_applied:
            idx = self.q_level - 1
            self.bonus_as_percent += self.q_as_amounts[idx]
            self.q_as_buff_applied = True
        self.cast_spell(time)
        self.cast_ultimate(time)

    def _end_r(self, time):
        """초월 종료 — 남은 W 쿨을 다시 80% 줄인다(RW_CDR, 진입·종료 두 번). Q 는 같은 시각에
        자기 지속(q_active_duration = r_duration)이 끝나 따로 꺼진다."""
        self.r_active = False
        self._cut_w_cooldown()

    def _cut_w_cooldown(self):
        """남은 W 쿨 × (1 − RW_CDR). 전투 상태(cooldowns_remaining)가 없으면 아무것도 안 한다."""
        cds = getattr(self, "cooldowns_remaining", None)
        if cds is not None and "w" in cds:
            cds["w"] *= (1.0 - self.r_w_cdr)

    def activate_q(self, time):
        """스택(방출 8)으로 켜는 Q — 5초, 마나 30."""
        # [H-MANA-3] 마나 부족 시 활성 지연(버프 효과는 보존, 활성만 게이트)
        if not self.can_afford(self.q_mana_cost):
            return
        self.spend_mana(self.q_mana_cost)

        self.q_active = True
        self.q_start_time = time
        self.q_active_duration = self.q_buff_duration
        self.q_stacks = 0
        # Q(정신 수양)=비캔슬(활성 중 평타 윈드업 캔슬 불가) → 0.33 평캔 클립 없음.
        if not self.q_as_buff_applied:
            idx = self.q_level - 1
            as_bonus = self.q_as_amounts[idx]
            self.bonus_as_percent += as_bonus
            self.q_as_buff_applied = True
            self.cast_spell(time)
            self.cast_ultimate(time)

    def deactivate_q(self):
        self.q_active = False
        if self.q_as_buff_applied:
            idx = self.q_level - 1
            as_bonus = self.q_as_amounts[idx]
            self.bonus_as_percent -= as_bonus
            self.q_as_buff_applied = False

    def w_is_arc_of_ruin(self):
        """지금 W 가 파멸의 궤적인가 — 초월(r_active) 중일 때만(사용자 승인 2026-12-15, 이전 q_active)."""
        return self.r_active

    def w_cast_time(self):
        """W 시전 시간(초). [H-YUNARA-CAST-1] 추가 공속에 비례 감소. 평타캔슬 불가(가산형).
        초월 중=강화 W(파멸의 궤적) 0.6→0.45, 아니면 기본 W(심판의 궤적) 0.45→0.225
        (CDragon YunaraW Cast_Time_Base(_Empowered)·Cast_Time_Min(_Empowered) 와 같다)."""
        bonus_as = max(0.0, self.get_total_bonus_as_percent())
        if self.w_is_arc_of_ruin():
            return max(self.w_ult_cast_floor, self.w_ult_cast_base / (1.0 + bonus_as))
        return max(self.w_cast_floor, self.w_cast_base / (1.0 + bonus_as))

    # ---- 엔진 주도 로테이션: 평타 → 궁(초월) → 평타 → 평타+W(쿨마다) ----
    def init_combat_state(self, skill_plan=None):
        """전투 상태 초기화. 첫 평타 전 Q 비활성, W는 둘째 평타 이후부터."""
        super().init_combat_state(skill_plan)
        self.hit_count = 0
        self._ult_pending = True       # 첫 평타 직후 궁(초월) 시전 대기
        self.r_active = False
        self.r_start_time = 0.0
        self.cooldowns_remaining = {"w": 0.0}
        self.pending_w_dot = []  # [(tick_time, magic_dmg)] 심판의 궤적 DoT 예약

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)
        if delta_time > 0 and hasattr(self, "cooldowns_remaining"):
            self.cooldowns_remaining["w"] = max(0.0, self.cooldowns_remaining["w"] - delta_time)
        # 쿨을 먼저 줄이고 만료를 본다 — 초월 종료 감소(RW_CDR)가 종료 시각의 남은 쿨에 걸리도록.
        self._expire_states_if_due(current_time)

    def _q_end_time(self):
        return self.q_start_time + self.q_active_duration

    def _r_end_time(self):
        return self.r_start_time + self.r_duration

    def _expire_states_if_due(self, time):
        """Q(스택 5초 / 초월 15초)와 초월을 만료 시각에 끈다(사용자 승인 2026-12-15).

        이전에는 Q 만료를 다음 평타 때만 봐서 늦게 꺼졌다(예: 초월 15.18초 종료, 스택 Q 5.5초).
        엔진은 get_time_to_next_state_event 가 돌려준 시각에 advance_combat_time 을 부르므로 여기서 정확히 꺼진다
        (베인 R·이즈리얼 패시브와 같은 방식). 만료 시각과 같은 시각의 평타는 Q 없이 나간다.
        미모델: 위키의 "만료 직전에 시작한 평타 윈드업만큼 한 번 연장" — 이 모델은 평타 윈드업이 없다.
        """
        eps = 1e-9
        if self.r_active and time + eps >= self._r_end_time():
            self._end_r(time)
        if self.q_active and time + eps >= self._q_end_time():
            self.deactivate_q()

    def get_time_to_next_state_event(self, current_time):
        """다음 상태 변화(초월·Q 만료)까지 남은 시간. 둘 다 꺼져 있으면 inf."""
        cands = []
        if self.r_active:
            cands.append(self._r_end_time() - current_time)
        if self.q_active:
            cands.append(self._q_end_time() - current_time)
        return max(0.0, min(cands)) if cands else float("inf")

    def get_attack_interval(self):
        """평타 간격(1/AS). 유나라 스킬은 전부 평타캔슬 불가(Q활성 중 평타 윈드업 캔슬
        불가·W/R 비캔슬) → 0.33 평캔 클립 없음. 시전 시간은 cast_delay_pending(가산형)로 반영."""
        return super().get_attack_interval()

    def get_time_to_next_skill_event(self, current_time):
        # W는 "평타→궁→평타" 이후(둘째 평타 완료, hit_count>=2)부터 쿨마다 시전
        if not self.w_enabled or self.hit_count < 2:
            return float("inf")
        candidates = [max(0.0, self.cooldowns_remaining["w"])]
        for tick_time, _ in self.pending_w_dot:
            candidates.append(max(0.0, tick_time - current_time))
        return min(candidates)

    def pop_due_skill_events(self, current_time, target):
        """쿨마다 W 1회 + 예약된 DoT 틱. 평타는 끊지 않음(독립 타이머).

        초월 중(r_active) → 파멸의 궤적(궁 레벨 색인, 단일 마법피해, 쿨 10s — 2026-12-15, 이전 5s).
        그 밖(초월 뒤 스택 Q 중 포함) → 심판의 궤적(W 레벨 색인, 적중(추가AD 0.85) + 잔류 1초·0.25초 4틱(합계 적중 × 0.6), 쿨 10s).
        반환 튜플: (skill_name, raw_phys, raw_magic, is_skill_hit).
        """
        eps = 1e-9
        if not self.w_enabled or self.hit_count < 2:
            return []
        events = []

        # 1) 예약된 심판의 궤적 DoT 틱
        remaining = []
        for tick_time, dmg in self.pending_w_dot:
            if tick_time <= current_time + eps:
                events.append(("w_dot", 0.0, dmg, True))
            else:
                remaining.append((tick_time, dmg))
        self.pending_w_dot = remaining

        # 2) W 본체 (쿨 도달 시)
        if self.cooldowns_remaining["w"] <= eps:
            bonus_ad = max(0.0, self.total_ad - self.base_attack_ad)  # 추가 공격력
            ap = self.total_ap
            if self.w_is_arc_of_ruin():
                # 파멸의 궤적(궁 강화, 초월 중에만) — 궁 레벨 색인
                idx = max(0, min(2, self.r_level - 1))
                w_magic = (self.ult_w_base[idx]
                           + self.ult_w_bonus_ad_ratio * bonus_ad
                           + self.ult_w_ap_ratio * ap)
                self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.ult_w_cd)
                events.append(("w", 0.0, w_magic, True))
            else:
                # 심판의 궤적(기본) — W 레벨 색인, 적중 + 6초 DoT
                idx = max(0, min(4, self.w_level - 1))
                impact = (self.base_w_impact[idx]
                          + self.base_w_impact_ad_ratio * bonus_ad      # 추가 AD (2026-12-15)
                          + self.base_w_impact_ap_ratio * ap)
                dot_per_sec = (self.base_w_dot[idx]
                               + self.base_w_dot_ad_ratio * bonus_ad
                               + self.base_w_dot_ap_ratio * ap)
                self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.base_w_cd)
                events.append(("w", 0.0, impact, True))
                # 잔류: 0.25초마다 초당 피해 × 0.25 (= 적중 15%), 1초 → 4틱 (2026-12-15, 위 [Hypothesis] 참조)
                tick = self.base_w_linger_tick
                n_ticks = int(round(self.base_w_linger_duration / tick))
                for k in range(1, n_ticks + 1):
                    self.pending_w_dot.append((current_time + k * tick, dot_per_sec * tick))
            self.cast_spell(current_time)
            # W 시전 시간을 평타 지연에 반영. [H-YUNARA-CAST-1]
            if self.w_cancelable:
                # 캔슬 가능(흡수형): 간격 안에 들면 무손실(다른 캔슬 가능 스킬용 경로).
                self.cast_lockout_until = current_time + self.w_cast_time()
            else:
                # 캔슬 불가(가산형): 시전 시간이 평타 간격에 그대로 가산(두 시간의 합).
                # 회복 캔슬 없음 → 0.33 클립도 없음.
                self.cast_delay_pending += self.w_cast_time()

        return events


class KaiSa(Champion):
    def __init__(self, level=1, q_level=5, w_level=5, e_level=5, r_level=3):
        super().__init__(
            name="Kai'Sa",
            base_ad=59,
            base_as=0.644,
            as_ratio=0.644,
            as_growth=1.8,
            base_range=525,
            level=level,
            ad_growth=2.6
        )

        # 기본 스탯 (현재 엔진에서 직접 사용하지 않는 항목도 보관)
        self.base_hp = 640
        self.hp_growth = 102
        self.base_hp_regen = 4.0
        self.hp_regen_growth = 0.55
        self.base_mana = 345
        self.mana_growth = 40
        self.base_mana_regen = 8.2
        self.mana_regen_growth = 0.7
        # base_mp5/mp5_growth: Champion.mana_regen_per_sec가 읽는 이름 (Task 5 확정). [spec §3.5]
        self.base_mp5 = 8.2
        self.mp5_growth = 0.7
        self.base_armor = 25
        self.armor_growth = 4.2
        self.base_mr = 33
        self.mr_growth = 1.1
        self.base_ms = 335

        # 스킬 레벨
        self.q_level = q_level
        self.w_level = w_level
        self.e_level = e_level
        self.r_level = r_level

        # 스킬 데이터
        self.q_cd = [10, 9, 8, 7, 6]
        self.q_missile_base = [35, 50, 65, 80, 95]  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 미사일 40~100→35~95, 추가AD 0.5→0.55, AP 0.2→0.15
        # W 쿨: 라이브 16.24 값(사용자 승인 2026-12-15). CDragon bin `KaisaW.Cooldown.values[1..5]`,
        # DDragon 16.24.1 `cooldown`, 위키 V26.13 일치. 옛 22/20/18/16/14 는 bin 의 낡은 필드 `cooldownTime` 이었다.
        self.w_cd = [20, 18.5, 17, 15.5, 14]
        self.w_base = [30, 55, 80, 105, 130]
        self.e_cd = [16, 14.5, 13, 11.5, 10]
        self.e_as_bonus = [0.40, 0.50, 0.60, 0.70, 0.80]
        self.r_cd = [130, 100, 70]
        self.r_shield_base = [70, 90, 110]
        self.r_ad_ratio = [0.9, 1.35, 1.8]

        # 쿨타임/버프 상태
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0, "r": 0.0}
        # 스킬 마나 비용 (Task 5 확정). [spec §3.5]
        # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): W 마나 75 고정 → 랭크별.
        # 2026-12-13 값 60/65/70/75/85 는 bin `mana` 배열(1랭크부터 시작)을 0랭크부터로 읽어 한 칸 밀린 것이라
        # 55/60/65/70/75 로 바로잡았다(사용자 승인 2026-12-15. 근거: CDragon bin `KaisaW.mana[0..4]`, DDragon 16.24.1 `cost`).
        self.mana_cost = {"q": 55.0, "w": [55.0, 60.0, 65.0, 70.0, 75.0][self.w_level - 1], "e": 30.0, "r": 100.0}
        self.e_active = False
        self.e_end_time = 0.0
        self.e_buff_applied = False
        self.r_shield_value = 0.0
        self.r_shield_end_time = 0.0

        # 자동 시전 설정
        self.auto_cast_q = True
        self.auto_cast_w = True
        self.auto_cast_e = True
        self.auto_cast_r = False
        self.q_cast_count = 0
        self.w_cast_count = 0
        self.e_cast_count = 0

        # 패시브(플라즈마) 및 스킬 스케줄 상태
        self.plasma_state = {}
        self.manual_skill_casts = []
        self.manual_skill_index = 0
        self.auto_skill_enabled = {"q": True, "w": True, "e": True, "r": False}
        self.auto_skill_order = ["q", "w", "e", "r"]

        # 시뮬레이션별 진화 오버라이드 (None이면 기본 조건 사용)
        self.q_evolved_override = None
        self.w_evolved_override = None

    def _lerp_by_level(self, lv1_value, lv18_value):
        if self.level <= 1:
            return lv1_value
        if self.level >= 18:
            return lv18_value
        ratio = (self.level - 1) / 17.0
        return lv1_value + (lv18_value - lv1_value) * ratio

    def _get_bonus_ad_for_scaling(self):
        # LoL 기준 bonus AD(아이템 + 성장 AD)에 가깝게 계산
        return self.bonus_ad + growth_at_level(self.ad_growth, self.level)

    def _get_evolution_bonus_as(self):
        """Return E-evolution attack speed from items and level growth only."""
        item_bonus_as = sum(item.stats.get("as", 0.0) for item in self.inventory)
        level_bonus_as = growth_at_level(self.as_growth, self.level) / 100.0
        return item_bonus_as + level_bonus_as

    def has_q_evolved(self):
        if self.q_evolved_override is not None:
            return self.q_evolved_override
        return self._get_bonus_ad_for_scaling() >= 100.0

    def has_w_evolved(self):
        if self.w_evolved_override is not None:
            return self.w_evolved_override
        return self.total_ap >= 100.0

    def has_e_evolved(self):
        return self._get_evolution_bonus_as() >= 1.0

    def _get_plasma(self, target, time):
        key = id(target)
        stacks, expire_time = self.plasma_state.get(key, (0, 0.0))
        if time > expire_time:
            stacks = 0
        return stacks, expire_time

    def _set_plasma(self, target, stacks, time):
        key = id(target)
        expire_time = time + 4.0 if stacks > 0 else 0.0
        self.plasma_state[key] = (stacks, expire_time)

    def _get_plasma_base_damage(self):
        # 4 ~ 30 (레벨 선형 보간) (+0.12 AP)  [Patch 2026-07-26 buff: 24 → 30]
        return self._lerp_by_level(4.0, 30.0) + (0.12 * self.total_ap)

    def _get_plasma_per_stack_damage(self):
        # 1 ~ 8 (레벨 선형 보간) (+0.03 AP)   [Patch 2026-07-26 buff: 6 → 8]
        return self._lerp_by_level(1.0, 8.0) + (0.03 * self.total_ap)

    def _get_plasma_execute_damage(self, target):
        # 잃은 체력의 15(+0.06 AP)% (마법)
        missing_hp = max(0.0, target.max_hp - target.current_hp)
        execute_ratio = 0.15 + (0.0006 * self.total_ap)
        detonate_damage = missing_hp * execute_ratio

        if getattr(target, 'is_monster', False):
            detonate_damage = min(detonate_damage, 400.0)

        return detonate_damage

    def _apply_single_plasma_stack(self, target, time, include_passive_damage=True):
        """
        플라즈마 1회 적용 시 피해:
        - include_passive_damage=True: 기본 추가 피해 + 현재 중첩 기반 추가 피해.
          평타(`get_champion_onhit`)와 W 공허추적자(`_cast_w`) 둘 다 이 경로다 — 위키: 평타나 공허추적자로
          쌓인 중첩은 패시브 피해를 준다(2026-12-15 확인, 사용자 승인. 옛 독스트링은 W 를 "스택만" 으로 잘못 적었다).
        - include_passive_damage=False: 스택/폭발만 처리. 지금 이 경로로 부르는 곳은 없다.
        - 4중첩 상태에서 다음(5번째) 적용이면 폭발 피해 후 중첩 초기화
        """
        pre_stacks, _ = self._get_plasma(target, time)
        damage = 0.0
        if include_passive_damage:
            damage += self._get_plasma_base_damage() + (self._get_plasma_per_stack_damage() * pre_stacks)

        # 5번째 적용 시 폭발
        if pre_stacks >= 4:
            damage += self._get_plasma_execute_damage(target)
            self._set_plasma(target, 0, time)
        else:
            self._set_plasma(target, pre_stacks + 1, time)

        return damage

    def _apply_plasma_stacks(self, target, time, count, include_passive_damage=True):
        total = 0.0
        for _ in range(count):
            total += self._apply_single_plasma_stack(target, time, include_passive_damage=include_passive_damage)
        return total

    def get_champion_onhit(self, target):
        # 패시브 온힛: 평타 1회당 플라즈마 1회 적용 피해
        time = self._combat_time
        return 0, self._apply_plasma_stacks(target, time, 1, include_passive_damage=True)

    def init_combat_state(self, skill_plan=None):
        super().init_combat_state(skill_plan)
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0, "r": 0.0}
        self.e_active = False
        self.e_end_time = 0.0
        self.e_buff_applied = False
        self.r_shield_value = 0.0
        self.r_shield_end_time = 0.0
        self.plasma_state = {}
        self.q_cast_count = 0
        self.w_cast_count = 0
        self.e_cast_count = 0

        plan = skill_plan or {}
        auto_cfg = plan.get("auto_cast", {})
        self.auto_skill_enabled = {
            "q": auto_cfg.get("q", self.auto_cast_q),
            "w": auto_cfg.get("w", self.auto_cast_w),
            "e": auto_cfg.get("e", self.auto_cast_e),
            "r": auto_cfg.get("r", self.auto_cast_r),
        }
        self.auto_skill_order = list(plan.get("auto_order", ["q", "w", "e", "r"]))
        self.manual_skill_casts = sorted(list(plan.get("manual_casts", [])), key=lambda x: x[0])
        self.manual_skill_index = 0

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)
        if delta_time > 0:
            for key in self.cooldowns_remaining:
                self.cooldowns_remaining[key] = max(0.0, self.cooldowns_remaining[key] - delta_time)

        # 버프 종료 처리
        if self.e_active and current_time >= self.e_end_time:
            self.e_active = False
            if self.e_buff_applied:
                idx = self.e_level - 1
                self.bonus_as_percent -= self.e_as_bonus[idx]
                self.e_buff_applied = False

        if self.r_shield_end_time and current_time >= self.r_shield_end_time:
            self.r_shield_value = 0.0
            self.r_shield_end_time = 0.0

    def on_basic_attack(self, time):
        """충전(Supercharge) 패시브: 평타마다 E 남은 쿨다운 0.5초 감소. [실제 KaiSa 메커니즘]
        엔진이 평타당 1회 호출(on_hit 아님 — 구인수 proc_count 에 안 곱해지도록).
        E 쿨감은 이곳 하나뿐이다 — `get_one_hit_damage` 의 중복 쿨감은 2026-12-15 에 지웠다(사용자 승인)."""
        self.cooldowns_remaining["e"] = max(0.0, self.cooldowns_remaining["e"] - 0.5)

    def _can_cast_skill(self, skill_name):
        eps = 1e-9
        if skill_name not in self.cooldowns_remaining:
            return False
        if self.cooldowns_remaining[skill_name] > eps:
            return False
        if skill_name == "e" and self.e_active:
            return False
        if not self.can_afford(self.mana_cost.get(skill_name, 0.0)):
            return False
        return True

    def get_attack_delay_extension(self, skill_name):
        """Return Kai'Sa W/E cast time that postpones her next basic attack.

        The pre-combat W/E casts resolved at t=0 are exempt. Later E casts use
        the bonus attack speed present before Supercharge grants its own buff:
        1.2 / (1 + bonus AS), with the in-game 0.6 second floor.
        """
        if skill_name == "w":
            return 0.0 if self.w_cast_count <= 1 and self._combat_time <= 1e-9 else 0.4
        if skill_name == "e":
            if self.e_cast_count <= 1 and self._combat_time <= 1e-9:
                return 0.0
            bonus_as = self.get_total_bonus_as_percent()
            if self.e_buff_applied:
                bonus_as -= self.e_as_bonus[self.e_level - 1]
            return max(0.6, 1.2 / (1.0 + max(0.0, bonus_as)))
        return 0.0

    def _cast_skill(self, skill_name, target, time):
        self.spend_mana(self.mana_cost.get(skill_name, 0.0))
        if skill_name == "q":
            p, m = self._cast_q(time)
            return skill_name, p, m, True
        if skill_name == "w":
            p, m = self._cast_w(target, time)
            return skill_name, p, m, True
        if skill_name == "e":
            self._cast_e(time)
            return skill_name, 0.0, 0.0, False
        if skill_name == "r":
            self._cast_r(time)
            return skill_name, 0.0, 0.0, False
        return skill_name, 0.0, 0.0, False

    def _cast_q(self, time):
        idx = self.q_level - 1

        # 요청 반영:
        # 추가 공격력 = 현재 공격력(total_ad) - 1레벨 카이사 공격력(base_ad=59)
        bonus_ad_for_q = max(0.0, self.total_ad - self.base_ad)

        if self.has_q_evolved():
            # 진화 후 단일 대상 최대 피해
            # 미사일 × 3.75 = 131.25 / 187.5 / 243.75 / 300 / 356.25  (16.24)
            q_single_base_evolved = [131.25, 187.5, 243.75, 300.0, 356.25]
            q_damage = q_single_base_evolved[idx] + (2.0625 * bonus_ad_for_q) + (0.5625 * self.total_ap)
        else:
            # 진화 전 단일 대상 피해
            # 미사일 × 2.25 = 78.75 / 112.5 / 146.25 / 180 / 213.75  (16.24)
            q_single_base = [78.75, 112.5, 146.25, 180.0, 213.75]
            q_damage = q_single_base[idx] + (1.2375 * bonus_ad_for_q) + (0.3375 * self.total_ap)

        self.cooldowns_remaining["q"] = self.apply_haste_to_cooldown(self.q_cd[idx])
        self.q_cast_count += 1
        self.cast_spell(time)
        return q_damage, 0.0

    def _cast_w(self, target, time):
        idx = self.w_level - 1
        w_damage = self.w_base[idx] + (1.3 * self.total_ad) + (0.45 * self.total_ap)

        self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.w_cd[idx])
        if self.has_w_evolved():
            # 진화 W가 챔피언 적중 시 쿨타임 75% 환급 -> 남은 쿨타임 25%
            self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.w_cd[idx]) * 0.25

        self.w_cast_count += 1
        self.cast_spell(time)
        w_plasma_stacks = 3 if self.has_w_evolved() else 2
        plasma_magic = self._apply_plasma_stacks(target, time, w_plasma_stacks, include_passive_damage=True)
        return 0.0, w_damage + plasma_magic

    def _cast_e(self, time):
        idx = self.e_level - 1
        self.cooldowns_remaining["e"] = self.apply_haste_to_cooldown(self.e_cd[idx])
        self.e_cast_count += 1
        self.e_active = True
        self.e_end_time = time + 4.0

        if not self.e_buff_applied:
            self.bonus_as_percent += self.e_as_bonus[idx]
            self.e_buff_applied = True

        self.cast_spell(time)

    def _cast_r(self, time):
        idx = self.r_level - 1
        self.cooldowns_remaining["r"] = self.apply_haste_to_cooldown(self.r_cd[idx])
        self.r_shield_value = self.r_shield_base[idx] + (self.r_ad_ratio[idx] * self.total_ad) + (1.2 * self.total_ap)
        self.r_shield_end_time = time + 2.0
        self.cast_spell(time)
        self.cast_ultimate(time)

    def get_time_to_next_skill_event(self, current_time):
        eps = 1e-9
        candidates = []

        if self.manual_skill_index < len(self.manual_skill_casts):
            next_manual_time, _ = self.manual_skill_casts[self.manual_skill_index]
            candidates.append(max(0.0, next_manual_time - current_time))

        for skill_name, enabled in self.auto_skill_enabled.items():
            if not enabled:
                continue
            if skill_name == "e" and self.e_active:
                continue
            remaining = self.cooldowns_remaining.get(skill_name, float("inf"))
            afford = self._afford_in(self.mana_cost.get(skill_name, 0.0))
            candidates.append(max(0.0, remaining, afford))   # [0-dt 스핀 방지]

        valid = [dt for dt in candidates if dt >= -eps]
        if not valid:
            return float("inf")
        return max(0.0, min(valid))

    def get_time_to_next_state_event(self, current_time):
        candidates = []
        if self.e_active:
            candidates.append(max(0.0, self.e_end_time - current_time))
        if self.r_shield_end_time:
            candidates.append(max(0.0, self.r_shield_end_time - current_time))
        if not candidates:
            return float("inf")
        return min(candidates)

    def pop_due_skill_events(self, current_time, target):
        eps = 1e-9
        events = []

        # 수동 스케줄 스킬
        while self.manual_skill_index < len(self.manual_skill_casts):
            cast_time, skill_name = self.manual_skill_casts[self.manual_skill_index]
            if cast_time > current_time + eps:
                break
            self.manual_skill_index += 1
            if self._can_cast_skill(skill_name):
                events.append(self._cast_skill(skill_name, target, current_time))

        # 자동 스킬
        for skill_name in self.auto_skill_order:
            if not self.auto_skill_enabled.get(skill_name, False):
                continue
            if self._can_cast_skill(skill_name):
                events.append(self._cast_skill(skill_name, target, current_time))

        return events

    def get_one_hit_damage(self, target, time=0):
        """평타 피해. 전투 시각만 남기고(플라즈마 만료가 `_combat_time` 을 읽는다) 나머지는 베이스에 맡긴다.

        E 평타당 쿨감은 `on_basic_attack` 한 곳에서만 한다. 여기 있던 0.5초 쿨감(2026-02-21 부터)이 2026-07-01 에 들어온
        `on_basic_attack` 과 겹쳐 평타당 1.0초가 줄던 것을 지웠다(사용자 승인 2026-12-15. 근거: DDragon 16.24.1 `KaisaE`
        툴팁 e4 = 0.5, CDragon bin `KaisaE.mEffectAmount[3]` = 0.5). 테스트 `tests/test_kaisa_skills.py`.
        """
        self._combat_time = time
        return super().get_one_hit_damage(target, time)


class Corki(Champion):
    # R 재충전 단축(평타 적중당) = R_REFUND_BASE × (1 + R_REFUND_CRIT_RATIO × 치명타 확률) — 2~6초.
    # CDragon corki bin `MissileBarrage`: CDReductionOnHit = 2, AttackRefund 계수 2.0 × mStat 8(치명타 확률).
    # 사용자 승인 2026-12-15.
    R_REFUND_BASE = 2.0
    R_REFUND_CRIT_RATIO = 2.0
    # E 방어력·마저 감소 지속 = 분사 시간 + 중첩 지속(CDragon corki bin `GGun`: SprayDuration 4,
    # ShredDuration 2, ShredCap 4, TicksPerSecond 4). 사용자 승인 2026-12-15.
    E_SPRAY_DURATION = 4.0
    E_SHRED_DURATION = 2.0

    def __init__(self, level=1, q_level=5, e_level=5, r_level=3, w_level=5):
        super().__init__(
            name="Corki",
            base_ad=52,
            base_as=0.644,
            as_ratio=0.644,
            as_growth=2.8,
            base_range=550,
            level=level,
            ad_growth=2.5,
        )

        # 기본 스탯 보관
        self.base_hp = 610
        self.hp_growth = 100
        self.base_hp_regen = 5.5
        self.hp_regen_growth = 0.55
        self.base_mana = 350
        self.mana_growth = 40
        # base_mp5/mp5_growth: Champion.mana_regen_per_sec가 읽는 이름 (Task 5 확정). [spec §3.5]
        self.base_mp5 = 7.4
        self.mp5_growth = 0.7
        self.base_armor = 27
        self.armor_growth = 4.5
        self.base_mr = 33
        self.mr_growth = 1.1

        # 스킬 레벨
        self.q_level = q_level
        self.w_level = w_level
        self.e_level = e_level
        self.r_level = r_level

        # 자동 시전
        self.auto_cast_q = True
        self.auto_cast_w = True
        self.auto_cast_e = True
        self.auto_cast_r = True

        # Q: 인광탄
        self.q_cd = [9.0, 8.5, 8.0, 7.5, 7.0]
        self.q_base = [60.0, 105.0, 150.0, 195.0, 240.0]

        # W: 발키리 (경로 트레일이 0.5초당 마법 피해, 2.5초 지속 = 최대 5틱)
        # 가정(Hypothesis): 단일 고정 대상이 트레일 전체(5틱)를 맞는다고 본다.
        self.w_cd = [20.0, 18.0, 16.0, 14.0, 12.0]
        self.w_tick_base = [30.0, 45.0, 60.0, 75.0, 90.0]
        self.w_tick_bonus_ad = 0.4
        self.w_tick_ap = 0.3
        self.w_ticks = 5

        # E: 개틀링 건
        self.e_cd = 12.0
        self.e_base = [80.0, 130.0, 180.0, 230.0, 280.0]
        self.e_shred = [12.0, 14.0, 16.0, 18.0, 20.0]
        self.e_debuff_target = None
        self.e_debuff_end_time = 0.0
        self.e_debuff_armor = 0.0
        self.e_debuff_mr = 0.0

        # R: 미사일 폭격
        self.r_charge_cd = 20.0
        self.r_cast_cd = 2.0
        self.r_base = [100.0, 190.0, 280.0]  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 90/170/250→100/190/280, 추가AD 0.85→0.9
        self.r_initial_delay = 1.5
        self.r_charges = 4
        self.r_max_charges = 4
        self.r_charge_remaining = None
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0, "r_cast": self.r_initial_delay}
        # 스킬 마나 비용 (Task 5 확정). [spec §3.5]
        # 랭크별로 바꿈(사용자 승인 2026-12-15): CDragon corki bin `mana` 배열(1랭크부터) = DDragon 16.24.1 `cost`.
        # Q 60~80, W 80~100, E 50~70, R 35 고정. 옛 값은 최대 랭크 고정(80/100/70)이었다 — 측정 영향 0%.
        self.mana_cost = {
            "q": [60.0, 65.0, 70.0, 75.0, 80.0][self.q_level - 1],
            "w": [80.0, 85.0, 90.0, 95.0, 100.0][self.w_level - 1],
            "e": [50.0, 55.0, 60.0, 65.0, 70.0][self.e_level - 1],
            "r": 35.0,
        }

        # 스킬 스케줄 상태
        self.manual_skill_casts = []
        self.manual_skill_index = 0
        self.auto_skill_enabled = {"e": True, "q": True, "w": True, "r": True}
        self.auto_skill_order = ["e", "q", "w", "r"]
        # 첫 4발을 강화-일반-일반-강화로 시작시키기 위해 2에서 시작
        self.r_missile_count = 2

    def _get_bonus_ad(self):
        return max(0.0, self.total_ad - self.base_attack_ad)

    def _cast_q(self, time):
        idx = self.q_level - 1
        damage = self.q_base[idx] + (1.25 * self._get_bonus_ad()) + (1.0 * self.total_ap)
        self.cooldowns_remaining["q"] = self.apply_haste_to_cooldown(self.q_cd[idx])
        self.cast_spell(time)
        return 0.0, damage

    def _cast_w(self, time):
        # 발키리 트레일: 0.5초당 [30~90] + 0.4 추가AD + 0.3 AP, 2.5초간 5틱.
        # 단일 고정 대상이 트레일 전체를 맞는다고 가정 → 한 번에 5틱 합산 마법 피해.
        idx = self.w_level - 1
        per_tick = self.w_tick_base[idx] + (self.w_tick_bonus_ad * self._get_bonus_ad()) + (self.w_tick_ap * self.total_ap)
        damage = per_tick * self.w_ticks
        self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.w_cd[idx])
        self.cast_spell(time)
        return 0.0, damage

    def _clear_e_debuff(self):
        if self.e_debuff_target is not None:
            self.e_debuff_target.armor += self.e_debuff_armor
            self.e_debuff_target.magic_resist += self.e_debuff_mr
        self.e_debuff_target = None
        self.e_debuff_end_time = 0.0
        self.e_debuff_armor = 0.0
        self.e_debuff_mr = 0.0

    def _cast_e(self, time, target):
        idx = self.e_level - 1
        damage = self.e_base[idx] + (2.4 * self._get_bonus_ad())
        shred = self.e_shred[idx]

        if self.e_debuff_target is not None:
            self._clear_e_debuff()

        target.armor = max(-99.0, target.armor - shred)
        target.magic_resist = max(-99.0, target.magic_resist - shred)
        self.e_debuff_target = target
        # 감소 지속 = 분사 4초 + 중첩 2초 = 시전부터 6초(사용자 승인 2026-12-15).
        # 라이브: 틱(초당 4회)마다 2초짜리 중첩을 걸고 다음 틱이 갱신 → 마지막 틱(4초) 뒤 2초까지 남는다.
        # [Hypothesis] 단순화: 중첩 램프(틱마다 ShredMax/ShredCap = 1/4씩, 4틱 ≈ 1초에 최대)는 모델하지 않고
        # 시전 즉시 최대치를 건다 — E 피해도 시전 시각에 한 번에 넣으므로 같은 가정이다. 고정 더미가
        # 분사 4초 내내 부채꼴 안에 있다고 본다.
        self.e_debuff_end_time = time + self.E_SPRAY_DURATION + self.E_SHRED_DURATION
        self.e_debuff_armor = shred
        self.e_debuff_mr = shred

        self.cooldowns_remaining["e"] = self.apply_haste_to_cooldown(self.e_cd)
        self.cast_spell(time)
        return damage, 0.0

    def _cast_r(self, time):
        if self.r_charges <= 0 or self.cooldowns_remaining["r_cast"] > 1e-9:
            return 0.0, 0.0

        idx = self.r_level - 1
        self.r_missile_count += 1
        is_big = (self.r_missile_count % 3 == 0)

        if is_big:
            damage = (self.r_base[idx] * 2.0) + (1.8 * self._get_bonus_ad())
        else:
            damage = self.r_base[idx] + (0.9 * self._get_bonus_ad())

        self.r_charges -= 1
        if self.r_charges < self.r_max_charges and self.r_charge_remaining is None:
            self.r_charge_remaining = self.apply_haste_to_cooldown(self.r_charge_cd)

        self.cooldowns_remaining["r_cast"] = self.apply_haste_to_cooldown(self.r_cast_cd)
        self.cast_spell(time)
        self.cast_ultimate(time)
        return damage, 0.0

    def _update_r_charges(self, delta_time):
        if self.r_charge_remaining is None:
            return
        self.r_charge_remaining -= delta_time
        while self.r_charges < self.r_max_charges and self.r_charge_remaining <= 1e-9:
            self.r_charges += 1
            if self.r_charges >= self.r_max_charges:
                self.r_charge_remaining = None
            else:
                self.r_charge_remaining += self.apply_haste_to_cooldown(self.r_charge_cd)

    def init_combat_state(self, skill_plan=None):
        super().init_combat_state(skill_plan)
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0, "r_cast": self.r_initial_delay}
        self.e_debuff_target = None
        self.e_debuff_end_time = 0.0
        self.e_debuff_armor = 0.0
        self.e_debuff_mr = 0.0
        self.r_charges = self.r_max_charges
        self.r_charge_remaining = None
        self.r_missile_count = 2

        plan = skill_plan or {}
        auto_cfg = plan.get("auto_cast", {})
        self.auto_skill_enabled = {
            "e": auto_cfg.get("e", self.auto_cast_e),
            "q": auto_cfg.get("q", self.auto_cast_q),
            "w": auto_cfg.get("w", self.auto_cast_w),
            "r": auto_cfg.get("r", self.auto_cast_r),
        }
        self.auto_skill_order = list(plan.get("auto_order", ["e", "q", "w", "r"]))
        self.manual_skill_casts = sorted(list(plan.get("manual_casts", [])), key=lambda x: x[0])
        self.manual_skill_index = 0

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)
        if delta_time > 0:
            for key in self.cooldowns_remaining:
                self.cooldowns_remaining[key] = max(0.0, self.cooldowns_remaining[key] - delta_time)

        if self.e_debuff_target is not None and current_time >= self.e_debuff_end_time:
            self._clear_e_debuff()

        self._update_r_charges(delta_time)

    def _can_cast_skill(self, skill_name):
        eps = 1e-9
        if not self.can_afford(self.mana_cost.get(skill_name, 0.0)):
            return False
        if skill_name == "r":
            return self.r_charges > 0 and self.cooldowns_remaining["r_cast"] <= eps
        if skill_name == "q":
            return self.cooldowns_remaining["q"] <= eps
        if skill_name == "w":
            return self.cooldowns_remaining["w"] <= eps
        if skill_name == "e":
            return self.cooldowns_remaining["e"] <= eps
        return False

    def _cast_skill(self, skill_name, target, time):
        self.spend_mana(self.mana_cost.get(skill_name, 0.0))
        if skill_name == "q":
            p, m = self._cast_q(time)
            return skill_name, p, m, True
        if skill_name == "w":
            p, m = self._cast_w(time)
            return skill_name, p, m, True
        if skill_name == "e":
            p, m = self._cast_e(time, target)
            return skill_name, p, m, True
        if skill_name == "r":
            p, m = self._cast_r(time)
            return skill_name, p, m, True
        return skill_name, 0.0, 0.0, False

    def get_time_to_next_skill_event(self, current_time):
        eps = 1e-9
        candidates = []

        if self.manual_skill_index < len(self.manual_skill_casts):
            next_manual_time, _ = self.manual_skill_casts[self.manual_skill_index]
            candidates.append(max(0.0, next_manual_time - current_time))

        if self.auto_skill_enabled.get("e", False):
            candidates.append(max(0.0, self.cooldowns_remaining["e"], self._afford_in(self.mana_cost.get("e", 0.0))))
        if self.auto_skill_enabled.get("q", False):
            candidates.append(max(0.0, self.cooldowns_remaining["q"], self._afford_in(self.mana_cost.get("q", 0.0))))
        if self.auto_skill_enabled.get("w", False):
            candidates.append(max(0.0, self.cooldowns_remaining["w"], self._afford_in(self.mana_cost.get("w", 0.0))))
        if self.auto_skill_enabled.get("r", False) and self.r_charges > 0:
            candidates.append(max(0.0, self.cooldowns_remaining["r_cast"], self._afford_in(self.mana_cost.get("r", 0.0))))

        valid = [dt for dt in candidates if dt >= -eps]
        if not valid:
            return float("inf")
        return max(0.0, min(valid))

    def get_time_to_next_state_event(self, current_time):
        candidates = []
        if self.r_charge_remaining is not None:
            candidates.append(max(0.0, self.r_charge_remaining))
        if self.e_debuff_target is not None:
            candidates.append(max(0.0, self.e_debuff_end_time - current_time))
        if not candidates:
            return float("inf")
        return min(candidates)

    def pop_due_skill_events(self, current_time, target):
        eps = 1e-9
        events = []

        while self.manual_skill_index < len(self.manual_skill_casts):
            cast_time, skill_name = self.manual_skill_casts[self.manual_skill_index]
            if cast_time > current_time + eps:
                break
            self.manual_skill_index += 1
            if self._can_cast_skill(skill_name):
                events.append(self._cast_skill(skill_name, target, current_time))

        for skill_name in self.auto_skill_order:
            if not self.auto_skill_enabled.get(skill_name, False):
                continue
            if self._can_cast_skill(skill_name):
                events.append(self._cast_skill(skill_name, target, current_time))

        return events

    def get_one_hit_damage(self, target, time=0):
        self._combat_time = time
        # 주문검 기록은 이번 평타에서 발동한 몫만 남도록 평타 직전에 비운다. 아이템은 발동할 때만
        # 기록하므로(같은 평타의 구인수 팬텀 히트·황혼 추가 적용 호출이 지우지 않는다) 발동 1회분이
        # 그대로 남고, 다음 평타로 넘어가 다시 더해지지도 않는다. 사용자 승인 2026-12-15.
        for item in self.inventory:
            if hasattr(item, "last_spellblade_damage"):
                item.last_spellblade_damage = 0.0
        p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit = super().get_one_hit_damage(target, time)

        # 패시브: 기본 공격/주문검 대미지의 20% 고정 피해
        spellblade_phys = 0.0
        for item in self.inventory:
            spellblade_phys += getattr(item, "last_spellblade_damage", 0.0)
        pt_base += 0.2 * (p_base + spellblade_phys)

        # R 충전시간 단축: 챔피언 대상 기본 공격 적중 시
        # 라이브 16.24: CDReductionOnHit(2) × (1 + 2.0 × 치명타 확률) = 2~6초
        # (CDragon corki bin `MissileBarrage.AttackRefund` — mStat 8 = 치명타 확률,
        #  LoL Wiki V26.14 "2 – 6 (based on critical strike chance)"). 사용자 승인 2026-12-15.
        # 옛 식 `2 + 2 × crit_damage_modifier` 는 치명타 피해 배수를 읽어 늘 약 6초였다.
        if self.r_charges < self.r_max_charges and self.r_charge_remaining is not None:
            reduction = self.R_REFUND_BASE * (1.0 + self.R_REFUND_CRIT_RATIO * self.crit_chance)
            self.r_charge_remaining = max(0.0, self.r_charge_remaining - reduction)
            self._update_r_charges(0.0)

        return p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit


class Ezreal(Champion):
    """이즈리얼 — 스킬샷 포크형 원딜. [Hypothesis 다수 — 스펙 §9 참조]

    모델: 평타 연속 + Q/W/E 쿨마다 시전(R 제외). 마나는 하드 바운드 자원(mana_cost 게이트, Q 마나 랭크별)이고
    마나무네 스택은 on_hit/on_skill_hit로 충전된다.
    - 패시브 Rising Spell Force[H]: 스킬 적중당 공속 +10%/스택, 최대 5, 6초(적중 시 갱신).
    - Q Mystic Shot[H]: 물리(비치명) base + 1.30*총AD + 0.4*AP. 적중 시 전 스킬 −1.5초.
      온힛 적용(Manamune/Muramana·룬=엔진 스킬경로; Kraken/BotRK/Guinsoo/Terminus/Nashor's/
      Wit's End=allow-list 로컬). 주문검은 장전만(다음 평타서 발동).
    - W Essence Flux[H]: 마법 base + 1.15*추가AD + 1.0*AP(단일 더미 즉시 기폭 단순화).
    - E Arcane Shift[H]: 마법 base + 0.6*추가AD + 0.75*AP.
    수치/가설 출처: docs/superpowers/specs/2026-06-24-ezreal-design.md
    """

    # Q 온힛 allow-list(이름 기준). Manamune(스킬경로)/주문검(평타)/에너자이즈드(평타) 제외.
    # 주의: Wit's End(`wit`)는 items_data 에 등록돼 있지만 이즈리얼 후보 풀에 없어 탐색에서는 나오지 않는다 — 풀에 넣으면 자동 적용.
    Q_ONHIT_ALLOW = {
        "Kraken Slayer", "Blade of the Ruined King", "Guinsoo's Rageblade",
        "Terminus", "Nashor's Tooth", "Wit's End",
    }

    def __init__(self, level=1, q_level=5, w_level=5, e_level=5, r_level=3):
        super().__init__(
            name="Ezreal", base_ad=60, base_as=0.625, as_ratio=0.625,
            as_growth=2.5, base_range=550, level=level, ad_growth=3.75,
        )
        # 보관(비-DPS): 미래 1대1 모델용
        self.base_hp = 600; self.hp_growth = 102
        self.base_mana = 375; self.mana_growth = 70
        # base_mp5/mp5_growth: Champion.mana_regen_per_sec가 읽는 이름 (Task 5 확정). [spec §3.5]
        self.base_mp5 = 8.5; self.mp5_growth = 1.0
        self.base_armor = 24; self.armor_growth = 4.2
        self.base_mr = 33; self.mr_growth = 1.1

        self.q_level = q_level; self.w_level = w_level
        self.e_level = e_level; self.r_level = r_level

        # 패시브 Rising Spell Force [H]
        self.spell_stacks = 0
        self.max_spell_stacks = 5
        self.spell_stack_as = 0.10        # 스택당 공속
        self.spell_stack_duration = 6.0
        self.stack_expire_time = 0.0
        self._stack_as_applied = 0.0      # 현재 bonus_as_percent에 반영된 패시브 공속(환원용)

        # Q/W/E 데이터 [H]
        self.q_cd = [5.5, 5.25, 5.0, 4.75, 4.5]
        self.q_base = [20.0, 45.0, 70.0, 95.0, 120.0]
        self.q_total_ad_ratio = 1.30
        self.q_ap_ratio = 0.4  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 0.15→0.4
        self.q_cd_refund = 1.5

        self.w_cd = [8.0, 8.0, 8.0, 8.0, 8.0]
        self.w_base = [80.0, 135.0, 190.0, 245.0, 300.0]
        self.w_bonus_ad_ratio = 1.15  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 1.0→1.15
        self.w_ap_ratio = 1.0  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 0.9→1.0

        self.e_cd = [26.0, 23.0, 20.0, 17.0, 14.0]
        self.e_base = [80.0, 130.0, 180.0, 230.0, 280.0]
        self.e_bonus_ad_ratio = 0.6
        self.e_ap_ratio = 0.75

        # 자동 시전(R 제외)
        self.auto_cast_q = True; self.auto_cast_w = True; self.auto_cast_e = True
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0}
        self.manual_skill_casts = []
        self.manual_skill_index = 0
        self.auto_skill_enabled = {"q": True, "w": True, "e": True}
        self.auto_skill_order = ["q", "w", "e"]
        # 스킬 마나 비용 (Task 5 확정, R 미모델). [spec §3.5]
        # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): Q 마나 40 고정 → 랭크별 31/34/37/40/43
        self.mana_cost = {"q": [28.0, 31.0, 34.0, 37.0, 40.0][self.q_level - 1], "w": 50.0, "e": 70.0}  # 라이브 값(DDragon 16.24.1 cost). 12-13 반영 때 bin mana 배열을 한 칸 밀어 읽은 것을 2026-12-15 되돌림(사용자 승인)

    # ---- 추가AD(W/E 계수용) ----
    def _bonus_ad(self):
        """아이템+동적(마나무네 경탄 등) 추가 AD = total_ad - 현재레벨 기본 AD."""
        return max(0.0, self.total_ad - self.base_attack_ad)

    # ---- 패시브 스택 ----
    def _sync_stack_as(self):
        """현재 스택 수에 맞춰 bonus_as_percent 보정(이전 적용분 환원 후 재적용). [H 패시브 모델]"""
        target_as = self.spell_stacks * self.spell_stack_as
        delta = target_as - self._stack_as_applied
        if delta != 0.0:
            self.bonus_as_percent += delta
            self._stack_as_applied = target_as

    def _add_spell_stack(self, time):
        """스킬 적중 1회 → 스택 +1(캡), 만료시간 갱신, 공속 반영. [H]"""
        self.spell_stacks = min(self.max_spell_stacks, self.spell_stacks + 1)
        self.stack_expire_time = time + self.spell_stack_duration
        self._sync_stack_as()

    def _expire_stacks_if_due(self, time):
        """만료시간 경과 시 스택 0 + 공속 환원(패시브 6초 만료 가정). [H]"""
        if self.spell_stacks > 0 and time >= self.stack_expire_time:
            self.spell_stacks = 0
            self._sync_stack_as()

    # ---- 이벤트 인터페이스 ----
    def init_combat_state(self, skill_plan=None):
        super().init_combat_state(skill_plan)
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0}
        # 패시브 초기화(이전 전투 잔여 공속 환원)
        self.spell_stacks = 0
        self.stack_expire_time = 0.0
        self._sync_stack_as()  # _stack_as_applied 만큼 환원
        self._stack_as_applied = 0.0

        plan = skill_plan or {}
        auto_cfg = plan.get("auto_cast", {})
        self.auto_skill_enabled = {
            "q": auto_cfg.get("q", self.auto_cast_q),
            "w": auto_cfg.get("w", self.auto_cast_w),
            "e": auto_cfg.get("e", self.auto_cast_e),
        }
        self.auto_skill_order = list(plan.get("auto_order", ["q", "w", "e"]))
        self.manual_skill_casts = sorted(list(plan.get("manual_casts", [])), key=lambda x: x[0])
        self.manual_skill_index = 0

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)
        if delta_time > 0:
            for k in self.cooldowns_remaining:
                self.cooldowns_remaining[k] = max(0.0, self.cooldowns_remaining[k] - delta_time)
        self._expire_stacks_if_due(current_time)

    def get_time_to_next_state_event(self, current_time):
        if self.spell_stacks > 0:
            return max(0.0, self.stack_expire_time - current_time)
        return float("inf")

    def _can_cast(self, name):
        if not self.can_afford(self.mana_cost.get(name, 0.0)):
            return False
        return self.cooldowns_remaining.get(name, float("inf")) <= 1e-9

    def get_time_to_next_skill_event(self, current_time):
        eps = 1e-9
        candidates = []
        if self.manual_skill_index < len(self.manual_skill_casts):
            t, _ = self.manual_skill_casts[self.manual_skill_index]
            candidates.append(max(0.0, t - current_time))
        for name, enabled in self.auto_skill_enabled.items():
            if enabled:
                candidates.append(max(0.0, self.cooldowns_remaining.get(name, float("inf")),
                                      self._afford_in(self.mana_cost.get(name, 0.0))))
        valid = [dt for dt in candidates if dt >= -eps]
        return max(0.0, min(valid)) if valid else float("inf")

    def pop_due_skill_events(self, current_time, target):
        eps = 1e-9
        events = []
        while self.manual_skill_index < len(self.manual_skill_casts):
            t, name = self.manual_skill_casts[self.manual_skill_index]
            if t > current_time + eps:
                break
            self.manual_skill_index += 1
            if self._can_cast(name):
                events.append(self._cast_skill(name, target, current_time))
        for name in self.auto_skill_order:
            if self.auto_skill_enabled.get(name, False) and self._can_cast(name):
                events.append(self._cast_skill(name, target, current_time))
        return events

    def _cast_skill(self, name, target, time):
        self.spend_mana(self.mana_cost.get(name, 0.0))
        if name == "q":
            p, m = self._cast_q(target, time)
            return ("q", p, m, True)
        if name == "w":
            p, m = self._cast_w(time)
            return ("w", p, m, True)
        if name == "e":
            p, m = self._cast_e(time)
            return ("e", p, m, True)
        return (name, 0.0, 0.0, False)

    def _assemble_q_onhit(self, target):
        """Q에 적용할 평타 온힛 중 allow-list 아이템만 합산. [Hypothesis H-EZ-6]

        - Manamune/Muramana: 엔진 스킬경로(on_skill_hit)가 처리 → 여기서 제외(이중계산 방지).
        - 주문검/에너자이즈드: Q서 미적용(주문검은 _cast_q의 cast_spell로 장전만).
        - proc_count(구인수 팬텀히트)는 평타 경로와 동일하게 allow-list 번들 전체에 적용.
        - 현 allow-list 아이템은 고정(true) 온힛이 없어 (phys,magic)만 합산(검증됨).
        반환: (phys, magic)
        """
        def bundle_once():
            p = 0.0; m = 0.0
            for item in self.inventory:
                if item.name in self.Q_ONHIT_ALLOW:
                    ip, im, _t_base, _t_onhit = item.on_hit(target, self)
                    p += ip; m += im
            return p, m

        proc = 1
        for item in self.inventory:
            if item.name in self.Q_ONHIT_ALLOW and hasattr(item, "get_onhit_proc_count"):
                proc = max(proc, item.get_onhit_proc_count(self))

        phys = 0.0; magic = 0.0
        for _ in range(proc):
            bp, bm = bundle_once()
            phys += bp; magic += bm
        return phys, magic

    def _cast_q(self, target, time):
        """Q Mystic Shot. 물리(비치명) + allow-list 온힛. 적중 시 전 스킬 −1.5초. [H]

        반환: (phys, magic). Manamune/Muramana·룬 스킬훅은 엔진 스킬경로가 자동 처리.
        """
        self._combat_time = time
        idx = self.q_level - 1
        q_phys = self.q_base[idx] + (self.q_total_ad_ratio * self.total_ad) + (self.q_ap_ratio * self.total_ap)

        # allow-list 온힛(주문검/Manamune 제외)
        onhit_p, onhit_m = self._assemble_q_onhit(target)

        # 자기 쿨 설정 후, 적중 쿨 환급(−1.5초)을 전 스킬에 적용(자기 포함)
        self.cooldowns_remaining["q"] = self.apply_haste_to_cooldown(self.q_cd[idx])
        for k in self.cooldowns_remaining:
            self.cooldowns_remaining[k] = max(0.0, self.cooldowns_remaining[k] - self.q_cd_refund)

        # 주문검 장전(다음 평타서 발동)
        self.cast_spell(time)
        # 패시브 스택
        self._add_spell_stack(time)

        return q_phys + onhit_p, onhit_m

    def _cast_w(self, time):
        """W Essence Flux — 단일 더미 즉시 기폭 단순화. 마법. [H]"""
        self._combat_time = time
        idx = self.w_level - 1
        magic = self.w_base[idx] + (self.w_bonus_ad_ratio * self._bonus_ad()) + (self.w_ap_ratio * self.total_ap)
        self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.w_cd[idx])
        self.cast_spell(time)      # 주문검 장전
        self._add_spell_stack(time)
        return 0.0, magic

    def _cast_e(self, time):
        """E Arcane Shift — 순간이동 후 마법 볼트. [H]"""
        self._combat_time = time
        idx = self.e_level - 1
        magic = self.e_base[idx] + (self.e_bonus_ad_ratio * self._bonus_ad()) + (self.e_ap_ratio * self.total_ap)
        self.cooldowns_remaining["e"] = self.apply_haste_to_cooldown(self.e_cd[idx])
        self.cast_spell(time)      # 주문검 장전
        self._add_spell_stack(time)
        return 0.0, magic

    def get_one_hit_damage(self, target, time=0):
        # 평타 시점에 패시브 만료 동기화 후 부모 평타 로직(치명/주문검발동/온힛/증폭).
        self._expire_stacks_if_due(time)
        return super().get_one_hit_damage(target, time)


class CogMaw(Champion):
    """Kog'Maw — 온힛 %최대체력(W)·공속(Q패시브) 평타 캐리 + Q/E/R 마법. [Hypothesis 다수 — 스펙 §4]

    풀킷: 평타 + W(쿨관리 버프: 활성 중 평타가 %최대체력 마법 온힛) + Q(패시브 공속 + 액티브 넛지·방/마저 %감소)
    + E(마법 넛지) + R(잃은체력 연속배율 + 마나 램프). 마나는 Phase 0 엔진으로 하드 바운드.
    수치 출처: spec §4.1 (LoL Wiki+DDragon+Meraki+나무위키 4소스).
    """

    def __init__(self, level=1, q_level=5, w_level=5, e_level=5, r_level=3):
        super().__init__(
            name="Kog'Maw", base_ad=61, base_as=0.665, as_ratio=0.665,
            as_growth=2.65, base_range=500, level=level, ad_growth=3.1,  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 3.11→3.1
        )
        # 보관(비-DPS): 미래 1대1 모델용
        self.base_range = 500
        self.base_hp = 635; self.hp_growth = 99
        self.base_armor = 24; self.armor_growth = 4.45
        self.base_mr = 33; self.mr_growth = 1.1
        # 마나 (spec §3.5/§4.1). base_mp5/mp5_growth = Champion.mana_regen_per_sec가 읽는 이름.
        self.base_mana = 325; self.mana_growth = 40
        self.base_mp5 = 8.75; self.mp5_growth = 0.7

        self.q_level = q_level; self.w_level = w_level
        self.e_level = e_level; self.r_level = r_level

        # Q 패시브 공속 [H-KOG-3]: 상수(시전 시 순간해제 무시). 생성 시 1회 반영.
        self.q_passive_as = [0.05, 0.10, 0.15, 0.20, 0.25]
        self.bonus_as_percent += self.q_passive_as[self.q_level - 1]

        # 스킬 마나비용 (spec §3.5). R은 동적(스택)이라 _r_mana_cost()로 계산.
        self.mana_cost = {"q": 40.0, "w": 40.0, "e": 0.0, "r": 0.0}
        self.e_mana = [40.0, 55.0, 70.0, 85.0, 100.0]  # 라이브 값(DDragon 16.24.1 cost). 12-13 반영 때 bin mana 배열을 한 칸 밀어 읽은 것을 2026-12-15 되돌림(사용자 승인)
        self.mana_cost["e"] = self.e_mana[self.e_level - 1]

        # 이벤트/버프 상태 (Task 2~4에서 채움)
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0, "r": 0.0}
        self.manual_skill_casts = []
        self.manual_skill_index = 0
        self.auto_skill_enabled = {"q": True, "w": True, "e": True, "r": True}
        self.auto_skill_order = ["w", "q", "e", "r"]

        # Q 액티브 데이터 [H-KOG-4]
        self.q_base = [80.0, 125.0, 170.0, 215.0, 260.0]   # +0.9 AP
        self.q_shred_pct = [0.16, 0.20, 0.24, 0.28, 0.32]  # 방어력+마저 % 감소, 4초
        self.q_shred_dur = 4.0
        # E 데이터 [H-KOG-4]
        self.e_base = [70.0, 110.0, 150.0, 190.0, 230.0]   # +0.65 AP

        # R 데이터 [H-KOG-5]
        self.r_base = [100.0, 140.0, 180.0]
        self.r_ap = [0.35, 0.40, 0.45]
        self.r_bonus_ad = 0.75
        self.r_cd = [2.0, 1.5, 1.0]
        self.r_mana_base = 40.0
        self.r_mana_step = 40.0
        self.r_mana_max_stacks = 9
        self.r_stack_window = 8.0

    # W 데이터 [H-KOG-2]
    W_PCT = [0.03, 0.0375, 0.045, 0.0525, 0.06]   # 랭크별 최대체력 비율
    W_DURATION = 8.0
    W_CD = 17.0

    def get_champion_onhit(self, target):
        """W 활성 중 평타 온힛: 대상 최대체력 비례 마법(+AP). [H-KOG-2]

        구인수 proc_count·mod_factor·Shadowflame 증폭은 부모 get_one_hit_damage가 처리.
        """
        if not getattr(self, "w_active", False):
            return 0, 0
        idx = self.w_level - 1
        pct = self.W_PCT[idx] + 0.00015 * self.total_ap   # 100AP당 +1.5%
        w_magic = pct * target.max_hp
        # [H-C44-KOGW-BUG-1] 인게임 일시적 버그(사용자 확인 2026-07-06): C44 '확대' 증폭이
        # 코그모 W 온힛에만 적용됨(룬·일반 온힛 미적용). 라이엇 픽스 시 이 블록 제거.
        for it in self.inventory:
            if getattr(it, "name", "") == "Hextech Scope C44":
                w_magic *= (1.0 + it.get_damage_modifier(target, self))
        return 0, w_magic

    def init_combat_state(self, skill_plan=None):
        super().init_combat_state(skill_plan)   # _combat_time=0, current_mana=total_mana
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0, "r": 0.0}
        self.w_active = False
        self.w_end_time = 0.0
        # Q 셔레드 상태 (Task 3)
        self.shred_target = None
        self.shred_end_time = 0.0
        self.shred_armor = 0.0
        self.shred_mr = 0.0
        # R 스택 상태 [H-KOG-5]
        self.r_stacks = 0
        self.r_last_cast_time = -999.0
        plan = skill_plan or {}
        auto_cfg = plan.get("auto_cast", {})
        # Q/W/E/R 기본 활성 (R 구현 완료)
        _defaults = {"q": True, "w": True, "e": True, "r": True}
        self.auto_skill_enabled = {k: auto_cfg.get(k, _defaults[k]) for k in ("q", "w", "e", "r")}
        self.auto_skill_order = list(plan.get("auto_order", ["w", "q", "e", "r"]))
        self.manual_skill_casts = sorted(list(plan.get("manual_casts", [])), key=lambda x: x[0])
        self.manual_skill_index = 0

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)   # regen
        if delta_time > 0:
            for k in self.cooldowns_remaining:
                self.cooldowns_remaining[k] = max(0.0, self.cooldowns_remaining[k] - delta_time)
        if self.w_active and current_time >= self.w_end_time:
            self.w_active = False
        if self.shred_target is not None and current_time >= self.shred_end_time:
            self._clear_shred()
        # R 스택 감쇠: 마지막 R 시전 후 8초 경과 시 리셋 [H-KOG-5]
        if self.r_stacks > 0 and current_time - self.r_last_cast_time >= self.r_stack_window:
            self.r_stacks = 0

    def get_time_to_next_state_event(self, current_time):
        cands = []
        if getattr(self, "w_active", False):
            cands.append(max(0.0, self.w_end_time - current_time))
        if getattr(self, "shred_target", None) is not None:
            cands.append(max(0.0, self.shred_end_time - current_time))
        return min(cands) if cands else float("inf")

    def _can_cast_skill(self, name):
        eps = 1e-9
        if self.cooldowns_remaining.get(name, float("inf")) > eps:
            return False
        if name == "w" and getattr(self, "w_active", False):
            return False
        if not self.can_afford(self._cost(name)):
            return False
        return True

    def _cost(self, name):
        """현재 마나비용. R은 스택 램프(40 + 40*stacks, ≤400). [H-KOG-5]"""
        if name == "r":
            stacks = min(self.r_mana_max_stacks, max(0, self.r_stacks))
            return self.r_mana_base + self.r_mana_step * stacks
        return self.mana_cost.get(name, 0.0)

    def get_time_to_next_skill_event(self, current_time):
        eps = 1e-9
        cands = []
        if self.manual_skill_index < len(self.manual_skill_casts):
            t, _ = self.manual_skill_casts[self.manual_skill_index]
            cands.append(max(0.0, t - current_time))
        for name, enabled in self.auto_skill_enabled.items():
            if not enabled:
                continue
            if name == "w" and getattr(self, "w_active", False):
                continue
            cd = self.cooldowns_remaining.get(name, float("inf"))
            cands.append(max(0.0, cd, self._afford_in(self._cost(name))))
        valid = [d for d in cands if d >= -eps]
        return max(0.0, min(valid)) if valid else float("inf")

    def pop_due_skill_events(self, current_time, target):
        eps = 1e-9
        events = []
        while self.manual_skill_index < len(self.manual_skill_casts):
            t, name = self.manual_skill_casts[self.manual_skill_index]
            if t > current_time + eps:
                break
            self.manual_skill_index += 1
            if self._can_cast_skill(name):
                events.append(self._cast_skill(name, target, current_time))
        for name in self.auto_skill_order:
            if self.auto_skill_enabled.get(name, False) and self._can_cast_skill(name):
                events.append(self._cast_skill(name, target, current_time))
        return events

    def _cast_skill(self, name, target, time):
        self._combat_time = time
        self.spend_mana(self._cost(name))
        if name == "w":
            self._cast_w(time)
            return ("w", 0.0, 0.0, False)   # 버프 — 직접피해 없음
        if name == "q":
            p, m = self._cast_q(target, time)
            return ("q", p, m, True)
        if name == "e":
            p, m = self._cast_e(time)
            return ("e", p, m, True)
        if name == "r":
            p, m = self._cast_r(target, time)
            self.r_stacks = min(self.r_mana_max_stacks, self.r_stacks + 1)
            self.r_last_cast_time = time
            return ("r", p, m, True)
        return (name, 0.0, 0.0, False)

    def _cast_w(self, time):
        """W 활성: 8초 버프 + 쿨 17s(스킬가속). 마나는 _cast_skill이 차감. [H-KOG-2]"""
        self.w_active = True
        self.w_end_time = time + self.W_DURATION
        self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.W_CD)
        self.cast_spell(time)

    def on_basic_attack(self, time):
        """나보리 신속검: 평타마다 기본스킬(Q/W/E) 남은 쿨 ×(1-cdr). 궁(R)은 기본스킬 아님 → 제외.
        평타당 1회(엔진이 호출) — on_hit 이 아니라 여기서 처리해야 구인수 proc_count 에 안 곱해진다. [H-NAVORI-1]"""
        factor = 1.0
        for it in self.inventory:
            if getattr(it, "is_navori", False):
                factor *= (1.0 - getattr(it, "ability_cdr_per_attack", 0.0))
        if factor < 1.0:
            for k in ("q", "w", "e"):
                self.cooldowns_remaining[k] *= factor

    def _clear_shred(self):
        if self.shred_target is not None:
            self.shred_target.armor += self.shred_armor
            self.shred_target.magic_resist += self.shred_mr
        self.shred_target = None; self.shred_end_time = 0.0
        self.shred_armor = 0.0; self.shred_mr = 0.0

    def _cast_q(self, target, time):
        """Q 액티브: 마법 넛지 + 방어력·마저 %감소 디버프(감소→관통 순서). [H-KOG-4]"""
        idx = self.q_level - 1
        q_magic = self.q_base[idx] + 0.9 * self.total_ap
        # 셔레드: 기존 디버프 복원 후 재적용(중첩 금지)
        if self.shred_target is not None:
            self._clear_shred()
        pct = self.q_shred_pct[idx]
        d_arm = target.armor * pct
        d_mr = target.magic_resist * pct
        target.armor -= d_arm
        target.magic_resist -= d_mr
        self.shred_target = target; self.shred_end_time = time + self.q_shred_dur
        self.shred_armor = d_arm; self.shred_mr = d_mr
        self.cooldowns_remaining["q"] = self.apply_haste_to_cooldown(7.0)
        self.cast_spell(time)
        return 0.0, q_magic

    def _cast_e(self, time):
        """E 공허진흙: 마법 넛지. [H-KOG-4]"""
        idx = self.e_level - 1
        e_magic = self.e_base[idx] + 0.65 * self.total_ap
        self.cooldowns_remaining["e"] = self.apply_haste_to_cooldown(12.0)
        self.cast_spell(time)
        return 0.0, e_magic

    def _cast_r(self, target, time):
        """R: (base + 0.75·추가AD + apMin·AP) × 잃은체력 배율. [H-KOG-5]

        배율: 대상 HP≤40% → 2.0, 그 외 1 + (5/6)·잃은체력비율(40%HP서 1.5 도달).
        """
        idx = self.r_level - 1
        bonus_ad = max(0.0, self.total_ad - self.base_attack_ad)
        base = self.r_base[idx] + self.r_bonus_ad * bonus_ad + self.r_ap[idx] * self.total_ap
        hp_ratio = target.current_hp / target.max_hp if target.max_hp > 0 else 1.0
        if hp_ratio <= 0.40:
            mult = 2.0
        else:
            mult = 1.0 + (5.0 / 6.0) * (1.0 - hp_ratio)
        self.cooldowns_remaining["r"] = self.apply_haste_to_cooldown(self.r_cd[idx])
        self.cast_spell(time); self.cast_ultimate(time)
        return 0.0, base * mult


class Vayne(Champion):
    """Vayne — 물리 온힛/크리 하이퍼캐리. W 은화살(3타마다 %최대체력 고정피해) +
    Q 구르기(다음 평타 총AD% 강화·평타리셋) + R 결전(고정 추가AD·Q쿨감). [Hypothesis 다수 — spec §9]

    수치 출처: spec §3 (원본 game bin + LoL Wiki + DDragon 교차검증, patch 16.13).
    - AD growth 2.35 는 bin+Wiki(DDragon raw=0 은 데이터 버그 → 배제).
    """

    # W 은화살 [H-VAYNE-W]: 3번째 연속 타격마다 max(floor, %최대체력) 고정피해.
    W_PCT = [0.04, 0.055, 0.07, 0.085, 0.10]      # 최대체력 비율(랭크1~5)  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 6~10%→4~10%
    W_FLOOR = [40.0, 55.0, 70.0, 85.0, 100.0]     # 최소 고정피해(랭크1~5)  16.24: 50~110→40~100

    # Q 구르기 [H-VAYNE-Q]: 다음 평타 추가 물리 = (총AD × ratio(랭크1~5) + AP × 0.5) × 대미지증가.
    # 추가딜에는 치명타·C44 가 붙지 않는다(사용자 확인 2026-07-14 — 그 전 스펙의 "치명 자연반영"은 폐기).
    Q_AD_RATIO = [0.85, 0.95, 1.05, 1.15, 1.25]  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 75~115%→85~125% 총AD, + AP 0.5
    Q_AP_RATIO = 0.5
    Q_CD = [6.0, 5.0, 4.0, 3.0, 2.0]
    Q_MANA = 30.0
    # Q 시전 시간 [H-VAYNE-Q-CAST-1] (사용자 확정 2026-07-20):
    # 오픈 필드(q_wall_reset=False)에서는 시전 시간 = 순수 손실 (가산형 cast_delay_pending).
    # 벽 붙었을 때(q_wall_reset=True)는 시전 시간이 텀블 반동 캔슬로 소멸 → 미반영.
    Q_CAST_TIME = 0.25
    Q_RECENT_ATTACK_WINDOW = 0.10
    # R 중 Q 은신을 끝까지 유지한 뒤 공격하는 DPS 시나리오(사용자 확정 2026-07-25).
    Q_STEALTH_ATTACK_DELAY = 1.0

    # R 결전 [H-VAYNE-R]: 고정 추가AD·지속·Q쿨감%(랭크1~3).
    R_BONUS_AD = [35.0, 50.0, 65.0]
    R_DURATION = [8.0, 10.0, 12.0]
    R_Q_CDR = [0.30, 0.40, 0.50]
    R_CD = [100.0, 85.0, 70.0]
    R_MANA = 80.0

    def __init__(self, level=1, q_level=5, w_level=5, e_level=1, r_level=3,
                 q_wall_reset=False, q_first_wall_reset_only=False):
        super().__init__(
            # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 공속계수 0.658→0.67, 공속성장 3.3→2.8, 체력 550→580, 체력성장 103→98
            name="Vayne", base_ad=60, base_as=0.658, as_ratio=0.67,
            as_growth=2.8, base_range=550, level=level, ad_growth=2.35,
        )
        # 보관(비-DPS): 미래 1대1 모델용
        self.base_hp = 580; self.hp_growth = 98
        self.base_armor = 23; self.armor_growth = 4.6
        self.base_mr = 33; self.mr_growth = 1.1
        # 마나 (spec §3.1). base_mp5/mp5_growth = Champion.mana_regen_per_sec 가 읽는 이름.
        self.base_mana = 232.0; self.mana_growth = 35.0
        self.base_mp5 = 7.0; self.mp5_growth = 0.4

        self.q_level = q_level; self.w_level = w_level
        self.e_level = e_level; self.r_level = r_level

        self.mana_cost = {"q": self.Q_MANA, "r": self.R_MANA}

        # Q 평타 리셋 옵션 (사용자 확정 2026-07-20 [H-VAYNE-Q-WALL-1]):
        # 실 인게임에서 Q 는 오픈 필드에서 평타 리셋 안 됨 — 벽에 붙어 텀블(Q 후 반동 짧음)한
        # 경우에만 평타 캔슬 가능. 기본 False (오픈 필드 = 실전 팀파이트/킬 시나리오).
        # True 시 벽 상황 재현 — Q 시전 후 다음 평타 간격 ANIM_CANCEL_CLIP(0.33s) 상한 클리핑.
        self.q_wall_reset = q_wall_reset
        # DPS 기본 시나리오: 첫 Q에서만 벽 평캔 0.33초 1회.
        self.q_first_wall_reset_only = q_first_wall_reset_only
        self.q_first_wall_reset_consumed = False

        # 상태 (init_combat_state 에서 리셋)
        self.sb_stacks = 0
        self.q_empowered = False
        self.q_reset_pending = False
        self.r_active = False
        self.r_end_time = 0.0
        self._r_bonus_applied = 0.0
        self.cooldowns_remaining = {"q": 0.0, "r": 0.0}
        self.manual_skill_casts = []
        self.manual_skill_index = 0
        self.auto_skill_enabled = {"q": True, "r": False}
        self.auto_skill_order = ["q"]
        self.last_basic_attack_time = None
        self.q_wait_for_basic_attack = False
        self.q_cast_after_basic_attack = False

    # ---- W 은화살 (+ Q 강화 훅): get_one_hit_damage 오버라이드 ----
    def get_one_hit_damage(self, target, time=0):
        p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit = super().get_one_hit_damage(target, time)

        # Q 강화 평타: 다음 평타에 총AD × ratio 물리 추가. 실 LoL:
        #   - **크리 미반영** (평타 본체는 크리 O, Q 추가딜은 크리 X).
        #   - **C44 미증폭** (사용자 확인 2026-07-14: C44 는 오로지 기본 평타 대미지에만 적용,
        #     W 은화살·Q 추가딜은 미적용). → mod_factor(대미지증가; PtA/CutDown/거인학살자) 만 적용.
        # 온힛은 미증폭(강화평타도 온힛 1회). [H-VAYNE-Q]
        if self.q_empowered:
            self.q_empowered = False
            ratio = self.Q_AD_RATIO[self.q_level - 1]
            # 16.24: AP 0.5 계수 추가. 물리 피해로 들어가는 것으로 본다(Q 추가 피해 전체가 물리) [Hypothesis].
            p_base += (self.total_ad * ratio + self.Q_AP_RATIO * self.total_ap) * self._last_damage_amp

        # W 은화살: 3번째 타격마다 고정피해 = max(floor, %maxHP). 대미지증가로 증폭·경감(방/마저) 우회.
        # 스택은 이번 평타의 총 온힛 적용 횟수(_last_onhit_applications)만큼 소비 — 구인수 팬텀히트가
        # 스택을 가속하지만(예: 풀스택 후 3평마다 apps=2) 버스트 자체는 stack==3 도달 시점에만 1회 발동해
        # 3번째 히트 대미지가 구인수로 2배가 되진 않는다. 예시(풀스택 뒤 sb=0 시작):
        # 평(1) 평(2) 평(3버스트→1) 평(2) 평(3버스트) 평(1,2) 평(3버스트→1) ... [H-VAYNE-W][H-VAYNE-W-GUI]
        idx = self.w_level - 1
        for _ in range(self._last_onhit_applications):
            self.sb_stacks += 1
            if self.sb_stacks >= 3:
                self.sb_stacks = 0
                sb = max(self.W_FLOOR[idx], self.W_PCT[idx] * target.max_hp)
                pt_onhit += sb * self._last_damage_amp

        # 기본 공격은 은신을 해제한다. 아이템 온힛은 super() 안에서 이 값을 먼저 읽어
        # 밤의 추적자를 판정하므로, 현재 공격까지는 직전 R+Q 비노출 시간이 유효하다.
        self.unseen_since = None
        return p_base, m_base, p_onhit, m_onhit, pt_base, pt_onhit

    def get_attack_interval(self):
        # q_wall_reset=True의 기존 매 Q 벽캔 재현 옵션. DPS 기본 시나리오는
        # _cast_q에서 엔진의 현재 평타 타이머를 직접 덮어쓰므로 이 경로를 사용하지 않는다.
        if self.q_reset_pending:
            self.q_reset_pending = False
            if self.q_wall_reset:
                return min(super().get_attack_interval(), ANIM_CANCEL_CLIP)
        return super().get_attack_interval()

    # ---- 엔진 주도 이벤트 인터페이스 (CogMaw 미러) ----
    def init_combat_state(self, skill_plan=None):
        super().init_combat_state(skill_plan)   # _combat_time=0, current_mana=total_mana
        self.sb_stacks = 0
        self.q_empowered = False
        self.q_reset_pending = False
        self.q_first_wall_reset_consumed = False
        self.last_basic_attack_time = None
        self.q_wait_for_basic_attack = False
        self.q_cast_after_basic_attack = False
        # R 버프 리셋(이전 전투 잔여 bonus_ad 원복)
        if self._r_bonus_applied:
            self.bonus_ad -= self._r_bonus_applied
            self._r_bonus_applied = 0.0
        self.r_active = False
        self.r_end_time = 0.0
        self.cooldowns_remaining = {"q": 0.0, "r": 0.0}
        plan = skill_plan or {}
        auto_cfg = plan.get("auto_cast", {})
        _defaults = {"q": True, "r": False}   # Q 오토 기본 활성(R 은 매뉴얼 t=0)
        self.auto_skill_enabled = {k: auto_cfg.get(k, _defaults[k]) for k in ("q", "r")}
        self.auto_skill_order = list(plan.get("auto_order", ["q"]))
        self.manual_skill_casts = sorted(list(plan.get("manual_casts", [])), key=lambda x: x[0])
        self.manual_skill_index = 0

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)   # regen
        if delta_time > 0:
            for k in self.cooldowns_remaining:
                self.cooldowns_remaining[k] = max(0.0, self.cooldowns_remaining[k] - delta_time)
        # R 만료 → bonus_ad 원복 (Task 4 에서 유효)
        if self.r_active and current_time >= self.r_end_time:
            self.r_active = False
            if self._r_bonus_applied:
                self.bonus_ad -= self._r_bonus_applied
                self._r_bonus_applied = 0.0

    def get_time_to_next_state_event(self, current_time):
        if self.r_active:
            return max(0.0, self.r_end_time - current_time)
        return float("inf")

    def _q_cooldown(self):
        """Q 기본 쿨(스킬가속) × R 활성 시 (1 - CDR). [H-VAYNE-Q/R]"""
        cd = self.apply_haste_to_cooldown(self.Q_CD[self.q_level - 1])
        if self.r_active:
            cd *= (1.0 - self.R_Q_CDR[self.r_level - 1])
        return cd

    def _cost(self, name):
        return self.mana_cost.get(name, 0.0)

    def _can_cast_skill(self, name):
        eps = 1e-9
        if self.cooldowns_remaining.get(name, float("inf")) > eps:
            return False
        # Q 강화 평타를 아직 소비하지 않았다면 재시전하지 않는다. 기본 DPS 모드의
        # "Q 시전 → 0.25초 → 새 평타 타이머"에서 Q 쿨이 먼저 돌아와 타이머를
        # 무한 초기화하는 것을 막고, Q 1회당 강화 평타 1회를 보장한다.
        if name == "q" and self.q_empowered:
            return False
        if name == "r" and self.r_active:
            return False
        if not self.can_afford(self._cost(name)):
            return False
        return True

    def get_time_to_next_skill_event(self, current_time):
        eps = 1e-9
        cands = []
        if self.manual_skill_index < len(self.manual_skill_casts):
            t, _ = self.manual_skill_casts[self.manual_skill_index]
            cands.append(max(0.0, t - current_time))
        for name, enabled in self.auto_skill_enabled.items():
            if not enabled:
                continue
            # 강화 평타가 장전된 Q는 소비 전까지 다음 자동 시전 이벤트 후보에서 제외한다.
            # 그렇지 않으면 쿨다운 0인 Q가 빈 이벤트를 계속 만들어 평타 타이머가 진행하지 않는다.
            if name == "q" and self.q_empowered:
                continue
            if name == "q" and self.q_wait_for_basic_attack:
                continue
            if name == "r" and self.r_active:
                continue
            cd = self.cooldowns_remaining.get(name, float("inf"))
            cands.append(max(0.0, cd, self._afford_in(self._cost(name))))
        valid = [d for d in cands if d >= -eps]
        return max(0.0, min(valid)) if valid else float("inf")

    def pop_due_skill_events(self, current_time, target):
        eps = 1e-9
        events = []
        while self.manual_skill_index < len(self.manual_skill_casts):
            t, name = self.manual_skill_casts[self.manual_skill_index]
            if t > current_time + eps:
                break
            self.manual_skill_index += 1
            if self._can_cast_skill(name):
                events.append(self._cast_skill(name, target, current_time))
        for name in self.auto_skill_order:
            if not self.auto_skill_enabled.get(name, False) or not self._can_cast_skill(name):
                continue
            if name == "q" and not self.q_cast_after_basic_attack:
                elapsed = (
                    None if self.last_basic_attack_time is None
                    else current_time - self.last_basic_attack_time
                )
                # 첫 Q는 즉시 사용한다. 이후에는 쿨이 돌아온 시점이 직전 평타 0.1초
                # 이내일 때만 즉시 사용하고, 아니면 다음 일반 평타 직후로 미룬다.
                if elapsed is not None and elapsed > self.Q_RECENT_ATTACK_WINDOW:
                    self.q_wait_for_basic_attack = True
                    continue
            self.q_cast_after_basic_attack = False
            events.append(self._cast_skill(name, target, current_time))
        return events

    def on_basic_attack(self, time):
        """평타 시각을 기록하고, 대기 중인 자동 Q를 해당 평타 직후에 예약한다."""
        super().on_basic_attack(time)
        self.last_basic_attack_time = time
        if self.q_wait_for_basic_attack:
            self.q_wait_for_basic_attack = False
            self.q_cast_after_basic_attack = True

    def _cast_skill(self, name, target, time):
        self._combat_time = time
        self.spend_mana(self._cost(name))
        if name == "q":
            self._cast_q(time)
            return ("q", 0.0, 0.0, False)   # 무직접피해(강화는 다음 평타)
        if name == "r":
            self._cast_r(time)
            return ("r", 0.0, 0.0, False)   # 버프
        return (name, 0.0, 0.0, False)

    def _cast_q(self, time):
        """Q 강화/리셋을 장전하고 R 중이면 비노출 시작 시각(`unseen_since`)을 남긴다.

        DPS 기본 설정(q_first_wall_reset_only)은 비노출을 시전 0.25초 뒤부터 잡는다.
        저수준 모드의 R 중 Q 는 시전 시각부터 잡고 평타를 1초 막아 은신을 지킨다.
        R 밖 오픈 필드는 기존 Q_CAST_TIME을 가산하며, 마나는 _cast_skill에서 차감한다.
        """
        self.q_empowered = True
        self.q_reset_pending = True
        self.cooldowns_remaining["q"] = self._q_cooldown()
        if self.q_first_wall_reset_only:
            # DPS 기본 시나리오: 첫 Q만 벽 평캔 0.33초다. 이후 Q는 0.25초 시전이
            # 끝난 뒤 새 평타 타이머를 시작하므로, 시전 딜레이와 평타 간격을 모두 대기한다.
            delay = (
                ANIM_CANCEL_CLIP
                if not self.q_first_wall_reset_consumed
                else self.Q_CAST_TIME + super().get_attack_interval()
            )
            self.q_first_wall_reset_consumed = True
            self.attack_timer_override_pending = delay
            self.q_reset_pending = False
            # R 중 Q 의 비노출은 시전(돌진) 0.25초가 끝난 뒤 시작하고 다음 평타(윈드업)에서 끝난다
            # (사용자 확정 2026-12-15 — 실제 구르기는 시전 중이 아니라 시전 뒤에 투명해진다).
            # 따라서 비노출 시간 = 시전 뒤 평타까지의 시간이다.
            #  · 첫 Q(벽 평캔): 0.33 − 0.25 = 0.08초 → 밤의 추적자(그림자 검) 1초 조건 미충족.
            #  · 이후 Q: 평타 간격 그대로 → 간격이 1초 이상일 때만 발동.
            # 옛 코드는 시전 시각을 시작점으로 잡아 시전 0.25초가 비노출에 섞였고, 간격 0.75초 이상이면
            # R 중 Q 마다 발동했다(2026-12-14 조사: 1코어 그림자 검 단독·집공 2.57~8.79초에 6회).
            if self.r_active:
                self.unseen_since = time + self.Q_CAST_TIME
        elif self.r_active:
            self.unseen_since = time
            self.cast_lockout_until = max(self.cast_lockout_until, time + self.Q_STEALTH_ATTACK_DELAY)
        elif not self.q_wall_reset:
            # 오픈 필드: Q 시전 시간이 평타 사이 순수 손실 (캔슬 불가, 가산형)
            self.cast_delay_pending += self.Q_CAST_TIME
        self.cast_spell(time)

    def _cast_r(self, time):
        """R 결전(Task 4 에서 본체): 고정 추가AD + Q쿨감 활성, 지속 R_DURATION. 만료 시 원복."""
        idx = self.r_level - 1
        bonus = self.R_BONUS_AD[idx]
        self.bonus_ad += bonus
        self._r_bonus_applied = bonus
        self.r_active = True
        self.r_end_time = time + self.R_DURATION[idx]
        self.cooldowns_remaining["r"] = self.apply_haste_to_cooldown(self.R_CD[idx])
        self.cast_spell(time); self.cast_ultimate(time)


class Azir(Champion):
    """Azir — 모래 병사(W) 기본 공격 대체형 AP 지속 딜러. [Hypothesis 다수 — spec 2026-08-27 §9]

    풀킷: 병사 공격(평타 대체, 마법·온힛 67%(W_ONHIT_MULT)·추가 병사 25%) + W 충전/수명 이벤트 추적 + Q(마법 넛지, 쿨마다)
    + E(돌진 마법 넛지 + 병사 충전 +1) + R(t=0 1회 마법 버스트). 마나는 Phase 0 엔진으로 하드 바운드.
    수치 출처: spec §2 (나무위키 2026-08-27 + LoL Wiki V26.16 + CDragon bin 3소스 일치).

    베이스 대비 차이(전부 이 클래스 안에서만 처리 — 베이스/엔진 무수정):
      · get_one_hit_damage 완전 오버라이드: phys_base=0, magic_base=W 병사 피해 × (1+0.25(n−1)),
        아이템 온힛(내셔·리치베인) ×0.67, PtA 폭발 ×1.0, LT 온힛 ×0.67 (구조는 사용자 확정 2026-08-27, 0.5→0.67 은
        16.24 bin OnHitMultiplier·사용자 확인 2026-12-13).
      · 스킬 효과 훅 `_apply_spell_effects` — 병사 타격·Q·E·R·벨트 액티브마다 아이템 on_spell_effect 호출
        (루덴 즉시피해, 리안드리/어둠불꽃/악의 DoT 등록, 핏빛 저주 마저 감소, 지평선 증폭).
      · DoT 는 0.5s 틱 스킬 이벤트(is_skill_hit=True)로 방출 → 엔진이 마저 경감·누적. 스킬/DoT 에도
        대미지증폭(PtA/CutDown/리안드리 고난 등) 과 그림자불꽃(≤40%) 적용 [H-AZIR-8].
      · total_ap = (bonus_ap + Σ item.get_bonus_ap) × 라바돈 1.3 × 미드 퀘스트 1.08 × Π item.get_ap_multiplier.
    """

    # ── W 일어나라! (bin AzirW DataValues idx1..5) ───────────────────────────
    W_BASE = [50.0, 65.0, 80.0, 95.0, 110.0]
    W_AP = [0.35, 0.425, 0.50, 0.575, 0.65]
    W_LEVEL_BONUS_START = 10       # 레벨 10부터 +8/레벨 (lv18 = 72) — bin TotalDamage breakpoint
    W_LEVEL_BONUS_PER = 8.0
    W_ONHIT_MULT = 0.67            # bin OnHitMultiplier  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 0.5→0.67(사용자 확인)
    W_EXTRA_SOLDIER_RATIO = 0.25   # bin SubsequentDamageMod (2번째 병사부터 25%)
    W_DURATION = 10.0              # bin SoldierDuration
    W_RECHARGE = [12.0, 10.5, 9.0, 7.5, 6.0]   # bin mAmmoRechargeTime
    W_MAX_CHARGES = 2
    W_CD = 1.5
    W_MANA = [40.0, 35.0, 30.0, 25.0, 20.0]  # 라이브 값(DDragon 16.24.1 cost). 12-13 반영 때 bin mana 배열을 한 칸 밀어 읽은 것을 2026-12-15 되돌림(사용자 승인)
    W_CAST_TIME = 0.25
    # ── Q 사막의 맹습 ──
    Q_BASE = [75.0, 95.0, 115.0, 135.0, 155.0]
    Q_AP = [0.35, 0.40, 0.45, 0.50, 0.55]
    Q_CD = [14.0, 12.0, 10.0, 8.0, 6.0]
    Q_MANA = [70.0, 80.0, 90.0, 100.0, 110.0]  # 라이브 값(DDragon 16.24.1 cost). 12-13 반영 때 bin mana 배열을 한 칸 밀어 읽은 것을 2026-12-15 되돌림(사용자 승인)
    Q_CAST_TIME = 0.25
    # ── E 신기루 ──
    E_BASE = [70.0, 110.0, 150.0, 190.0, 230.0]
    E_AP = 0.60
    E_CD = [22.0, 20.5, 19.0, 17.5, 16.0]
    E_MANA = 60.0
    E_DASH_TIME = 0.3              # [H-AZIR-3] 돌진 중 평타 불가(흡수형)
    # ── R 황제의 진영 ──
    R_BASE = [200.0, 400.0, 600.0]
    R_AP = 0.75
    R_CD = [120.0, 105.0, 90.0]
    R_MANA = 100.0
    R_CAST_TIME = 0.5
    # ── 룬 온힛 배율 — **사용자 확정 2026-08-27**: PtA 3타 폭발=100%(온어택), LT 풀스택 온힛=67%,
    #    아이템 온힛(내셔·리치베인 등)=67%. 미등록 룬은 W_ONHIT_MULT(0.67).
    # 치속 풀스택 온힛은 병사 온힛 배율(bin OnHitMultiplier)을 그대로 받는다 → W_ONHIT_MULT 와 같이 0.67(16.24).
    RUNE_ONHIT_FACTOR = {"Lethal Tempo": W_ONHIT_MULT, "Press the Attack": 1.0}
    # ── 미드 퀘스트 보상 [H-AZIR-4] (Wiki V26.11: 총AP 8% + 추가AD 8%)
    QUEST_AP_MULT = 1.08
    QUEST_BONUS_AD_MULT = 1.08
    SHADOWFLAME_PET_DOT_BONUS = 0.20   # 그림자불꽃: 소환수/지속 피해는 고정 +20%

    def __init__(self, level=1, q_level=5, w_level=5, e_level=5, r_level=3,
                 quest_complete=False, fixed_soldiers=None):
        """quest_complete: 미드 퀘스트 완료(AP/추가AD ×1.08). fixed_soldiers: None=이벤트 기반(기본),
        정수면 항상 그 수의 병사가 있다고 가정(W 자동시전 끔 — 검증/AB용)."""
        super().__init__(
            name="Azir", base_ad=56, base_as=0.625, as_ratio=0.694,
            as_growth=5.0, base_range=550, level=level, ad_growth=3.5,  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 사거리 525→550
        )
        # EHP 전용 방어 스탯 (bin+DDragon 16.17.1)
        self.base_hp = 575; self.hp_growth = 108
        self.base_armor = 25; self.armor_growth = 5
        self.base_mr = 30; self.mr_growth = 1.3
        self.base_move_speed = 330.0   # 신속행진 적응형 환산용
        # 마나 (bin primaryAbilityResource)
        self.base_mana = 320; self.mana_growth = 50  # 16.24 갱신(사용자 승인 2026-12-13, docs/coach/patch_diff*.md): 마나성장 40→50
        self.base_mp5 = 8.0; self.mp5_growth = 0.8

        self.q_level = q_level; self.w_level = w_level
        self.e_level = e_level; self.r_level = r_level
        self.quest_complete = quest_complete
        self.fixed_soldiers = fixed_soldiers

        self.mana_cost = {
            "q": self.Q_MANA[q_level - 1], "w": self.W_MANA[w_level - 1],
            "e": self.E_MANA, "r": self.R_MANA, "belt": 0.0,
        }
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0, "r": 0.0, "belt": 0.0}
        self.manual_skill_casts = []
        self.manual_skill_index = 0
        self.auto_skill_enabled = {"q": True, "w": True, "e": True, "r": False}
        self.auto_skill_order = ["w", "e", "r", "q"]
        self.soldiers = []            # 병사 만료 시각 리스트
        self.w_charges = self.W_MAX_CHARGES
        self.w_charge_ready_at = None
        self.dots = {}                # name → {"fn","interval","end","next"}
        self.mr_debuffs = {}          # name → {"target","amount","end"}
        self.pending_skill_damage = []   # (time, name, magic) — 질풍 등 지연 피해
        self._dmg_window = []         # (time, drop) — 폭풍 쇄도 판정용
        self._last_target_hp = None

    # ── 동적 스탯 ──────────────────────────────────────────────────────────
    @property
    def total_ap(self):
        base = self.bonus_ap
        for item in self.inventory:
            if hasattr(item, "get_bonus_ap"):
                base += item.get_bonus_ap(self)
        mult = 1.30 if any(item.name == "Rabadon's Deathcap" for item in self.inventory) else 1.0
        if self.quest_complete:
            mult *= self.QUEST_AP_MULT
        for item in self.inventory:
            if hasattr(item, "get_ap_multiplier"):
                mult *= item.get_ap_multiplier(self)
        return base * mult

    @property
    def total_ad(self):
        """미드 퀘스트: 추가AD ×1.08 (기본AD 제외). 병사 피해엔 무관(리치베인은 기본AD 참조)."""
        base = self.base_attack_ad
        bonus = super().total_ad - base
        return base + bonus * (self.QUEST_BONUS_AD_MULT if self.quest_complete else 1.0)

    def get_total_bonus_as_percent(self):
        total = super().get_total_bonus_as_percent()
        for item in self.inventory:
            if hasattr(item, "get_bonus_as"):
                total += item.get_bonus_as(self)
        return total

    # ── 병사 ────────────────────────────────────────────────────────────────
    def soldier_count(self):
        if self.fixed_soldiers is not None:
            return self.fixed_soldiers
        return len(self.soldiers)

    def w_damage(self, n_soldiers=None):
        """병사 공격 마법 피해(증폭 전). n 병사: ×(1 + 0.25(n−1))."""
        idx = self.w_level - 1
        lvl_bonus = self.W_LEVEL_BONUS_PER * max(0, self.level - self.W_LEVEL_BONUS_START + 1)
        single = self.W_BASE[idx] + lvl_bonus + self.W_AP[idx] * self.total_ap
        n = self.soldier_count() if n_soldiers is None else n_soldiers
        return single * (1.0 + self.W_EXTRA_SOLDIER_RATIO * max(0, n - 1))

    def _spawn_soldier(self, time):
        self.soldiers.append(time + self.W_DURATION)

    def _use_charge(self, time):
        self.w_charges -= 1
        if self.w_charge_ready_at is None:
            self.w_charge_ready_at = time + self.apply_haste_to_cooldown(self.W_RECHARGE[self.w_level - 1])

    def _gain_charge(self, time):
        self.w_charges = min(self.W_MAX_CHARGES, self.w_charges + 1)
        if self.w_charges >= self.W_MAX_CHARGES:
            self.w_charge_ready_at = None

    # ── 대미지 증폭 / 그림자불꽃 (스킬·DoT 용; 병사 평타는 get_one_hit_damage 안에서 동일 계산) ──
    def _damage_amp(self, target):
        mod = 1.0
        for item in self.inventory:
            if hasattr(item, "get_damage_modifier") and item.name != "Hextech Scope C44":
                mod *= (1.0 + item.get_damage_modifier(target, self))
        if self.rune:
            mod *= (1.0 + self.rune.get_damage_modifier(target, self))
        if self.sub_rune:
            mod *= (1.0 + self.sub_rune.get_damage_modifier(target, self))
        return mod

    def _shadowflame_mult(self, target):
        has_sf = any(item.name == "Shadowflame" for item in self.inventory)
        if has_sf and target.max_hp > 0 and target.current_hp / target.max_hp <= 0.40:
            return 1.0 + self.SHADOWFLAME_PET_DOT_BONUS
        return 1.0

    # ── 스킬 효과(아이템) ───────────────────────────────────────────────────
    def _apply_spell_effects(self, target, time, source):
        """스킬/병사 피해 1회당 아이템 on_spell_effect 를 호출, 즉시 추가 마법 피해 합을 반환(증폭 전)."""
        extra = 0.0
        for item in self.inventory:
            if hasattr(item, "on_spell_effect"):
                extra += item.on_spell_effect(target, self, time, source)
        return extra

    def apply_dot(self, name, tick_fn, interval, duration, time):
        """DoT 등록/갱신. tick_fn(target, champion) → 틱당 마법 피해(증폭 전). 갱신 시 남은 틱 스케줄 유지."""
        dot = self.dots.get(name)
        if dot is None:
            self.dots[name] = {"fn": tick_fn, "interval": interval, "end": time + duration,
                               "next": time + interval}
        else:
            dot["fn"] = tick_fn
            dot["end"] = time + duration

    def apply_mr_debuff(self, name, target, amount, duration, time):
        deb = self.mr_debuffs.get(name)
        if deb is None:
            target.magic_resist -= amount
            self.mr_debuffs[name] = {"target": target, "amount": amount, "end": time + duration}
        else:
            deb["end"] = time + duration

    def _expire_mr_debuffs(self, time):
        for name in list(self.mr_debuffs):
            deb = self.mr_debuffs[name]
            if time >= deb["end"]:
                deb["target"].magic_resist += deb["amount"]
                del self.mr_debuffs[name]

    def get_on_skill_hit_damage(self, target, time=0.0):
        """스킬 적중 아이템 효과는 _apply_spell_effects 가 처리(이벤트 피해에 포함) → 엔진 훅은 0."""
        return 0.0, 0.0, 0.0

    # ── 엔진 인터페이스 ─────────────────────────────────────────────────────
    def init_combat_state(self, skill_plan=None):
        super().init_combat_state(skill_plan)
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0, "e": 0.0, "r": 0.0, "belt": 0.0}
        self.soldiers = []
        self.w_charges = self.W_MAX_CHARGES
        self.w_charge_ready_at = None
        self.dots = {}
        self.mr_debuffs = {}
        self.pending_skill_damage = []
        self._dmg_window = []
        self._last_target_hp = None
        plan = skill_plan or {}
        auto_cfg = plan.get("auto_cast", {})
        _defaults = {"q": True, "w": self.fixed_soldiers is None, "e": True, "r": False}
        self.auto_skill_enabled = {k: auto_cfg.get(k, _defaults[k]) for k in ("q", "w", "e", "r")}
        self.auto_skill_order = list(plan.get("auto_order", ["w", "e", "r", "q"]))
        self.manual_skill_casts = sorted(list(plan.get("manual_casts", [])), key=lambda x: x[0])
        self.manual_skill_index = 0

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)
        if delta_time > 0:
            for k in self.cooldowns_remaining:
                self.cooldowns_remaining[k] = max(0.0, self.cooldowns_remaining[k] - delta_time)
        eps = 1e-9
        # 병사 만료
        self.soldiers = [t for t in self.soldiers if t > current_time + eps]
        # W 충전
        while self.w_charge_ready_at is not None and current_time + eps >= self.w_charge_ready_at:
            ready_at = self.w_charge_ready_at
            self.w_charges = min(self.W_MAX_CHARGES, self.w_charges + 1)
            if self.w_charges >= self.W_MAX_CHARGES:
                self.w_charge_ready_at = None
            else:
                self.w_charge_ready_at = ready_at + self.apply_haste_to_cooldown(self.W_RECHARGE[self.w_level - 1])
        # 마저 디버프 만료
        self._expire_mr_debuffs(current_time)
        # 폭풍 쇄도 피해 창(최근 WINDOW 초 동안 대상 체력 감소량) — 리스폰(체력 증가) 시 리셋
        hp = target.current_hp
        if self._last_target_hp is not None:
            drop = self._last_target_hp - hp
            if drop > 0:
                self._dmg_window.append((current_time, drop))
            elif drop < 0:
                self._dmg_window = []
        self._last_target_hp = hp
        for item in self.inventory:
            if hasattr(item, "try_stormraider") and target.max_hp > 0:
                window = item.WINDOW
                self._dmg_window = [(t, d) for (t, d) in self._dmg_window if current_time - t <= window]
                frac = sum(d for _, d in self._dmg_window) / target.max_hp
                dmg = item.try_stormraider(self, current_time, frac)
                if dmg is not None:
                    self.pending_skill_damage.append((current_time + item.DELAY, "squall", dmg))
                    self._dmg_window = []

    def get_time_to_next_state_event(self, current_time):
        cands = [t - current_time for t in self.soldiers]
        if self.w_charge_ready_at is not None:
            cands.append(self.w_charge_ready_at - current_time)
        cands += [d["end"] - current_time for d in self.mr_debuffs.values()]
        cands = [max(0.0, c) for c in cands]
        return min(cands) if cands else float("inf")

    def _cost(self, name):
        return self.mana_cost.get(name, 0.0)

    def _can_cast_skill(self, name):
        """쿨·충전·마나 + **시전 락아웃**: 직전 스킬의 시전/돌진 시간이 끝나야 다음 스킬 시전 가능
        (W 0.25 → E 0.3 → R 0.5 → Q 0.25 순차; t=0 동시 시전 금지) [H-AZIR-3]."""
        eps = 1e-9
        if self._combat_time + eps < self.cast_lockout_until:
            return False
        if self.cooldowns_remaining.get(name, float("inf")) > eps:
            return False
        if name == "w" and self.w_charges < 1:
            return False
        if name == "e" and not self.soldiers and self.fixed_soldiers is None:
            return False          # E 는 병사가 있어야 시전 가능
        if name == "belt" and not any(hasattr(it, "active_damage") for it in self.inventory):
            return False
        return self.can_afford(self._cost(name))

    def get_time_to_next_skill_event(self, current_time):
        eps = 1e-9
        cands = []
        if self.manual_skill_index < len(self.manual_skill_casts):
            t, _ = self.manual_skill_casts[self.manual_skill_index]
            cands.append(max(0.0, t - current_time))
        lockout_wait = max(0.0, self.cast_lockout_until - current_time)
        if self.manual_skill_index < len(self.manual_skill_casts):
            cands[-1] = max(cands[-1], lockout_wait)
        for name, enabled in self.auto_skill_enabled.items():
            if not enabled:
                continue
            wait = max(lockout_wait, self.cooldowns_remaining.get(name, 0.0), self._afford_in(self._cost(name)))
            if name == "w" and self.w_charges < 1:
                if self.w_charge_ready_at is None:
                    continue
                wait = max(wait, self.w_charge_ready_at - current_time)
            if name == "e" and not self.soldiers and self.fixed_soldiers is None:
                continue
            cands.append(wait)
        for d in self.dots.values():
            if d["next"] <= d["end"] + eps:
                cands.append(max(0.0, d["next"] - current_time))
        for t, _, _ in self.pending_skill_damage:
            cands.append(max(0.0, t - current_time))
        valid = [c for c in cands if c >= -eps]
        return max(0.0, min(valid)) if valid else float("inf")

    def pop_due_skill_events(self, current_time, target):
        eps = 1e-9
        events = []
        self._combat_time = current_time
        # 1) 수동 시전(R t=0, 벨트 액티브) — 락아웃 중이면 소비하지 않고 대기(다음 이벤트에서 재시도)
        while self.manual_skill_index < len(self.manual_skill_casts):
            t, name = self.manual_skill_casts[self.manual_skill_index]
            if t > current_time + eps:
                break
            if current_time + eps < self.cast_lockout_until:
                break
            self.manual_skill_index += 1
            if self._can_cast_skill(name):
                events.append(self._cast_skill(name, target, current_time))
        # 2) 자동 시전(우선순위 순)
        for name in self.auto_skill_order:
            if self.auto_skill_enabled.get(name, False) and self._can_cast_skill(name):
                events.append(self._cast_skill(name, target, current_time))
        # 3) DoT 틱 — 아이템 지속 피해(스킬 효과 재발동 없음, 증폭·그림자불꽃 적용)
        for name, d in list(self.dots.items()):
            while d["next"] <= current_time + eps and d["next"] <= d["end"] + eps:
                raw = d["fn"](target, self) * self._damage_amp(target) * self._shadowflame_mult(target)
                events.append((name, 0.0, raw, True))
                d["next"] += d["interval"]
            if d["next"] > d["end"] + eps:
                del self.dots[name]
        # 4) 지연 피해(질풍)
        remaining = []
        for t, name, dmg in self.pending_skill_damage:
            if t <= current_time + eps:
                events.append((name, 0.0, dmg * self._damage_amp(target) * self._shadowflame_mult(target), True))
            else:
                remaining.append((t, name, dmg))
        self.pending_skill_damage = remaining
        return events

    def _cast_skill(self, name, target, time):
        """스킬 시전 → 엔진 이벤트 (name, phys, magic, is_skill_hit). 피해는 증폭·그림자불꽃 적용 후 raw 마법."""
        self._combat_time = time
        self.spend_mana(self._cost(name))
        if name == "w":
            self._cast_w(time)
            return ("w", 0.0, 0.0, False)
        if name == "q":
            base = self._cast_q(time)
        elif name == "e":
            base = self._cast_e(time)
        elif name == "r":
            base = self._cast_r(time)
        elif name == "belt":
            base = self._cast_belt(time)
        else:
            return (name, 0.0, 0.0, False)
        # 스킬 효과(루덴 즉시피해·DoT·마저감소·지평선) — 지평선은 이번 스킬에도 증폭 적용(Wiki)
        extra = self._apply_spell_effects(target, time, name)
        magic = (base + extra) * self._damage_amp(target) * self._shadowflame_mult(target)
        return (name, 0.0, magic, True)

    def _cast_w(self, time):
        """병사 소환: 충전 −1, 수명 10s, 쿨 1.5s, 시전 0.25s(흡수형). 주문검(리치베인/황혼) arm."""
        self._use_charge(time)
        self._spawn_soldier(time)
        self.cooldowns_remaining["w"] = self.W_CD
        self.cast_lockout_until = max(self.cast_lockout_until, time + self.W_CAST_TIME)
        self.cast_spell(time)

    def _cast_q(self, time):
        idx = self.q_level - 1
        self.cooldowns_remaining["q"] = self.apply_haste_to_cooldown(self.Q_CD[idx])
        self.cast_lockout_until = max(self.cast_lockout_until, time + self.Q_CAST_TIME)
        self.cast_spell(time)
        return self.Q_BASE[idx] + self.Q_AP[idx] * self.total_ap

    def _cast_e(self, time):
        """E 돌진: 마법 피해 + 챔피언 충돌 가정 → 병사 충전 +1 [H-AZIR-3]. 돌진 0.3s 평타 불가."""
        idx = self.e_level - 1
        self.cooldowns_remaining["e"] = self.apply_haste_to_cooldown(self.E_CD[idx])
        self.cast_lockout_until = max(self.cast_lockout_until, time + self.E_DASH_TIME)
        self._gain_charge(time)
        self.cast_spell(time)
        return self.E_BASE[idx] + self.E_AP * self.total_ap

    def _cast_r(self, time):
        idx = self.r_level - 1
        self.cooldowns_remaining["r"] = self.apply_haste_to_cooldown(self.R_CD[idx])
        self.cast_lockout_until = max(self.cast_lockout_until, time + self.R_CAST_TIME)
        self.cast_spell(time); self.cast_ultimate(time)
        return self.R_BASE[idx] + self.R_AP * self.total_ap

    def _cast_belt(self, time):
        dmg = 0.0
        for it in self.inventory:
            if hasattr(it, "active_damage"):
                dmg += it.active_damage(self)
        self.cooldowns_remaining["belt"] = 40.0
        self.cast_spell(time)
        return dmg

    # ── 병사 공격(평타 대체) ────────────────────────────────────────────────
    def get_one_hit_damage(self, target, time=0):
        """병사 공격 1회: (0, W마법×병사배율, 물리온힛, 마법온힛, 0, 고정온힛). 온힛 ×W_ONHIT_MULT(0.67).
        병사가 없으면(이론상 마나 고갈 등) 아지르 본체 평타로 폴백(베이스)."""
        self._combat_time = time
        if self.soldier_count() <= 0:
            return super().get_one_hit_damage(target, time)

        if self.rune:
            self.rune.on_attack(self)
        if self.sub_rune:
            self.sub_rune.on_attack(self)

        magic_base = self.w_damage()

        def get_all_onhit():
            p_sum = m_sum = pt_base = pt_onhit = 0.0
            for item in self.inventory:
                p, m, pb, po = item.on_hit(target, self)
                p_sum += p * self.W_ONHIT_MULT
                m_sum += m * self.W_ONHIT_MULT
                pt_base += pb * self.W_ONHIT_MULT
                pt_onhit += po * self.W_ONHIT_MULT
            if self.rune:
                rp, rm = self.rune.get_on_hit_damage(target, self)
                f = self.RUNE_ONHIT_FACTOR.get(self.rune.name, self.W_ONHIT_MULT)
                p_sum += rp * f
                m_sum += rm * f
            cp, cm = self.get_champion_onhit(target)
            return p_sum + cp, m_sum + cm, pt_base, pt_onhit

        proc_count = 1
        for item in self.inventory:
            if hasattr(item, "get_onhit_proc_count"):
                proc_count = max(proc_count, item.get_onhit_proc_count(self))
        extra_applications = 0
        for item in self.inventory:
            if hasattr(item, "get_extra_onhit_applications"):
                extra_applications += item.get_extra_onhit_applications(self)
        total_applications = proc_count + extra_applications
        self._last_onhit_applications = total_applications

        phys_onhit = magic_onhit = true_base = true_onhit = 0.0
        for _ in range(total_applications):
            p, m, pb, po = get_all_onhit()
            phys_onhit += p; magic_onhit += m; true_base += pb; true_onhit += po

        # 스킬 효과(병사 타격 = 스킬 판정: 루덴/리안드리/어둠불꽃/핏빛저주). 지평선은 병사로 발동 안 함.
        magic_base += self._apply_spell_effects(target, time, "soldier")

        mod_factor = self._damage_amp(target)
        self._last_damage_amp = mod_factor
        magic_base *= mod_factor
        phys_onhit *= mod_factor
        magic_onhit *= mod_factor

        sf = self._shadowflame_mult(target)
        magic_base *= sf
        magic_onhit *= sf

        self.hit_count += 1
        self._last_botrk_onhit_raw = (0.0, 0.0, 0.0)
        return 0.0, magic_base, phys_onhit, magic_onhit, true_base, true_onhit


class Tristana(Champion):
    """트리스타나 — 크리 평타 캐리 + E(폭발 화약) 스택 폭발 + Q(속사) 공속 버프.

    수치 출처(2026-11-19, 패치 26.23): CDragon latest `tristana.bin`(SpellDataValue·
    CharacterRecord) · LoL Wiki(V26.21 반영) · DDragon 16.23.1 3중 교차검증.
    DDragon 의 AD 성장 0 은 데이터 버그(베인과 같음) — bin `damagePerLevel` 3.4 · Wiki 3.4 채택.
    Meraki 는 26.01 이전 값(E 60~100/100~140%·AD+2.5·마저 28)이라 기각.

    모델 범위 (사용자 확정 2026-11-19):
      · Q 속사 — 쿨마다 시전, 7초간 추가 공속 40/60/80/100/120%. 시전 시간 없음(평타 캔슬 안 함).
      · E 폭발 화약 — 쿨마다 시전. 평타 온힛 적용마다 1스택(구인수 팬텀히트 포함),
        4스택 즉시 폭발, 아니면 4초 뒤 폭발. 피해 = (기본 + 80% 추가AD + 50% AP)
        × (1 + 25%×스택) × (1 + 0.4×치확×(치피배수−1)).
      · **W 로켓 점프·R 대포 발사 미사용**(사용자 확정) — 이동기/마무리기로 보고 피해에서 뺀다.
      · E 패시브(처치 시 폭발)·사거리 패시브 미모델 — 더미 단일 대상엔 뜨지 않는다.
    """

    Q_BONUS_AS = [0.40, 0.60, 0.80, 1.00, 1.20]   # bin AttackSpeedMod(랭크1~5) · Wiki V26.21
    Q_DURATION = 7.0
    Q_CD = [20.0, 19.0, 18.0, 17.0, 16.0]
    Q_MANA = [15.0, 20.0, 25.0, 30.0, 35.0]       # bin manaValues · Wiki V26.12 (bin `mana` 필드 30~50 은 구값)

    E_BASE = [60.0, 85.0, 110.0, 135.0, 160.0]     # bin ActiveBaseDamage · Wiki V26.01
    E_BONUS_AD_RATIO = 0.80
    E_AP_RATIO = 0.50
    E_PER_STACK_AMP = 0.25
    E_MAX_STACKS = 4
    E_DURATION = 4.0
    E_CRIT_RATIO = 0.40                            # bin CritChanceModifier — 치확 100% 시 +40%
    E_CD = [16.0, 15.5, 15.0, 14.5, 14.0]
    E_MANA = [50.0, 55.0, 60.0, 65.0, 70.0]
    WINDUP_FRACTION = 0.14801                      # Wiki 기본 공격 윈드업 14.801%

    def __init__(self, level=1, q_level=5, e_level=5, q_enabled=True, e_enabled=True):
        """level·스킬 레벨은 코어 타이밍 표에서 받는다. q/e_enabled=False 는 검증·AB 용."""
        super().__init__(
            name="Tristana",
            base_ad=60,
            base_as=0.656,
            as_ratio=0.694,
            as_growth=1.5,
            base_range=550,
            level=level,
            ad_growth=3.4,
        )
        # 방어 스탯(EHP 전용) — bin · Wiki · DDragon 16.23.1 일치
        self.base_hp = 640; self.hp_growth = 102
        self.base_armor = 30; self.armor_growth = 4.0
        self.base_mr = 33; self.mr_growth = 1.1
        # 마나 — bin primaryAbilityResource(300/+32, 초당 1.44/+0.09 = mp5 7.2/+0.45)
        self.base_mana = 300.0
        self.mana_growth = 32.0
        self.base_mp5 = 7.2
        self.mp5_growth = 0.45

        self.q_level = max(1, min(5, q_level))
        self.e_level = max(1, min(5, e_level))
        self.q_enabled = q_enabled
        self.e_enabled = e_enabled
        self.mana_cost = {"q": self.Q_MANA[self.q_level - 1], "e": self.E_MANA[self.e_level - 1]}
        self._reset_skill_state()

    def _reset_skill_state(self):
        """전투 상태 초기화(쿨·버프·화약)."""
        self.cooldowns_remaining = {"q": 0.0, "w": float("inf"), "e": 0.0}
        self.q_end_time = -1.0
        self.e_active = False
        self.e_stacks = 0
        self.e_expire_time = float("inf")
        self.e_detonations = 0          # 검증용 카운터
        self.last_e_damage_raw = 0.0

    # ── 스탯 ───────────────────────────────────────────────────────────────
    def get_total_bonus_as_percent(self):
        """Q 활성 중이면 추가 공속 가산. 평타 간격은 평타 시점 공속으로 정해진다."""
        bonus = super().get_total_bonus_as_percent()
        if self._combat_time < self.q_end_time - 1e-9:
            bonus += self.Q_BONUS_AS[self.q_level - 1]
        return bonus

    def e_raw_damage(self, stacks):
        """폭발 화약 물리 피해(증폭·경감 전). stacks = 폭발 시점 스택(0~4)."""
        bonus_ad = max(0.0, self.total_ad - self.base_attack_ad)
        base = (self.E_BASE[self.e_level - 1] + self.E_BONUS_AD_RATIO * bonus_ad
                + self.E_AP_RATIO * self.total_ap)
        stack_mult = 1.0 + self.E_PER_STACK_AMP * min(stacks, self.E_MAX_STACKS)
        # bin ActiveDamage 배수: 1 + 치확 × 0.4 × (치명타 피해 배수 − 1). 무한(+30%) 이면 치확 100% 에 +52%.
        crit_mult = 1.0 + self.crit_chance * self.E_CRIT_RATIO * (self.crit_damage_modifier - 1.0)
        return base * stack_mult * crit_mult

    def _damage_amp(self, target):
        """스킬 피해 증폭(룬·도미닉 등 곱연산). C44 는 평타 전용이라 제외 — Azir 와 같은 규약."""
        mod = 1.0
        for item in self.inventory:
            if hasattr(item, "get_damage_modifier") and item.name != "Hextech Scope C44":
                mod *= (1.0 + item.get_damage_modifier(target, self))
        if self.rune:
            mod *= (1.0 + self.rune.get_damage_modifier(target, self))
        if self.sub_rune:
            mod *= (1.0 + self.sub_rune.get_damage_modifier(target, self))
        return mod

    def _consume_charge(self):
        """화약 상태를 비우고 폭발 횟수를 센다."""
        self.e_active = False
        self.e_stacks = 0
        self.e_expire_time = float("inf")
        self.e_detonations += 1

    # ── 평타: 화약 스택 → 4스택 즉시 폭발 ─────────────────────────────────────
    def get_one_hit_damage(self, target, time=0):
        """평타 본체는 베이스 그대로. 화약이 붙어 있으면 온힛 적용 횟수만큼 스택을 쌓고,
        4스택이면 그 자리에서 폭발해 물리 온힛 채널에 더한다.

        [H-TRIST-E-STACK] 스택 = 이번 평타의 총 온힛 적용 횟수(구인수 팬텀히트 = 2). Wiki
        "stacks from basic attacks are applied as an on-hit effect … interact with Guinsoo's
        Phantom Hit". 폭발 피해에는 크리·C44 가 붙지 않고(자체 치확 배수만), 대미지 증폭
        (치명적 속도 없음 · 체력차 극복 · 도미닉)은 붙는다 — 베이스가 stash 한 같은 평타의 증폭값.
        """
        p_base, m_base, p_onhit, m_onhit, t_base, t_onhit = super().get_one_hit_damage(target, time)
        if self.e_active:
            self.e_stacks += getattr(self, "_last_onhit_applications", 1)
            if self.e_stacks >= self.E_MAX_STACKS:
                raw = self.e_raw_damage(self.E_MAX_STACKS) * self._last_damage_amp
                self.last_e_damage_raw = raw
                p_onhit += raw
                self._consume_charge()
        return p_base, m_base, p_onhit, m_onhit, t_base, t_onhit

    def on_basic_attack(self, time):
        """나보리: 평타마다 기본스킬 남은 쿨 ×0.85 (CogMaw 와 같은 훅). [H-NAVORI-1]"""
        factor = 1.0
        for it in self.inventory:
            if getattr(it, "is_navori", False):
                factor *= (1.0 - getattr(it, "ability_cdr_per_attack", 0.0))
        if factor < 1.0:
            for k in ("q", "e"):
                self.cooldowns_remaining[k] *= factor

    # ── 엔진 스킬 인터페이스 ─────────────────────────────────────────────────
    def init_combat_state(self, skill_plan=None):
        super().init_combat_state(skill_plan)
        self._reset_skill_state()

    def advance_combat_time(self, delta_time, current_time, target):
        super().advance_combat_time(delta_time, current_time, target)
        if delta_time > 0:
            for k in ("q", "e"):
                self.cooldowns_remaining[k] = max(0.0, self.cooldowns_remaining[k] - delta_time)

    def _ready_in(self, name):
        """name 스킬을 쓸 수 있을 때까지 남은 시간(쿨·마나 중 늦은 쪽)."""
        return max(self.cooldowns_remaining[name], self._afford_in(self.mana_cost[name]))

    def get_time_to_next_skill_event(self, current_time):
        cands = []
        if self.q_enabled:
            cands.append(self._ready_in("q"))
        if self.e_enabled:
            if self.e_active:
                cands.append(max(0.0, self.e_expire_time - current_time))
            else:
                cands.append(self._ready_in("e"))
        return max(0.0, min(cands)) if cands else float("inf")

    def pop_due_skill_events(self, current_time, target):
        """Q → E 순. 화약 만료는 4스택 미만 폭발(스킬 피해 이벤트)로 낸다."""
        eps = 1e-9
        events = []
        if self.e_active and current_time + eps >= self.e_expire_time:
            raw = self.e_raw_damage(self.e_stacks) * self._damage_amp(target)
            self.last_e_damage_raw = raw
            self._consume_charge()
            events.append(("e_detonate", raw, 0.0, True))
        if self.q_enabled and self._ready_in("q") <= eps:
            self.spend_mana(self.mana_cost["q"])
            self.q_end_time = current_time + self.Q_DURATION
            self.cooldowns_remaining["q"] = self.apply_haste_to_cooldown(self.Q_CD[self.q_level - 1])
            self.cast_spell(current_time)
            events.append(("q", 0.0, 0.0, False))
        if self.e_enabled and not self.e_active and self._ready_in("e") <= eps:
            self.spend_mana(self.mana_cost["e"])
            self.cooldowns_remaining["e"] = self.apply_haste_to_cooldown(self.E_CD[self.e_level - 1])
            # [H-TRIST-E-CAST] 시전 시간 = 평타 윈드업(0.14801/공속). 윈드업만큼 평타를 쏘지 못하므로
            # 다음 평타 간격에 가산형으로 더한다(평타 캔슬 불가로 취급).
            self.cast_delay_pending += self.WINDUP_FRACTION / max(0.2, self.current_attack_speed)
            self.e_active = True
            self.e_stacks = 0
            self.e_expire_time = current_time + self.E_DURATION
            self.cast_spell(current_time)
            events.append(("e", 0.0, 0.0, False))
        return events


class Jhin(Champion):
    """진 — 4발 탄창·2.5초 재장전, 추가 공속·치명타가 AD 로 바뀌는 패시브, Q(첫 적중)·W(12초마다).

    수치 출처(2026-12-15, 패치 16.24 = 26.24): CDragon bin `characters/jhin/jhin.bin.json`(B) ·
    LoL Wiki `Template:Data_Jhin/*`(W) 교차검증 — `docs/superpowers/specs/2026-12-15-jhin-research.md`
    (부록 = bin 원문). DDragon 16.24.1 의 AD 성장 0 은 데이터 버그 — bin `damagePerLevel` 4.4 · Wiki 4.4 채택.
    bin `attackSpeedRatio` 0 → as_ratio 0(아이템·룬 공속이 공격 횟수를 못 늘린다).

    모델 (스펙 §2, 사용자 승인 2026-12-15):
      · 공속 = 0.625 × (1 + 레벨 성장%) — 패시브 `BaseAttackSpeed 0.625` · `PercentAttackSpeedPerLevel 0.03`,
        곡선은 프로젝트 표준 `growth_at_level`(18레벨 0.944 = Wiki). 아이템·룬·파편 공속은 AD 변환으로만 쓴다.
      · 총 AD = 베이스 총 AD × (1 + 레벨% + 0.35 × 치명타 확률 + 0.30 × 추가 공속) — bin `TotalADPercent`.
      · 치명타 피해 = (2.0 + 치명타 피해 증가) × 0.75 — bin `CritReductionPercent 0.25`, Wiki `crit_mod 0.75`.
      · 4번째 탄 = 확정 치명타 + 대상 잃은 체력 15/20/25%(1·6·11레벨) 물리 — bin `FourthShotExecutePercent`.
      · 탄창 4발, 4번째 탄 발사 시각부터 2.5초 재장전(흡수형 `cast_lockout_until`) — bin `MaxAmmo` · `ReloadTime`.
      · Q: 재장전 구간 안에서만 시전. 시전 0.25초(bin `spellCastTime`)는 흡수형 잠금이다 — 재장전 시작에
        쓰면(보통의 경우) 재장전에 묻혀 손실 0, 재장전 끝 0.25초 안에 쓰면(마나 대기 등) 넘친 만큼 평타가 밀린다.
      · W: 1~3번째 탄 직후 시전. 선딜 0.75 + 후딜 0.25 + 다음 평타 준비 동작(15.625% ÷ 공속)만큼 평타 잠금
        (사용자 결정 2026-12-15: W 의 선딜·후딜은 재장전에 숨기지 않고 평타 시간에서 뺀다).
      · E(덫)·R(커튼 콜) 미모델(사용자 결정 2026-12-15) — 단일 대상 지속딜 비교에서 제외.

    가설:
      [H-JHIN-AS-GROWTH] 레벨 성장 공속은 AD 변환의 "추가 공속"에 넣지 않는다(18레벨 무템 195.6 / 포함이면 216.3).
      [H-JHIN-EXEC-NOCRIT] 4번째 탄 잃은 체력 피해에는 치명타·C44 가 붙지 않고 대미지 증폭만 붙는다.
      [H-JHIN-W-RECOVERY] W 후딜 0.25초 = bin W `spellTotalTime 1.0 − mCastTime 0.75`.
      [H-JHIN-RELOAD-START] 재장전 2.5초는 4번째 탄 발사(엔진의 평타 시각)부터 센다.
    """

    # bin TotalADPercent(ByCharLevelBreakpoints: 1레벨 0.04, 레벨당 +0.01, 10레벨부터 +0.02, 12레벨부터 +0.04) · Wiki 18칸 일치
    LEVEL_AD_PCT = (0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.10, 0.11, 0.12,
                    0.14, 0.16, 0.20, 0.24, 0.28, 0.32, 0.36, 0.40, 0.44)
    CRIT_TO_AD = 0.35            # bin mStat 8(치명타 확률) × 0.35 — V25.06 0.3→0.35
    BONUS_AS_TO_AD = 0.30        # bin mStat 4 formula 2(추가 공속) × 0.30 — V25.06 0.25→0.3

    Q_BASE = [44.0, 69.0, 94.0, 119.0, 144.0]       # bin JhinQ BaseDamage[1..5]
    Q_AD_RATIO = [0.44, 0.515, 0.59, 0.665, 0.74]   # bin JhinQ ADRatio[1..5](총 AD)
    Q_AP_RATIO = 0.6                                # bin mCoefficient 0.6
    Q_CD = [7.0, 6.5, 6.0, 5.5, 5.0]                # bin cooldownTime[1..5] · DDragon
    Q_MANA = [40.0, 45.0, 50.0, 55.0, 60.0]         # bin mana[0..4] · DDragon
    Q_CAST = 0.25                                   # bin JhinQ spellCastTime · Wiki 0.25(흡수형 잠금)

    W_BASE = [70.0, 105.0, 140.0, 175.0, 210.0]     # bin JhinW BaseDamage[1..5]
    W_AD_RATIO = 0.5                                # 총 AD
    W_CD = 12.0                                     # 전 랭크 12
    W_MANA = [50.0, 55.0, 60.0, 65.0, 70.0]         # bin mana[0..4] · DDragon
    W_CAST = 0.75                                   # bin JhinW mCastTime(선딜, 취소 불가)
    W_RECOVERY = 0.25                               # [H-JHIN-W-RECOVERY] spellTotalTime 1.0 − mCastTime 0.75

    RELOAD = 2.5                                    # bin JhinPassive ReloadTime(단축 효과 없음)
    MAX_AMMO = 4                                    # bin MaxAmmo
    CRIT_DMG_FACTOR = 0.75                          # 1 − bin CritReductionPercent 0.25
    WINDUP_FRACTION = 0.15625                       # bin mAttackCastTime 0.25 ÷ mAttackTotalTime 1.6
    # 엔진의 같은 시각 고착 방지 nudge(1e-9)를 "같은 시각"으로 보는 허용치(W 시전 자리 판정용)
    _SAME_TIME_TOL = 1e-6

    def __init__(self, level=1, q_level=5, w_level=5, q_enabled=True, w_enabled=True):
        """level·스킬 레벨은 코어 타이밍 표에서 받는다. q/w_enabled=False 는 검증·AB 용."""
        super().__init__(
            name="Jhin",
            base_ad=61,
            base_as=0.625,
            as_ratio=0.0,
            as_growth=3.0,
            base_range=550,
            level=level,
            ad_growth=4.4,
        )
        # 방어 스탯(EHP 전용) — bin · Wiki · DDragon 16.24.1 일치(마저 33/+1.1 은 V26.16 값)
        self.base_hp = 655; self.hp_growth = 107
        self.base_armor = 24; self.armor_growth = 4.7
        self.base_mr = 33; self.mr_growth = 1.1
        # 마나 — bin primaryAbilityResource 300/+50, 초당 1.2/+0.16 = mp5 6/+0.8
        self.base_mana = 300.0
        self.mana_growth = 50.0
        self.base_mp5 = 6.0
        self.mp5_growth = 0.8

        self.q_level = max(1, min(5, q_level))
        self.w_level = max(1, min(5, w_level))
        self.q_enabled = q_enabled
        self.w_enabled = w_enabled
        self.mana_cost = {"q": self.Q_MANA[self.q_level - 1], "w": self.W_MANA[self.w_level - 1]}
        self._reset_skill_state()

    def _reset_skill_state(self):
        """전투 상태 초기화(탄창·재장전·쿨·W 시전 자리·검증용 기록)."""
        self.cooldowns_remaining = {"q": 0.0, "w": 0.0}
        self.ammo = self.MAX_AMMO
        self.reload_end = -1.0          # 진행 중인 재장전이 끝나는 시각(없으면 과거)
        self._w_window_time = None      # 직전 1~3번째 탄의 발사 시각 = W 시전 자리. 4번째 탄·W 시전 뒤 None
        self.q_cast_times = []          # 검증용
        self.w_cast_times = []          # 검증용
        self.shot_times = []            # 검증용(엔진 history 는 0.01초로 반올림된다)

    # ── 스탯 ───────────────────────────────────────────────────────────────
    @property
    def current_attack_speed(self):
        """공속 = 기본 0.625 × (1 + 레벨 성장%). 아이템·룬·파편 공속은 공격 횟수에 쓰지 않는다(AD 로만)."""
        level_growth = growth_at_level(self.as_growth, self.level) / 100
        return round(self.base_as * (1.0 + level_growth), 3)

    def get_total_bonus_as_percent(self):
        """진의 추가 공속 = 베이스 총 추가 공속 − 레벨 성장분(아이템 + 파편·패키지 + 룬).

        [H-JHIN-AS-GROWTH] 레벨 성장분은 진에게 "기본 공속"이라 추가 공속에 넣지 않는다 — Wiki 토론(2016)
        "growth AS 는 진 스케일링에 안 들어간다". 패시브 AD 변환과 치명적 속도 온힛 계수가 이 한 값을 같이 읽는다.
        연습 모드 18레벨 무템 AD 195.6 이면 유지, 216.3 이면 이 가설을 기각한다.
        (베이스 값에서 빼는 형태로 둔다 — 패시브 AD 를 처음 구현 때와 비트 단위로 같게 유지.)
        """
        level_growth = growth_at_level(self.as_growth, self.level) / 100
        return super().get_total_bonus_as_percent() - level_growth

    def passive_bonus_as(self):
        """패시브 AD 변환용 추가 공속 = `get_total_bonus_as_percent()`(레벨 성장분 제외). [H-JHIN-AS-GROWTH]"""
        return self.get_total_bonus_as_percent()

    @property
    def passive_ad_pct(self):
        """패시브(속삭임) 총 AD 배율의 가산분 = 레벨% + 0.35 × 치명타 확률 + 0.30 × 추가 공속.
        치명타 확률은 실제 값이다 — 4번째 탄의 확정 치명타가 이 값을 올리지 않는다."""
        lv = max(1, min(18, self.level))
        return (self.LEVEL_AD_PCT[lv - 1] + self.CRIT_TO_AD * self.crit_chance
                + self.BONUS_AS_TO_AD * self.passive_bonus_as())

    @property
    def total_ad(self):
        """총 AD = 베이스 총 AD(기본 + 아이템·룬·동적 AD) × (1 + 패시브 배율). Q·W 계수도 이 값에 붙는다."""
        return super().total_ad * (1.0 + self.passive_ad_pct)

    @property
    def fourth_shot_exec_pct(self):
        """4번째 탄 잃은 체력 % — bin FourthShotExecutePercent(1레벨 0.15, 6레벨 +0.05, 11레벨 +0.05)."""
        if self.level >= 11:
            return 0.25
        if self.level >= 6:
            return 0.20
        return 0.15

    def _damage_amp(self, target):
        """스킬 피해 증폭(룬·도미닉 등 곱연산). C44 는 평타 전용이라 제외 — 트리스타나·아지르와 같은 규약."""
        mod = 1.0
        for item in self.inventory:
            if hasattr(item, "get_damage_modifier") and item.name != "Hextech Scope C44":
                mod *= (1.0 + item.get_damage_modifier(target, self))
        if self.rune:
            mod *= (1.0 + self.rune.get_damage_modifier(target, self))
        if self.sub_rune:
            mod *= (1.0 + self.sub_rune.get_damage_modifier(target, self))
        return mod

    # ── 평타: 0.75 치명타·4번째 탄·탄창 ─────────────────────────────────────
    def get_one_hit_damage(self, target, time=0):
        """평타 1발. 베이스 계산을 쓰고 물리 기본 피해의 치명타 배수만 진 규칙으로 바꾼다.

        · 1~3번째 탄: 총 AD × (1 + c × (0.75·M − 1)).  · 4번째 탄: 총 AD × 0.75·M(확정 치명타).
          베이스가 곱한 (1 + c × (M − 1)) 을 나눠 바꾸므로 증폭·C44 층은 그대로 남는다.
          crit_chance 는 건드리지 않는다 — 패시브 AD(0.35 × 치확)가 부풀지 않게.
        · 4번째 탄 추가 피해 = 잃은 체력 × exec% × 대미지 증폭, 물리 온힛 채널에 더한다.
          [H-JHIN-EXEC-NOCRIT] 치명타·C44 미적용(Wiki 치명타 강화 목록에 진이 없다).
        · 4번째 탄이면 탄창을 4로 채우고 발사 시각 + 2.5초까지 평타를 잠근다(흡수형). [H-JHIN-RELOAD-START]
          1~3번째 탄이면 그 시각을 W 시전 자리로 남긴다.
        반환: 베이스와 같은 6튜플.
        """
        is_fourth = self.ammo <= 1
        crit = self.crit_chance
        crit_mod = self.crit_damage_modifier
        missing_hp = max(0.0, target.max_hp - target.current_hp)

        p_base, m_base, p_onhit, m_onhit, t_base, t_onhit = super().get_one_hit_damage(target, time)

        base_mult = 1.0 + crit * (crit_mod - 1.0)            # 베이스가 적용한 기대 치명타 배수
        jhin_crit = self.CRIT_DMG_FACTOR * crit_mod
        jhin_mult = jhin_crit if is_fourth else 1.0 + crit * (jhin_crit - 1.0)
        p_base *= jhin_mult / base_mult

        self.shot_times.append(time)
        if is_fourth:
            p_onhit += self.fourth_shot_exec_pct * missing_hp * self._last_damage_amp
            self.ammo = self.MAX_AMMO
            self.reload_end = time + self.RELOAD
            self.cast_lockout_until = max(getattr(self, "cast_lockout_until", 0.0), self.reload_end)
            self._w_window_time = None
        else:
            self.ammo -= 1
            self._w_window_time = time
        return p_base, m_base, p_onhit, m_onhit, t_base, t_onhit

    def on_basic_attack(self, time):
        """나보리: 평타마다 기본스킬 남은 쿨 ×0.85 (트리스타나와 같은 훅). [H-NAVORI-1]"""
        factor = 1.0
        for it in self.inventory:
            if getattr(it, "is_navori", False):
                factor *= (1.0 - getattr(it, "ability_cdr_per_attack", 0.0))
        if factor < 1.0:
            for k in ("q", "w"):
                self.cooldowns_remaining[k] *= factor

    # ── 엔진 스킬 인터페이스 ─────────────────────────────────────────────────
    def init_combat_state(self, skill_plan=None):
        """전투 시작: 베이스(마나 풀충전·시전 잠금 0) 다음에 탄창 4발·쿨 0·검증 기록을 비운다.
        skill_plan 은 쓰지 않는다(베이스 시그니처 유지)."""
        super().init_combat_state(skill_plan)
        self._reset_skill_state()

    def advance_combat_time(self, delta_time, current_time, target):
        """delta_time 만큼 시간을 흘린다: 베이스(마나 재생) 다음에 Q·W 남은 쿨을 줄인다(0 아래로 안 내려감)."""
        super().advance_combat_time(delta_time, current_time, target)
        if delta_time > 0:
            for k in ("q", "w"):
                self.cooldowns_remaining[k] = max(0.0, self.cooldowns_remaining[k] - delta_time)

    def _ready_in(self, name):
        """name 스킬을 쓸 수 있을 때까지 남은 시간(쿨·마나 중 늦은 쪽)."""
        return max(self.cooldowns_remaining[name], self._afford_in(self.mana_cost[name]))

    def _in_reload(self, now):
        """now 가 재장전 구간 [4번째 탄, 4번째 탄 + 2.5) 안인가."""
        return now + 1e-9 < self.reload_end

    def _w_window_open(self, now):
        """now 가 1~3번째 탄 직후(같은 시각)인가. 엔진 nudge(1e-9)는 같은 시각으로 본다."""
        return (self._w_window_time is not None
                and abs(now - self._w_window_time) <= self._SAME_TIME_TOL)

    def get_time_to_next_skill_event(self, current_time):
        """Q: 재장전 구간 안에서 준비되는 시각(구간을 넘기면 다음 재장전 시작까지 대기 → inf).
        W: 1~3번째 탄 직후 준비돼 있으면 0, 아니면 다음 탄을 기다린다(inf). 엔진은 평타마다 다시 묻는다."""
        cands = []
        if self.q_enabled and self._in_reload(current_time):
            r = self._ready_in("q")
            if self._in_reload(current_time + r):
                cands.append(r)
        if self.w_enabled and self._w_window_open(current_time) and self._ready_in("w") <= 1e-9:
            cands.append(0.0)
        return max(0.0, min(cands)) if cands else float("inf")

    def pop_due_skill_events(self, current_time, target):
        """Q(재장전 중) → W(1~3번째 탄 직후). 둘 다 스킬 적중 물리 이벤트, cast_spell(주문검)·마나·가속을 거친다.

        Q = (기본 + 계수 × 총 AD + 0.6 × AP) × 스킬 증폭. 시전 0.25초는 흡수형 잠금
        `max(기존, t + Q_CAST)` — 재장전 시작에 쓰면 재장전(t + 2.5)에 묻히고, 끝 0.25초 안이면 넘친 만큼 민다.
        W = (기본 + 0.5 × 총 AD) × 스킬 증폭, 피해는 시전 시각에 넣는다. W 시작 = 직전 탄의 발사 시각
        (엔진 nudge 를 빼고 기록). 다음 발사는 W 시작 + 선딜 + 후딜 + 평타 준비 동작보다 빠를 수 없다.
        """
        eps = 1e-9
        events = []
        if self.q_enabled and self._in_reload(current_time) and self._ready_in("q") <= eps:
            self.spend_mana(self.mana_cost["q"])
            self.cooldowns_remaining["q"] = self.apply_haste_to_cooldown(self.Q_CD[self.q_level - 1])
            self.cast_spell(current_time)
            self.cast_lockout_until = max(getattr(self, "cast_lockout_until", 0.0), current_time + self.Q_CAST)
            raw = (self.Q_BASE[self.q_level - 1] + self.Q_AD_RATIO[self.q_level - 1] * self.total_ad
                   + self.Q_AP_RATIO * self.total_ap) * self._damage_amp(target)
            self.q_cast_times.append(current_time)
            events.append(("q", raw, 0.0, True))
        if self.w_enabled and self._w_window_open(current_time) and self._ready_in("w") <= eps:
            w_start = self._w_window_time
            self._w_window_time = None
            self.spend_mana(self.mana_cost["w"])
            self.cooldowns_remaining["w"] = self.apply_haste_to_cooldown(self.W_CD)
            self.cast_spell(current_time)
            windup = self.WINDUP_FRACTION / max(0.2, self.current_attack_speed)
            self.cast_lockout_until = max(getattr(self, "cast_lockout_until", 0.0),
                                          w_start + self.W_CAST + self.W_RECOVERY + windup)
            raw = (self.W_BASE[self.w_level - 1] + self.W_AD_RATIO * self.total_ad) * self._damage_amp(target)
            self.w_cast_times.append(w_start)
            events.append(("w", raw, 0.0, True))
        return events

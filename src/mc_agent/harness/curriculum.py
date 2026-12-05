"""8 小时竞赛课程督导器（二期全闭环：持久会话 + 0-LLM 客观硬前置 + 双向反馈门控 + 单层抢占恢复 + 柔性异步熔炉工单）。"""

from __future__ import annotations

import dataclasses
from datetime import datetime
from functools import lru_cache
import json
import math
from pathlib import Path
import time
from typing import Any, Callable

import httpx

from ..bot import BotSession
from ..errors import ApiError, AuthError, BotNotReadyError, DeathLoopCooldownError
from ..kb import RECIPES_1_21, normalize_dimension
from ..skills import InventoryManager, compute_advancement_frontier, highest_pickaxe_tier, total_owned_counts
from ..skills.ensure import EXTRA_OBJECTIVE_RECIPES, PhysicalPrerequisiteResolver, SMELT_SOURCES, collect_smelt_batch
from ..skills.macro._base import inspect_local_enclosure, ray_wall_blocker
from .events import EventSink, JsonlEvents
from .geofence import VoidGeofence
from .guardian import GenerationGuard, ReflexPreempted
from .mc_tools import McToolset
from .runtime_input import build_interactive_override_target
from .stage1_stash import (
    build_stage2_relocate_target, check_stage1_stash_episode_complete, collect_stage1_stash_candidates,
    find_village_anchor, has_overworld_barrel_stash, has_stashed_diamond_pickaxe, should_dispatch_stage2_relocate,
)
from .stage2_scout import (
    build_stage2_ascend_target, build_stage2_night_shelter_target, build_stage2_village_resources_target, build_stage2_village_search_target,
    is_suppressed_side_frontier, should_dispatch_stage2_night_shelter, should_dispatch_stage2_village_resources,
    should_suppress_storage_hint, try_zero_llm_dawn_breakout, try_zero_llm_night_shelter,
)
from .passive_radar import PassiveSpatialRadar
from .naked_scout import try_zero_llm_naked_scout_episode
from .curriculum_cooldown import update_smart_cooldown, wake_cooled_targets_on_evidence
from .stage3_planner import check_stage3_planner_complete, collect_stage3_home_candidates, try_auto_bank_before_expedition, try_inspect_nearby_village_barrel
from .stage3_prep import (
    adjust_stage3_tier, can_attempt_stage3_target, detect_stage3_surface_preempt,
    enrich_stage3_target, should_fast_cooldown_stage3,
)
from .world_memory import WorldMemory

# 严格对齐 /home/xzq/projects/mc/RULES.md 的 99 个计分成就（不含 21 个不计分项与 5 个 0 分根节点）
RULES_ADVANCEMENT_POINTS: dict[str, int] = {
    # story (15 项)
    "minecraft:story/cure_zombie_villager": 60,
    "minecraft:story/enter_the_end": 60,
    "minecraft:story/follow_ender_eye": 60,
    "minecraft:story/shiny_gear": 60,
    "minecraft:story/enchant_item": 30,
    "minecraft:story/enter_the_nether": 30,
    "minecraft:story/deflect_arrow": 15,
    "minecraft:story/form_obsidian": 15,
    "minecraft:story/lava_bucket": 15,
    "minecraft:story/mine_diamond": 15,
    "minecraft:story/iron_tools": 5,
    "minecraft:story/mine_stone": 5,
    "minecraft:story/obtain_armor": 5,
    "minecraft:story/smelt_iron": 5,
    "minecraft:story/upgrade_tools": 5,
    # nether (20 项；fast_travel / return_to_sender 不计分)
    "minecraft:nether/all_effects": 100,
    "minecraft:nether/all_potions": 100,
    "minecraft:nether/create_full_beacon": 100,
    "minecraft:nether/netherite_armor": 100,
    "minecraft:nether/summon_wither": 100,
    "minecraft:nether/uneasy_alliance": 100,
    "minecraft:nether/create_beacon": 60,
    "minecraft:nether/get_wither_skull": 60,
    "minecraft:nether/obtain_ancient_debris": 60,
    "minecraft:nether/ride_strider_in_overworld_lava": 60,
    "minecraft:nether/charge_respawn_anchor": 30,
    "minecraft:nether/explore_nether": 30,
    "minecraft:nether/find_bastion": 30,
    "minecraft:nether/find_fortress": 30,
    "minecraft:nether/loot_bastion": 30,
    "minecraft:nether/obtain_blaze_rod": 30,
    "minecraft:nether/ride_strider": 30,
    "minecraft:nether/brew_potion": 15,
    "minecraft:nether/obtain_crying_obsidian": 15,
    "minecraft:nether/distract_piglin": 5,
    # end (4 项)
    "minecraft:end/elytra": 60,
    "minecraft:end/find_end_city": 60,
    "minecraft:end/levitate": 60,
    "minecraft:end/enter_end_gateway": 30,
    # adventure (35 项)
    "minecraft:adventure/arbalistic": 100,
    "minecraft:adventure/fall_from_world_height": 60,
    "minecraft:adventure/honey_block_slide": 15,
    "minecraft:nether/return_to_sender": 30,
    "minecraft:adventure/hero_of_the_village": 60,
    "minecraft:adventure/revaulting": 60,
    "minecraft:adventure/throw_trident": 60,
    "minecraft:adventure/totem_of_undying": 60,
    "minecraft:adventure/trade_at_world_height": 60,
    "minecraft:adventure/two_birds_one_arrow": 60,
    "minecraft:adventure/craft_decorated_pot_using_only_sherds": 30,
    "minecraft:adventure/heart_transplanter": 30,
    "minecraft:adventure/kill_mob_near_sculk_catalyst": 30,
    "minecraft:adventure/play_jukebox_in_meadows": 30,
    "minecraft:adventure/sniper_duel": 30,
    "minecraft:adventure/summon_iron_golem": 30,
    "minecraft:adventure/trim_with_any_armor_pattern": 30,
    "minecraft:adventure/under_lock_and_key": 30,
    "minecraft:adventure/voluntary_exile": 30,
    "minecraft:adventure/who_needs_rockets": 30,
    "minecraft:adventure/avoid_vibration": 15,
    "minecraft:adventure/brush_armadillo": 15,
    "minecraft:adventure/bullseye": 15,
    "minecraft:adventure/crafters_crafting_crafters": 15,
    "minecraft:adventure/lighten_up": 15,
    "minecraft:adventure/minecraft_trials_edition": 15,
    "minecraft:adventure/ol_betsy": 15,
    "minecraft:adventure/read_power_of_chiseled_bookshelf": 15,
    "minecraft:adventure/salvage_sherd": 15,
    "minecraft:adventure/spyglass_at_ghast": 15,
    "minecraft:adventure/spyglass_at_parrot": 15,
    "minecraft:adventure/trade": 15,
    "minecraft:adventure/use_lodestone": 15,
    "minecraft:adventure/walk_on_powder_snow_with_leather_boots": 15,
    "minecraft:adventure/whos_the_pillager_now": 15,
    "minecraft:adventure/kill_a_mob": 5,
    "minecraft:adventure/shoot_arrow": 5,
    "minecraft:adventure/sleep_in_bed": 5,
    # husbandry (25 项)
    "minecraft:husbandry/feed_snifflet": 60,
    "minecraft:husbandry/froglights": 60,
    "minecraft:husbandry/leash_all_frog_variants": 60,
    "minecraft:husbandry/obtain_netherite_hoe": 60,
    "minecraft:husbandry/allay_deliver_cake_to_note_block": 30,
    "minecraft:husbandry/allay_deliver_item_to_player": 30,
    "minecraft:husbandry/axolotl_in_a_bucket": 30,
    "minecraft:husbandry/kill_axolotl_target": 30,
    "minecraft:husbandry/make_a_sign_glow": 30,
    "minecraft:husbandry/obtain_sniffer_egg": 30,
    "minecraft:husbandry/plant_any_sniffer_seed": 30,
    "minecraft:husbandry/remove_wolf_armor": 30,
    "minecraft:husbandry/repair_wolf_armor": 30,
    "minecraft:husbandry/ride_a_boat_with_a_goat": 30,
    "minecraft:husbandry/silk_touch_nest": 30,
    "minecraft:husbandry/tadpole_in_a_bucket": 30,
    "minecraft:husbandry/fishy_business": 15,
    "minecraft:husbandry/place_dried_ghast_in_water": 15,
    "minecraft:husbandry/safely_harvest_honey": 15,
    "minecraft:husbandry/tactical_fishing": 15,
    "minecraft:husbandry/tame_an_animal": 15,
    "minecraft:husbandry/wax_on": 15,
    "minecraft:husbandry/breed_an_animal": 5,
    "minecraft:husbandry/plant_seed": 5,
    "minecraft:husbandry/wax_off": 5,
}

# 45 个“无条件计分”（不依赖特定随机遗迹/群系）成就
UNCONDITIONAL_ADVANCEMENTS: frozenset[str] = frozenset(
    {
        "minecraft:story/shiny_gear",
        "minecraft:story/enchant_item",
        "minecraft:story/enter_the_nether",
        "minecraft:story/deflect_arrow",
        "minecraft:story/form_obsidian",
        "minecraft:story/lava_bucket",
        "minecraft:story/mine_diamond",
        "minecraft:story/iron_tools",
        "minecraft:story/mine_stone",
        "minecraft:story/obtain_armor",
        "minecraft:story/smelt_iron",
        "minecraft:story/upgrade_tools",
        "minecraft:nether/uneasy_alliance",
        "minecraft:nether/obtain_ancient_debris",
        "minecraft:nether/charge_respawn_anchor",
        "minecraft:nether/ride_strider",
        "minecraft:nether/obtain_crying_obsidian",
        "minecraft:nether/distract_piglin",
        "minecraft:end/elytra",
        "minecraft:end/find_end_city",
        "minecraft:end/levitate",
        "minecraft:end/enter_end_gateway",
        "minecraft:adventure/arbalistic",
        "minecraft:adventure/throw_trident",
        "minecraft:adventure/two_birds_one_arrow",
        "minecraft:adventure/sniper_duel",
        "minecraft:adventure/summon_iron_golem",
        "minecraft:adventure/trim_with_any_armor_pattern",
        "minecraft:adventure/voluntary_exile",
        "minecraft:adventure/bullseye",
        "minecraft:adventure/crafters_crafting_crafters",
        "minecraft:adventure/ol_betsy",
        "minecraft:adventure/read_power_of_chiseled_bookshelf",
        "minecraft:adventure/spyglass_at_ghast",
        "minecraft:adventure/use_lodestone",
        "minecraft:adventure/whos_the_pillager_now",
        "minecraft:adventure/kill_a_mob",
        "minecraft:adventure/shoot_arrow",
        "minecraft:adventure/sleep_in_bed",
        "minecraft:husbandry/make_a_sign_glow",
        "minecraft:husbandry/fishy_business",
        "minecraft:husbandry/tactical_fishing",
        "minecraft:husbandry/tame_an_animal",
        "minecraft:husbandry/breed_an_animal",
        "minecraft:husbandry/plant_seed",
    }
)

# 按任务物理复杂度划分的 5 档动态预算：(max_calls, episode_timeout_s)
EPISODE_BUDGET_PROFILES: dict[str, tuple[int, float]] = {
    "micro": (8, 180.0),
    "short": (14, 300.0),
    "medium": (22, 600.0),
    "deep": (40, 1500.0),
    "expedition": (45, 1800.0),
}

PICK_MAX_DURABILITY: dict[str, int] = {
    "wooden_pickaxe": 59,
    "golden_pickaxe": 32,
    "stone_pickaxe": 131,
    "iron_pickaxe": 250,
    "diamond_pickaxe": 1561,
    "netherite_pickaxe": 2031,
}

# `shiny_gear` 穿好钻石靴锁住 75 分后的有界顺手摸奖窗口（秒）与主镐安全耐久红线
SHINY_GEAR_BONUS_WINDOW_S = 150.0
MAIN_PICK_DURABILITY_FLOOR = 35


@dataclasses.dataclass(frozen=True, slots=True)
class CurriculumTarget:
    key: str
    title: str
    points: int
    tier: int  # 0=工具基建, 1=主世界高ROI稳拿, 2=钻石链与支线, 3=下界末地, 4=其余frontier兜底
    task: str
    extra_tools: tuple[str, ...] = ()
    advancement_id: str | None = None
    budget_class: str = "medium"
    pre_ensure: tuple[tuple[str, int], ...] = ()
    pre_equip: tuple[tuple[str, str], ...] = ()
    post_ensure_task: str | None = None

    def is_objectively_satisfied(self, completed_advs: set[str], bag_counts: dict[str, int]) -> bool:
        """Objective completion predicate — NEVER trusts historical advancements on `bootstrap_*` or LLM claims!"""
        if self.key == "bootstrap_stone_age":
            return highest_pickaxe_tier(bag_counts) >= 2
        if self.key == "bootstrap_iron_age":
            return highest_pickaxe_tier(bag_counts) >= 3
        if self.advancement_id:
            return self.advancement_id in completed_advs
        return False


@dataclasses.dataclass
class WorldJob:
    job_id: str
    kind: str
    dim: str
    anchor_pos: list[int]
    furnaces: list[dict[str, Any]]
    input_item: str
    output_item: str
    total_count: int
    started_at: float
    ready_at: float
    parent_target_key: str | None = None


@dataclasses.dataclass
class SuspendedEpisode:
    target: CurriculumTarget
    remaining_calls: int
    remaining_timeout_s: float
    anchor_pos: list[float] | None
    reason: str
    progress_digest: str
    waiting_job_id: str | None = None
    preempted_by_key: str | None = None


class WorldJobRegistry:
    """Tracks asynchronous furnace/station world jobs, `in_conversion_counts`, and 80m simulation leashes."""

    def __init__(self) -> None:
        self._seq = 0
        self.jobs: dict[str, WorldJob] = {}

    def register_furnace_job(
        self,
        *,
        dim: str,
        furnaces: list[dict[str, Any]],
        input_item: str,
        output_item: str,
        total_count: int,
        ready_at: float,
        parent_target_key: str | None = None,
    ) -> WorldJob:
        self._seq += 1
        jid = f"fjob-{self._seq}"
        anchor = list(furnaces[0]["pos"]) if furnaces and isinstance(furnaces[0].get("pos"), list) else [0, 64, 0]
        job = WorldJob(
            job_id=jid,
            kind="furnace",
            dim=normalize_dimension(dim),
            anchor_pos=[int(anchor[0]), int(anchor[1]), int(anchor[2])],
            furnaces=list(furnaces),
            input_item=input_item,
            output_item=output_item,
            total_count=int(total_count),
            started_at=time.monotonic(),
            ready_at=float(ready_at),
            parent_target_key=parent_target_key,
        )
        self.jobs[jid] = job
        return job

    @staticmethod
    def _horiz_dist(p1: Sequence[float] | None, p2: Sequence[float]) -> float:
        if p1 is None or len(p1) < 3:
            return 0.0
        return math.hypot(float(p1[0]) - float(p2[0]), float(p1[2]) - float(p2[2]))

    def find_jobs_for_output(
        self,
        output_item: str,
        *,
        origin: list[float] | tuple[float, float, float] | None = None,
        dim: str = "overworld",
        max_dist: float = 96.0,
    ) -> list[WorldJob]:
        norm_dim = normalize_dimension(dim)
        hits = [
            j
            for j in self.jobs.values()
            if j.dim == norm_dim
            and j.output_item == output_item
            and (origin is None or self._horiz_dist(origin, j.anchor_pos) <= max_dist)
        ]
        hits.sort(key=lambda j: j.ready_at)
        return hits

    def in_conversion_counts(
        self,
        *,
        origin: list[float] | tuple[float, float, float] | None = None,
        dim: str = "overworld",
        max_dist: float = 96.0,
        world_memory: WorldMemory | None = None,
    ) -> dict[str, int]:
        norm_dim = normalize_dimension(dim)
        counts: dict[str, int] = {}
        for j in self.jobs.values():
            if j.dim != norm_dim:
                continue
            if origin is not None and self._horiz_dist(origin, j.anchor_pos) > max_dist:
                continue
            counts[j.output_item] = counts.get(j.output_item, 0) + int(j.total_count)
        if world_memory is not None and hasattr(world_memory, "get_in_conversion_counts"):
            try:
                ext = world_memory.get_in_conversion_counts(origin=origin, dim=norm_dim, max_dist=max_dist)
                for k, v in (ext or {}).items():
                    counts[k] = max(counts.get(k, 0), int(v or 0))
            except Exception:
                pass
        return counts

    def active_leash(
        self,
        *,
        dim: str = "overworld",
        now: float | None = None,
    ) -> tuple[list[int], float] | None:
        """Return `(anchor_pos, 80.0)` simulation-distance leash when an unready furnace job is burning."""
        now_t = time.monotonic() if now is None else now
        norm_dim = normalize_dimension(dim)
        burning = [j for j in self.jobs.values() if j.dim == norm_dim and j.ready_at > now_t]
        if not burning:
            return None
        earliest = min(burning, key=lambda j: j.ready_at)
        return list(earliest.anchor_pos), 80.0

    def ready_jobs(
        self,
        *,
        origin: list[float] | tuple[float, float, float] | None = None,
        dim: str = "overworld",
        now: float | None = None,
        max_dist: float = 96.0,
    ) -> list[WorldJob]:
        now_t = time.monotonic() if now is None else now
        norm_dim = normalize_dimension(dim)
        out = [
            j
            for j in self.jobs.values()
            if j.dim == norm_dim
            and now_t >= j.ready_at
            and (origin is None or self._horiz_dist(origin, j.anchor_pos) <= max_dist)
        ]
        out.sort(key=lambda j: j.ready_at)
        return out

    def collect_job(self, skills: Any, job_id: str, *, wait_remaining_s: float = 12.0) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if job is None:
            return {"ok": False, "error": "unknown_job"}
        try:
            res = collect_smelt_batch(skills, job.furnaces, wait_remaining_s=wait_remaining_s)
        except (httpx.HTTPError, ApiError, TimeoutError, OSError) as exc:
            job.ready_at = max(job.ready_at, time.monotonic() + 10.0)
            return {
                "ok": False,
                "deferred": True,
                "still_burning": True,
                "error": f"{type(exc).__name__}: {exc}",
            }
        if res.get("ok") and not res.get("still_burning"):
            self.jobs.pop(job_id, None)
        elif isinstance(res.get("remaining_furnaces"), list) and res["remaining_furnaces"]:
            job.furnaces = list(res["remaining_furnaces"])
        return res

    def collect_ready_jobs(
        self,
        skills: Any,
        *,
        origin: list[float] | tuple[float, float, float] | None = None,
        dim: str = "overworld",
        now: float | None = None,
        max_dist: float = 96.0,
    ) -> list[dict[str, Any]]:
        collected_reports: list[dict[str, Any]] = []
        for rjob in self.ready_jobs(origin=origin, dim=dim, now=now, max_dist=max_dist):
            rep = self.collect_job(skills, rjob.job_id, wait_remaining_s=6.0)
            collected_reports.append({"job_id": rjob.job_id, "output_item": rjob.output_item, **rep})
        return collected_reports


from typing import Sequence  # noqa: E402


def resolve_episode_budget(
    target: CurriculumTarget,
    *,
    explicit_max_calls: int | None = None,
    explicit_timeout_s: float | None = None,
) -> tuple[int, float]:
    """Resolve `(max_calls, timeout_s)` dynamically from `target.budget_class` unless overridden."""
    prof_calls, prof_timeout = EPISODE_BUDGET_PROFILES.get(target.budget_class, EPISODE_BUDGET_PROFILES["medium"])
    calls = max(1, int(explicit_max_calls)) if explicit_max_calls is not None else prof_calls
    timeout_s = max(10.0, float(explicit_timeout_s)) if explicit_timeout_s is not None else prof_timeout
    return calls, timeout_s


# 优先级剧本库：客观镐级硬前置 + `post_ensure_task` 终局纯交互微文案
CURRICULUM_PLAYBOOKS: dict[str, CurriculumTarget] = {
    "bootstrap_stone_age": CurriculumTarget(
        key="bootstrap_stone_age",
        title="Day 1 早晨石器与据点箱：半组原木/木斧/石镐/据点留底箱",
        points=10,
        tier=0,
        budget_class="short",
        pre_ensure=(("stone_pickaxe", 1),),
        task=(
            "确保完成 Day 1 早晨石器与据点箱基建：0) 若包内已有 cobblestone>=3 且有木棍/木板或工作台，直接就地调 mc_skill_craft_gear('stone_pickaxe')，切勿在地下砍树；"
            "0.5) 若身处地下(Y<55)且无可用镐且无原木/木板/木棍，严禁在地下反复扫树，立即调 mc_skill_unstick 或沿矿道向上返回地表；"
            "1) 若在水中先调 mc_skill_unstick 上岸；"
            "2) 在地表先调 mc_skill_harvest_logs(target_logs=6) 速砍 1~2 棵树（严禁徒手硬砍 16 根，凑足 4~6 根原木立刻合工作台+wooden_pickaxe，挖 14 块圆石直出 2 把 stone_pickaxe + stone_axe + furnace；有了石斧再按需补 6~8 根原木速度快 4 倍；若 32m 内无树/出生点被砍秃/遇 dig_unconfirmed 保护区，立即调 mc_skill_scout_surface(direction='auto', target_types=['end_portal_frame'], max_duration_s=40) 强行跑出 100m+ 到新林区再砍树，或若已知远处树干坐标直接 mc_move_to 走过去，严禁在原地反复扫树或空手挖石头！）；"
            "3) 合工作台、wooden_pickaxe（挖 14+ 圆石后立刻升级 2 把 stone_pickaxe + stone_axe/stone_sword + furnace）；"
            "4) 挖掘至少 14 块圆石合出 2 把 stone_pickaxe（确保下矿 Y=16 不断镐）、stone_axe（跳劈可高伤收猪/牛/羊且砍树极快）与 furnace；"
            "5) 若在出生安全地表且木板充足，顺手合 1 个 chest 并放置为据点箱，把多余原木（随身留 6~8 块）存箱留底，防死亡爆装返贫。"
        ),
        extra_tools=("mc_skill_container", "mc_skill_scout_surface"),
        advancement_id="minecraft:story/upgrade_tools",
    ),
    "bootstrap_iron_age": CurriculumTarget(
        key="bootstrap_iron_age",
        title="Day 1 铁层过夜发育：封口下矿凑 6~8 铁+煤，合出铁镐+盾牌+铁甲",
        points=10,
        tier=0,
        budget_class="medium",
        # D3 根治：保底 2 把石镐（总耐久 262，覆盖从地表 Y=70 挖阶梯至 Y=16 的 ~162 格消耗，防半路爆镐软锁回石器）
        pre_ensure=(("stone_pickaxe", 2),),
        task=(
            "在 Y=16 铁/煤层安稳完成铁器发育（第 1 晚待在铁层过夜，严禁第 1 晚下 Y=-54 挖钻或半夜盲目回地表）：1) 仅当 HUD/记忆明确列出附近已有箱子坐标且含备用铁镐/铁锭时才调 mc_skill_container(action='take', x=..., y=..., z=..., items=...) 取回（无已知箱子坐标时直接跳过，严禁盲调 mc_skill_container）；"
            "1.5) 下矿前若身处地表(Y>=55)且原木/木板折合不足 4 根原木严禁硬下井（底层会因缺工作台/燃料拦截），先补足 >=4 原木；若身陷水坑/低洼或 mc_skill_harvest_logs 报 unreachable_targets/time_budget 禁止原地重试，先调 mc_skill_unstick() 脱困上岸，再水平转移 24~32 格换干地树林；"
            "2) 禁止手动调 mc_skill_staircase(down) 下挖！直接调用 mc_skill_mine_dfs(action='explore', target='iron', target_y=16, goal_count=8, max_duration_s=90) 自动安全下井并雷达采铁，凑齐 6~8 块 raw_iron 与至少 8 块 coal/charcoal（严禁夜晚无甲 climb_out 爬回地表，也严禁在地下调 mine_dfs(action='reset')）；"
            "3) 一旦在地下凑齐 >=3 块 raw_iron（理想 6~8 块），立即就地调 mc_skill_smelt('raw_iron', count=...) 熔炼铁锭（严禁浪费时间烧 raw_copper；包内有生肉可顺手烤熟）；"
            "4) 首 3 块铁锭必须先调 mc_skill_craft_gear('iron_pickaxe') 锁 story/iron_tools（无 iron_pickaxe 前严禁先合 iron_sword！）；铁锭充裕时再合 shield、iron_sword 与 1 件铁甲即收工。"
        ),
        post_ensure_task=(
            "石镐已备妥：先看实时HUD的16m暴露列表，若已有暴露 iron_ore/deepslate_iron_ore 直接调 mc_skill_mine_blocks(['iron_ore', 'deepslate_iron_ore'], count=6) 采入；"
            "否则直接调 mc_skill_mine_dfs(action='explore', target='iron', target_y=16, goal_count=8, max_duration_s=90) 自动下井在铁/煤层发育（禁止手动调 mc_skill_staircase 下挖，也严禁夜晚无甲 climb_out 回地表）；凑齐 >=3 块 raw_iron 立即就地 mc_skill_smelt('raw_iron', count=...)（严禁烧 raw_copper）-> 首 3 块铁锭必须先合 mc_skill_craft_gear('iron_pickaxe')（无铁镐前严禁先合 iron_sword），余铁再出 shield/铁甲，成型即收工。"
        ),
        extra_tools=("mc_skill_container", "mc_skill_unstick"),
        advancement_id="minecraft:story/iron_tools",
    ),
    "minecraft:story/shiny_gear": CurriculumTarget(
        key="minecraft:story/shiny_gear",
        title="60分深潜钻石套餐：首4钻合 diamond_boots 锁分 + 150s 有界顺采",
        points=60,
        tier=1,
        budget_class="deep",
        pre_ensure=(("iron_pickaxe", 1), ("stone_pickaxe", 1), ("any_planks", 8)),
        pre_equip=(),
        task=(
            "执行 Y=-54 深潜钻石套餐（目标 story/mine_diamond 15分 + story/shiny_gear 60分）："
            "1) 确认包内有 iron_pickaxe 与备用 stone_pickaxe；"
            "2) 禁止手动 staircase 下挖，直接调 mc_skill_mine_dfs(action='explore', target='diamond', target_y=-54, goal_count=4, max_duration_s=90) 自动下井并雷达探钻；"
            "3) 一旦包内凑满首 4 颗 diamond，**第一时间立即就地调 mc_skill_craft_gear('diamond_boots', equip_slot='feet') 先锁定 75 分**！"
            "4) 穿好钻石靴后在主控允许的 150s 顺采窗口内顺采额外至多 5 颗钻石备钻镐/附魔台，富余矿产回地表后统一调 mc_skill_container(action='put', block='barrel') 存入唯一基地木桶留底。"
        ),
        post_ensure_task=(
            "铁镐与备用石镐已齐备：直接持续调用 mc_skill_mine_dfs(action='explore', target='diamond', target_y=-54, goal_count=4, max_duration_s=90) 深潜采钻"
            "（注意从地表/中层下探至 Y=-54 约需连续 10~12 次 explore 时间片，到达 Y=-54 后继续调 explore 会自动展开鱼骨支巷，严禁在深层调 reset 或 climb_out！）；"
            "一旦包内凑满首 4 颗 diamond，立即就地调 mc_skill_craft_gear('diamond_boots', equip_slot='feet') 穿戴锁住 75 分。"
        ),
        extra_tools=("mc_skill_container", "mc_skill_unstick"),
        advancement_id="minecraft:story/shiny_gear",
    ),
    "minecraft:story/mine_diamond": CurriculumTarget(
        key="minecraft:story/mine_diamond",
        title="15分：Y=-54 深层挖掘首颗钻石",
        points=15,
        tier=2,
        budget_class="deep",
        pre_ensure=(("iron_pickaxe", 1),),
        task=(
            "持有 iron_pickaxe 调 mc_skill_mine_dfs(action='explore', target='diamond', target_y=-54, goal_count=4, max_duration_s=90) 寻找并挖掘 diamond_ore，确保钻石真实入包解锁 story/mine_diamond。"
        ),
        advancement_id="minecraft:story/mine_diamond",
    ),
    "minecraft:adventure/use_lodestone": CurriculumTarget(
        key="minecraft:adventure/use_lodestone",
        title="15分：1.21.11 便宜磁石合成+指南针绑定",
        points=15,
        tier=1,
        budget_class="medium",
        pre_ensure=(("lodestone", 1), ("compass", 1)),
        task=(
            "解锁 adventure/use_lodestone(15分)：在 1.21.11 中磁石(lodestone)仅需 1 铁锭 + 8 个錾制石砖(chiseled_stone_bricks)，指南针(compass)需 4 铁锭 + 1 红石；"
            "收集 12 圆石烧成 12 stone -> 12 stone_bricks -> 18 stone_brick_slab -> 8 chiseled_stone_bricks，"
            "与 5 铁锭、1 红石合出 lodestone 与 compass，放下 lodestone 后手持 compass 调 mc_interact(x,y,z,item='compass')。"
            "【防超额投炉】累计确认背包已有 >=12 个 stone（或等效石砖/錾制石砖）时立即停炉转合成，严禁继续投炉烧圆石；不足 12 时先查并取原炉余货，仅按实际缺口补料。"
        ),
        post_ensure_task=(
            "解锁 adventure/use_lodestone(15分)：背包已备齐 lodestone×1 与 compass×1（无需再去箱子取料或烧石头！）！"
            "第1步：直接调 mc_place(item='lodestone')（切勿传 x/y/z，系统会自动在身旁空格放下并返回 placed pos）；"
            "第2步：读取 mc_place 返回的 pos=[px, py, pz]，调 mc_interact(x=px, y=py, z=pz, item='compass') 完成绑定。"
        ),
        extra_tools=("mc_interact",),
        advancement_id="minecraft:adventure/use_lodestone",
    ),
    "minecraft:story/lava_bucket": CurriculumTarget(
        key="minecraft:story/lava_bucket",
        title="15分：铁桶装岩浆",
        points=15,
        tier=1,
        budget_class="short",
        pre_ensure=(("bucket", 1),),
        task=(
            "解锁 story/lava_bucket(15分)：确保有 3 铁锭合 bucket，寻找附近露头或地下静止 lava（先用 mc_find_blocks(types=['lava'], radius=48)），"
            "走到岩浆旁安全位置手持 bucket 调 mc_interact(x,y,z,item='bucket') 装取 lava_bucket。"
        ),
        post_ensure_task=(
            "解锁 story/lava_bucket(15分)：背包已备好空铁桶 bucket×1，先靠近至 |dy|<=2 干燥岸边取静止源头(level=0)调 mc_interact(x,y,z,item='bucket') 舀取岩浆入包；"
            "遇 fluid_blocked_by_wall 侧向挖通，地下移动务必传 y 或用 mc_skill_tunnel，严禁省略 y 爬回地表或调 mc_skill_mine_dfs 找岩浆。"
        ),
        extra_tools=("mc_interact",),
        advancement_id="minecraft:story/lava_bucket",
    ),
    "minecraft:story/form_obsidian": CurriculumTarget(
        key="minecraft:story/form_obsidian",
        title="15分：钻石镐采集黑曜石入包",
        points=15,
        tier=1,
        budget_class="medium",
        pre_ensure=(("diamond_pickaxe", 1),),
        task=(
            "解锁 story/form_obsidian(15分)：原版要求将 obsidian 物品采集入包（仅生成黑曜石方块不触发，且必须使用 diamond_pickaxe 挖掘）；"
            "持 diamond_pickaxe 挖掘现成 obsidian（或用水桶浇静止岩浆生成后再用 diamond_pickaxe 挖取入包）。"
        ),
        post_ensure_task=(
            "解锁 story/form_obsidian(15分)：背包已备好 diamond_pickaxe！先调 mc_find_blocks(types=['obsidian', 'lava', 'water'], radius=48) 搜索："
            "1) 若已有现成 obsidian，走近安全侧调 mc_skill_mine_blocks(['obsidian'], count=1) 挖入背包；"
            "2) 若只有静止 lava 而无现成 obsidian：若附近有 water，用铁锭合 bucket 对 water 装水浇在静止 lava 旁侧方块硬化为 obsidian 后挖入背包；"
            "若当前在深层地下(Y<45)且 48m 内既无 obsidian 也无 water，可先用 bucket 舀一桶 lava_bucket 带走，再调 mc_skill_staircase(direction='north', steps=16, vertical='up') 分段回到地表水源(Y>=58)旁浇铸采集。"
        ),
        extra_tools=("mc_interact",),
        advancement_id="minecraft:story/form_obsidian",
    ),
    "minecraft:husbandry/make_a_sign_glow": CurriculumTarget(
        key="minecraft:husbandry/make_a_sign_glow",
        title="30分：发光墨囊涂亮木告示牌",
        points=30,
        tier=2,
        budget_class="medium",
        task=(
            "解锁 husbandry/make_a_sign_glow(30分)：寻找地下水池或海沟中的 glow_squid 击杀拾取 glow_ink_sac，"
            "合成并放置任意木告示牌(如 oak_sign)，手持 glow_ink_sac 对告示牌调 mc_interact(x,y,z,item='glow_ink_sac')。"
        ),
        extra_tools=("mc_interact", "mc_attack"),
        advancement_id="minecraft:husbandry/make_a_sign_glow",
    ),
    "minecraft:husbandry/tactical_fishing": CurriculumTarget(
        key="minecraft:husbandry/tactical_fishing",
        title="15分：水桶装鱼",
        points=15,
        tier=1,
        budget_class="short",
        pre_ensure=(("bucket", 1),),
        task=(
            "解锁 husbandry/tactical_fishing(15分)：备好 water_bucket，扫描水域中的 cod/salmon/tropical_fish 实体，走近后手持 water_bucket 调 mc_interact(entity_id=..., item='water_bucket')。"
        ),
        post_ensure_task=(
            "解锁 husbandry/tactical_fishing(15分)：背包已有 bucket，先对水源 mc_interact 装满成 water_bucket，再走近水中 cod/salmon/tropical_fish 调 mc_interact(entity_id=..., item='water_bucket')。"
        ),
        extra_tools=("mc_interact",),
        advancement_id="minecraft:husbandry/tactical_fishing",
    ),
    "minecraft:adventure/crafters_crafting_crafters": CurriculumTarget(
        key="minecraft:adventure/crafters_crafting_crafters",
        title="15分：合成器套娃合成合成器",
        points=15,
        tier=1,
        budget_class="medium",
        pre_ensure=(("crafter", 1), ("lever", 1), ("iron_ingot", 5), ("crafting_table", 1), ("redstone", 1), ("dropper", 1)),
        task=(
            "解锁 adventure/crafters_crafting_crafters(15分)：准备 1 个已合成的 crafter + 第 2 个 crafter 的配方原料（5 iron_ingot + 1 crafting_table + 1 redstone + 1 dropper），"
            "放置第 1 个 crafter 并用 mc_window_act 按槽位摆入 crafter 配方、接红石脉冲（如 redstone_torch/lever）激活产出。"
        ),
        post_ensure_task=(
            "解锁 adventure/crafters_crafting_crafters(15分)：背包已备齐 crafter×1 及第二套配方原料（5 iron_ingot + 1 crafting_table + 1 redstone + 1 dropper），"
            "直接放置 crafter，调 mc_window_act 按 3x3 槽位摆入配方并在旁边放置 lever/redstone_torch 触发红石脉冲吐出新 crafter。"
        ),
        extra_tools=("mc_interact", "mc_window_view", "mc_window_act"),
        advancement_id="minecraft:adventure/crafters_crafting_crafters",
    ),
    "minecraft:adventure/ol_betsy": CurriculumTarget(
        key="minecraft:adventure/ol_betsy",
        title="15分：制作弩并装填发射",
        points=15,
        tier=1,
        budget_class="short",
        task=(
            "解锁 adventure/ol_betsy(15分)：收集 3 stick + 2 string + 1 iron_ingot + 1 tripwire_hook 合 crossbow 与箭矢(arrow)，"
            "用 mc_shoot(weapon='crossbow', ...) 瞄准附近实体或方块装填发射。"
        ),
        extra_tools=("mc_shoot",),
        advancement_id="minecraft:adventure/ol_betsy",
    ),
    "minecraft:story/deflect_arrow": CurriculumTarget(
        key="minecraft:story/deflect_arrow",
        title="15分：举盾弹反骷髅箭矢",
        points=15,
        tier=2,
        budget_class="short",
        pre_ensure=(("shield", 1),),
        pre_equip=(("shield", "off-hand"),),
        task=(
            "解锁 story/deflect_arrow(15分)：确认副手已装备 shield，寻找附近 skeleton 面向其朝向，用 mc_posture(shield=True) 举盾等待弹反箭矢。"
        ),
        post_ensure_task=(
            "解锁 story/deflect_arrow(15分)：副手已装备好 shield，寻找附近 skeleton 对准其视线调 mc_posture(shield=True) 弹反一箭即可。"
        ),
        extra_tools=("mc_posture", "mc_attack", "mc_look"),
        advancement_id="minecraft:story/deflect_arrow",
    ),
    "minecraft:story/obtain_armor": CurriculumTarget(
        key="minecraft:story/obtain_armor",
        title="5分：制作并穿戴任一铁护甲",
        points=5,
        tier=2,
        budget_class="micro",
        pre_ensure=(("iron_boots", 1),),
        pre_equip=(),
        task="用现有铁锭调 mc_skill_craft_gear('iron_boots')（仅需4铁锭入包即触发 story/obtain_armor）。",
        post_ensure_task="iron_boots 已合成入包，检查进度即可完成 story/obtain_armor。",
        advancement_id="minecraft:story/obtain_armor",
    ),
    "minecraft:adventure/sleep_in_bed": CurriculumTarget(
        key="minecraft:adventure/sleep_in_bed",
        title="5分：做床并绑定/入睡",
        points=5,
        tier=2,
        budget_class="short",
        task="收集 3 羊毛+3木板合 white_bed（或前往村庄已有床）放置，调 mc_skill_bind_bed。",
        extra_tools=("mc_skill_bind_bed",),
        advancement_id="minecraft:adventure/sleep_in_bed",
    ),
    "minecraft:adventure/trade": CurriculumTarget(
        key="minecraft:adventure/trade",
        title="15分：与村民完成一次交易",
        points=15,
        tier=2,
        budget_class="short",
        task=(
            "解锁 adventure/trade(15分)：前往已知村民聚落扫描 villager，直接调 mc_skill_trade(entity_id=...) 自动靠近并查看/执行任意 available=true 交易；"
            "若返回 no_affordable_trade，优先就地凑最便宜材料：农民收 20 wheat（拆村庄 3 块 hay_block 合 27 小麦）、制箭师收 32 stick（4 原木即出）、铁匠收 15 coal/4 iron_ingot；若缺绿宝石可先用 mc_skill_container 翻村庄箱子找 emerald/wheat；"
            "若村民返回 no_window（无业/睡觉）或全为昂贵职业，严禁对同一 entity_id 重试，改换其他村民，或在无业村民旁放 composter(7木台阶->农民) / fletching_table(4木板+2燧石->制箭师) 让其就职后成交！"
        ),
        extra_tools=("mc_skill_trade", "mc_window_view", "mc_skill_container", "mc_place"),
        advancement_id="minecraft:adventure/trade",
    ),
    "minecraft:adventure/kill_a_mob": CurriculumTarget(
        key="minecraft:adventure/kill_a_mob",
        title="5分：击杀任意敌对生物",
        points=5,
        tier=2,
        budget_class="short",
        task="装备最高近战剑/斧与盾，扫描附近敌对生物（僵尸/蜘蛛/骷髅）并安全击杀，注意低血量进掩体恢复。（未完成 diamond_boots 与 diamond_pickaxe 前严禁消耗钻石合成 diamond_sword！）",
        extra_tools=("mc_posture",),
        advancement_id="minecraft:adventure/kill_a_mob",
    ),
    "minecraft:husbandry/plant_seed": CurriculumTarget(
        key="minecraft:husbandry/plant_seed",
        title="5分：锄地播种小麦",
        points=5,
        tier=2,
        budget_class="micro",
        task="合一把 wooden_hoe/stone_hoe 并打草获取 wheat_seeds，在泥土/草方块旁水源附近右键锄地并 mc_interact 播种。",
        extra_tools=("mc_interact",),
        advancement_id="minecraft:husbandry/plant_seed",
    ),
    "minecraft:husbandry/breed_an_animal": CurriculumTarget(
        key="minecraft:husbandry/breed_an_animal",
        title="5分：繁殖一对动物",
        points=5,
        tier=2,
        budget_class="short",
        task="找到两只同种动物（牛/羊用 wheat，猪用 carrot/potato，鸡用 wheat_seeds），分别走近调 mc_interact 喂食配对繁殖。",
        extra_tools=("mc_interact",),
        advancement_id="minecraft:husbandry/breed_an_animal",
    ),
    "minecraft:story/enchant_item": CurriculumTarget(
        key="minecraft:story/enchant_item",
        title="30分：制造附魔台完成一次附魔",
        points=30,
        tier=2,
        budget_class="short",
        pre_ensure=(("enchanting_table", 1),),
        task=(
            "解锁 story/enchant_item(30分)：放置 enchanting_table 后备好 lapis_lazuli 与待附魔铁/钻装备，直接调 mc_skill_enchant(item=..., option=0) 完成附魔；若因刚死亡经验为 0 级报错，先就近和村民交易 1–2 次或取熔炉/挖 3 块煤矿补足 1–3 级经验再附魔。"
        ),
        post_ensure_task=(
            "解锁 story/enchant_item(30分)：附魔台已就绪，放置后直接调 mc_skill_enchant(item=..., option=0) 完成一次附魔（严禁手搓 mc_window_act 猜附魔槽）。"
        ),
        extra_tools=("mc_skill_enchant", "mc_place"),
        advancement_id="minecraft:story/enchant_item",
    ),
    "minecraft:adventure/summon_iron_golem": CurriculumTarget(
        key="minecraft:adventure/summon_iron_golem",
        title="30分：搭建 T 型铁块与雕刻南瓜召唤铁傀儡",
        points=30,
        tier=2,
        budget_class="short",
        pre_ensure=(("iron_block", 4), ("shears", 1)),
        task=(
            "解锁 adventure/summon_iron_golem(30分)：当有 36 铁锭(4 iron_block) 与 carved_pumpkin（用剪刀 mc_interact 南瓜）时，搭建 T 字底座并顶置 carved_pumpkin。"
        ),
        post_ensure_task=(
            "背包已备齐 4 个 iron_block 与 shears：寻找南瓜用 shears 调 mc_interact 剪出 carved_pumpkin，摆好 4 铁块 T 字形最后在顶端放置 carved_pumpkin。"
        ),
        extra_tools=("mc_interact",),
        advancement_id="minecraft:adventure/summon_iron_golem",
    ),
    "minecraft:story/enter_the_nether": CurriculumTarget(
        key="minecraft:story/enter_the_nether",
        title="30分：搭建并点燃下界传送门进入下界",
        points=30,
        tier=3,
        budget_class="expedition",
        pre_ensure=(("obsidian", 10), ("flint_and_steel", 1)),
        task=(
            "解锁 story/enter_the_nether(30分)：准备至少 10 块 obsidian 与 flint_and_steel 后，直接调用 mc_skill_build_portal() 一键清地、搭建 4x5 黑曜石门框、点火并走入传送门进入下界。"
            "【严禁悖论】mc_skill_mine_dfs 内置强制躲避岩浆，严禁用 mc_skill_mine_dfs 找岩浆池！若缺黑曜石/岩浆，请优先利用已知岩浆地标、mc_skill_scout_surface 找地表岩浆池或 mc_find_blocks(types=['lava','obsidian']) + 水桶浇铸。"
        ),
        post_ensure_task=(
            "背包已备齐 obsidian>=10 与 flint_and_steel！严禁再去挖矿或找铁，请立即调用 mc_skill_build_portal() 一键搭建 4x5 黑曜石传送门、点火并步入下界！"
        ),
        extra_tools=("mc_skill_build_portal", "mc_interact", "mc_posture"),
        advancement_id="minecraft:story/enter_the_nether",
    ),
    "minecraft:nether/distract_piglin": CurriculumTarget(
        key="minecraft:nether/distract_piglin",
        title="5分：用金锭转移猪灵注意力（下界）",
        points=5,
        tier=3,
        budget_class="short",
        task=(
            "解锁 nether/distract_piglin(5分)：在下界先确保穿戴 golden_boots（避免猪灵敌对），扫描附近 piglin 实体，"
            "靠近至 6 格内用 mc_interact(entity_id=..., item='gold_ingot') 或丢出 1 个 gold_ingot 让猪灵拾取交易即可解锁。"
        ),
        extra_tools=("mc_interact", "mc_drop"),
        advancement_id="minecraft:nether/distract_piglin",
    ),
    "minecraft:nether/find_fortress": CurriculumTarget(
        key="minecraft:nether/find_fortress",
        title="30分：在下界探索并定位下界要塞",
        points=30,
        tier=2,
        budget_class="expedition",
        task=(
            "解锁 nether/find_fortress(30分)：当前已身处下界，请勿穿回主世界传送门！"
            "优先调用 mc_skill_scout_surface(direction='auto', target_types=['nether_bricks','nether_brick_fence','spawner','nether_wart','blaze'], max_duration_s=45) "
            "沿安全实心下界岩地形高速推进并自动避开岩浆/岩浆块/悬崖；命中地狱砖或烈焰人后立即切入要塞区域即可解锁。"
        ),
        extra_tools=("mc_posture", "mc_skill_scout_surface"),
        advancement_id="minecraft:nether/find_fortress",
    ),
    "minecraft:nether/obtain_blaze_rod": CurriculumTarget(
        key="minecraft:nether/obtain_blaze_rod",
        title="30分：下界要塞击杀烈焰人并拾取烈焰棒（解锁酿造与末影之眼）",
        points=30,
        tier=2,
        budget_class="expedition",
        task=(
            "解锁 nether/obtain_blaze_rod(30分)：已在下界要塞附近，请勿穿回主世界！"
            "1) 调 mc_get_entities(radius=64) 与 mc_find_blocks(radius=128, types=['spawner','nether_bricks','nether_wart']) 定位烈焰人或刷怪笼；"
            "2) 遇到要塞走廊断桥/缺口返回 path_not_found 时，严禁原地连刷 mc_get_block！立即沿另一条相连走廊绕行、或在安全处铺 1~3 格方块越过窄缺口；"
            "3) **硬规则——锁定单只集火（严禁雨露均沾换目标！）**：看到 24m 内有 blaze 后，选定**唯一 1 个 blaze_id**，连续攻击该同一 ID 直到其消失（需要 3~4 剑或 3 发满蓄力箭）：若同层 <=8m 且 |dy|<=2，优先直接连调 mc_attack(entity_id=<同一blaze_id>) 或 mc_skill_combat(mode='rush', target_name='blaze', max_time_s=8) 贴身砍死秒吸掉落；若浮空/远距 >8m 且无遮挡，连调 3 次 mc_shoot(weapon='bow', entity_id=<同一blaze_id>, charge_ms=1100) 集火点杀；遇遮挡先侧移 5~10 格绕出墙角；"
            "4) 远射或近战击杀 blaze 后，立即调 mc_get_entities(radius=32, types=['item']) 查找掉落的 blaze_rod！若掉落物在 10~32m 外，先 mc_move_to 走到其 6m 内再调 mc_skill_collect_drops(radius=16, item_types=['blaze_rod'])；烈焰棒掉率 50%，若本只未掉立即继续射杀下一只（顺路看到 nether_wart 一并采收）。"
        ),
        extra_tools=("mc_skill_combat", "mc_posture", "mc_skill_collect_drops", "mc_place"),
        advancement_id="minecraft:nether/obtain_blaze_rod",
    ),
    "minecraft:story/follow_ender_eye": CurriculumTarget(
        key="minecraft:story/follow_ender_eye",
        title="60分：掷末影之眼定位并进入主世界要塞（直通末地传送门）",
        points=60,
        tier=3,
        budget_class="expedition",
        task=(
            "解锁 story/follow_ender_eye(60分) 并顺势推进至末地传送门（使用【2眼三角定位】，严禁调用 mc_skill_collect_drops 捡眼！）："
            "1) 选定主手调 mc_use_item(item='ender_eye') 掷出第 1 颗末影之眼，读取返回体中的 suggested_second_throw_direction 与 suggested_second_throw_xz；"
            "2) 沿垂直方向 suggested_second_throw_direction 移动 60~80 格（mc_move_to 或 mc_skill_scout_surface）后掷出第 2 颗末影之眼，系统会自动返回精确的 triangulated_stronghold_xz（要塞估算坐标）与 triangulated_direction；"
            "3) 拿到 triangulated_stronghold_xz 后，严禁中途再反复掷眼！直接沿 triangulated_direction 用 mc_skill_scout_surface(direction=<triangulated_direction>, target_types=['end_portal_frame'], max_duration_s=45, step_dist=32) 或 mc_move_to 直线奔赴该坐标上方（距目标 <=30m 时最多掷 1 颗确认）；"
            "4) 抵达要塞坐标上方或返回 eye_went_down=true（钻地）时，立即连续调用 mc_skill_staircase(vertical='down', steps=16) 下挖至 Y=10~-10，每挖一段调 mc_find_blocks(types=['stone_bricks','mossy_stone_bricks','cracked_stone_bricks','iron_bars','end_portal_frame'], radius=24) 探测，扫到要塞砖墙/传送门框架后直接挖通进入房间即解锁 60 分！"
        ),
        extra_tools=("mc_use_item", "mc_skill_scout_surface", "mc_interact", "mc_posture"),
        advancement_id="minecraft:story/follow_ender_eye",
    ),
    "minecraft:story/enter_the_end": CurriculumTarget(
        key="minecraft:story/enter_the_end",
        title="60分：定位要塞传送门房、补齐末影之眼并跳入末地传送门",
        points=60,
        tier=2,
        budget_class="expedition",
        task=(
            "解锁 story/enter_the_end(60分)（已进入主世界要塞，请全力直冲传送门房！）："
            "1) 先调 mc_find_blocks(types=['end_portal_frame', 'end_portal'], radius=64, limit=20) 锁定传送门框架坐标及其 properties.eye 状态；若 64m 未扫到，沿要塞石砖走廊推进 25m 后再扫；"
            "2) 拿到 end_portal_frame 坐标后，先调 mc_move_to 靠近；若遇门/墙阻断或高度差，优先用 mc_skill_staircase 调齐至与框架同海拔(±2格)并朝目标方向用 mc_dig/mc_skill_tunnel 打通直达传送门房（注意避开框架下方与楼梯口岩浆池！）；"
            "3) 站在框架外侧安全石砖上，对所有 properties.eye 为 false/False 的 end_portal_frame 逐一调用 mc_interact(x=..., y=..., z=..., item='ender_eye') 补齐末影之眼；"
            "4) 一旦 12 颗眼补齐并生成 end_portal，调 mc_find_blocks(types=['end_portal'], radius=16) 拿到中心坐标，直接 mc_move_to 步入 end_portal 即进入末地解锁 60 分！"
        ),
        extra_tools=("mc_interact", "mc_use_item", "mc_skill_tunnel", "mc_skill_staircase", "mc_posture"),
        advancement_id="minecraft:story/enter_the_end",
    ),
}


def score_completed_advancements(completed_ids: set[str] | list[str]) -> tuple[int, dict[str, int]]:
    """根据 RULES.md 精确计算已完成成就集合的当前理论游戏原始分与明细。"""
    total = 0
    breakdown: dict[str, int] = {}
    for adv_id in sorted(set(completed_ids)):
        norm = adv_id if ":" in adv_id else f"minecraft:{adv_id}"
        pts = RULES_ADVANCEMENT_POINTS.get(norm, 0)
        if pts > 0:
            breakdown[norm] = pts
            total += pts
    return total, breakdown


def _infer_extra_tools_for_advancement(adv_id: str, how_to: str = "") -> tuple[str, ...]:
    extra: list[str] = []
    text = f"{adv_id} {how_to}".lower()
    if any(k in text for k in ("interact", "bucket", "lodestone", "sign", "seed", "breed", "tame", "honey", "wax", "flint", "portal", "shears", "boat", "fish")):
        extra.append("mc_interact")
    if any(k in text for k in ("potion", "milk", "ominous", "diet", "eat", "golden_apple", "stew", "kelp", "spyglass", "ender_pearl", "goat_horn", "trident")):
        extra.append("mc_use_item")
    if any(k in text for k in ("shield", "deflect", "sneak", "avoid_vibration")):
        extra.append("mc_posture")
    if any(k in text for k in ("spyglass", "deflect")):
        extra.append("mc_look")
    if any(k in text for k in ("bow", "arrow", "crossbow", "trident", "bullseye", "sniper", "arbalistic", "two_birds")):
        extra.extend(["mc_shoot", "mc_posture"])
    if "enchant" in text or "附魔" in text:
        extra.append("mc_skill_enchant")
    if any(k in text for k in ("trade", "villager", "交易", "村民")):
        extra.extend(["mc_skill_trade", "mc_window_view"])
    if any(k in text for k in ("brew", "酿", "药水")):
        extra.append("mc_skill_brew")
    if any(k in text for k in ("trim", "smithing", "netherite_armor", "锻造", "纹饰", "下界合金")):
        extra.append("mc_skill_smithing")
    if any(k in text for k in ("chest", "loot", "bastion", "箱", "战利品")):
        extra.append("mc_skill_container")
    if any(k in text for k in ("crafter", "decorated_pot", "vault", "bookshelf", "jukebox")):
        extra.extend(["mc_window_view", "mc_window_act"])
    if "bed" in text or "sleep" in text:
        extra.append("mc_skill_bind_bed")
    return tuple(dict.fromkeys(extra))


_LATE_GRIND_FRONTIER_IDS: frozenset[str] = frozenset(
    {
        "minecraft:adventure/crafters_crafting_crafters",  # mc-agent-api returns unsupported_window (minecraft:crafter_3x3)
        "minecraft:adventure/throw_trident",
        "minecraft:adventure/arbalistic",
        "minecraft:adventure/two_birds_one_arrow",
        "minecraft:adventure/sniper_duel",
        "minecraft:adventure/totem_of_undying",
        "minecraft:adventure/voluntary_exile",
        "minecraft:adventure/whos_the_pillager_now",
        # 80 分钟 2048x2048 空岛中极低命中率/强依赖罕见结构的冷门成就，统一压至 tier=3 防插队
        "minecraft:adventure/hero_of_the_village",
        "minecraft:adventure/revaulting",
        "minecraft:adventure/trade_at_world_height",
        "minecraft:adventure/craft_decorated_pot_using_only_sherds",
        "minecraft:adventure/heart_transplanter",
        "minecraft:adventure/kill_mob_near_sculk_catalyst",
        "minecraft:adventure/play_jukebox_in_meadows",
        "minecraft:adventure/trim_with_any_armor_pattern",
        "minecraft:adventure/under_lock_and_key",
        "minecraft:adventure/who_needs_rockets",
        "minecraft:adventure/avoid_vibration",
        "minecraft:adventure/brush_armadillo",
        "minecraft:adventure/bullseye",
        "minecraft:adventure/lighten_up",
        "minecraft:adventure/minecraft_trials_edition",
        "minecraft:adventure/read_power_of_chiseled_bookshelf",
        "minecraft:adventure/salvage_sherd",
        "minecraft:adventure/spyglass_at_ghast",
        "minecraft:adventure/spyglass_at_parrot",
        "minecraft:adventure/walk_on_powder_snow_with_leather_boots",
        "minecraft:husbandry/feed_snifflet",
        "minecraft:husbandry/froglights",
        "minecraft:husbandry/leash_all_frog_variants",
        "minecraft:husbandry/obtain_netherite_hoe",
        "minecraft:husbandry/allay_deliver_cake_to_note_block",
        "minecraft:husbandry/allay_deliver_item_to_player",
        "minecraft:husbandry/axolotl_in_a_bucket",
        "minecraft:husbandry/kill_axolotl_target",
        "minecraft:husbandry/obtain_sniffer_egg",
        "minecraft:husbandry/plant_any_sniffer_seed",
        "minecraft:husbandry/remove_wolf_armor",
        "minecraft:husbandry/repair_wolf_armor",
        "minecraft:husbandry/ride_a_boat_with_a_goat",
        "minecraft:husbandry/silk_touch_nest",
        "minecraft:husbandry/tadpole_in_a_bucket",
        "minecraft:husbandry/place_dried_ghast_in_water",
        "minecraft:husbandry/safely_harvest_honey",
        "minecraft:husbandry/wax_on",
        "minecraft:husbandry/wax_off",
    }
)

# Advancements whose required Minecraft GUI/protocol is currently unsupported by mc-agent-api.
_UNSUPPORTED_API_ADVANCEMENTS: frozenset[str] = frozenset(
    {
        "minecraft:adventure/crafters_crafting_crafters",
    }
)


def is_transient_stream_error_text(err_text: str) -> bool:
    """判断大模型错误信息是否属于可单轮内自动重连的瞬时流式断线/传输/线程退出故障（不含 429/5xx）。"""
    err = (err_text or "").lower()
    markers = (
        "qwen api 连接或读取失败",
        "模型流中断",
        "模型请求线程意外退出",
        "未取得完整响应",
        "timed out",
        "readtimeout",
        "connecttimeout",
        "connecterror",
        "readerror",
        "remoteprotocolerror",
        "connection reset",
        "server disconnected",
    )
    return any(m in err for m in markers)


def is_transient_llm_error_text(err_text: str) -> bool:
    """判断大模型错误信息是否属于可豁免/重连的瞬时网络/限流/流式断线故障。"""
    if is_transient_stream_error_text(err_text):
        return True
    err = (err_text or "").lower()
    rate_or_server_markers = (
        "http 429",
        "http 500",
        "http 502",
        "http 503",
        "http 504",
        "http 520",
        "http 521",
        "http 522",
        "http 523",
        "http 524",
        "http 525",
        "http 526",
        "concurrency limit",
        "simultaneous requests",
    )
    return any(m in err for m in rate_or_server_markers)


def _is_transient_llm_error(report: dict[str, Any]) -> bool:
    if report.get("status") != "runtime_error":
        return False
    return is_transient_llm_error_text(str(report.get("error") or ""))


def _combined_available_counts(
    inv: dict[str, Any],
    world_memory: WorldMemory | None,
    *,
    origin: Sequence[float] | None = None,
    dim: str = "overworld",
    max_chest_dist: float = 72.0,
    world_jobs: WorldJobRegistry | None = None,
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """Return `(bag_and_equipped, reachable_chest_only, total_combined_with_conversions)` in `dim`."""
    bag_counts = total_owned_counts(inv)
    chest_counts: dict[str, int] = {}
    norm_dim = normalize_dimension(dim)
    if world_memory is not None:
        for (cdim, cx, cy, cz), meta in world_memory.containers.items():
            if cdim != norm_dim:
                continue
            if origin is not None and len(origin) >= 3:
                dist = math.sqrt((cx - float(origin[0])) ** 2 + (cy - float(origin[1])) ** 2 + (cz - float(origin[2])) ** 2)
                if dist > max_chest_dist:
                    continue
            for k, v in (meta.get("items") or {}).items():
                iv = int(v or 0)
                if iv > 0:
                    chest_counts[k] = chest_counts.get(k, 0) + iv
    combined = dict(bag_counts)
    for k, v in chest_counts.items():
        combined[k] = combined.get(k, 0) + v
    conv_counts = (
        world_jobs.in_conversion_counts(origin=origin, dim=norm_dim, max_dist=max_chest_dist + 24.0, world_memory=world_memory)
        if world_jobs is not None
        else {}
    )
    for k, v in conv_counts.items():
        combined[k] = combined.get(k, 0) + v
    return bag_counts, chest_counts, combined


_GEAR_MILESTONES = {"minecraft:story/iron_tools", "minecraft:story/shiny_gear"}
_SURFACE_KEYS = {"island_recon_sweep", "day2_village_search", "minecraft:adventure/sleep_in_bed", "minecraft:adventure/trade"}
_NON_SURFACE_HUSBANDRY = {"make_a_sign_glow", "obtain_netherite_hoe", "wax_on", "wax_off", "place_dried_ghast_in_water", "axolotl_in_a_bucket", "kill_axolotl_target"}
_BREED_FEED = {"cow": ("wheat",), "mooshroom": ("wheat",), "sheep": ("wheat",), "goat": ("wheat",),
               "pig": ("carrot", "potato", "beetroot"), "chicken": ("wheat_seeds", "beetroot_seeds", "melon_seeds", "pumpkin_seeds"),
               "rabbit": ("carrot", "golden_carrot", "dandelion"), "camel": ("cactus",), "frog": ("slime_ball",),
               "turtle": ("seagrass",), "horse": ("golden_carrot", "golden_apple"), "donkey": ("golden_carrot", "golden_apple"),
               "cat": ("cod", "salmon"), "ocelot": ("cod", "salmon"), "wolf": ("beef", "chicken", "porkchop", "mutton", "rabbit", "rotten_flesh", "cooked_beef", "cooked_chicken", "cooked_porkchop", "cooked_mutton", "cooked_rabbit"),
               "fox": ("sweet_berries", "glow_berries"), "llama": ("hay_block",), "panda": ("bamboo",),
               "axolotl": ("tropical_fish_bucket",), "bee": ("dandelion", "poppy", "blue_orchid", "allium", "azure_bluet"),
               "sniffer": ("torchflower_seeds",), "strider": ("warped_fungus",), "hoglin": ("crimson_fungus",), "armadillo": ("spider_eye",)}

def _live_rows(bot: BotSession, endpoint: str, field: str, types: list[str], radius: int = 24) -> list[dict[str, Any]] | None:
    try:
        rows = bot.call(endpoint, {"types": types, "radius": radius}).get(field)
        return rows if isinstance(rows, list) and all(isinstance(r, dict) for r in rows) else None
    except Exception:
        return None

def _surface_confirmed(bot: BotSession, pos: Sequence[float] | None, dim: str) -> bool:
    if dim != "overworld" or pos is None or len(pos) < 3 or pos[1] < 55 or not all(math.isfinite(v) for v in pos):
        return False
    try:
        cache: dict[tuple[int, int, int], str] = {}
        geometry = inspect_local_enclosure(bot, pos, block_cache=cache)
        x, y, z = map(math.floor, pos)
        if any(cache.get((x, y+d, z)) == "unknown" for d in (2, 3, 4)) or (geometry["structure"] != "surface" and y < 58):
            return False
        strict = ["grass_block", "dirt_path", "sand", "red_sand", "podzol", "mycelium", "snow", "snow_block"]
        types = strict + (["dirt", "coarse_dirt", "gravel", "clay", "terracotta", "moss_block", "mud"] if geometry["structure"] == "surface" else [])
        markers = _live_rows(bot, "find_blocks", "blocks", types, 8)
        return any(str(b.get("name")).removeprefix("minecraft:") in types and abs(float(b["pos"][1]) - y) <= 2 for b in markers or [] if isinstance(b.get("pos"), (tuple, list)) and len(b["pos"]) >= 3)
    except Exception:
        return False

def _dispatch_allowed(bot: BotSession, key: str, completed: set[str], inv: dict[str, Any], bag: dict[str, int], surface: Callable[[], bool]) -> bool:
    husbandry = key.startswith("minecraft:husbandry/")
    name = key.rsplit("/", 1)[-1]
    if (husbandry or key in {"island_recon_sweep", "day2_village_search"}) and not _GEAR_MILESTONES <= completed:
        return False
    if (key in _SURFACE_KEYS or (husbandry and name not in _NON_SURFACE_HUSBANDRY)) and not surface():
        return False
    if key == "minecraft:story/smelt_iron":
        return key not in completed and total_owned_counts(inv).get("iron_ingot", 0) == 0
    if not husbandry:
        return True
    if name == "make_a_sign_glow":
        return bag.get("glow_ink_sac", 0) > 0 or any(str(e.get("name")).removeprefix("minecraft:") == "glow_squid" for e in _live_rows(bot, "get_entities", "entities", ["glow_squid"]) or [])
    if name == "silk_touch_nest":
        tools = [*(inv.get("items") or []), inv.get("held"), inv.get("offhand")]
        silk = any(str(it.get("name", "")).endswith(("_pickaxe", "_axe", "_shovel", "_hoe")) and any(str(e.get("name")).removeprefix("minecraft:") == "silk_touch" and e.get("level") in (1, "1") for e in it.get("enchantments") or [] if isinstance(e, dict)) for it in tools if isinstance(it, dict))
        return silk and any(str(b.get("name")).removeprefix("minecraft:") == "bee_nest" for b in _live_rows(bot, "find_blocks", "blocks", ["bee_nest"]) or [])
    if name == "ride_a_boat_with_a_goat":
        return any(str(e.get("name")).removeprefix("minecraft:") == "goat" for e in _live_rows(bot, "get_entities", "entities", ["goat"]) or [])
    if name == "breed_an_animal":
        eligible = [species for species, foods in _BREED_FEED.items() if sum(bag.get(f, 0) for f in foods) >= 2]
        nearby = _live_rows(bot, "get_entities", "entities", eligible) if eligible else []
        return any(len({e["id"] for e in nearby or [] if e.get("id") is not None and str(e.get("name")).removeprefix("minecraft:") == species}) >= 2 for species in eligible)
    return True

def _shelter_satisfied(bot: BotSession, st: dict[str, Any] | None = None) -> bool:
    try:
        st = bot.status() if st is None else st
        pos = st.get("pos")
        if normalize_dimension(st.get("dimension")) != "overworld" or not isinstance(pos, (list, tuple)) or len(pos) < 3 or st.get("ready") is False or st.get("alive") is False or st.get("on_ground") is False or any(st.get(k) for k in ("in_water", "in_lava", "on_fire")):
            return False
        cache: dict[tuple[int, int, int], str] = {}
        geometry = inspect_local_enclosure(bot, pos, block_cache=cache)
        hostiles = _live_rows(bot, "get_entities", "entities", ["hostile"])
        nearest = st.get("nearest_hostile")
        if hostiles is None or (nearest and not any(e.get("id") == nearest.get("id") for e in hostiles)):
            return False
        if geometry["structure"] == "sealed_bunker" and geometry["ceiling_dy"] == 2:
            return all(ray_wall_blocker(bot, tuple(pos), tuple(e["pos"]), block_cache=cache) is not None for e in hostiles)
        return pos[1] <= 50 and geometry["structure"] == "carved_shaft" and not hostiles
    except Exception:
        return False

def _can_attempt_target(
    adv_id: str,
    counts: dict[str, int],
    *,
    has_iron_or_better: bool,
    world_memory: WorldMemory | None = None,
    origin: Sequence[float] | None = None,
    dim: str = "overworld",
) -> bool:
    """客观物理硬前置过滤（修复 D1 ★：严禁把空包铁镐当成缺红石/缺钻镐任务的万能通行证）。"""
    stage3_gate = can_attempt_stage3_target(
        adv_id, counts, has_iron_or_better=has_iron_or_better, world_memory=world_memory, origin=origin, dim=dim,
    )
    if stage3_gate is not None:
        return stage3_gate
    iron_equiv = counts.get("iron_ingot", 0) + counts.get("raw_iron", 0) + counts.get("iron_block", 0) * 9
    has_bucket = any(
        counts.get(k, 0) > 0 for k in ("bucket", "water_bucket", "lava_bucket", "cod_bucket", "salmon_bucket")
    )
    has_diamond_pick = counts.get("diamond_pickaxe", 0) > 0 or counts.get("netherite_pickaxe", 0) > 0

    if adv_id in {"minecraft:story/shiny_gear", "minecraft:story/mine_diamond"}:
        return has_iron_or_better or counts.get("diamond", 0) >= 1
    if adv_id == "minecraft:adventure/crafters_crafting_crafters":
        return (
            counts.get("crafter", 0) >= 2
            or (counts.get("crafter", 0) >= 1 and iron_equiv >= 5 and counts.get("redstone", 0) >= 1)
            or (iron_equiv >= 6 and counts.get("redstone", 0) >= 2)
        )
    if adv_id == "minecraft:adventure/use_lodestone":
        has_lode = counts.get("lodestone", 0) >= 1
        has_comp = counts.get("compass", 0) >= 1
        return (
            (has_lode and has_comp)
            or (has_lode and (has_comp or (iron_equiv >= 4 and counts.get("redstone", 0) >= 1)))
            or (iron_equiv >= 5 and counts.get("redstone", 0) >= 1)
        )
    if adv_id == "minecraft:husbandry/tactical_fishing":
        return has_bucket or iron_equiv >= 3
    if adv_id in {
        "minecraft:adventure/ol_betsy",
        "minecraft:adventure/whos_the_pillager_now",
        "minecraft:adventure/arbalistic",
        "minecraft:adventure/two_birds_one_arrow",
    }:
        return counts.get("crossbow", 0) > 0 or (iron_equiv >= 2 and counts.get("string", 0) >= 2)
    if adv_id in {"minecraft:adventure/shoot_arrow", "minecraft:adventure/sniper_duel"}:
        return (
            counts.get("bow", 0) > 0
            or counts.get("crossbow", 0) > 0
            or counts.get("string", 0) >= 3
        )
    if adv_id == "minecraft:husbandry/fishy_business":
        return counts.get("fishing_rod", 0) > 0 or counts.get("string", 0) >= 2
    if adv_id == "minecraft:husbandry/tame_an_animal":
        return any(counts.get(k, 0) >= 1 for k in ("bone", "cod", "salmon", "tropical_fish", "saddle"))
    if adv_id == "minecraft:story/deflect_arrow":
        return counts.get("shield", 0) > 0 or iron_equiv >= 1
    if adv_id == "minecraft:story/obtain_armor":
        return iron_equiv >= 4 or any(
            counts.get(a, 0) > 0 for a in ("iron_helmet", "iron_chestplate", "iron_leggings", "iron_boots")
        )
    if adv_id == "minecraft:adventure/summon_iron_golem":
        return iron_equiv >= 36 or counts.get("iron_block", 0) >= 4
    if adv_id == "minecraft:adventure/trim_with_any_armor_pattern":
        return any(k.endswith("_smithing_template") and v > 0 for k, v in counts.items())
    if adv_id == "minecraft:adventure/read_power_of_chiseled_bookshelf":
        return counts.get("comparator", 0) > 0 or counts.get("quartz", 0) >= 1
    if adv_id == "minecraft:adventure/spyglass_at_ghast":
        return counts.get("spyglass", 0) > 0 or counts.get("amethyst_shard", 0) >= 1
    if adv_id == "minecraft:adventure/bullseye":
        return counts.get("target", 0) > 0 or (
            (counts.get("hay_block", 0) >= 1 or counts.get("wheat", 0) >= 9) and counts.get("redstone", 0) >= 4
        )
    if adv_id == "minecraft:story/iron_tools":
        return iron_equiv >= 3 or has_iron_or_better
    if adv_id in {"minecraft:adventure/throw_trident", "minecraft:adventure/totem_of_undying"}:
        return counts.get("trident" if adv_id.endswith("trident") else "totem_of_undying", 0) >= 1
    if adv_id == "minecraft:adventure/voluntary_exile":
        return counts.get("ominous_bottle", 0) >= 1
    if adv_id in {"minecraft:husbandry/allay_deliver_item_to_player", "minecraft:husbandry/allay_deliver_cake_to_note_block"}:
        return counts.get("note_block", 0) >= 1 and counts.get("cake", 0) >= 1
    if adv_id == "minecraft:husbandry/obtain_sniffer_egg":
        return counts.get("sniffer_egg", 0) >= 1
    if adv_id == "minecraft:nether/ride_strider":
        return counts.get("saddle", 0) >= 1
    if adv_id in {"minecraft:nether/obtain_ancient_debris", "minecraft:nether/obtain_crying_obsidian"}:
        return has_diamond_pick
    if adv_id == "minecraft:story/follow_ender_eye":
        return counts.get("ender_eye", 0) >= 1 or (
            (counts.get("blaze_rod", 0) >= 1 or counts.get("blaze_powder", 0) >= 1)
            and counts.get("ender_pearl", 0) >= 1
        )
    if adv_id == "minecraft:nether/distract_piglin":
        return counts.get("gold_ingot", 0) >= 1 or counts.get("gold_nugget", 0) >= 9
    if adv_id == "minecraft:adventure/heart_transplanter":
        return counts.get("creaking_heart", 0) >= 1 or counts.get("pale_oak_log", 0) >= 2
    if adv_id == "minecraft:adventure/kill_mob_near_sculk_catalyst":
        return counts.get("sculk_catalyst", 0) >= 1
    if adv_id == "minecraft:story/cure_zombie_villager":
        return counts.get("golden_apple", 0) >= 1 and (
            counts.get("splash_potion", 0) >= 1 or counts.get("fermented_spider_eye", 0) >= 1
        )
    if adv_id == "minecraft:husbandry/plant_seed":
        return any(counts.get(k, 0) >= 1 for k in (
            "wheat_seeds", "beetroot_seeds", "melon_seeds", "pumpkin_seeds", "carrot", "potato",
            "wooden_hoe", "stone_hoe", "iron_hoe", "diamond_hoe",
        ))
    return True


def _enrich_target_with_world_memory(
    target: CurriculumTarget,
    *,
    world_memory: WorldMemory | None,
    bag_counts: dict[str, int],
    chest_counts: dict[str, int],
    origin: list[float] | tuple[float, float, float] | None,
    dim: str = "overworld",
    include_storage_hint: bool = True,
    task_override: str | None = None,
) -> tuple[CurriculumTarget, bool]:
    """Attach concrete WorldMemory coordinates / storage chest withdrawal hints and report if boosted."""
    base_task = task_override if task_override is not None else target.task
    if world_memory is None:
        return (dataclasses.replace(target, task=base_task) if task_override is not None else target), False

    notes: list[str] = []
    extra_add: list[str] = []
    boosted = False
    pos = origin if (origin is not None and len(origin) >= 3) else [0.0, 64.0, 0.0]
    norm_dim = normalize_dimension(dim)

    if include_storage_hint and not should_suppress_storage_hint(target.key, world_memory, pos):
        watch_items = (
            "iron_pickaxe", "diamond_pickaxe", "iron_ingot", "raw_iron", "diamond", "obsidian",
            "gold_ingot", "coal", "bucket", "water_bucket", "redstone", "lapis_lazuli", "emerald", "wheat", "white_bed",
        )
        stored_useful = [
            f"{it}×{chest_counts[it]}"
            for it in watch_items
            if chest_counts.get(it, 0) > 0 and bag_counts.get(it, 0) == 0
        ]
        if stored_useful:
            hits = world_memory.query_container_item(stored_useful[0].split("×")[0], origin=pos, dim=norm_dim)
            if hits and float(hits[0].get("dist", 999.0)) <= 72.0:
                h0 = hits[0]
                notes.append(
                    f"[仓储提示：记忆库 {h0['block']}@{h0['pos']}({h0['dist']}m) 存有 {', '.join(stored_useful[:4])}，"
                    "优先调 mc_skill_container(action='take') 取出复用，勿重复采矿]"
                )
                extra_add.append("mc_skill_container")

    adv_id = target.advancement_id or target.key
    stage3_enr = enrich_stage3_target(
        adv_id, world_memory=world_memory, bag_counts=bag_counts, chest_counts=chest_counts, origin=pos, dim=norm_dim,
    )
    if stage3_enr is not None:
        s3_notes, s3_extra, boosted = stage3_enr
        notes.extend(s3_notes)
        extra_add.extend(s3_extra)
    elif adv_id == "minecraft:adventure/sleep_in_bed":
        bed_hits = world_memory.query_pois(["bed"], origin=pos, dim=norm_dim, limit=1)
        sheep_hits = world_memory.query_habitats(["sheep"], origin=pos, dim=norm_dim, limit=1)
        has_bed_or_wool = any(k.endswith("_bed") and v > 0 for k, v in bag_counts.items()) or sum(
            v for k, v in bag_counts.items() if k.endswith("_wool")
        ) >= 3
        if bed_hits:
            b0 = bed_hits[0]
            notes.append(f"[记忆库地标：已知现成床 {b0['name']}@{b0['pos']}（{b0['dist']}m），可直接前往调 mc_skill_bind_bed]")
            boosted = True
        elif has_bed_or_wool or sheep_hits:
            if sheep_hits and not has_bed_or_wool:
                s0 = sheep_hits[0]
                notes.append(f"[记忆库聚落：已知 sheep 位于 {s0['approx_pos']}（{s0['dist']}m），可前往获取羊毛制床]")
            boosted = True

    elif adv_id == "minecraft:husbandry/breed_an_animal":
        hab_hits = world_memory.query_habitats(["sheep", "cow", "pig", "chicken"], origin=pos, dim=norm_dim, limit=2)
        has_feed = any((bag_counts.get(f, 0) + chest_counts.get(f, 0)) >= 2 for f in ("wheat", "wheat_seeds", "carrot", "potato"))
        if hab_hits and has_feed:
            h0 = hab_hits[0]
            notes.append(f"[记忆库聚落：已知 {h0['name']} 位于 {h0['approx_pos']}（{h0['dist']}m），携饲料前往繁殖]")
            boosted = True

    elif adv_id == "minecraft:story/obtain_armor":
        if (bag_counts.get("iron_ingot", 0) + chest_counts.get("iron_ingot", 0)) >= 4:
            boosted = True

    elif adv_id == "minecraft:adventure/use_lodestone":
        stone_have = (
            int(bag_counts.get("stone", 0))
            + int(bag_counts.get("stone_bricks", 0))
            + int(bag_counts.get("chiseled_stone_bricks", 0)) * 2
        )
        if stone_have >= 12:
            notes.append(
                f"[库存门槛已满足：当前已有等效石头 {stone_have}>=12，严禁再调 mc_skill_smelt 烧圆石！"
                "请立即直接合成 stone_bricks -> stone_brick_slab -> chiseled_stone_bricks -> lodestone]"
            )
            boosted = True
        elif stone_have > 0:
            deficit = 12 - stone_have
            notes.append(
                f"[磁石进度：当前已有等效石头 {stone_have}/12，仅缺 {deficit} 个；先检查原炉余货再按缺口 {deficit} 补烧，勿重复投 12 个]"
            )

    elif adv_id == "minecraft:story/deflect_arrow":
        skel_hits = world_memory.query_habitats(["skeleton"], origin=pos, dim=norm_dim, limit=1)
        if skel_hits:
            sk0 = skel_hits[0]
            notes.append(f"[记忆库提权：已知 skeleton 活动点位于 {sk0['approx_pos']}（{sk0['dist']}m），副手持盾前往弹反一箭]")
            boosted = True

    elif adv_id == "minecraft:husbandry/make_a_sign_glow":
        glow_hits = world_memory.query_habitats(["glow_squid"], origin=pos, dim=norm_dim, limit=1)
        if (bag_counts.get("glow_ink_sac", 0) + chest_counts.get("glow_ink_sac", 0)) >= 1:
            notes.append("[物资就绪：包/箱内已有 glow_ink_sac，直接合成木告示牌放置并调 mc_interact(item='glow_ink_sac') 立拿 30 分]")
            boosted = True
        elif glow_hits:
            g0 = glow_hits[0]
            gy = float((g0.get("approx_pos") or [0, 0, 0])[1])
            if float(g0.get("dist", 999.0)) <= 28.0 and gy >= 42.0:
                notes.append(f"[记忆库提权：已探明浅层 glow_squid 位于 {g0['approx_pos']}（{g0['dist']}m），前往击杀拾取 glow_ink_sac 并涂亮木告示牌]")
                boosted = True

    if not notes and not extra_add and not boosted and task_override is None:
        return target, False

    merged_extra = tuple(dict.fromkeys([*target.extra_tools, *extra_add]))
    new_task = ("\n".join(notes) + "\n" + base_task) if notes else base_task
    new_tier = 1 if (boosted and target.tier == 2) else target.tier
    updated = dataclasses.replace(target, tier=new_tier, task=new_task, extra_tools=merged_extra)
    return updated, boosted


def _compute_reserved_materials(
    suspended_ep: SuspendedEpisode | None,
    bag_counts: dict[str, int],
) -> dict[str, int]:
    """Compute raw/ingot strategic materials reserved by a suspended parent episode's unmet `pre_ensure` items."""
    if suspended_ep is None or not suspended_ep.target.pre_ensure:
        return {}
    reserved: dict[str, int] = {}

    def _accumulate(item: str, need: int, depth: int = 0) -> None:
        if need <= 0 or depth > 6:
            return
        rec = RECIPES_1_21.get(item) or EXTRA_OBJECTIVE_RECIPES.get(item)
        if rec is not None:
            y_cnt = max(1, int(rec.get("yield_count", 1)))
            batches = math.ceil(need / y_cnt)
            for ing, per_b in (rec.get("ingredients") or {}).items():
                _accumulate(str(ing), int(per_b) * batches, depth + 1)
            return
        if item in SMELT_SOURCES:
            reserved[item] = reserved.get(item, 0) + need
            return
        reserved[item] = reserved.get(item, 0) + need

    for req_item, req_cnt in suspended_ep.target.pre_ensure:
        deficit = int(req_cnt) - int(bag_counts.get(req_item, 0))
        if deficit > 0:
            _accumulate(req_item, deficit)
    return reserved


def _subtract_reserved_counts(counts: dict[str, int], reserved: dict[str, int]) -> dict[str, int]:
    """Subtract suspended parent's reserved strategic items so opportunistic tasks never cannibalize them."""
    if not reserved:
        return counts
    out = dict(counts)
    # Handle iron equivalence (`iron_ingot` + `raw_iron`)
    iron_res = int(reserved.get("iron_ingot", 0)) + int(reserved.get("raw_iron", 0))
    if iron_res > 0:
        take_ing = min(out.get("iron_ingot", 0), iron_res)
        out["iron_ingot"] = out.get("iron_ingot", 0) - take_ing
        rem_iron = iron_res - take_ing
        if rem_iron > 0:
            out["raw_iron"] = max(0, out.get("raw_iron", 0) - rem_iron)
    for k, r_cnt in reserved.items():
        if k in {"iron_ingot", "raw_iron"} or r_cnt <= 0:
            continue
        if k in out:
            out[k] = max(0, out[k] - int(r_cnt))
    return out


def _build_island_recon_target(
    origin_pos: Sequence[float] | None,
    unexp: Sequence[str],
    *,
    tier: int,
) -> CurriculumTarget:
    dirs = list(unexp[:3]) if unexp else ["east", "north", "west"]
    dir_hint = "/".join(dirs)
    if origin_pos is not None and len(origin_pos) >= 3:
        ox = int(round(float(origin_pos[0])))
        oz = int(round(float(origin_pos[2])))
        dir_vec = {"north": (0, -70), "south": (0, 70), "east": (70, 0), "west": (-70, 0)}
        examples = []
        for d in dirs[:2]:
            dx, dz = dir_vec.get(d, (70, 0))
            examples.append(f"{d}->mc_move_to(x={ox + dx}, z={oz + dz}, range=4)")
        anchor_clause = (
            f"当前基准坐标为 ({ox}, {oz})，请沿未探索方向({dir_hint})基于当前真实坐标加减 60~80 格移动"
            f"（严禁传 (0, ±75) 等世界原点坐标！示例：{'，'.join(examples)}；"
            f"注意 range 固定填 4！若途中进入水域 in_water=true 必须立即退回 ({ox}, {oz}) 附近干燥陆地！），"
        )
    else:
        anchor_clause = (
            f"请先读取最新 `[实时HUD]` 格坐标，沿未探索方向({dir_hint})基于真实坐标加减 60~80 格调 mc_move_to(x=..., z=..., range=4)"
            "（严禁盲传 (0, ±75) 原点坐标！注意 range 固定填 4！若途中进入水域 in_water=true 必须立即退回出发干燥陆地！），"
        )
    return CurriculumTarget(
        key="island_recon_sweep",
        title="Day 1 白天肉食补给与环岛摸底：木斧收肉 + 探浅矿洞/村庄/岩浆并选下矿点",
        points=20,
        tier=tier,
        budget_class="micro",
        task=(
            "执行一次紧凑 Day 1 白天地表补给与环岛摸底（严禁挖矿、严禁入海）："
            + anchor_clause
            + "1) 若途中 24m 内发现猪/牛/羊且包内食物不足 6 块，顺手装备木斧/石斧调 mc_attack 收 2~3 只基础肉类与羊毛（无动物则直接跳过，绝不纠缠）；"
            "2) 每到一处干燥陆地调 mc_find_blocks(radius=32, types=['lava','water','coal_ore','iron_ore','chest','bell','dirt_path','hay_block','lectern','sugar_cane','pumpkin','obsidian'])"
            "与 mc_get_entities(radius=32)（不传 types 同时扫描 villager 与动物），探明附近浅矿洞/露头煤铁并选定干燥平地作为晚上下矿点，探明 2 个方向后回到干燥陆地汇报收工。"
        ),
        extra_tools=(),
        advancement_id=None,
    )


def _build_day2_village_search_target(
    origin_pos: Sequence[float] | None,
    unexp: Sequence[str],
    *,
    biome: str = "",
    exploration_brief: str = "",
) -> CurriculumTarget:
    return build_stage2_village_search_target(origin_pos, None, biome=biome)


def select_next_target(
    bot: BotSession,
    *,
    cooldowns: dict[str, float] | None = None,
    now: float | None = None,
    world_memory: WorldMemory | None = None,
    enable_island_recon: bool = False,
    enable_night_shelter: bool = False,
    recon_done: bool = False,
    world_jobs: WorldJobRegistry | None = None,
    leash: tuple[Sequence[float], float] | None = None,
    exclude_keys: set[str] | None = None,
    reserved_counts: dict[str, int] | None = None,
) -> tuple[CurriculumTarget, dict[str, Any]]:
    """结合随身+72m仓储箱+在途熔炉联合库存、WorldMemory 地标提权、保活拴绳与冷却选出最优目标。"""
    now_t = time.monotonic() if now is None else now
    cd = dict(cooldowns or {})
    excluded = set(exclude_keys or ())

    def _is_cooled(key: str) -> bool:
        return key in excluded or cd.get(key, 0.0) > now_t

    origin_pos: list[float] | None = None
    cur_dim = "overworld"
    cur_biome = ""
    is_day_now = True
    time_of_day: int | None = None
    has_hostile_now = False
    armor_points_now = 0
    try:
        st = bot.status()
        if isinstance(st.get("pos"), (list, tuple)) and len(st["pos"]) >= 3:
            origin_pos = [float(st["pos"][0]), float(st["pos"][1]), float(st["pos"][2])]
        cur_dim = normalize_dimension(st.get("dimension"))
        cur_biome = str(st.get("biome") or "")
        is_day_now = bool(st.get("is_day", True))
        raw_tod = st.get("time_of_day")
        if isinstance(raw_tod, (int, float)):
            time_of_day = int(raw_tod) % 24000
        nh_s = st.get("nearest_hostile")
        has_hostile_now = isinstance(nh_s, dict) and bool(nh_s.get("name"))
        raw_armor = st.get("armor_points")
        if isinstance(raw_armor, (int, float)):
            armor_points_now = int(raw_armor)
    except Exception:
        pass
    is_dusk_or_night = (not is_day_now) or (time_of_day is not None and 11000 <= time_of_day < 23200)

    inv = bot.inventory()
    bag_counts, chest_counts, raw_combined = _combined_available_counts(
        inv,
        world_memory,
        origin=origin_pos,
        dim=cur_dim,
        max_chest_dist=72.0,
        world_jobs=world_jobs,
    )
    counts = _subtract_reserved_counts(raw_combined, reserved_counts or {})
    eff_bag_for_boost = _subtract_reserved_counts(bag_counts, reserved_counts or {})
    eff_chest_for_boost = (
        _subtract_reserved_counts(chest_counts, {k: max(0, v - bag_counts.get(k, 0)) for k, v in (reserved_counts or {}).items()})
        if reserved_counts
        else chest_counts
    )

    frontier_data = compute_advancement_frontier(bot, limit=50)
    completed = set(frontier_data.get("completed_ids") or [])
    frontier_rows = frontier_data.get("frontier") or []
    frontier_by_id = {str(r.get("id")): r for r in frontier_rows if isinstance(r, dict) and r.get("id")}

    has_stone_or_better = any(
        counts.get(k, 0) > 0 for k in ("stone_pickaxe", "iron_pickaxe", "diamond_pickaxe", "netherite_pickaxe")
    )
    has_iron_or_better = any(counts.get(k, 0) > 0 for k in ("iron_pickaxe", "diamond_pickaxe", "netherite_pickaxe"))

    surface = lru_cache(maxsize=1)(lambda: _surface_confirmed(bot, origin_pos, cur_dim))
    def allowed(key: str) -> bool:
        return _dispatch_allowed(bot, key, completed, inv, eff_bag_for_boost, surface)
    leash_active = leash is not None

    if not leash_active:
        if (
            cur_dim == "overworld"
            and not has_iron_or_better
            and world_memory is not None
            and isinstance(world_memory.last_death, dict)
            and origin_pos is not None
            and not _is_cooled("recover_death_drop")
        ):
            ld = world_memory.last_death
            ld_pos = ld.get("pos")
            ld_t = ld.get("t")
            if (
                normalize_dimension(ld.get("dim")) == "overworld"
                and isinstance(ld_pos, (list, tuple))
                and len(ld_pos) >= 3
                and isinstance(ld_t, (int, float))
            ):
                death_age = float(now_t) - float(ld_t)
                dx = float(ld_pos[0]) - float(origin_pos[0])
                dz = float(ld_pos[2]) - float(origin_pos[2])
                horiz_dist = math.hypot(dx, dz)
                dy_pos = float(ld_pos[1])
                cur_y = float(origin_pos[1])
                vert_gap = abs(cur_y - dy_pos)
                is_underground_drop = dy_pos < 48.0
                is_lower_layer_drop = (cur_y - dy_pos) >= 18.0
                has_carried_stone_or_better = any(
                    bag_counts.get(k, 0) > 0
                    for k in ("stone_pickaxe", "iron_pickaxe", "diamond_pickaxe", "netherite_pickaxe")
                )
                # BUG-245: require actual valuable items dropped (not just historical achievements on a naked 2nd death)
                ld_items = ld.get("items") if isinstance(ld.get("items"), dict) else None
                valuable_bag = True if ld_items is None else any(
                    v > 0 and (k in {"iron_pickaxe", "diamond_pickaxe", "netherite_pickaxe", "diamond", "iron_ingot", "raw_iron", "shield", "iron_sword", "diamond_sword"} or k.startswith(("iron_", "diamond_", "netherite_")))
                    for k, v in ld_items.items()
                )
                high_value_run = valuable_bag and bool(completed & (_GEAR_MILESTONES | {"minecraft:story/mine_diamond", "minecraft:story/obtain_armor"}))
                cross_layer_unreachable = (
                    (is_underground_drop or is_lower_layer_drop)
                    and vert_gap >= 8.0
                    and not has_carried_stone_or_better
                )
                safe_time_ok = not is_dusk_or_night
                max_rec_dist = 120.0 if has_carried_stone_or_better else 64.0
                if (
                    high_value_run
                    and 0.0 <= death_age <= 260.0
                    and dy_pos >= -60.0
                    and horiz_dist <= max_rec_dist
                    and safe_time_ok
                    and not cross_layer_unreachable
                ):
                    dp_i = [int(math.floor(float(ld_pos[0]))), int(math.floor(dy_pos)), int(math.floor(float(ld_pos[2])))]
                    use_short_budget = is_underground_drop or is_lower_layer_drop or high_value_run or horiz_dist > 64.0
                    use_3d_move = is_underground_drop or vert_gap >= 8.0
                    ug_note = (
                        f"死亡点与当前存在明显高度差（目标 y={dp_i[1]}），请优先调 mc_move_to(x={dp_i[0]}, y={dp_i[1]}, z={dp_i[2]}, range=2) "
                        "沿既有矿井/通道前往（严禁空手硬挖石头下潜，若路径彻底不通或遇岩浆/危险敌怪立即止损放弃）！"
                        if use_3d_move
                        else f"请立即调 mc_move_to(x={dp_i[0]}, z={dp_i[2]}, range=2) 前往该坐标附近，"
                    )
                    return (
                        CurriculumTarget(
                            key="recover_death_drop",
                            title=f"快速回收死亡掉落装备 @{dp_i}",
                            points=0,
                            tier=0,
                            budget_class="short" if use_short_budget else "micro",
                            pre_ensure=(),
                            task=(
                                f"[尸袋回收：你刚在约 {int(death_age)} 秒前阵亡于 {dp_i}（距此约 {horiz_dist:.0f}m，加载区块内 300s 有效）。"
                                f"{ug_note}抵达附近后调 mc_skill_collect_drops 或 mc_get_entities(radius=16, types=['item']) "
                                "走近地面掉落物捡回铁镐/钻石/护甲/盾牌等装备！若途中遇危险敌怪、路径不通或抵达后已无掉落物，立即止损收工，严禁恋战送双杀！]"
                            ),
                            extra_tools=("mc_skill_collect_drops", "mc_inventory"),
                            advancement_id=None,
                        ),
                        frontier_data,
                    )
        stage2_bare_scout_ok = bool(enable_island_recon and "minecraft:story/shiny_gear" in completed and not leash_active and world_memory is not None and find_village_anchor(world_memory) is None and has_stashed_diamond_pickaxe(world_memory))
        if cur_dim == "overworld" and not has_stone_or_better:
            has_wood_for_pick = bag_counts.get("stick", 0) >= 2 or any(k.endswith("_planks") and v >= 2 for k, v in bag_counts.items()) or any(k.endswith("_log") and v >= 1 for k, v in bag_counts.items())
            if enable_night_shelter and is_dusk_or_night and not has_wood_for_pick and not stage2_bare_scout_ok:
                in_underground = origin_pos is not None and float(origin_pos[1]) < 55.0
                return (
                    CurriculumTarget(
                        key="night_shelter_no_surface_logs",
                        title="早期夜间避险：严禁回地表砍树，快速进入安全掩体",
                        points=0,
                        tier=0,
                        budget_class="short",
                        pre_ensure=(),
                        task=(
                            "[早期夜间严禁地表砍树：当前已入黄昏/黑夜且无石镐、缺木料！]\n"
                            + (
                                f"你当前位于地下 y={int(origin_pos[1])}，**严禁调 climb_out 或 mc_skill_staircase(up) 爬回黑夜地表砍树送死**！"
                                "请进入无怪安全矿道 y<=50 或封堵来路形成安全掩体，达成即结束本集，无需等天亮。\n"
                                if in_underground
                                else "你当前处于黑夜地表且裸装无甲，**严禁调 mc_skill_harvest_logs 满地表找树送死**！"
                                "请立即远离敌怪，优先进入已有掩体/矿道口或就地挖 3 格地洞封顶躲夜，确认安全即结束本集，无需等天亮。"
                            )
                        ),
                        extra_tools=(),
                        advancement_id=None,
                    ),
                    frontier_data,
                )
            if not stage2_bare_scout_ok and not _is_cooled("bootstrap_stone_age"):
                pb0, _ = _enrich_target_with_world_memory(
                    CURRICULUM_PLAYBOOKS["bootstrap_stone_age"],
                    world_memory=world_memory,
                    bag_counts=bag_counts,
                    chest_counts=chest_counts,
                    origin=origin_pos,
                    dim=cur_dim,
                )
                if origin_pos is not None and float(origin_pos[1]) < 55.0 and not has_wood_for_pick:
                    pb0 = dataclasses.replace(
                        pb0,
                        task=(
                            f"[地下无树警示：你当前位于地下 y={int(origin_pos[1])}，地下不存在原木且包内缺木料！"
                            "请先调 mc_skill_mine_dfs(action='climb_out') 或 mc_skill_staircase(vertical='up', steps=10) 爬回地表 y>=60 后再砍树，"
                            "严禁在地下调 mc_skill_harvest_logs 或反复调用缺木棍的 mc_skill_craft_gear！]\n"
                            + pb0.task
                        ),
                    )
                return pb0, frontier_data
        if cur_dim == "overworld" and has_stone_or_better and not has_iron_or_better and not (enable_island_recon and "minecraft:story/shiny_gear" in completed) and not _is_cooled("bootstrap_iron_age"):
            pb1, _ = _enrich_target_with_world_memory(
                CURRICULUM_PLAYBOOKS["bootstrap_iron_age"],
                world_memory=world_memory,
                bag_counts=bag_counts,
                chest_counts=chest_counts,
                origin=origin_pos,
                dim=cur_dim,
            )
            if is_dusk_or_night:
                night_banner = (
                    "[入夜强制转地下铁煤层发育：天已入黄昏/黑夜，下井前 2 步先用圆石封堵井口防夜怪跌入！"
                    "请安心在 Y=16 铁/煤层凑足 6~8 块铁与 8+ 煤，就地熔炼并合出 iron_pickaxe + shield + 1 件铁甲，天亮前勿盲目回地表！]\n"
                )
                pb1 = dataclasses.replace(
                    pb1,
                    task=night_banner + pb1.task,
                    post_ensure_task=(night_banner + pb1.post_ensure_task) if pb1.post_ensure_task else None,
                )
            return pb1, frontier_data
        if (
            enable_island_recon
            and not recon_done
            and not is_dusk_or_night
            and world_memory is not None
            and cur_dim == "overworld"
            and allowed("island_recon_sweep")
            and not _is_cooled("island_recon_sweep")
            and "minecraft:story/shiny_gear" not in completed
            and find_village_anchor(world_memory) is None and not has_overworld_barrel_stash(world_memory)
        ):
            has_villager_mem = bool(world_memory.habitats.get(("overworld", "villager")))
            has_lava_mem = any(e.name == "lava" and e.dim == "overworld" for e in world_memory.pois.values())
            if not (has_villager_mem and has_lava_mem):
                unexp = world_memory.unexplored_directions(origin_pos or [0.0, 64.0, 0.0], dim="overworld")
                return _build_island_recon_target(origin_pos, unexp, tier=0), frontier_data

    if cooldowns:
        wake_cooled_targets_on_evidence(cooldowns, cur_dim=cur_dim, counts=counts, world_memory=world_memory, origin_pos=origin_pos)
    candidates: list[tuple[tuple[int, int, int, str], CurriculumTarget]] = []

    has_village_known = False
    if world_memory is not None and cur_dim == "overworld":
        has_village_known = (
            find_village_anchor(world_memory) is not None
            or ("minecraft:adventure/sleep_in_bed" in completed and bool(getattr(world_memory, "bed_positions", None)))
        )
    day2_village_pending = (
        enable_island_recon
        and not has_village_known
        and not _is_cooled("day2_village_search")
    )

    nether_ready_after_shiny = (
        "minecraft:story/shiny_gear" in completed
        and "minecraft:story/enter_the_nether" not in completed
        and not _is_cooled("minecraft:story/enter_the_nether") and not (enable_island_recon and has_stashed_diamond_pickaxe(world_memory) and not has_village_known)
        and (bag_counts.get("diamond_pickaxe", 0) >= 1 or bag_counts.get("netherite_pickaxe", 0) >= 1 or bag_counts.get("diamond", 0) >= 3)
    )
    candidates.extend(collect_stage1_stash_candidates(
        cur_dim=cur_dim, leash_active=leash_active, world_memory=world_memory, completed=completed,
        has_iron_or_better=has_iron_or_better, day2_village_pending=day2_village_pending,
        is_dusk_or_night=is_dusk_or_night, origin_pos=origin_pos, bag_counts=bag_counts,
        armor_points_now=armor_points_now, is_cooled=_is_cooled,
    ))

    if (
        not leash_active and enable_island_recon and (has_iron_or_better or "minecraft:story/shiny_gear" in completed) and allowed("day2_village_search")
        and not nether_ready_after_shiny and not is_dusk_or_night and world_memory is not None
        and cur_dim == "overworld" and not has_village_known and not _is_cooled("day2_village_search")
    ):
        v_target = build_stage2_village_search_target(origin_pos, world_memory, biome=cur_biome)
        candidates.append(((0, 0, -90, "day2_village_search"), v_target))

    if should_dispatch_stage2_night_shelter(
        cur_dim=cur_dim, leash_active=leash_active, enable_island_recon=enable_island_recon,
        has_village_known=has_village_known, is_dusk_or_night=is_dusk_or_night,
        completed=completed, origin_pos=origin_pos, is_cooled=_is_cooled,
    ):
        candidates.append(((0, 0, -88, "stage2_night_dig3_shelter"), build_stage2_night_shelter_target(origin_pos)))

    if should_dispatch_stage2_village_resources(
        cur_dim=cur_dim, leash_active=leash_active, enable_island_recon=enable_island_recon,
        world_memory=world_memory, has_village_known=has_village_known,
        is_dusk_or_night=is_dusk_or_night, counts=counts, is_cooled=_is_cooled,
    ):
        candidates.append(((0, 0, -86, "stage2_village_resources"), build_stage2_village_resources_target(world_memory, counts)))

    if should_dispatch_stage2_relocate(
        cur_dim=cur_dim, leash_active=leash_active, world_memory=world_memory,
        has_village_known=has_village_known, is_dusk_or_night=is_dusk_or_night, is_cooled=_is_cooled,
    ):
        rel_t = build_stage2_relocate_target(world_memory)
        if rel_t is not None:
            candidates.append(((0, 0, -84, "stage2_relocate_stash"), rel_t))

    has_iron_or_better_sword = any(counts.get(w, 0) >= 1 for w in ("iron_sword", "diamond_sword", "netherite_sword"))
    if (
        not leash_active and cur_dim == "overworld" and is_dusk_or_night and has_iron_or_better
        and day2_village_pending and not (origin_pos is not None and float(origin_pos[1]) < 50.0)
        and (counts.get("shield", 0) < 1 or not has_iron_or_better_sword or "minecraft:story/obtain_armor" not in completed)
        and not _is_cooled("day1_night_iron_prep")
    ):
        pb_n1 = dataclasses.replace(
            CURRICULUM_PLAYBOOKS["bootstrap_iron_age"],
            key="day1_night_iron_prep",
            title="Day 1 铁层过夜防装成型：合成盾牌、铁剑与铁甲，天亮前勿盲目回地表",
            tier=0,
            pre_ensure=(),
            advancement_id="minecraft:story/obtain_armor" if "minecraft:story/obtain_armor" not in completed else None,
            task=(
                "[Day 1 铁层安稳过夜：天黑且尚未经历 Day 2 白天探村，第 1 晚严禁调 mc_skill_staircase(up) 或 climb_out 爬回夜晚地表砍树送死，严禁在地下调 mine_dfs(action='reset')，也不急于下 Y=-54！]\n"
                "1) 直接在当前地下调 mc_skill_mine_dfs(action='explore', target='iron', target_y=16, goal_count=6, max_duration_s=90) 凑足铁矿与沿途煤炭；\n"
                "2) 调 mc_skill_smelt(input_item='raw_iron', count=...) 熔炼铁锭（不要强传 fuel_item='coal'，无煤时让熔炼自动使用包内木板/原木作燃料）；\n"
                "3) 优先合出 shield（副手盾）、iron_sword（近战铁剑，铁不够时至少先出 stone_sword）与 1 件铁甲（iron_chestplate/iron_boots）及备用铁镐；天亮后或有余量时统一调 mc_skill_container(action='put', block='barrel') 存入地表基地木桶防返贫，成型即收工等待天亮。"
            ),
            extra_tools=("mc_skill_container", "mc_skill_unstick"),
        )
        candidates.append(((0, 0, -85, "day1_night_iron_prep"), pb_n1))

    daytime_surface = {"minecraft:husbandry/plant_seed", "minecraft:husbandry/breed_an_animal",
                       "minecraft:husbandry/tame_an_animal", "minecraft:adventure/trade"}
    is_deep_underground = cur_dim == "overworld" and origin_pos is not None and float(origin_pos[1]) < 48.0
    has_melee_safety = (
        counts.get("shield", 0) >= 1
        or armor_points_now > 0
        or any(
            k.endswith(("_helmet", "_chestplate", "_leggings", "_boots")) and v > 0
            for k, v in counts.items()
        )
    )

    for key, pb in CURRICULUM_PLAYBOOKS.items():
        if key.startswith("bootstrap_"):
            continue
        if is_dusk_or_night and key in daytime_surface:
            continue
        if key == "minecraft:adventure/sleep_in_bed":
            if is_day_now:
                continue
            has_bed_or_wool = (
                any(k.endswith("_bed") and v > 0 for k, v in counts.items())
                or any(k.endswith("_wool") and v >= 3 for k, v in counts.items())
                or (
                    world_memory is not None
                    and bool(getattr(world_memory, "bed_positions", None) or has_village_known)
                )
            )
            if not has_bed_or_wool:
                continue
        if leash_active and pb.budget_class not in {"micro", "short"}:
            continue
        if cur_dim == "overworld" and is_day_now and not has_hostile_now and key in {"minecraft:adventure/kill_a_mob", "minecraft:story/deflect_arrow"}:
            continue
        if key == "minecraft:adventure/kill_a_mob" and cur_dim == "overworld" and not has_iron_or_better and not has_melee_safety:
            continue
        adv_id = pb.advancement_id or key
        if adv_id.startswith("minecraft:nether/") and adv_id != "minecraft:nether/brew_potion" and cur_dim != "the_nether":
            continue
        if adv_id.startswith("minecraft:end/") and cur_dim != "the_end":
            continue
        if adv_id in completed or adv_id in _UNSUPPORTED_API_ADVANCEMENTS or _is_cooled(key) or is_suppressed_side_frontier(adv_id, cur_dim=cur_dim, completed=completed, enable_island_recon=enable_island_recon):
            continue
        is_unlocked = adv_id in frontier_by_id or (
            key == "minecraft:story/shiny_gear" and has_iron_or_better
        )
        if not is_unlocked or not allowed(key):
            continue
        if not _can_attempt_target(adv_id, counts, has_iron_or_better=has_iron_or_better, world_memory=world_memory, origin=origin_pos, dim=cur_dim):
            continue
        enriched_pb, mem_boosted = _enrich_target_with_world_memory(
            pb,
            world_memory=world_memory,
            bag_counts=eff_bag_for_boost,
            chest_counts=eff_chest_for_boost,
            origin=origin_pos,
            dim=cur_dim,
            include_storage_hint=not leash_active,
        )
        if leash_active and key in {"minecraft:adventure/sleep_in_bed", "minecraft:husbandry/breed_an_animal"} and not mem_boosted:
            continue
        if leash_active and leash is not None:
            l_pos, l_rad = leash
            enriched_pb = dataclasses.replace(
                enriched_pb,
                task=f"[后台熔炉保活围栏：请保持在熔炉 {list(l_pos)} 周围 {int(l_rad)}m 内顺手执行，勿远航或跨维度]\n" + enriched_pb.task,
            )
        if key == "minecraft:story/deflect_arrow" and not is_day_now and enriched_pb.tier == 2:
            enriched_pb = dataclasses.replace(enriched_pb, tier=1)
            mem_boosted = True
        enriched_pb, mem_boosted = adjust_stage3_tier(
            key, enriched_pb, cur_dim=cur_dim, completed=completed, counts=counts, bag_counts=bag_counts,
            mem_boosted=mem_boosted, world_memory=world_memory, origin=origin_pos,
        )
        if key == "minecraft:story/shiny_gear" and cur_dim == "overworld" and has_iron_or_better and is_deep_underground:
            enriched_pb = dataclasses.replace(enriched_pb, tier=0)
            mem_boosted = True
        if has_village_known and cur_dim == "overworld" and key == "minecraft:adventure/sleep_in_bed":
            enriched_pb = dataclasses.replace(enriched_pb, tier=min(enriched_pb.tier, 1))
            mem_boosted = True
        if cur_dim == "the_nether":
            if key in {"minecraft:nether/find_fortress", "minecraft:nether/obtain_blaze_rod"} and not (key == "minecraft:nether/find_fortress" and enriched_pb.tier == 1 and mem_boosted):
                enriched_pb = dataclasses.replace(enriched_pb, tier=0)
                mem_boosted = True
            elif key.startswith("minecraft:nether/") and enriched_pb.tier > 1:
                enriched_pb = dataclasses.replace(enriched_pb, tier=1)
                mem_boosted = True
            elif not key.startswith("minecraft:nether/"):
                enriched_pb = dataclasses.replace(enriched_pb, tier=3)
                mem_boosted = False
        is_uncond = 0 if (adv_id in UNCONDITIONAL_ADVANCEMENTS or mem_boosted) else 1
        sort_key = (enriched_pb.tier, is_uncond, -enriched_pb.points, key)
        candidates.append((sort_key, enriched_pb))

    for row in (() if (cur_dim == "overworld" and not has_iron_or_better and not leash_active) else frontier_rows):
        adv_id = str(row.get("id") or "")
        pts = RULES_ADVANCEMENT_POINTS.get(adv_id, 0)
        if pts <= 0 or adv_id in completed or adv_id in CURRICULUM_PLAYBOOKS or _is_cooled(adv_id) or not allowed(adv_id) or (is_dusk_or_night and adv_id in daytime_surface) or is_suppressed_side_frontier(adv_id, cur_dim=cur_dim, completed=completed, enable_island_recon=enable_island_recon):
            continue
        if adv_id.startswith("minecraft:nether/") and adv_id != "minecraft:nether/brew_potion" and cur_dim != "the_nether":
            continue
        if adv_id.startswith("minecraft:end/") and cur_dim != "the_end":
            continue
        if not _can_attempt_target(adv_id, counts, has_iron_or_better=has_iron_or_better, world_memory=world_memory, origin=origin_pos, dim=cur_dim):
            continue
        title_zh = row.get("title_zh") or adv_id
        how_to = row.get("how_to") or row.get("description_zh") or ""
        budget_cls = (
            "expedition"
            if adv_id.startswith(("minecraft:nether/", "minecraft:end/"))
            else ("medium" if pts >= 30 else "short")
        )
        if leash_active and budget_cls not in {"micro", "short"}:
            continue
        if cur_dim == "the_nether" and adv_id.startswith("minecraft:nether/") and adv_id not in _LATE_GRIND_FRONTIER_IDS:
            frontier_tier = 1
        elif cur_dim == "the_nether" and not adv_id.startswith("minecraft:nether/"):
            frontier_tier = 3
        elif adv_id.startswith(("minecraft:nether/", "minecraft:end/")) or adv_id in _LATE_GRIND_FRONTIER_IDS:
            frontier_tier = 3
        else:
            frontier_tier = 2
        raw_target = CurriculumTarget(
            key=adv_id,
            title=f"{pts}分：{title_zh} ({adv_id.removeprefix('minecraft:')})",
            points=pts,
            tier=frontier_tier,
            budget_class=budget_cls,
            task=(
                f"尝试解锁竞赛高分成就 `{adv_id}`（RULES.md 计 {pts} 分，{title_zh}）。"
                + (f"\n官方做法线索：{how_to}" if how_to else "")
                + "\n行动前缺配方或ID不确定请先调 mc_kb_lookup；若判定当前岛屿无此结构或暂不可达，报告阻断原因立即停止以便切换高分目标。"
            ),
            extra_tools=_infer_extra_tools_for_advancement(adv_id, str(how_to)),
            advancement_id=adv_id,
        )
        enriched_t, mem_boosted = _enrich_target_with_world_memory(
            raw_target,
            world_memory=world_memory,
            bag_counts=eff_bag_for_boost,
            chest_counts=eff_chest_for_boost,
            origin=origin_pos,
            dim=cur_dim,
            include_storage_hint=not leash_active,
        )
        if leash_active and leash is not None:
            l_pos, l_rad = leash
            enriched_t = dataclasses.replace(
                enriched_t,
                task=f"[后台熔炉保活围栏：请保持在熔炉 {list(l_pos)} 周围 {int(l_rad)}m 内顺手执行，勿远航或跨维度]\n" + enriched_t.task,
            )
        is_uncond = 0 if (adv_id in UNCONDITIONAL_ADVANCEMENTS or mem_boosted) else 1
        candidates.append(((enriched_t.tier, is_uncond, -pts, adv_id), enriched_t))

    if leash_active and not candidates and leash is not None:
        l_pos, l_rad = leash
        return (
            CurriculumTarget(
                key="furnace_leash_prep",
                title="熔炉等待期顺手整备（砍木/打草/扫周边地标）",
                points=0,
                tier=1,
                budget_class="micro",
                task=(
                    f"附近熔炉@{list(l_pos)} 正在后台烧炼物资；请在距离熔炉 <= {int(l_rad)}m 范围内顺手执行轻量整备："
                    + ("若原木 < 12 则调 mc_skill_harvest_logs 补少量木头，并扫描周边地标，切勿跑远。" if allowed("island_recon_sweep") else "就地检查库存、整备工具、等待熔炼；勿回地表巡岛或找动物。")
                ),
                extra_tools=("mc_interact",),
                advancement_id=None,
            ),
            frontier_data,
        )

    if not candidates and cd:
        non_excl = {k: v for k, v in cd.items() if k not in excluded and k != "stage3_naked_scout"}
        if non_excl:
            earliest_key = min(non_excl, key=non_excl.get)
            cd.pop(earliest_key, None)
            return select_next_target(
                bot,
                cooldowns=cd,
                now=now_t,
                world_memory=world_memory,
                enable_island_recon=enable_island_recon,
                enable_night_shelter=enable_night_shelter,
                recon_done=recon_done,
                world_jobs=world_jobs,
                leash=leash,
                exclude_keys=excluded,
                reserved_counts=reserved_counts,
            )

    candidates.extend(
        collect_stage3_home_candidates(
            cur_dim=cur_dim, leash_active=leash_active, world_memory=world_memory,
            completed=completed, bag_counts=bag_counts, counts=counts,
            origin_pos=origin_pos, is_dusk_or_night=is_dusk_or_night, is_cooled=_is_cooled,
        )
    )
    if not candidates:
        if cur_dim == "overworld" and enable_island_recon and has_stashed_diamond_pickaxe(world_memory) and not has_village_known and not is_dusk_or_night and not surface():
            return build_stage2_ascend_target(origin_pos), frontier_data
        return (
            CurriculumTarget(
                key="free_explore_scoring",
                title="自由探索与高分推进",
                points=0,
                tier=4,
                budget_class="medium",
                task=("勘察周围未知区域、收集铁/钻石与食物，寻找村庄/要塞/深水结构并顺手完成沿途容易解锁的进度。" if allowed("island_recon_sweep") else "优先就地推进铁镐、盾牌、钻石装备等主线，严禁地表巡岛、畜牧或合成无关农具；缺资源则报告阻断。"),
                extra_tools=("mc_interact", "mc_posture"),
                advancement_id=None,
            ),
            frontier_data,
        )

    candidates.sort(key=lambda item: item[0])
    return candidates[0][1], frontier_data


class CurriculumSupervisor:
    """8 小时全自动计分课程督导器（二期：持久会话 + 双向门控 + 单层抢占恢复 + 柔性异步熔炉工单）。"""

    def __init__(
        self,
        bot: BotSession,
        *,
        chat_fn: Callable,
        model_name: str = "default",
        runs_dir: Path | str = "runs",
        duration_s: float = 28800.0,
        max_calls_per_episode: int | None = None,
        episode_timeout_s: float | None = None,
        tool_output_chars: int = 2200,
        cooldown_s: float = 1200.0,
        strike_limit: int = 2,
        api_error_backoff_s: float = 8.0,
        geofence: VoidGeofence | None = None,
        toolset: McToolset | None = None,
        enable_pre_ensure: bool = False,
        enable_island_recon: bool = False,
    enable_night_shelter: bool = False,
        enable_async_world_jobs: bool = True,
        on_episode_event: Callable[[dict[str, Any]], None] | None = None,
        combat_controller: Any | None = None,
    ) -> None:
        self.bot = bot
        self.chat_fn = chat_fn
        self.model_name = model_name
        self.runs_dir = Path(runs_dir)
        self.duration_s = max(1.0, float(duration_s))
        self._explicit_max_calls: int | None = (
            max(1, int(max_calls_per_episode)) if max_calls_per_episode is not None else None
        )
        self._explicit_timeout_s: float | None = (
            max(30.0, float(episode_timeout_s)) if episode_timeout_s is not None else None
        )
        self.max_calls_per_episode: int = self._explicit_max_calls or EPISODE_BUDGET_PROFILES["medium"][0]
        self.episode_timeout_s: float = self._explicit_timeout_s or EPISODE_BUDGET_PROFILES["medium"][1]
        self.tool_output_chars = max(256, int(tool_output_chars))
        self.cooldown_s = max(1.0, float(cooldown_s))
        self.strike_limit = max(1, int(strike_limit))
        self.api_error_backoff_s = max(0.0, float(api_error_backoff_s))
        self.geofence = geofence if geofence is not None else VoidGeofence.from_env()
        self.enable_pre_ensure = bool(enable_pre_ensure)
        self.enable_island_recon = bool(enable_island_recon)
        self.enable_night_shelter = bool(enable_night_shelter)
        self.enable_async_world_jobs = bool(enable_async_world_jobs)
        self.on_episode_event = on_episode_event
        self.combat_controller = combat_controller
        self.passive_radar = PassiveSpatialRadar()

        self.toolset: McToolset = (
            toolset
            if toolset is not None
            else McToolset(self.bot, geofence=self.geofence, wait_for_cooldown=True)
        )
        self.inventory_manager = InventoryManager(
            self.bot,
            world_memory=self.toolset.world_memory,
            skills=self.toolset.skills,
        )
        self.world_jobs = WorldJobRegistry()
        self.suspended_episode: SuspendedEpisode | None = None
        self._pending_preempt_key: str | None = None
        self.recon_completed: bool = False
        self._last_dry_pos: list[float] | None = None
        self.strikes: dict[str, int] = {}
        self.cooldown_tiers: dict[str, int] = {}
        self.cooldowns: dict[str, float] = {}
        self.episodes: list[dict[str, Any]] = []
        self._last_confirmed_completed_advs: set[str] = set()

    def _query_completed_advs(self) -> set[str]:
        adv = self.bot.advancements(include_recipes=False)
        completed_set = {
            (str(r["id"]) if ":" in str(r["id"]) else f"minecraft:{r['id']}")
            for r in (adv.get("advancements") or [])
            if isinstance(r, dict) and r.get("status") == "completed" and r.get("id")
        }
        self._last_confirmed_completed_advs = set(completed_set)
        return completed_set

    def _detect_surface_preempt_opportunity(
        self,
        *,
        current_key: str,
        pos: Sequence[float] | None,
        dim: str,
        is_day: bool,
        completed_advs: set[str],
        combined_counts: dict[str, int],
    ) -> str | None:
        """Detect the 3 ultra-narrow fleeting hard-preempt whitelist events (or nightfall village bed)."""
        if pos is None or len(pos) < 3:
            return None
        wm = self.toolset.world_memory
        norm_dim = normalize_dimension(dim)
        if norm_dim in {"overworld", "the_nether"}:
            self.passive_radar.maybe_scan(self.bot, wm, pos=pos, dim=norm_dim)
        if current_key in {"stage1_stash_chest", "day2_village_search", "stage2_village_resources", "stage2_relocate_stash"}:
            return None
        if norm_dim not in {"overworld", "the_nether"}:
            return None
        hit = detect_stage3_surface_preempt(
            current_key=current_key, pos=pos, norm_dim=norm_dim, completed_advs=completed_advs,
            combined_counts=combined_counts, cooldowns=self.cooldowns, wm=wm,
            surface_confirmed_fn=lambda: _surface_confirmed(self.bot, pos, norm_dim),
            nearby_entities=self.passive_radar.last_entities,
        )
        if hit is not None:
            return hit

        # Nightfall + village bed within <= 32m on surface -> 5pt `adventure/sleep_in_bed` + spawn bind
        bed_id = "minecraft:adventure/sleep_in_bed"
        if (
            norm_dim == "overworld"
            and float(pos[1]) >= 48.0
            and not is_day
            and not current_key.startswith("stage3_")
            and bed_id != current_key
            and bed_id not in completed_advs
            and self.cooldowns.get(bed_id, 0.0) <= time.monotonic()
        ):
            b_hits = wm.query_pois(["bed"], origin=pos, dim=norm_dim, limit=1)
            if b_hits and float(b_hits[0].get("dist", 999.0)) <= 32.0 and _surface_confirmed(self.bot, pos, norm_dim):
                return bed_id

        return None

    def run(
        self,
        *,
        max_episodes: int | None = None,
        stop_check: Callable[[], bool] | None = None,
        inbox: Any = None,
    ) -> dict[str, Any]:
        from .agent import run_mc_agent

        self.runs_dir.mkdir(parents=True, exist_ok=True)
        run_stem = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        summary_path = self.runs_dir / f"curriculum-{run_stem}.json"

        started_mono = time.monotonic()
        deadline_mono = started_mono + self.duration_s
        ep_index = 0
        consecutive_recovery_waits = 0
        final_status = "completed"

        def _is_stopped() -> bool:
            return bool(stop_check is not None and stop_check())

        stop_reason = "deadline"
        while time.monotonic() < deadline_mono:
            if _is_stopped():
                final_status = "interrupted"
                stop_reason = "interrupted"
                break
            if max_episodes is not None and ep_index >= max_episodes:
                stop_reason = "episode_cap"
                break

            ep_index += 1
            remaining_s = deadline_mono - time.monotonic()

            resumed_ep: SuspendedEpisode | None = None
            is_preempt_branch = False

            try:
                try:
                    st = self.bot.status()
                except ApiError as status_exc:
                    if status_exc.code == "not_connected":
                        self.bot.connect(respect_reconnect_interval=True)
                        st = self.bot.wait_until_ready(timeout_s=min(45.0, max(5.0, remaining_s)), poll_interval_s=1.0)
                    elif status_exc.code == "not_loaded":
                        time.sleep(min(1.5, max(0.2, remaining_s)))
                        st = self.bot.wait_until_ready(timeout_s=min(45.0, max(5.0, remaining_s)), poll_interval_s=1.0)
                    else:
                        raise
                if not st.get("ready"):
                    st = self.bot.wait_until_ready(timeout_s=min(60.0, remaining_s), poll_interval_s=1.0, initial_status=st)
                if st.get("busy"):
                    try:
                        self.bot.call("stop")
                    except Exception:
                        pass
                if st.get("blocking"):
                    try:
                        self.bot.call("posture", {"shield": False})
                    except Exception:
                        pass
                consecutive_recovery_waits = 0
                self.toolset._update_status_cache(st)
                cur_pos = [float(st["pos"][0]), float(st["pos"][1]), float(st["pos"][2])] if isinstance(st.get("pos"), (list, tuple)) and len(st["pos"]) >= 3 else None
                cur_dim = normalize_dimension(st.get("dimension"))
                if self.episodes and self.episodes[-1].get("target") in {"night_shelter_no_surface_logs", "stage2_night_dig3_shelter"} and self.episodes[-1].get("status") == "goal_satisfied" and st.get("is_day", True) and not (11000 <= (st.get("time_of_day") or 0) % 24000 < 23200) and _shelter_satisfied(self.bot, st) and try_zero_llm_dawn_breakout(self.bot, self.toolset.skills):
                    st = self.bot.status(); self.toolset._update_status_cache(st); cur_pos = [float(st["pos"][0]), float(st["pos"][1]), float(st["pos"][2])] if isinstance(st.get("pos"), (list, tuple)) and len(st["pos"]) >= 3 else cur_pos
                if self.episodes and self.episodes[-1].get("target") in {"night_shelter_no_surface_logs", "stage2_night_dig3_shelter", "stage1_night_hold_underground"} and self.episodes[-1].get("status") == "goal_satisfied" and (not st.get("is_day", True) or 11000 <= (st.get("time_of_day") or 0) % 24000 < 23200) and _shelter_satisfied(self.bot, st) and not (inbox is not None and inbox.has_pending()):
                    ep_index -= 1
                    time.sleep(min(5.0, remaining_s))
                    continue

                # Re-anchor `VoidGeofence` if dimension changed (e.g. Overworld <-> Nether) or server teleported/respawned the bot > 400m away!
                prev_dim = getattr(self, "_last_dim", None)
                dim_changed = prev_dim is not None and cur_dim != prev_dim
                self._last_dim = cur_dim
                if self.geofence is not None and self.geofence.enabled and cur_pos is not None:
                    if dim_changed or math.hypot(cur_pos[0] - self.geofence.center_x, cur_pos[2] - self.geofence.center_z) > self.geofence.radius:
                        self.geofence = dataclasses.replace(self.geofence, center_x=cur_pos[0], center_z=cur_pos[2])
                        self.toolset.geofence = self.geofence
                        self._last_dry_pos = None

                # Track dry-land anchor & auto-recover to shore if previous episode left the bot floating in ocean/river!
                if cur_dim == "overworld" and cur_pos is not None:
                    if not bool(st.get("in_water")) and float(cur_pos[1]) >= 63.0:
                        self._last_dry_pos = list(cur_pos)
                    elif bool(st.get("in_water")) and self._last_dry_pos is not None:
                        try:
                            self.toolset.skills.escape_water()
                            st_w = self.bot.status()
                            if bool(st_w.get("in_water")):
                                self.toolset.skills.navigate_segmented(
                                    self._last_dry_pos[0],
                                    self._last_dry_pos[2],
                                    range_m=3.0,
                                    geofence=self.geofence,
                                )
                                st = self.bot.status()
                                self.toolset._update_status_cache(st)
                                if isinstance(st.get("pos"), (list, tuple)) and len(st["pos"]) >= 3:
                                    cur_pos = [float(st["pos"][0]), float(st["pos"][1]), float(st["pos"][2])]
                        except Exception:
                            pass

                # 0-LLM passive spatial radar: prime WorldMemory before episode #1 & every 64m/dim-change
                self.passive_radar.maybe_scan(self.bot, self.toolset.world_memory, pos=cur_pos, dim=cur_dim)
                try_inspect_nearby_village_barrel(self.bot, self.toolset.skills, self.toolset.world_memory, pos=cur_pos, dim=cur_dim, toolset=self.toolset)

                # Soft ready collection: harvest any finished nearby furnace jobs between episodes!
                if self.enable_async_world_jobs:
                    try:
                        self.world_jobs.collect_ready_jobs(self.toolset.skills, origin=cur_pos, dim=cur_dim)
                    except Exception:
                        pass

                # AltoClef between-episode hygiene: auto-upgrade armor (`torso` safe) + free clutter when bag slots <= 5!
                nh_ep = st.get("nearest_hostile")
                nh_ep_dist = float(nh_ep.get("dist", 999.0)) if isinstance(nh_ep, dict) and nh_ep.get("name") else 999.0
                if (
                    self.enable_pre_ensure
                    and bool(st.get("on_ground", True))
                    and not bool(st.get("in_water"))
                    and not bool(st.get("in_lava"))
                    and nh_ep_dist > 10.0
                ):
                    try:
                        self.inventory_manager.auto_equip_best(dimension=cur_dim, preserve_offhand=True)
                        inv_hyg = self.bot.inventory()
                        if isinstance(inv_hyg.get("empty_slots"), int) and int(inv_hyg["empty_slots"]) <= 5:
                            prot_mats = (
                                _compute_reserved_materials(self.suspended_episode, total_owned_counts(inv_hyg))
                                if self.suspended_episode is not None
                                else {}
                            )
                            with self.inventory_manager.protect(prot_mats.keys()):
                                self.inventory_manager.free_slots(min_free=6)
                    except Exception:
                        pass

                # BUG-050: discard queued preempt / suspended targets incompatible with current dimension
                def _dim_compatible(tkey: str) -> bool:
                    if tkey.startswith("minecraft:nether/") and tkey != "minecraft:nether/brew_potion" and cur_dim != "the_nether":
                        return False
                    if tkey.startswith("minecraft:end/") and cur_dim != "the_end":
                        return False
                    if tkey.startswith("minecraft:husbandry/") or tkey in _SURFACE_KEYS or tkey == "minecraft:story/smelt_iron":
                        inv_q = self.bot.inventory()
                        return _dispatch_allowed(self.bot, tkey, self._query_completed_advs(), inv_q, total_owned_counts(inv_q), lambda: _surface_confirmed(self.bot, cur_pos, cur_dim))
                    return True

                if self._pending_preempt_key is not None and not _dim_compatible(self._pending_preempt_key):
                    self._pending_preempt_key = None
                if self.suspended_episode is not None and not _dim_compatible(self.suspended_episode.target.key):
                    self.suspended_episode = None

                # Priority 0: Execute live interactive user steering instructions if queued
                queued_user = [it["text"] for it in inbox.drain_events() if it.get("kind") == "user" and str(it.get("text") or "").strip()] if (inbox is not None and inbox.has_pending()) else []
                if queued_user:
                    target = build_interactive_override_target(queued_user)
                    frontier_before = compute_advancement_frontier(self.bot, limit=50)
                # Priority 1: Run a 1-level preempting opportunity target if queued
                elif self._pending_preempt_key is not None and self._pending_preempt_key in CURRICULUM_PLAYBOOKS:
                    pkey = self._pending_preempt_key
                    self._pending_preempt_key = None
                    is_preempt_branch = True
                    inv_p = self.bot.inventory()
                    bag_p, chest_p, _ = _combined_available_counts(
                        inv_p, self.toolset.world_memory, origin=cur_pos, dim=cur_dim, world_jobs=self.world_jobs
                    )
                    target, _ = _enrich_target_with_world_memory(
                        CURRICULUM_PLAYBOOKS[pkey],
                        world_memory=self.toolset.world_memory,
                        bag_counts=bag_p,
                        chest_counts=chest_p,
                        origin=cur_pos,
                        dim=cur_dim,
                    )
                    frontier_before = compute_advancement_frontier(self.bot, limit=50)
                # Priority 2: Resume suspended parent episode if its waiting WorldJob is done (or preempt branch finished)
                elif self.suspended_episode is not None and (
                    self.suspended_episode.waiting_job_id is None
                    or self.suspended_episode.waiting_job_id not in self.world_jobs.jobs
                    or time.monotonic() >= self.world_jobs.jobs[self.suspended_episode.waiting_job_id].ready_at - 8.0
                ):
                    resumed_ep = self.suspended_episode
                    self.suspended_episode = None
                    if resumed_ep.waiting_job_id and resumed_ep.waiting_job_id in self.world_jobs.jobs:
                        self.world_jobs.collect_job(self.toolset.skills, resumed_ep.waiting_job_id, wait_remaining_s=12.0)
                    inv_r = self.bot.inventory()
                    bag_r, chest_r, _ = _combined_available_counts(
                        inv_r, self.toolset.world_memory, origin=cur_pos, dim=cur_dim, world_jobs=self.world_jobs
                    )
                    target, _ = _enrich_target_with_world_memory(
                        resumed_ep.target,
                        world_memory=self.toolset.world_memory,
                        bag_counts=bag_r,
                        chest_counts=chest_r,
                        origin=cur_pos,
                        dim=cur_dim,
                    )
                    frontier_before = compute_advancement_frontier(self.bot, limit=50)
                # Priority 3: Standard target selection (with 80m furnace leash if a WorldJob is still burning!)
                else:
                    leash = self.world_jobs.active_leash(dim=cur_dim) if self.enable_async_world_jobs else None
                    excl = {self.suspended_episode.target.key} if self.suspended_episode is not None else None
                    reserved_mats = (
                        _compute_reserved_materials(self.suspended_episode, total_owned_counts(self.bot.inventory()))
                        if self.suspended_episode is not None
                        else None
                    )
                    if leash is not None:
                        is_preempt_branch = True
                    target, frontier_before = select_next_target(
                        self.bot,
                        cooldowns=self.cooldowns,
                        world_memory=self.toolset.world_memory,
                        enable_island_recon=self.enable_island_recon,
                        enable_night_shelter=self.enable_night_shelter,
                        recon_done=self.recon_completed,
                        world_jobs=self.world_jobs,
                        leash=leash,
                        exclude_keys=excl,
                        reserved_counts=reserved_mats,
                    )
                    if (
                        target.key == "furnace_leash_prep"
                        and self.episodes
                        and self.episodes[-1].get("target") == "furnace_leash_prep"
                        and self.suspended_episode is not None
                        and self.suspended_episode.waiting_job_id in self.world_jobs.jobs
                    ):
                        resumed_ep = self.suspended_episode
                        self.suspended_episode = None
                        is_preempt_branch = False
                        rem_j = max(0.0, self.world_jobs.jobs[resumed_ep.waiting_job_id].ready_at - time.monotonic())
                        self.world_jobs.collect_job(
                            self.toolset.skills,
                            resumed_ep.waiting_job_id,
                            wait_remaining_s=min(75.0, rem_j + 6.0),
                        )
                        target = resumed_ep.target

                completed_before = set(frontier_before.get("completed_ids") or [])
                score_before, _ = score_completed_advancements(completed_before)
                inv_before = self.bot.inventory()
                pick_before = _highest_pick_rank(inv_before)
                iron_before = _iron_units(inv_before)
                diamond_before = _strategic_units(inv_before, ("diamond",))
                obsidian_before = _strategic_units(inv_before, ("obsidian",))
                chunks_before = len(self.toolset.world_memory.visited_chunks)
            except AuthError as exc:
                final_status = "auth_error"
                self.episodes.append({"episode": ep_index, "status": "auth_error", "error": str(exc)})
                break
            except DeathLoopCooldownError as exc:
                ep_index -= 1
                consecutive_recovery_waits += 1
                wait_cd = min(max(5.0, float(exc.cooldown_remaining_seconds or 30.0)), max(5.0, remaining_s))
                time.sleep(wait_cd)
                continue
            except (ApiError, BotNotReadyError, RuntimeError, TimeoutError, OSError, httpx.HTTPError) as exc:
                ep_index -= 1
                consecutive_recovery_waits += 1
                if consecutive_recovery_waits > 12:
                    final_status = "disconnected"
                    stop_reason = "transport_exhausted" if isinstance(exc, httpx.HTTPError) else "recovery_exhausted"
                    self.episodes.append(
                        {
                            "episode": ep_index + 1,
                            "status": "disconnected",
                            "error_type": type(exc).__name__,
                            "error_stage": "between_episode_status",
                            "error": str(exc),
                        }
                    )
                    break
                time.sleep(min(5.0, max(1.0, remaining_s)))
                continue

            base_playbook = CURRICULUM_PLAYBOOKS.get(target.key, target)
            if resumed_ep is not None:
                ep_max_calls = max(2, int(resumed_ep.remaining_calls))
                raw_ep_timeout = max(30.0, float(resumed_ep.remaining_timeout_s))
            else:
                ep_max_calls, raw_ep_timeout = resolve_episode_budget(
                    base_playbook,
                    explicit_max_calls=self._explicit_max_calls,
                    explicit_timeout_s=self._explicit_timeout_s,
                )
            ep_timeout = min(raw_ep_timeout, max(0.5, remaining_s))
            if (
                resumed_ep is None
                and base_playbook.budget_class == "deep"
                and self._explicit_timeout_s is None
                and self.duration_s <= 4200.0
            ):
                ep_timeout = min(ep_timeout, max(540.0, self.duration_s * 0.30))
            if target.key == "stage3_night_underground_mine":
                ep_timeout = min(ep_timeout, 300.0)
            elif target.key == "minecraft:nether/obtain_ancient_debris":
                ep_timeout = min(ep_timeout, 360.0)
            if (
                is_preempt_branch
                and self.suspended_episode is not None
                and self.suspended_episode.waiting_job_id
                and self.suspended_episode.waiting_job_id in self.world_jobs.jobs
            ):
                job_rem_s = max(0.0, self.world_jobs.jobs[self.suspended_episode.waiting_job_id].ready_at - time.monotonic())
                ep_timeout = min(ep_timeout, max(45.0, job_rem_s + 40.0))

            ep_stem = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            ep_events_path = self.runs_dir / f"{ep_stem}.events.jsonl"
            ep_report_path = self.runs_dir / f"{ep_stem}.json"

            pre_ensure_res: dict[str, Any] | None = None
            satisfied_by_zero_llm = False
            paused_for_world_job = False
            eff_task = target.task
            if base_playbook.key == "minecraft:story/follow_ender_eye":
                tri_xz = getattr(self.toolset, "_triangulated_stronghold_xz", None)
                if isinstance(tri_xz, list) and len(tri_xz) == 2:
                    eff_task = (
                        f"【跨轮记忆：已通过两眼三角定位锁定要塞估算坐标 X={tri_xz[0]}, Z={tri_xz[1]}】"
                        f"无需再次从头掷眼测向！直接前往 ({tri_xz[0]}, {tri_xz[1]}) 上方（距目标 <=30m 时最多掷 1 颗确认钻地），"
                        f"抵达后立即连续调用 mc_skill_staircase(vertical='down', steps=16) 下挖至 Y=10~-10 寻找 stone_bricks / end_portal_frame！\n"
                        + eff_task
                    )
            eff_extra_tools = target.extra_tools

            with JsonlEvents(ep_events_path) as listener:
                def _sink(evt: dict[str, Any]) -> None:
                    listener(evt)
                    if self.on_episode_event is not None:
                        self.on_episode_event(evt)

                # 1) 0-LLM `pre_ensure` (wrapped with Subcortical Reflex preemption & objective completion check!)
                eff_pre_ensure = dict(base_playbook.pre_ensure)
                if base_playbook.key in {"minecraft:story/shiny_gear", "minecraft:story/mine_diamond"}:
                    owned_dm = total_owned_counts(inv_before)
                    if owned_dm.get("iron_pickaxe", 0) * 3 + owned_dm.get("iron_ingot", 0) >= 6:
                        eff_pre_ensure["iron_pickaxe"] = 2
                if base_playbook.key == "bootstrap_stone_age":
                    owned_bs = total_owned_counts(inv_before)
                    if owned_bs.get("diamond", 0) >= 3:
                        eff_pre_ensure = {"diamond_pickaxe": 1, "stone_pickaxe": 1, "stone_sword": 1}
                    elif owned_bs.get("iron_ingot", 0) >= 5:
                        eff_pre_ensure = {"iron_pickaxe": 1, "iron_sword": 1, "stone_pickaxe": 1}
                    elif owned_bs.get("iron_ingot", 0) >= 3:
                        eff_pre_ensure = {"iron_pickaxe": 1, "stone_pickaxe": 1, "stone_sword": 1}
                    elif self.enable_pre_ensure and cur_pos is not None and float(cur_pos[1]) >= 58.0:
                        try:
                            near_bs_trees = self.bot.call(
                                "find_blocks",
                                {
                                    "radius": 36,
                                    "types": ["oak_log", "spruce_log", "birch_log", "dark_oak_log", "acacia_log", "jungle_log", "cherry_log"],
                                    "limit": 1,
                                },
                            )
                            if (near_bs_trees or {}).get("blocks"):
                                eff_pre_ensure = {"any_log": 5, "wooden_pickaxe": 1, "stone_pickaxe": 1, "stone_sword": 1} if highest_pickaxe_tier(owned_bs) == 0 else {"any_log": 5, "stone_pickaxe": 1, "stone_sword": 1}
                        except Exception:
                            pass
                    if not any(owned_bs.get(w, 0) > 0 for w in ("stone_sword", "iron_sword", "diamond_sword", "netherite_sword")):
                        eff_pre_ensure.setdefault("stone_sword", 1)
                elif base_playbook.key == "bootstrap_iron_age":
                    # Promote `bootstrap_iron_age` pre_ensure to `iron_pickaxe` if >=3 iron in bag/72m chest or exposed within 28m!
                    bag_i, chest_i, _ = _combined_available_counts(
                        inv_before, self.toolset.world_memory, origin=cur_pos, dim=cur_dim, world_jobs=self.world_jobs
                    )
                    avail_iron = (
                        bag_i.get("iron_ingot", 0)
                        + bag_i.get("raw_iron", 0)
                        + chest_i.get("iron_ingot", 0)
                        + chest_i.get("raw_iron", 0)
                    )
                    if avail_iron < 3 and bag_i.get("iron_pickaxe", 0) < 1:
                        try:
                            exp_fe = self.bot.call(
                                "find_blocks",
                                {"radius": 28, "types": ["iron_ore", "deepslate_iron_ore"], "limit": 4},
                            )
                            avail_iron += len((exp_fe or {}).get("blocks") or [])
                        except Exception:
                            pass
                    if avail_iron >= 5:
                        eff_pre_ensure = {"stone_pickaxe": 1, "iron_pickaxe": 1, "iron_sword": 1}
                    elif avail_iron >= 3:
                        eff_pre_ensure = {"stone_pickaxe": 1, "iron_pickaxe": 1}

                # Surface-to-underground wood & portable crafting_table reserve:
                # Prevents running out of sticks/tables at Y=16 or Y=-54 and wasting 10+ mins climbing back up!
                if (
                    self.enable_pre_ensure
                    and base_playbook.key in {"bootstrap_iron_age", "minecraft:story/shiny_gear", "minecraft:story/mine_diamond"}
                    and cur_pos is not None
                    and float(cur_pos[1]) >= 52.0
                ):
                    owned_pre = total_owned_counts(inv_before)
                    wood_units = sum(v for k, v in owned_pre.items() if k.endswith(("_log", "_stem"))) * 4 + sum(
                        v for k, v in owned_pre.items() if k.endswith("_planks")
                    ) + owned_pre.get("stick", 0) // 2
                    want_logs = 4
                    if wood_units < 16 or owned_pre.get("crafting_table", 0) < 1:
                        try:
                            near_trees = self.bot.call(
                                "find_blocks",
                                {"radius": 40, "types": ["oak_log", "spruce_log", "birch_log", "dark_oak_log", "acacia_log", "jungle_log", "cherry_log", "mangrove_log"], "limit": 2},
                            )
                            if (near_trees or {}).get("blocks"):
                                eff_pre_ensure["any_log"] = max(int(eff_pre_ensure.get("any_log", 0)), want_logs)
                                eff_pre_ensure["any_planks"] = max(int(eff_pre_ensure.get("any_planks", 0)), 4)
                                eff_pre_ensure["crafting_table"] = max(int(eff_pre_ensure.get("crafting_table", 0)), 1)
                                eff_pre_ensure["stone_pickaxe"] = max(int(eff_pre_ensure.get("stone_pickaxe", 0)), 1)
                        except Exception:
                            pass

                # Ensure melee sword baseline for underground/combat survival (prioritize iron_sword, at least stone_sword)
                if self.enable_pre_ensure and base_playbook.key in {
                    "bootstrap_iron_age",
                    "day1_night_iron_prep",
                    "minecraft:story/shiny_gear",
                }:
                    owned_w = total_owned_counts(inv_before)
                    has_any_sword = any(
                        owned_w.get(w, 0) > 0
                        for w in ("stone_sword", "iron_sword", "diamond_sword", "netherite_sword")
                    )
                    has_iron_sword_or_better = any(
                        owned_w.get(w, 0) > 0
                        for w in ("iron_sword", "diamond_sword", "netherite_sword")
                    )
                    has_iron_pick_now = any(
                        owned_w.get(p, 0) > 0 for p in ("iron_pickaxe", "diamond_pickaxe", "netherite_pickaxe")
                    )
                    has_stick_or_wood = (
                        owned_w.get("stick", 0) >= 1
                        or any(k.endswith(("_log", "_stem", "_planks")) and v > 0 for k, v in owned_w.items())
                    )
                    if not has_iron_sword_or_better and owned_w.get("iron_ingot", 0) >= (2 if has_iron_pick_now else 5) and has_stick_or_wood:
                        eff_pre_ensure["iron_sword"] = max(int(eff_pre_ensure.get("iron_sword", 0)), 1)
                    elif not has_any_sword and has_stick_or_wood and (
                        owned_w.get("cobblestone", 0) + owned_w.get("cobbled_deepslate", 0) >= 2
                        or (cur_pos is not None and float(cur_pos[1]) >= 52.0)
                    ):
                        eff_pre_ensure["stone_sword"] = max(int(eff_pre_ensure.get("stone_sword", 0)), 1)

                _pre_fast_done = False
                if self.enable_pre_ensure and eff_pre_ensure:
                    # BUG-101 fast-path: if live `inv_before` already satisfies every requested
                    # item and no `pre_equip` is pending, skip `GenerationGuard.prime()` +
                    # `PhysicalPrerequisiteResolver.ensure_items()` + redundant status/inventory polls.
                    _owned_fast = total_owned_counts(inv_before)

                    def _fast_count(req_key: str) -> int:
                        if req_key == "any_log":
                            return sum(v for k, v in _owned_fast.items() if k.endswith(("_log", "_stem")))
                        if req_key == "any_planks":
                            return sum(v for k, v in _owned_fast.items() if k.endswith("_planks"))
                        return int(_owned_fast.get(req_key, 0))

                    if (
                        not base_playbook.pre_equip
                        and all(_fast_count(k) >= int(v) for k, v in eff_pre_ensure.items())
                    ):
                        _pre_fast_done = True
                        pre_ensure_res = {
                            "ok": True,
                            "stop_reason": "already_satisfied",
                            "steps_executed": 0,
                            "remaining_deficit": {},
                        }
                        fast_post = target.post_ensure_task or base_playbook.post_ensure_task
                        if fast_post:
                            _fast_bag, _fast_chest, _ = _combined_available_counts(
                                inv_before,
                                self.toolset.world_memory,
                                origin=cur_pos,
                                dim=cur_dim,
                                world_jobs=self.world_jobs,
                            )
                            re_enriched, _ = _enrich_target_with_world_memory(
                                base_playbook,
                                world_memory=self.toolset.world_memory,
                                bag_counts=_fast_bag,
                                chest_counts=_fast_chest,
                                origin=cur_pos,
                                dim=cur_dim,
                                include_storage_hint=False,
                                task_override=fast_post,
                            )
                            eff_task = re_enriched.task
                            eff_extra_tools = re_enriched.extra_tools

                _lit_portal_nearby = target.key == "minecraft:story/enter_the_nether" and cur_dim == "overworld" and any(float(p.get("dist", 999.0)) <= 48.0 for p in self.toolset.world_memory.query_pois(["nether_portal"], origin=cur_pos, dim="overworld", limit=1))
                if self.enable_pre_ensure and eff_pre_ensure and not _pre_fast_done and not _lit_portal_nearby:
                    try:
                        max_pre_cap = 45.0 if base_playbook.key.startswith("bootstrap_") else 90.0
                        pre_slice_s = min(ep_timeout * 0.5, max_pre_cap)
                        _sink(
                            {
                                "type": "curriculum.pre_ensure.started",
                                "episode": ep_index,
                                "target": target.key,
                                "items": eff_pre_ensure,
                            }
                        )
                        pre_guard = GenerationGuard(
                            self.bot,
                            EventSink(_sink),
                            checkpoint=lambda: None,
                            geofence=self.geofence,
                            skills=self.toolset.skills,
                            combat_controller=self.combat_controller,
                        )
                        pre_guard.prime()
                        resolver = PhysicalPrerequisiteResolver(
                            self.toolset.skills,
                            geofence=self.geofence,
                            stop_check=_is_stopped,
                            allow_underground_dfs=False,
                            world_jobs=self.world_jobs if self.enable_async_world_jobs else None,
                            parent_target_key=base_playbook.key,
                            async_smelt_threshold_s=45.0,
                        )
                        try:
                            with pre_guard._intercept_bot_calls(enable_creeper_watcher=True):
                                pre_ensure_res = resolver.ensure_items(
                                    eff_pre_ensure,
                                    max_duration_s=max(10.0, pre_slice_s),
                                    equip_slots=dict(base_playbook.pre_equip) if base_playbook.pre_equip else None,
                                )
                        except ReflexPreempted as preempt:
                            reflex_rec = pre_guard.handle_preemption(preempt.trigger, interrupted_name="pre_ensure")
                            pre_ensure_res = {
                                "ok": False,
                                "stop_reason": "reflex_preempted",
                                "steps_executed": 1,
                                "remaining_deficit": eff_pre_ensure,
                                "reflex": reflex_rec,
                            }

                        _sink(
                            {
                                "type": "curriculum.pre_ensure.completed",
                                "episode": ep_index,
                                "target": target.key,
                                "ok": pre_ensure_res.get("ok"),
                                "stop_reason": pre_ensure_res.get("stop_reason"),
                                "steps_executed": pre_ensure_res.get("steps_executed", 0),
                                "remaining_deficit": pre_ensure_res.get("remaining_deficit", {}),
                            }
                        )

                        # Check async WorldJob yield (e.g., 12 stone started in dual furnaces!)
                        if (
                            pre_ensure_res.get("stop_reason") == "waiting_for_world_job"
                            and pre_ensure_res.get("waiting_job_id")
                            and self.suspended_episode is None
                        ):
                            paused_for_world_job = True
                            self.suspended_episode = SuspendedEpisode(
                                target=base_playbook,
                                remaining_calls=ep_max_calls,
                                remaining_timeout_s=max(60.0, raw_ep_timeout),
                                anchor_pos=cur_pos,
                                reason="waiting_for_world_job",
                                progress_digest=f"已启动后台多炉熔炼工单 {pre_ensure_res.get('waiting_job_id')}",
                                waiting_job_id=str(pre_ensure_res["waiting_job_id"]),
                            )
                        else:
                            # D2 ★ Fix: Verify completion strictly via `is_objectively_satisfied` on live inventory & advancements!
                            fresh_inv = self.bot.inventory()
                            fresh_st = self.bot.status()
                            fresh_pos = (
                                [float(fresh_st["pos"][0]), float(fresh_st["pos"][1]), float(fresh_st["pos"][2])]
                                if isinstance(fresh_st.get("pos"), (list, tuple)) and len(fresh_st["pos"]) >= 3
                                else cur_pos
                            )
                            fresh_bag, fresh_chest, _ = _combined_available_counts(
                                fresh_inv,
                                self.toolset.world_memory,
                                origin=fresh_pos,
                                dim=cur_dim,
                                world_jobs=self.world_jobs,
                            )
                            done_chk = self._query_completed_advs()
                            if base_playbook.is_objectively_satisfied(done_chk, fresh_bag):
                                satisfied_by_zero_llm = True
                            else:
                                # D4.2 Fix: Dynamically re-render prompt AFTER `pre_ensure` using fresh WorldMemory!
                                if pre_ensure_res.get("ok"):
                                    post_base = target.post_ensure_task or base_playbook.post_ensure_task or target.task
                                    re_enriched, _ = _enrich_target_with_world_memory(
                                        base_playbook,
                                        world_memory=self.toolset.world_memory,
                                        bag_counts=fresh_bag,
                                        chest_counts=fresh_chest,
                                        origin=fresh_pos,
                                        dim=cur_dim,
                                        include_storage_hint=False,
                                        task_override=post_base,
                                    )
                                    eff_task = re_enriched.task
                                    eff_extra_tools = re_enriched.extra_tools
                                else:
                                    re_enriched, _ = _enrich_target_with_world_memory(
                                        base_playbook,
                                        world_memory=self.toolset.world_memory,
                                        bag_counts=fresh_bag,
                                        chest_counts=fresh_chest,
                                        origin=fresh_pos,
                                        dim=cur_dim,
                                        include_storage_hint=True,
                                    )
                                    prefix = ""
                                    if pre_ensure_res.get("steps_executed", 0) > 0:
                                        prefix = (
                                            f"[开局0-LLM备料进展：已执行 {pre_ensure_res.get('steps_executed')} 步，"
                                            f"剩余缺口={pre_ensure_res.get('remaining_deficit')}，原因={pre_ensure_res.get('stop_reason')}]\n"
                                        )
                                    eff_task = prefix + re_enriched.task
                                    eff_extra_tools = re_enriched.extra_tools
                    except Exception:
                        pre_ensure_res = None

                # Clean Snapshot Resume Briefing (`/grill-me` Decision #3)
                if resumed_ep is not None and not satisfied_by_zero_llm and not paused_for_world_job:
                    st_res = self.bot.status()
                    eff_task = (
                        f"[挂起恢复简报：原任务「{base_playbook.title}」在锚点 {resumed_ep.anchor_pos} 处暂挂（{resumed_ep.progress_digest}），"
                        f"现已恢复执行；当前最新坐标={st_res.get('pos')}，请严格依据最新实时坐标与背包完成剩余目标，勿引用挂起前旧坐标]\n"
                        + eff_task
                    )

                if target.key in {"night_shelter_no_surface_logs", "stage2_night_dig3_shelter", "stage1_night_hold_underground"} and not _shelter_satisfied(self.bot):
                    try_zero_llm_night_shelter(self.bot, self.toolset.skills)
                _bank_res = try_auto_bank_before_expedition(self.bot, self.toolset.skills, self.toolset.world_memory, target.key)
                _naked_portal_res = self.toolset.skills.build_nether_portal(enter=True, wait_s=10) if (isinstance(_bank_res, dict) and _bank_res.get("naked_first_portal")) else None
                _cc_res = None
                if not self._is_cooled_at("minecraft:adventure/fall_from_world_height") if hasattr(self, "_is_cooled_at") else (self.cooldowns.get("minecraft:adventure/fall_from_world_height", 0.0) <= time.monotonic()):
                    from ..skills.macro.caves_cliffs import try_zero_llm_caves_cliffs_episode
                    _cc_res = try_zero_llm_caves_cliffs_episode(self.bot, self.toolset.world_memory, self.toolset.skills, completed=completed_before, remaining_s=max(0.0, deadline_mono - time.monotonic()), total_duration_s=float(self.duration_s), stop_check=_is_stopped)
                    if _cc_res is not None:
                        self.cooldowns["minecraft:adventure/fall_from_world_height"] = time.monotonic() + 1800.0
                if paused_for_world_job:
                    report = {"status": "paused_for_world_job", "actor_requests": 0, "model_requests": 0, "pre_ensure": pre_ensure_res, "task": eff_task}
                elif _cc_res is not None:
                    report = {**_cc_res, "task": eff_task}
                elif isinstance(_naked_portal_res, dict) and _naked_portal_res.get("entered_nether"):
                    report = {"status": "goal_satisfied", "gate_reason": "zero_llm_naked_portal", "actor_requests": 0, "model_requests": 0, "task": eff_task}
                elif target.key in {"night_shelter_no_surface_logs", "stage2_night_dig3_shelter", "stage1_night_hold_underground"} and _shelter_satisfied(self.bot):
                    report = {"status": "goal_satisfied", "gate_reason": "safe_night_shelter", "actor_requests": 0, "model_requests": 0, "task": eff_task}
                elif target.key == "stage3_naked_scout":
                    _vb_pos = next((list(k[1:4]) for k, r in self.toolset.world_memory.containers.items() if k[0] == "overworld" and str((r or {}).get("block") or "").endswith("barrel")), None)
                    report = try_zero_llm_naked_scout_episode(self.bot, self.toolset.world_memory, self.toolset.skills, completed=completed_before, village_barrel=_vb_pos, max_duration_s=min(180.0, ep_timeout), stop_check=_is_stopped) or {"status": "answered", "actor_requests": 0, "model_requests": 0, "task": eff_task}
                    self.cooldowns["stage3_naked_scout"] = time.monotonic() + 900.0
                elif satisfied_by_zero_llm:
                    report = {"status": "answered", "actor_requests": 0, "model_requests": 0, "zero_llm_pre_ensure": pre_ensure_res, "task": eff_task}
                else:
                    shiny_bonus_deadline: list[float | None] = [None]

                    def _episode_gate(feedback: dict[str, Any]) -> dict[str, Any] | None:
                        now_g = time.monotonic()
                        try:
                            st_g = self.bot.status()
                            self.toolset._update_status_cache(st_g)
                            inv_g = self.bot.inventory()
                            done_g = self._query_completed_advs()
                        except Exception:
                            return None

                        pos_g = (
                            [float(st_g["pos"][0]), float(st_g["pos"][1]), float(st_g["pos"][2])]
                            if isinstance(st_g.get("pos"), (list, tuple)) and len(st_g["pos"]) >= 3
                            else None
                        )
                        dim_g = normalize_dimension(st_g.get("dimension"))
                        bag_g, _, comb_g = _combined_available_counts(
                            inv_g, self.toolset.world_memory, origin=pos_g, dim=dim_g, world_jobs=self.world_jobs
                        )

                        if base_playbook.key in {"night_shelter_no_surface_logs", "stage2_night_dig3_shelter", "stage1_night_hold_underground"} and _shelter_satisfied(self.bot, st_g):
                            return {"action": "complete", "reason": "safe_night_shelter"}
                        # 1. Objective `COMPLETE` gate (with 150s bounded bonus window for `shiny_gear`!)
                        if base_playbook.key == "minecraft:story/shiny_gear":
                            if "minecraft:story/shiny_gear" in done_g:
                                if shiny_bonus_deadline[0] is None:
                                    shiny_bonus_deadline[0] = now_g + SHINY_GEAR_BONUS_WINDOW_S
                                rem_bonus = shiny_bonus_deadline[0] - now_g
                                main_dur = _best_main_pick_durability(inv_g)
                                extra_dia = bag_g.get("diamond", 0) + (3 if bag_g.get("diamond_pickaxe", 0) > 0 else 0)
                                if rem_bonus <= 0 or main_dur <= MAIN_PICK_DURABILITY_FLOOR or bag_g.get("diamond_pickaxe", 0) >= 1 or extra_dia >= 5:
                                    return {"action": "complete", "reason": "shiny_gear_bonus_window_complete"}
                                return {
                                    "action": "continue",
                                    "runtime_note": (
                                        f"已穿戴钻石靴锁定75分！顺采窗口剩余 {int(rem_bonus)}s（主镐耐久={main_dur}），"
                                        "继续在当前 Y=-54 巷道补采 3 颗散钻并立即就地调 mc_skill_craft_gear('diamond_pickaxe') 合出钻石镐，切勿损耗铁镐至 35 以下。"
                                    ),
                                }
                        elif (_stash_done := check_stage1_stash_episode_complete(base_playbook.key, self.toolset.world_memory, bag_g, done_g)):
                            return {"action": "complete", "reason": _stash_done}
                        elif (_s3_done := check_stage3_planner_complete(base_playbook.key, self.toolset.world_memory, bag_g, done_g, origin_pos=st_g.get("pos"))):
                            return {"action": "complete", "reason": _s3_done}
                        elif base_playbook.is_objectively_satisfied(done_g, bag_g):
                            # Immediate 0-request shutdown (protects newly crafted `iron_pickaxe`!)
                            return {"action": "complete", "reason": "objective_goal_satisfied"}

                        # 2. Critical tool-loss `ABORT` gate
                        if base_playbook.key in {"minecraft:story/shiny_gear", "minecraft:story/mine_diamond"}:
                            if highest_pickaxe_tier(bag_g) < 3 and (bag_g.get("iron_ingot", 0) + bag_g.get("raw_iron", 0)) < 3:
                                return {"action": "abort", "reason": "lost_iron_pickaxe"}

                        # 3. Single-level surface `PAUSE` preemption (`/grill-me` Decision #3: Y>=48 only, max depth 1; never interrupt micro/short cash-ins except recon)
                        if (
                            not is_preempt_branch
                            and self.suspended_episode is None
                            and (base_playbook.budget_class not in {"micro", "short"} or base_playbook.key == "island_recon_sweep") and base_playbook.key != "day2_village_search"
                        ):
                            opp_key = self._detect_surface_preempt_opportunity(
                                current_key=base_playbook.key,
                                pos=pos_g,
                                dim=dim_g,
                                is_day=bool(st_g.get("is_day", True)),
                                completed_advs=done_g,
                                combined_counts=comb_g,
                            )
                            if opp_key is not None:
                                return {
                                    "action": "pause",
                                    "reason": "preempt_opportunity",
                                    "payload": {"preempt_key": opp_key, "anchor_pos": pos_g},
                                }
                        return None

                    rem_ep_timeout = max(0.5, min(ep_timeout, deadline_mono - time.monotonic()))
                    report = run_mc_agent(
                        eff_task,
                        self.bot,
                        chat_fn=self.chat_fn,
                        model_name=self.model_name,
                        max_calls=ep_max_calls,
                        run_timeout_s=rem_ep_timeout,
                        tool_output_chars=self.tool_output_chars,
                        stream=True,
                        on_event=_sink,
                        inbox=inbox,
                        keep_inbox_open=inbox is not None,
                        include_initial_snapshot=False,
                        stop_check=stop_check,
                        survival_guard=True,
                        hud_mode="ephemeral",
                        context_mode="sliding",
                        tool_profile="compact",
                        extra_tools=eff_extra_tools,
                        geofence=self.geofence,
                        target_advancement=target.advancement_id,
                        toolset=self.toolset,
                        episode_gate=_episode_gate,
                        combat_controller=self.combat_controller,
                    )
                    if pre_ensure_res is not None:
                        report["pre_ensure"] = pre_ensure_res

                    if report.get("status") == "paused" and isinstance(report.get("pause_payload"), dict):
                        pp = report["pause_payload"]
                        pkey = str(pp.get("preempt_key") or "")
                        if pkey in CURRICULUM_PLAYBOOKS and self.suspended_episode is None:
                            self._pending_preempt_key = pkey
                            used_s = float((report.get("events") or [{}])[-1].get("elapsed", 30.0)) if report.get("events") else 30.0
                            self.suspended_episode = SuspendedEpisode(
                                target=base_playbook,
                                remaining_calls=max(2, int(report.get("remaining_calls") or (ep_max_calls - int(report.get("actor_requests") or 1)))),
                                remaining_timeout_s=max(60.0, ep_timeout - used_s),
                                anchor_pos=pp.get("anchor_pos") or cur_pos,
                                reason="preempt_opportunity",
                                progress_digest=f"已推进 {report.get('actor_requests', 0)} 轮，途中抢占支线 {pkey}",
                                preempted_by_key=pkey,
                            )

            if target.key == "island_recon_sweep" and report.get("status") not in {"paused", "paused_for_world_job"}:
                self.recon_completed = True
                self.cooldowns["island_recon_sweep"] = max(
                    self.cooldowns.get("island_recon_sweep", 0.0),
                    time.monotonic() + 1200.0,
                )
            if target.key == "day1_night_iron_prep" and report.get("status") not in {"paused", "paused_for_world_job"}:
                self._day1_night_iron_eps = int(getattr(self, "_day1_night_iron_eps", 0)) + 1
                if self._day1_night_iron_eps >= 2:
                    self.cooldowns["day1_night_iron_prep"] = max(
                        self.cooldowns.get("day1_night_iron_prep", 0.0),
                        time.monotonic() + 900.0,
                    )
                    self._day1_night_iron_eps = 0
            if target.key in {"night_shelter_no_surface_logs", "stage2_night_dig3_shelter", "stage1_night_hold_underground"} and report.get("status") not in {"paused", "paused_for_world_job"}:
                if report.get("gate_reason") == "safe_night_shelter" or _shelter_satisfied(self.bot):
                    report.update(status="goal_satisfied", gate_reason="safe_night_shelter")
                    self._night_shelter_eps = 0
                else:
                    self._night_shelter_eps = int(getattr(self, "_night_shelter_eps", 0)) + 1
                    if self._night_shelter_eps >= 2:
                        self._night_shelter_eps = 0
                        self.cooldowns[target.key] = time.monotonic() + 300.0
            if target.key == "day2_village_search" and report.get("status") not in {"paused", "paused_for_world_job", "runtime_error"}:
                self._day2_village_eps = int(getattr(self, "_day2_village_eps", 0)) + 1
                if self._day2_village_eps >= 5:
                    self.cooldowns["day2_village_search"] = time.monotonic() + 30.0
                    self._day2_village_eps = 0
            if target.key == "recover_death_drop":
                self.cooldowns["recover_death_drop"] = max(
                    self.cooldowns.get("recover_death_drop", 0.0),
                    time.monotonic() + 260.0,
                )

            report["curriculum_episode"] = ep_index
            report["curriculum_target"] = target.key
            report["budget_class"] = target.budget_class
            report["budget_max_calls"] = ep_max_calls
            report["budget_timeout_s"] = round(ep_timeout, 1)
            report["event_log"] = str(ep_events_path)
            ep_report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

            # Objective post-episode verification (`/advancements` + `/inventory` + `WorldMemory`)
            completed_after = set(completed_before)
            pick_after = pick_before
            iron_after = iron_before
            diamond_after = diamond_before
            obsidian_after = obsidian_before
            chunks_after = len(self.toolset.world_memory.visited_chunks)
            try:
                completed_after.update(self._query_completed_advs())
                inv_after = self.bot.inventory()
                pick_after = _highest_pick_rank(inv_after)
                iron_after = _iron_units(inv_after)
                diamond_after = _strategic_units(inv_after, ("diamond",))
                obsidian_after = _strategic_units(inv_after, ("obsidian",))
            except Exception:
                inv_after = {}

            gained_advs = sorted(completed_after - completed_before)
            score_after, breakdown = score_completed_advancements(completed_after)
            bag_after_counts = total_owned_counts(inv_after) if isinstance(inv_after, dict) else {}
            objective_verified = base_playbook.is_objectively_satisfied(completed_after, bag_after_counts) or (
                target.key in {"night_shelter_no_surface_logs", "stage2_night_dig3_shelter", "stage1_night_hold_underground"} and report.get("gate_reason") == "safe_night_shelter"
            ) or bool(check_stage1_stash_episode_complete(target.key, self.toolset.world_memory, bag_after_counts, completed_after)) or bool(
                check_stage3_planner_complete(target.key, self.toolset.world_memory, bag_after_counts, completed_after)
            )
            if not objective_verified and target.key in {"minecraft:story/enter_the_nether", "stage3_reenter_nether_portal"}:
                try:
                    st_end = self.bot.status()
                    if normalize_dimension(str(st_end.get("dimension") or "")) == "the_nether":
                        time.sleep(1.0)
                        completed_after.update(self._query_completed_advs())
                        objective_verified = True
                        if report.get("status") == "limit_reached":
                            report["status"] = "goal_satisfied"
                except Exception:
                    pass
            if not objective_verified and target.key == "day2_village_search":
                wm_after = self.toolset.world_memory
                has_villager_or_poi = bool(wm_after.habitats.get(("overworld", "villager"))) or any(
                    e.dim == "overworld"
                    and e.name in {"bell", "hay_block", "lectern", "composter", "fletching_table"}
                    for e in wm_after.pois.values()
                )
                has_bed_mem = bool(getattr(wm_after, "bed_positions", None))
                if has_villager_or_poi or has_bed_mem:
                    objective_verified = True

            material_progress = (
                objective_verified
                or pick_after > pick_before
                or (target.key == "bootstrap_iron_age" and iron_after > iron_before)
                or (target.key in {"minecraft:story/shiny_gear", "minecraft:story/mine_diamond"} and diamond_after > diamond_before)
                or (target.key in {"minecraft:story/enchant_item", "minecraft:story/enter_the_nether"} and obsidian_after > obsidian_before)
                or (target.key in {"island_recon_sweep", "day2_village_search"} and chunks_after > chunks_before)
            )
            progress_made = (
                objective_verified
                or material_progress
                or (bool(gained_advs) and not target.advancement_id)
            )
            is_pause_yield = report.get("status") in {"paused", "paused_for_world_job"}
            err_lower = str(report.get("error") or "").lower()
            is_world_loading_err = (
                report.get("status") == "network_error"
                or (
                    report.get("status") == "runtime_error"
                    and any(
                        tok in err_lower
                        for tok in ("not_ready", "not_loaded", "chunk_not_loaded", "world_not_ready", "world is still loading")
                    )
                )
            )
            transient_api_err = (not progress_made) and (_is_transient_llm_error(report) or is_world_loading_err)
            _fc = self.__dict__.setdefault("_repeat_fail_counts", {})
            update_smart_cooldown(self.cooldowns, _fc, target_key=target.key, objective_verified=objective_verified, material_progress=material_progress, transient_api_error=transient_api_err)
            if is_world_loading_err:
                time.sleep(min(2.5, max(0.0, deadline_mono - time.monotonic())))

            if progress_made:
                self.strikes.pop(target.key, None)
                self.cooldown_tiers.pop(target.key, None)
                if (
                    base_playbook.budget_class == "deep"
                    and target.key not in {"minecraft:story/shiny_gear", "minecraft:story/mine_diamond"}
                    and not objective_verified
                    and report.get("status") in {"timeout", "budget_exhausted"}
                    and (diamond_after >= 3 or iron_after >= 3)
                ):
                    self.cooldowns[target.key] = max(self.cooldowns.get(target.key, 0.0), time.monotonic() + 240.0)
            elif not transient_api_err and not is_pause_yield and target.key != "furnace_leash_prep":
                cnt = self.strikes.get(target.key, 0) + 1
                self.strikes[target.key] = cnt
                _LOCAL_RESOURCE_TARGETS = {
                    "minecraft:husbandry/make_a_sign_glow", "minecraft:story/lava_bucket", "minecraft:adventure/sleep_in_bed",
                    "minecraft:husbandry/breed_an_animal", "minecraft:husbandry/tame_an_animal", "minecraft:husbandry/plant_seed",
                    "minecraft:adventure/heart_transplanter", "minecraft:story/cure_zombie_villager", "minecraft:nether/ride_strider",
                }
                final_ans_text = str(report.get("final_answer") or report.get("answer") or report.get("output") or "")
                explicit_blocked = any(
                    m in final_ans_text
                    for m in ("阻断报告", "不可达", "不可达成", "无此结构", "数量均为 0", "数量均为0", "判定阻断")
                )
                eff_strike_limit = 1 if (
                    explicit_blocked or target.key == "minecraft:husbandry/make_a_sign_glow"
                    or (target.key in _LOCAL_RESOURCE_TARGETS and report.get("status") == "answered")
                    or should_fast_cooldown_stage3(target.key, str(report.get("status") or ""))
                ) else self.strike_limit
                if cnt >= eff_strike_limit:
                    tier = self.cooldown_tiers.get(target.key, 0) + (2 if explicit_blocked else 1)
                    self.cooldown_tiers[target.key] = tier
                    if target.key.startswith(("bootstrap_", "stage1_")) or target.key in {"minecraft:story/shiny_gear", "minecraft:story/mine_diamond"}:
                        cd_dur = min(self.cooldown_s, 90.0 if target.key.startswith("bootstrap_") else 60.0)
                    else:
                        # BUG-050 exponential backoff: 1x (20m) -> 3x (60m) -> 9x (3h)
                        mult = 1 if tier <= 1 else (3 if tier == 2 else 9)
                        cd_dur = self.cooldown_s * mult
                    self.cooldowns[target.key] = time.monotonic() + cd_dur
                    self.strikes[target.key] = 0

            ep_row = {
                "episode": ep_index,
                "target": target.key,
                "target_title": target.title,
                "target_points": target.points,
                "budget_class": target.budget_class,
                "budget_max_calls": ep_max_calls,
                "status": report.get("status"),
                "objective_verified": objective_verified,
                "actor_requests": report.get("actor_requests"),
                "score_before": score_before,
                "score_after": score_after,
                "score_delta": score_after - score_before,
                "gained_advancements": gained_advs,
                "material_progress": material_progress,
                "cooled_down": target.key in self.cooldowns and self.cooldowns[target.key] > time.monotonic(),
                "transient_api_error": transient_api_err,
                "report_file": str(ep_report_path),
            }
            self.episodes.append(ep_row)

            try:
                latest_score, latest_bd = score_completed_advancements(completed_after)
            except Exception:
                latest_score, latest_bd = score_after, breakdown
            summary_payload = {
                "status": "running",
                "elapsed_s": round(time.monotonic() - started_mono, 1),
                "duration_s": self.duration_s,
                "episodes_completed": len(self.episodes),
                "current_score": latest_score,
                "completed_count": len(completed_after),
                "score_breakdown": latest_bd,
                "active_cooldowns": sorted(k for k, t in self.cooldowns.items() if t > time.monotonic()),
                "active_world_jobs": len(self.world_jobs.jobs),
                "episodes": self.episodes,
            }
            summary_path.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")

            if report.get("status") == "interrupted":
                final_status = "interrupted"
                break
            if report.get("status") == "disconnected" and time.monotonic() < deadline_mono and not _is_stopped():
                try:
                    self.bot.connect(respect_reconnect_interval=True)
                    self.bot.wait_until_ready(timeout_s=30.0, poll_interval_s=1.0)
                except Exception:
                    pass
            if transient_api_err and self.api_error_backoff_s > 0 and time.monotonic() < deadline_mono and not _is_stopped():
                time.sleep(min(self.api_error_backoff_s, max(0.0, deadline_mono - time.monotonic())))

        try:
            self.toolset.world_memory.save(force=True)
        except Exception:
            pass

        final_advancements_confirmed = False
        final_advancements_error: str | None = None
        final_completed: set[str] = set()
        for attempt_adv in range(3):
            try:
                final_completed = self._query_completed_advs()
                final_advancements_confirmed = True
                final_advancements_error = None
                break
            except Exception as exc_adv:
                final_advancements_error = f"{type(exc_adv).__name__}: {exc_adv}"
                if attempt_adv < 2:
                    try:
                        self.bot.wait_until_ready(timeout_s=3.0, poll_interval_s=0.5)
                    except Exception:
                        time.sleep(0.5)
        if final_advancements_confirmed:
            final_score, final_bd = score_completed_advancements(final_completed)
        elif self._last_confirmed_completed_advs:
            final_completed = set(self._last_confirmed_completed_advs)
            final_score, final_bd = score_completed_advancements(final_completed)
        else:
            final_score = self.episodes[-1].get("score_after", 0) if self.episodes else 0
            final_bd = {}

        final_summary = {
            "status": final_status,
            "stop_reason": stop_reason,
            "elapsed_s": round(time.monotonic() - started_mono, 1),
            "duration_s": self.duration_s,
            "episodes_completed": len(self.episodes),
            "final_score": final_score,
            "completed_count": len(final_completed),
            "score_breakdown": final_bd,
            "final_advancements_confirmed": final_advancements_confirmed,
            "final_advancements_error": final_advancements_error,
            "episodes": self.episodes,
            "summary_file": str(summary_path),
        }
        summary_path.write_text(json.dumps(final_summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return final_summary


def _highest_pick_rank(inv: dict[str, Any]) -> int:
    ranks = {
        "wooden_pickaxe": 1,
        "stone_pickaxe": 2,
        "iron_pickaxe": 3,
        "diamond_pickaxe": 4,
        "netherite_pickaxe": 5,
    }
    owned = total_owned_counts(inv)
    best = 0
    for nm, cnt in owned.items():
        if cnt > 0:
            best = max(best, ranks.get(nm, 0))
    return best


def _best_main_pick_durability(inv: dict[str, Any]) -> int:
    """Return remaining durability of the highest-tier iron/diamond/netherite pickaxe owned."""
    best_tier = 0
    best_rem = 0
    rows = list(inv.get("items") or [])
    off = inv.get("offhand")
    if isinstance(off, dict) and off.get("name"):
        rows.append(off)
    ranks = {"iron_pickaxe": 3, "diamond_pickaxe": 4, "netherite_pickaxe": 5}
    for row in rows:
        if not isinstance(row, dict):
            continue
        nm = str(row.get("name") or "").removeprefix("minecraft:")
        tier = ranks.get(nm, 0)
        if tier <= 0 or int(row.get("count") or 0) <= 0:
            continue
        max_d = int(row.get("max_durability") or PICK_MAX_DURABILITY.get(nm, 250))
        if isinstance(row.get("remaining_durability"), int):
            rem = int(row["remaining_durability"])
        elif isinstance(row.get("durability_used"), int):
            rem = max(1, max_d - int(row["durability_used"]))
        elif isinstance(row.get("damage"), int):
            rem = max(1, max_d - int(row["damage"]))
        else:
            rem = max_d
        if (tier, rem) > (best_tier, best_rem):
            best_tier, best_rem = tier, rem
    return best_rem


def _iron_units(inv: dict[str, Any]) -> int:
    owned = total_owned_counts(inv)
    return owned.get("iron_ingot", 0) + owned.get("raw_iron", 0) + owned.get("iron_block", 0) * 9


def _strategic_units(inv: dict[str, Any], names: tuple[str, ...]) -> int:
    owned = total_owned_counts(inv)
    return sum(owned.get(n, 0) for n in names)

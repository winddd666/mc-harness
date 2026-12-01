"""Stage 2 deterministic 8-sector ring scouting, frontier noise suppression, and village resource settlement."""

from __future__ import annotations

import math
from typing import Any, Callable, Sequence

from .stage1_stash import find_village_anchor, has_container_near

_SECTOR_VECTORS: dict[str, tuple[float, float, str]] = {
    "east": (1.0, 0.0, "south"),
    "southeast": (0.7071, 0.7071, "southwest"),
    "south": (0.0, 1.0, "west"),
    "southwest": (-0.7071, 0.7071, "northwest"),
    "west": (-1.0, 0.0, "north"),
    "northwest": (-0.7071, -0.7071, "northeast"),
    "north": (0.0, -1.0, "east"),
    "northeast": (0.7071, -0.7071, "southeast"),
}

_DIR_TO_QUAD = {
    "east": "SE", "southeast": "SE", "south": "SE",
    "southwest": "SW", "west": "SW",
    "northwest": "NW", "north": "NW",
    "northeast": "NE",
}

SUPPRESSED_SIDE_FRONTIER_IDS = frozenset({
    "minecraft:adventure/avoid_vibration",
    "minecraft:adventure/brush_armadillo",
    "minecraft:adventure/play_jukebox_in_meadows",
    "minecraft:adventure/minecraft_trials_edition",
    "minecraft:adventure/salvage_sherd",
    "minecraft:adventure/read_power_of_chiseled_bookshelf",
    "minecraft:adventure/heart_transplanter",
    "minecraft:husbandry/axolotl_in_a_bucket",
    "minecraft:husbandry/kill_axolotl_target",
    "minecraft:adventure/craft_decorated_pot_using_only_sherds",
    "minecraft:adventure/kill_mob_near_sculk_catalyst",
    "minecraft:adventure/walk_on_powder_snow_with_leather_boots",
    "minecraft:adventure/lightning_rod_with_villager_no_fire",
    "minecraft:adventure/spyglass_at_parrot",
    "minecraft:adventure/spyglass_at_ghast",
    "minecraft:adventure/spyglass_at_dragon",
    "minecraft:adventure/bullseye",
    "minecraft:adventure/sniper_duel",
    "minecraft:adventure/arbalistic",
    "minecraft:adventure/ol_betsy",
    "minecraft:adventure/two_birds_one_arrow",
    "minecraft:adventure/whos_the_pillager_now",
    "minecraft:adventure/throw_trident",
    "minecraft:adventure/very_very_frightening",
    "minecraft:adventure/honey_block_slide",
    "minecraft:adventure/trim_with_any_armor_pattern",
    "minecraft:adventure/trim_with_all_exclusive_armor_patterns",
    "minecraft:adventure/under_lock_and_key",
    "minecraft:adventure/crafters_crafting_crafters",
    "minecraft:adventure/lighten_up",
    "minecraft:adventure/overoverkill",
    "minecraft:adventure/blowback",
    "minecraft:adventure/who_needs_rockets",
    "minecraft:husbandry/tadpole_in_a_bucket",
    "minecraft:husbandry/wax_on",
    "minecraft:husbandry/wax_off",
    "minecraft:husbandry/allay_deliver_item_to_player",
    "minecraft:husbandry/allay_deliver_cake_to_note_block",
    "minecraft:husbandry/froglights",
    "minecraft:husbandry/leash_all_frog_variants",
    "minecraft:husbandry/plant_any_sniffer_seed",
    "minecraft:husbandry/feed_snifflet",
    "minecraft:husbandry/obtain_sniffer_egg",
    "minecraft:husbandry/whole_pack",
    "minecraft:husbandry/repair_wolf_armor",
    "minecraft:husbandry/remove_wolf_armor",
    "minecraft:husbandry/place_dried_ghast_in_water",
    "minecraft:husbandry/fishy_business",
    "minecraft:husbandry/safely_harvest_honey",
    "minecraft:husbandry/obtain_netherite_hoe",
    "minecraft:adventure/use_lodestone",
    "minecraft:adventure/summon_iron_golem",
    "minecraft:adventure/trade_at_world_height",
    "minecraft:adventure/revaulting",
    "minecraft:adventure/hero_of_the_village",
    "minecraft:adventure/voluntary_exile",
    "minecraft:adventure/totem_of_undying",
})


def is_suppressed_side_frontier(adv_id: str, *, cur_dim: str, completed: set[str], enable_island_recon: bool = True) -> bool:
    """Suppress low-yield side/biome novelty advancements during early overworld progression."""
    if not enable_island_recon or cur_dim != "overworld" or "minecraft:story/enter_the_nether" in completed:
        return False
    return adv_id in SUPPRESSED_SIDE_FRONTIER_IDS


def next_ring_scout_plan(
    world_memory: Any,
    origin_pos: Sequence[float] | None,
    *,
    home_pos: Sequence[float] | None = None,
    ring_radius: float = 340.0,
) -> dict[str, Any]:
    """Deterministically select the next 340m ring sector waypoint from WorldMemory state."""
    pos = [float(x) for x in origin_pos[:3]] if origin_pos and len(origin_pos) >= 3 else [0.0, 64.0, 0.0]
    mem_home = (getattr(world_memory, "home_bases", None) or {}).get("overworld") if world_memory is not None else None
    raw_anchor = home_pos or mem_home
    anchor = [float(x) for x in raw_anchor[:3]] if raw_anchor and len(raw_anchor) >= 3 else pos
    summary = (
        world_memory.summarize_exploration(anchor, dim="overworld", intent="village")
        if world_memory is not None and hasattr(world_memory, "summarize_exploration")
        else None
    )
    ranked = (
        list(summary["recommended_directions"])
        if summary and summary.get("recommended_directions")
        else (
            list(world_memory.unexplored_directions_8(anchor, dim="overworld", intent="village"))
            if world_memory is not None and hasattr(world_memory, "unexplored_directions_8")
            else ["east", "south", "west", "north"]
        )
    )
    quad_stats = (summary or {}).get("quadrants") or {}
    # Prefer sectors whose quadrant has not yet been swept out to 320m and is mostly land.
    def sector_score(direction: str) -> tuple[int, int, int]:
        q = quad_stats.get(_DIR_TO_QUAD.get(direction, "NE"), {})
        max_d = int(q.get("max_dist_m") or 0)
        water = int(q.get("water") or 0)
        land = int(q.get("land") or 0)
        already_swept = 1 if max_d >= 320 else 0
        mostly_water = 1 if (water >= 3 and water > land) else 0
        rank_idx = ranked.index(direction) if direction in ranked else 99
        return (already_swept, mostly_water, rank_idx)

    candidates = [d for d in _SECTOR_VECTORS if d in ranked] or list(_SECTOR_VECTORS)
    candidates.sort(key=sector_score)
    cur_r = math.hypot(pos[0] - anchor[0], pos[2] - anchor[2])
    primary = candidates[0]
    rotate_dirs = ("east", "west", "north", "south", "northeast", "southwest", "northwest", "southeast")
    if world_memory is not None:
        cursor = int(getattr(world_memory, "_stage2_sector_cursor", 0))
        if cur_r < 90.0 and cursor > 0:
            rot = [d for d in rotate_dirs if d in candidates] or list(rotate_dirs)
            primary = rot[cursor % len(rot)]
        world_memory._stage2_sector_cursor = cursor + 1
    vx, vz, arc_dir = _SECTOR_VECTORS[primary]
    tx = round(anchor[0] + vx * ring_radius)
    tz = round(anchor[2] + vz * ring_radius)
    # If already on the 250-440m ring, sweep along the perpendicular tangent instead of pushing past 500m.
    cmd_dir = arc_dir if cur_r >= 250.0 else primary
    alts = [d for d in rotate_dirs if d != primary][:3] if cur_r < 90.0 else [d for d in candidates if d != primary][:3]
    return {
        "primary_dir": primary,
        "arc_dir": arc_dir,
        "cmd_dir": cmd_dir,
        "alternatives": alts,
        "target_xz": [tx, tz],
        "current_radius_m": round(cur_r, 1),
        "brief": str((summary or {}).get("brief") or ""),
    }


def build_stage2_village_search_target(
    origin_pos: Sequence[float] | None,
    world_memory: Any,
    *,
    biome: str = "",
    home_pos: Sequence[float] | None = None,
) -> Any:
    """Build deterministic ring-sector Stage 2 village search target."""
    from .curriculum import CurriculumTarget

    plan = next_ring_scout_plan(world_memory, origin_pos, home_pos=home_pos)
    alt_str = "/".join(plan["alternatives"] or ["west", "north", "south"])
    biome_note = f"当前群系={biome}；" if biome else ""
    brief_prefix = f"{plan['brief']}\n" if plan["brief"] else ""
    directive = (
        f"[系统环扫航点：当前距原点 {plan['current_radius_m']}m，优先向 {plan['primary_dir']} 外推至约 340m 环带 {plan['target_xz']}；"
        f"若已到 250m+ 环带则改为沿切线 {plan['arc_dir']} 横扫，严禁盲目走超 480m 或只走 150m 折返]\n"
    )
    return CurriculumTarget(
        key="day2_village_search",
        title="Stage 2 白天系统环扫寻村 + 进村定居收资源",
        points=45,
        tier=0,
        budget_class="medium",
        task=(
            brief_prefix
            + directive
            + f"{biome_note}MC 村庄生成在 plains/savanna/desert/taiga/snowy_plains，遇海/深林/沼泽立即换向（若天亮刚从挖三填一地洞醒来，先抬头挖开头顶封盖出洞再扫）：\n"
            f"1) **主推指令**：直接调用 `mc_skill_scout_surface(direction='{plan['cmd_dir']}', max_duration_s=50, step_dist=32)`"
            f"（单次连续推进 ~160m 并自动 64m 扫 bell/hay_block/composter/villager；连续 2 次外推至 ~340m，再转 '{plan['arc_dir']}' 横扫；"
            f"若返回 distance_traveled=0 / path_not_found / scout_route_cooldown，立刻改用 step_dist=16 并切换备选方向 {alt_str} 脱困，切勿原地重复撞墙）；\n"
            "2) 一旦返回命中村庄方块或 villager/iron_golem，立刻停止继续 scout，直接调 "
            "`mc_find_blocks(radius=48, types=['bed','chest','hay_block','bell'])` 定位村房床与干草块，优先绑床并收集干草块与屋箱战利品。"
        ),
        extra_tools=("mc_skill_scout_surface", "mc_skill_bind_bed", "mc_skill_container"),
        advancement_id=None,
    )


def should_dispatch_stage2_village_resources(
    *,
    cur_dim: str,
    leash_active: bool,
    enable_island_recon: bool,
    world_memory: Any,
    has_village_known: bool,
    is_dusk_or_night: bool,
    counts: dict[str, int],
    is_cooled: Callable[[str], bool],
) -> bool:
    """Dispatch daytime village resource collection & barrel settlement once village is located."""
    if (
        leash_active or cur_dim != "overworld" or not enable_island_recon
        or not has_village_known or is_dusk_or_night or world_memory is None
        or is_cooled("stage2_village_resources")
    ):
        return False
    v_anchor = find_village_anchor(world_memory)
    if v_anchor is None:
        return False
    settled_container = has_container_near(world_memory, v_anchor, radius_m=80.0)
    enough_food = counts.get("hay_block", 0) >= 3 or counts.get("bread", 0) >= 6 or counts.get("wheat", 0) >= 24
    return not (settled_container and enough_food)


def build_stage2_village_resources_target(world_memory: Any, counts: dict[str, int]) -> Any:
    """Build Stage 2 post-discovery village resource harvesting and barrel settlement target."""
    from .curriculum import CurriculumTarget

    v_anchor = find_village_anchor(world_memory) or [0.0, 64.0, 0.0]
    vx, vy, vz = int(round(v_anchor[0])), int(round(v_anchor[1])), int(round(v_anchor[2]))
    food_ok = counts.get("hay_block", 0) >= 3 or counts.get("bread", 0) >= 6
    food_note = "包内食物已够" if food_ok else "优先采 3~6 块 hay_block（留小麦/合成面包）与农田作物"
    return CurriculumTarget(
        key="stage2_village_resources",
        title="Stage 2 村庄定居与物资收集（绑床/干草块/箱子/建村桶）",
        points=20,
        tier=0,
        budget_class="short",
        pre_ensure=(),
        extra_tools=("mc_skill_bind_bed", "mc_skill_container", "mc_place"),
        advancement_id=None,
        task=(
            f"[已定位村庄据点 [{vx}, {vy}, {vz}]：专心收取村庄资源并建立村庄据点，暂不硬磨村民交易或刷支线成就！]\n"
            f"1) 调 mc_find_blocks(radius=48, types=['bed','chest','hay_block','barrel','bell']) 扫描村内物资；\n"
            "2) 找村床调 mc_skill_bind_bed 绑定重生点定居；\n"
            f"3) {food_note}，并用 mc_skill_container(action='inspect'/'take') 搜索村屋箱子战利品（铁锭/食物/护甲/树苗）；\n"
            "4) 立即调 mc_skill_craft_gear('barrel') 合出木桶并在床旁平地 mc_place('barrel') 放下，调 mc_skill_container(action='deposit', block='barrel', items=...) 存入 1~2 项多余补给以在世界记忆中立下村庄补给桶。"
        ),
    )


def should_dispatch_stage2_night_shelter(
    *,
    cur_dim: str,
    leash_active: bool,
    enable_island_recon: bool,
    has_village_known: bool,
    is_dusk_or_night: bool,
    completed: set[str],
    origin_pos: Sequence[float] | None,
    is_cooled: Callable[[str], bool],
) -> bool:
    """Gate Stage 2 dusk/night dig-3-cap-1 shelter when scouting far from base without a village."""
    if (
        leash_active or cur_dim != "overworld" or not enable_island_recon
        or not is_dusk_or_night or has_village_known
        or "minecraft:story/shiny_gear" not in completed
        or is_cooled("stage2_night_dig3_shelter")
    ):
        return False
    return origin_pos is not None and float(origin_pos[1]) >= 52.0


def build_stage2_night_shelter_target(origin_pos: Sequence[float] | None) -> Any:
    """Build compact dig-3-cap-1 dusk/night survival bunker task for Stage 2 scouts."""
    from .curriculum import CurriculumTarget

    pos_str = f"[{int(origin_pos[0])}, {int(origin_pos[1])}, {int(origin_pos[2])}]" if origin_pos and len(origin_pos) >= 3 else "当前位"
    return CurriculumTarget(
        key="stage2_night_dig3_shelter",
        title="Stage 2 寻村入夜避险：原地挖三填一封顶躲夜（严禁野外放床）",
        points=0,
        tier=0,
        budget_class="short",
        pre_ensure=(),
        extra_tools=("mc_dig", "mc_place"),
        advancement_id=None,
        task=(
            f"[寻村黄昏/黑夜安全避险：当前位于 {pos_str}，尚未找到村庄]\n"
            "1) **严禁在夜间野外放床或继续摸黑跑图，也不要往回跑 300m**（多人服野外放床无法跳夜且极易被刷怪贴脸）；\n"
            "2) 立刻在脚下平整实心干地调 mc_dig 向下连挖 3 格深 1×1 地洞（确保下面不是洞穴或岩浆），落到底格后抬头用 mc_place 在正头顶 `y+2` 放 1 块 cobblestone 或 dirt 封死洞口（挖三填一）；\n"
            "3) 封顶确认安全即立刻结束本集，系统将 0-LLM 静等至天亮，天亮后敲开顶块直接在当前 300m 环带继续寻村。"
        ),
    )

"""Stage 2 deterministic 8-sector ring scouting, frontier noise suppression, and village resource settlement."""

from __future__ import annotations

import math
import time
from typing import Any, Callable, Sequence

from .stage1_stash import find_village_anchor, has_settled_barrel_near, has_village_bed_spawn

_DIRS_8 = ("east", "southeast", "south", "southwest", "west", "northwest", "north", "northeast")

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


def _resolve_stage2_anchor(
    world_memory: Any,
    pos: Sequence[float],
    *,
    home_pos: Sequence[float] | None = None,
) -> list[float]:
    """Resolve and persist a stable Stage 2 scout origin even when WorldMemory has no home_base yet."""
    mem_home = (getattr(world_memory, "home_bases", None) or {}).get("overworld") if world_memory is not None else None
    mem_anchor = getattr(world_memory, "_stage2_scout_anchor", None) if world_memory is not None else None
    raw = home_pos or mem_home or mem_anchor
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        return [float(raw[0]), float(raw[1]), float(raw[2])]
    resolved = [float(pos[0]), float(pos[1]), float(pos[2])]
    if world_memory is not None:
        world_memory._stage2_scout_anchor = list(resolved)
    return resolved


def _clockwise_ring_candidates(
    pos: Sequence[float],
    anchor: Sequence[float],
    *,
    blocked: set[str] | None = None,
    ring_radius: float = 220.0,
) -> tuple[float, list[str]]:
    """Return `(radius_m, unblocked_clockwise_ring_dirs)` aimed along the `ring_radius` chord."""
    dx = float(pos[0]) - float(anchor[0])
    dz = float(pos[2]) - float(anchor[2])
    cur_r = math.hypot(dx, dz)
    theta = math.atan2(dz, dx)
    target_x = float(anchor[0]) + ring_radius * math.cos(theta + 0.50)
    target_z = float(anchor[2]) + ring_radius * math.sin(theta + 0.50)
    heading = math.atan2(target_z - float(pos[2]), target_x - float(pos[0]))
    idx0 = round((heading % (2.0 * math.pi)) / (math.pi / 4.0)) % 8
    blk = blocked or set()
    ordered = [_DIRS_8[(idx0 + off) % 8] for off in (0, 1, -1, 2, -2, 3, -3, 4)]
    unblocked = [d for d in ordered if d not in blk] or ordered
    return cur_r, unblocked


def attach_overworld_ring_steering(
    result: dict[str, Any],
    world_memory: Any,
    *,
    direction: str,
    blocked_dirs: Sequence[str],
    found_target: bool,
    dimension: str = "overworld",
    ring_radius: float = 220.0,
) -> None:
    """Attach live `unexplored_directions` and radial clockwise ring steering to `scout_surface` results."""
    final_pos = result.get("final_pos")
    if final_pos is not None and not result.get("ok") and dimension == "overworld" and hasattr(world_memory, "unexplored_directions_8"):
        rec_dirs = world_memory.unexplored_directions_8(final_pos, dim="overworld", exclude=set(blocked_dirs))
        if rec_dirs:
            result["unexplored_directions"] = rec_dirs[:3]
    if dimension != "overworld" or final_pos is None or world_memory is None:
        return
    if found_target:
        v_poi = next((p for p in (result.get("detected_pois") or []) if isinstance(p, dict) and p.get("name") not in {"lava", "chest", "obsidian"} and isinstance(p.get("pos"), list)), None)
        if v_poi is not None:
            vp = v_poi["pos"]
            result["ring_hint"] = (
                f"[已命中村庄特征 {v_poi.get('name')}@({int(vp[0])},{int(vp[1])},{int(vp[2])})] 严禁再调 mc_skill_scout_surface！"
                f"立即调 mc_move_to(x={int(vp[0])}, z={int(vp[2])}, allow_partial=True) 分段推进进村"
                "（若中间隔河/水体，允许直接用 mc_move_to(..., allow_partial=True, ignore_hurt=True) 游泳渡过去！），抵达后立刻扫床绑床。"
            )
        return
    anchor = _resolve_stage2_anchor(world_memory, final_pos)
    now_m = time.monotonic()
    recent = getattr(world_memory, "_stage2_recent_blocked", None)
    if not isinstance(recent, dict):
        recent = {}
        world_memory._stage2_recent_blocked = recent
    for k in [dk for dk, (_, ts) in recent.items() if (now_m - float(ts)) > 90.0]:
        recent.pop(k, None)
    blocked = {str(d).lower() for d in blocked_dirs if str(d).lower() in _DIRS_8}
    for bd, (bpos, _) in recent.items():
        if math.hypot(float(final_pos[0]) - float(bpos[0]), float(final_pos[2]) - float(bpos[1])) <= 48.0:
            blocked.add(bd)
    failed_local = not result.get("ok") and (
        result.get("stop_reason") in {"in_water", "water_escape_failed", "path_not_found", "no_path", "scout_route_cooldown", "stalled"}
        or float(result.get("distance_traveled") or 0.0) < 4.0
    )
    d_fail = str(direction).lower() if failed_local else ""
    if failed_local and d_fail in _DIRS_8:
        blocked.add(d_fail)
        recent[d_fail] = ([float(final_pos[0]), float(final_pos[2])], now_m)
    fallback_dirs = sorted(
        (d for d in _DIRS_8 if d != d_fail),
        key=lambda d: float((recent.get(d) or (None, 0.0))[1]),
    )
    local_fails = sum(
        1 for _, (bp, _) in recent.items()
        if math.hypot(float(final_pos[0]) - float(bp[0]), float(final_pos[2]) - float(bp[1])) <= 48.0
    )
    ring_sectors = getattr(world_memory, "_stage2_ring_sectors", None)
    if not isinstance(ring_sectors, dict):
        ring_sectors = {}
        world_memory._stage2_ring_sectors = ring_sectors
    ring_idx = max(0, min(3, int(getattr(world_memory, "_stage2_ring_idx", 0) or 0)))
    eff_radius = ring_radius + 240.0 * ring_idx
    dx = float(final_pos[0]) - anchor[0]
    dz = float(final_pos[2]) - anchor[2]
    cur_r = math.hypot(dx, dz)
    wp_idx = int(getattr(world_memory, "_stage2_wp_idx", 0) or 0) % 8
    visited = ring_sectors.setdefault(ring_idx, set())
    if cur_r >= eff_radius - 95.0:
        cur_sec = int(round((math.atan2(dz, dx) % (2.0 * math.pi)) / (math.pi / 4.0))) % 8
        visited.add(cur_sec)
        prev_sec = getattr(world_memory, "_stage2_last_ring_sec", None)
        stall_cnt = (int(getattr(world_memory, "_stage2_sec_stall_cnt", 0) or 0) + 1) if prev_sec == cur_sec else 1
        world_memory._stage2_last_ring_sec = cur_sec
        world_memory._stage2_sec_stall_cnt = stall_cnt
        if stall_cnt >= 2:
            visited.add(wp_idx)
            wp_idx = (wp_idx + 1) % 8
            world_memory._stage2_sec_stall_cnt = 0
        else:
            wp_idx = (cur_sec + 1) % 8
    else:
        for _ in range(8):
            vx, vz, _ = _SECTOR_VECTORS[_DIRS_8[wp_idx]]
            wx, wz = anchor[0] + vx * eff_radius, anchor[2] + vz * eff_radius
            if math.hypot(float(final_pos[0]) - wx, float(final_pos[2]) - wz) <= 90.0:
                visited.add(wp_idx)
                wp_idx = (wp_idx + 1) % 8
                continue
            break
    if failed_local and local_fails >= 2:
        visited.add(wp_idx)
        wp_idx = (wp_idx + 1) % 8
    if len(visited) >= 6 and ring_idx < 3:
        ring_idx += 1
        world_memory._stage2_ring_idx = ring_idx
        eff_radius = ring_radius + 240.0 * ring_idx
        visited = ring_sectors.setdefault(ring_idx, set())
    world_memory._stage2_wp_idx = wp_idx
    vx, vz, _ = _SECTOR_VECTORS[_DIRS_8[wp_idx]]
    wx, wz = anchor[0] + vx * eff_radius * 1.05, anchor[2] + vz * eff_radius * 1.05
    to_ang = math.atan2(wz - float(final_pos[2]), wx - float(final_pos[0])) % (2.0 * math.pi)
    base_idx = int(round(to_ang / (math.pi / 4.0))) % 8
    # Prefer clockwise offsets (+1, +2) over counter-clockwise (-1, -2) to prevent north<->south ping-pong!
    candidates = [_DIRS_8[(base_idx + o) % 8] for o in (0, 1, 2, -1, 3, -2, 4) if _DIRS_8[(base_idx + o) % 8] not in blocked]
    if 50.0 <= cur_r < eff_radius - 95.0:
        ux, uz = dx / cur_r, dz / cur_r
        out_cands = [d for d in candidates if (_SECTOR_VECTORS[d][0] * ux + _SECTOR_VECTORS[d][1] * uz) >= -0.1 and d != d_fail]
        if out_cands:
            candidates = out_cands
    if not candidates:
        candidates = list(fallback_dirs)
    if d_fail:
        candidates = [d for d in candidates if d != d_fail] or fallback_dirs
    phase = "ring_sweep" if cur_r >= eff_radius - 95.0 else "outbound"
    next_dir = candidates[0]
    alt_dir = candidates[1] if len(candidates) > 1 else _DIRS_8[(_DIRS_8.index(next_dir) + 1) % 8]
    rec_step = 16 if len(blocked) >= 2 else 32
    unstick_note = " 周边多向受阻，先调 mc_skill_unstick() 脱离地形再侦察。" if (failed_local and local_fails >= 4) else ""
    result["dist_from_anchor_m"] = round(cur_r, 1)
    result["ring_phase"] = phase
    result["ring_radius_m"] = round(eff_radius, 1)
    result["recommended_next_direction"] = next_dir
    result["ring_hint"] = (
        f"[{int(eff_radius)}m 8航点环扫] 距锚点 {cur_r:.0f}m（环#{ring_idx + 1} 航点#{wp_idx + 1}/8={_DIRS_8[wp_idx]} 约({int(wx)},{int(wz)})，已扫 {len(visited)}/8）；"
        f"下一段直接调 mc_skill_scout_surface(direction='{next_dir}', max_duration_s=50, step_dist={rec_step}, ignore_hostiles=True)，遇水/受阻改换 '{alt_dir}'。{unstick_note}"
    )


def next_ring_scout_plan(
    world_memory: Any,
    origin_pos: Sequence[float] | None,
    *,
    home_pos: Sequence[float] | None = None,
    ring_radius: float = 320.0,
) -> dict[str, Any]:
    """Deterministically select the next 340m ring sector waypoint from WorldMemory state."""
    pos = [float(x) for x in origin_pos[:3]] if origin_pos and len(origin_pos) >= 3 else [0.0, 64.0, 0.0]
    anchor = _resolve_stage2_anchor(world_memory, pos, home_pos=home_pos)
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
    vx, vz, fallback_arc = _SECTOR_VECTORS[primary]
    tx = round(anchor[0] + vx * ring_radius)
    tz = round(anchor[2] + vz * ring_radius)
    if cur_r >= 240.0:
        _, ring_dirs = _clockwise_ring_candidates(pos, anchor, ring_radius=320.0)
        arc_dir = ring_dirs[0]
        cmd_dir = arc_dir
    else:
        arc_dir = fallback_arc
        cmd_dir = primary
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
    dp_hits = world_memory.query_pois(["dirt_path"], origin=origin_pos, dim="overworld", limit=1) if (world_memory is not None and hasattr(world_memory, "query_pois")) else []
    dp_lead = ""
    if dp_hits and isinstance(dp_hits[0].get("pos"), list) and len(dp_hits[0]["pos"]) >= 3:
        dp = dp_hits[0]["pos"]
        dp_lead = (
            f"[高优先村路线索：记忆已扫到 dirt_path@({int(dp[0])},{int(dp[1])},{int(dp[2])})！"
            f"先直接 mc_move_to(x={int(dp[0])}, z={int(dp[2])}, allow_partial=True) 分段奔赴核验村庄并扫床绑床"
            "（若中间隔水/河道，允许加 ignore_hurt=True 直接渡水过去），勿重新盲扫！]\n"
        )
    directive = (
        dp_lead
        + f"[空手高速射线探村：当前距锚点 {plan['current_radius_m']}m，优先沿 {plan['cmd_dir']} 直线外推至 ~480m 射线 {plan['target_xz']}；"
        "空手无损不惧战损，遇怪严禁停步反击，遇海/死路立即切下一条射线]\n"
    )
    return CurriculumTarget(
        key="day2_village_search",
        title="Stage 2 白天高速射线寻村 + 进村定居收资源",
        points=45,
        tier=0,
        budget_class="medium",
        task=(
            brief_prefix
            + directive
            + f"{biome_note}**空手/轻装直接高速探村，严禁原地先砍树做石镐或造装备**。MC 村庄生成在 plains/savanna/desert/taiga/snowy_plains，遇海/深林立即换向（若刚从地洞醒来先挖顶块出洞）：\n"
            f"1) **主推指令**：直接调用 `mc_skill_scout_surface(direction='{plan['cmd_dir']}', max_duration_s=50, step_dist=32, ignore_hostiles=True)`（不要手传含 chest 的 target_types，避免废门/自家箱假阳性打断；"
            f"每次回执带 `dist_from_anchor_m` / `recommended_next_direction` / `ring_hint`，**下一次调用必须改用回执推荐的 `recommended_next_direction`**；"
            f"若遇 in_water / path_not_found 立即切方向外推，连续受阻用 step_dist=16；若返回 path_not_found 且 distance_traveled=0 说明在坑内，先调 `mc_skill_staircase(direction='east', vertical='up', steps=4)` 或 `mc_skill_unstick` 爬出坑再继续）；\n"
            "2) 一旦返回 `target_found`（含 `dirt_path` 村路或村庄方块/村民），立即停扫并先 `mc_move_to` 走近该 `dirt_path`/方块坐标，再调 "
            "`mc_find_blocks(radius=128, types=['bed','chest','hay_block','bell','composter'])` 与 `mc_get_entities(radius=64, types=['villager'])` 锁定村庄中心，空手即可直接绑床并翻箱拆干草块。"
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
    bed_bound = has_village_bed_spawn(world_memory, v_anchor, radius_m=96.0)
    settled_barrel = has_settled_barrel_near(world_memory, v_anchor, radius_m=80.0)
    return not (bed_bound and settled_barrel)


def build_stage2_village_resources_target(world_memory: Any, counts: dict[str, int]) -> Any:
    """Build Stage 2 post-discovery village resource harvesting and barrel settlement target."""
    from .curriculum import CurriculumTarget

    v_anchor = find_village_anchor(world_memory) or [0.0, 64.0, 0.0]
    vx, vy, vz = int(round(v_anchor[0])), int(round(v_anchor[1])), int(round(v_anchor[2]))
    food_ok = counts.get("hay_block", 0) >= 3 or counts.get("bread", 0) >= 6
    food_note = "包内食物已够" if food_ok else "顺手采 3~6 块 hay_block（留小麦/合成面包）与农田作物"
    return CurriculumTarget(
        key="stage2_village_resources",
        title="Stage 2 村庄定居与物资收集（绑床/干草块/箱子/建村桶）",
        points=20,
        tier=0,
        budget_class="short",
        pre_ensure=(),
        extra_tools=("mc_skill_bind_bed", "mc_skill_container", "mc_window_view", "mc_place"),
        advancement_id=None,
        task=(
            f"[已定位村庄据点 [{vx}, {vy}, {vz}]：专心完成村庄绑床与立村桶定居，达标即自动结集，勿反复翻空箱子！]\n"
            "1) 调 mc_find_blocks(radius=48, types=['bed','hay_block','barrel','chest','bell']) 扫描村内物资；\n"
            "2) 立即找最近村床调 mc_skill_bind_bed 绑定重生点定居；\n"
            "3) **立村桶闭环**：若包内缺 3~4 原木（或无 32 格内工作台）先就近砍 1 棵村边树补木，随后直接调 mc_skill_craft_gear('barrel')（自动摆工作台、合木板与木台阶），在床旁平地 mc_place('barrel') 放下并调 mc_skill_container(action='put', block='barrel', x=..., y=..., z=..., items=[{'item':'dirt','count':1}]) 或存入 1~2 项多余补给立下村庄桶（绑床+立桶完成即自动结集）；\n"
            f"4) 若顺路可收 {food_note}；查看箱内物品请用 mc_window_view，严禁给 mc_skill_container 传 action='inspect'/'list'、空 items 或 item='all'/'any'。"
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


_SHELTER_SOFT_DIGGABLE = frozenset({
    "dirt", "grass_block", "coarse_dirt", "rooted_dirt", "podzol",
    "mycelium", "mud", "clay", "sand", "red_sand", "gravel", "snow_block",
})
_SHELTER_STONE_DIGGABLE = frozenset({
    "stone", "cobblestone", "andesite", "diorite", "granite", "sandstone", "red_sandstone", "tuff",
})
_SHELTER_HAZARD_FLOOR = frozenset({
    "air", "cave_air", "void_air", "water", "flowing_water", "lava", "flowing_lava", "bubble_column", "powder_snow",
})
_SHELTER_CAP_BLOCKS = (
    "dirt", "cobblestone", "cobbled_deepslate", "coarse_dirt", "sandstone", "stone", "andesite",
    "diorite", "granite", "netherrack", "mud", "clay", "oak_planks", "spruce_planks", "birch_planks",
    "jungle_planks", "acacia_planks", "dark_oak_planks", "oak_log", "spruce_log", "jungle_log",
)


def _shelter_block_name(bot: Any, x: int, y: int, z: int) -> str:
    try:
        res = bot.call("get_block", {"pos": [x, y, z]})
        return str((res or {}).get("name") or (res or {}).get("block") or "").removeprefix("minecraft:")
    except Exception:
        return ""


def _pick_cap_block(inv: dict[str, Any] | None) -> str | None:
    items = (inv or {}).get("items") or []
    counts: dict[str, int] = {}
    for row in items:
        if isinstance(row, dict) and row.get("name"):
            counts[str(row["name"])] = counts.get(str(row["name"]), 0) + int(row.get("count") or 0)
    return next((name for name in _SHELTER_CAP_BLOCKS if counts.get(name, 0) >= 1), None)


def try_zero_llm_night_shelter(bot: Any, skills: Any = None) -> dict[str, Any] | None:
    """Deterministically dig a 3-deep 1x1 bunker and cap y+2 with zero LLM calls."""
    try:
        st = bot.status()
    except Exception:
        return None
    pos = st.get("pos") if isinstance(st, dict) else None
    if (
        not isinstance(st, dict)
        or str(st.get("dimension") or "").lower().split(":")[-1] != "overworld"
        or st.get("alive") is False
        or st.get("ready") is False
        or st.get("in_water")
        or st.get("in_lava")
        or not isinstance(pos, (list, tuple))
        or len(pos) < 3
    ):
        return None
    x0, cy, z0 = math.floor(float(pos[0])), math.floor(float(pos[1])), math.floor(float(pos[2]))
    passable = frozenset({"air", "cave_air", "void_air", "torch", "wall_torch", "water", "flowing_water"})
    if (
        _shelter_block_name(bot, x0, cy + 2, z0) not in passable
        and all(
            _shelter_block_name(bot, x0 + ox, cy + dy, z0 + oz) not in passable
            for ox, oz in ((1, 0), (-1, 0), (0, 1), (0, -1))
            for dy in (0, 1)
        )
    ):
        return {"ok": True, "pos": [x0, cy, z0], "already_sealed": True}
    # If a hostile mob is right on top of us (<=8m), sprint away ~18m before digging to prevent spawn-camping loops
    nh = st.get("nearest_hostile")
    if isinstance(nh, dict) and isinstance(nh.get("dist"), (int, float)) and float(nh["dist"]) <= 8.0:
        hpos = nh.get("pos")
        if isinstance(hpos, (list, tuple)) and len(hpos) >= 3:
            dx, dz = float(pos[0]) - float(hpos[0]), float(pos[2]) - float(hpos[2])
            norm = math.hypot(dx, dz) or 1.0
            try:
                bot.call("move_to", {"x": round(float(pos[0]) + (dx / norm) * 18.0, 1), "z": round(float(pos[2]) + (dz / norm) * 18.0, 1), "range": 3.0, "timeout": 5000, "allow_partial": True}, timeout_s=6.0)
                st2 = bot.status()
                if isinstance(st2, dict) and isinstance(st2.get("pos"), (list, tuple)) and len(st2["pos"]) >= 3:
                    st, pos = st2, st2["pos"]
                    x0, cy, z0 = math.floor(float(pos[0])), math.floor(float(pos[1])), math.floor(float(pos[2]))
            except Exception:
                pass
    try:
        inv0 = bot.inventory()
    except Exception:
        inv0 = {}
    if cy < 52:
        cap_blk = _pick_cap_block(inv0)
        if cap_blk is None:
            return None
        placed = 0
        if _shelter_block_name(bot, x0, cy + 2, z0) in passable:
            try:
                bot.call("place", {"item": cap_blk, "pos": [x0, cy + 2, z0]})
                placed += 1
            except Exception:
                return None
        for ox, oz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            for dy in (0, 1):
                if _shelter_block_name(bot, x0 + ox, cy + dy, z0 + oz) in passable:
                    try:
                        bot.call("place", {"item": cap_blk, "pos": [x0 + ox, cy + dy, z0 + oz]})
                        placed += 1
                    except Exception:
                        pass
        return {"ok": True, "pos": [x0, cy, z0], "sealed_blocks": placed, "block": cap_blk} if placed > 0 else None
    has_pick = any(
        isinstance(row, dict) and str(row.get("name") or "").endswith("_pickaxe") and int(row.get("count") or 0) > 0
        for row in ((inv0 or {}).get("items") or [])
    )
    diggable = _SHELTER_SOFT_DIGGABLE | (_SHELTER_STONE_DIGGABLE if has_pick else frozenset())
    has_cap0 = _pick_cap_block(inv0) is not None
    non_falling_dig = diggable - frozenset({"sand", "red_sand", "gravel"})
    passable_head = frozenset({"air", "cave_air", "void_air", "short_grass", "grass", "tall_grass", "fern", "snow", "dead_bush", "poppy", "dandelion"})
    offsets = sorted(((dx, dz) for dx in range(-3, 4) for dz in range(-3, 4) if abs(dx) + abs(dz) <= 3), key=lambda o: abs(o[0]) + abs(o[1]))
    chosen: tuple[int, int, int, int] | None = None
    for depth in (3, 2):
        for dx, dz in offsets:
            cx, cz = x0 + dx, z0 + dz
            for ly in (cy, cy + 1, cy - 1):
                if ly < 52:
                    continue
                if (cx, ly, cz) != (x0, cy, z0) and any(_shelter_block_name(bot, cx, ly + h, cz) not in passable_head for h in (0, 1)):
                    continue
                col = [_shelter_block_name(bot, cx, ly - d, cz) for d in range(1, depth + 1)]
                if any(b not in diggable for b in col):
                    continue
                if not has_cap0 and not any(b in non_falling_dig for b in col):
                    continue
                floor_name = _shelter_block_name(bot, cx, ly - depth - 1, cz)
                if not floor_name or floor_name in _SHELTER_HAZARD_FLOOR:
                    continue
                if depth == 2 and any(_shelter_block_name(bot, cx + ox, ly - d, cz + oz) in _SHELTER_HAZARD_FLOOR for d in (1, 2) for ox, oz in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                    continue
                has_support = any(
                    (nb := _shelter_block_name(bot, cx + ox, ly - 1, cz + oz)) and nb not in _SHELTER_HAZARD_FLOOR
                    for ox, oz in ((1, 0), (-1, 0), (0, 1), (0, -1))
                )
                if has_support:
                    chosen = (cx, ly, cz, depth)
                    break
            if chosen is not None:
                break
        if chosen is not None:
            break
    if chosen is None:
        return None
    cx, ly, cz, depth = chosen
    if (cx, ly, cz) != (x0, cy, z0):
        try:
            bot.call("move_to", {"x": cx + 0.5, "y": ly, "z": cz + 0.5, "range": 0.45, "timeout": 5000, "stop_on": ["death"]})
            st_m = bot.status()
            pm = (st_m or {}).get("pos") or []
            if len(pm) < 3 or abs(float(pm[0]) - (cx + 0.5)) > 1.2 or abs(float(pm[2]) - (cz + 0.5)) > 1.2:
                return None
            ly = math.floor(float(pm[1]))
        except Exception:
            return None
    cy = ly
    for d in range(1, depth + 1):
        try:
            res = bot.call("dig", {"pos": [cx, cy - d, cz], "collect": True, "stop_on": ["death"]})
        except Exception:
            return None
        if isinstance(res, dict) and res.get("interrupted_by"):
            return None
    fy = cy
    for _ in range(4):
        try:
            st2 = bot.status()
            pos2 = st2.get("pos") or []
            fy = math.floor(float(pos2[1]))
        except Exception:
            return None
        if fy <= cy - depth:
            break
        time.sleep(0.15)
    if fy > cy - 2:
        return None
    cap_blk = _pick_cap_block(bot.inventory() if hasattr(bot, "inventory") else inv0)
    if cap_blk is None:
        time.sleep(0.35)
        try:
            cap_blk = _pick_cap_block(bot.inventory())
        except Exception:
            cap_blk = None
    if cap_blk is None:
        return None
    if depth == 2 and not any(_shelter_block_name(bot, cx + ox, fy + 2, cz + oz) not in (_SHELTER_HAZARD_FLOOR | passable_head) for ox, oz in ((1, 0), (-1, 0), (0, 1), (0, -1))):
        try:
            bot.call("place", {"item": cap_blk, "pos": [cx + 1, fy + 2, cz]})
        except Exception:
            pass
    try:
        bot.call("place", {"item": cap_blk, "pos": [cx, fy + 2, cz]})
    except Exception:
        return None
    return {"ok": True, "pos": [cx, fy, cz], "cap": [cx, fy + 2, cz], "block": cap_blk}


def build_stage2_ascend_target(origin_pos: Sequence[float] | None) -> Any:
    """Guide a Stage 1-graduated bot trapped underground/in a pit back to surface for village search."""
    from .curriculum import CurriculumTarget

    y_note = f"当前 Y={int(origin_pos[1])}，" if isinstance(origin_pos, (list, tuple)) and len(origin_pos) >= 3 else ""
    return CurriculumTarget(
        key="stage2_ascend_to_surface",
        title="Stage 2 回地表准备：爬出地下/坑洞再高速寻村",
        points=0,
        tier=0,
        budget_class="short",
        task=(
            f"Stage 1 钻石镐已存桶毕业，{y_note}当前身处地下或坑洞，**严禁继续下矿或挖钻**！\n"
            "立即调用 `mc_skill_staircase(direction='east', vertical='up', steps=10)`（受阻换 north/west/south 或 `mc_skill_unstick` / 垫方块）"
            "快速爬回地表露天草地（Y>=64），回到地表后系统会自动切入 Stage 2 高速寻村。"
        ),
        extra_tools=("mc_skill_staircase", "mc_skill_unstick"),
        advancement_id=None,
    )


def try_zero_llm_dawn_breakout(bot: Any, skills: Any = None) -> bool:
    """Break out of a sealed dig-3-cap-1 shelter at dawn with zero LLM calls."""
    try:
        st = bot.status()
        pos = st.get("pos")
        if not isinstance(pos, (list, tuple)) or len(pos) < 3:
            return False
    except Exception:
        return False
    fx, fy, fz = math.floor(float(pos[0])), math.floor(float(pos[1])), math.floor(float(pos[2]))
    for dy in (2, 3):
        name = _shelter_block_name(bot, fx, fy + dy, fz)
        if name and name not in {"air", "cave_air", "void_air"}:
            try:
                bot.call("dig", {"pos": [fx, fy + dy, fz], "collect": True, "stop_on": ["hurt", "death"]})
            except Exception:
                return False
    if skills is not None and hasattr(skills, "_dig_pillar_up"):
        try:
            skills._dig_pillar_up(steps=4, stop_on_ore=False)
            pos_p = (bot.status().get("pos") or [])
            if len(pos_p) >= 3 and float(pos_p[1]) >= fy + 2:
                return True
        except Exception:
            pass
    if skills is not None and hasattr(skills, "staircase"):
        for d in ("east", "north", "west", "south"):
            try:
                skills.staircase(direction=d, vertical="up", steps=4)
                st2 = bot.status()
                pos2 = st2.get("pos") or []
                if len(pos2) >= 3 and float(pos2[1]) >= fy + 2:
                    return True
            except Exception:
                continue
    return False


def should_suppress_storage_hint(target_key: str, world_memory: Any, origin_pos: Sequence[float] | None) -> bool:
    """Suppress container withdrawal hints during Stage 2 light-kit scouting, lava/stash tasks, or deep bootstrap."""
    from .stage1_stash import has_stashed_diamond_pickaxe

    if target_key in {
        "day2_village_search", "stage2_night_dig3_shelter", "stage1_stash_chest",
        "stage1_layer_stash", "stage1_night_hold_underground", "minecraft:story/lava_bucket",
    }:
        return True
    if world_memory is not None and has_stashed_diamond_pickaxe(world_memory) and find_village_anchor(world_memory) is None:
        return True
    if target_key.startswith("bootstrap_") and origin_pos is not None and len(origin_pos) >= 3 and float(origin_pos[1]) < 50.0:
        return True
    return False

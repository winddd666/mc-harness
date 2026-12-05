"""0-LLM Naked Suicide Scout: zero-risk, combat-free, shelter-free WorldMemory mapper.

Preconditions:
- Spawn point is bound in village (`minecraft:adventure/sleep_in_bed` completed).
- Inventory carries zero valuable gear/resources (everything stashed in village barrel).

Behavior:
- Pure 0-LLM sprint movement (`sprint=True, allow_partial=True, ignore_hurt=True`).
- Never digs night shelter, never stops to fight, never walks back.
- Fires `PassiveSpatialRadar` (`find_blocks(radius=128)` / `get_entities(radius=64)`) to populate
  `WorldMemory` with high-value structures (strongholds, trial chambers, deep dark, beehives,
  pumpkins, amethyst geodes, ruined portals, villages, rare mobs).
- Death simply teleports the scout back to the village bed for free with zero gear loss.
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable, Sequence

from .passive_radar import PassiveSpatialRadar

_NAKED_SCOUT_VALUABLE_EXACT: frozenset[str] = frozenset(
    {
        "diamond",
        "emerald",
        "obsidian",
        "ancient_debris",
        "netherite_scrap",
        "netherite_ingot",
        "netherite_upgrade_smithing_template",
        "blaze_rod",
        "blaze_powder",
        "ender_pearl",
        "ender_eye",
        "enchanting_table",
        "spyglass",
        "lapis_lazuli",
        "iron_ingot",
        "iron_block",
        "gold_ingot",
        "gold_block",
        "raw_iron",
        "raw_gold",
        "wither_skeleton_skull",
        "totem_of_undying",
        "lodestone",
        "water_bucket",
        "lava_bucket",
        "flint_and_steel",
        "shield",
        "bow",
        "crossbow",
    }
)

_NAKED_SCOUT_VALUABLE_PREFIXES: tuple[str, ...] = (
    "diamond_",
    "netherite_",
    "iron_",
    "golden_",
    "music_disc_",
    "enchanted_",
)

_DIR_VECTORS: dict[str, tuple[float, float]] = {
    "east": (1.0, 0.0),
    "southeast": (0.7071, 0.7071),
    "south": (0.0, 1.0),
    "southwest": (-0.7071, 0.7071),
    "west": (-1.0, 0.0),
    "northwest": (-0.7071, -0.7071),
    "north": (0.0, -1.0),
    "northeast": (0.7071, -0.7071),
}

_NOTABLE_POIS: frozenset[str] = frozenset(
    {
        "end_portal_frame",
        "trial_spawner",
        "vault",
        "sculk_catalyst",
        "sculk_shrieker",
        "amethyst_cluster",
        "bee_nest",
        "beehive",
        "pumpkin",
        "bell",
        "suspicious_sand",
        "suspicious_gravel",
        "crying_obsidian",
        "nether_bricks",
        "nether_brick_fence",
        "gilded_blackstone",
        "polished_blackstone_bricks",
        "ancient_debris",
    }
)

_NETHER_STRUCTURE_POIS: tuple[str, ...] = (
    "nether_bricks",
    "nether_brick_fence",
    "gilded_blackstone",
    "polished_blackstone_bricks",
)


def is_bag_safe_for_naked_scout(bag_counts: dict[str, int]) -> tuple[bool, list[str]]:
    """Return `(is_safe, blocked_items)` ensuring no valuable gear/loot is risked."""
    blocked: list[str] = []
    for raw_name, raw_cnt in (bag_counts or {}).items():
        if int(raw_cnt or 0) <= 0:
            continue
        name = str(raw_name).removeprefix("minecraft:").lower()
        if name in _NAKED_SCOUT_VALUABLE_EXACT or name.startswith(_NAKED_SCOUT_VALUABLE_PREFIXES):
            blocked.append(name)
    blocked.sort()
    return (len(blocked) == 0), blocked


def can_launch_naked_scout(
    *,
    completed: set[str],
    bag_counts: dict[str, int],
    world_memory: Any,
    cur_dim: str = "overworld",
) -> tuple[bool, str]:
    """Check strict safety preconditions before launching a 0-LLM naked scout sweep (overworld or the_nether)."""
    norm_dim = str(cur_dim or "").removeprefix("minecraft:").lower()
    if norm_dim not in {"overworld", "the_nether"}:
        return False, f"unsupported_dim:{norm_dim}"
    if world_memory is None:
        return False, "no_world_memory"
    has_bed_bound = "minecraft:adventure/sleep_in_bed" in completed or bool(getattr(world_memory, "bed_spawn", None)) or bool(getattr(world_memory, "bed_positions", None))
    if not has_bed_bound:
        return False, "spawn_bed_not_bound"
    safe, blocked = is_bag_safe_for_naked_scout(bag_counts)
    if not safe:
        return False, f"valuables_in_bag:{','.join(blocked[:4])}"
    return True, "ok"


def run_naked_scout_sweep(
    bot: Any,
    world_memory: Any,
    *,
    dim: str = "overworld",
    directions: Sequence[str] = ("east", "southeast", "south", "southwest", "west", "northwest", "north", "northeast"),
    max_duration_s: float = 240.0,
    step_dist: int = 32,
    stop_check: Callable[[], bool] | None = None,
    radar: PassiveSpatialRadar | None = None,
) -> dict[str, Any]:
    """Run a 0-LLM, combat-free, shelter-free sprint sweep purely to enrich `WorldMemory`.

    In `the_nether`, simultaneously scans Fortress (`nether_bricks`) and Bastion (`gilded_blackstone` /
    `polished_blackstone_bricks`) via 128m radar and sprints toward newly discovered structures to pop
    +30 discovery advancements even while naked.
    """
    t0 = time.monotonic()
    deadline = t0 + max(10.0, float(max_duration_s))
    rad = radar if radar is not None else PassiveSpatialRadar()
    norm_dim = str(dim or "overworld").removeprefix("minecraft:").lower()

    try:
        st0 = bot.status() or {}
        pos0 = st0.get("pos") or [0.0, 64.0, 0.0]
        start_pos = [float(pos0[0]), float(pos0[1]), float(pos0[2])]
        if st0.get("dimension"):
            norm_dim = str(st0.get("dimension")).removeprefix("minecraft:").lower()
    except Exception:
        return {"ok": False, "reason": "status_failed", "steps": 0, "pois_discovered": 0}

    pois_before_keys = set(getattr(world_memory, "pois", {}).keys())
    rad.maybe_scan(bot, world_memory, pos=start_pos, dim=norm_dim, force=True)

    dir_list = [d for d in directions if d in _DIR_VECTORS] or ["east", "south", "west", "north"]
    dir_idx = 0
    steps = 0
    stalls = 0
    max_dist_m = 0.0
    died_to_respawn = False
    cur_pos = list(start_pos)
    rushed_structures: set[str] = set()
    rush_stalls: dict[str, int] = {}

    while time.monotonic() < deadline:
        if stop_check is not None and stop_check():
            break

        # In the_nether, if 128m radar spotted an unvisited Fortress or Bastion, dash toward it for +30 discovery
        rush_target: tuple[int, int] | None = None
        rush_group: str | None = None
        if norm_dim == "the_nether" and hasattr(world_memory, "query_pois"):
            for group_tag, block_names in (
                ("fortress", ["nether_bricks", "nether_brick_fence"]),
                ("bastion", ["gilded_blackstone", "polished_blackstone_bricks"]),
            ):
                if group_tag in rushed_structures:
                    continue
                hits = world_memory.query_pois(block_names, origin=cur_pos, dim="the_nether", limit=1)
                if hits and float(hits[0].get("dist", 999.0)) <= 128.0:
                    hp_pos = hits[0].get("pos") or []
                    if len(hp_pos) >= 3:
                        rush_group = group_tag
                        if float(hits[0].get("dist", 999.0)) <= 12.0:
                            rushed_structures.add(group_tag)
                            rush_group = None
                            continue
                        if rush_stalls.get(group_tag, 0) == 1:
                            # First stall on direct rush: try a 20m perpendicular detour around cliff/lava
                            dx = float(hp_pos[0]) - cur_pos[0]
                            dz = float(hp_pos[2]) - cur_pos[2]
                            norm = max(1.0, math.hypot(dx, dz))
                            rush_target = (int(round(cur_pos[0] - dz / norm * 20.0)), int(round(cur_pos[2] + dx / norm * 20.0)))
                        else:
                            rush_target = (int(hp_pos[0]), int(hp_pos[2]))
                        break

        if rush_target is not None:
            tx, tz = rush_target
        else:
            vx, vz = _DIR_VECTORS[dir_list[dir_idx % len(dir_list)]]
            tx = int(round(cur_pos[0] + vx * max(12, int(step_dist))))
            tz = int(round(cur_pos[2] + vz * max(12, int(step_dist))))

        try:
            res = bot.call(
                "move_to",
                {
                    "x": tx,
                    "z": tz,
                    "range": 3,
                    "sprint": True,
                    "allow_partial": True,
                    "ignore_hurt": True,
                    "timeout_ms": 12000,
                },
            )
        except Exception:
            res = {"ok": False, "error": {"code": "move_exception"}}

        if isinstance(res, dict):
            err_code = str(((res.get("error") or {}).get("code") if isinstance(res.get("error"), dict) else res.get("error")) or "").lower()
            if "dead" in err_code or "death" in err_code:
                died_to_respawn = True
                break

        try:
            st = bot.status() or {}
            hp = float(st.get("health", 20.0) or 20.0)
            p = st.get("pos")
            if hp <= 0.0 or not isinstance(p, (list, tuple)) or len(p) < 3:
                died_to_respawn = True
                break
            new_pos = [float(p[0]), float(p[1]), float(p[2])]
        except Exception:
            break

        moved = math.hypot(new_pos[0] - cur_pos[0], new_pos[2] - cur_pos[2])
        cur_pos = new_pos
        steps += 1
        dist_from_start = math.hypot(cur_pos[0] - start_pos[0], cur_pos[2] - start_pos[2])
        max_dist_m = max(max_dist_m, dist_from_start)

        # Feed 128m block radar + 64m entity radar directly into WorldMemory
        rad.maybe_scan(bot, world_memory, pos=cur_pos, dim=norm_dim)

        if moved < 6.0:
            if rush_group is not None:
                rush_stalls[rush_group] = rush_stalls.get(rush_group, 0) + 1
                if rush_stalls[rush_group] >= 2:
                    rushed_structures.add(rush_group)
                dir_idx += 1
            else:
                stalls += 1
                dir_idx += 1
                if stalls >= len(dir_list) * 2:
                    break
        else:
            stalls = 0
            if rush_group is not None:
                rush_stalls[rush_group] = 0

    pois_after = getattr(world_memory, "pois", {})
    new_keys = set(pois_after.keys()) - pois_before_keys
    notable = sorted({
        str(getattr(pois_after[k], "name", ""))
        for k in new_keys
        if str(getattr(pois_after[k], "name", "")) in _NOTABLE_POIS
    })
    return {
        "ok": True,
        "dim": norm_dim,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "steps": steps,
        "max_dist_m": round(max_dist_m, 1),
        "died_to_respawn": died_to_respawn,
        "pois_before": len(pois_before_keys),
        "pois_after": len(pois_after),
        "pois_discovered": len(new_keys),
        "notable_discoveries": notable,
    }


def try_zero_llm_naked_scout_episode(
    bot: Any,
    world_memory: Any,
    skills: Any = None,
    *,
    completed: set[str],
    village_barrel: Sequence[int] | None = None,
    max_duration_s: float = 180.0,
    stop_check: Callable[[], bool] | None = None,
) -> dict[str, Any] | None:
    """0-LLM end-to-end naked scout: stash valuables to village barrel if needed, then sprint-map."""
    from ..skills import total_owned_counts

    if world_memory is None or ("minecraft:adventure/sleep_in_bed" not in completed and not getattr(world_memory, "bed_spawn", None) and not getattr(world_memory, "bed_positions", None)):
        return None
    try:
        st0 = bot.status() or {}
        cur_dim = str(st0.get("dimension") or "overworld").removeprefix("minecraft:").lower()
        inv0 = bot.inventory() or {}
    except Exception:
        return None

    bag_counts = total_owned_counts(inv0)
    safe, blocked = is_bag_safe_for_naked_scout(bag_counts)
    if not safe and cur_dim == "overworld" and village_barrel is not None and len(village_barrel) >= 3 and skills is not None:
        # Unequip worn armor & offhand first so diamond_boots / shield / iron_chestplate can be stashed cleanly
        armor_map = inv0.get("armor") if isinstance(inv0.get("armor"), dict) else {}
        for api_slot, key in (("head", "head"), ("torso", "chest"), ("legs", "legs"), ("feet", "feet")):
            if armor_map.get(key):
                try:
                    bot.call("unequip", {"slot": api_slot})
                except Exception:
                    pass
        if inv0.get("offhand"):
            try:
                bot.call("unequip", {"slot": "off-hand"})
            except Exception:
                pass
        try:
            inv0 = bot.inventory() or inv0
            bag_counts = total_owned_counts(inv0)
            safe, blocked = is_bag_safe_for_naked_scout(bag_counts)
        except Exception:
            pass
        # 0-LLM stash all valuables into village barrel before departing naked
        deposit_items = [
            {"item": name, "count": int(bag_counts.get(name, 0) or 0)}
            for name in blocked
            if int(bag_counts.get(name, 0) or 0) > 0
        ]
        if deposit_items and hasattr(skills, "container_batch"):
            try:
                skills.container_batch(
                    deposit_items,
                    action="put",
                    block="barrel",
                    x=int(village_barrel[0]),
                    y=int(village_barrel[1]),
                    z=int(village_barrel[2]),
                    dim="overworld",
                    verify_target=True,
                )
                inv1 = bot.inventory() or {}
                bag_counts = total_owned_counts(inv1)
                safe, blocked = is_bag_safe_for_naked_scout(bag_counts)
            except Exception:
                pass

    ok_launch, reason = can_launch_naked_scout(
        completed=completed, bag_counts=bag_counts, world_memory=world_memory, cur_dim=cur_dim
    )
    if not ok_launch:
        return {"status": "answered", "gate_reason": f"naked_scout_skipped:{reason}", "actor_requests": 0, "model_requests": 0}

    res = run_naked_scout_sweep(
        bot,
        world_memory,
        dim=cur_dim,
        max_duration_s=max_duration_s,
        stop_check=stop_check,
    )
    return {
        "status": "goal_satisfied" if res.get("ok") else "answered",
        "gate_reason": "naked_scout_complete",
        "actor_requests": 0,
        "model_requests": 0,
        "naked_scout": res,
    }

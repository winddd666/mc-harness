"""Smart curriculum cooldown & event-driven wake-up helpers.

Design rules:
- Stage 1 / Stage 2 backbone projects NEVER get long branch-switch cooldowns.
- Stage 3 flexible branches get:
  1. Progress exemption: `material_progress=True` resets consecutive zero-progress fail count.
  2. 2 consecutive zero-progress fails -> 600s branch-switch cooldown (pivots cleanly to other tracks).
  3. Event-driven early wake-up: if key materials or a fresh nearby POI arrive, clear cooldown immediately.
"""

from __future__ import annotations

import time
from typing import Any, Sequence

# Hard-pinned Stage 1 & Stage 2 backbone targets: never switched away on 600s cooldown.
PROTECTED_BACKBONE_TARGETS: frozenset[str] = frozenset({
    "bootstrap_stone_age",
    "stage1_stash_chest",
    "day2_village_search",
    "stage2_village_resources",
    "stage2_relocate_stash",
    "stage2_night_dig3_shelter",
})

# Stage 3 flexible branches eligible for 2-consecutive-zero-progress-fail 600s branch switch.
SWITCHABLE_BRANCH_TARGETS: frozenset[str] = frozenset({
    "stage3_fill_water_bucket",
    "stage3_harvest_obsidian",
    "minecraft:story/enter_the_nether",
    "minecraft:story/deflect_arrow",
    "minecraft:adventure/kill_a_mob",
    "minecraft:story/lava_bucket",
    "minecraft:nether/obtain_blaze_rod",
    "minecraft:nether/obtain_ancient_debris",
    "minecraft:nether/obtain_crying_obsidian",
    "minecraft:nether/find_fortress",
    "minecraft:nether/find_bastion",
    "minecraft:nether/loot_bastion",
})


def update_smart_cooldown(
    cooldowns: dict[str, float],
    fail_counts: dict[str, int],
    *,
    target_key: str,
    objective_verified: bool,
    material_progress: bool,
    transient_api_error: bool = False,
    now: float | None = None,
) -> bool:
    """Update consecutive zero-progress fail tracker; return True if a 600s branch switch fired."""
    if target_key in PROTECTED_BACKBONE_TARGETS:
        fail_counts.pop(target_key, None)
        return False
    if transient_api_error:
        return False
    if objective_verified or material_progress:
        fail_counts[target_key] = 0
        return False
    if target_key not in SWITCHABLE_BRANCH_TARGETS:
        return False
    fail_counts[target_key] = int(fail_counts.get(target_key, 0)) + 1
    if fail_counts[target_key] >= 2:
        t_now = time.monotonic() if now is None else now
        cooldowns[target_key] = max(cooldowns.get(target_key, 0.0), t_now + 600.0)
        fail_counts[target_key] = 0
        return True
    return False


def wake_cooled_targets_on_evidence(
    cooldowns: dict[str, float],
    *,
    cur_dim: str,
    counts: dict[str, int],
    world_memory: Any,
    origin_pos: Sequence[float] | None,
    now: float | None = None,
) -> list[str]:
    """Clear cooldown early if newly acquired materials or nearby POIs make a cooled branch ready."""
    t_now = time.monotonic() if now is None else now
    woken: list[str] = []

    def _is_active_cool(key: str) -> bool:
        return cooldowns.get(key, 0.0) > t_now

    def _wake(key: str) -> None:
        if _is_active_cool(key):
            cooldowns.pop(key, None)
            woken.append(key)

    def _poi_within(names: list[str], dim: str, max_dist: float) -> bool:
        if world_memory is None or origin_pos is None or not hasattr(world_memory, "query_pois"):
            return False
        try:
            hits = world_memory.query_pois(names, origin=origin_pos, dim=dim, limit=1)
            return bool(hits and float(hits[0].get("dist", 999.0)) <= max_dist)
        except Exception:
            return False

    if cur_dim == "overworld":
        has_steel = int(counts.get("flint_and_steel", 0) or 0) >= 1
        if (int(counts.get("obsidian", 0) or 0) >= 10 and has_steel) or _poi_within(["nether_portal"], "overworld", 48.0):
            _wake("minecraft:story/enter_the_nether")
        if int(counts.get("water_bucket", 0) or 0) >= 1 and _poi_within(["lava"], "overworld", 48.0):
            _wake("stage3_harvest_obsidian")
    elif cur_dim == "the_nether":
        if _poi_within(["nether_bricks", "nether_brick_fence"], "the_nether", 64.0):
            _wake("minecraft:nether/find_fortress")
        if _poi_within(["gilded_blackstone", "polished_blackstone_bricks"], "the_nether", 64.0):
            _wake("minecraft:nether/find_bastion")
        if _poi_within(["crying_obsidian"], "the_nether", 48.0):
            _wake("minecraft:nether/obtain_crying_obsidian")
    return woken

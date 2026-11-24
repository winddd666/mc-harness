"""Use a suitable main-hand pickaxe to clear a climbing route."""

from __future__ import annotations

import math
from typing import Any

from ._base import (
    ApiError,
    BLOCK_MIN_PICKAXE_TIER,
    PICKAXE_TIERS,
    STAIR_FILLER_BLOCKS,
    _StairSession,
    _best_pickaxe_in_inv,
    _clean_block,
    _plank_equivalent,
    _stick_craft_batches,
)


_ROCK = {"tuff", "calcite", "basalt", "blackstone", "netherrack", "end_stone", "sandstone", "red_sandstone"}
_DIAMOND_ONLY = {"ancient_debris", "crying_obsidian"}
_DIG_INTERRUPTS = {"hurt", "death", "dead", "died", "interrupted"}
_STONE_PICKAXE_INPUTS = {"cobblestone", "cobbled_deepslate", "blackstone"}


def _confirmed_stair_height_delta(
    before: dict[str, Any], after: dict[str, Any], steps_done: int, vertical: str,
) -> float | None:
    """Credit a partial staircase only from a settled read in the same life and dimension."""
    if (
        steps_done == 0 or after.get("on_ground") is not True
        or after.get("alive") is False or after.get("ready") is False
        or after.get("in_water") or after.get("in_lava")
        or before.get("dimension") != after.get("dimension")
        or (before.get("last_death") or {}).get("t") != (after.get("last_death") or {}).get("t")
    ):
        return None
    health_before, health_after = before.get("health"), after.get("health")
    if isinstance(health_before, (int, float)) and isinstance(health_after, (int, float)) and health_after < health_before:
        return None
    start, end = before.get("pos"), after.get("pos")
    if not all(isinstance(pos, (list, tuple)) and len(pos) >= 3 and isinstance(pos[1], (int, float)) for pos in (start, end)):
        return None
    delta = end[1] - start[1]
    forward_height = -delta if vertical == "down" else delta
    return round(delta, 3) if math.isfinite(delta) and forward_height >= 0.8 else None


def _stair_filler(counts: dict[str, int], excluded: set[str] | frozenset[str] = frozenset()) -> str | None:
    available = [name for name in STAIR_FILLER_BLOCKS if name not in excluded and counts.get(name, 0) > 0]
    plank = next((name for name in sorted(counts) if name.endswith("_planks") and name not in excluded and counts[name] > 0), None)
    if _best_pickaxe_in_inv(counts)[1] >= PICKAXE_TIERS["stone_pickaxe"]:
        return available[0] if available else plank

    non_recipe = next((name for name in available if name not in _STONE_PICKAXE_INPUTS), None)
    if non_recipe:
        return non_recipe
    stone_inputs = sum(counts.get(name, 0) for name in _STONE_PICKAXE_INPUTS)
    wood_reserve = (0 if counts.get("crafting_table", 0) else 4) + 2 * _stick_craft_batches(2, counts.get("stick", 0))
    if plank and stone_inputs <= 3 and _plank_equivalent(counts) > wood_reserve:
        return plank
    return available[0] if available else plank


class _StairDigStopped(Exception):
    def __init__(self, code: str, pos: list[int], block: str, **details: Any) -> None:
        super().__init__(code)
        self.info = {"code": code, "pos": pos, "block": block, **details}


def _check_descent_pickaxe(bot: _StairSession, pos: list[int], block: str) -> None:
    if bot.pickaxe_tier == 0 and (block in BLOCK_MIN_PICKAXE_TIER or block in _ROCK or block in _DIAMOND_ONLY):
        required = PICKAXE_TIERS["diamond_pickaxe"] if block in _DIAMOND_ONLY else BLOCK_MIN_PICKAXE_TIER.get(block, 1)
        raise _StairDigStopped(
            "tool_tier_insufficient", pos, block, current_tier=0, required_tier=required,
            message=f"下挖 {block} 需要镐。请先装备合适的镐，或换到泥土等可徒手挖掘的路线。",
        )


def _dig_descent_cell(bot: _StairSession, pos: list[int], block: str, *, stop_on_death: bool = True) -> None:
    _check_descent_pickaxe(bot, pos, block)
    bot.last_dig_block = block
    body = {"pos": pos, "collect": True}
    if stop_on_death:
        body["stop_on"] = ["death"]
    bot.call("dig", body)


def _dig_ascent_cell(bot: _StairSession, pos: list[int], block: str, *, pillar: bool = False) -> None:
    # Mining uses the same inventory slot and durability schema. Import at runtime
    # because its base imports the public macro skills module.
    from ..mining._base import _choose_pickaxe_for_tier, _extract_item_remaining_durability, _pickaxe_inventory_summary

    inv = bot.inventory()
    held = inv.get("held") or {}
    held = held if isinstance(held, dict) else {}
    held_name = _clean_block(held.get("name"))
    held_tier = PICKAXE_TIERS.get(held_name, 0) if _extract_item_remaining_durability(held) > 0 else 0
    block_tier = BLOCK_MIN_PICKAXE_TIER.get(block, 0)
    if block in _DIAMOND_ONLY:
        block_tier = PICKAXE_TIERS["diamond_pickaxe"]
    if block_tier or block in _ROCK or held_tier >= PICKAXE_TIERS["iron_pickaxe"]:
        picks, max_tier, _ = _pickaxe_inventory_summary(inv)
        required = block_tier if pillar or block_tier > 1 else 0
        if max_tier < required:
            raise _StairDigStopped(
                "insufficient_pickaxe_tier", pos, block, required_tier=required,
                current_pickaxe=held_name or None, current_tier=held_tier,
            )
        chosen = _choose_pickaxe_for_tier(picks, block_tier)
        if chosen and (held_name != chosen["name"] or held_tier == 0):
            try:
                equipped = bot.call("equip", {"item": chosen["name"], "slot": "hand"})
            except ApiError as err:
                if err.code in _DIG_INTERRUPTS:
                    raise _StairDigStopped(err.code, pos, block, interrupted_by=err.code) from err
                equipped = None
            if equipped and equipped.get("interrupted_by"):
                interrupt = equipped["interrupted_by"]
                raise _StairDigStopped(interrupt, pos, block, interrupted_by=interrupt)
            observed = (equipped or {}).get("held")
            fresh = bot.inventory() if observed is None else {}
            observed = observed if observed is not None else fresh.get("held")
            confirmed = (
                isinstance(observed, dict) and _clean_block(observed.get("name")) == chosen["name"]
                and _extract_item_remaining_durability(observed) > 0
            )
            # Older adapters omit hand metadata. An accepted equip can keep an
            # ordinary-rock escape open if the bag has only one pickaxe type.
            legacy = (
                equipped is not None and block_tier <= 1 and all("held" not in row for row in (inv, equipped, fresh))
                and equipped.get("equipped") in (None, chosen["name"])
                and all(pick["name"] == chosen["name"] for pick in picks)
            )
            if not (confirmed or legacy):
                raise _StairDigStopped("pickaxe_equip_unconfirmed", pos, block, expected_pickaxe=chosen["name"])
            held_tier = chosen["tier"] if confirmed else None
    bot.pickaxe_tier = held_tier
    bot.last_dig_block = block
    try:
        result = bot.call("dig", {"pos": pos, "collect": True, "stop_on": ["hurt", "death"]})
    except ApiError as err:
        interrupt = err.context.get("interrupted_by") or err.code
        if interrupt not in _DIG_INTERRUPTS:
            raise
        if _clean_block(err.context.get("dug")) == block:
            bot.progress["dug_count"] += 1
        raise _StairDigStopped(interrupt, pos, block, interrupted_by=interrupt) from err
    if result.get("interrupted_by"):
        if _clean_block(result.get("dug")) != block:
            bot.progress["dug_count"] -= 1
        interrupt = result["interrupted_by"]
        raise _StairDigStopped(interrupt, pos, block, interrupted_by=interrupt)

"""Wall-pocket cover digging helper for ranged/melee escape."""

from __future__ import annotations

import math
import time
from typing import Any

from ._base import (
    ApiError,
    PICKAXE_TIERS,
    _best_pickaxe_in_inv,
    _clean_block,
    _inventory_counts,
)

_FLUID_OR_BEDROCK = {"water", "lava", "flowing_water", "flowing_lava", "bedrock"}
_SOLID_PREF = ("cobblestone", "cobbled_deepslate", "dirt", "andesite", "diorite", "granite", "netherrack")
_HAND_DROP_BLOCKS = {"grass_block", "dirt", "coarse_dirt", "rooted_dirt", "podzol", "mycelium", "mud"}
_PICK_DROP_BLOCKS = {"stone", "cobblestone", "deepslate", "cobbled_deepslate", "andesite", "diorite", "granite", "netherrack"}


def _pick_filler(inv: dict[str, int]) -> str | None:
    cand = next((name for name in _SOLID_PREF if inv.get(name, 0) >= 2), None)
    if cand is not None:
        return cand
    return next(
        (name for name, cnt in sorted(inv.items()) if cnt >= 2 and name.endswith(("_planks", "_log", "_stem"))),
        None,
    )


def dig_cover_pocket(skills: Any) -> dict[str, Any]:
    """Step into a 1x2 wall pocket and seal the entry behind us to break line of sight."""
    bot = skills.bot

    def _blk(pos_xyz: list[int]) -> str:
        res = bot.call("get_block", {"pos": pos_xyz})
        return str(res.get("name") or res.get("block") or "air").removeprefix("minecraft:")

    counts = _inventory_counts(bot)
    filler = _pick_filler(counts)
    _, inv_pick_tier = _best_pickaxe_in_inv(counts)
    st = bot.status()
    pos = st.get("pos") or [0.0, 64.0, 0.0]
    bx, by, bz = math.floor(float(pos[0])), math.floor(float(pos[1])), math.floor(float(pos[2]))
    has_pick = max(inv_pick_tier, PICKAXE_TIERS.get(_clean_block((st.get("held") or {}).get("name")), 0)) >= 1

    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        feet = [bx + dx, by, bz + dz]
        head = [bx + dx, by + 1, bz + dz]
        back_deep = [bx + dx * 2, by, bz + dz * 2]
        try:
            feet_name, head_name, deep_name = _blk(feet), _blk(head), _blk(back_deep)
        except ApiError:
            continue
        if feet_name in _FLUID_OR_BEDROCK or head_name in _FLUID_OR_BEDROCK or deep_name in _FLUID_OR_BEDROCK:
            continue
        if feet_name == "air" or head_name == "air" or "bedrock" in (feet_name, head_name):
            continue
        can_self_fill = all(b in _HAND_DROP_BLOCKS or (b in _PICK_DROP_BLOCKS and has_pick) for b in (feet_name, head_name))
        if filler is None and not can_self_fill:
            continue
        try:
            skills._equip_if_present(tuple(PICKAXE_TIERS))
            # Deliberately do NOT stop on "hurt": an arrow landing mid-dig is the exact threat we are escaping.
            for cell in (feet, head):
                bot.call("dig", {"pos": cell, "collect": True, "stop_on": ["death"]})
            bot.call("move_to", {
                "x": feet[0] + 0.5, "y": feet[1], "z": feet[2] + 0.5,
                "range": 0.8, "timeout": 2500, "stop_on": ["death"],
            })
            st_in = bot.status()
            in_pos = st_in.get("pos") or pos
            if (math.floor(float(in_pos[0])), math.floor(float(in_pos[1])), math.floor(float(in_pos[2]))) != tuple(feet):
                return {
                    "ok": False, "requires_replan": True, "mode": "cover_pocket",
                    "reason": "pocket_entry_not_confirmed", "pos_after": in_pos,
                }
            use_filler = filler or _pick_filler(_inventory_counts(bot))
            if use_filler is None:
                time.sleep(0.15)
                use_filler = _pick_filler(_inventory_counts(bot))
            if use_filler is None:
                return {
                    "ok": False, "requires_replan": True, "mode": "cover_pocket",
                    "reason": "no_filler_block", "pos_after": in_pos,
                }
            entry_cells = ([bx, by, bz], [bx, by + 1, bz])
            sealed = []
            for cell in entry_cells:
                try:
                    bot.call("place", {"item": use_filler, "pos": cell})
                    sealed.append(_blk(cell) == use_filler)
                except ApiError:
                    sealed.append(False)
            st_now = bot.status()
            return {
                "ok": all(sealed), "requires_replan": not all(sealed), "mode": "cover_pocket",
                "direction": [dx, dz], "pocket": [feet, head], "entry": list(entry_cells),
                "filler": use_filler, "sealed": sealed, "pos_after": st_now.get("pos"),
            }
        except ApiError:
            continue
    return {"ok": False, "requires_replan": True, "reason": "no_filler_block" if filler is None else "no_solid_wall"}

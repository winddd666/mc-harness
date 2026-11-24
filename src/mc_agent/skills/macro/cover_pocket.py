"""Wall-pocket cover digging helper for ranged/melee escape."""

from __future__ import annotations

import math
import time
from typing import Any

import httpx

from ...harness.guardian._base import _RecoveryBudgetExceeded
from ._base import (
    ApiError,
    PICKAXE_TIERS,
    _SkillDeadline,
    _best_pickaxe_in_inv,
    _clean_block,
    _inventory_counts,
)

_FLUID_OR_BEDROCK = {"water", "lava", "flowing_water", "flowing_lava", "bedrock"}
_SOLID_PREF = ("cobblestone", "cobbled_deepslate", "dirt", "andesite", "diorite", "granite", "netherrack")
_HAND_DROP_BLOCKS = {"grass_block", "dirt", "coarse_dirt", "rooted_dirt", "podzol", "mycelium", "mud"}
_PICK_DROP_BLOCKS = {"stone", "cobblestone", "deepslate", "cobbled_deepslate", "andesite", "diorite", "granite", "netherrack"}
_READ_TIMEOUTS = (_RecoveryBudgetExceeded, _SkillDeadline, httpx.TimeoutException)


def _pick_filler(inv: dict[str, int]) -> str | None:
    cand = next((name for name in _SOLID_PREF if inv.get(name, 0) >= 2), None)
    if cand is not None:
        return cand
    return next(
        (name for name, cnt in sorted(inv.items()) if cnt >= 2 and name.endswith(("_planks", "_log", "_stem"))),
        None,
    )


def _same_life(before: dict[str, Any], current: dict[str, Any]) -> bool:
    return current.get("alive") is not False and all(
        before.get(field) == current.get(field) for field in ("dimension", "last_death")
    )


def _footing_in_pocket(status: dict[str, Any], feet: list[int]) -> bool:
    pos = status.get("pos")
    return bool(
        pos and len(pos) >= 3 and status.get("ready") is not False and status.get("on_ground") is True
        and not any(status.get(field) for field in ("in_water", "in_lava", "submerged", "busy"))
        and [math.floor(pos[0]), math.floor(pos[1] + 0.05), math.floor(pos[2])] == feet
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
        except ApiError:
            continue
        try:
            bot.call("move_to", {
                "x": feet[0] + 0.5, "y": feet[1], "z": feet[2] + 0.5,
                "range": 0.8, "timeout": 2500, "stop_on": ["death"],
            })
            st_in = bot.status()
        except ApiError as err:
            return {
                "ok": False, "requires_replan": True, "mode": "cover_pocket",
                "reason": "pocket_entry_not_confirmed", "error": err.code,
            }
        if not _same_life(st, st_in):
            return {"ok": False, "requires_replan": True, "mode": "cover_pocket", "respawned": True}
        if not _footing_in_pocket(st_in, feet):
            return {
                "ok": False, "requires_replan": True, "mode": "cover_pocket",
                "reason": "pocket_entry_not_confirmed", "pos_after": st_in.get("pos"),
            }

        entry_cells = [[bx, by, bz], [bx, by + 1, bz]]
        sealed = [False, False]
        progress = {
            "ok": False, "requires_replan": True, "mode": "cover_pocket", "partial": True,
            "direction": [dx, dz], "pocket": [feet, head], "entry": entry_cells,
            "sealed": sealed, "pos_at_entry": list(st_in["pos"]), "pos_after": None, "footing_confirmed": False,
        }
        try:
            use_filler = filler or _pick_filler(_inventory_counts(bot))
            if use_filler is None:
                time.sleep(0.15)
                use_filler = _pick_filler(_inventory_counts(bot))
        except _READ_TIMEOUTS:
            return {**progress, "reason": "time_budget", "phase": "verify_filler"}
        except ApiError as err:
            return {**progress, "reason": "filler_unconfirmed", "error": err.code}
        if use_filler is None:
            return {**progress, "reason": "no_filler_block", "pos_after": progress["pos_at_entry"]}
        progress["filler"] = use_filler

        for index, cell in enumerate(entry_cells):
            try:
                placed = bot.call("place", {"item": use_filler, "pos": cell})
                if cause := placed.get("interrupted_by"):
                    return {**progress, "reason": "seal_interrupted", "interrupted_by": cause,
                            "respawned": cause in {"death", "dead"}}
            except ApiError as err:
                if err.code in {"death", "dead", "not_connected", "interrupted"}:
                    return {**progress, "reason": "seal_interrupted", "error": err.code,
                            "respawned": err.code in {"death", "dead"}}
                continue
            try:
                sealed[index] = _blk(cell) == use_filler
            except _READ_TIMEOUTS:
                return {**progress, "reason": "time_budget", "phase": "verify_seal"}
            except ApiError:
                continue

        try:
            st_now = bot.status()
        except _READ_TIMEOUTS:
            return {**progress, "reason": "time_budget", "phase": "verify_footing"}
        except ApiError as err:
            return {**progress, "reason": "pocket_status_unconfirmed", "error": err.code}
        if not _same_life(st, st_now):
            return {**progress, "reason": "life_or_dimension_changed", "respawned": True}
        progress["pos_after"] = st_now.get("pos")
        if not _footing_in_pocket(st_now, feet):
            return {**progress, "reason": "cover_not_entered"}
        if not all(sealed):
            return {**progress, "footing_confirmed": True, "reason": "seal_unconfirmed"}
        return {**progress, "ok": True, "requires_replan": False, "footing_confirmed": True, "partial": False}
    return {"ok": False, "requires_replan": True, "reason": "no_filler_block" if filler is None else "no_solid_wall"}

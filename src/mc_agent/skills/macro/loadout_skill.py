"""Batch village-barrel loadout skill, outbound Gate Check, and dual-threshold stop-loss."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

# High-value valuables that should be banked in the village barrel before T2/T3 expeditions
# unless explicitly needed for the current trip (`keep_items`).
HIGH_VALUE_STASH_ITEMS: frozenset[str] = frozenset(
    {
        "diamond",
        "emerald",
        "ancient_debris",
        "netherite_scrap",
        "netherite_ingot",
        "blaze_rod",
        "blaze_powder",
        "obsidian",
        "crying_obsidian",
        "ender_pearl",
        "ender_eye",
        "enchanted_book",
        "lapis_lazuli",
        "book",
        "gold_block",
        "diamond_block",
        "emerald_block",
        "iron_block",
        "amethyst_shard",
        "netherite_upgrade_smithing_template",
        "snout_armor_trim_smithing_template",
        "rib_armor_trim_smithing_template",
    }
)

# Rare expedition loot that triggers a "bank now" soft/hard return signal when carried in T2/T3.
RARE_LOOT_ITEMS: frozenset[str] = frozenset(
    {
        "ancient_debris",
        "netherite_scrap",
        "blaze_rod",
        "crying_obsidian",
        "netherite_upgrade_smithing_template",
        "snout_armor_trim_smithing_template",
        "rib_armor_trim_smithing_template",
    }
)

# Hard safety clamps on planner-supplied return thresholds so a wild plan never refuses to return.
RETURN_THRESHOLD_CLAMPS: dict[str, tuple[int, int]] = {
    "blaze_rod": (1, 6),
    "diamond": (1, 12),
    "ancient_debris": (1, 4),
    "obsidian": (4, 16),
    "lapis_lazuli": (1, 12),
    "crying_obsidian": (1, 8),
    "ender_pearl": (2, 16),
}

MAX_GATE_CHECK_BLOCKS: int = 2


def _norm_item(name: str) -> str:
    return str(name or "").removeprefix("minecraft:").strip().lower()


def _normalize_item_map(spec: Mapping[str, int] | Sequence[dict[str, Any]] | None) -> dict[str, int]:
    out: dict[str, int] = {}
    if not spec:
        return out
    if isinstance(spec, Mapping):
        for k, v in spec.items():
            nk = _norm_item(k)
            iv = int(v or 0)
            if nk and iv > 0:
                out[nk] = iv
        return out
    for entry in spec:
        if isinstance(entry, Mapping):
            nk = _norm_item(str(entry.get("item") or entry.get("name") or ""))
            iv = int(entry.get("count", 1) or 0)
            if nk and iv > 0:
                out[nk] = out.get(nk, 0) + iv
    return out


def compute_loadout_diff(
    bag_counts: Mapping[str, int],
    *,
    keep_items: Mapping[str, int] | None = None,
    withdraw_items: Mapping[str, int] | None = None,
    stash_valuables: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Compute atomic `(to_put, to_take)` batch lists from current bag counts."""
    bag = {_norm_item(k): int(v or 0) for k, v in bag_counts.items() if int(v or 0) > 0}
    keep = _normalize_item_map(keep_items)
    want = _normalize_item_map(withdraw_items)

    # Items requested to withdraw are implicitly kept.
    effective_keep = dict(keep)
    for k, v in want.items():
        effective_keep[k] = max(effective_keep.get(k, 0), v)

    to_put: list[dict[str, Any]] = []
    if stash_valuables:
        for item_name, have in sorted(bag.items()):
            if item_name not in HIGH_VALUE_STASH_ITEMS:
                continue
            allow = effective_keep.get(item_name, 0)
            excess = have - allow
            if excess > 0:
                to_put.append({"item": item_name, "count": excess})

    to_take: list[dict[str, Any]] = []
    for item_name, need in sorted(want.items()):
        have = bag.get(item_name, 0)
        missing = need - have
        if missing > 0:
            to_take.append({"item": item_name, "count": missing})

    return to_put, to_take


def evaluate_loadout_gate_check(
    bag_counts: Mapping[str, int],
    *,
    danger_tier: str,
    keep_items: Mapping[str, int] | None = None,
    prior_blocks: int = 0,
    barrel_full: bool = False,
) -> dict[str, Any]:
    """Objective outbound Gate Check for T2/T3 trips with max-block anti-deadlock cap."""
    tier = str(danger_tier or "T1").upper()
    if tier in {"T0", "T1"}:
        return {"passed": True, "blocked": False, "unbanked_valuables": {}, "reason": "low_risk_tier"}

    bag = {_norm_item(k): int(v or 0) for k, v in bag_counts.items() if int(v or 0) > 0}
    keep = _normalize_item_map(keep_items)
    unbanked: dict[str, int] = {}
    for item_name, have in sorted(bag.items()):
        if item_name not in HIGH_VALUE_STASH_ITEMS:
            continue
        excess = have - keep.get(item_name, 0)
        if excess > 0:
            unbanked[item_name] = excess

    if not unbanked:
        return {"passed": True, "blocked": False, "unbanked_valuables": {}, "reason": "ok"}

    if barrel_full or prior_blocks >= MAX_GATE_CHECK_BLOCKS:
        return {
            "passed": True,
            "blocked": False,
            "forced_pass": True,
            "unbanked_valuables": unbanked,
            "reason": "barrel_full_fallback" if barrel_full else "max_gate_blocks_reached",
        }

    return {
        "passed": False,
        "blocked": True,
        "unbanked_valuables": unbanked,
        "reason": "unbanked_high_value_items",
    }


def clamp_return_thresholds(raw_thresholds: Mapping[str, int] | None) -> dict[str, int]:
    """Clamp planner-specified return thresholds into safe deterministic bounds."""
    clamped: dict[str, int] = {}
    if not raw_thresholds:
        return clamped
    for k, v in raw_thresholds.items():
        nk = _norm_item(k)
        iv = int(v or 0)
        if nk in RETURN_THRESHOLD_CLAMPS:
            lo, hi = RETURN_THRESHOLD_CLAMPS[nk]
            clamped[nk] = max(lo, min(hi, iv))
        elif iv > 0:
            clamped[nk] = max(1, min(32, iv))
    return clamped


def evaluate_return_stop_loss(
    bag_counts: Mapping[str, int],
    *,
    danger_tier: str,
    health: float,
    food: float,
    food_items_in_bag: int,
    return_when: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Dual-threshold return evaluator: hard survival stop-loss + clamped loot banking signal."""
    tier = str(danger_tier or "T1").upper()
    bag = {_norm_item(k): int(v or 0) for k, v in bag_counts.items() if int(v or 0) > 0}
    carrying_rare = {k: v for k, v in bag.items() if k in RARE_LOOT_ITEMS and v > 0}

    # 1) Hard survival stop-loss (cannot be overridden by planner)
    if tier in {"T2", "T3"}:
        if food <= 6.0 and food_items_in_bag <= 0:
            return {"action": "hard_return", "reason": "out_of_food", "rare_loot": carrying_rare}
        if health <= 8.0 and carrying_rare:
            return {"action": "hard_return", "reason": "low_hp_with_rare_loot", "rare_loot": carrying_rare}

    # 2) Clamped planner loot-target threshold -> soft/strong bank-now recommendation
    clamped = clamp_return_thresholds(return_when)
    hit_targets = {k: bag.get(k, 0) for k, need in clamped.items() if bag.get(k, 0) >= need}
    if hit_targets:
        return {"action": "soft_return", "reason": "loot_threshold_reached", "hit_targets": hit_targets}

    if tier in {"T2", "T3"} and (carrying_rare or bag.get("diamond", 0) >= 6):
        return {"action": "soft_return", "reason": "high_value_haul", "rare_loot": carrying_rare}

    return {"action": "continue", "reason": "ok"}


def run_prepare_loadout(
    skills: Any,
    *,
    x: int | None = None,
    y: int | None = None,
    z: int | None = None,
    block: str = "barrel",
    keep_items: Mapping[str, int] | Sequence[dict[str, Any]] | None = None,
    withdraw_items: Mapping[str, int] | Sequence[dict[str, Any]] | None = None,
    stash_valuables: bool = True,
    danger_tier: str = "T2",
    dim: str = "overworld",
) -> dict[str, Any]:
    """Execute atomic village-barrel stash + withdraw and return objective Gate Check."""
    raw_inv = skills.bot.inventory()
    bag_counts: dict[str, int] = {}
    for slot in (raw_inv.get("items") or []) if isinstance(raw_inv, dict) else []:
        if isinstance(slot, dict):
            nm = _norm_item(str(slot.get("name") or ""))
            cnt = int(slot.get("count", 0) or 0)
            if nm and cnt > 0:
                bag_counts[nm] = bag_counts.get(nm, 0) + cnt

    to_put, to_take = compute_loadout_diff(
        bag_counts,
        keep_items=_normalize_item_map(keep_items),
        withdraw_items=_normalize_item_map(withdraw_items),
        stash_valuables=stash_valuables,
    )

    put_res: dict[str, Any] | None = None
    take_res: dict[str, Any] | None = None
    barrel_full = False

    if to_put:
        put_res = skills.container_batch(to_put, action="put", block=block, x=x, y=y, z=z, dim=dim)
        err_msg = str((put_res or {}).get("error") or (put_res or {}).get("reason") or "").lower()
        if not (put_res or {}).get("ok") and ("full" in err_msg or "space" in err_msg or "slot" in err_msg):
            barrel_full = True

    if to_take:
        take_res = skills.container_batch(to_take, action="take", block=block, x=x, y=y, z=z, dim=dim)

    # Re-read inventory for objective Gate Check
    after_inv = skills.bot.inventory()
    after_counts: dict[str, int] = {}
    for slot in (after_inv.get("items") or []) if isinstance(after_inv, dict) else []:
        if isinstance(slot, dict):
            nm = _norm_item(str(slot.get("name") or ""))
            cnt = int(slot.get("count", 0) or 0)
            if nm and cnt > 0:
                after_counts[nm] = after_counts.get(nm, 0) + cnt

    gate = evaluate_loadout_gate_check(
        after_counts,
        danger_tier=danger_tier,
        keep_items=_normalize_item_map(keep_items),
        barrel_full=barrel_full,
    )
    ok = bool(gate.get("passed")) and (take_res is None or bool(take_res.get("ok")))
    return {
        "ok": ok,
        "stashed": to_put,
        "withdrew": to_take,
        "put_result": put_res,
        "take_result": take_res,
        "barrel_full": barrel_full,
        "gate_check": gate,
    }

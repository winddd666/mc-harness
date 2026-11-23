"""Inventory and crafting guards for the bare first-iron lesson."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from typing import Any


SURFACE_PREP_Y = 52


def _read_observation(toolset: Any, endpoint: str) -> dict[str, Any] | None:
    timeout_s, imminent = toolset._clamp_tool_budget(2.0, max_s=2.0, min_s=0.0)
    if imminent:
        return None
    try:
        result = toolset.bot.call(endpoint, method="GET", timeout_s=timeout_s, allow_reauth=False)
    except Exception:
        return None
    return result if isinstance(result, dict) and result.get("ready") is not False else None


def _missing_planks_before_descent(toolset: Any, counts: dict[str, int], target_y: int | None) -> int:
    """A deep trip needs portable wood for the first pickaxe and its table."""
    from mc_agent.kb import normalize_dimension
    from mc_agent.skills.ensure import effective_item_count

    if target_y is not None and target_y >= SURFACE_PREP_Y:
        return 0
    table_planks = 0 if counts.get("crafting_table") else 4
    stick_planks = 0 if counts.get("stick", 0) >= 2 else 2
    plank_stock = effective_item_count("any_planks", counts) + 4 * effective_item_count("any_log", counts)
    missing = table_planks + stick_planks - plank_stock
    if missing <= 0:
        return 0
    status = _read_observation(toolset, "status")
    if (
        status is None or status.get("ready") is not True or status.get("alive") is False
        or not status.get("dimension") or normalize_dimension(status["dimension"]) != "overworld"
        or status.get("on_ground") is not True or status.get("in_water") or status.get("in_lava")
    ):
        return 0
    pos = status.get("pos")
    if not isinstance(pos, (list, tuple)) or len(pos) < 3:
        return 0
    height = pos[1]
    return missing if type(height) in (int, float) and math.isfinite(height) and height >= SURFACE_PREP_Y else 0


def _bare_iron_dfs_budget(toolset: Any, goal_count: int, target_y: int | None = None) -> int | str:
    """Measure the remaining first-pickaxe input before opening another iron slice."""
    from mc_agent.skills import total_owned_counts

    try:
        inv = toolset.bot.inventory()
        counts = total_owned_counts(inv) if isinstance(inv.get("items"), list) and inv.get("ready") is not False else None
    except Exception:
        counts = None
    if counts is None:
        code = "iron_bootstrap_inventory_unavailable"
        message = "暂未读到可靠背包，先用 mc_inventory 核对铁锭与粗铁，再按首把铁镐缺口安排采掘。"
    else:
        deficit = 3 - counts.get("iron_ingot", 0) - counts.get("raw_iron", 0) - 9 * counts.get("iron_block", 0)
        if counts.get("iron_pickaxe", 0):
            code = "iron_bootstrap_pickaxe_owned"
            message = "实包已有铁镐。核对手持与铁器进度。"
        elif deficit > 0:
            missing = _missing_planks_before_descent(toolset, counts, target_y)
            if not missing:
                return max(1, min(int(goal_count), deficit))
            code = "iron_bootstrap_missing_station_supplies"
            message = (
                f"首把铁镐的工作台和两根木棍还缺 {missing} 块可用木板。"
                "先在地表补木，带上工作台或保留台料和棍，再往下探。"
                "备好便携熔炉，或用可用镐采 8 圆石配工作台制炉。"
                "地表有露铁时可先就近采入。"
            )
        else:
            code = "iron_bootstrap_materials_ready"
            message = (
                "首把铁镐的铁料已齐。若站位不安全，沿已知通路撤回。"
                "在安全位置先收已起炉的铁锭，或拆铁块/熔炼缺的铁锭；实包够三锭就合成并验证铁镐。"
            )
    return json.dumps({
        "ok": False, "requires_replan": True, "gained": {}, "stop_reason": code,
        "error": {"code": code, "message": message},
    }, ensure_ascii=False)


def _guard_bare_iron_crafting(toolset: Any, craft: Callable[..., str]) -> Callable[..., str]:
    from mc_agent.kb import resolve_item_alias
    from mc_agent.kb.data_1_21_11 import BARE_IRON_STICK_RESERVE_HINT
    from mc_agent.skills import total_owned_counts
    from mc_agent.skills.mining._base import _pickaxe_inventory_summary

    def reserve_sticks(count: int) -> bool:
        try:
            inv = _read_observation(toolset, "inventory")
            if inv is None or not isinstance(inv.get("items"), list):
                return False
            counts = total_owned_counts(inv)
            iron = counts.get("iron_ingot", 0) + counts.get("raw_iron", 0) + 9 * counts.get("iron_block", 0)
            sticks_after = counts.get("stick", 0) - 2 * max(1, min(64, int(count)))
            iron_ready = iron >= 3 and not counts.get("iron_pickaxe")
            return iron_ready and sticks_after < 2 and _pickaxe_inventory_summary(inv)[1] >= 2
        except Exception:
            return False

    def guarded(item: str, count: int = 1, **kwargs: Any) -> str:
        if resolve_item_alias(item) == "stone_pickaxe" and reserve_sticks(count):
            return json.dumps({
                "ok": False, "requires_replan": True,
                "error": {"code": "first_iron_pickaxe_sticks_reserved", "message": BARE_IRON_STICK_RESERVE_HINT},
            }, ensure_ascii=False)
        return craft(item=item, count=count, **kwargs)

    return guarded

"""Recover a pickaxe stranded in the offhand by an earlier mining slice."""

from typing import Any

import httpx

from mc_agent.bot import BotSession
from mc_agent.errors import ApiError
from mc_agent.skills.macro._base import STAIR_FILLER_BLOCKS, _SkillBudgetSession, _SkillDeadline


def _item_name(row: object) -> str:
    if not isinstance(row, dict) or not isinstance(row.get("count"), int) or row["count"] <= 0:
        return ""
    return str(row.get("name") or "").removeprefix("minecraft:")


def _main_items(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in inventory.get("items") or [] if isinstance(row, dict) and row.get("slot") != 45]


def offhand_swap_item(inventory: dict[str, Any]) -> str | None:
    carried = {_item_name(row) for row in _main_items(inventory)}
    return next((name for name in ("shield", *STAIR_FILLER_BLOCKS) if name in carried), None)


def _same_item(row: object, original: dict[str, Any]) -> bool:
    if not isinstance(row, dict) or _item_name(row) != _item_name(original):
        return False
    return all(row.get(key) == original[key] for key in ("count", "durability_used", "durability", "damage") if key in original)


def restore_offhand_pickaxe(bot: BotSession, item: str, budget_s: float) -> dict[str, Any] | None:
    """Swap a carried shield or block into the offhand, then equip the freed pickaxe."""
    session = _SkillBudgetSession(bot, budget_s, single_attempt=True)
    slot = "off-hand"

    def inventory_in_life(origin: dict[str, Any]) -> dict[str, Any]:
        inventory = session.inventory()
        current = session.status()
        if current.get("alive") is False or any(origin.get(key) != current.get(key) for key in ("last_death", "dimension")):
            raise ApiError("life_changed", "存活状态或维度已变化。请重新盘点背包和手槽。")
        if current.get("alive") is not True or current.get("ready") is not True:
            raise ApiError("not_ready", "当前状态尚未就绪。请复查背包和手槽。")
        return inventory

    def equip(equip_item: str, target_slot: str) -> dict[str, Any]:
        result = session.call("equip", {"item": equip_item, "slot": target_slot}, timeout_s=3.0)
        if interrupted := result.get("interrupted_by"):
            code = "life_changed" if interrupted in {"death", "dead", "died"} else "equip_interrupted"
            raise ApiError(code, "装备中断。请复查背包和手槽。")
        return result

    try:
        origin = session.status()
        inventory = inventory_in_life(origin)
        original = inventory.get("offhand")
        carried = _main_items(inventory)
        swap_name = offhand_swap_item(inventory)
        if _item_name(original) != item or swap_name is None or any(_item_name(row) == item for row in carried):
            return None
        swap_candidates = [row for row in carried if _item_name(row) == swap_name]

        equip(swap_name, slot)
        inventory = inventory_in_life(origin)
        swapped = inventory.get("offhand")
        if not any(_same_item(swapped, row) for row in swap_candidates) or not any(
            _same_item(row, original) for row in _main_items(inventory)
        ):
            raise ApiError("equip_unconfirmed", "未读回副手换入物品及背包中的原镐。请先盘点背包。")

        slot = "hand"
        equipped = equip(item, slot)
        inventory = inventory_in_life(origin)
        held, offhand = inventory.get("held"), inventory.get("offhand")
        if not _same_item(held, original) or not _same_item(offhand, swapped):
            raise ApiError("equip_unconfirmed", "未同时读回主手原镐和副手换入物品。请先盘点背包。")
        return {"ok": True, "result": {**equipped, "held": held, "offhand": offhand}}
    except ApiError as err:
        code = "life_changed" if err.code in {"dead", "died"} else err.code
        message = err.message
    except (_SkillDeadline, httpx.HTTPError):
        session.stop_pending()
        code = "equip_unconfirmed"
        message = "换手未在预算内确认。请先盘点背包和手槽。"
    return {"ok": False, "requires_replan": True, "error": {"code": code, "message": message, "slot": slot}}

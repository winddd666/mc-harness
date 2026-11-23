"""Recover a pickaxe stranded in the offhand by an earlier mining slice."""

from typing import Any

import httpx

from mc_agent.bot import BotSession
from mc_agent.errors import ApiError
from mc_agent.skills.macro._base import _SkillBudgetSession, _SkillDeadline


def _item_name(row: object) -> str:
    if not isinstance(row, dict) or not isinstance(row.get("count"), int) or row["count"] <= 0:
        return ""
    return str(row.get("name") or "").removeprefix("minecraft:")


def _main_items(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in inventory.get("items") or [] if isinstance(row, dict) and row.get("slot") != 45]


def has_carried_shield(inventory: dict[str, Any]) -> bool:
    return any(_item_name(row) == "shield" for row in _main_items(inventory))


def _same_pickaxe(row: object, original: dict[str, Any], item: str) -> bool:
    if not isinstance(row, dict) or _item_name(row) != item:
        return False
    return all(row.get(key) == original[key] for key in ("count", "durability_used", "durability", "damage") if key in original)


def restore_offhand_pickaxe(bot: BotSession, item: str, budget_s: float) -> dict[str, Any] | None:
    """Put a carried shield back in the offhand, then equip the freed pickaxe."""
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
        if (
            _item_name(original) != item or not has_carried_shield(inventory)
            or any(_item_name(row) == item for row in _main_items(inventory))
        ):
            return None

        equip("shield", slot)
        inventory = inventory_in_life(origin)
        if _item_name(inventory.get("offhand")) != "shield" or not any(
            _same_pickaxe(row, original, item) for row in _main_items(inventory)
        ):
            raise ApiError("equip_unconfirmed", "未读回副手盾牌及背包中的原镐。请先盘点背包。")

        slot = "hand"
        equipped = equip(item, slot)
        inventory = inventory_in_life(origin)
        held, offhand = inventory.get("held"), inventory.get("offhand")
        if not _same_pickaxe(held, original, item) or _item_name(offhand) != "shield":
            raise ApiError("equip_unconfirmed", "未同时读回主手原镐和副手盾牌。请先盘点背包。")
        return {"ok": True, "result": {**equipped, "held": held, "offhand": offhand}}
    except ApiError as err:
        code = "life_changed" if err.code in {"dead", "died"} else err.code
        message = err.message
    except (_SkillDeadline, httpx.HTTPError):
        session.stop_pending()
        code = "equip_unconfirmed"
        message = "换手未在预算内确认。请先盘点背包和手槽。"
    return {"ok": False, "requires_replan": True, "error": {"code": code, "message": message, "slot": slot}}

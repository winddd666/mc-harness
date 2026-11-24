"""Return usable iron from a still-processing furnace without closing its batch."""

from __future__ import annotations

from typing import Any


def _partial_iron_handoff(result: dict[str, Any]) -> dict[str, Any]:
    furnace = result.get("last_furnace_observation") or {}
    if (
        result.get("enough_for_iron_pickaxe") is not True or not result.get("furnace_pos")
        or furnace.get("phase") != "after_take" or furnace.get("burning") is not True
        or furnace.get("input_item") != result.get("input") or furnace.get("input", 0) <= 0
    ):
        return result
    collected = sum(row["count"] for row in result["collected"] if row["name"] == "iron_ingot")
    remaining = result["requested_count"] - collected
    result.pop("error")
    result.update(
        ok=True, batch_complete=False, requires_replan=False, remaining_count=remaining,
        message=(
            f"已确认取出 {collected} 个铁锭，本批还有 {remaining} 个待取。"
            "木料和工作台齐备时，可先做首把铁镐、盾或剑。"
            "剩余原料仍在同一炉处理，之后复读原炉并取成品。"
        ),
    )
    return result

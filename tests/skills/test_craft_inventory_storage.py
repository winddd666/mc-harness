import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("case", [
    "no_box", "owned_box", "blocked_box", "life_before_put", "life_after_put", "recipe_reserve",
    "lost_put_reply", "unreleased_put",
])
def test_crafting_keeps_roomy_inventory_or_uses_a_confirmed_storage_site(case):
    origin = [354868.5, -48, 367979.5]
    site = [354869, -48, 367979]
    item, count = ("furnace", 32) if case == "recipe_reserve" else ("iron_pickaxe", 1)
    bag = {"cobblestone": 376, "iron_ingot": 3, "stick": 2, "crafting_table": 1}
    protected = [{"name": "iron_shovel", "count": 1}] * 11
    state = {"pos": origin, "dimension": "overworld", "on_ground": True, "alive": True, "ready": True}
    held = None
    box = 0
    ground_items = 0
    writes = []

    def handle(request):
        nonlocal box, held, ground_items
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": protected + [
                {"name": name, "count": min(64, remaining)}
                for name, amount in bag.items() for remaining in range(amount, 0, -64)
            ], "held": held}
        elif route == "status":
            result = state
        elif route == "find_blocks":
            # Loose items can be picked up again between preparation and the actual craft.
            bag["cobblestone"] += ground_items
            ground_items = 0
            result = {"blocks": [{"name": "crafting_table", "pos": [354868, -48, 367978], "dist": 1}]}
        elif route == "get_block":
            x, y, z = body["pos"]
            is_lane = case == "blocked_box" and z == site[2] and y in (site[1], site[1] + 1)
            result = {"name": "chest" if body["pos"] == site else "air" if is_lane else "stone"}
        elif route == "view":
            assert body["target"]["pos"] == site
            if case == "life_before_put":
                state["last_death"] = {"t": 1}
            result = {"sections": {"container": [{"name": "cobblestone", "count": box}] if box else []}}
        elif route == "act":
            assert body["target"]["pos"] == site
            expected = 120 if case == "recipe_reserve" else 184
            assert body["ops"] == [{"op": "put", "item": "cobblestone", "count": expected, "to": "container"}]
            writes.append("store")
            bag["cobblestone"] -= expected
            box += expected
            if case == "life_after_put":
                state["last_death"] = {"t": 1}
            if case in {"lost_put_reply", "unreleased_put"}:
                raise httpx.RemoteProtocolError("offline put reply lost", request=request)
            result = {"window": {"sections": {"container": [{"name": "cobblestone", "count": box}]}}}
        elif route == "stop":
            writes.append("stop")
            result = {"released": case != "unreleased_put"}
        elif route == "drop":
            writes.append("drop")
            ground_items += body["count"]
            bag["cobblestone"] -= body["count"]
            result = {}
        elif route == "craft":
            assert body == {"item": item, "count": count}
            writes.append("craft")
            if item == "furnace":
                assert bag["cobblestone"] >= 8 * count
                bag["cobblestone"] -= 8 * count
            else:
                bag["iron_ingot"] -= 3
                bag["stick"] -= 2
            bag[item] = count
            result = {"crafted": item, "gained": count}
        elif route == "equip":
            assert body == {"item": "iron_pickaxe", "slot": "hand"}
            held = {"name": item, "count": 1}
            result = {"held": held}
        elif route == "dig":
            bag["cobblestone"] += 4 + ground_items
            ground_items = 0
            result = {"dug": "stone", "gained": {"cobblestone": 4}}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        assert len(bot.inventory()["items"]) == 20
        if case != "no_box":
            tools.skills.remember_placed_storage("chest", site, "overworld")
        result = json.loads(tools.mc_skill_craft_gear(item, count=count))
        if case in {"life_before_put", "life_after_put"}:
            assert not result["ok"] and result["error"] == "storage_life_changed"
            assert writes == ([] if case == "life_before_put" else ["store"])
            assert "inventory_cleaned" not in result
            return
        if case == "unreleased_put":
            assert not result["ok"] and result["error"] == "storage_action_unconfirmed"
            assert writes == ["store", "stop"] and "inventory_cleaned" not in result
            return
        assert result["ok"] and result["gained"] == count
        bot.call("dig", {"pos": [354868, -48, 367981], "collect": True})
        after = bot.inventory()

    cobble = sum(row["count"] for row in after["items"] if row["name"] == "cobblestone")
    if case in {"no_box", "blocked_box"}:
        assert writes == ["craft"] and cobble == 380 and box == 0
        assert "inventory_cleaned" not in result
    else:
        assert writes == (["store", "stop", "craft"] if case == "lost_put_reply" else ["store", "craft"])
        assert result["inventory_cleaned"] == [{"item": "cobblestone", "count": box}]
        assert cobble + box + (8 * count if item == "furnace" else 0) == 380

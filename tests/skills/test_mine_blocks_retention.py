import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("case, initial_coal, empty_slots", [
    ("roomy", 21, 10),
    ("near_full", 21, 1),
    ("rebound", 21, 1),
    ("full_with_room_in_stack", 21, 0),
    ("full_with_short_stack", 63, 0),
    ("full", 0, 0),
    ("full_owned_storage", 0, 0),
])
def test_coal_dig_separates_gains_from_retention(case, initial_coal, empty_slots):
    origin = [22247.4, 65, -32770.5]
    ore = [22248, 66, -32771]
    chest = [22247, 65, -32770]
    position = origin.copy()
    bag = {"coal": initial_coal, "cobblestone": 514, "diorite": 61}
    other_slots = 36 - (12 if initial_coal else 11) - empty_slots
    ground = {}
    stored = {}
    calls = []

    def storage_view():
        return {"window": "generic_9x3", "sections": {
            "container": [{"name": item, "count": count} for item, count in stored.items()],
        }}

    def handle(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        calls.append(route)
        if route == "inventory":
            rows = [{"name": "iron_pickaxe", "count": 1}]
            for item, total in bag.items():
                rows.extend({"name": item, "count": min(64, total - offset)} for offset in range(0, total, 64))
            result = {"items": rows, "empty_slots": 36 - other_slots - len(rows)}
        elif route == "status":
            result = {"pos": position, "on_ground": True, "alive": True, "yaw": 1, "dimension": "overworld"}
        elif route == "find_blocks":
            assert body["types"] == ["coal_ore"]
            result = {"blocks": [{"pos": ore, "name": "coal_ore", "dist": 1.5}]}
        elif route == "get_block":
            cell = body.get("pos") or [body[axis] for axis in ("x", "y", "z")]
            result = {"name": "stone" if cell[1] < 65 or cell == [ore[0], 65, ore[2]] else "air"}
            if case == "full_owned_storage" and cell == chest:
                result = {"name": "chest"}
        elif route in {"act", "view"}:
            assert case == "full_owned_storage" and body["target"]["pos"] == chest
            for op in body.get("ops", []):
                item, count = op["item"], op["count"]
                assert op["op"] == "put"
                bag[item] -= count
                stored[item] = stored.get(item, 0) + count
            result = {"window": storage_view()} if route == "act" else storage_view()
        elif route in {"equip", "look"}:
            result = {}
        elif route == "drop":
            item, amount = body["item"], body["count"]
            bag[item] -= amount
            ground[item] = ground.get(item, 0) + amount
            result = {}
        elif route == "dig":
            assert body["pos"] == ore
            bag["coal"] += 1
            for item, amount in ground.items():
                bag[item] += amount
            result = {"gained": {"coal": 1, **ground}}
            ground.clear()
        elif route == "move_to":
            position[:] = [body["x"], body["y"], body["z"]]
            if case == "rebound":
                for item, amount in ground.items():
                    bag[item] += amount
                ground.clear()
            result = {"pos": position}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        if case == "full_owned_storage":
            tools.skills.remember_placed_storage("chest", chest, "overworld")
        count = 2 if case == "full_with_short_stack" else 1
        result = json.loads(tools.mc_skill_mine_blocks(["coal_ore"], count=count, radius=4))
        after = bot.inventory()

    if case in {"full", "full_with_short_stack"}:
        assert not result["ok"] and result["error"] == "inventory_full"
        assert not {"dig", "drop", "act", "move_to"}.intersection(calls) and after["empty_slots"] == 0
        return

    assert result["ok"] and result["dug_count"] == 1
    assert result["target_gained"] == result["gained"] == {"coal": 1}
    assert calls.count("dig") == 1 and "drop" not in calls[:calls.index("dig")]
    if case == "full_owned_storage":
        prep = result["inventory_preparation"]
        assert prep["method"] == "owned_storage" and prep["slots_freed"] == 7
        assert stored == {"diorite": 61, "cobblestone": 322}
        assert calls.index("act") < calls.index("dig") and "drop" not in calls
        assert bag == {"coal": 1, "cobblestone": 192, "diorite": 0}
        assert "inventory_cleaned" not in result
        return

    receipt = result["inventory_cleanup"]
    assert receipt["inventory_before"]["coal"] == 22
    assert receipt["inventory_before"]["cobblestone"] == 514
    if case == "roomy":
        assert receipt["error"] == "cleanup_space_available"
        assert "drop" not in calls and "move_to" not in calls
    else:
        assert receipt["method"] == "drop_fallback"
        assert calls.count("move_to") == 1 and math.dist(origin, position) >= 3
        assert result["pos_after"] == position
    if case in {"near_full", "full_with_room_in_stack"}:
        assert {row["item"]: row["count"] for row in result["inventory_cleaned"]} == {"diorite": 61, "cobblestone": 322}
        assert receipt["slots_freed"] == 7
        assert after["empty_slots"] == empty_slots + 7
        assert bag == {"coal": 22, "cobblestone": 192, "diorite": 0}
    else:
        assert "inventory_cleaned" not in result
        assert bag == {"coal": 22, "cobblestone": 514, "diorite": 61}
        if case == "rebound":
            assert receipt["error"] == "cleanup_rebounded" and receipt["slots_freed"] == 0

import json
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import ShaftEdge, _MiningDeadline
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("supplies", [
    "torch", "coal_and_sticks", "charcoal_and_planks", "last_iron_fuel", "fuel_before_ore",
    "sticks_before_ore", "fuel_after_iron_pick", "no_support", "hurt", "false_placement_ack",
    "already_lit", "deadline_after_confirmation",
])
def test_new_shaft_node_lights_a_supported_cell_without_occupying_its_head_space(monkeypatch, supplies):
    previous, anchor = (0, 16, 0), (1, 16, 0)
    torch_cell = (0, 17, 0)
    items = {
        "torch": {"torch": 1},
        "coal_and_sticks": {"coal": 2, "stick": 3},
        "charcoal_and_planks": {"charcoal": 2, "oak_planks": 6},
        "last_iron_fuel": {"coal": 1, "raw_iron": 3, "stick": 3},
        "fuel_before_ore": {"coal": 1, "stone_pickaxe": 2, "stick": 3},
        "sticks_before_ore": {"coal": 2, "crafting_table": 1, "stone_pickaxe": 2, "stick": 2},
        "fuel_after_iron_pick": {"coal": 1, "iron_pickaxe": 1, "stick": 1},
        "no_support": {"coal": 1, "stick": 3},
        "hurt": {"coal": 1, "stick": 3},
        "false_placement_ack": {"torch": 1},
        "already_lit": {"torch": 1},
        "deadline_after_confirmation": {"torch": 1},
    }[supplies]
    world = _MockMineWorld(
        start_pos=(1.5, 16.0, 0.5), dimension="overworld", surface_y=64,
        inventory_items=[{"name": name, "count": count, "slot": slot} for slot, (name, count) in enumerate(items.items(), 9)],
    )
    for x, y, z in (previous, anchor):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    if supplies == "already_lit":
        world.blocks[torch_cell] = "wall_torch"
    if supplies == "no_support":
        x, y, z = torch_cell
        for side in ((x - 1, y, z), (x + 1, y, z), (x, y, z - 1), (x, y, z + 1), (x, y + 1, z)):
            world.blocks[side] = "air"
    crafts, placements = [], []
    found_site = False

    def handler(request):
        nonlocal found_site
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "get_block" and json.loads(request.content).get("pos") == list(torch_cell):
            found_site = True
        if endpoint == "craft":
            args = json.loads(request.content)
            item = args["item"]
            assert args["count"] == 4 and item in {"stick", "torch"}
            crafts.append(item)
            if item == "stick":
                assert world._consume_item("oak_planks", 2)
            else:
                assert world._consume_item("stick", 1)
                assert world._consume_item("coal", 1) or world._consume_item("charcoal", 1)
            world._add_item(item, 4)
            return httpx.Response(200, json={"ok": True, "result": {"crafted": item, "gained": 4}})
        if endpoint == "place":
            args = json.loads(request.content)
            placed = tuple(args["pos"])
            placements.append(placed)
            if placed == (anchor[0], anchor[1] + 1, anchor[2]):
                return httpx.Response(200, json={"ok": False, "error": {"code": "blocked_by_self", "message": "inside bot"}})
            if supplies == "false_placement_ack":
                return httpx.Response(200, json={"ok": True, "result": {"placed": "torch", "pos": list(placed)}})
        response = world.handler(request)
        if endpoint == "status" and found_site and supplies == "hurt":
            payload = response.json()
            payload["result"]["health"] = 17.0
            return httpx.Response(200, json=payload)
        return response

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        parent = engine._create_node(kind="collar", anchor=previous, parent_id=None, edge_from_parent=None, branches=[])
        node = engine._create_node(kind="spine", anchor=anchor, parent_id=parent.node_id,
                                   edge_from_parent=ShaftEdge("spine_forward", "east", [previous, anchor]), branches=[])

        def light_node(**kwargs):
            engine.bot.status()
            lit = engine._maybe_place_torch_at_node(node)
            if lit:
                assert not engine._maybe_place_torch_at_node(node)
            if supplies == "deadline_after_confirmation":
                assert lit
                raise _MiningDeadline
            return {"ok": lit, "lit": lit, "tree": engine.snapshot()}

        with monkeypatch.context() as fixture:
            fixture.setattr(engine, "_run", light_node)
            started = time.time()
            report = engine.run(target="iron", max_duration_s=20)
            completed = time.time()
        assert "torch_confirmations" not in engine.run(action="status")["tree"]

    confirmations = report["tree"].get("torch_confirmations", [])
    if placements == [torch_cell] and node.torch_placed:
        assert len(confirmations) == 1
        confirmed = confirmations[0]
        assert confirmed["pos"] == list(torch_cell) and confirmed["block"] == world.block_at(torch_cell)
        assert started <= confirmed["confirmed_at_unix_s"] <= completed
    else:
        assert not confirmations
    if supplies in {"last_iron_fuel", "fuel_before_ore", "sticks_before_ore", "no_support", "hurt"}:
        assert not report["lit"] and not crafts and not placements
        assert world._count("coal") == items["coal"]
        assert world._count("stick") == items["stick"]
    elif supplies == "false_placement_ack":
        assert not report["lit"] and not node.torch_placed and not crafts and placements == [torch_cell]
    elif supplies == "already_lit":
        assert report["lit"] and node.torch_placed and not crafts and not placements
    elif supplies == "deadline_after_confirmation":
        assert report["stop_reason"] == "time_slice" and node.torch_placed and not crafts
        assert placements == [torch_cell]
    else:
        assert report["lit"] and node.torch_placed and placements == [torch_cell]
        assert world.block_at(torch_cell) == "torch"
        expected_crafts = {"torch": [], "coal_and_sticks": ["torch"], "charcoal_and_planks": ["stick", "torch"],
                           "fuel_after_iron_pick": ["torch"]}
        assert crafts == expected_crafts[supplies]
        if supplies in {"coal_and_sticks", "charcoal_and_planks"}:
            assert world._count("coal") + world._count("charcoal") == 1

import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("entry", ["after_iron_quota", "sync", "start", "collect"])
def test_roomy_furnace_handoff_keeps_mining_materials(entry):
    origin = [67030.5, 15, 28603.6]
    furnace = [67031, 15, 28603]
    position = origin.copy()
    bag = {"cobblestone": 262, "raw_iron": 7, "coal": 4}
    ground = 0
    ready = 7 if entry == "collect" else 0
    dropped = []
    moves = []

    def handler(request):
        nonlocal ground, ready
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            rows = [
                {"name": item, "count": min(64, count - i)}
                for item, count in bag.items() for i in range(0, count, 64)
            ]
            result = {"items": rows, "offhand": {"name": "cobblestone", "count": 64, "slot": 45}}
        elif route == "status":
            result = {"pos": position, "dimension": "overworld", "yaw": 1, "on_ground": True, "alive": True}
        elif route == "get_block":
            result = {"name": "stone" if body["pos"][1] < 15 else "air"}
        elif route == "look":
            result = {}
        elif route == "find_blocks":
            result = {"blocks": [{"pos": furnace, "dist": 5.0 if moves else 1.0}]}
        elif route == "drop":
            assert body["item"] == "cobblestone"
            amt = body["count"]
            bag["cobblestone"] -= amt
            ground += amt
            dropped.append(amt)
            result = {}
        elif route == "move_to":
            position[:] = [body["x"], body.get("y", position[1]), body["z"]]
            moves.append(position.copy())
            if position == furnace:
                bag["cobblestone"] += ground
                ground = 0
            result = {"pos": position}
        elif route == "view":
            assert body["target"]["pos"] == furnace
            result = {"sections": {
                "input": [], "fuel": [], "output": [{"name": "iron_ingot", "count": ready}] if ready else [],
            }, "info": {"burning": False}}
        elif route == "act":
            assert body["target"]["pos"] == furnace
            ops = body["ops"]
            if ops[0]["op"] == "put":
                assert ops[0]["item"] == "raw_iron"
                ready = ops[0]["count"]
                for op in ops:
                    bag[op["item"]] -= op["count"]
                result = {}
            else:
                assert ops == [{"op": "take", "from": "output", "count": 7}]
                bag["iron_ingot"] = ready
                result = {"done": [{"took": {"iron_ingot": ready}, "from": "output"}]}
                ready = 0
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        if entry == "after_iron_quota":
            tools.skills.mine_dfs = lambda **_: {"ok": True, "stop_reason": "quota_reached", "dug_count": 34, "target": "iron"}
            mined = json.loads(tools.mc_skill_mine_dfs(target="iron", goal_count=6))
            assert mined["inventory_cleanup"]["error"] == "cleanup_space_available"
            assert "inventory_cleaned" not in mined
        if entry in {"after_iron_quota", "sync"}:
            smelted = json.loads(tools.mc_skill_smelt("raw_iron", count=7))
            assert smelted["collected"] == [{"name": "iron_ingot", "count": 7}]
        elif entry == "start":
            smelted = tools.skills.smelt_start("raw_iron", count=7)
            assert ready == 7
        else:
            smelted = tools.skills.smelt_collect([furnace], wait_remaining_s=0)
        assert smelted["ok"]
        actual = bot.inventory()

    assert not dropped and not smelted.get("auto_dropped")
    assert moves == ([[67031.5, 15, 28603.5]] if entry == "collect" else [])
    assert sum(row["count"] for row in actual["items"] if row["name"] == "cobblestone") == 262
    assert actual["offhand"]["count"] == 64
    if entry != "start":
        assert bag["iron_ingot"] == 7

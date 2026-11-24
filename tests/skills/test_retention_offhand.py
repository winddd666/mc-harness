import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("deep_excess,return_route_active", [(62, False), (0, False), (62, True)])
def test_mining_retention_trims_offhand_excess_from_main_bag(deep_excess, return_route_active):
    position = [0.5, 30.0, 0.5]
    cobble = [41, 64, 64]
    deepslate = [64, 64, 64]
    if deep_excess:
        deepslate.append(deep_excess)
    offhand = {"name": "cobblestone", "count": 63, "slot": 45}
    drops = []
    moves = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            rows = [
                {"name": item, "count": count}
                for item, stacks in (("cobblestone", cobble), ("cobbled_deepslate", deepslate))
                for count in stacks if count > 0
            ]
            result = {"items": rows, "offhand": offhand}
        elif route == "status":
            result = {"pos": position, "dimension": "overworld", "yaw": 1.0, "on_ground": True}
        elif route == "get_block":
            result = {"name": "stone" if body["pos"][1] < 30 else "air"}
        elif route == "look":
            result = {}
        elif route == "drop":
            item, count = body["item"], body["count"]
            drops.append((item, count))
            stacks = cobble if item == "cobblestone" else deepslate
            slot = min(range(len(stacks)), key=stacks.__getitem__)
            assert 0 < count <= stacks[slot]
            stacks[slot] -= count
            result = {}
        elif route == "move_to":
            position[:] = [body["x"], body["y"], body["z"]]
            moves.append(body)
            result = {"pos": position}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        tools.skills.mine_dfs = lambda **kwargs: {"ok": True, "dug_count": 1}
        action = "return_collar" if return_route_active else "explore"
        result = json.loads(tools.mc_skill_mine_dfs(target="stone", goal_count=1, action=action))
        live = bot.inventory()

    assert live["offhand"] == {"name": "cobblestone", "count": 63, "slot": 45}
    if return_route_active:
        assert result["inventory_cleanup"]["error"] == "cleanup_return_route_active"
        assert "inventory_cleaned" not in result
        assert not drops and not moves
        return

    expected = [("cobblestone", 40)]
    if deep_excess:
        expected.append(("cobbled_deepslate", deep_excess))
    assert drops == expected
    assert result["inventory_cleaned"] == [{"item": item, "count": count} for item, count in drops]
    assert sum(cobble) + live["offhand"]["count"] == sum(deepslate) == 192
    assert len(moves) == 1

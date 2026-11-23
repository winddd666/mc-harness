import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import ShaftEdge
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("condition", ["dry", "water", "unsupported", "low_ceiling", "hurt_after_side_step"])
def test_return_collar_rejoins_an_adjacent_shaft_tip_two_blocks_higher(monkeypatch, condition):
    start, side, step = (1, 48, 0), (1, 48, 1), (0, 49, 1)
    tip, collar = (0, 50, 0), (0, 51, -1)
    world = _MockMineWorld(start_pos=(1.5, 48.0, 0.5), surface_y=64)
    for x, y, z in (start, side, step, tip, collar):
        for dy in range(3):
            world.blocks[(x, y + dy, z)] = "air"
    if condition == "water":
        world.blocks[step] = "water"
    elif condition == "unsupported":
        world.blocks[(step[0], step[1] - 1, step[2])] = "air"
    elif condition == "low_ceiling":
        world.blocks[(side[0], side[1] + 2, side[2])] = "stone"
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    moved = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "move_to":
            body = json.loads(request.content)
            goal = tuple(math.floor(body[axis]) for axis in "xyz")
            if goal[1] > math.floor(world.pos[1]) + 1:
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
            moved.append(goal)
        if endpoint == "control":
            return httpx.Response(200, json={"ok": True, "result": {"pos": world.pos}})
        response = world.handler(request)
        if endpoint == "status" and moved == [side] and condition == "hurt_after_side_step":
            body = response.json()
            body["result"]["health"] = 19.0
            return httpx.Response(200, json=body)
        return response

    with BotSession("tok", bot_username="TwoStepShaftReturn", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        root = engine._create_node(kind="collar", anchor=collar, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = root.node_id
        engine._create_node(
            kind="switchback", anchor=tip, parent_id=root.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", [collar, tip]), branches=[],
        )
        result = engine.run(action="return_collar", max_duration_s=20)

    assert not world.dig_log and not world.place_log
    if condition == "dry":
        assert result["stop_reason"] == "returned_to_collar"
        assert moved == [side, step, tip, collar]
        assert world.pos == [0.5, 51.0, -0.5]
    elif condition == "hurt_after_side_step":
        assert result["stop_reason"] == "hurt"
        assert moved == [side]
    else:
        assert result["stop_reason"] == "cannot_reach_nearest_node"
        assert not moved

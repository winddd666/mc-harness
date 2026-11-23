import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec, ShaftEdge
from tests.mining._common import _MiningClock, _MockMineWorld


@pytest.mark.parametrize("landing", ["dry", "no_support", "wet_after_move"])
def test_shallower_layer_can_resume_from_a_confirmed_side_ledge(monkeypatch, landing):
    collar, start, side = (0, 41, -1), (0, 40, 0), (1, 40, 0)
    world = _MockMineWorld(
        start_pos=(0.5, 40.0, 0.5), surface_y=64,
        inventory_items=[{"name": "stone_pickaxe", "count": 1, "slot": 9, "durability": [101, 131]}],
    )
    for x, y, z in (collar, start, side):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[(0, 39, 1)] = world.blocks[(-1, 39, 0)] = "bedrock"
    world.blocks[(1, 38, 0)] = world.blocks[(1, 37, 0)] = "air"
    if landing == "no_support":
        world.blocks[(1, 39, 0)] = "air"

    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", clock.sleep)

    def handler(request):
        clock.now += 0.025
        response = world.handler(request)
        if request.url.path.endswith("/status") and world.visited_blocks and landing == "wet_after_move":
            body = response.json()
            body["result"]["in_water"] = True
            return httpx.Response(200, json=body)
        return response

    with BotSession("tok", bot_username="SwitchLayerAtLedge", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        root = engine._create_node(kind="collar", anchor=collar, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = root.node_id
        old_edge = ShaftEdge("stair_down", "south", [collar, start])
        junction = engine._create_node(
            kind="switchback", anchor=start, parent_id=root.node_id, edge_from_parent=old_edge,
            branches=[BranchSpec("stair_down", "south", 94, branch_target_y=-54)],
        )
        engine.target_y = -54
        result = engine.run(target="iron", target_y=16, goal_count=3, max_duration_s=12, strategy="fishbone")

    assert engine.collar_node_id == root.node_id
    assert junction.edge_from_parent == old_edge
    if landing == "dry":
        assert engine.target_y == 16
        assert world.visited_blocks[0] == side
        side_node = next(node for node in engine.nodes.values() if node.anchor == side)
        assert side_node.parent_id == junction.node_id
        assert side_node.edge_from_parent.waypoints == [start, side]
        assert result["pos_before"] == [0.5, 40.0, 0.5]
        assert world.dig_log and min(point[1] for point, _, _ in world.dig_log) >= 16
    else:
        assert engine.target_y == -54 and not world.dig_log
        assert result["stop_reason"] == "layer_switch_upward_refused"
        assert result["pos_after"] == ([1.5, 40.0, 0.5] if landing == "wet_after_move" else [0.5, 40.0, 0.5])
        assert world.visited_blocks == ([side] if landing == "wet_after_move" else [])

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec, ShaftEdge
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("ore_position, retry_after_missing_pick", [
    ((8, -27, 0), False),
    ((8, -27, 0), True),
    ((0, -16, 9), False),
])
def test_deeper_diamond_request_revalidates_pending_iron_ascent(monkeypatch, ore_position, retry_after_missing_pick):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    iron_pick = {"name": "iron_pickaxe", "count": 1, "slot": 11, "durability": [250, 250]}
    world = _MockMineWorld(start_pos=(0.5, -19.0, 0.5), dimension="overworld")
    if not retry_after_missing_pick:
        world.items.append(iron_pick)
    descent = [(0, -22 - step, -19 + step) for step in range(9)]
    ascent = [(0, -30 + step, -11 + step) for step in range(12)]
    for x, y, z in descent + ascent:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    x, y, z = ore_position
    world.blocks[ore_position] = "deepslate_diamond_ore"
    world.blocks[(x, y + 1, z)] = "air"

    with BotSession("tok", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.target_y = -30
        collar = engine._create_node(kind="collar", anchor=descent[0], parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        parent = engine._create_node(
            kind="spine", anchor=descent[-1], parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", descent), branches=[],
        )
        old_ascent = BranchSpec("stair_up", "south", 3, branch_target_y=-16)
        start = engine._create_node(
            kind="switchback", anchor=ascent[-1], parent_id=parent.node_id,
            edge_from_parent=ShaftEdge("stair_up", "south", ascent), branches=[old_ascent],
        )
        args = dict(target="diamond", target_y=-54, goal_count=1, strategy="radar", max_duration_s=20)
        if retry_after_missing_pick:
            first = engine.run(**args)
            assert first["stop_reason"] == "insufficient_pickaxe_tier"
            assert not world.dig_log and old_ascent.status == "pending"
            world.items.append(iron_pick)
        result = engine.run(**args)

    assert engine.collar_node_id == collar.node_id
    assert engine.nodes[start.node_id].edge_from_parent.waypoints == ascent
    assert result["stop_reason"] == "quota_reached"
    assert result["target_gained"] == world._count("diamond") == 1
    if ore_position[1] < start.anchor[1]:
        assert old_ascent.status == "pruned"
        assert min(y for _, y, _ in world.visited_blocks) <= -25
        assert all(y <= -19 for _, y, _ in world.visited_blocks)
    else:
        assert old_ascent.status == "completed"
        assert any(y > -19 for _, y, _ in world.visited_blocks)

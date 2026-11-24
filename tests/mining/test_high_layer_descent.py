import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec, ShaftEdge
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("dry_descent", [True, False])
def test_high_spine_prefers_a_dry_descent_and_bounds_level_digging(monkeypatch, dry_descent):
    """W39 HY7 spent two slices digging sideways at Y109 while targeting Y16."""
    origin = (0, 109, 0)
    world = _MockMineWorld(start_pos=(0.5, 109.0, 0.5), surface_y=140, dimension="overworld")
    world.blocks[origin] = world.blocks[(0, 110, 0)] = "air"
    for x in range(-22, 23):
        for z in range(-10, 11):
            world.blocks[x, 108, z] = "bedrock"
    if dry_descent:
        for z in range(-16, 0):
            world.blocks[0, 108, z] = "stone"
        world.blocks[0, 107, -2] = "iron_ore"
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(
            kind="collar", anchor=(-4, 109, 0), parent_id=None, edge_from_parent=None, branches=[],
        )
        engine.collar_node_id = collar.node_id
        engine.collar_ceiling_y = 109
        engine._create_node(
            kind="spine", anchor=origin, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("spine_forward", "east", [collar.anchor, origin]),
            branches=[BranchSpec("stair_down", "east", 16, status="pruned", branch_target_y=16),
                      BranchSpec("spine_forward", "east", 8)],
        )
        monkeypatch.setattr(engine, "_best_radar_target_for_anchor", lambda anchor, **_: (anchor[0] + 15, anchor[1], anchor[2]))
        result = engine.run(target="iron", target_y=16, goal_count=1, strategy="radar", max_duration_s=8)

    if dry_descent:
        assert result["stop_reason"] == "quota_reached"
        assert any(y < 109 for _, y, _ in world.visited_blocks)
        assert world._count("raw_iron") == 1
    else:
        assert result["stop_reason"] == "needs_descent"
        assert result["pos_after"][1] == 109
        assert len(world.dig_log) <= 16

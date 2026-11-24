import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec, ShaftEdge
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("exit_floor", ["dry", "water", "return_route"])
def test_exhausted_radar_spine_probes_a_dry_descent_before_stopping(monkeypatch, exit_floor):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    start, target = (0, 23, 0), (0, 16, 7)
    world = _MockMineWorld(start_pos=(0.5, 23.0, 0.5), surface_y=64)
    waypoints = [(0, 50 - step, step - 27) for step in range(28)]
    for x, y, z in [*waypoints, (-1, 23, 0), (1, 23, 0)]:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[target] = "iron_ore"
    if exit_floor == "water":
        world.blocks[(0, 22, 1)] = "water"
    elif exit_floor == "return_route":
        world.blocks[(0, 23, 1)] = world.blocks[(0, 24, 1)] = "air"

    with BotSession("tok", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(
            kind="collar", anchor=waypoints[0], parent_id=None, edge_from_parent=None,
            branches=[BranchSpec("stair_down", "west", 34)],
        )
        engine.collar_node_id = collar.node_id
        tip = engine._create_node(
            kind="spine", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", waypoints),
            branches=[
                BranchSpec("spine_forward", "east", 4, status="completed"),
                BranchSpec("branch_leaf", "west", 8, status="completed"),
                BranchSpec("branch_leaf", "south", 8, status="pruned", prune_reason="unsafe_floor_or_cave"),
            ],
        )
        engine._record_corridor((-1, 23, 0))
        engine._record_corridor((1, 23, 0))
        if exit_floor == "return_route":
            engine._record_corridor((0, 23, 1))
        result = engine.run(target="iron", target_y=16, goal_count=1, strategy="radar", max_duration_s=20)

    assert engine.collar_node_id == collar.node_id
    assert engine.nodes[tip.node_id].edge_from_parent.waypoints == waypoints
    assert all(y <= 23 for _, y, _ in world.visited_blocks)
    if exit_floor == "dry":
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("raw_iron") == 1
        assert result["pos_after"][1] <= 16
        assert any(branch.kind == "stair_down" and branch.direction == "south" for branch in tip.branches)
    else:
        assert result["stop_reason"] == "shaft_rejoin_blocked"
        assert not world.dig_log and not world.visited_blocks


@pytest.mark.parametrize("lead", ["dry", "blocked", "absent"])
def test_exhausted_final_stair_can_follow_a_same_level_radar_lead(monkeypatch, lead):
    """W45 HY4 stopped at Y19 with both descents rejected and iron eight blocks north."""
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    origin, ore = (0, 19, 0), (0, 19, -8)
    world = _MockMineWorld(start_pos=(0.5, 19.0, 0.5), surface_y=64)
    return_route = [(step - 17, 36 - step, 0) for step in range(18)]
    for x, y, z in return_route:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    for z in (-1, 1):
        world.blocks[0, 18, z] = "bedrock"
    if lead != "absent":
        world.blocks[ore] = "iron_ore"
        world.blocks[0, 19, -9] = "air"
    if lead == "blocked":
        world.blocks[0, 19, -1] = world.blocks[0, 20, -1] = "bedrock"

    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(
            kind="collar", anchor=return_route[0], parent_id=None, edge_from_parent=None,
            branches=[BranchSpec("stair_down", "west", 20, branch_target_y=16)],
        )
        engine.collar_node_id = collar.node_id
        tip = engine._create_node(
            kind="switchback", anchor=origin, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "east", return_route),
            branches=[
                BranchSpec(
                    "stair_down", direction, 3, status="pruned", prune_reason="cave_or_drop_ahead",
                    offset_tried=True, branch_target_y=16,
                )
                for direction in ("north", "south")
            ],
        )
        result = engine.run(target="iron", target_y=16, goal_count=1, strategy="radar", max_duration_s=20)

    assert engine.collar_node_id == collar.node_id and tip.edge_from_parent.waypoints == return_route
    assert all(y == 19 for _, y, _ in world.visited_blocks)
    if lead == "dry":
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("raw_iron") == 1
        assert any(point == ore for point, _, _ in world.dig_log)
    else:
        assert result["stop_reason"] == "shaft_rejoin_blocked"
        assert not world.dig_log and not world.visited_blocks

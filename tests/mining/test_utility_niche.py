from __future__ import annotations

import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec, MiningDFSEngine, ShaftEdge, WorldLedger
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("case", [
    "dry", "lit_lane", "lava", "open_cave", "hurt", "short_budget", "high_shaft", "high_open_cave",
])
def test_iron_slice_reserves_enclosed_niche_without_changing_return_lane(tmp_path, case):
    """W43 GLM HY5 finished the iron quota in the middle of a dry, same-level edge."""
    y = 61 if case.startswith("high_") else 14
    stand = (0, y, 0)
    corridor = [(-1, y, 0), stand, (1, y, 0)]
    world = _MockMineWorld(start_pos=(0.4, y, 0.5), surface_y=64, dimension="overworld")
    for x, y, z in corridor:
        world.blocks[x, y, z] = world.blocks[x, y + 1, z] = "air"
    torch = (-1, y + 1, 0)
    if case == "lit_lane":
        world.blocks[torch] = "wall_torch"
    first_ore = (2, y, 0)
    world.blocks[first_ore] = "iron_ore"
    for side in (-1, 1):
        if case == "lava":
            world.blocks[0, y - 1, side] = "lava"
        if case in {"open_cave", "high_open_cave"}:
            world.blocks[0, y, 2 * side] = "air"
    interrupted = False
    niche_origin = None

    def handler(request):
        nonlocal interrupted, niche_origin
        assert not interrupted, "niche preparation must stop on damage"
        if request.url.path.endswith("/dig") and world.block_at(tuple(json.loads(request.content)["pos"])) == "stone":
            niche_origin = list(world.pos)
            if case == "hurt":
                interrupted = True
                return httpx.Response(200, json={"ok": True, "result": {"interrupted_by": "hurt"}})
        return world.handler(request)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        engine = MiningDFSEngine(skills, ledger_path=tmp_path / "ledger.json")
        skills._mining_dfs = engine
        assert engine.run(action="status")["ok"]
        for cell in corridor:
            engine._record_corridor(cell)
        engine._init_collar(stand, target_y=y, geofence=None, viable_dirs=["east"])

        result = skills.mine_dfs(
            target="iron", target_y=y, goal_count=1, max_duration_s=5 if case == "short_budget" else 32,
        )
        assert result["target_gained"] == world._count("raw_iron") == 1
        if case == "hurt":
            assert interrupted and result["stop_reason"] == "hurt" and result["requires_replan"]
            assert result["pos_after"] is None and result["last_confirmed_pos"] == world.pos
        else:
            assert result["stop_reason"] == "quota_reached"
        if niche_origin is not None:
            assert world.pos == niche_origin
        assert all(world.block_at(cell) == "air" for cell in corridor)

        if case not in {"dry", "lit_lane", "high_shaft"}:
            assert [cell for cell, _, _ in world.dig_log] == [first_ore]
            assert not engine.ledger.utility_niches
            assert "utility_niche" not in result
        else:
            placement = tuple(result["utility_niche"]["placement"])
            assert result["utility_niche"]["stand"] == list(stand)
            assert placement[0:2] == stand[0:2] and abs(placement[2]) == 1
            assert [cell for cell, _, _ in world.dig_log] == [first_ore, (0, y + 1, placement[2]), placement]
            if case == "lit_lane":
                assert world.block_at(torch) == "wall_torch"
            else:
                assert skills._corridor_side_recess(world.pos) == (list(placement), True)
            assert skills._local_workbench_site(bot.status(), furnace=True) == (list(placement), "air")
            assert engine.ledger.utility_niches == [(stand, placement)]
            assert WorldLedger(engine.ledger.path).utility_niches == [(stand, placement)]
            assert placement not in engine.known_corridor_positions
            world.blocks[2, y + 1, 0] = "iron_ore"
            assert skills.mine_dfs(target="iron", target_y=y, goal_count=1)["target_gained"] == 1
            assert sum(name == "stone" for _, name, _ in world.dig_log) == 2


@pytest.mark.parametrize("case", ["dry", "open_cave", "wet_return_step", "recorded_support"])
def test_iron_slice_prepares_niche_at_recorded_stair_landing(tmp_path, case):
    stand = (0, 34, 0)
    origin = [0.5, 34.0, 0.5]
    stair = [(-2, 36, 0), (-1, 35, 0), stand]
    world = _MockMineWorld(start_pos=tuple(origin), surface_y=64, dimension="overworld")
    clearance = {(x, y + dy, z) for x, y, z in stair for dy in range(3)}
    for cell in clearance:
        world.blocks[cell] = "air"
    if case == "open_cave":
        world.blocks[0, 34, -2] = world.blocks[0, 34, 2] = "air"
    if case == "wet_return_step":
        world.blocks[stair[1]] = "water"
    ore = (1, 35, 0)
    world.blocks[ore] = "iron_ore"
    return_lane = {cell: world.block_at(cell) for cell in clearance}
    return_lane.update({(x, y - 1, z): "stone" for x, y, z in stair})
    overhead = [(0, 36, -1), (0, 36, 1)] if case == "recorded_support" else []
    for x, y, z in overhead:
        return_lane[x, y - 1, z] = "stone"

    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        skills = MacroSkills(bot)
        engine = MiningDFSEngine(skills, ledger_path=tmp_path / "ledger.json")
        skills._mining_dfs = engine
        assert engine.run(action="status")["ok"]
        for cell in overhead:
            engine._record_corridor(cell)
        collar = engine._init_collar(stair[0], target_y=16, geofence=None, viable_dirs=["east"])
        landing = engine._create_node(
            kind="switchback", anchor=stand, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "east", stair[::2]),
            branches=[BranchSpec("stair_down", "east", 18, branch_target_y=16)],
        )

        result = skills.mine_dfs(target="iron", target_y=16, goal_count=1, max_duration_s=32)
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("raw_iron") == 1
        assert world.pos == origin and engine.active_node_id == landing.node_id
        assert all(world.block_at(cell) == block for cell, block in return_lane.items())
        if case == "dry":
            placement = tuple(result["utility_niche"]["placement"])
            px, py, pz = placement
            assert result["utility_niche"]["stand"] == list(stand)
            assert (px, py) == stand[:2] and abs(pz) == 1
            assert [cell for cell, _, _ in world.dig_log] == [ore, (px, py + 1, pz), placement]
            assert WorldLedger(engine.ledger.path).utility_niches == [(stand, placement)]
            assert skills._local_workbench_site(bot.status(), furnace=True) == (list(placement), "air")
        else:
            assert "utility_niche" not in result
            assert not engine.ledger.utility_niches
            assert [cell for cell, _, _ in world.dig_log] == [ore]


@pytest.mark.parametrize("return_floor", ["dry", "flooded", "missing_support"])
def test_iron_slice_prepares_a_niche_midway_along_a_recorded_stair(monkeypatch, tmp_path, return_floor):
    route = [(x, 36 - x, 0) for x in range(5)]
    stand = route[1]
    origin = [1.5, 35.0, 0.5]
    world = _MockMineWorld(start_pos=tuple(origin), surface_y=64, dimension="overworld")
    for x, y, z in route:
        for height in range(3):
            world.blocks[x, y + height, z] = "air"
    if return_floor == "flooded":
        world.blocks[route[0]] = "water"
    if return_floor == "missing_support":
        world.blocks[0, 35, 0] = "air"
    original_lane = {
        (x, y + height, z): world.block_at((x, y + height, z))
        for x, y, z in route for height in (-1, 0, 1, 2)
    }

    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        skills = MacroSkills(bot)
        engine = MiningDFSEngine(skills, ledger_path=tmp_path / "ledger.json")
        skills._mining_dfs = engine
        assert engine.run(action="status")["ok"]
        collar = engine._init_collar(route[0], target_y=16, geofence=None, viable_dirs=["east"])
        tip = engine._create_node(
            kind="switchback", anchor=route[-1], parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "east", route[::2]), branches=[],
        )
        engine._record_corridor(stand)

        def productive_iron_slice(**kwargs):
            engine.bot.status()
            return {"ok": True, "target": "iron", "target_gained": 1, "stop_reason": "quota_reached"}

        monkeypatch.setattr(engine, "_run", productive_iron_slice)
        result = engine.run(target="iron", goal_count=1, max_duration_s=32)
        assert world.pos == origin and engine.active_node_id == tip.node_id
        if return_floor == "dry":
            niche = result["utility_niche"]
            placement = tuple(niche["placement"])
            px, py, pz = placement
            assert niche["stand"] == list(stand) and placement[:2] == stand[:2] and abs(pz) == 1
            assert [cell for cell, _, _ in world.dig_log] == [(px, py + 1, pz), placement]
            assert WorldLedger(engine.ledger.path).utility_niches == [(stand, placement)]
            assert skills._local_workbench_site(bot.status(), furnace=True) == (list(placement), "air")
        else:
            assert "utility_niche" not in result and not world.dig_log
            assert not engine.ledger.utility_niches

    assert all(world.block_at(cell) == block for cell, block in original_lane.items())

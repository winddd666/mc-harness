import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec, ShaftEdge
from tests.mining._common import _MiningClock, _MockMineWorld


@pytest.mark.parametrize("approach", ["fresh_level_anchor", "recorded_level_route", "fresh_lower_anchor"])
def test_first_dig_timeout_distinguishes_relocation_from_confirmed_advance(monkeypatch, approach):
    start = (0, 64, 0)
    face = (4, 63 if approach == "fresh_lower_anchor" else 64, 0)
    world = _MockMineWorld(
        start_pos=(0.5, 64.0, 0.5), surface_y=80, dimension="the_nether",
        inventory_items=[{"name": "diamond_pickaxe", "count": 1, "slot": 9}],
    )
    for x in range(5):
        y = face[1] if x == face[0] else start[1]
        world.blocks[(x, y, 0)] = world.blocks[(x, y + 1, 0)] = "air"
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", clock.sleep)
    attempted = []

    def handler(request):
        if request.url.path.endswith("/dig"):
            attempted.append(tuple(json.loads(request.content)["pos"]))
            clock.sleep(request.extensions["timeout"]["read"])
            raise httpx.ReadTimeout("the first dig did not return", request=request)
        return world.handler(request)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        engine.target_y = 15
        if approach == "recorded_level_route":
            collar = engine._create_node(kind="collar", anchor=start, parent_id=None, edge_from_parent=None, branches=[])
            engine.collar_node_id = collar.node_id
            engine._create_node(
                kind="spine", anchor=face, parent_id=collar.node_id,
                edge_from_parent=ShaftEdge("spine_forward", "east", [(x, 64, 0) for x in range(5)]),
                branches=[BranchSpec("stair_down", "east", 49)],
            )
        else:
            def relocated_collar(*args, **kwargs):
                assert engine._move_exact(face)
                return face, ["east"], None

            monkeypatch.setattr(engine, "_ensure_solid_collar_anchor", relocated_collar)
        result = engine.run(target="ancient_debris", target_y=15, goal_count=1, max_duration_s=20, strategy="fishbone")

    assert len(attempted) == 1
    assert result["timeout_path"] == "dig"
    assert result["dug_count"] == result["target_gained"] == 0 and not result["gained"]
    assert result["pos_after"] == [4.5, float(face[1]), 0.5]
    assert engine.skills._is_block_avoided(attempted[0])
    if approach == "fresh_level_anchor":
        assert result["stop_reason"] == "time_slice" and result["requires_replan"]
        assert "retry_with" not in result["suggested_next"]
    else:
        assert result["stop_reason"] == "time_slice_progress" and result["ok"]


def test_repeated_descent_before_first_dig_timeout_requires_replanning(monkeypatch):
    world = _MockMineWorld(start_pos=(0.5, 18.0, 0.5), surface_y=64)
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    attempted = []

    def handler(request):
        if request.url.path.endswith("/dig"):
            attempted.append(json.loads(request.content)["pos"])
            clock.sleep(request.extensions["timeout"]["read"])
            raise httpx.ReadTimeout("dig did not return", request=request)
        return world.handler(request)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(kind="collar", anchor=(0, 18, 0), parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = engine.active_node_id = collar.node_id
        landings = iter(((5, 13), (5, 13), (5, 13), (5, 13), (6, 12)))

        def dig_after_descent(**kwargs):
            world.pos = [0.5, 18.0, 0.5]
            engine.bot.status()
            engine.bot.inventory()
            x, y = next(landings)
            world.pos = [x + 0.5, float(y), 0.5]
            engine.bot.status()
            engine.bot.call("dig", {"pos": [x, y, len(attempted) + 1]})

        monkeypatch.setattr(engine, "_run", dig_after_descent)
        results = [engine.run(target="iron", max_duration_s=20) for _ in range(5)]

    assert len(attempted) == len({tuple(pos) for pos in attempted}) == 5
    assert all(result["timeout_path"] == "dig" and result["dug_count"] == 0 for result in results)
    assert results[0]["stop_reason"] == results[-1]["stop_reason"] == "time_slice_progress"
    for result in results[1:4]:
        assert result["stop_reason"] == "time_slice" and result["requires_replan"] and not result["ok"]
        assert "retry_with" not in result["suggested_next"]


@pytest.mark.parametrize("observation", [
    "pickup", "no_pickup", "no_baseline", "no_headroom", "read_failed", "life_changed", "dimension_changed",
    "late_respawn", "late_dimension_change", "no_final_status",
])
def test_first_dig_timeout_settles_target_pickup_from_this_slice(monkeypatch, observation):
    world = _MockMineWorld(
        start_pos=(0.5, 13.0, 0.5), surface_y=64, dimension="overworld",
        inventory_items=[{"name": "raw_iron", "count": 1, "slot": 9}],
    )
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    endpoints = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        endpoints.append(endpoint)
        if endpoint == "dig":
            if observation != "no_pickup":
                world._add_item("raw_iron")
            clock.sleep(request.extensions["timeout"]["read"])
            if observation in {"no_headroom", "late_respawn", "late_dimension_change", "no_final_status"}:
                clock.now = engine._budget_session.deadline
            raise httpx.ReadTimeout("dig did not return", request=request)
        if endpoint == "inventory" and observation == "read_failed" and "dig" in endpoints:
            clock.sleep(request.extensions["timeout"]["read"])
            raise httpx.ReadTimeout("inventory did not return", request=request)
        response = world.handler(request)
        if endpoint == "status" and "dig" in endpoints:
            payload = response.json()
            if observation in {"life_changed", "late_respawn"}:
                payload["result"]["last_death"] = {"t": 123.0}
            elif observation in {"dimension_changed", "late_dimension_change"}:
                payload["result"]["dimension"] = "the_nether"
            elif observation == "no_final_status":
                clock.sleep(request.extensions["timeout"]["read"])
                raise httpx.ReadTimeout("final status did not return", request=request)
            return httpx.Response(200, json=payload)
        return response

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        assert bot.inventory()["items"][0]["count"] == 1
        endpoints.clear()
        engine = MacroSkills(bot).mining_dfs

        def timed_out_dig(**kwargs):
            engine.bot.status()
            if observation != "no_baseline":
                engine.bot.inventory()
            engine.bot.call("dig", {"pos": [1, 13, 0]})

        monkeypatch.setattr(engine, "_run", timed_out_dig)
        deadline = clock.now + 20.0
        result = engine.run(target="iron", goal_count=1, max_duration_s=20)

    assert clock.now <= deadline
    assert endpoints.count("dig") == 1
    if observation in {"life_changed", "dimension_changed"}:
        assert result["stop_reason"] == "life_changed" and not result.get("target_gained")
        assert "stop" not in endpoints
        return
    if observation in {"late_respawn", "late_dimension_change", "no_final_status"}:
        assert result["stop_reason"] == "time_slice"
        assert endpoints[endpoints.index("dig") + 1:] == ["status"]
        return
    assert endpoints.count("stop") == 1
    assert result["timeout_path"] == "dig" and result["dig_target"] == [1, 13, 0]
    assert result["dug_count"] == 0
    assert result["target_gained_known"] is (observation in {"pickup", "no_pickup"})
    if observation == "pickup":
        assert result["stop_reason"] == "quota_reached" and result["goal_met"]
        assert result["target_gained"] == 1 and result["target_inventory_count"] == 2
    else:
        assert result["stop_reason"] == "time_slice" and result["target_gained"] == 0
    if observation in {"no_baseline", "no_headroom"}:
        assert endpoints[endpoints.index("dig") + 1:] == ["status", "stop"]


@pytest.mark.parametrize("passage", ["dry", "wet", "missing_floor", "hurt_after_move", "busy_after_move"])
def test_backtrack_blocked_rejoins_a_safe_branch_at_the_current_depth(monkeypatch, passage):
    collar_pos, start, side = (0, 43, -2), (0, 41, 0), (2, 41, 0)
    ore = (3, 40, 0)
    world = _MockMineWorld(
        start_pos=(0.5, 41.0, 0.5), surface_y=64, dimension="overworld",
        inventory_items=[{"name": "stone_pickaxe", "count": 1, "slot": 9}],
    )
    for x, y, z in (collar_pos, (0, 42, -1), start, (1, 41, 0), side):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    for x, y, z in (collar_pos, (0, 42, -1), (1, 42, -1), (2, 42, -1)):
        world.blocks[(x, y - 1, z)] = "air"
    if passage == "wet":
        world.blocks[(1, 41, 0)] = "water"
    elif passage == "missing_floor":
        world.blocks[(1, 40, 0)] = "air"
    world.blocks[ore] = "iron_ore"
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)

    def handler(request):
        response = world.handler(request)
        if request.url.path.endswith("/status") and side in world.visited_blocks:
            payload = response.json()
            if passage == "hurt_after_move":
                payload["result"]["health"] = 18.0
            elif passage == "busy_after_move":
                payload["result"]["busy"] = True
            return httpx.Response(200, json=payload)
        return response

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        engine.target_y = 16
        collar = engine._create_node(kind="collar", anchor=collar_pos, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        edge = ShaftEdge("stair_down", "south", [collar_pos, start])
        tip = engine._create_node(
            kind="switchback", anchor=start, parent_id=collar.node_id, edge_from_parent=edge,
            branches=[
                BranchSpec(
                    "stair_down", direction, 3, status="pruned", prune_reason="cave_or_drop_ahead", offset_tried=True,
                )
                for direction in ("north", "east", "south", "west")
            ],
        )
        engine._create_node(
            kind="switchback", anchor=side, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", [collar_pos, (2, 42, -1), side]),
            branches=[BranchSpec("stair_down", "east", 2, branch_target_y=39)],
        )
        engine.active_node_id = tip.node_id
        result = engine.run(target="iron", target_y=16, goal_count=1, strategy="fishbone", max_duration_s=12)

    assert engine.collar_node_id == collar.node_id and tip.edge_from_parent == edge
    if passage == "dry":
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("raw_iron") == 1
        assert world.visited_blocks == [side, ore]
    else:
        if passage == "hurt_after_move":
            assert result["stop_reason"] == "hurt"
        else:
            assert result["stop_reason"].startswith("backtrack_blocked@")
        assert world.visited_blocks == ([side] if passage.endswith("_after_move") else [])
        assert not world.dig_log and not world.place_log
        assert world.block_at(ore) == "iron_ore"


@pytest.mark.parametrize("case", ["blocked", "dry_descent", "branch_then_relocate"])
def test_high_collar_relocation_shares_the_slice_lateral_limit(monkeypatch, case):
    """An exhausted Nether collar can fall back to cutting a new level passage."""
    origin = (0, 48, 0)
    ore = (0, 46, -10)
    world = _MockMineWorld(
        start_pos=(0.5, 48.0, 0.5), surface_y=80, dimension="the_nether",
        inventory_items=[{"name": "diamond_pickaxe", "count": 1, "slot": 9},
                         {"name": "stone_pickaxe", "count": 1, "slot": 10}],
    )
    world.blocks[origin] = world.blocks[(0, 49, 0)] = "air"
    for x in range(-20, 21):
        for z in range(-20, 21):
            world.blocks[x, 46, z] = "bedrock"
    if case == "dry_descent":
        world.blocks[(0, 46, -9)] = "stone"
        world.blocks[ore] = "ancient_debris"
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)

    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        engine.target_y = 15
        if case == "branch_then_relocate":
            collar = engine._create_node(
                kind="collar", anchor=origin, parent_id=None, edge_from_parent=None,
                branches=[BranchSpec("branch_leaf", "east", 4)],
            )
            engine.collar_node_id = collar.node_id
        else:
            engine.exhausted_collars.append(origin)
        result = engine.run(target="ancient_debris", target_y=15, goal_count=1, max_duration_s=20)

    dug_feet = {point for point, _, _ in world.dig_log if point[1] == 48}
    if case == "branch_then_relocate":
        assert dug_feet == {(d, 48, 0) for d in range(1, 5)} | {(0, 48, -d) for d in range(1, 5)}
    elif case == "blocked":
        assert dug_feet == {(0, 48, -d) for d in range(1, 9)}
    if case == "dry_descent":
        assert [point for point in world.visited_blocks if point[1] == 48] == [(0, 48, -d) for d in range(1, 9)]
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("ancient_debris") == 1
        assert world.visited_blocks[-1] == ore
    else:
        assert not result["ok"] and world._count("ancient_debris") == 0
        assert all(y == 48 for _, y, _ in world.visited_blocks)


def test_high_lateral_budget_keeps_unspent_steps_after_a_blocked_face(monkeypatch):
    origin, ore = (0, 18, 0), (-4, 18, 0)
    world = _MockMineWorld(start_pos=(0.5, 18.0, 0.5), surface_y=64, dimension="overworld")
    world.blocks[origin] = world.blocks[(0, 19, 0)] = "air"
    for x in range(-10, 2):
        for z in range(-2, 3):
            world.blocks[x, 17, z] = "bedrock"
    world.blocks[(1, 18, 0)] = world.blocks[(1, 19, 0)] = "bedrock"
    world.blocks[ore] = "iron_ore"
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)

    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(
            kind="collar", anchor=(0, 22, -4), parent_id=None, edge_from_parent=None, branches=[],
        )
        engine.collar_node_id = collar.node_id
        node = engine._create_node(
            kind="spine", anchor=origin, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", [collar.anchor, origin]),
            branches=[BranchSpec("spine_forward", "east", 8), BranchSpec("branch_leaf", "west", 8)],
        )
        monkeypatch.setattr(engine, "_best_radar_target_for_anchor", lambda anchor, **_: (12, 0, 0))
        result = engine.run(target="iron", target_y=-40, goal_count=1, strategy="radar", max_duration_s=15)

    assert node.branches[0].prune_reason == "fluid_or_bedrock"
    assert result["stop_reason"] == "quota_reached"
    assert result["target_gained"] == world._count("raw_iron") == 1
    assert all(cell[0] <= 0 and cell[1] == origin[1] for cell in world.visited_blocks)


@pytest.mark.parametrize("corridor_block", ["air", "netherrack", "lava"])
def test_exhausted_high_dig_budget_still_allows_recorded_clear_corridor(monkeypatch, corridor_block):
    origin, landing = (0, 48, 0), (8, 48, 0)
    ore = (8, 46, -2)
    world = _MockMineWorld(
        start_pos=(0.5, 48.0, 0.5), surface_y=80, dimension="the_nether",
        inventory_items=[{"name": "diamond_pickaxe", "count": 1, "slot": 9},
                         {"name": "stone_pickaxe", "count": 1, "slot": 10}],
    )
    route = [(x, 48, 0) for x in range(9)]
    for x, y, z in route:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[(3, 48, 0)] = corridor_block
    for x in range(-12, 15):
        for z in range(-8, 9):
            world.blocks[x, 46, z] = "bedrock"
    world.blocks[(8, 46, -1)] = "stone"
    world.blocks[ore] = "ancient_debris"
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)

    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(kind="collar", anchor=origin, parent_id=None, edge_from_parent=None,
                                     branches=[BranchSpec("spine_forward", "east", 8)])
        engine.collar_node_id = collar.node_id
        engine.known_corridor_positions.update(route)
        scan_target = engine._scan_for_explore_target
        plan_spine = engine._spine_branches

        def after_previous_branch_spent_its_dig_budget(*args, **kwargs):
            engine._budget_session.high_lateral_steps_remaining = 0
            return scan_target(*args, **kwargs)

        def branches_at_landing(direction, anchor, geofence):
            if anchor == landing:
                return [BranchSpec("stair_down", "north", 2, branch_target_y=15)]
            return plan_spine(direction, anchor, geofence)

        monkeypatch.setattr(engine, "_scan_for_explore_target", after_previous_branch_spent_its_dig_budget)
        monkeypatch.setattr(engine, "_spine_branches", branches_at_landing)
        result = engine.run(target="ancient_debris", target_y=15, goal_count=1, strategy="fishbone", max_duration_s=20)

    assert all(not (point[1] >= origin[1] and point[2] == 0) for point, _, _ in world.dig_log)
    if corridor_block == "air":
        assert landing in world.visited_blocks
        assert result["stop_reason"] == "quota_reached" and result["target_gained"] == 1
    else:
        assert landing not in world.visited_blocks and world.block_at((3, 48, 0)) == corridor_block
        assert result["target_gained"] == 0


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


@pytest.mark.parametrize("first_landing", ["drop", "bridge"])
def test_high_offset_skips_a_proven_drop_before_cutting_a_level_passage(monkeypatch, first_landing):
    """W45 OB2 repeatedly cut offsets at Y2–3 that led into another drop."""
    anchor, collar_anchor = (0, 3, 0), (0, 22, 19)
    world = _MockMineWorld(
        start_pos=(0.5, 3.0, 0.5), surface_y=64,
        inventory_items=[{"name": "iron_pickaxe", "count": 1, "slot": 9},
                         {"name": "cobblestone", "count": 12, "slot": 10}],
    )
    world.blocks[anchor] = world.blocks[(0, 4, 0)] = "air"
    world.blocks[(-3, 1, -1)] = "air"
    ore_x = -3 if first_landing == "bridge" else 3
    if first_landing == "drop":
        world.blocks[(-3, 0, -1)] = "air"
    world.blocks[(ore_x, 0, -3)] = "diamond_ore"
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)

    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(
            kind="collar", anchor=collar_anchor, parent_id=None, edge_from_parent=None,
            branches=[BranchSpec("stair_down", "east", 64, branch_target_y=-54)],
        )
        engine.collar_node_id = collar.node_id
        engine.target_y = -54
        tip = engine._create_node(
            kind="switchback", anchor=anchor, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "north", [collar_anchor, anchor]),
            branches=[
                BranchSpec(
                    "offset_retry", "north", 57, sidestep_dir=side, resume_kind="stair_down",
                    offset_tried=True, branch_target_y=-54,
                )
                for side in ("west", "east")
            ],
        )
        result = engine.run(target="diamond", target_y=-54, goal_count=1, strategy="fishbone", max_duration_s=20)

    assert engine.nodes[collar.node_id] is collar
    assert engine.nodes[tip.node_id] is tip
    assert result["stop_reason"] == "quota_reached"
    assert result["target_gained"] == world._count("diamond") == 1
    if first_landing == "drop":
        assert not any(point[0] < 0 for point, _, _ in world.dig_log)
        assert tip.branches[0].prune_reason == "offset_descent_drop"
    else:
        assert world.block_at((-3, 1, -1)) == "cobblestone"

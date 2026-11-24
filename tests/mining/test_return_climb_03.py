from unittest.mock import Mock

from mc_agent.skills.mining_dfs import BranchSpec
from tests.mining._common import *  # noqa: F401,F403
from tests.mining._common import _MockMineWorld, _fake_shaft_engine, _MiningClock


@pytest.mark.parametrize("from_archive", [False, True])
@pytest.mark.parametrize("pending_at_depth", [False, True])
def test_explore_below_the_scan_band_does_not_resume_a_shallow_saved_tip(monkeypatch, from_archive, pending_at_depth) -> None:
    from mc_agent.skills.mining_dfs import BranchSpec

    stairs = [(0, y, 12 - y) for y in range(88, 11, -1)]
    bottom, continuation = stairs[-1], (2, 12, 0)
    world = _MockMineWorld(start_pos=(0.5, 12.0, 0.5), surface_y=88)
    for x, y, z in [*stairs, (1, 12, 0), continuation]:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    if pending_at_depth:
        world.blocks[(3, 12, 0)] = "iron_ore"

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="ExploreBelowScanBand", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=stairs[0], parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id, engine.collar_ceiling_y = collar.node_id, 88
        shallow = engine._create_node(
            kind="switchback", anchor=stairs[26], parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", stairs[:27]),
            branches=[BranchSpec("stair_down", "north", 46)],
        )
        deep = engine._create_node(
            kind="spine", anchor=bottom, parent_id=shallow.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", stairs[26:]), branches=[],
        )
        engine._create_node(
            kind="spine", anchor=continuation, parent_id=deep.node_id,
            edge_from_parent=ShaftEdge("spine_forward", "east", [bottom, (1, 12, 0), continuation]),
            branches=[BranchSpec("spine_forward", "east", 4)] if pending_at_depth else [],
        )
        engine.active_node_id = shallow.node_id
        if from_archive:
            engine._archive_current_shaft_to_ledger()
            engine._clear_active_tree_only()

        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20, strategy="fishbone")

        assert all(y <= 12 for _, y, _ in world.visited_blocks)
        assert result["pos_after"][1] == 12 and engine.collar_node_id == collar.node_id
        if pending_at_depth:
            assert result["stop_reason"] == "quota_reached" and result["target_gained"] == world._count("raw_iron") == 1
        else:
            assert result["stop_reason"] == "needs_surface_climb" and not world.dig_log
            returned = engine.run(action="return_collar", max_duration_s=20)
            assert returned["stop_reason"] == "returned_to_collar" and returned["pos_after"][1] == 88
            assert not world.dig_log


@pytest.mark.parametrize("gap", ["air", "water", "deep", "unconfirmed"])
def test_return_repairs_a_single_missing_floor_on_a_recorded_descent(monkeypatch, gap) -> None:
    spine, missing, tip = (0, 15, 0), (2, 17, 0), (6, 21, 0)
    support = (2, 16, 0)
    old_stair = [(0, y, 15 - y) for y in range(23, 14, -1)]
    spur = [(x, 15 + x, 0) for x in range(7)]
    world = _MockMineWorld(start_pos=(6.5, 21.0, 0.5), surface_y=64)
    for x, y, z in [*old_stair, *spur]:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[support] = "water" if gap == "water" else "air"
    if gap == "deep":
        world.blocks[(2, 15, 0)] = "air"
    placements = []

    def handler(request):
        if request.url.path.endswith("/place"):
            placements.append(tuple(json.loads(request.content)["pos"]))
            if gap == "unconfirmed":
                return httpx.Response(200, json={"ok": True, "result": {"placed": "cobblestone"}})
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="RepairRecordedDescent", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=old_stair[0], parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id, engine.collar_ceiling_y = collar.node_id, collar.anchor[1]
        junction = engine._create_node(
            kind="spine", anchor=spine, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", old_stair), branches=[],
        )
        engine._create_node(
            kind="switchback", anchor=tip, parent_id=junction.node_id,
            edge_from_parent=ShaftEdge("stair_up", "east", spur[::2]), branches=[],
        )
        returned = engine.run(action="return_collar", max_duration_s=20)

    assert not world.dig_log and returned["dug_during_return"] == 0
    assert placements == ([support] if gap in {"air", "unconfirmed"} else [])
    assert returned["tree"]["bridge_blocks_placed"] == int(gap == "air")
    if gap == "air":
        assert world.place_log == [(support, "cobblestone")]
        assert returned["stop_reason"] == "returned_to_collar" and returned["collar_reached"]
        assert missing in world.visited_blocks
    else:
        assert returned["stop_reason"].startswith("backtrack_blocked@2,17,0")
        assert not world.place_log and missing not in world.visited_blocks


@pytest.mark.parametrize(
    "entry_drop, entry_floor",
    [(drop, floor) for drop in (0, 1, 2) for floor in ("stone", "water", "air", "unobserved")]
    + [(1, "low_headroom"), (2, "missing_step")],
)
def test_failed_descent_from_an_adjacent_entrance_keeps_only_the_connected_stair(monkeypatch, entry_drop, entry_floor) -> None:
    from mc_agent.skills.mining_dfs import BranchSpec

    old_stair = [(0, y, 51 - y) for y in range(57, 50, -1)]
    junction = old_stair[-1]
    entrance = [(x, 51 - x, 0) for x in range(1, entry_drop + 1)] if entry_drop else [(1, 51, 0)]
    start_x, start_y, _ = entrance[-1]
    confirmed = (start_x + 2, start_y - 2, 0)
    missed = (start_x + 3, start_y - 3, 0)
    displaced = (11, 42, 1)
    world = _MockMineWorld(start_pos=(start_x + 0.6, float(start_y), 0.5), surface_y=64)
    for x, y, z in [*old_stair, *entrance, displaced]:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    for x, y, z in entrance:
        world.blocks[(x, y + 2, z)] = "air"
    if entry_floor in {"water", "air"}:
        world.blocks[(0, 50, 0)] = entry_floor
    elif entry_floor == "low_headroom":
        world.blocks[(start_x, start_y + 2, 0)] = "stone"
    elif entry_floor == "missing_step":
        x, y, z = entrance[0]
        world.blocks[(x, y - 1, z)] = "air"

    def handler(request):
        if entry_floor == "unobserved" and request.url.path.endswith("/get_block"):
            if json.loads(request.content)["pos"] == [0, 50, 0]:
                return httpx.Response(200, json={"ok": False, "error": {"code": "chunk_not_loaded"}})
        if request.url.path.endswith("/move_to"):
            body = json.loads(request.content)
            if all(axis in body for axis in "xyz") and tuple(math.floor(body[axis]) for axis in "xyz") == missed:
                world.pos[:] = [11.5, 42.0, 1.5]
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="SaveAdjacentDescent", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=old_stair[0], parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id, engine.collar_ceiling_y = collar.node_id, 64
        working = engine._create_node(
            kind="switchback", anchor=junction, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", old_stair),
            branches=[BranchSpec("stair_down", "east", 35)],
        )
        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20, strategy="fishbone")

        assert result["stop_reason"] == "movement_not_confirmed" and result["pos_after"] == [11.5, 42.0, 1.5]
        assert displaced not in engine.known_corridor_positions
        tip = engine.nodes[engine.active_node_id]
        if entry_floor != "stone":
            assert tip is working and len(engine.nodes) == 2
            assert working.branches[0].status == "pending"
            return
        assert tip.anchor == confirmed and tip.parent_id == working.node_id
        assert tip.edge_from_parent.waypoints == [junction, *entrance, confirmed]
        assert tip.branches[0].status == "pending" and tip.branches[0].steps == 33 - entry_drop
        world.pos[:] = [confirmed[0] + 0.5, float(confirmed[1]), 0.5]
        prior_digs = list(world.dig_log)
        returned = engine.run(action="return_collar", max_duration_s=20)

    assert returned["stop_reason"] == "returned_to_collar" and returned["pos_after"][1] == 57
    assert world.dig_log == prior_digs


@pytest.mark.parametrize("off_stair", [False, True])
def test_vein_timeout_keeps_the_walked_stair_for_return(monkeypatch, off_stair) -> None:
    import mc_agent.skills.mining_dfs as mining

    clock = _MiningClock()
    monkeypatch.setattr(mining.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(mining.time, "sleep", clock.sleep)
    route = [(x, 39 - x, 0) for x in range(13)]
    start, tip = route[0], route[-1]
    final = (12, 26, 1) if off_stair else tip
    ore = (final[0], final[1], final[2] - 1)
    stalled = (final[0] + 1, final[1], final[2])
    world = _MockMineWorld(start_pos=(0.5, 39.0, 0.5), surface_y=64)
    open_cells = [start, (2, 37, 1)]
    if off_stair:
        open_cells.append(final)
    for x, y, z in open_cells:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"

    def handler(request):
        if request.url.path.endswith("/dig") and tuple(json.loads(request.content)["pos"]) == stalled:
            clock.now = engine._deadline
            raise httpx.ReadTimeout("ore dig exceeded the slice budget", request=request)
        return world.handler(request)

    with BotSession("tok", bot_username="ReturnAfterVeinTimeout", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._init_collar(start, target_y=16, geofence=None, viable_dirs=["east"])
        scan_vein = engine._run_vein_hook

        def scan_with_movement(anchor, **kwargs):
            if anchor == route[2]:
                world.pos[:] = [2.5, 37.0, 1.5]
                engine.bot.status()
                world.pos[:] = [2.5, 37.0, 0.5]
            if anchor == tip:
                world.pos[:] = [final[0] + 0.5, float(final[1]), final[2] + 0.5]
                engine.bot.status()
                world.blocks[ore] = "iron_ore"
                engine._dig_cell_safely(ore, collect_rock=False, parent_node_id=collar.node_id, cache={})
                engine.bot.call("dig", {"pos": list(stalled), "collect": True})
            return scan_vein(anchor, **kwargs)

        monkeypatch.setattr(engine, "_run_vein_hook", scan_with_movement)
        mined = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20, strategy="fishbone")

        assert mined["stop_reason"] == "quota_reached" and mined["timeout_path"] == "dig"
        assert mined["target_gained"] == world._count("raw_iron") == 1
        assert tuple(math.floor(value) for value in mined["pos_after"]) == final
        recorded = engine.nodes[engine.active_node_id]
        assert recorded.edge_from_parent.waypoints == route
        assert recorded.anchor == tip
        before_return = list(world.dig_log)
        returned = engine.run(action="return_collar", max_duration_s=20)

    assert returned["stop_reason"] == "returned_to_collar"
    assert returned["pos_after"][1] == start[1]
    assert world.dig_log == before_return


@pytest.mark.parametrize("stance", ["grounded", "airborne", "water", "displaced"])
def test_descent_checks_the_landing_again_after_a_vein_scan(monkeypatch, stance) -> None:
    from mc_agent.skills.mining_dfs import BranchSpec

    start, landing, ore = (0, 40, 0), (2, 38, 0), (3, 37, 0)
    world = _MockMineWorld(start_pos=(0.5, 40.0, 0.5), surface_y=64)
    world.blocks[start] = world.blocks[(0, 41, 0)] = "air"
    scanned = False
    writes_after_scan = []

    def handler(request):
        nonlocal scanned
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if scanned and endpoint in {"dig", "move_to", "control", "place"}:
            writes_after_scan.append(endpoint)
        response = world.handler(request)
        if endpoint == "find_blocks" and world.pos == [2.5, 38.0, 0.5] and not scanned:
            scanned = True
            world.blocks[ore] = "iron_ore"
            if stance == "displaced":
                world.blocks[(2, 38, 1)] = world.blocks[(2, 39, 1)] = "air"
                world.pos[:] = [2.5, 38.0, 1.5]
        if scanned and endpoint == "status" and stance in {"airborne", "water"}:
            status = response.json()
            status["result"].update(on_ground=stance == "water", in_water=stance == "water")
            return httpx.Response(200, json=status)
        return response

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="ConfirmDescentStance", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        branch = BranchSpec("stair_down", "east", 4, branch_target_y=30)
        collar = engine._create_node(kind="collar", anchor=start, parent_id=None, edge_from_parent=None, branches=[branch])
        engine.collar_node_id, engine.collar_ceiling_y = collar.node_id, start[1]
        result = engine.run(target="iron", target_y=30, goal_count=1, max_duration_s=20, strategy="fishbone")

    assert scanned
    if stance == "grounded":
        assert result["stop_reason"] == "quota_reached" and result["target_gained"] == world._count("raw_iron") == 1
    else:
        assert not writes_after_scan
        assert result["stop_reason"] == "unsafe_stance" and not result["ok"]
        assert result["target_gained"] == 0 and world.block_at(ore) == "iron_ore"
        tip = engine.nodes[engine.active_node_id]
        assert tip.anchor == landing and tip.edge_from_parent.waypoints == [start, landing]
        assert tip.branches[0].status == "pending" and tip.branches[0].steps == 2


@pytest.mark.parametrize("landing", [
    "dry", "missing_support", "lower", "retry_blocked", "lateral", "lateral_unknown", "lateral_wet",
])
def test_level_excavation_rejoins_after_overshooting_a_step(monkeypatch, landing) -> None:
    from mc_agent.skills.mining_dfs import BranchSpec

    start, step, ore = (0, 20, 0), (1, 20, 0), (3, 20, 0)
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=64)
    for x in (0, 2):
        world.blocks[(x, 20, 0)] = world.blocks[(x, 21, 0)] = "air"
    if landing.startswith("lateral"):
        missed_step = [1.5, 20.0, 1.5]
        world.blocks[(1, 20, 1)] = world.blocks[(1, 21, 1)] = "air"
        if landing == "lateral_wet":
            world.blocks[(1, 19, 1)] = "water"
    else:
        missed_step = [2.5, 19.0 if landing == "lower" else 20.0, 0.5]
    step_attempts = []

    def handler(request):
        if request.url.path.endswith("/move_to"):
            move = json.loads(request.content)
            if (move.get("x"), move.get("y"), move.get("z")) == (1.5, 20.0, 0.5):
                step_attempts.append(move)
                if len(step_attempts) == 2:
                    world.pos[:] = missed_step
                    if landing in ("missing_support", "lower"):
                        world.blocks[(2, 19, 0)] = "air"
                if len(step_attempts) <= 2 or landing == "retry_blocked":
                    return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
                if len(step_attempts) == 3:
                    world.blocks[ore] = "iron_ore"
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="RecoverLevelStep", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        branch = BranchSpec("spine_forward", "east", 4)
        collar = engine._create_node(kind="collar", anchor=start, parent_id=None, edge_from_parent=None, branches=[branch])
        engine.collar_node_id, engine.collar_ceiling_y = collar.node_id, start[1]
        if landing in {"lateral", "lateral_wet"}:
            engine._record_corridor((1, 20, 1))
        result = engine.run(target="iron", target_y=start[1], goal_count=1, max_duration_s=20, strategy="fishbone")

    rejoin_attempts = [move for move in step_attempts if move["timeout"] == 1500]
    assert len(rejoin_attempts) == (1 if landing in {"dry", "lateral", "retry_blocked"} else 0)
    if landing in {"dry", "lateral"}:
        assert world.visited_blocks[0] == step
        assert branch.status == "completed"
        assert result["stop_reason"] == "quota_reached" and result["target_gained"] == world._count("raw_iron") == 1
    else:
        assert len(step_attempts) == 2 + len(rejoin_attempts)
        assert result["stop_reason"] == "movement_not_confirmed" and result["pos_after"] == missed_step
        assert branch.status == "pending" and engine.active_node_id == collar.node_id
        assert step not in engine.known_corridor_positions and not world.visited_blocks


@pytest.mark.parametrize("floor", ["stone", "air", "water", "wet_stance"])
def test_walk_resumes_a_recorded_descent_from_above_its_intermediate_step(monkeypatch, floor) -> None:
    start, step, destination = (0, 33, 0), (1, 32, 0), (2, 31, 0)
    world = _MockMineWorld(start_pos=(0.5, 33.0, 0.5), surface_y=64)
    for x, y, z in ((0, 33, 0), (1, 33, 0), destination):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[(1, 31, 0)] = "stone" if floor == "wet_stance" else floor
    movements = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "move_to":
            body = json.loads(request.content)
            cell = tuple(math.floor(body[axis]) for axis in "xyz")
            movements.append(cell)
            if cell == step and world.block_at(step) != "air":
                world.pos[:] = [1.5, 33.0, 0.5]
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
            if cell == destination and world.pos[1] > step[1]:
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        if endpoint == "dig":
            body = json.loads(request.content)
            if tuple(body["pos"]) == step and floor == "stone":
                world.pos[:] = [1.5, 32.0, 0.5]
        response = world.handler(request)
        if endpoint == "status" and floor == "wet_stance" and world.pos == [1.5, 33.0, 0.5]:
            packet = response.json()
            packet["result"]["in_water"] = True
            return httpx.Response(200, json=packet)
        return response

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="ResumeOmittedStair", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        walked, reason = engine._walk_waypoints(
            [start, destination], min_hp_ref=[20.0], resume_edge_kind="stair_down",
        )

    assert movements[0] == step
    if floor == "stone":
        assert walked and reason is None
        assert [pos for pos, _, _ in world.dig_log] == [step]
        assert world.pos == [2.5, 31.0, 0.5]
    else:
        assert not walked
        if floor == "wet_stance":
            assert reason == "not_grounded" and movements == [step]
        else:
            assert reason.startswith("backtrack_blocked@")
        assert not world.dig_log and world.pos == [1.5, 33.0, 0.5]


@pytest.mark.parametrize("dry_exit", [True, False])
def test_deep_idle_rejoins_a_local_branch_or_keeps_the_return_route(monkeypatch, dry_exit) -> None:
    import mc_agent.skills.mining_dfs as mining

    clock = _MiningClock()
    monkeypatch.setattr(mining.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(mining.time, "sleep", clock.sleep)
    monkeypatch.setattr(mining, "MAX_IDLE_ITERATIONS", 1)
    route = [(0, 21 - level, level - 23) for level in range(24)]
    tip, alternate = route[-1], (0, -2, 2)
    world = _MockMineWorld(
        start_pos=(0.5, -2.0, 0.5), surface_y=67,
        inventory_items=[{"name": "diamond_pickaxe", "count": 1, "slot": 9}],
    )
    for x, y, z in [*route, (0, -2, 1), alternate]:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    if not dry_exit:
        world.blocks[(0, -3, 1)] = "air"
    world.blocks[(0, -3, 3)] = "deepslate_diamond_ore"
    relocations = []

    with BotSession("tok", bot_username="DeepIdleSavedRoute", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=route[0], parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id, engine.collar_ceiling_y = collar.node_id, 67
        spent = engine._create_node(
            kind="switchback", anchor=tip, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", route), branches=[],
        )
        engine._create_node(
            kind="switchback", anchor=alternate, parent_id=spent.node_id,
            edge_from_parent=ShaftEdge("offset_sidestep", "south", [tip, (0, -2, 1), alternate]),
            branches=[mining.BranchSpec("stair_down", "south", 52, branch_target_y=-54)],
        )
        engine.active_node_id = spent.node_id

        def lost_relocation(pos, **kwargs):
            relocations.append(pos)
            raise mining._MiningDeadline

        monkeypatch.setattr(engine, "_relocate_to_fresh_collar_site", lost_relocation)
        result = engine.run(target="diamond", target_y=-54, goal_count=1, max_duration_s=20, strategy="fishbone")

        assert not relocations
        assert engine.collar_node_id == collar.node_id and collar.anchor not in engine.exhausted_collars
        assert engine.nodes[spent.node_id].edge_from_parent.waypoints == route
        if dry_exit:
            assert result["stop_reason"] == "quota_reached" and result["target_gained"] == 1
            assert world._count("diamond") == 1
        else:
            assert result["stop_reason"] == "shaft_rejoin_blocked"
            assert world.pos == [0.5, -2.0, 0.5] and not world.dig_log
            retreat = engine.run(action="return_collar", max_duration_s=20)
            assert retreat["stop_reason"] == "returned_to_collar"
            assert retreat["pos_after"][1] == 21 and not world.dig_log


def test_interrupted_idle_relocation_leaves_the_old_collar_loaded(monkeypatch) -> None:
    import mc_agent.skills.mining_dfs as mining

    world = _MockMineWorld(start_pos=(0.5, 64.0, 0.5), surface_y=64)
    monkeypatch.setattr(mining, "MAX_IDLE_ITERATIONS", 1)
    with BotSession("tok", bot_username="InterruptedIdleRelocation", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._init_collar((0, 64, 0), target_y=16, geofence=None, viable_dirs=["east"])

        def interrupted(*args, **kwargs):
            raise mining._MiningDeadline

        monkeypatch.setattr(engine, "_relocate_to_fresh_collar_site", interrupted)
        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20)

    assert result["stop_reason"] == "time_slice"
    assert engine.nodes[engine.collar_node_id] is collar
    assert result["tree"]["collar_node_id"] == collar.node_id


@pytest.mark.parametrize(("start_y", "detached", "hazard"), [
    (11, False, False), (11, True, False), (11, False, True), (51, False, False),
])
def test_deep_collar_relocation_stays_on_the_current_layer(monkeypatch, start_y, detached, hazard) -> None:
    deep = start_y == 11
    shelf = (12, 28 if deep else start_y, 0)
    floor = (shelf[0], shelf[1] - 1, shelf[2])
    origin = (0, start_y, 0)
    world = _MockMineWorld(start_pos=(0.5, float(start_y), 0.5), surface_y=shelf[1])
    world.blocks[origin] = world.blocks[(0, start_y + 1, 0)] = "air"
    if hazard:
        for x, z in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            world.blocks[(x, start_y - 1, z)] = "lava"
    unbounded_moves = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if endpoint == "find_blocks" and "dirt" in body.get("types", []):
            return httpx.Response(200, json={"ok": True, "result": {"blocks": [{"pos": list(floor)}]}})
        if endpoint == "move_to" and "y" not in body:
            unbounded_moves.append(body)
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="LayerSafeRelocation", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._init_collar((0, 62, -35), target_y=16, geofence=None, viable_dirs=["east"])
        engine.collar_ceiling_y = collar.anchor[1]
        if detached:
            engine._archive_current_shaft_to_ledger(mark_exhausted=True)
            engine._clear_active_tree_only()
        landed = engine._relocate_to_fresh_collar_site(origin)

    if deep:
        assert not unbounded_moves
        if hazard:
            assert landed == origin and not world.visited_blocks and not world.dig_log
        else:
            assert landed != origin and landed[1] == start_y
            assert all(y == start_y for _, y, _ in world.visited_blocks)
            assert world.dig_log
    else:
        assert len(unbounded_moves) == 1 and landed == shelf
        assert not world.dig_log


@pytest.mark.parametrize(
    "primitive, receipt, expected",
    [
        ("up", {"stop_reason": "hurt"}, "hurt"),
        ("up", {"stop_reason": "died"}, "life_changed"),
        ("up", {"stop_reason": "interrupted"}, "interrupted"),
        ("up", {"stop_reason": "entered_fluid"}, "entered_fluid"),
        ("pillar", {"stop_reason": "dig_failed", "last_error": {"code": "hurt"}}, "hurt"),
        ("tunnel", {"stop_reason": "api_error", "last_error": {"code": "interrupted"}}, "interrupted"),
    ],
)
def test_climb_out_hands_off_after_a_construction_interruption(monkeypatch, primitive, receipt, expected) -> None:
    world = _MockMineWorld(start_pos=(0.5, 24.0, 0.5), surface_y=64)
    dispatches = []

    def escape(kind):
        dispatches.append(kind)
        return receipt if kind == primitive else {"stop_reason": "missing_step_support"}

    with BotSession("tok", bot_username="ClimbInterrupted", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.collar_ceiling_y = 46
        monkeypatch.setattr(engine.skills, "dig_staircase", lambda **kw: escape(kw["vertical"]))
        monkeypatch.setattr(engine.skills, "dig_level_tunnel", lambda **kw: escape("tunnel"))
        result = engine.run(action="climb_out", max_duration_s=20)

    expected_dispatches = {
        "up": ["up"],
        "pillar": ["up"] * 4 + ["pillar"],
        "tunnel": ["up"] * 4 + ["pillar", "tunnel"],
    }
    assert dispatches == expected_dispatches[primitive]
    assert result["stop_reason"] == result["climb"]["interrupted_by"] == expected
    assert result["ok"] is False
    assert result["requires_replan"] is True
    assert "next_action" not in result


def test_climb_out_stops_after_a_stair_dig_reports_hurt(monkeypatch) -> None:
    world = _MockMineWorld(start_pos=(0.5, 24.0, 0.5), surface_y=64)
    writes = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"control", "dig", "move_to", "place"}:
            writes.append(endpoint)
        if writes == ["dig"] and endpoint == "dig":
            return httpx.Response(200, json={"ok": False, "error": {"code": "hurt", "message": "hurt during dig"}})
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="ClimbDigHurt", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.collar_ceiling_y = 46
        result = engine.run(action="climb_out", max_duration_s=20)

    assert writes == ["dig"]
    assert result["stop_reason"] == "hurt"
    assert result["ok"] is False
    assert result["requires_replan"] is True
    assert "next_action" not in result


def test_climb_out_reports_position_when_hurt_at_the_target_height(monkeypatch) -> None:
    world = _MockMineWorld(start_pos=(0.5, 24.0, 0.5), surface_y=64)
    calls = []

    def climb_then_hurt(**kwargs):
        calls.append(kwargs["vertical"])
        world.pos = [0.5, 25.0, -0.5]
        return {"stop_reason": "hurt", "steps_done": 1}

    with BotSession("tok", bot_username="ClimbThenHurt", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.collar_ceiling_y = 43
        monkeypatch.setattr(engine.skills, "dig_staircase", climb_then_hurt)
        result = engine.run(action="climb_out", max_duration_s=20)

    assert calls == ["up"]
    assert result["pos_after"] == [0.5, 25.0, -0.5]
    assert result["climb"]["climbed"] == 1
    assert result["climb"]["reached"] is False
    assert result["climb"]["interrupted_by"] == "hurt"
    assert result["stop_reason"] == "climb_progress"
    assert result["ok"] is False and result["requires_replan"] is True
    assert "next_action" not in result


@pytest.mark.parametrize(
    "face, iron_durability, stone_durability, expected_digs, reason",
    [
        ("stone", 15, [88, 11], ["stone_pickaxe", "stone_pickaxe"], "climb_target_reached"),
        ("diamond_ore", 15, [88, 11], ["stone_pickaxe", "iron_pickaxe"], "climb_target_reached"),
        ("diamond_ore", 0, [88, 11], [], "climb_blocked"),
        ("stone", 15, [], ["iron_pickaxe", "iron_pickaxe"], "climb_target_reached"),
        ("stone", 15, [1, 88], ["stone_pickaxe", "stone_pickaxe"], "climb_target_reached"),
        ("water", 15, [88, 11], [], "climb_blocked"),
    ],
)
def test_climb_out_lateral_tunnel_preserves_iron_on_ordinary_rock(
    monkeypatch, face, iron_durability, stone_durability, expected_digs, reason,
) -> None:
    inventory = []
    if iron_durability:
        inventory.append({"name": "iron_pickaxe", "count": 1, "slot": 9, "durability": [iron_durability, 250]})
    inventory.extend(
        {"name": "stone_pickaxe", "count": 1, "slot": slot, "durability": [remaining, 131]}
        for slot, remaining in enumerate(stone_durability, start=10)
    )
    world = _MockMineWorld(
        start_pos=(0.5, 23.0, -10.5), surface_y=64, inventory_items=inventory, track_durability=True,
    )
    world.offhand = {"name": "shield", "count": 1, "slot": 45}
    world.blocks[(0, 23, -11)] = world.blocks[(0, 24, -11)] = "air"
    world.blocks[(0, 23, -10)] = face
    fence = VoidGeofence(center_x=0.5, center_z=0.5, radius=15, margin=5)
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="ClimbSideTool", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.collar_ceiling_y = 41
        result = engine.run(action="climb_out", max_duration_s=20, geofence=fence)
        inventory_after = bot.inventory()

    assert result["stop_reason"] == reason
    assert [pick for _, _, pick in world.dig_log] == expected_digs
    assert world.pos == [0.5, 23.0, -9.5 if expected_digs else -10.5]
    assert inventory_after["offhand"]["name"] == "shield"
    assert all(not equip.endswith(":off-hand") for equip in world.equip_log)
    if not expected_digs:
        assert not world.equip_log
    remaining_iron = sum(item["durability"][0] for item in inventory_after["items"] if item["name"] == "iron_pickaxe")
    remaining_stone = sum(item["durability"][0] for item in inventory_after["items"] if item["name"] == "stone_pickaxe")
    assert remaining_iron == iron_durability - expected_digs.count("iron_pickaxe")
    assert remaining_stone == sum(stone_durability) - expected_digs.count("stone_pickaxe")
    assert world._count("diamond") == int(face == "diamond_ore" and bool(expected_digs))


def test_level_tunnel_refuses_to_dig_if_equip_leaves_the_wrong_pickaxe_in_hand() -> None:
    world = _MockMineWorld(
        start_pos=(0.5, 20.0, 0.5),
        surface_y=21,
        inventory_items=[
            {"name": "iron_pickaxe", "count": 1, "slot": 9},
            {"name": "stone_pickaxe", "count": 1, "slot": 10},
        ],
    )

    def handler(request):
        if request.url.path.endswith("/equip"):
            assert json.loads(request.content) == {"item": "stone_pickaxe", "slot": "hand"}
            return httpx.Response(200, json={"ok": True, "result": {"held": world.held}})
        return world.handler(request)

    with BotSession("tok", bot_username="UnconfirmedTunnelEquip", transport=httpx.MockTransport(handler)) as bot:
        result = MacroSkills(bot).dig_level_tunnel("east", 1)

    assert result["last_error"]["code"] == "pickaxe_equip_unconfirmed"
    assert result["steps_done"] == 0
    assert not world.dig_log and not world.visited_blocks


def test_climb_remembers_all_blocked_primitives_at_the_same_cell(monkeypatch) -> None:
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=70)
    attempts: list[tuple[str, str]] = []
    with BotSession("tok", bot_username="BlockedClimb", transport=httpx.MockTransport(world.handler)) as bot:
        eng = MacroSkills(bot).mining_dfs
        eng.collar_ceiling_y = 64
        monkeypatch.setattr(eng.skills, "dig_staircase",
                            lambda **kw: (attempts.append(("stair", kw["direction"])) or {"ok": False}))
        monkeypatch.setattr(eng.skills, "dig_level_tunnel",
                            lambda **kw: (attempts.append(("tunnel", kw["direction"])) or {"ok": False}))
        first = eng.run(action="climb_out", max_duration_s=5.0)
        count = len(attempts)
        second = eng.run(action="climb_out", max_duration_s=5.0)
    assert first["stop_reason"] == second["stop_reason"] == "climb_blocked"
    assert count == 9  # four stairs, one pillar, four lateral exits
    assert len(attempts) == count
    assert "可继续 climb_out" not in second["message"]


def test_slow_blocked_climb_tries_a_different_direction_next_slice(monkeypatch) -> None:
    import mc_agent.skills.mining_dfs as mining

    clock = _MiningClock()
    monkeypatch.setattr(mining.time, "monotonic", clock.monotonic)
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=70)
    directions: list[str] = []

    def blocked_stair(**kwargs):
        directions.append(kwargs["direction"])
        clock.now += 4.4
        return {"ok": False, "steps_done": 0}

    with BotSession("tok", bot_username="SlowBlockedClimb", transport=httpx.MockTransport(world.handler)) as bot:
        eng = MacroSkills(bot).mining_dfs
        eng.collar_ceiling_y = 64
        monkeypatch.setattr(eng.skills, "dig_staircase", blocked_stair)
        first = eng.run(action="climb_out", max_duration_s=5.0)
        second = eng.run(action="climb_out", max_duration_s=5.0)
    assert first["stop_reason"] == second["stop_reason"] == "time_slice"
    assert directions == ["north", "south"]
    assert clock.now < 1010.0


def test_escape_primitive_passes_shared_deadline_to_new_skill_contract(monkeypatch) -> None:
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=64)
    received: list[float] = []
    with BotSession("tok", bot_username="DeadlineContract", transport=httpx.MockTransport(world.handler)) as bot:
        eng = MacroSkills(bot).mining_dfs

        def stairs(*, deadline, **kwargs):
            received.append(deadline)
            assert kwargs["steps"] == 1
            return {"ok": False}

        monkeypatch.setattr(eng.skills, "dig_staircase", stairs)
        eng._escape_primitive("dig_staircase", deadline=1234.0, steps=1, direction="north", vertical="up")
    assert received == [1234.0]


@pytest.mark.parametrize("target_y", [60, 26, 16])
def test_explore_only_climbs_toward_a_higher_target(monkeypatch, target_y) -> None:
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=64)
    with BotSession("tok", bot_username="AutoClimb", transport=httpx.MockTransport(world.handler)) as bot:
        eng = MacroSkills(bot).mining_dfs
        eng.collar_ceiling_y = 64

        def climb(*, deadline):
            world.pos[1] = 64.0
            return {"reached": True}

        monkeypatch.setattr(eng, "_climb_out", climb)
        result = eng.run(target="iron", target_y=target_y, max_duration_s=10.0)
    if target_y == 60:
        assert result["stop_reason"] != "needs_surface_climb"
        assert result["tree"]["collar_node_id"] is not None
        assert world.dig_log
    else:
        assert result["stop_reason"] == "needs_surface_climb"
        assert result["next_action"] == "climb_out"
        assert result["pos_after"] == [0.5, 20.0, 0.5]
        assert world.pos[1] == 20
        assert not world.dig_log


@pytest.mark.parametrize("height", [46, 47, 48])
@pytest.mark.parametrize("recorded_shaft", [False, True])
def test_explore_uses_the_same_minimum_height_as_climb_out(monkeypatch, height, recorded_shaft):
    """W39 OB5 was told to climb to its current Y46, then actually climbed to Y48."""
    world = _MockMineWorld(start_pos=(41029.7, float(height), -19128.5), surface_y=66, dimension="overworld")
    with BotSession("tok", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        engine.collar_ceiling_y = 66
        if recorded_shaft:
            collar = engine._init_collar((41032, 58, -19121), target_y=16, geofence=None, viable_dirs=["west"])
            tip = (41032, 50, -19129)
            engine._create_node(
                kind="switchback", anchor=tip, parent_id=collar.node_id,
                edge_from_parent=ShaftEdge("stair_down", "north", [collar.anchor, tip]),
                branches=[BranchSpec("stair_down", "north", 26)],
            )
            monkeypatch.setattr(engine, "_resume_shaft_tip", Mock(return_value=(False, "cannot_reach_nearest_node")))
        reached_anchor_check = Mock(side_effect=lambda pos, **_: (pos, [], {"stop_reason": "anchor_checked"}))
        monkeypatch.setattr(engine, "_ensure_solid_collar_anchor", reached_anchor_check)

        result = engine.run(target="iron", target_y=16, max_duration_s=12)
        if height < 48:
            assert result["stop_reason"] == "needs_surface_climb"
            assert "y>=48" in result["message"]
            reached_anchor_check.assert_not_called()
        else:
            assert result["stop_reason"] == "anchor_checked"
            reached_anchor_check.assert_called_once()
        if not recorded_shaft and height == 48:
            climb = engine.run(action="climb_out", max_duration_s=12)
            assert climb["stop_reason"] == "climb_target_reached"
            assert climb["climb"]["minimum_y"] == climb["climb"]["end_y"] == height
    assert not world.dig_log


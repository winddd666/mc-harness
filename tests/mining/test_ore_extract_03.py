from tests.mining._common import *  # noqa: F401,F403
from tests.mining._common import _MockMineWorld, _fake_shaft_engine, _MiningClock


@pytest.mark.parametrize("terrain", ["open", "covered", "unobserved"])
def test_climb_receipt_requires_ground_and_open_column_to_confirm_the_surface(terrain) -> None:
    pos = [0.5, 60.0, 0.5]
    world = _MockMineWorld(start_pos=tuple(pos), surface_y=60, dimension="overworld")
    world.blocks[(0, 59, 0)] = "grass_block"
    if terrain == "covered":
        world.blocks[(0, 66, 0)] = "stone"

    def handler(request):
        if terrain == "unobserved" and request.url.path.endswith("/get_block"):
            if json.loads(request.content)["pos"] == [0, 66, 0]:
                return httpx.Response(200, json={"ok": False, "error": {"code": "chunk_not_loaded"}})
        return world.handler(request)

    with BotSession("tok", bot_username="ClimbSurfaceEvidence", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.collar_ceiling_y = 60
        result = engine.run(action="climb_out", max_duration_s=10)

    assert result["ok"] and result["climb"]["reached"]
    assert result["climb"]["recorded_collar_height_reached"] is True
    assert result["climb"]["climbed"] == 0 and result["pos_before"] == result["pos_after"] == pos
    if terrain == "open":
        assert result["stop_reason"] == "surface_reached" and result["climb"]["surface_confirmed"] is True
        assert result["surface_evidence"]["floor"] == "grass_block"
    else:
        assert result["stop_reason"] == "climb_target_reached" and result["climb"]["surface_confirmed"] is False
        assert "surface_evidence" not in result


@pytest.mark.parametrize("upward", [False, True])
@pytest.mark.parametrize("landing_state", ["dry", "wet", "airborne"])
def test_dfs_return_stops_after_losing_a_dry_landing(monkeypatch, upward, landing_state) -> None:
    start, target = (0, 24, 0), (1, 24 + (1 if upward else -1), 0)
    world = _MockMineWorld(start_pos=(0.5, 24.0, 0.5), surface_y=64)
    for x, y, z in (start, target):
        world.blocks[x, y, z] = world.blocks[x, y + 1, z] = "air"
    moves = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"control", "move_to"}:
            moves.append(endpoint)
            if landing_state != "dry":
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
            world.pos[:] = [target[0] + 0.5, float(target[1]), target[2] + 0.5]
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(world.pos)}})
        response = world.handler(request)
        if endpoint == "status" and moves and landing_state != "dry":
            data = response.json()
            data["result"]["in_water"] = landing_state == "wet"
            data["result"]["on_ground"] = landing_state != "airborne"
            return httpx.Response(200, json=data)
        return response

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="InterruptedRecordedReturn", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=target, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        engine._create_node(
            kind="switchback", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down" if upward else "stair_up", "west", [target, start]),
            branches=[],
        )
        result = engine.run(action="return_collar", max_duration_s=20)

    assert moves == ["control" if upward else "move_to"]
    assert not world.dig_log and not world.place_log
    if landing_state == "dry":
        assert result["stop_reason"] == "returned_to_collar"
    else:
        assert result["stop_reason"] == "not_grounded"
        assert result["pos_after"] == [0.5, 24.0, 0.5]
        assert result["requires_replan"] is True


@pytest.mark.parametrize("route", ["dry", "water", "gap", "low_ceiling", "wrong_landing", "wrong_landing_error"])
def test_dfs_pickup_resumes_from_a_verified_one_block_lower_ledge(monkeypatch, route) -> None:
    origin, ore, landing = (0, -35, 0), (1, -35, 0), (0, -36, 3)
    world = _MockMineWorld(
        start_pos=(0.5, -35.0, 0.5), surface_y=64, simulate_realistic_reach_and_pockets=True,
        inventory_items=[{"name": "iron_pickaxe", "count": 1, "slot": 9, "durability": [190, 250]}],
    )
    for z in range(4):
        for y in range(-36 if z >= 2 else -35, -33):
            world.blocks[(0, y, z)] = "air"
    world.blocks[ore] = "deepslate_diamond_ore"
    world.stuck_pocket_ores.add(ore)
    if route == "water":
        world.blocks[(0, -36, 2)] = "water"
    elif route == "gap":
        world.blocks[(0, -37, 2)] = "air"
    elif route == "low_ceiling":
        world.blocks[(0, -34, 2)] = "deepslate"
    moves = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "move_to":
            target = json.loads(request.content)
            moves.append(tuple(math.floor(target[axis]) for axis in "xyz"))
            if route.startswith("wrong_landing"):
                world.pos[:] = [1.5, -37.0, 0.5]
                if route.endswith("_error"):
                    return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
                return httpx.Response(200, json={"ok": True, "result": {"pos": list(world.pos)}})
        response = world.handler(request)
        if endpoint == "dig" and json.loads(request.content)["pos"] == list(ore):
            entity, = world.entities
            entity["pos"] = [0.5, -36.0, 3.5]
        return response

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="PickUpFromLedge", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.target_y = origin[1]
        result = engine._run_vein_hook(
            origin, target_blocks=("deepslate_diamond_ore",), current_node_id=0, geofence=None, cache={},
        )
        receipt, = engine.drop_receipts.values()
        inventory = bot.inventory()

    assert [pt for pt, _, _ in world.dig_log] == [ore]
    assert not world.place_log
    assert receipt["trigger_ore_pos"] == list(ore)
    if route == "dry":
        assert moves[0] == landing and set(moves[1:]) == {origin}
        assert world.pos == [0.5, -35.0, 0.5]
        assert result["mined_coords"] == [list(ore)] and receipt["reason"] == "picked_up"
        assert sum(item["count"] for item in inventory["items"] if item["name"] == "diamond") == 1
    else:
        assert result["mined_coords"] == [] and world._count("diamond") == 0
        assert moves == ([landing] if route.startswith("wrong_landing") else [])
        assert receipt["reason"] == ("move_failed" if route.startswith("wrong_landing") else "unsafe_route")


@pytest.mark.parametrize("layout", ["dry", "compressed", "wet", "gap", "blocked_exit"])
def test_return_collar_rejoins_just_past_a_furnace_without_dismantling_it(monkeypatch, layout) -> None:
    x, y, z = 354885, 16, 367998
    start, furnace, collar_pos = (x, y, z), (x, y, z + 1), (x, y, z + 5)
    world = _MockMineWorld(start_pos=(x + 0.5, float(y), z + 0.5), surface_y=64)
    for cx, cz in [(x, z + offset) for offset in range(6)] + [(x + 1, z + offset) for offset in range(3)]:
        world.blocks[(cx, y, cz)] = world.blocks[(cx, y + 1, cz)] = "air"
    world.blocks[furnace] = "furnace"
    if layout == "wet":
        world.blocks[(x + 1, y, z + 1)] = "water"
    if layout == "gap":
        world.blocks[(x + 1, y - 1, z + 1)] = "air"
    if layout == "blocked_exit":
        world.blocks[(x, y, z + 3)] = "bedrock"

    def handler(request):
        if request.url.path.endswith("/move_to"):
            goal = json.loads(request.content)
            if world.pos[0] == x + 0.5 and world.pos[2] < z + 1 and goal["x"] == x + 0.5 and goal["z"] >= z + 1:
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="FurnaceDetour", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=collar_pos, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        shaft_route = [collar_pos, start] if layout in {"compressed", "blocked_exit"} else [collar_pos, furnace, start]
        engine._create_node(
            kind="spine", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("branch_leaf", "north", shaft_route), branches=[],
        )
        result = engine.run(action="return_collar", max_duration_s=20)

    assert world.block_at(furnace) == "furnace"
    assert not world.dig_log and not world.place_log and result["dug_during_return"] == 0
    if layout in {"dry", "compressed"}:
        assert result["stop_reason"] == "returned_to_collar" and result["collar_reached"] is True
        assert world.pos == [x + 0.5, float(y), z + 5.5]
        assert (x + 1, y, z + 1) in world.visited_blocks
    else:
        assert result["stop_reason"].startswith(f"backtrack_blocked@{x},{y},{z+1}(feet=furnace,")
        assert world.pos == [x + 0.5, float(y), z + 0.5]
        assert not world.visited_blocks


@pytest.mark.parametrize("ascending", [False, True])
@pytest.mark.parametrize("side_lane", ["dry", "wet", "gap", "low_ceiling"])
def test_return_collar_bypasses_furnace_on_a_recorded_stair(ascending, side_lane) -> None:
    """W42 OB1 encountered a furnace occupying the head of a recorded stair."""
    stair = [(-2855, 123, 9985), (-2856, 122, 9985), (-2857, 121, 9985)]
    if ascending:
        stair.reverse()
    start, blocked, collar_pos = stair
    side = [(x, y, z + 1) for x, y, z in stair]
    furnace = (blocked[0], blocked[1] + 1, blocked[2])
    origin = (start[0] + 0.5, float(start[1]), start[2] + 0.5)
    world = _MockMineWorld(start_pos=origin, surface_y=149, dimension="overworld")
    for x, y, z in (*stair, *side):
        for dy in (0, 1, 2):
            world.blocks[x, y + dy, z] = "air"
    world.blocks[furnace] = "furnace"
    if side_lane == "wet":
        world.blocks[side[1]] = "water"
    if side_lane == "gap":
        x, y, z = side[1]
        world.blocks[x, y - 1, z] = "air"
    if side_lane == "low_ceiling":
        x, y, z = min(side, key=lambda cell: cell[1])
        world.blocks[x, y + 2, z] = "stone"

    with BotSession("tok", bot_username="StairFurnace", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(kind="collar", anchor=collar_pos, parent_id=None,
                                     edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        engine._create_node(
            kind="spine", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "east", stair[::-1]), branches=[],
        )
        result = engine.run(action="return_collar", max_duration_s=20)

    assert world.block_at(furnace) == "furnace"
    assert not world.dig_log and not world.place_log
    if side_lane == "dry":
        assert result["stop_reason"] == "returned_to_collar"
        assert world.visited_blocks == [*side, collar_pos]
    else:
        assert result["stop_reason"].startswith("backtrack_blocked@")
        assert not world.visited_blocks


@pytest.mark.parametrize("target_y", [-54, -26])
def test_explore_after_fluid_abandonment_leaves_ascent_to_explicit_climb(monkeypatch, target_y) -> None:
    route = [(x, -26 - x, 0) for x in range(35)]
    collar_pos, tip = route[0], route[-1]
    origin = [tip[0] + 0.5, float(tip[1]), 0.5]
    world = _MockMineWorld(
        start_pos=tuple(origin), surface_y=64,
        inventory_items=[{"name": "iron_pickaxe", "count": 1, "slot": 9, "durability": [190, 250]}],
    )
    for x, y, z in route:
        for height in range(y, y + 3):
            world.blocks[x, height, z] = "air"
    writes = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"move_to", "control", "dig", "place", "equip"}:
            writes.append(endpoint)
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="DryBelowRetiredShaft", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.target_y = target_y
        engine.collar_ceiling_y = collar_pos[1]
        collar = engine._create_node(kind="collar", anchor=collar_pos, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        engine._create_node(
            kind="switchback", anchor=tip, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "east", route), branches=[],
        )
        engine._force_relocate_on_fluid(geofence=None, deadline=math.inf, min_hp_ref=[20.0], auto_relocations=0)
        assert engine.fluid_abandoned_deep and engine.collar_node_id is None

        result = engine.run(action="explore", target="diamond", target_y=target_y, max_duration_s=20)
        assert result["stop_reason"] == "needs_surface_climb"
        assert result["next_action"] == "climb_out"
        assert result["pos_before"] == result["pos_after"] == origin
        assert world.pos == origin and not writes and not engine.nodes
        assert engine.ledger.saved_shafts[0]["retired"] is True

        retreat = engine.run(action="climb_out", max_duration_s=20)

    assert retreat["stop_reason"] == "climb_target_reached"
    assert retreat["climb"]["method"] == "walk" and retreat["climb"]["attempts"] == 0
    assert retreat["pos_after"][1] == collar_pos[1]
    assert not world.dig_log and not world.place_log


@pytest.mark.parametrize("approach", ["dry", "no_descent", "wet_landing", "rejected"])
def test_blocked_collar_takes_one_verified_dry_side_step(monkeypatch, approach) -> None:
    start, side, ore = (0, 12, 0), (1, 12, 0), (2, 11, 0)
    world = _MockMineWorld(
        start_pos=(0.5, 12.0, 0.5), surface_y=64,
        inventory_items=[{"name": "iron_pickaxe", "count": 1, "slot": 9}],
    )
    for x, y, z in (start, side):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    for x, z in ((0, 1), (0, -1), (-1, 0), (0, 0), (1, -1), (1, 1)):
        world.blocks[(x, 10, z)] = "bedrock"
    world.blocks[(1, 10, 0)] = world.blocks[(1, 9, 0)] = "air"
    if approach == "no_descent":
        world.blocks[(2, 10, 0)] = "bedrock"
    world.blocks[ore] = "diamond_ore"
    approaches = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if endpoint == "find_blocks" and "dirt" in body.get("types", []):
            return httpx.Response(200, json={"ok": True, "result": {"blocks": []}})
        if endpoint == "move_to" and (body.get("x"), body.get("y"), body.get("z")) == (1.5, 12.0, 0.5):
            approaches.append(side)
            if approach == "rejected":
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        response = world.handler(request)
        if approach == "wet_landing" and endpoint == "status" and world.pos == [1.5, 12.0, 0.5]:
            status = response.json()
            status["result"]["in_water"] = True
            return httpx.Response(200, json=status)
        return response

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="DryCollarSidestep", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        result = engine.run(target="diamond", target_y=-54, goal_count=1, max_duration_s=20, strategy="radar")

    assert approaches == ([] if approach == "no_descent" else [side])
    if approach == "dry":
        assert result["stop_reason"] == "quota_reached" and result["target_gained"] == world._count("diamond") == 1
        assert world.visited_blocks[:2] == [side, ore]
        assert engine.nodes[engine.collar_node_id].anchor == side
    else:
        assert result["stop_reason"] == "no_viable_collar_direction"
        assert engine.collar_node_id is None and not world.dig_log and not world.place_log
        assert result["pos_after"] == list(side if approach == "wet_landing" else start)


@pytest.mark.parametrize("route", ["dry", "gap", "wet_landing", "no_descent"])
def test_nether_collar_can_cross_two_supported_cells_to_a_dry_descent(monkeypatch, route) -> None:
    start, side, landing, ore = (0, 64, 0), (1, 64, 0), (2, 64, 0), (3, 63, 0)
    world = _MockMineWorld(start_pos=(0.5, 64.0, 0.5), surface_y=70, dimension="the_nether")
    for x, y, z in (start, side, landing):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
        world.blocks[(x, y - 1, z)] = "netherrack"
    for x, z in ((0, 1), (0, -1), (-1, 0), (0, 0), (1, -1), (1, 1), (2, -1), (2, 1)):
        world.blocks[(x, 62, z)] = "bedrock"
    for x in (1, 2):
        world.blocks[(x, 62, 0)] = world.blocks[(x, 61, 0)] = "air"
    if route == "gap":
        world.blocks[(1, 63, 0)] = "air"
    if route == "no_descent":
        world.blocks[(3, 62, 0)] = "bedrock"
    world.blocks[ore] = "nether_gold_ore"
    monkeypatch.setattr(world, "_drop_name_for", lambda name: "gold_nugget" if name == "nether_gold_ore" else name)
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    approaches = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if endpoint == "find_blocks" and "dirt" in body.get("types", []):
            return httpx.Response(200, json={"ok": True, "result": {"blocks": []}})
        if endpoint == "move_to" and body.get("y") == 64:
            approaches.append(tuple(math.floor(body[axis]) for axis in "xyz"))
            assert body["range"] <= 0.3
        response = world.handler(request)
        if route == "wet_landing" and endpoint == "status" and world.pos == [2.5, 64.0, 0.5]:
            status = response.json()
            status["result"]["in_water"] = True
            return httpx.Response(200, json=status)
        return response

    with BotSession("tok", bot_username="NetherCollarPlatform", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        result = engine.run(target="gold", target_y=34, goal_count=1, max_duration_s=20, strategy="radar")

    assert approaches == ([landing] if route in {"dry", "wet_landing"} else [])
    if route == "dry":
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("gold_nugget") == 1
        assert engine.nodes[engine.collar_node_id].anchor == landing
    else:
        assert result["stop_reason"] == "no_viable_collar_direction"
        assert engine.collar_node_id is None and not world.dig_log and not world.place_log
        if route == "no_descent":
            assert result["suggested_recovery_pos"] == [1.5, 64, 0.5]
            assert "range=0.3" in result["message"]


@pytest.mark.parametrize("floor", ["stone", "water", "air"])
@pytest.mark.parametrize("strategy", ["radar", "fishbone"])
def test_blocked_shallow_spine_rejoins_from_a_dry_ledge(monkeypatch, floor, strategy) -> None:
    from mc_agent.skills.mining_dfs import BranchSpec

    start, spine_anchor, collar_anchor = (3, 88, 2), (1, 89, 0), (-14, 103, 0)
    ore = (3, 86, 4)
    world = _MockMineWorld(start_pos=(3.4, 88.0, 2.6), surface_y=103)
    for x, y, z in (start, spine_anchor):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[(3, 87, 2)] = floor
    world.blocks[ore] = "iron_ore"
    for x, z in ((2, 2), (4, 2), (3, 1)):
        world.blocks[(x, 86, z)] = "bedrock"
    rejected = []

    def handler(request):
        if request.url.path.endswith("/move_to"):
            args = json.loads(request.content)
            target = tuple(math.floor(args[axis]) for axis in "xyz")
            if target == spine_anchor:
                rejected.append(target)
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("tok", bot_username="ShallowSpineRejoin", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=collar_anchor, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id, engine.collar_ceiling_y = collar.node_id, collar_anchor[1]
        saved_edge = ShaftEdge("stair_down", "east", [collar_anchor, spine_anchor])
        spine = engine._create_node(
            kind="spine", anchor=spine_anchor, parent_id=collar.node_id, edge_from_parent=saved_edge,
            branches=[BranchSpec("spine_forward", "east", 7)],
        )
        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20, strategy=strategy)

    assert rejected == [spine_anchor]
    if floor == "stone":
        assert result["stop_reason"] == "quota_reached" and result["target_gained"] == world._count("raw_iron") == 1
        assert result["pos_after"][1] == ore[1]
        assert engine.nodes[engine.collar_node_id].anchor == start
        archived = next(shaft for shaft in engine.ledger.saved_shafts if shaft["collar_anchor"] == list(collar_anchor))
        assert not archived["retired"]
    else:
        assert result["stop_reason"] == "cannot_reach_nearest_node" and engine.active_node_id == spine.node_id
        assert engine.nodes[engine.collar_node_id] is collar and spine.edge_from_parent is saved_edge
        assert not world.dig_log and not world.place_log and not world.visited_blocks


@pytest.mark.parametrize("strategy", ["radar", "v5"])
@pytest.mark.parametrize(("target_y", "root", "wet_approach"), [
    (-54, False, False), (-54, True, False), (11, False, False), (-54, False, True),
])
def test_unseen_deeper_ore_redirects_an_existing_spine(monkeypatch, strategy, target_y, root, wet_approach) -> None:
    import mc_agent.skills.mining_dfs as mining

    clock = _MiningClock()
    monkeypatch.setattr(mining.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(mining.time, "sleep", clock.sleep)
    old_tip = (0, 11, 0)
    world = _MockMineWorld(
        start_pos=(0.5, 11.0, 0.5), surface_y=67,
        inventory_items=[{"name": "diamond_pickaxe", "count": 1, "slot": 9}],
    )
    for x, y, z in (old_tip, (0, 12, -1)):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    if wet_approach:
        world.blocks[(0, 9, 1)] = "water"

    def handler(request):
        if request.url.path.endswith("/dig"):
            clock.now += 0.55
        return world.handler(request)

    with BotSession("tok", bot_username="UnseenDeepOre", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine.target_y = 16
        collar = None if root else engine._create_node(
            kind="collar", anchor=(0, 12, -1), parent_id=None, edge_from_parent=None, branches=[],
        )
        old_edge = None if root else ShaftEdge("stair_down", "south", [collar.anchor, old_tip])
        branch = mining.BranchSpec("spine_forward", "south", 4)
        spine = engine._create_node(
            kind="spine", anchor=old_tip, parent_id=collar.node_id if collar else None,
            edge_from_parent=old_edge, branches=[mining.BranchSpec("branch_leaf", "east", 8), branch],
        )
        collar = collar or spine
        engine.collar_node_id, engine.collar_ceiling_y = collar.node_id, 67
        args = dict(target="diamond", target_y=target_y, goal_count=1, max_duration_s=14, strategy=strategy)
        first = engine.run(**args)
        second = engine.run(**args)

    assert first["stop_reason"] == second["stop_reason"] == "time_slice_progress"
    assert first["target_gained"] == second["target_gained"] == 0
    assert not engine.radar_targets
    assert engine.collar_node_id == collar.node_id and spine.edge_from_parent is old_edge
    if wet_approach:
        assert (0, 10, 1) not in world.visited_blocks
        assert second["pos_after"][1] < old_tip[1]
    elif target_y < old_tip[1]:
        assert world.visited_blocks[0] == (0, 10, 1)
        assert second["pos_after"][1] < first["pos_after"][1] < old_tip[1]
        assert branch.status == "pending"
    else:
        assert world.visited_blocks[0] == (1, 11, 0)
        assert first["pos_after"][1] == second["pos_after"][1] == old_tip[1]


def test_corridor_ore_retry_stops_without_the_required_main_hand_pickaxe() -> None:
    ore = (1, 20, 0)
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=64, inventory_items=[
        {"name": "stone_pickaxe", "count": 1, "slot": 41},
        {"name": "iron_pickaxe", "count": 1, "slot": 44},
    ])
    world.offhand = {"name": "shield", "count": 1, "slot": 45}
    world.blocks[ore] = "diamond_ore"
    digs = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "dig":
            digs.append(tuple(json.loads(request.content)["pos"]))
            if len(digs) == 1:
                world.held = dict(world.items[0])
                return httpx.Response(200, json={"ok": False, "error": {"code": "invalid_tool"}})
        if endpoint == "equip" and digs:
            return httpx.Response(200, json={"ok": False, "error": {"code": "missing_item"}})
        return world.handler(request)

    with BotSession("tok", bot_username="UnconfirmedCorridorPickaxe", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        ok, reason, _, _ = engine._dig_cell_safely(ore, collect_rock=True, parent_node_id=0, cache={})

    assert not ok and reason == "insufficient_pickaxe_tier"
    assert digs == [ore] and world.block_at(ore) == "diamond_ore"
    assert world.held["name"] == "stone_pickaxe" and world.offhand["name"] == "shield"


@pytest.mark.parametrize("floor", ["stone", "water", "air"])
@pytest.mark.parametrize(("start", "spine_y", "old_target_y"), [((5, 14, 0), 16, 16), ((-8, -24, 0), -21, -54)])
def test_diamond_explore_resumes_below_an_unreachable_spine(monkeypatch, floor, start, spine_y, old_target_y) -> None:
    from mc_agent.skills.mining_dfs import BranchSpec

    spine_anchor = (0, spine_y, 0)
    world = _MockMineWorld(
        start_pos=(start[0] + 0.4, float(start[1]), 0.5), surface_y=63,
        inventory_items=[{"name": "iron_pickaxe", "count": 1, "slot": 9}],
    )
    for x, y, z in (start, spine_anchor):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[(start[0], start[1] - 1, 0)] = floor
    world.blocks[(start[0], start[1] - 1, -1)] = "diamond_ore"
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)

    rejected_moves = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/move_to"):
            move = json.loads(request.content)
            if move.get("y") == spine_anchor[1]:
                rejected_moves.append((move["x"], move["y"], move["z"]))
                return httpx.Response(200, json={
                    "ok": False, "error": {"code": "path_not_found", "message": "blocked"},
                })
        return world.handler(request)

    with BotSession("tok", bot_username="ContinueBelowSpine", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(
            kind="collar", anchor=(0, 63, -47), parent_id=None, edge_from_parent=None, branches=[],
        )
        engine.collar_node_id = collar.node_id
        engine.collar_ceiling_y = collar.anchor[1]
        spine = engine._create_node(
            kind="spine", anchor=spine_anchor, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", [collar.anchor, spine_anchor]),
            branches=[BranchSpec("spine_forward", "east", 5), BranchSpec("branch_leaf", "north", 6)],
        )
        engine.target_y = old_target_y
        result = engine.run(target="diamond", target_y=-54, goal_count=1, max_duration_s=20, strategy="radar")

    assert rejected_moves == [(0.5, float(spine_y), 0.5)]
    assert result["pos_after"][1] <= start[1]
    if floor == "stone":
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("diamond") == 1
        assert engine.nodes[engine.collar_node_id].anchor == start
        saved = next(shaft for shaft in engine.ledger.saved_shafts if shaft["collar_anchor"] == list(collar.anchor))
        assert not saved["retired"]
        assert engine.collar_ceiling_y == collar.anchor[1]
    else:
        assert result["stop_reason"] == "needs_surface_climb"
        assert result["rejoin_error"] == "cannot_reach_nearest_node"
        assert engine.nodes[engine.active_node_id] is spine
        assert engine.nodes[engine.collar_node_id] is collar
        assert not world.dig_log and not world.place_log and not world.visited_blocks


@pytest.mark.parametrize("from_archive", [False, True])
def test_explore_rejoins_a_sidestep_between_saved_waypoints(monkeypatch, from_archive) -> None:
    import mc_agent.skills.mining_dfs as mining

    clock = _MiningClock()
    monkeypatch.setattr(mining.time, "monotonic", clock.monotonic)
    sidestep_start = (0, -23, 87)
    mid_sidestep = (1, -23, 87)
    sidestep_end = (3, -23, 87)
    tip_anchor = (3, -54, 118)
    world = _MockMineWorld(
        start_pos=(1.5, -23, 87.5), surface_y=64,
        inventory_items=[{"name": "iron_pickaxe", "count": 1, "slot": 9}],
    )
    with BotSession("tok", bot_username="ResumeSidestep", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=(0, 64, 0), parent_id=None,
                                     edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        stair = engine._create_node(
            kind="switchback", anchor=sidestep_start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", [collar.anchor, sidestep_start]),
            branches=[],
        )
        turn = engine._create_node(
            kind="switchback", anchor=sidestep_end, parent_id=stair.node_id,
            edge_from_parent=ShaftEdge("offset_sidestep", "east", [sidestep_start, sidestep_end]),
            branches=[],
        )
        tip = engine._create_node(
            kind="spine", anchor=tip_anchor, parent_id=turn.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", [sidestep_end, tip_anchor]),
            branches=[mining.BranchSpec("spine_forward", "east", 4)],
        )
        engine.target_y = -54
        if from_archive:
            engine._archive_current_shaft_to_ledger()
            engine._clear_active_tree_only()
        walked = []

        def walk(waypoints, **kwargs):
            walked.append(waypoints)
            x, y, z = waypoints[-1]
            world.pos = [x + 0.5, y, z + 0.5]
            engine.bot.status()
            if waypoints[-1] == tip_anchor:
                clock.now = engine._deadline
                return False, "walk_time_slice"
            return True, None

        def open_new_collar(*args, **kwargs):
            pytest.fail("opened a new collar while standing on a saved sidestep")

        monkeypatch.setattr(engine, "_walk_waypoints", walk)
        monkeypatch.setattr(engine, "_ensure_solid_collar_anchor", open_new_collar)
        result = engine.run(target="diamond", target_y=-54, max_duration_s=32)

    assert walked == [[mid_sidestep, sidestep_end], [sidestep_end, tip_anchor]]
    assert result["stop_reason"] == "time_slice_progress"
    assert result["pos_after"][1] == -54
    assert engine.collar_node_id == collar.node_id
    assert engine.active_node_id == tip.node_id
    assert not world.dig_log


def test_exhausted_transit_node_uses_its_deeper_pending_branch_before_ascending(monkeypatch) -> None:
    from mc_agent.skills.mining_dfs import BranchSpec, DIRECTIONS

    world = _MockMineWorld(start_pos=(0.5, 28.0, 0.5), surface_y=64)
    route = [(0, 28, 0), (1, 27, 0), (2, 26, 0)]
    for x, y, z in route:
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[(3, 25, 0)] = "iron_ore"
    with BotSession("tok", bot_username="DeeperPendingBranch", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=(0, 64, -36), parent_id=None,
                                     edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        engine.collar_ceiling_y = collar.anchor[1]
        transit = engine._create_node(
            kind="switchback", anchor=route[0], parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", [collar.anchor, route[0]]),
            branches=[BranchSpec("stair_down", d, 46, status="completed") for d in DIRECTIONS],
        )
        engine._create_node(
            kind="switchback", anchor=route[-1], parent_id=transit.node_id,
            edge_from_parent=ShaftEdge("stair_down", "east", route),
            branches=[BranchSpec("stair_down", "east", 46, branch_target_y=-20)],
        )
        engine.active_node_id = transit.node_id
        walk = engine._walk_waypoints

        def walk_at_depth(points, *, reverse=False, **kwargs):
            assert not reverse, "ascended despite a deeper pending branch"
            return walk(points, **kwargs)

        monkeypatch.setattr(engine, "_walk_waypoints", walk_at_depth)
        result = engine.run(target="iron", target_y=-20, goal_count=1, max_duration_s=15)

    assert result["stop_reason"] == "quota_reached"
    assert result["pos_after"][1] <= 26
    assert engine.collar_node_id == collar.node_id


@pytest.mark.parametrize(("budget", "retry_budget"), [(32.0, 47), (90.0, None)])
def test_nested_http_timeout_stops_the_action_and_restores_shared_sessions(monkeypatch, budget, retry_budget) -> None:
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=20)
    calls: list[str] = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/dig"):
            raise httpx.ReadTimeout("offline simulated stalled dig", request=request)
        return world.handler(request)

    with BotSession("tok", bot_username="TimedHTTP", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        eng = skills.mining_dfs

        def stalled(**kwargs):
            eng.bot.status()
            eng.skills.bot.call("dig", {"pos": [1, 20, 0]})

        monkeypatch.setattr(eng, "_run", stalled)
        result = eng.run(max_duration_s=budget)
        assert eng.bot is bot and eng.skills is skills and skills.bot is bot
        assert bot._recovering_quarantine is False
    assert result["stop_reason"] == "time_slice"
    assert result["ok"] is False and result["requires_replan"] is True
    assert "原地用相同参数重试" in result["message"]
    next_steps = result["suggested_next"]
    assert "安全站位" in next_steps["if_blocked"]
    assert next_steps.get("retry_with") == ({"max_duration_s": retry_budget} if retry_budget else None)
    assert [p.rsplit("/", 1)[-1] for p in calls] == ["status", "dig", "status", "stop"]


def test_partial_slice_success_reports_goal_unmet_without_claiming_ore(monkeypatch) -> None:
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=20)
    with BotSession("tok", bot_username="PartialGoal", transport=httpx.MockTransport(world.handler)) as bot:
        eng = MacroSkills(bot).mining_dfs

        def partial_edge(**kwargs):
            return {"steps_done": 0, "stop_reason": "time_slice", "breaches_sealed": 0,
                    "catch_placed": 0, "deferred_added": 0, "mined_ores": [],
                    "waypoints": [(0, 20, 0)], "end_anchor": [0, 20, 0]}

        monkeypatch.setattr(eng, "_dig_stair_down_edge", partial_edge)
        result = eng.run(target="iron", goal_count=4, target_y=16, max_duration_s=5.0)
    assert result["ok"] is True
    assert result["stop_reason"] == "time_slice_progress"
    assert result["goal_met"] is False
    assert result["target_gained"] == 0


@pytest.mark.parametrize(("dimension", "expected_dimension", "available"), [
    ("minecraft:the_nether", "the_nether", {"ancient_debris": 15, "quartz": 48, "gold": 64}),
    ("world_the_end", "the_end", {}),
])
def test_dfs_rejects_diamond_outside_overworld_before_scanning_or_digging(
    dimension, expected_dimension, available,
) -> None:
    world = _MockMineWorld(start_pos=(0.5, 52.0, 0.5), surface_y=64, dimension=dimension)
    endpoints = []

    def handler(request):
        endpoints.append(request.url.path.rsplit("/", 1)[-1])
        return world.handler(request)

    with BotSession("tok", bot_username="BadDimensionOre", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        result = skills.mine_dfs(target="diamond", target_y=15, max_duration_s=60)
        assert skills.mining_dfs.target_y == 16

    assert result["stop_reason"] == "bad_target_for_dimension"
    assert result["ok"] is False and result["requires_replan"] is True
    assert result["dimension"] == expected_dimension
    assert result["allowed_dimensions"] == ["overworld"]
    assert result["available_targets"] == available
    assert result["tree"]["node_count"] == 0
    assert endpoints == ["status"]


def test_dfs_rejects_negative_nether_target_y_before_starting_the_slice() -> None:
    world = _MockMineWorld(start_pos=(1856.5, 65.0, 1805.6), surface_y=65, dimension="the_nether")
    endpoints = []

    def handler(request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        endpoints.append(endpoint)
        if endpoint != "status":
            pytest.fail(f"Started work for an invalid Nether depth: {endpoint}")
        return world.handler(request)

    with BotSession("tok", bot_username="BadNetherDepth", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        result = skills.mine_dfs(target="gold", target_y=-50, goal_count=10, max_duration_s=32)
        assert skills.mining_dfs.target_y == 16

    assert result["stop_reason"] == "bad_target_y_for_dimension"
    assert result["ok"] is False and result["requires_replan"] is True
    assert result["dimension"] == "the_nether"
    assert result["target_y"] == -50
    assert result["minimum_y"] == 0
    assert result["suggested_target_y"] == 64
    assert result["tree"]["node_count"] == 0
    assert endpoints == ["status"]


import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec
from tests.mining._common import _MiningClock, _MockMineWorld


@pytest.mark.parametrize("landing", ["dry", "wet", "hurt", "still_airborne"])
def test_descent_confirms_arrival_on_the_recovery_status(monkeypatch, landing):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    start, first_step, second_step = (0, 16, 0), (1, 15, 0), (2, 14, 0)
    world = _MockMineWorld(start_pos=(0.5, 16.0, 0.5), surface_y=64)
    world.blocks[start] = world.blocks[(0, 17, 0)] = "air"
    requested_steps = []
    landing_reads = 0

    def handler(request):
        nonlocal landing_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "move_to":
            body = json.loads(request.content)
            requested_steps.append(tuple(math.floor(body[axis]) for axis in "xyz"))
        response = world.handler(request)
        if endpoint == "status" and requested_steps == [first_step]:
            landing_reads += 1
            state = response.json()
            status = state["result"]
            if landing_reads <= 6 or landing == "still_airborne":
                status["on_ground"] = False
                status["pos"][1] = 15.1
            elif landing == "wet":
                status["in_water"] = True
            elif landing == "hurt":
                status["health"] = 19.0
            return httpx.Response(200, json=state)
        return response

    with BotSession("tok", bot_username="LateDescentLanding", transport=httpx.MockTransport(handler)) as bot:
        result = MacroSkills(bot).mining_dfs._dig_stair_down_edge(
            direction="east", max_steps=2, target_y=14, target_blocks=("iron_ore",),
            parent_node_id=0, geofence=None, deadline=math.inf, min_hp_ref=[20.0],
        )

    if landing == "dry":
        assert requested_steps == [first_step, second_step]
        assert result["steps_done"] == 2
        assert result["waypoints"] == [start, second_step]
    else:
        assert requested_steps == [first_step]
        assert not any(point[0] == 2 for point, _, _ in world.dig_log)
        assert result["steps_done"] == 0
        assert result["waypoints"] == [start]
        assert result["stop_reason"] == ("hurt" if landing == "hurt" else "movement_not_confirmed")


@pytest.mark.parametrize(
    "stance, expected_reason",
    [
        ({"in_water": True}, "unsafe_stance"),
        ({"on_ground": False}, "unsafe_stance"),
        ({"health": 19.0}, "hurt"),
        ({"ready": False}, "not_ready"),
        ({"pos": [1.5, 23.0, 1.5]}, "unsafe_stance"),
    ],
)
def test_descent_checks_current_footing_after_excavation(monkeypatch, stance, expected_reason):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    start, confirmed, next_step = (0, 24, 0), (1, 23, 0), (2, 22, 0)
    world = _MockMineWorld(start_pos=(0.5, 24.0, 0.5), surface_y=64)
    world.blocks[start] = world.blocks[(0, 25, 0)] = "air"
    disturbed = False
    later_actions = []

    def handler(request):
        nonlocal disturbed
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if disturbed and endpoint in {"move_to", "look", "control", "dig", "place"}:
            later_actions.append(endpoint)
        response = world.handler(request)
        if endpoint == "dig" and tuple(json.loads(request.content)["pos"]) == next_step:
            disturbed = True
            if "pos" in stance:
                world.pos[:] = stance["pos"]
        if endpoint == "status" and disturbed:
            body = response.json()
            body["result"].update(stance)
            return httpx.Response(200, json=body)
        return response

    with BotSession("tok", bot_username="DescentLostFooting", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine._init_collar(start, target_y=16, geofence=None, viable_dirs=["east"])
        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20, strategy="fishbone")

    assert disturbed and not later_actions
    assert result["stop_reason"] == expected_reason
    assert result["pos_after"] == stance.get("pos", [1.5, 23.0, 0.5])
    tip = engine.nodes[engine.active_node_id]
    assert tip.anchor == confirmed
    assert tip.edge_from_parent.waypoints == [start, confirmed]
    assert next_step not in engine.known_corridor_positions


@pytest.mark.parametrize("recovery", ["dry", "settles", "still_airborne", "lands_wet", "missing_support", "hurt"])
def test_descent_rejoins_before_digging_an_occupied_floor(monkeypatch, recovery):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    start, first_step = (0, 45, 0), (1, 44, 0)
    next_face, next_floor = (2, 44, 0), (2, 43, 0)
    displaced_pos = [2.5, 44.0, 0.5]
    world = _MockMineWorld(start_pos=(0.5, 45.0, 0.5), surface_y=64)
    world.blocks[start] = world.blocks[(0, 46, 0)] = "air"
    if recovery in {"dry", "settles"}:
        world.blocks[next_floor] = "iron_ore"
    shifted = False
    stance_reads = 0
    later_actions = []

    def handler(request):
        nonlocal shifted, stance_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if shifted and endpoint in {"dig", "place", "look", "control", "move_to"}:
            later_actions.append((endpoint, json.loads(request.content)))
        response = world.handler(request)
        if endpoint == "dig" and tuple(json.loads(request.content)["pos"]) == next_face:
            shifted = True
            world.pos[:] = displaced_pos
            if recovery == "missing_support":
                world.blocks[(1, 43, 0)] = "air"
        if shifted and endpoint == "status" and not later_actions:
            stance_reads += 1
            body = response.json()
            status = body["result"]
            if recovery == "hurt":
                status["health"] = 19.0
            elif recovery == "still_airborne" or (recovery in {"settles", "lands_wet"} and stance_reads == 1):
                status.update(pos=[2.5, 44.2, 0.5], on_ground=False)
            elif recovery == "lands_wet":
                status["in_water"] = True
            return httpx.Response(200, json=body)
        return response

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine._init_collar(start, target_y=16, geofence=None, viable_dirs=["east"])
        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20, strategy="fishbone")

    assert shifted
    tip = engine.nodes[engine.active_node_id]
    if recovery in {"dry", "settles"}:
        assert [endpoint for endpoint, _ in later_actions] == ["move_to", "dig", "move_to"]
        assert [later_actions[0][1][axis] for axis in "xyz"] == [1.5, 44.0, 0.5]
        assert later_actions[1][1]["pos"] == list(next_floor)
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("raw_iron") == 1
        assert tip.edge_from_parent.waypoints == [start, next_floor]
    else:
        assert not later_actions and world.block_at(next_floor) == "stone"
        assert result["stop_reason"] == ("hurt" if recovery == "hurt" else "unsafe_stance")
        assert result["pos_after"] == ([2.5, 44.2, 0.5] if recovery == "still_airborne" else displaced_pos)
        assert tip.anchor == first_step and tip.edge_from_parent.waypoints == [start, first_step]


@pytest.mark.parametrize(
    "support, airborne", [("stone", False), ("stone", True), ("air", False), ("water", False), ("water", True)],
)
def test_descent_confirms_an_early_arrival_only_on_dry_support(monkeypatch, support, airborne):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    start, first_step, next_step = (0, 45, 0), (1, 44, 0), (2, 43, 0)
    world = _MockMineWorld(start_pos=(0.5, 45.0, 0.5), surface_y=64)
    world.blocks[start] = world.blocks[(0, 46, 0)] = "air"
    arrived = False
    landing_reads = 0
    moves = []

    def handler(request):
        nonlocal arrived, landing_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if endpoint == "move_to":
            moves.append(tuple(math.floor(body[axis]) for axis in "xyz"))
        response = world.handler(request)
        if endpoint == "dig" and tuple(body["pos"]) == first_step:
            arrived = True
            world.pos[:] = [1.5, 44.0, 0.5]
            world.blocks[(1, 43, 0)] = support
            world.blocks[next_step] = "iron_ore"
        if endpoint == "status" and arrived and not moves:
            landing_reads += 1
            if airborne and landing_reads == 1:
                payload = response.json()
                payload["result"].update(pos=[1.5, 44.4, 0.5], on_ground=False)
                return httpx.Response(200, json=payload)
        return response

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine._init_collar(start, target_y=16, geofence=None, viable_dirs=["east"])
        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20, strategy="fishbone")

    assert arrived and first_step not in moves
    if support == "stone":
        assert moves[0] == next_step
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == world._count("raw_iron") == 1
        tip = engine.nodes[engine.active_node_id]
        assert tip.edge_from_parent.waypoints == [start, next_step]
        assert first_step in engine.known_corridor_positions
    else:
        assert not moves and not any(point[0] == 2 for point, _, _ in world.dig_log)
        assert result["stop_reason"] == "movement_not_confirmed"
        assert first_step not in engine.known_corridor_positions


@pytest.mark.parametrize("arrived", [False, True])
def test_excavated_descent_stops_on_damage_observed_after_move(monkeypatch, arrived):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    start, step = (0, 24, 0), (1, 23, 0)
    world = _MockMineWorld(start_pos=(0.5, 24.0, 0.5), surface_y=64)
    world.blocks[start] = world.blocks[(0, 25, 0)] = "air"
    moved = False
    later_actions = []

    def handler(request):
        nonlocal moved
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if moved and endpoint in {"move_to", "control", "look", "dig", "place"}:
            later_actions.append(endpoint)
        if endpoint == "move_to":
            body = json.loads(request.content)
            if tuple(math.floor(body[axis]) for axis in "xyz") == step:
                moved = True
                if not arrived:
                    return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        response = world.handler(request)
        if moved and endpoint == "status":
            body = response.json()
            body["result"]["health"] = 19.0
            return httpx.Response(200, json=body)
        return response

    with BotSession("tok", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        engine._init_collar(start, target_y=16, geofence=None, viable_dirs=["east"])
        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20, strategy="fishbone")

    assert moved and not later_actions
    assert result["stop_reason"] == "hurt"
    assert result["pos_after"] == ([1.5, 23.0, 0.5] if arrived else [0.5, 24.0, 0.5])
    assert step not in engine.known_corridor_positions


@pytest.mark.parametrize("landing", ["settled", "at_start", "still_airborne", "falling", "hurt", "wet", "moved"])
def test_excavated_step_waits_for_a_small_dry_hop(monkeypatch, landing):
    """Replay a W39-sized hop between excavation and the next movement."""
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", clock.sleep)
    start, step = (0, 64, 0), (1, 63, 0)
    world = _MockMineWorld(start_pos=(0.5, 64.1, 0.5), surface_y=80)
    world.blocks[start] = world.blocks[(0, 65, 0)] = "air"
    disturbed = landing == "at_start"
    airborne_reads = 0
    actions = []

    def handler(request):
        nonlocal disturbed, airborne_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if disturbed and endpoint in {"dig", "place", "move_to", "control", "look"}:
            actions.append(endpoint)
        if endpoint == "dig" and tuple(json.loads(request.content)["pos"]) == step:
            disturbed = True
        reply = world.handler(request)
        if endpoint != "status" or not disturbed or actions:
            return reply
        body = reply.json()
        status = body["result"]
        airborne_reads += 1
        if landing == "at_start" and airborne_reads == 1:
            status.update(pos=[0.5, 64.8, 0.5], on_ground=False)
        elif airborne_reads == 1 or landing == "still_airborne":
            status.update(pos=[0.5, 65.2, 0.5], on_ground=False)
        elif landing == "falling":
            status.update(pos=[0.5, 62.4, 0.5], on_ground=False)
        elif landing == "hurt":
            status.update(health=19.0, on_ground=False)
        elif landing == "wet":
            status.update(in_water=True, on_ground=False)
        elif landing == "moved":
            status.update(pos=[1.5, 64.0, 0.5])
        return httpx.Response(200, json=body)

    with BotSession("tok", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs

        def descend_one_step(*, deadline, **kwargs):
            return engine._dig_stair_down_edge(
                direction="east", max_steps=1, target_y=63, target_blocks=("iron_ore",),
                parent_node_id=0, geofence=None, deadline=deadline, min_hp_ref=[20.0],
            )

        monkeypatch.setattr(engine, "_run", descend_one_step)
        result = engine.run(target="iron", target_y=63, goal_count=1, max_duration_s=12, strategy="fishbone")

    assert disturbed
    if landing in {"settled", "at_start"}:
        assert "move_to" in actions
        assert airborne_reads == 2
        assert step in engine.known_corridor_positions
    else:
        assert not actions
        assert step not in engine.known_corridor_positions
        assert result["stop_reason"] == ("hurt" if landing == "hurt" else "unsafe_stance")
        assert airborne_reads == (4 if landing == "still_airborne" else 2)


@pytest.mark.parametrize("landing", ["recorded", "still_airborne", "displaced"])
def test_descent_starts_from_recorded_floor_after_apex_crosses_a_level(monkeypatch, landing):
    start, step = (0, 63, 0), (1, 62, 0)
    world = _MockMineWorld(start_pos=(0.5, 63.0, 0.5), surface_y=80, dimension="overworld")
    world.blocks[start] = world.blocks[(0, 64, 0)] = "air"
    world.blocks[(0, 63, -1)] = world.blocks[(0, 64, -1)] = "air"
    samples = 0
    movement_and_digs = []

    def handler(request):
        nonlocal samples
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if samples and endpoint in {"dig", "place", "move_to", "control"}:
            movement_and_digs.append(endpoint)
        response = world.handler(request)
        if endpoint == "move_to" and world.pos == [1.5, 62.0, 0.5]:
            world.blocks[(2, 62, 0)] = "iron_ore"
        if endpoint != "status" or branch is None or branch.status != "active" or movement_and_digs:
            return response
        samples += 1
        payload = response.json()
        if samples == 1 or landing == "still_airborne":
            payload["result"].update(pos=[0.5, 64.2, 0.5], on_ground=False)
        elif landing == "displaced":
            world.pos[:] = [0.5, 63.0, -0.5]
            payload["result"]["pos"] = world.pos
        return httpx.Response(200, json=payload)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        engine = skills.mining_dfs
        branch = None
        assert engine.run(action="status")["ok"]
        engine.target_y = 62
        collar = engine._init_collar(start, target_y=62, geofence=None, viable_dirs=["east"])
        branch = collar.branches[0]
        result = skills.mine_dfs(target="iron", target_y=62, goal_count=1, max_duration_s=10, strategy="fishbone")

    if landing == "recorded":
        assert result["stop_reason"] == "quota_reached"
        assert result["target_gained"] == 1
        assert world.visited_blocks[0] == step and step in engine.known_corridor_positions
        assert (0, 65, 0) not in engine.known_corridor_positions
    else:
        assert result["stop_reason"] == "unsafe_stance"
        assert not movement_and_digs and not world.dig_log
        assert branch.status == "pending"
        assert step not in engine.known_corridor_positions


@pytest.mark.parametrize("status_update, expected", [
    ({}, "dug"),
    ({"in_water": True}, "unsafe_stance"),
    ({"submerged": True}, "unsafe_stance"),
    ({"on_ground": False}, "unsafe_stance"),
    ({"health": 19.0}, "hurt"),
    ({"ready": False}, "not_ready"),
])
def test_failed_corridor_dig_retries_only_from_safe_footing(monkeypatch, status_update, expected):
    start, cell = (0, 16, 0), (1, 16, 0)
    world = _MockMineWorld(start_pos=(0.5, 16.0, 0.5), surface_y=64)
    world.blocks[start] = world.blocks[(0, 17, 0)] = "air"
    actions = []
    status_reads = 0

    def handler(request):
        nonlocal status_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "status":
            status_reads += 1
        if endpoint in {"dig", "equip", "move_to", "place"}:
            actions.append(endpoint)
            if actions == ["dig"]:
                return httpx.Response(200, json={"ok": False, "error": {"code": "dig_unconfirmed"}})
        response = world.handler(request)
        if endpoint == "status" and actions:
            body = response.json()
            body["result"].update(status_update)
            return httpx.Response(200, json=body)
        return response

    with BotSession("tok", bot_username="InterruptedCorridorDig", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs

        def dig_corridor(**kwargs):
            engine.bot.status()
            ok, reason, _, _ = engine._dig_cell_safely(cell, collect_rock=False, parent_node_id=0, cache={})
            return {"ok": ok, "stop_reason": reason or "dug"}

        monkeypatch.setattr(engine, "_run", dig_corridor)
        result = engine.run(target="iron", max_duration_s=10)

    assert result["stop_reason"] == expected
    assert actions == (["dig", "dig"] if expected == "dug" else ["dig"])
    assert status_reads == 2
    assert world.block_at(cell) == ("air" if expected == "dug" else "stone")


@pytest.mark.parametrize("landing, expected", [
    ({}, "movement_not_confirmed"),
    ({"in_water": True}, "not_grounded"),
    ({"on_ground": False}, "not_grounded"),
    ({"health": 18.0}, "hurt"),
])
def test_radar_ascent_saves_only_confirmed_steps_after_displacement(monkeypatch, landing, expected):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    start, last_confirmed = (0, 16, 0), (2, 18, 0)
    missed_step, displaced = (3, 19, 0), (3, 19, 3)
    world = _MockMineWorld(start_pos=(0.5, 16.0, 0.5), surface_y=64)
    world.blocks[start] = world.blocks[(0, 17, 0)] = "air"
    interrupted = False
    later_writes = []

    def handler(request):
        nonlocal interrupted
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if interrupted and endpoint in {"move_to", "control", "look", "dig", "place"}:
            later_writes.append(endpoint)
        if endpoint == "move_to":
            args = json.loads(request.content)
            if tuple(math.floor(args[axis]) for axis in "xyz") == missed_step:
                world.pos[:] = [displaced[0] + 0.5, float(displaced[1]), displaced[2] + 0.5]
                interrupted = True
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        response = world.handler(request)
        if interrupted and endpoint == "status":
            body = response.json()
            body["result"].update(landing)
            return httpx.Response(200, json=body)
        return response

    with BotSession("tok", bot_username="RadarClimber", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        node = engine._create_node(
            kind="spine", anchor=start, parent_id=None, edge_from_parent=None,
            branches=[BranchSpec("stair_up", "east", 3, branch_target_y=19)],
        )
        engine.collar_node_id = node.node_id
        result = engine.run(target="iron", target_y=16, goal_count=1, strategy="radar", max_duration_s=20)

    assert interrupted and not later_writes
    assert result["pos_after"] == [3.5, 19.0, 3.5]
    assert result["stop_reason"] == expected
    assert displaced not in engine.known_corridor_positions
    tip = engine.nodes[engine.active_node_id]
    assert tip.anchor == last_confirmed
    assert tip.edge_from_parent.waypoints == [start, last_confirmed]
    assert tip.branches[0].status == "pending"


def test_radar_ascent_rechecks_branch_anchor_before_digging():
    start, displaced = (0, 16, 0), (0, 16, 1)
    world = _MockMineWorld(start_pos=(0.5, 16.0, 1.5), surface_y=64)
    world.blocks[displaced] = world.blocks[(0, 17, 1)] = "air"

    with BotSession("tok", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        node = engine._create_node(kind="spine", anchor=start, parent_id=None, edge_from_parent=None, branches=[])
        result = engine._dig_stair_up_edge(
            direction="east", max_steps=2, target_y=18, target_blocks=(),
            parent_node_id=node.node_id, geofence=None, deadline=math.inf, min_hp_ref=[20.0],
        )

    assert result["stop_reason"] == "movement_not_confirmed"
    assert result["end_anchor"] == displaced
    assert result["waypoints"] == [start]
    assert not world.dig_log and not world.place_log
    assert displaced not in engine.known_corridor_positions


@pytest.mark.parametrize("displaced_at", ["before_dig", "after_dig", "failed_move"])
def test_surgical_pocket_stops_writes_after_losing_the_expected_footing(monkeypatch, displaced_at) -> None:
    from mc_agent.skills.mining_dfs import _MiningMovementInterrupted

    anchor = (0, 20, 0)
    ore = (3, 18 if displaced_at == "after_dig" else 21, 0)
    displaced = [2.5, 16.0, 0.5]
    world = _MockMineWorld(start_pos=(0.5, 20.0, 0.5), surface_y=64)
    world.blocks[anchor] = world.blocks[(0, 21, 0)] = "air"
    world.blocks[ore] = "iron_ore"
    writes = []
    if displaced_at == "before_dig":
        world.pos[:] = displaced

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"dig", "place", "move_to", "look", "control"}:
            writes.append(endpoint)
        if endpoint == "move_to" and displaced_at == "failed_move":
            world.pos[:] = displaced
            return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        response = world.handler(request)
        if endpoint == "dig" and displaced_at == "after_dig":
            world.pos[:] = displaced
        return response

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        with pytest.raises(_MiningMovementInterrupted) as error:
            engine._surgical_breach_to_ore(
                anchor, ore, "iron_ore", target_set={"iron_ore"}, geofence=None, cache={}, min_hp_ref=[20.0],
            )

    assert error.value.stop_reason == "unsafe_stance" and error.value.position == displaced
    expected_writes = {"before_dig": [], "after_dig": ["dig"], "failed_move": ["dig", "dig", "move_to"]}
    assert writes == expected_writes[displaced_at]
    assert world.block_at(ore) == "iron_ore" and world._count("raw_iron") == 0


@pytest.mark.parametrize("pickup_confirmed", [True, False])
def test_vein_ore_under_an_adjacent_recorded_step_restores_its_support(monkeypatch, pickup_confirmed):
    side, step, support = (0, 67, 1), (0, 67, 0), (0, 66, 0)
    stance = [0.5, 67.0, 1.5]
    world = _MockMineWorld(
        start_pos=tuple(stance), surface_y=80, dimension="overworld",
        inventory_items=[{"name": "stone_pickaxe", "count": 1, "slot": 9},
                         {"name": "cobblestone", "count": 4, "slot": 10}],
    )
    for x, y, z in (step, side):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    world.blocks[support] = "coal_ore"
    digs = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "dig":
            body = json.loads(request.content)
            digs.append((tuple(body["pos"]), list(world.pos), body["collect"]))
            response = world.handler(request)
            if not pickup_confirmed:
                world.entities.clear()
                if world._count("coal"):
                    world._consume_item("coal", 1)
            return response
        if endpoint == "inventory" and pickup_confirmed:
            for item in world.entities[:]:
                if item.get("item") == "coalx1":
                    world._add_item("coal", 1)
                    world.entities.remove(item)
        return world.handler(request)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        engine._record_corridor(step)
        engine._record_corridor(side)
        collected, _, _ = engine._mine_vein_ore_cell(
            support, "coal_ore", anchor=side, target_set={"coal_ore"}, cache={},
        )

    assert collected is pickup_confirmed and world._count("coal") == int(pickup_confirmed)
    assert digs == [(support, stance, False)] and world.pos == stance
    assert world.block_at(support) == "cobblestone"
    assert world.place_log == [(support, "cobblestone")]

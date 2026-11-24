from __future__ import annotations

import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import ShaftEdge
from tests.mining._common import _MiningClock, _MockMineWorld


@pytest.mark.parametrize(
    ("rise", "case"),
    [
        (0, "clear"), (1, "clear"), (-1, "clear"),
        (1, "partial"), (1, "partial_midstep"), (1, "server_timeout"), (1, "server_timeout_busy"), (1, "hurt"),
        (1, "server_timeout_released"), (1, "server_timeout_released_at_collar"),
        (1, "server_timeout_released_low_budget"),
        (1, "server_timeout_landing"), (1, "server_timeout_falling"), (1, "server_timeout_wet"),
        (1, "wrong_height"), (1, "transport_timeout"), (0, "gravel"), (0, "long"),
    ],
)
def test_return_collar_batches_safe_recorded_sections(monkeypatch, rise, case):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    clock = _MiningClock()
    if case == "server_timeout_released_low_budget":
        monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    route = [(step, 36 + rise * step, 0) for step in range(13 if case == "long" else 7)]
    start, collar_pos = route[0], route[-1]
    world = _MockMineWorld(start_pos=(0.5, float(start[1]), 0.5), surface_y=80, dimension="overworld")
    for x, y, z in route:
        for dy in (0, 1, 2):
            world.blocks[x, y + dy, z] = "air"
    if case == "gravel":
        world.blocks[route[2]] = "gravel"

    movement = []
    writes_after_injury = []
    injured = False
    stops = 0
    landing_reads = 0
    landing_cases = {"server_timeout_landing", "server_timeout_falling", "server_timeout_wet"}
    busy_cases = {
        "server_timeout_busy", "server_timeout_released", "server_timeout_released_at_collar",
        "server_timeout_released_low_budget",
    }

    def handler(request):
        nonlocal injured, stops, landing_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if injured and endpoint in {"move_to", "control", "look", "dig", "place"}:
            writes_after_injury.append(endpoint)
        if endpoint == "stop":
            stops += 1
        if endpoint == "status" and movement and case in busy_cases:
            landing_reads += 1
            if case == "server_timeout_busy" or landing_reads == 1:
                body = world.handler(request).json()
                body["result"]["busy"] = True
                return httpx.Response(200, json=body)
        if endpoint == "status" and movement == [collar_pos] and case in landing_cases:
            landing_reads += 1
            if landing_reads == 1 or case != "server_timeout_landing":
                body = world.handler(request).json()
                status = body["result"]
                status["on_ground"] = False
                status["pos"][1] += -1.6 if case == "server_timeout_falling" else 0.2
                status["in_water"] = case == "server_timeout_wet"
                return httpx.Response(200, json=body)
        if endpoint == "move_to":
            args = json.loads(request.content)
            target = tuple(math.floor(args[axis]) for axis in "xyz")
            movement.append(target)
            if target == collar_pos and len(movement) == 1:
                assert args["stop_on"] == ["hurt", "death"]
                if case in {"partial", "partial_midstep"}:
                    x, y, z = route[2 if case == "partial" else 3]
                    world.pos[:] = [x + 0.5, float(y), z + 0.5]
                    return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
                if case in {"server_timeout"} | busy_cases | landing_cases:
                    if case == "server_timeout_released_low_budget":
                        clock.sleep(11.0)
                    x, y, z = collar_pos if case == "server_timeout_released_at_collar" else route[3]
                    world.pos[:] = [x + 0.5, float(y), z + 0.5]
                    return httpx.Response(200, json={"ok": False, "error": {
                        "code": "timeout", "message": "pathfinding timed out after 4800ms", "pos": world.pos, "ms": 4801,
                    }})
                if case == "wrong_height":
                    x, y, z = collar_pos
                    world.pos[:] = [x + 0.5, float(y - 1), z + 0.5]
                    return httpx.Response(200, json={"ok": True, "result": {"pos": world.pos}})
                if case == "transport_timeout":
                    raise httpx.ReadTimeout("offline timeout after movement dispatch", request=request)
                if case == "hurt":
                    injured = True
                    world.pos[:] = [1.6, 37.2, 0.5]
                    return httpx.Response(
                        200, json={"ok": True, "result": {"interrupted_by": "hurt", "pos": world.pos}},
                    )
        return world.handler(request)

    with BotSession("tok", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(
            kind="collar", anchor=collar_pos, parent_id=None, edge_from_parent=None, branches=[],
        )
        engine.collar_node_id = collar.node_id
        stored = route[::2] if rise else route
        engine._create_node(
            kind="spine", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down" if rise else "spine_forward", "west", stored[::-1]),
            branches=[],
        )
        for cell in route:
            engine._record_corridor(cell)
        result = engine.run(action="return_collar", max_duration_s=20)

    if case == "hurt":
        assert result["stop_reason"] == "hurt" and result["pos_after"] == [1.6, 37.2, 0.5]
        assert movement == [collar_pos] and not writes_after_injury
        return
    if case in {"wrong_height", "server_timeout_busy"}:
        assert result["stop_reason"] == "movement_not_confirmed" and not result["collar_reached"]
        assert movement == [collar_pos]
        return
    if case == "server_timeout_released_low_budget":
        assert result["ok"] and result["stop_reason"] == "return_collar_progress" and not result["collar_reached"]
        assert result["rejoin_error"] == "movement_not_confirmed" and result["next_action"] == "return_collar"
        assert result["pos_after"] == [3.5, 39.0, 0.5] and movement == [collar_pos]
        return
    if case == "transport_timeout":
        assert result["stop_reason"] == "time_slice" and result["timeout_path"] == "move_to"
        assert movement == [collar_pos] and stops == 1
        return
    if case in {"server_timeout_falling", "server_timeout_wet"}:
        assert result["stop_reason"] == "not_grounded" and not result["collar_reached"]
        assert movement == [collar_pos] and landing_reads == 2
        return
    assert result["stop_reason"] == "returned_to_collar" and result["collar_reached"]
    if case in {"clear", "server_timeout_released_at_collar"}:
        assert movement == [collar_pos]
    elif case == "long":
        assert movement == [route[8], collar_pos]
    elif case == "partial":
        assert movement == [collar_pos, *route[3:]]
    elif case in {"partial_midstep", "server_timeout", "server_timeout_landing", "server_timeout_released"}:
        assert movement == [collar_pos, *route[4:]]
    else:
        assert movement[0] != collar_pos
        assert [cell for cell, _, _ in world.dig_log] == [route[2]]


@pytest.mark.parametrize("action", ["climb_out", "return_collar"])
@pytest.mark.parametrize("landing", ["recorded", "airborne", "off_route", "busy", "hurt"])
def test_retreat_resumes_after_landing_confirmed_by_outer_walk(monkeypatch, landing, action):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    route = [(step, 36 + step, 0) for step in range(34)]
    start, end = route[0], route[-1]
    world = _MockMineWorld(start_pos=(0.5, 36.0, 0.5), surface_y=80, dimension="overworld")
    for x, y, z in route:
        for dy in (0, 1, 2):
            world.blocks[x, y + dy, z] = "air"
    world.blocks[(3, 39, 2)] = world.blocks[(3, 40, 2)] = "air"
    moves = []
    landing_reads = 0

    def handler(request):
        nonlocal landing_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "move_to":
            body = json.loads(request.content)
            moves.append(tuple(math.floor(body[axis]) for axis in "xyz"))
            if len(moves) == 1:
                x, y, z = route[3]
                world.pos[:] = [x + 0.5, float(y), z + 0.5]
                return httpx.Response(200, json={"ok": False, "error": {
                    "code": "timeout", "message": "pathfinding timed out after 4800ms", "pos": world.pos,
                }})
        if endpoint != "status" or len(moves) != 1:
            return world.handler(request)
        landing_reads += 1
        if landing_reads > 4 and landing == "off_route":
            world.pos[2] = 2.5
        body = world.handler(request).json()
        status = body["result"]
        status["on_ground"] = landing_reads > 4 and landing != "airborne"
        if not status["on_ground"]:
            status["pos"][1] += 0.2
        elif landing == "busy":
            status["busy"] = True
        elif landing == "hurt":
            status["health"] = 18
        return httpx.Response(200, json=body)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(kind="collar", anchor=end, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        engine.collar_ceiling_y = end[1]
        engine._create_node(
            kind="switchback", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "west", [end, *route[-2::-2]]), branches=[],
        )
        for cell in route:
            engine._record_corridor(cell)
        result = engine.run(action=action, max_duration_s=60)

    assert landing_reads >= 5
    assert moves[0] == route[8]
    assert not world.dig_log and not world.place_log
    if landing == "recorded":
        assert result["stop_reason"] == ("climb_target_reached" if action == "climb_out" else "returned_to_collar")
        assert result["pos_after"] == [end[0] + 0.5, float(end[1]), 0.5]
        assert moves[-1] == end and all(a[1] < b[1] for a, b in zip(moves, moves[1:]))
    else:
        assert moves == [route[8]]
        if action == "climb_out":
            assert result["climb"]["reached"] is False
            if landing == "hurt":
                assert result["climb"]["interrupted_by"] == "hurt"
        else:
            assert result["collar_reached"] is False
            assert result["stop_reason"] == ("hurt" if landing == "hurt" else "not_grounded")


@pytest.mark.parametrize(
    "last_state", ["recorded", "omitted_step", "arrived", "airborne", "submerged", "off_route", "busy", "hurt", "timeout"],
)
def test_return_collar_budget_exit_requires_a_confirmed_route_landing(monkeypatch, last_state):
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    start, middle, end = (0, 36, 0), (2, 38, 0), (4, 40, 0)
    stop = {"omitted_step": (1, 37, 0), "arrived": end}.get(last_state, middle)
    world = _MockMineWorld(start_pos=(0.5, 36.0, 0.5), surface_y=64, dimension="overworld")
    final_read = False

    def handler(request):
        if last_state == "timeout" and request.url.path.endswith("/move_to"):
            raise httpx.ReadTimeout("lost movement reply", request=request)
        response = world.handler(request)
        if not final_read or not request.url.path.endswith("/status"):
            return response
        body = response.json()
        changes = {
            "airborne": {"on_ground": False, "pos": [2.5, 38.4, 0.5]},
            "submerged": {"submerged": True},
            "off_route": {"pos": [3.5, 39.0, 1.5]},
            "busy": {"busy": True},
            "hurt": {"health": 19.0},
        }
        body["result"].update(changes.get(last_state, {}))
        return httpx.Response(200, json=body)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(kind="collar", anchor=end, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        engine._create_node(
            kind="switchback", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "west", [end, middle, start]),
            branches=[],
        )

        def step(cell, *, from_cell, repair_support):
            nonlocal final_read
            x, y, z = cell
            world.pos[:] = [x + 0.5, float(y), z + 0.5]
            assert engine.bot.status()["on_ground"]
            if cell == stop:
                if last_state == "timeout":
                    engine.bot.call("move_to", {"x": 3.5, "y": 39, "z": 0.5})
                final_read = True
                engine.bot.status()
                clock.now = engine._deadline
            return True

        monkeypatch.setattr(engine, "_step_to", step)
        result = engine.run(action="return_collar", max_duration_s=5)

    assert result["budget_effective_s"] == 5 and not world.dig_log and not world.place_log
    if last_state == "arrived":
        assert result["ok"] and result["collar_reached"]
        assert result["stop_reason"] == "returned_to_collar"
        assert result["pos_after"] == [4.5, 40.0, 0.5]
    elif last_state in {"recorded", "omitted_step"}:
        assert not result["ok"] and not result["collar_reached"]
        assert result["stop_reason"] == "return_collar_progress"
        assert result["next_action"] == "return_collar"
        assert result["pos_after"] == [stop[0] + 0.5, float(stop[1]), 0.5]
    else:
        assert not result["ok"] and not result["collar_reached"]
        assert result["stop_reason"] == "time_slice"
        assert result["requires_replan"] and "next_action" not in result


@pytest.mark.parametrize("case", ["released", "cutoff", "off_route", "busy"])
def test_return_collar_uses_recorded_route_order_on_a_downhill_leg(monkeypatch, case):
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", clock.sleep)
    descent = [(x, 40 - x, 0) for x in range(7)]
    start, turn = descent[0], descent[-1]
    collar_pos = (0, 50, 4)
    landing = [3.5, 37.0, 1.5 if case == "off_route" else 0.5]
    world = _MockMineWorld(start_pos=(0.5, 40.0, 0.5), surface_y=64, dimension="overworld")
    for x, y, z in descent:
        for height in range(3):
            world.blocks[x, y + height, z] = "air"
    moves = []
    after_move_reads = 0

    def handler(request):
        nonlocal after_move_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "move_to":
            body = json.loads(request.content)
            moves.append(tuple(math.floor(body[axis]) for axis in "xyz"))
            world.pos[:] = landing
            clock.sleep(11)
            return httpx.Response(200, json={"ok": False, "error": {"code": "timeout"}})
        response = world.handler(request)
        if endpoint == "status" and moves:
            after_move_reads += 1
            if case == "cutoff" and after_move_reads == 1:
                clock.now = engine._deadline
            if case == "busy" or (case == "released" and after_move_reads == 1):
                data = response.json()
                data["result"]["busy"] = True
                return httpx.Response(200, json=data)
        return response

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(kind="collar", anchor=collar_pos, parent_id=None, edge_from_parent=None, branches=[])
        junction = engine._create_node(
            kind="switchback", anchor=turn, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "east", [collar_pos, turn]), branches=[],
        )
        engine._create_node(
            kind="switchback", anchor=start, parent_id=junction.node_id,
            edge_from_parent=ShaftEdge("stair_up", "west", list(reversed(descent[::2]))), branches=[],
        )
        engine.collar_node_id = collar.node_id
        for cell in descent:
            engine._record_corridor(cell)
        report = engine.run(action="return_collar", max_duration_s=20)

    assert moves == [turn] and not world.dig_log and not world.place_log
    assert report["pos_after"] == landing and report["collar_reached"] is False
    if case in {"released", "cutoff"}:
        assert report["stop_reason"] == "return_collar_progress" and report["next_action"] == "return_collar"
    else:
        assert report["stop_reason"] == "movement_not_confirmed" and "next_action" not in report

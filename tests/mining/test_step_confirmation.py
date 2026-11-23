import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from tests.mining._common import _MockMineWorld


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
    assert result["pos_after"] == [1.5, 23.0, 0.5]
    tip = engine.nodes[engine.active_node_id]
    assert tip.anchor == confirmed
    assert tip.edge_from_parent.waypoints == [start, confirmed]
    assert next_step not in engine.known_corridor_positions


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

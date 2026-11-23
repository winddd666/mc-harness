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

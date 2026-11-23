import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("condition, expected", [
    ("dry", "returned_to_collar"),
    ("settled", "returned_to_collar"),
    ("wet_near_collar", "not_grounded"),
    ("wet_at_collar", "not_grounded"),
    ("wet_after_arrival", "not_grounded"),
    ("pushed_after_arrival", "movement_not_confirmed"),
    ("hurt_after_arrival", "hurt"),
])
def test_return_collar_checks_ground_at_departure_and_final_position(monkeypatch, condition, expected):
    start = (1.5, 16.0, 0.5) if condition == "wet_near_collar" else (0.5, 16.0, 0.5)
    world = _MockMineWorld(start_pos=start, surface_y=16)
    status_reads = 0
    moves = []
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)

    def handler(request):
        nonlocal status_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"move_to", "control", "dig", "place"}:
            moves.append(endpoint)
        response = world.handler(request)
        if endpoint != "status":
            return response
        status_reads += 1
        body = response.json()
        status = body["result"]
        if condition == "settled" and status_reads == 2:
            status["on_ground"] = False
        elif condition in {"wet_near_collar", "wet_at_collar"} and status_reads >= 2:
            status["in_water"] = True
        elif status_reads >= 3:
            if condition == "wet_after_arrival":
                status["in_water"] = True
            elif condition == "pushed_after_arrival":
                status["pos"] = [1.5, 16.0, 0.5]
            elif condition == "hurt_after_arrival":
                status["health"] = 19.0
        return httpx.Response(200, json=body)

    with BotSession("tok", bot_username="ConfirmedReturnCollar", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=(0, 16, 0), parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        result = engine.run(action="return_collar", max_duration_s=10)

    assert not moves
    assert result["stop_reason"] == expected
    assert result["collar_reached"] is result["ok"] is (expected == "returned_to_collar")
    assert result["pos_after"] == ([1.5, 16.0, 0.5] if condition == "pushed_after_arrival" else list(start))

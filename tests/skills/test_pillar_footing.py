import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.skills.macro import staircase


@pytest.mark.parametrize("scenario,reason,placed_count", [
    ("airborne", "unsafe_pillar_footing", 0),
    ("no_floor", "unsafe_pillar_footing", 0),
    ("fall_during_centering", "unsafe_pillar_footing", 0),
    ("drift_in_jump", "pillar_column_changed", 0),
    ("hurt_in_jump", "hurt", 0),
    ("settle_outside_column", "pillar_column_changed", 1),
])
def test_pillar_stops_when_footing_or_column_is_lost(monkeypatch, scenario, reason, placed_count):
    monkeypatch.setattr(staircase.time, "sleep", lambda _: None)
    base = [44661.5, 43.0, 43773.5]
    origin = [44661, 43, 43773]
    pos = [44661.1, *base[1:]] if scenario == "fall_during_centering" else base[:]
    status = {
        "pos": pos, "on_ground": scenario != "airborne", "ready": True, "alive": True,
        "health": 18.0, "dimension": "the_nether",
    }
    postures = []
    placements = []
    movements = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "inventory":
            result = {"items": [{"name": "cobblestone", "count": 8}]}
        elif route == "get_block":
            floor = [origin[0], origin[1] - 1, origin[2]]
            result = {"name": "stone" if body["pos"] == floor and scenario != "no_floor" else "air"}
        elif route == "move_to":
            movements.append([body["x"], body["y"], body["z"]])
            pos[:] = [base[0] - 1.9, 42.5, base[2]]
            status["on_ground"] = False
            result = {"pos": pos}
        elif route == "posture":
            jump = body["jump"]
            postures.append(jump)
            if jump:
                pos[1] = 44.2
                status["on_ground"] = False
                if scenario == "drift_in_jump":
                    pos[:] = [base[0] - 1.9, 36.7, base[2]]
                if scenario == "hurt_in_jump":
                    status["health"] = 16.0
            elif placements:
                pos[:] = [base[0] - 1.9, 44.0, base[2]]
                status["on_ground"] = True
            result = {}
        elif route == "place":
            placements.append(body["pos"])
            result = {"placed": body["item"]}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_staircase(vertical="pillar", steps=1))

    assert result["ok"] is False and result["requires_replan"] is True
    assert result["stop_reason"] == reason and result["steps_done"] == 0
    assert result["placed_count"] == placed_count
    assert result["placed_materials"] == ({"cobblestone": 1} if placed_count else {})
    assert placements == [origin] * placed_count
    assert postures == ([] if reason == "unsafe_pillar_footing" else [True, False])
    assert movements == ([base] if scenario == "fall_during_centering" else [])
    assert "viable_up_directions" not in result

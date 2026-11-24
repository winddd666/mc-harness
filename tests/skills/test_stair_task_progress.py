import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.skills.macro import staircase


@pytest.mark.parametrize("landing", ["higher", "level", "airborne", "changed_dimension"])
def test_stair_reports_partial_climb_only_with_confirmed_progress(monkeypatch, landing):
    monkeypatch.setattr(staircase.time, "sleep", lambda _: None)
    pos = [0.5, 30, 0.5]
    status = {"pos": pos, "on_ground": True, "dimension": "overworld", "health": 20}
    moves = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "inventory":
            result = {"items": []}
        elif route == "get_block":
            x, y, z = body["pos"]
            support = z == 0 and 1 <= x <= 2 and y == x + 29
            north_step = x == int(pos[0]) and y == pos[1] and z == -1
            result = {"name": "stone" if support or north_step else "air"}
        elif route == "move_to":
            moves.append([body["x"], body["y"], body["z"]])
            if landing == "level":
                pos[:] = [1.5, 30, 0.5]
            elif len(moves) == 1:
                pos[:] = [1.5, 31, 0.5]
            else:
                pos[:] = [3.5, 33, 0.5]
                status["on_ground"] = landing != "airborne"
                if landing == "changed_dimension":
                    status["dimension"] = "the_nether"
            result = {"pos": list(pos)}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_staircase("east", vertical="up", steps=3))

    assert result["requires_replan"] and result["stop_reason"] == "movement_not_confirmed"
    assert result["steps_done"] == (0 if landing == "level" else 1)
    assert result["pos_after"] == pos
    if landing == "higher":
        assert result["ok"] and result["partial_progress"] and result["height_delta"] == 3
        assert "north" in result["viable_up_directions"] and "direction='north'" in result["hint"]
    else:
        assert not result["ok"] and not result.get("partial_progress")


@pytest.mark.parametrize("has_floor", [True, False])
def test_pillar_distinguishes_missing_filler_from_unsafe_footing(has_floor):
    pos = [32303.3, 63, 21194.5]

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": pos, "on_ground": True}
        elif route == "inventory":
            result = {"items": [{"name": "stick", "count": 4}]}
        elif route == "get_block":
            result = {"name": "stone" if has_floor and body["pos"] == [32303, 62, 21194] else "air"}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_staircase(vertical="pillar", steps=4))

    assert not result["ok"] and result["steps_done"] == result["placed_count"] == 0
    if has_floor:
        assert result["stop_reason"] == "missing_step_support"
        assert result["last_error"]["missing_filler"] == 1 and "垫脚方块" in result["hint"]
    else:
        assert result["stop_reason"] == "unsafe_pillar_footing"
        assert "missing_filler" not in result.get("last_error", {})

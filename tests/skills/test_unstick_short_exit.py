import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("scene", [
    "step_down", "south_pad", "magma", "two_block_drop", "nether", "stale_stance", "stationary", "airborne",
    "lost_support", "interrupted",
])
def test_unstick_checks_a_short_neighbor_and_confirms_the_landing(scene):
    origin = [0.5, 64.0, 0.5]
    pos = origin.copy()
    status = {
        "pos": pos, "on_ground": True, "alive": True, "ready": True, "health": 20,
        "dimension": "the_nether" if scene == "nether" else "overworld",
    }
    landing = [0.5, 64, 1.5] if scene == "south_pad" else [1.5, 63, 0.5]
    floor_y = int(landing[1]) - (2 if scene == "two_block_drop" else 1)
    ground = {
        (0, 63, 0): "stone",
        (int(landing[0]), floor_y, int(landing[2])): "magma_block" if scene == "magma" else "stone",
    }
    short_probe_seen = False
    movements = []

    def handler(request):
        nonlocal short_probe_seen
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            if scene == "stale_stance" and short_probe_seen:
                status["last_death"] = {"t": 9}
            result = status
        elif route == "get_block":
            short_probe_seen |= request.extensions["timeout"]["read"] <= 0.35
            result = {"name": ground.get(tuple(body["pos"]), "air"), "diggable": False}
        elif route == "move_to":
            movements.append(body)
            assert [body["x"], body["y"], body["z"]] == landing
            assert body["stop_on"] == ["hurt", "death"] and body["timeout"] <= 1500
            if scene != "stationary":
                pos[:] = landing
            status["on_ground"] = scene != "airborne"
            if scene == "lost_support":
                ground.pop((int(landing[0]), floor_y, int(landing[2])))
            result = {"pos": landing}
            if scene == "interrupted":
                result["interrupted_by"] = "hurt"
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_unstick())

    success = scene in {"step_down", "south_pad"}
    dispatched = scene in {"step_down", "south_pad", "stationary", "airborne", "lost_support", "interrupted"}
    assert len(movements) == int(dispatched)
    assert result["ok"] is success
    if success:
        assert result["exit_target"] == landing and result["exit_confirmed"] and result["pos_after"] == landing
    else:
        assert result["requires_replan"] is True
        expected = "movement_not_confirmed" if dispatched or scene == "stale_stance" else "unsafe_landing"
        assert result["error"]["code"] == expected

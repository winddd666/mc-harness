import json
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard


@pytest.mark.parametrize("scene", [
    "fast", "slow", "no_wall", "late_move", "late_seal_read", "late_landing", "landing_read_timeout",
    "landing_changed_life", "landing_moved", "entry_changed_life",
])
def test_cover_pocket_reports_confirmed_seals_and_checks_final_footing(monkeypatch, scene):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    origin = [17453.7, 75, 17595.9]
    pocket = [17454.5, 75, 17595.5]
    status = {
        "pos": origin, "dimension": "overworld", "health": 12.33,
        "ready": True, "alive": True, "on_ground": True,
    }
    wall = [(17454, 75, 17595), (17454, 76, 17595), (17455, 75, 17595)]
    entry = [(17453, 75, 17595), (17453, 76, 17595)]
    blocks = {cell: "stone" for cell in wall} if scene != "no_wall" else {}
    placed, dug, stops = [], [], []

    def handle(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        clock[0] += 0.025
        if route == "status":
            if len(placed) == 2 and scene == "late_landing":
                clock[0] = 1006.0
            elif len(placed) == 2 and scene == "landing_read_timeout":
                clock[0] += request.extensions["timeout"]["read"]
                raise httpx.ReadTimeout("offline final status timed out", request=request)
            elif len(placed) == 2 and scene == "landing_changed_life":
                status["last_death"] = {"t": 1}
            elif len(placed) == 2 and scene == "landing_moved":
                status["pos"] = [pocket[0], pocket[1], pocket[2] + 1.0]
            result = status
        elif route == "inventory":
            result = {"items": [{"name": "iron_pickaxe", "count": 1}, {"name": "cobblestone", "count": 4}]}
        elif route == "equip":
            result = {"equipped": body["item"]}
        elif route == "get_block":
            cell = tuple(body["pos"])
            if scene == "late_seal_read" and placed == entry and cell == entry[-1]:
                clock[0] = 1006.0
            result = {"name": blocks.get(cell, "air")}
        elif route == "dig":
            clock[0] += 1.1 if scene == "slow" else 0.5
            cell = tuple(body["pos"])
            dug.append(cell)
            result = {"dug": blocks.pop(cell)}
        elif route == "move_to":
            clock[0] += 1.4 if scene == "slow" else 0.35
            if scene == "late_move":
                clock[0] = 1006.0
            assert [body[key] for key in ("x", "y", "z")] == pocket
            status["pos"] = pocket
            if scene == "entry_changed_life":
                status["last_death"] = {"t": 1}
            result = {"arrived": True, "pos": pocket}
        elif route == "place":
            clock[0] += 0.3
            cell = tuple(body["pos"])
            assert cell == entry[len(placed)]
            placed.append(cell)
            blocks[cell] = body["item"]
            result = {"placed": body["item"]}
        elif route == "stop":
            stops.append(route)
            result = {"released": True}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
        result = guard._run_recovery_macro(dict(status), guard.combat_env.dig_cover_pocket, budget_s=6.0)

    if scene == "no_wall":
        assert result["reason"] == "no_solid_wall" and not dug and not placed and not stops
        return
    assert dug == wall[:2]
    if scene == "late_move":
        assert result["reason"] == "time_budget" and not placed and stops == ["stop"]
        return
    if scene == "entry_changed_life":
        assert result["respawned"] and not result["ok"] and not placed and not stops
        return

    assert placed == entry and result["entry"] == list(map(list, entry))
    assert result["sealed"] == [True, scene != "late_seal_read"] and result["pos_at_entry"] == pocket
    assert not stops
    if scene in {"fast", "slow"}:
        assert result["ok"] and result["footing_confirmed"] and result["pos_after"] == pocket
        assert (clock[0] - 1000.0 > 3.5) is (scene == "slow")
        assert clock[0] < 1006.0
        return
    assert not result["ok"] and not result["footing_confirmed"] and result["requires_replan"]
    if scene in {"late_seal_read", "late_landing", "landing_read_timeout"}:
        assert result["partial"] and result["reason"] == "time_budget" and result["pos_after"] is None
        assert result["phase"] == ("verify_seal" if scene == "late_seal_read" else "verify_footing")
    elif scene == "landing_changed_life":
        assert result["respawned"] and result["pos_after"] is None
    else:
        assert result["reason"] == "cover_not_entered" and result["pos_after"] == status["pos"]

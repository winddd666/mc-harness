import json
import math
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("case", [
    "below_wall", "wall_opened", "clear_height_gap", "corner_miss", "corner_hit", "corner_timeout", "gone", "dimension_changed",
])
def test_attack_rechecks_obstruction_and_bounds_a_corner_attempt(monkeypatch, case):
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    origin = [34030.3, 37, 21029.5]
    corner = case.startswith("corner")
    target_pos = [34037.5, 37, 21029.5] if corner else [34033.8, 27, 21032.5]
    entity_id = 1832930
    target = {"id": entity_id, "name": "zombie", "type": "hostile", "pos": target_pos, "dist": math.dist(origin, target_pos)}
    status = {"pos": origin, "dimension": "overworld", "alive": True, "ready": True}
    scans = 0
    wall_present = case != "clear_height_gap"
    actions = []
    reads = []

    def handle(request):
        nonlocal scans
        route = request.url.path.rsplit("/", 1)[-1]
        reads.append(route)
        body = json.loads(request.content) if request.content else {}
        if route == "get_entities":
            scans += 1
            result = {"entities": [] if case == "gone" and scans > 1 else [target]}
        elif route == "status":
            result = status
            if case == "dimension_changed" and reads.count("status") == 3:
                result = {**status, "dimension": "the_nether"}
        elif route == "get_block":
            x, y, _ = body["pos"]
            solid = x == 34033 if corner else y == 31
            result = {"name": "stone" if wall_present and solid else "air"}
        elif route == "inventory":
            result = {"items": []}
        elif route == "attack":
            actions.append((route, body))
            if case == "corner_timeout":
                clock[0] += request.extensions["timeout"]["read"]
                raise httpx.ReadTimeout("offline attack without reply", request=request)
            hit = case in {"wall_opened", "clear_height_gap", "corner_hit"}
            result = {"hits": int(hit), "connected_hits": int(hit), "ms": body["timeout"]}
        elif route == "stop":
            actions.append((route, body))
            result = {"released": True}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        seen = json.loads(tools.mc_get_entities())["result"]["entities"][0]
        assert seen["blocked_by_wall"] is wall_present
        if case == "wall_opened":
            wall_present = False
        if case == "gone":
            clock[0] += 4.0
        started = clock[0]
        result = json.loads(tools.mc_attack(entity_id, max_hits=2))

    assert scans == 2
    if case in {"below_wall", "gone", "dimension_changed"}:
        assert not actions and "inventory" not in reads
        assert result["ok"] is False and result["requires_replan"] is True
        assert result["error"]["code"] == {
            "below_wall": "target_blocked_by_wall", "gone": "target_not_visible", "dimension_changed": "target_context_changed",
        }[case]
        if case == "below_wall":
            assert result["error"]["vertical_gap"] == 10
            assert result["error"]["blocking_block"]["name"] == "stone"
        return

    assert actions[0] == ("attack", {
        "entity_id": entity_id, "timeout": 3000 if corner else 20000, "feedback": True, "max_hits": 2,
    })
    if case in {"corner_miss", "corner_timeout"}:
        assert not result["ok"] and result["error"]["code"] == "target_blocked_by_wall"
        assert result["error"]["blocking_block"]["name"] == "stone"
    else:
        assert result["ok"] and result["hit_confirmed"] is True
    if case == "corner_timeout":
        assert actions[1:] == [("stop", {})] and result["stop_confirmed"] is True
        assert result["error"]["attack_deadline_hit"] is True and clock[0] - started <= 5.0
    else:
        assert len(actions) == 1

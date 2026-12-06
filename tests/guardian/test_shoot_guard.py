import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize(
    "case", ["blocked", "clear", "miss", "partial", "unknown", "moved", "target_moved", "wall_removed", "new_life", "point"],
)
def test_bug187_shoot_uses_live_lane_and_preserves_solver_error(case):
    origin = [56998.5, 79, -16006.3]
    target = {"id": 727415, "name": "creeper", "pos": [57006.6, 60, -16002.8], "dist": 20.9}
    blocker = [56999, 78, -16006]
    if case in {"clear", "miss", "partial"}:
        origin = [0.5, 74, 0.5]
        target = {"id": 612402, "name": "skeleton", "pos": [8.9, 74, 0.5], "dist": 8.4}
        blocker = [5, 74, 0]
    status_reads = 0
    target_reads = 0
    calls = []
    shot = {"fired": True, "projectiles": [{"id": 9001, "name": "arrow"}], "used": {"arrow": 1}}
    failure = {"code": "out_of_range", "message": "no usable projectile trajectory found", "predicted_miss": 6.49}

    def handle(request):
        nonlocal status_reads, target_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        calls.append(endpoint)
        body = json.loads(request.content) if request.content else {}
        if endpoint == "status":
            status_reads += 1
            pos = [origin[0] + 0.7, *origin[1:]] if status_reads == 2 and case == "moved" else origin
            life = {"t": 2} if status_reads == 2 and case == "new_life" else {"t": 1}
            result = {"pos": pos, "last_death": life, "dimension": "overworld",
                      "on_ground": True, "ready": True, "alive": True}
        elif endpoint == "get_entities":
            target_reads += 1
            sighting = {**target, "pos": [57009.4, 64, -16003]} if target_reads > 1 and case == "target_moved" else target
            result = {"entities": [sighting]}
        elif endpoint == "get_block":
            if case == "unknown":
                raise httpx.ReadTimeout("missing terrain reply", request=request)
            solid = case in {"blocked", "partial", "moved", "target_moved", "wall_removed", "new_life"} and body["pos"] == blocker
            if case == "wall_removed" and target_reads > 1:
                solid = False
            result = {"name": "grass_block" if solid else "air"}
        elif endpoint == "shoot":
            if case == "point":
                assert body["pos"] == [7, 74, 0] and "entity_id" not in body
            else:
                assert body["entity_id"] == target["id"]
            if case == "miss":
                return httpx.Response(200, json={"ok": False, "error": failure})
            result = shot
        else:
            pytest.fail(f"unexpected endpoint: {endpoint}")
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        toolset = McToolset(bot)
        guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
        args = {"x": 7, "y": 74, "z": 0} if case == "point" else {"entity_id": target["id"]}
        receipt = json.loads(guard.run_tool_with_reflex("mc_shoot", lambda: toolset.mc_shoot(weapon="bow", **args)))

    if case in {"blocked", "new_life"}:
        assert "shoot" not in calls and receipt["requires_replan"] is True
        assert receipt["error"]["code"] == ("shoot_target_occluded" if case == "blocked" else "shoot_life_changed")
        if case == "blocked":
            assert receipt["error"]["blocker"] == {"name": "grass_block", "pos": blocker}
            assert receipt["error"]["shot_target_distance"] == 20.95
    elif case == "miss":
        assert calls.count("shoot") == 1 and receipt["requires_replan"] is True
        assert all(receipt["error"][key] == value for key, value in failure.items())
        assert receipt["error"]["shot_target_distance"] == 8.4
        assert receipt["error"]["shot_line_of_sight"] == "clear"
    else:
        assert calls.count("shoot") == 1 and receipt == {"ok": True, "result": shot}
        if case == "point":
            assert calls == ["status", "shoot"]


@pytest.mark.parametrize("case", ["range", "blocked", "new_life", "unconfirmed"])
def test_slice_b_shoot_repositions_once_on_explicit_failure(case):
    pos = [0.5, 74, 0.5]
    life = 1
    target = {"id": 42, "name": "skeleton", "pos": [15.5 if case != "blocked" else 8.5, 74, 0.5]}
    calls = []
    shot = {"fired": True, "projectiles": [{"id": 9, "name": "arrow"}], "used": {"arrow": 1}}

    def handle(request):
        nonlocal pos, life
        action = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        calls.append(action)
        if action == "status":
            result = {"pos": pos, "last_death": {"t": life}, "dimension": "overworld",
                      "on_ground": True, "ready": True, "alive": True, "health": 20}
        elif action == "get_entities":
            result = {"entities": [target]}
        elif action == "get_block":
            x, y, z = body["pos"]
            solid = y < 74 or (case == "blocked" and x == 4 and z == 0 and y in (74, 75))
            result = {"name": "stone" if solid else "air"}
        elif action == "move_to":
            pos = [body["x"], body["y"], body["z"]]
            if case == "new_life":
                life += 1
            result = {"ok": True}
        elif action == "shoot":
            if case in ("range", "new_life") and calls.count("shoot") == 1:
                return httpx.Response(200, json={"ok": False, "error": {"code": "out_of_range", "message": "no trajectory"}})
            result = {"fired": False} if case == "unconfirmed" else shot
        else:
            pytest.fail(f"unexpected {action}")
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        toolset = McToolset(bot)
        guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
        receipt = json.loads(guard.run_tool_with_reflex("mc_shoot", lambda: toolset.mc_shoot(weapon="bow", entity_id=42)))
    assert calls.count("move_to") == (0 if case == "unconfirmed" else 1)
    assert calls.count("shoot") == (2 if case == "range" else 1)
    assert receipt["ok"] is (case in ("range", "blocked"))
    if case == "blocked":
        assert abs(pos[2] - 0.5) >= 2.5

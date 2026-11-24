import time

import httpx
import pytest

from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard


@pytest.mark.parametrize("scene", ["fast", "slow", "no_wall", "over_budget", "final_status_late"])
def test_bug203_poll_budgets_a_real_cover_pocket_through_confirmed_seal(monkeypatch, scene):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    origin = [17453.7, 75, 17595.9]
    pocket = [17454.5, 75, 17595.5]
    shooter = {"id": 41, "name": "skeleton", "dist": 8.0, "pos": [17445.7, 75, 17595.9]}
    status = {
        "pos": origin, "dimension": "overworld", "health": 12.33, "food": 20,
        "ready": True, "alive": True, "on_ground": True, "in_water": False, "nearest_hostile": shooter,
    }
    wall_cells = [(17454, 75, 17595), (17454, 76, 17595), (17455, 75, 17595)]
    blocks = {cell: "stone" for cell in wall_cells} if scene != "no_wall" else {}
    dug, placed, stopped = [], [], []

    class CoverBot:
        def call(self, action, body=None, **kwargs):
            elapsed = 0.025
            if action == "dig":
                elapsed = 0.55 if scene == "fast" else 1.15
            if action == "move_to":
                elapsed = {"fast": 0.4, "over_budget": 5.0}.get(scene, 1.45)
            if action == "place":
                elapsed = 0.36
            if action == "status" and len(placed) == 2 and scene == "final_status_late":
                elapsed = 2.0
            timeout = kwargs["timeout_s"]
            clock[0] += min(elapsed, timeout)
            if elapsed > timeout:
                raise httpx.ReadTimeout("simulated response exceeded the recovery deadline")
            if action == "status":
                return dict(status)
            if action == "events":
                return {"events": [] if kwargs["params"]["since"] else [
                    {"seq": 1, "type": "hurt", "source": "arrow", "source_entity": shooter},
                ]}
            if action == "inventory":
                return {"items": [{"name": "iron_pickaxe", "count": 1}, {"name": "cobblestone", "count": 4}]}
            if action == "get_entities":
                return {"entities": [shooter]}
            if action == "get_block":
                return {"name": blocks.get(tuple(body["pos"]), "air")}
            if action == "dig":
                cell = tuple(body["pos"])
                dug.append(cell)
                del blocks[cell]
            if action == "move_to":
                status["pos"] = [body["x"], body["y"], body["z"]]
            if action == "place":
                cell = tuple(body["pos"])
                placed.append(cell)
                blocks[cell] = body["item"]
            if action == "stop":
                stopped.append(action)
            return {"ok": True}

    events = []
    guard = GenerationGuard(CoverBot(), EventSink(events.append), checkpoint=lambda: None)
    monkeypatch.setattr(guard, "_defend_or_flee", lambda *_args, **_kwargs: {"ok": False, "mode": "flee"})
    incident = guard.poll()
    cover = next(action for action in incident["actions"] if action["action"] == "dig_cover")
    completed = next(e for e in events if e["type"] == "guardian.action.completed" and e["action"] == "dig_cover")
    assert cover["ok"] is (scene in {"fast", "slow"})
    assert dug == ([] if scene == "no_wall" else wall_cells[:2])
    if scene in {"fast", "slow", "final_status_late"}:
        assert placed == [(17453, 75, 17595), (17453, 76, 17595)]
        assert status["pos"] == pocket
    else:
        assert not placed
    if scene in {"fast", "slow"}:
        assert cover["result"]["sealed"] == [True, True]
        assert cover["result"]["pos_after"] == pocket
        assert (completed["duration"] > 3.5) is (scene == "slow")
        assert completed["duration"] < 6.0
        assert not stopped
    elif scene in {"over_budget", "final_status_late"}:
        assert cover["result"]["reason"] == "time_budget" and cover["result"]["partial"] is True
        assert 6.0 <= completed["duration"] < 6.7
        assert stopped == ["stop"]
    else:
        assert cover["result"]["reason"] == "no_solid_wall"
        assert not stopped

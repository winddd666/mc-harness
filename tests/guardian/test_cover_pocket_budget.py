import time

import httpx
import pytest

from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard


@pytest.mark.parametrize("scene", [
    "fast", "slow", "no_wall", "over_budget", "outer_status_late", "outer_status_timeout", "outer_status_late_respawn",
    "inner_status_reconfirmed", "outer_status_reconfirmed", "outer_status_broken_seal", "outer_status_exit",
    "outer_status_respawn_during_recheck",
    "seal_read_reconfirmed", "seal_timeout_reconfirmed", "seal_real_open", "seal_open_during_respawn",
])
def test_bug203_poll_budgets_a_real_cover_pocket_through_confirmed_seal(monkeypatch, scene):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    origin = [17453.7, 75, 17595.9]
    pocket = [17454.5, 75, 17595.5]
    shooter = {"id": 41, "name": "skeleton", "dist": 8.0, "pos": [17445.7, 75, 17595.9]}
    status = {
        "pos": origin, "dimension": "overworld", "health": 12.33, "food": 20,
        "ready": True, "alive": True, "on_ground": True, "in_water": False, "nearest_hostile": shooter, "last_death": {"t": 1},
    }
    wall_cells = [(17454, 75, 17595), (17454, 76, 17595), (17455, 75, 17595)]
    blocks = {cell: "stone" for cell in wall_cells} if scene != "no_wall" else {}
    dug, placed, stopped = [], [], []
    status_reads_after_seal = 0
    recovery_reads = []

    class CoverBot:
        def call(self, action, body=None, **kwargs):
            nonlocal status_reads_after_seal
            elapsed = 0.025
            if action == "dig":
                elapsed = 0.55 if scene == "fast" else 1.15
            if action == "move_to":
                elapsed = {"fast": 0.4, "over_budget": 5.0}.get(scene, 1.45)
            if action == "place":
                elapsed = 0.36
            if action == "status" and len(placed) == 2:
                status_reads_after_seal += 1
                if status_reads_after_seal == 1 and scene == "inner_status_reconfirmed":
                    elapsed = 2.0
                if status_reads_after_seal == 2 and scene.startswith("outer_status"):
                    if scene == "outer_status_timeout":
                        raise httpx.ReadTimeout("final status reply went missing")
                    if scene == "outer_status_late_respawn":
                        status.update(pos=[17440.5, 80, 17580.5], last_death={"t": 2})
                    elapsed = 2.0
                if status_reads_after_seal == 3:
                    if scene in {"outer_status_late", "outer_status_timeout"}:
                        raise httpx.ReadTimeout("recovery status reply went missing")
                    if scene == "outer_status_broken_seal":
                        del blocks[placed[1]]
                    if scene == "outer_status_exit":
                        status["pos"] = origin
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
                cell = tuple(body["pos"])
                if scene.startswith("seal_") and len(placed) == 2 and cell == placed[1] and status_reads_after_seal == 0:
                    if scene == "seal_timeout_reconfirmed":
                        raise httpx.ReadTimeout("second seal read was lost")
                    return {"name": "air"}
                recheck_at = 3
                if scene == "seal_timeout_reconfirmed":
                    recheck_at = 1
                elif scene == "inner_status_reconfirmed" or scene.startswith("seal_"):
                    recheck_at = 2
                if status_reads_after_seal >= recheck_at and cell in placed:
                    recovery_reads.append(cell)
                    if scene in {"outer_status_respawn_during_recheck", "seal_open_during_respawn"}:
                        status.update(pos=[17440.5, 80, 17580.5], last_death={"t": 2})
                return {"name": blocks.get(cell, "air")}
            if action == "dig":
                cell = tuple(body["pos"])
                dug.append(cell)
                del blocks[cell]
            if action == "move_to":
                status["pos"] = [body["x"], body["y"], body["z"]]
            if action == "place":
                cell = tuple(body["pos"])
                placed.append(cell)
                if len(placed) == 1 or scene not in {"seal_real_open", "seal_open_during_respawn"}:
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
    reconfirmed = scene.endswith("_reconfirmed")
    assert cover["ok"] is (scene in {"fast", "slow"} or reconfirmed)
    assert dug == ([] if scene == "no_wall" else wall_cells[:2])
    entry = [(17453, 75, 17595), (17453, 76, 17595)]
    assert placed == ([] if scene in {"no_wall", "over_budget"} else entry)
    if scene in {"fast", "slow"}:
        assert cover["result"]["sealed"] == [True, True]
        assert cover["result"]["pos_after"] == pocket
        assert (completed["duration"] > 3.5) is (scene == "slow")
        assert completed["duration"] < 6.0
        assert not stopped
    elif reconfirmed:
        assert recovery_reads == entry
        result = cover["result"]
        assert result["sealed"] == [True, True] and result["footing_confirmed"] is True
        assert result["pos_after"] == pocket
        marker = "seal_confirmed_after_recheck" if scene.startswith("seal_") else "footing_confirmed_after_timeout"
        assert result[marker] is True
        assert result["partial"] is False and not stopped
        assert all(action["action"] != "combat_or_flee" for action in incident["actions"])
    elif scene == "over_budget":
        assert cover["result"]["reason"] == "time_budget" and cover["result"]["partial"] is True
        assert 6.0 <= completed["duration"] < 6.7
        assert stopped == ["stop"]
    elif scene.startswith("outer_status"):
        result = cover["result"]
        assert result["entry"] == [list(cell) for cell in entry] and result["sealed"] == [True, True]
        assert result["pocket"] == [list(cell) for cell in wall_cells[:2]]
        assert result["partial"] and result["requires_replan"] and result["phase"] == "verify_footing"
        assert result["footing_confirmed"] is False and result["pos_after"] is None
        assert result["reason"] == ("pocket_status_unconfirmed" if scene == "outer_status_timeout" else "time_budget")
        respawned = scene in {"outer_status_late_respawn", "outer_status_respawn_during_recheck"}
        assert bool(result.get("respawned")) is respawned
        if respawned:
            assert "death_or_connection_changed" in incident["reasons"]
            assert all(action["action"] != "combat_or_flee" for action in incident["actions"])
        if scene in {"outer_status_broken_seal", "outer_status_respawn_during_recheck"}:
            assert recovery_reads == entry
        else:
            assert not recovery_reads
        assert not stopped
    elif scene.startswith("seal_"):
        assert recovery_reads == entry
        result = cover["result"]
        assert result["sealed"] == [True, False] and result["reason"] == "seal_unconfirmed"
        respawned = scene == "seal_open_during_respawn"
        assert bool(result.get("respawned")) is respawned
        assert any(action["action"] == "combat_or_flee" for action in incident["actions"]) is (not respawned)
        assert not stopped
    else:
        assert cover["result"]["reason"] == "no_solid_wall"
        assert not stopped

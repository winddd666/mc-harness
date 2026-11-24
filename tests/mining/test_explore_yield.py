import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from tests.mining._common import _MiningClock, _MockMineWorld


@pytest.mark.parametrize("ends_at_deadline", [False, True])
def test_three_dry_slices_at_target_layer_explain_how_to_change_approach(monkeypatch, ends_at_deadline):
    world = _MockMineWorld(start_pos=(0.5, 18.0, 0.5), dimension="overworld")
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    # W47 HY3 repeatedly excavated around Y16 with no raw iron in the net pickup.
    slices = iter(((50, 20, 0), (18, 16, 0), (16, 15, 0), (15, 16, 0), (16, 16, 1), (16, 16, 0)))
    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(kind="collar", anchor=(0, 64, 0), parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = engine.active_node_id = collar.node_id

        def explore(*, deadline, **kwargs):
            start_y, end_y, gained = next(slices)
            world.pos = [0.5, float(start_y), 0.5]
            start = engine.bot.status()
            engine.bot.inventory()
            engine.bot.call("dig", {"pos": [len(world.dig_log) + 1, end_y, 1], "collect": False})
            world.pos = [1.5, float(end_y), 0.5]
            end = engine.bot.status()
            if gained:
                world._add_item("raw_iron", gained)
            engine.bot.inventory()
            if ends_at_deadline:
                clock.now = deadline
                engine.bot.status()
            return {
                "ok": True, "stop_reason": "time_slice_progress" if not gained else "quota_reached",
                "target": "iron", "target_gained": gained, "pos_before": start["pos"], "pos_after": end["pos"],
            }

        monkeypatch.setattr(engine, "_run", explore)
        results = [engine.run(target="iron", max_duration_s=30, goal_count=1) for _ in range(6)]

    descending, first, second, third, pickup, after_pickup = results
    assert descending["ok"] and "target_dry_slices" not in descending
    assert [result["target_dry_slices"] for result in (first, second, third, after_pickup)] == [1, 2, 3, 1]
    assert not first.get("recovery_hint") and not second.get("recovery_hint")
    assert third["ok"] and third["dug_count"] == 1 and "同层" in third["recovery_hint"]
    assert pickup["goal_met"] and "target_dry_slices" not in pickup


@pytest.mark.parametrize("second_approach", ["same", "new_waypoint", "new_landing", "new_cluster"])
def test_movement_retry_guidance_requires_same_footing_and_same_obstruction(monkeypatch, second_approach):
    world = _MockMineWorld(start_pos=(0.5, 16.0, 0.5), dimension="overworld")

    def handler(request):
        if request.url.path.endswith("/move_to"):
            return httpx.Response(200, json={"ok": True, "result": {"pos": world.pos}})
        return world.handler(request)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        attempts = 0

        def stalled(**kwargs):
            nonlocal attempts
            attempts += 1
            start = engine.bot.status()
            goal_x = 2.5 if attempts == 2 and second_approach == "new_waypoint" else 1.5
            engine.bot.call("move_to", {"x": goal_x, "y": 16.0, "z": 0.5})
            if attempts == 2 and second_approach == "new_landing":
                world.pos = [0.5, 12.0, 0.5]
            if attempts == 2 and second_approach == "new_cluster":
                engine.locked_cluster = {"rep": (2, 16, 1)}
            end = engine.bot.status()
            return {"ok": False, "stop_reason": "movement_not_confirmed", "target_gained": 0,
                    "pos_before": start["pos"], "pos_after": end["pos"]}

        monkeypatch.setattr(engine, "_run", stalled)
        first, second = (engine.run(target="iron", max_duration_s=20) for _ in range(2))

    assert not first.get("recovery_hint")
    assert second["stop_reason"] == "movement_not_confirmed"
    assert bool(second.get("recovery_hint")) is (second_approach == "same")
    if second_approach == "same":
        assert second["unconfirmed_waypoint"] == [1, 16, 0]

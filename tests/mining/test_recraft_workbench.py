import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import ShaftEdge, _inventory_counts
from tests.mining._common import _MiningClock, _MockMineWorld


@pytest.mark.parametrize(
    "scenario", [
        "normal", "lost_craft_reply", "expired_after_craft", "preexisting", "unconfirmed_placement", "no_item_spent", "replaced",
        "respawned", "busy", "no_headroom",
    ],
)
def test_recraft_timeout_reports_owned_table_and_unblocks_recorded_return(monkeypatch, scenario):
    start, table, other_end = (0, 16, 0), (1, 16, 0), (2, 16, 0)
    world = _MockMineWorld(start_pos=(0.5, 16.0, 0.5), surface_y=64, dimension="overworld", inventory_items=[
        {"name": "wooden_pickaxe", "count": 1, "slot": 9},
        {"name": "cobblestone", "count": 6, "slot": 10},
        {"name": "stick", "count": 4, "slot": 11},
        {"name": "crafting_table", "count": 1, "slot": 12},
    ])
    for x, y, z in (start, table):
        world.blocks[(x, y, z)] = world.blocks[(x, y + 1, z)] = "air"
    if scenario == "preexisting":
        world.blocks[table] = "crafting_table"
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", clock.sleep)
    returning = False

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if returning and endpoint == "move_to":
            goal_x = json.loads(request.content).get("x", world.pos[0])
            if goal_x >= 1 and world.block_at(table) != "air":
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found", "message": "blocked"}})
        response = world.handler(request)
        if endpoint == "place" and scenario == "unconfirmed_placement":
            payload = response.json()
            payload["result"].pop("placed")
            return httpx.Response(200, json=payload)
        if endpoint == "place" and scenario == "no_item_spent":
            world._add_item("crafting_table")
        if returning and endpoint == "status" and scenario in {"respawned", "busy"}:
            payload = response.json()
            if scenario == "respawned":
                payload["result"]["last_death"] = {"t": 123.0}
            else:
                payload["result"]["busy"] = True
            return httpx.Response(200, json=payload)
        if endpoint == "craft" and response.json().get("result", {}).get("crafted") == "stone_pickaxe":
            if scenario != "normal" and scenario != "expired_after_craft":
                clock.sleep(request.extensions["timeout"]["read"])
                raise httpx.ReadTimeout("craft reply lost", request=request)
            if scenario == "expired_after_craft":
                clock.now = engine._deadline
        return response

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]

        def recraft(**kwargs):
            engine.bot.status()
            ok = engine._try_recraft_burner_pickaxe(_inventory_counts(engine.bot))
            assert (not ok) if scenario == "no_item_spent" else ok
            return {"ok": True, "stop_reason": "time_slice_progress"}

        with monkeypatch.context() as fixture:
            fixture.setattr(engine, "_run", recraft)
            first = engine.run(target="iron", max_duration_s=24)

        if scenario == "no_item_spent":
            assert not first.get("pending_workbench_cleanup")
            return
        assert world.craft_log.count(("stone_pickaxe", 1)) == 1
        if scenario == "normal":
            assert world.block_at(table) == "air" and world._count("crafting_table") == 1
            assert not first.get("pending_workbench_cleanup")
            return
        assert not world.dig_log
        assert world.block_at(table) == "crafting_table"
        confirmed_placement = scenario not in {"preexisting", "unconfirmed_placement", "no_item_spent"}
        assert first.get("pending_workbench_cleanup", []) == ([list(table)] if confirmed_placement else [])
        if scenario == "replaced":
            world.blocks[table] = "furnace"
        world.blocks[other_end] = world.blocks[(other_end[0], other_end[1] + 1, other_end[2])] = "air"
        collar = engine._create_node(kind="collar", anchor=other_end, parent_id=None, edge_from_parent=None, branches=[])
        tip = engine._create_node(
            kind="spine", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("spine_forward", "west", [other_end, table, start]), branches=[],
        )
        engine.collar_node_id, engine.active_node_id = collar.node_id, tip.node_id
        returning = True
        second = engine.run(action="return_collar", max_duration_s=2.8 if scenario == "no_headroom" else 20)

    if scenario in {"lost_craft_reply", "expired_after_craft"}:
        assert second["collar_reached"] and second["pos_after"] == [2.5, 16.0, 0.5]
        assert [(pt, block) for pt, block, _ in world.dig_log] == [(table, "crafting_table")]
        assert world._count("crafting_table") == 1
        assert not second.get("pending_workbench_cleanup")
    else:
        assert not second["collar_reached"] and not world.dig_log
        assert world.block_at(table) == ("furnace" if scenario == "replaced" else "crafting_table")

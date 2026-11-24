import json
import math
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.skills.mining_dfs import MiningDFSEngine, _inventory_counts


@pytest.mark.parametrize("case", [
    "finished", "lost_reply", "late_reply", "new_life", "new_dimension", "active_furnace",
    "busy", "standing_on_table", "foreign_table", "closed_lane", "unconfirmed_placement",
])
def test_dfs_recraft_only_recovers_confirmed_workbench(tmp_path, monkeypatch, case):
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    x, y, z = 22220, 16, -32647
    stand, niche = (x, y, z), (x + 1, y, z)
    corridor = {(x, y, step) for step in range(z - 2, z + 3)}
    air = {(cx, cy + h, cz) for cx, cy, cz in corridor for h in (0, 1)}
    if case == "closed_lane":
        air.difference_update({(x, y + h, z + 1) for h in (0, 1)})
    else:
        air.update({niche, (x + 1, y + 1, z)})
    blocks = {(x - 1, y, z): "furnace"}
    if case == "foreign_table":
        blocks[niche] = "crafting_table"
    bag = {"crafting_table": 1, "cobblestone": 6, "stick": 4}
    status = {
        "pos": [x + 0.5, y, z + 0.5], "dimension": "overworld", "on_ground": True,
        "alive": True, "ready": True, "busy": False, "health": 20, "food": 20,
    }
    writes = []
    held = None

    def handle(request):
        nonlocal held
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "inventory":
            result = {"items": [{"name": item, "count": count} for item, count in bag.items() if count], "held": held}
        elif route == "find_blocks":
            result = {"blocks": [
                {"name": name, "pos": list(pos), "dist": math.dist(pos, status["pos"])}
                for pos, name in blocks.items() if name in body["types"]
            ]}
        elif route == "get_block":
            pos = tuple(body["pos"])
            result = {"name": blocks.get(pos, "air" if pos in air else "stone")}
        elif route == "place":
            # Model the legacy server-selected position landing on the return lane.
            pos = tuple(body.get("pos") or (x, y, z - 1))
            assert case != "closed_lane"
            writes.append(("place", pos))
            blocks[pos] = body["item"]
            if case != "unconfirmed_placement":
                bag["crafting_table"] -= 1
            result = {"placed": "crafting_table", "pos": list(pos)}
        elif route == "craft":
            assert body == {"item": "stone_pickaxe", "count": 1}
            writes.append(("craft",))
            bag["stone_pickaxe"] = 1
            bag["cobblestone"] -= 3
            bag["stick"] -= 2
            if case not in {"finished", "foreign_table"}:
                clock[0] = engine._deadline
                if case == "lost_reply":
                    raise httpx.ReadTimeout("offline craft reply lost", request=request)
            result = {"crafted": "stone_pickaxe", "gained": 1}
        elif route == "dig":
            pos = tuple(body["pos"])
            assert pos == niche and blocks[pos] == "crafting_table"
            writes.append(("dig", pos))
            del blocks[pos]
            bag["crafting_table"] += 1
            result = {"dug": "crafting_table", "gained": {"crafting_table": 1}}
        elif route == "equip":
            assert body == {"item": "stone_pickaxe", "slot": "hand"}
            held = {"name": "stone_pickaxe", "count": 1}
            result = {"equipped": "stone_pickaxe"}
        elif route == "stop":
            result = {"released": True}
        elif route == "move_to":
            pos = [body["x"], body["y"], body["z"]]
            assert tuple(map(math.floor, pos)) == niche and niche not in blocks
            writes.append(("move_to", niche))
            status["pos"] = pos
            result = {"pos": pos}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        skills = tools.skills
        engine = skills._mining_dfs = MiningDFSEngine(skills, ledger_path=tmp_path / "ledger.json")
        assert engine.run(action="status")["ok"]
        engine.known_corridor_positions.update(corridor)
        engine.ledger.record_utility_niche(stand, niche)

        def slice_body(*, action, **kwargs):
            engine.bot.status()
            if action == "explore":
                crafted = engine._try_recraft_burner_pickaxe(_inventory_counts(engine.bot))
                return {"ok": crafted, "recrafted_picks": int(crafted)}
            if case == "late_reply":
                reached, reason = engine._walk_waypoints([stand, niche], min_hp_ref=[20.0])
                assert reached, reason
            return {"ok": True, "collar_reached": True}

        monkeypatch.setattr(engine, "_run", slice_body)
        first = json.loads(tools.mc_skill_mine_dfs(target="stone", goal_count=1))

        if case == "closed_lane":
            assert not writes and "crafting_table_cleanup" not in first
            return
        if case == "unconfirmed_placement":
            assert writes == [("place", niche)] and "crafting_table_cleanup" not in first
        elif case == "foreign_table":
            assert writes == [("craft",)] and "crafting_table_cleanup" not in first
        elif case == "finished":
            assert writes == [("place", niche), ("craft",), ("dig", niche)]
            assert first["crafting_table_cleanup"] == [{"pos": list(niche), "removed": True, "recovered": 1}]
            assert bag["crafting_table"] == bag["stone_pickaxe"] == 1
        else:
            assert writes == [("place", niche), ("craft",)]
            assert first["recrafted_picks"] == int(case != "lost_reply")
            assert first["crafting_table_cleanup"] == [{
                "pos": list(niche), "removed": False, "recovered": 0, "error": "cleanup_deferred",
            }]

        if case == "new_life":
            status["last_death"] = {"t": 1}
        elif case == "new_dimension":
            status["dimension"] = "the_nether"
        elif case == "active_furnace":
            blocks[niche] = "furnace"
        elif case == "busy":
            status["busy"] = True
        elif case == "standing_on_table":
            status["pos"] = [niche[0] + 0.5, niche[1] + 1.0, niche[2] + 0.5]
        elif case == "late_reply":
            # The side cell now forms part of the recorded route for the next slice.
            engine.known_corridor_positions.add(niche)

        second = json.loads(tools.mc_skill_mine_dfs(target="stone", action="return_collar"))
        if case in {"lost_reply", "late_reply"}:
            expected = [("place", niche), ("craft",), ("dig", niche)]
            if case == "late_reply":
                expected.append(("move_to", niche))
                assert second["collar_reached"] is True
                assert tuple(map(math.floor, status["pos"])) == niche
            assert writes == expected and niche not in blocks
            assert second["crafting_table_cleanup"] == [{"pos": list(niche), "removed": True, "recovered": 1}]
            assert bag["crafting_table"] == bag["stone_pickaxe"] == 1
        elif case in {"new_life", "new_dimension", "active_furnace", "busy", "standing_on_table"}:
            assert writes == [("place", niche), ("craft",)] and niche in blocks
            row, = second["crafting_table_cleanup"]
            assert not row["removed"] and row["recovered"] == 0
            if case == "active_furnace":
                assert row["observed_block"] == "furnace"
            elif case == "busy":
                assert row["error"] == "cleanup_unsafe_stance"
            elif case == "standing_on_table":
                assert row["error"] == "cleanup_workbench_is_footing"
            else:
                assert row["error"] == "life_or_dimension_changed"
        else:
            assert "crafting_table_cleanup" not in second
            if case in {"foreign_table", "unconfirmed_placement"}:
                assert blocks[niche] == "crafting_table"
        assert blocks[(x - 1, y, z)] == "furnace"
        assert all(cell not in blocks for cell in corridor)

import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.harness.world_memory import WorldMemory
from mc_agent.skills.mining_dfs import MiningDFSEngine, ShaftNode


@pytest.mark.parametrize("operation, dimension", [
    (operation, dimension)
    for operation in ("near_table", "ledger_table", "craft_recovery", "furnace_site")
    for dimension in ("minecraft:overworld", "the_nether", None, "unknown")
] + [(operation, "overworld") for operation in (
    "near_portal", "wide_portal", "place_portal", "craft_recovery_portal",
)])
def test_workbench_uses_only_matching_mining_context(tmp_path, monkeypatch, dimension, operation):
    status = {"pos": [0.5, 43, 0.5], "dimension": "overworld", "on_ground": True, "alive": True, "health": 20}
    table = (8, 43, 0)
    site = (1, 43, 0)
    probes = []
    moves = []
    craft_attempts = 0

    def at_table():
        status["pos"] = [table[0] + 0.5, table[1], table[2] + 0.5]

    def handle(request):
        nonlocal craft_attempts
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "inventory":
            items = [{"name": "cobblestone", "count": 8}]
            if operation == "place_portal":
                items.append({"name": "crafting_table", "count": 1})
            result = {"items": items}
        elif route == "find_blocks":
            blocks = []
            if operation in ("near_table", "near_portal"):
                blocks = [{"pos": list(site), "dist": 1}]
            elif operation == "wide_portal" and body["radius"] == 32:
                blocks = [{"pos": list(table), "dist": 8}]
            if blocks and operation.endswith("_portal"):
                status["dimension"] = "the_nether"
            result = {"blocks": blocks}
        elif route == "get_block":
            cell = tuple(body["pos"])
            probes.append(cell)
            if operation == "craft_recovery_portal" and cell == table:
                status["dimension"] = "the_nether"
            result = {"name": "crafting_table" if cell == table else "stone" if cell == (1, 42, 0) else "air"}
        elif route == "place":
            assert operation == "place_portal" and body == {"item": "crafting_table"}
            status["dimension"] = "the_nether"
            result = {"placed": "crafting_table", "pos": list(site)}
        elif route == "move_to":
            moves.append("local")
            at_table()
            result = {"pos": status["pos"]}
        elif route == "craft":
            craft_attempts += 1
            if craft_attempts == 1:
                return httpx.Response(200, json={"ok": False, "error": {"code": "no_window", "table": list(table)}})
            result = {"crafted": "furnace", "gained": 1}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot, world_memory=WorldMemory())
        skills = tools.skills
        engine = skills._mining_dfs = MiningDFSEngine(skills, ledger_path=tmp_path / "mining.json")
        assert engine.run(action="status")["ok"]
        engine.nodes[1] = ShaftNode(1, "collar", table, None, None, [])

        def navigate(node_id, *, min_hp_ref):
            assert node_id == 1
            moves.append("mining")
            at_table()
            return True, None

        monkeypatch.setattr(engine, "_navigate_to_node", navigate)
        status["dimension"] = dimension
        matches = dimension == "minecraft:overworld"
        if operation in ("near_table", "near_portal"):
            result = skills.ensure_crafting_table(target_item="furnace")
            assert result["ok"] and result["reused"] and result["pos"] == list(site)
            assert engine.ledger.utility_blocks.get("crafting_table", []) == ([site] if matches else [])
            assert moves == []
        elif operation == "ledger_table":
            engine.ledger.record_utility("crafting_table", table)
            result = skills.ensure_crafting_table(target_item="furnace")
            assert result["ok"] is matches
            assert (table in probes) is matches
            assert moves == (["mining"] if matches else [])
        elif operation == "craft_recovery":
            result = json.loads(tools.mc_craft("furnace"))
            assert result["ok"] and craft_attempts == 2
            assert engine.ledger.utility_blocks.get("crafting_table", []) == ([table] if matches else [])
            assert moves == ["mining" if matches else "local"]
        elif operation == "furnace_site":
            engine.ledger.known_corridor_positions.add(site)
            selected = skills._local_workbench_site(status, furnace=True)
            assert selected == (None if matches else (list(site), "air"))
        elif operation == "craft_recovery_portal":
            result = json.loads(tools.mc_craft("furnace"))
            assert result["error"]["code"] == "no_window" and craft_attempts == 1
            assert not engine.ledger.utility_blocks.get("crafting_table") and not moves
        else:
            result = skills.ensure_crafting_table(target_item="furnace")
            assert result["ok"] is (operation == "place_portal")
            assert not engine.ledger.utility_blocks.get("crafting_table") and not moves

        assert skills._mining_dfs is engine
        assert engine.nodes[1].anchor == table

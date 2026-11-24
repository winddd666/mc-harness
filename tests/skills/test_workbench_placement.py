import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.harness.world_memory import WorldMemory
from mc_agent.skills.mining_dfs import MiningDFSEngine


ORIGIN = [373006.5, 43, 395015.8]
LOCAL_TABLE = [373007, 43, 395015]
OLD_TABLE = [373003, 42, 395015]


@pytest.mark.parametrize("operation, terrain", [
    ("sync", "open"), ("start", "open"), ("table", "open"),
    ("sync", "wet_route"), ("sync", "thorny_route"), ("sync", "stale_recess"), ("sync", "hurt"),
    ("table", "foreign_dimension"), ("sync", "manual"), ("table", "manual"),
])
def test_workstations_reuse_furnace_or_backtrack_on_verified_working_lane(tmp_path, operation, terrain):
    y = 14
    stand = (3, y, 0)
    recess = (3, y, 1)
    manual = (-1, y, 0)
    path = {(x, y + h, 0) for x in range(-1, 6) for h in (0, 1)}
    air = path | ({recess, (3, y + 1, 1)} if terrain != "stale_recess" else set())
    status = {"pos": [0.5, y, 0.5], "dimension": "overworld", "alive": True, "on_ground": True, "health": 20, "food": 20}
    item = "crafting_table" if operation == "table" else "furnace"
    bag = {item: 1, "raw_iron": 1, "coal": 1}
    moves, writes = [], []
    placed = None
    output = 0

    def handle(request):
        nonlocal placed, output
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "find_blocks":
            result = {"blocks": []}
        elif route == "inventory":
            result = {"items": [{"name": name, "count": n} for name, n in bag.items() if n]}
        elif route == "get_block":
            cell = tuple(body["pos"])
            block = item if cell == placed else "air" if cell in air else "stone"
            if cell == (1, y, 0):
                block = {"wet_route": "water", "thorny_route": "sweet_berry_bush"}.get(terrain, block)
            result = {"name": block}
        elif route == "move_to":
            assert body["stop_on"] == ["hurt", "death"]
            moves.append((body["x"], body["y"], body["z"]))
            status["pos"] = list(moves[-1])
            result = {"pos": status["pos"]}
            if terrain == "hurt":
                result["interrupted_by"] = "hurt"
                status["health"] = 16
        elif route == "place":
            assert body["item"] == item and placed is None
            placed = tuple(body["pos"])
            writes.append(("place", placed))
            bag[item] -= 1
            result = {"placed": item, "pos": list(placed)}
        elif route == "view":
            assert body["target"] == {"pos": list(placed)}
            result = {"window": "furnace", "sections": {"input": [], "fuel": [],
                      "output": [{"name": "iron_ingot", "count": output}] if output else []},
                      "info": {"burning": False}}
        elif route == "act":
            assert body["target"] == {"pos": list(placed)}
            op = body["ops"][0]
            writes.append((op["op"], placed))
            if op["op"] == "put":
                output = 1
                bag["raw_iron"] = 0
                result = {"done": [{"op": "put", "put": "raw_iron", "count": 1, "to": "input"}]}
            else:
                assert output == 1 and op["from"] == "output"
                output = 0
                result = {"done": [{"op": "take", "from": "output", "took": {"iron_ingot": 1}}]}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot, world_memory=WorldMemory())
        skills = tools.skills
        engine = skills._mining_dfs = MiningDFSEngine(skills, ledger_path=tmp_path / "mining.json")
        assert engine.run(action="status")["ok"]
        engine.known_corridor_positions.update(path)
        engine.ledger.record_utility_niche(stand, recess)
        if terrain == "manual":
            assert json.loads(tools.mc_place(item, *manual))["ok"]
            writes.clear()
        if terrain == "foreign_dimension":
            status["dimension"] = "the_nether"
        if operation == "table":
            result = skills.ensure_crafting_table()
        elif operation == "start":
            result = skills.smelt_start("raw_iron", 1)
        else:
            result = json.loads(tools.mc_skill_smelt("raw_iron", 1))

    if terrain == "manual":
        key = "pos" if operation == "table" else "furnace_pos"
        assert result["ok"] and result[key] == list(manual)
        assert not moves and writes == ([] if operation == "table" else [("put", manual), ("take", manual)])
    elif terrain == "open":
        assert result["ok"] and placed == recess
        assert moves == [(x + 0.5, y, 0.5) for x in (1, 2, 3)]
        assert writes[0] == ("place", recess)
        if operation != "table":
            assert ("put", recess) in writes
    else:
        assert not result["ok"] and result["error"] == "no_safe_utility_position"
        assert moves == ([(1.5, y, 0.5)] if terrain == "hurt" else [])
        assert not writes and bag[item] == 1


@pytest.mark.parametrize("operation", ["sync", "start", "table"])
@pytest.mark.parametrize("terrain", ["closed", "side_recess", "surface"])
def test_high_workstations_keep_recorded_route_open(tmp_path, operation, terrain):
    y = 123
    path = {(x, y + h, 0) for x in (-1, 0, 1) for h in (0, 1)}
    recess = (0, y, 1)
    air = path | ({recess, (0, y + 1, 1)} if terrain == "side_recess" else set())
    pos = [0.5, y, 0.5]
    item = "crafting_table" if operation == "table" else "furnace"
    bag = {item: 1, "raw_iron": 1, "coal": 1}
    placements = []
    placed = None
    output = 0

    def handle(request):
        nonlocal placed, output
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": pos, "dimension": "overworld", "alive": True, "on_ground": True, "health": 20, "food": 20}
        elif route == "find_blocks":
            result = {"blocks": []}
        elif route == "inventory":
            result = {"items": [{"name": name, "count": n} for name, n in bag.items() if n]}
        elif route == "get_block":
            cell = tuple(body["pos"])
            result = {"name": item if cell == placed else "air" if cell in air else "stone"}
        elif route == "place":
            assert body["item"] == item and not placements
            placed = tuple(body.get("pos") or [1, y, 0])
            placements.append(body.get("pos"))
            bag[item] -= 1
            result = {"placed": item, "pos": list(placed)}
        elif route == "view":
            assert body["target"] == {"pos": list(placed)}
            result = {"window": "furnace", "sections": {"input": [], "fuel": [],
                      "output": [{"name": "iron_ingot", "count": output}] if output else []},
                      "info": {"burning": False}}
        elif route == "act":
            assert body["target"] == {"pos": list(placed)}
            op = body["ops"][0]
            if op["op"] == "put":
                output = 1
                bag["raw_iron"] = 0
                result = {"done": [{"op": "put", "put": "raw_iron", "count": 1, "to": "input"}]}
            else:
                assert output == 1 and op["from"] == "output"
                output = 0
                result = {"done": [{"op": "take", "from": "output", "took": {"iron_ingot": 1}}]}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot, world_memory=WorldMemory())
        skills = tools.skills
        engine = skills._mining_dfs = MiningDFSEngine(skills, ledger_path=tmp_path / "mining.json")
        assert engine.run(action="status")["ok"]
        if terrain != "surface":
            engine.known_corridor_positions.update(path)
        if operation == "table":
            result = skills.ensure_crafting_table()
        elif operation == "start":
            result = skills.smelt_start("raw_iron", 1)
        else:
            result = json.loads(tools.mc_skill_smelt("raw_iron", 1))

    if terrain == "closed":
        assert not result["ok"] and result["error"] == "no_safe_utility_position"
        assert not placements and bag[item] == 1
    else:
        assert result["ok"]
        if terrain == "side_recess":
            assert placements == [list(recess)] and placed not in path
        else:
            assert placed == (1, y, 0)


@pytest.mark.parametrize("site", ["unsupported", "wrong_position", "disappeared", "lost_ack"])
def test_smelt_prepares_furnace_without_spending_a_second_table_at_the_same_site(site):
    bag = {"raw_iron": 3, "coal": 4, "cobblestone": 101, "oak_planks": 3, "oak_log": 3}
    writes = []
    target = LOCAL_TABLE
    origin = ORIGIN.copy()

    def handle(request):
        route = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": [{"name": name, "count": count} for name, count in bag.items()]}
        elif route == "status":
            result = {"pos": origin, "dimension": "overworld", "on_ground": True, "alive": True, "health": 20}
        elif route == "find_blocks":
            result = {"blocks": []}
        elif route == "get_block":
            pos = payload["pos"]
            floor = [target[0], target[1] - 1, target[2]]
            own_floor = [int(origin[0]), int(origin[1]) - 1, int(origin[2])]
            supported = pos == own_floor or (site != "unsupported" and pos == floor)
            result = {"name": "stone" if supported else "air"}
        elif route == "craft":
            name = payload["item"]
            writes.append(("craft", name))
            if name == "oak_planks":
                bag["oak_log"] -= 1
                bag[name] += 4
                result = {"crafted": name, "gained": 4}
            elif name == "crafting_table":
                bag["oak_planks"] -= 4
                bag[name] = bag.get(name, 0) + 1
                result = {"crafted": name, "gained": 1}
            else:
                assert name == "furnace"
                return httpx.Response(200, json={
                    "ok": False, "error": {"code": "path_not_found", "from": origin, "to": OLD_TABLE},
                })
        elif route == "place":
            assert payload["item"] == "crafting_table"
            writes.append(("place", payload.get("pos")))
            bag["crafting_table"] -= 1
            if site == "lost_ack":
                raise httpx.ReadTimeout("offline acknowledgement lost", request=request)
            result = {"placed": "crafting_table", "pos": OLD_TABLE if site == "wrong_position" else target}
        elif route == "stop":
            result = {"stopped": True, "released": True}
        else:
            raise AssertionError((route, payload))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        first = json.loads(tools.mc_skill_smelt("raw_iron", 3))
        first_writes = writes.copy()
        second = json.loads(tools.mc_skill_smelt("raw_iron", 3))
        if site == "unsupported":
            assert first["error"] == second["error"] == "no_safe_utility_position"
            assert writes == []
            assert bag["oak_log"] == 3
        else:
            assert first["requires_replan"] and first["smelt_stage"] == "prepare_furnace"
            assert second["error"] == "workbench_placement_unconfirmed" and second["requires_replan"]
            assert bag["oak_log"] == 2 and bag["oak_planks"] == 3
            assert writes == first_writes == [
                ("craft", "oak_planks"), ("craft", "crafting_table"), ("place", LOCAL_TABLE),
            ]
            origin[1] += 2
            target = [LOCAL_TABLE[0], LOCAL_TABLE[1] + 2, LOCAL_TABLE[2]]
            json.loads(tools.mc_skill_smelt("raw_iron", 3))
            assert writes[-1] == ("place", target)

    assert not first["ok"] and not second["ok"]
    assert bag["raw_iron"] == 3 and bag["coal"] == 4 and bag["cobblestone"] == 101


@pytest.mark.parametrize("outcome", ["external", "recovered", "air_before_cleanup", "no_pickup"])
def test_furnace_craft_accounts_for_its_own_temporary_workbench(outcome):
    bag = {"oak_log": 2, "cobblestone": 101}
    table_present = outcome == "external"
    calls = []

    def handle(request):
        nonlocal table_present
        route = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": [{"name": name, "count": count} for name, count in bag.items()]}
        elif route == "status":
            result = {"pos": ORIGIN, "dimension": "overworld", "on_ground": True, "alive": True, "health": 20}
        elif route == "find_blocks":
            result = {"blocks": [{"pos": LOCAL_TABLE, "dist": 1}]} if table_present else {"blocks": []}
        elif route == "get_block":
            pos = payload["pos"]
            floor = [LOCAL_TABLE[0], LOCAL_TABLE[1] - 1, LOCAL_TABLE[2]]
            name = "stone" if pos == floor else "crafting_table" if table_present and pos == LOCAL_TABLE else "air"
            result = {"name": name}
        elif route == "craft":
            name = payload["item"]
            calls.append(name)
            if name == "oak_planks":
                bag["oak_log"] -= 1
                bag[name] = 4
            elif name == "crafting_table":
                bag["oak_planks"] -= 4
                bag[name] = 1
            elif outcome in {"air_before_cleanup", "no_pickup"}:
                table_present = outcome == "no_pickup"
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
            else:
                assert name == "furnace" and table_present
                bag["cobblestone"] -= 8
                bag["furnace"] = 1
            result = {"crafted": name, "gained": 4 if name == "oak_planks" else 1}
        elif route == "place":
            assert payload == {"item": "crafting_table", "pos": LOCAL_TABLE}
            assert bag["crafting_table"] == 1 and not table_present
            calls.append("place")
            bag["crafting_table"] = 0
            table_present = True
            result = {"placed": "crafting_table", "pos": LOCAL_TABLE}
        elif route == "dig":
            assert payload["pos"] == LOCAL_TABLE and payload["collect"] and table_present
            calls.append("dig")
            table_present = False
            if outcome == "recovered":
                bag["crafting_table"] = 1
            result = {"dug": "crafting_table", "gained": {"crafting_table": 1}}
        else:
            raise AssertionError((route, payload))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        result = json.loads(tools.mc_skill_craft_gear("furnace"))
        if outcome == "external":
            assert result["ok"] and table_present and calls == ["furnace"]
            assert "crafting_table_cleanup" not in result and bag["oak_log"] == 2
        elif outcome == "recovered":
            assert result["ok"] and not table_present and bag["crafting_table"] == 1
            assert result["crafting_table_cleanup"] == [{"pos": LOCAL_TABLE, "removed": True, "recovered": 1}]
            calls.clear()
            retry = json.loads(tools.mc_skill_craft_gear("furnace"))
            assert retry["ok"] and bag["oak_log"] == 1
            assert calls == ["place", "furnace", "dig"]
        else:
            assert not result["ok"] and result["requires_replan"]
            cleanup, = result["crafting_table_cleanup"]
            assert cleanup["removed"] is (outcome == "no_pickup") and cleanup["recovered"] == 0
            assert calls.count("furnace") == 1 and bag["oak_log"] == 1
            writes = calls.copy()
            retry = json.loads(tools.mc_skill_craft_gear("furnace"))
            assert retry["error"] == "workbench_placement_unconfirmed" and retry["requires_replan"]
            assert calls == writes
            if outcome == "no_pickup":
                bag["crafting_table"] = 1
                json.loads(tools.mc_skill_craft_gear("furnace"))
                assert bag["oak_log"] == 1 and calls == [*writes, "place", "furnace", "dig"]

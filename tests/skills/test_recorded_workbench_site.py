import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.skills.mining_dfs import MiningDFSEngine


@pytest.mark.parametrize("case", ["dry", "wet_route", "stale_niche", "hurt", "table_route_blocked", "preferred_is_corridor"])
def test_smelt_builds_at_the_prepared_side_niche_after_a_verified_return(tmp_path, case):
    x, y, z = 5106, 16, 7664
    stand = (x, y, z)
    east, west = (x + 1, y, z), (x - 1, y, z)
    niche, reserved_side = (east, west) if case == "preferred_is_corridor" else (west, east)
    safe_site = case in {"dry", "preferred_is_corridor"}
    corridor = {(x, y, k) for k in range(z - 6, z + 2)}
    air = {(cx, cy + h, cz) for cx, cy, cz in corridor for h in (0, 1)}
    for side in (reserved_side, niche):
        if case != "stale_niche" or side != niche:
            air.update({side, (side[0], y + 1, z)})
    if case == "table_route_blocked":
        air.add((x + 1, y + 1, z - 5))
    status = {
        "pos": [x + 0.5, y, z - 4.5], "alive": True, "ready": True, "on_ground": True,
        "dimension": "overworld", "health": 20, "food": 20,
    }
    bag = {"raw_iron": 2, "coal": 15, "crafting_table": 1, "cobblestone": 168, "stick": 4}
    moves, actions = [], []
    placed = None
    output = 0

    def handle(request):
        nonlocal placed, output
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "inventory":
            result = {"items": [{"name": name, "count": n} for name, n in bag.items() if n]}
        elif route == "find_blocks":
            result = {"blocks": []}
        elif route == "get_block":
            cell = tuple(body["pos"])
            if case in {"wet_route", "table_route_blocked"} and cell == (x, y, z - 3):
                name = "water"
            else:
                name = placed if cell == niche and placed else "air" if cell in air else "stone"
            result = {"name": name}
        elif route == "move_to":
            assert (safe_site or case == "hurt") and body["stop_on"] == ["hurt", "death"]
            status["pos"] = [body["x"], body["y"], body["z"]]
            moves.append(status["pos"])
            result = {"pos": status["pos"]}
            if case == "hurt":
                status["health"] = 16
                result["interrupted_by"] = "hurt"
        elif route == "place":
            assert safe_site and tuple(body["pos"]) == niche and placed is None
            placed = body["item"]
            bag[placed] -= 1
            actions.append(placed)
            result = {"placed": placed, "pos": list(niche)}
        elif route == "craft":
            assert placed == "crafting_table" and body == {"item": "furnace", "count": 1}
            bag["furnace"] = 1
            bag["cobblestone"] -= 8
            actions.append("craft_furnace")
            result = {"crafted": "furnace", "gained": 1}
        elif route == "dig":
            assert tuple(body["pos"]) == niche and placed == "crafting_table"
            bag[placed] += 1
            placed = None
            actions.append("recover_table")
            result = {"dug": "crafting_table", "gained": {"crafting_table": 1}}
        elif route == "view":
            assert placed == "furnace" and body["target"]["pos"] == list(niche)
            result = {"sections": {"input": [], "output": [{"name": "iron_ingot", "count": output}]}}
        elif route == "act":
            assert placed == "furnace" and body["target"]["pos"] == list(niche)
            op = body["ops"][0]
            if op["op"] == "put":
                assert op["count"] == 2 and op["item"] == "raw_iron"
                bag["raw_iron"] = 0
                bag["coal"] -= body["ops"][1]["count"]
                output = 2
                result = {"done": [{"op": "put", "put": "raw_iron", "count": 2, "to": "input"}]}
            else:
                assert op["op"] == "take" and op["from"] == "output"
                bag["iron_ingot"], output = output, 0
                result = {"done": [{"took": {"iron_ingot": bag["iron_ingot"]}}]}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        skills = tools.skills
        engine = skills._mining_dfs = MiningDFSEngine(skills, ledger_path=tmp_path / "mine.json")
        assert engine.run(action="status")["ok"]
        engine.known_corridor_positions.update(corridor | {reserved_side})
        engine.ledger.record_utility_niche(stand, west)
        result = json.loads(tools.mc_skill_smelt("raw_iron", count=2, fuel_item="coal"))

    if safe_site:
        assert result["ok"] and result["furnace_pos"] == list(niche), json.dumps(result, ensure_ascii=False)
        assert moves == [[x + 0.5, y, k + 0.5] for k in range(z - 4, z + 1)]
        assert actions == ["crafting_table", "craft_furnace", "recover_table", "furnace"]
        assert bag["iron_ingot"] == 2 and bag["crafting_table"] == 1
    else:
        assert not result["ok"] and result["error"] == "no_safe_utility_position"
        assert result["workbench_route"]["reason"] == {
            "wet_route": "recorded_route_blocked",
            "stale_niche": "recorded_stand_has_no_site",
            "hurt": "movement_interrupted",
            "table_route_blocked": "recorded_route_blocked",
        }[case]
        if case == "table_route_blocked":
            assert result["smelt_stage"] == "prepare_furnace"
            assert result["workbench_route"]["station"] == "crafting_table"
        if case in {"wet_route", "table_route_blocked"}:
            assert result["workbench_route"]["blocked_step"] == [x, y, z - 3]
        assert not actions and bag["raw_iron"] == 2
        assert len(moves) == (1 if case == "hurt" else 0)

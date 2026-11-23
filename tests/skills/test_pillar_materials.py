import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.skills.macro import staircase


@pytest.mark.parametrize("stock,placements,craft_pickaxe", [
    ({"cobblestone": 3, "dirt": 12}, ["dirt"] * 3, True),
    ({"cobblestone": 3}, ["cobblestone"] * 3, False),
    ({"cobblestone": 3, "dirt": 1}, ["dirt", "cobblestone", "cobblestone"], False),
    ({"cobbled_deepslate": 3, "blackstone": 3, "dirt": 12}, ["dirt"] * 3, False),
])
def test_pillar_preserves_first_stone_pickaxe_materials_when_possible(monkeypatch, stock, placements, craft_pickaxe):
    monkeypatch.setattr(staircase.time, "sleep", lambda _: None)
    pos = [410774.5, 61.0, 363747.7]
    bx, by, bz = map(math.floor, pos)
    blocks = {(bx, by - 1, bz): "stone"}
    bag = {"wooden_pickaxe": 1, "stick": 2, **stock}
    table_pos = (bx + 1, 64, bz)
    held = "wooden_pickaxe"
    jumping = False
    pillar_placements = []

    def handler(request):
        nonlocal held, jumping
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            coords = [pos[0], pos[1] + (1.2 if jumping else 0), pos[2]]
            result = {"pos": coords, "on_ground": not jumping, "dimension": "overworld", "health": 20}
        elif route == "inventory":
            result = {
                "items": [{"name": name, "count": count} for name, count in bag.items() if count],
                "held": {"name": held, "count": 1},
            }
        elif route == "get_block":
            result = {"name": blocks.get(tuple(body["pos"]), "air")}
        elif route == "posture":
            jumping = body["jump"]
            result = {}
        elif route == "place":
            cell, item = tuple(body["pos"]), body["item"]
            if item == "crafting_table":
                assert cell == table_pos and pos[1] == 64.0
            else:
                assert jumping and cell == (bx, int(pos[1]), bz)
                pillar_placements.append(item)
                pos[1] += 1
            assert bag[item] > 0
            bag[item] -= 1
            blocks[cell] = item
            result = {"placed": item, "pos": cell}
        elif route == "find_blocks":
            found_table = "crafting_table" in body["types"] and table_pos in blocks
            result = {"blocks": [{"pos": table_pos, "dist": 1.0}] if found_table else []}
        elif route == "craft":
            item = body["item"]
            if item == "crafting_table":
                assert bag["dark_oak_planks"] == 4
                bag["dark_oak_planks"] -= 4
            else:
                assert item == "stone_pickaxe" and blocks[table_pos] == "crafting_table"
                assert bag["cobblestone"] == 3 and bag["stick"] == 2
                bag["cobblestone"] -= 3
                bag["stick"] -= 2
            bag[item] = bag.get(item, 0) + 1
            result = {"crafted": item}
        elif route == "equip":
            held = body["item"]
            assert bag[held] > 0 and body["slot"] == "hand"
            result = {"equipped": held}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        climb = json.loads(tools.mc_skill_staircase(vertical="pillar", steps=3))
        assert climb["ok"] and climb["steps_done"] == climb["placed_count"] == 3
        assert climb["pos_after"] == [410774.5, 64.0, 363747.7]
        assert pillar_placements == placements
        assert climb["placed_materials"] == {item: placements.count(item) for item in set(placements)}
        assert {name: bag[name] for name in stock} == {
            name: count - placements.count(name) for name, count in stock.items()
        }
        if craft_pickaxe:
            bag["dark_oak_planks"] = 4  # Wood gathered after the climb.
            table = json.loads(tools.mc_skill_craft_gear("crafting_table"))
            assert table["ok"] and bag["crafting_table"] == 1
            bot.call("place", {"item": "crafting_table", "pos": list(table_pos)})
            pick = json.loads(tools.mc_skill_craft_gear("stone_pickaxe"))
            assert pick["ok"] and pick["equipped_slot"] == "hand"
            assert bag["stone_pickaxe"] == 1 and bag["cobblestone"] == bag["stick"] == 0

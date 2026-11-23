import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.skills.macro import staircase


@pytest.mark.parametrize("boards,expected", [(2, "cobblestone"), (3, "birch_planks")])
def test_pillar_reserves_planks_for_sticks_when_it_has_a_crafting_table(boards, expected):
    bag = {"cobblestone": 3, "birch_planks": boards, "crafting_table": 1}
    assert staircase._stair_filler(bag) == expected


@pytest.mark.parametrize("stock,placements,craft_pickaxe", [
    ({"cobblestone": 3, "dirt": 12}, ["dirt"] * 3, True),
    ({"cobblestone": 3}, ["cobblestone"] * 3, False),
    ({"cobblestone": 3, "dirt": 1}, ["dirt", "cobblestone", "cobblestone"], False),
    ({"cobbled_deepslate": 3, "blackstone": 3, "dirt": 12}, ["dirt"] * 3, False),
    ({"cobblestone": 3, "birch_planks": 1, "oak_planks": 2, "birch_log": 2},
     ["birch_planks", "oak_planks", "oak_planks"], True),
    ({"cobblestone": 3, "birch_planks": 4}, ["cobblestone"] * 3, False),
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
                planks = "birch_planks" if "birch_log" in stock else "dark_oak_planks"
                assert bag[planks] == 4
                bag[planks] -= 4
            elif item == "birch_planks":
                assert bag["birch_log"] == 2
                bag["birch_log"] -= 1
                bag[item] += 4
                return httpx.Response(200, json={"ok": True, "result": {"crafted": item, "gained": 4}})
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
            if "birch_log" in stock:
                planks = json.loads(tools.mc_skill_craft_gear("birch_planks", count=4))
                assert planks["ok"] and bag["birch_log"] == 1
            else:
                bag["dark_oak_planks"] = 4  # Wood gathered after the climb.
            table = json.loads(tools.mc_skill_craft_gear("crafting_table"))
            assert table["ok"] and bag["crafting_table"] == 1
            bot.call("place", {"item": "crafting_table", "pos": list(table_pos)})
            pick = json.loads(tools.mc_skill_craft_gear("stone_pickaxe"))
            assert pick["ok"] and pick["equipped_slot"] == "hand"
            assert bag["stone_pickaxe"] == 1 and bag["cobblestone"] == bag["stick"] == 0


@pytest.mark.parametrize("dirt_available, spare_wood", [(True, False), (False, False), (False, True)])
def test_staircase_up_keeps_first_stone_pickaxe_material_when_possible(dirt_available, spare_wood) -> None:
    pos = [403838.6, 62.0, 350971.4]
    support = [403839, 62, 350971]
    overhead = [403838, 64, 350971]
    bag = {"cobblestone": 3, "stick": 2, "acacia_planks": 3, "wooden_pickaxe": 1}
    if spare_wood:
        bag["acacia_log"] = 2
    writes = []
    held = None

    def handler(request):
        nonlocal held
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": pos, "on_ground": True, "dimension": "overworld", "alive": True, "ready": True}
        elif route == "inventory":
            result = {"items": [{"name": name, "count": n} for name, n in bag.items() if n], "held": held}
        elif route == "get_block":
            name = "air"
            if body["pos"] == [403839, 61, 350971]:
                name = "stone"
            if body["pos"] == overhead and dirt_available and "dig" not in writes:
                name = "dirt"
            result = {"name": name}
        elif route == "dig":
            assert body["pos"] == overhead
            writes.append("dig")
            bag["dirt"] = 1
            result = {"dug": "dirt", "gained": {"dirt": 1}}
        elif route == "place":
            assert body["pos"] == support
            filler = body["item"]
            writes.append(filler)
            bag[filler] -= 1
            result = {"pos": support}
        elif route == "move_to":
            pos[:] = [body["x"], body["y"], body["z"]]
            result = {"pos": pos}
        elif route == "find_blocks":
            result = {"blocks": [{"pos": [403840, 63, 350971], "dist": 1.0}]}
        elif route == "craft":
            writes.append("craft")
            assert body == {"item": "stone_pickaxe", "count": 1}
            bag["cobblestone"] -= 3
            bag["stick"] -= 2
            bag["stone_pickaxe"] = 1
            result = {"crafted": "stone_pickaxe", "gained": 1}
        elif route == "equip":
            assert body["slot"] == "hand" and bag[body["item"]] == 1
            held = {"name": body["item"], "count": 1}
            result = {"held": held}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        stair = json.loads(tools.mc_skill_staircase(direction="east", vertical="up", steps=1))
        assert stair["ok"] and stair["steps_done"] == 1 and pos == [403839.5, 63, 350971.5]
        expected_filler = "dirt" if dirt_available else "acacia_planks" if spare_wood else "cobblestone"
        assert writes[-1] == expected_filler
        assert stair["placed_materials"] == {expected_filler: 1}
        crafted = json.loads(tools.mc_skill_craft_gear("stone_pickaxe", equip_slot="hand"))

    if dirt_available:
        assert writes == ["dig", "dirt", "craft"]
        assert crafted["ok"] and crafted["equipped_item"] == held
        assert bag["cobblestone"] == bag["stick"] == 0 and bag["acacia_planks"] == 3
    elif spare_wood:
        assert writes == ["acacia_planks", "craft"]
        assert crafted["ok"] and crafted["equipped_item"] == held
        assert bag["cobblestone"] == bag["stick"] == 0 and bag["acacia_planks"] == 2
    else:
        assert writes == ["cobblestone"] and bag["cobblestone"] == 2
        assert crafted["missing_materials"] == {"cobblestone": 1}

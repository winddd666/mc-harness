import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("item,canonical,source,stock,craft_expected", [
    ("cooked_beef", "cooked_beef", "beef", {"beef": 3}, False),
    ("steak", "cooked_beef", "beef", {"beef": 3}, False),
    ("minecraft:cooked_cod", "cooked_cod", "cod", {}, False),
    ("baked_potato", "baked_potato", "potato", {"potato": 3}, False),
    ("glass", "glass", "red_sand", {"red_sand": 3}, True),
    ("iron_ingot", "iron_ingot", None, {"iron_block": 1}, True),
    ("unrecognized", "unrecognized", None, {}, True),
])
def test_craft_gear_explains_how_to_make_known_furnace_outputs(item, canonical, source, stock, craft_expected):
    craft_requests = []
    routes = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        routes.append(route)
        if route == "inventory":
            result = {"items": [{"name": name, "count": n} for name, n in stock.items()]}
        elif route == "craft":
            body = json.loads(request.content)
            craft_requests.append(body)
            assert body == {"item": canonical, "count": 3}
            if canonical != "iron_ingot":
                return httpx.Response(400, json={"ok": False, "error": {"code": "no_recipe", "message": "no crafting recipe"}})
            result = {"crafted": "iron_ingot", "gained": 9}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_craft_gear(item, count=3))

    assert len(craft_requests) == int(craft_expected)
    if not craft_expected:
        assert not routes
    if source is not None:
        assert not result["ok"] and result["error"] == "no_recipe" and result["requires_replan"]
        assert result["item"] == canonical and source in result["smelt_inputs"]
        assert result["next_actions"] == [{"name": "mc_skill_smelt", "arguments": {"input_item": source, "count": 3}}]
        assert "mc_skill_smelt" in result["message"]
    elif canonical == "iron_ingot":
        assert result["ok"] and result["gained"] == 9 and "next_actions" not in result
    else:
        assert result["error"] == "no_recipe" and "next_actions" not in result


def test_cooked_beef_guidance_can_be_followed_through_the_furnace_tool():
    bag = {"beef": 3, "coal": 1}
    position = [0, 64, 1]
    output = 0
    writes = []

    def handle(request):
        nonlocal output
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": [{"name": item, "count": n} for item, n in bag.items() if n]}
        elif route == "status":
            result = {"pos": [0.5, 64, 0.5], "dimension": "overworld", "health": 20, "food": 20}
        elif route == "find_blocks":
            assert body["types"] == ["furnace"]
            result = {"blocks": [{"pos": position, "dist": 1}]}
        elif route == "view":
            assert body["target"] == {"pos": position}
            result = {"sections": {
                "input": [], "fuel": [], "output": [{"name": "cooked_beef", "count": output}] if output else [],
            }, "info": {"burning": False}}
        elif route == "act":
            assert body["target"] == {"pos": position}
            ops = body["ops"]
            writes.append(ops)
            if ops[0]["op"] == "put":
                assert ops == [
                    {"op": "put", "item": "beef", "count": 3, "to": "input"},
                    {"op": "put", "item": "coal", "count": 1, "to": "fuel"},
                ]
                bag.update(beef=0, coal=0)
                output = 3
                result = {}
            else:
                assert ops == [{"op": "take", "from": "output", "count": 3}]
                bag["cooked_beef"], output = output, 0
                result = {"done": [{"op": "take", "from": "output", "took": {"cooked_beef": 3}}]}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        guidance = json.loads(tools.mc_skill_craft_gear("steak", count=3))
        action, = guidance["next_actions"]
        assert action["name"] == "mc_skill_smelt" and not writes
        result = json.loads(tools.mc_skill_smelt(**action["arguments"]))
        assert result["ok"] and result["collected"] == [{"name": "cooked_beef", "count": 3}]
        assert bot.inventory()["items"] == [{"name": "cooked_beef", "count": 3}]
    assert len(writes) == 2

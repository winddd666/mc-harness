import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize(
    "crafted, returned, expected_dropped",
    [
        ("iron_pickaxe", 0, 103),
        ("iron_pickaxe", 64, 39),
        ("iron_pickaxe", 103, 0),
        ("furnace", 64, 39),
    ],
)
def test_craft_reports_verified_drop_after_reconciling_the_recipe(crafted, returned, expected_dropped):
    bag = {"cobblestone": 295, "iron_ingot": 3, "stick": 2}
    protected = [{"name": "iron_shovel", "count": 1}] * 27
    held = {}
    writes = []

    def handle(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": [354868.5, -48, 367979.5], "dimension": "overworld", "health": 20}
        elif route == "inventory":
            result = {
                "items": protected + [
                    {"name": name, "count": min(64, count - offset)}
                    for name, count in bag.items() for offset in range(0, count, 64)
                ],
                "held": held,
            }
        elif route == "find_blocks":
            result = {"blocks": [{"pos": [354869, -48, 367979], "dist": 1}]}
        elif route == "drop":
            assert body["item"] == "cobblestone"
            writes.append(body["count"])
            bag["cobblestone"] -= body["count"]
            result = {}
        elif route == "craft":
            assert body == {"item": crafted, "count": 1}
            if crafted == "furnace":
                bag["cobblestone"] -= 8
            else:
                del bag["iron_ingot"]
                del bag["stick"]
            bag[crafted] = 1
            bag["cobblestone"] += returned
            result = {"crafted": crafted, "gained": 1, "inventory": {**bag, "cobblestone": 295}}
        elif route == "equip":
            assert body["item"] == crafted and bag[crafted] == 1
            held.update(name=crafted, count=1)
            result = {"held": held}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        result = json.loads(McToolset(bot).mc_skill_craft_gear(crafted))

    assert result["ok"] and result["gained"] == 1
    assert writes == [64, 39]
    assert result["inventory"] == {**bag, "iron_shovel": len(protected)}
    assert sum(row["count"] for row in result.get("auto_dropped", [])) == expected_dropped
    if returned:
        report = result["inventory_cleanup"]
        assert report["drop_attempts"] == [{"item": "cobblestone", "count": 64}, {"item": "cobblestone", "count": 39}]
        assert report["unconfirmed"] == [{"item": "cobblestone", "count": returned}]

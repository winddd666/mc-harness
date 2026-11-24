import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("scene", [
    "opens", "still_closed", "blocked", "missing", "changed_dimension", "partial", "lost_support",
])
def test_overworld_craft_retries_only_from_a_confirmed_step_to_the_reported_table(scene):
    selected = [37700, -49, -33070]
    reported = [37697, -49, -33072]
    initial = [37699.5, -49, -33071.5]
    status = {
        "pos": initial, "dimension": "overworld", "on_ground": True, "alive": True, "ready": True, "health": 20,
    }
    bag = {"diamond": 4, "stick": 4, "crafting_table": 1}
    actions = []

    def handle(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "inventory":
            result = {"items": [{"name": name, "count": count} for name, count in bag.items()]}
        elif route == "find_blocks":
            result = {"blocks": [{"name": "crafting_table", "pos": selected, "dist": 1.4}]}
        elif route == "get_block":
            point = body["pos"]
            if scene == "changed_dimension" and point == reported:
                status["dimension"] = "the_nether"
            if point == selected or (point == reported and scene != "missing"):
                name = "crafting_table"
            elif point[1] == -50:
                name = "water" if scene == "blocked" else "stone"
                if scene == "lost_support" and "move_to" in actions:
                    name = "air"
            else:
                name = "air"
            result = {"name": name}
        elif route == "craft":
            assert body == {"item": "diamond_pickaxe", "count": 1}
            actions.append(route)
            if actions.count("craft") == 1 or scene == "still_closed":
                error = {"code": "no_window", "table": reported, "message": "server ignored the click"}
                if scene == "partial":
                    error["gained"] = {"diamond_pickaxe": 1}
                return httpx.Response(200, json={"ok": False, "error": error})
            assert scene == "opens" and status["pos"] == [37698.5, -49, -33071.5]
            bag.update(diamond=1, stick=2, diamond_pickaxe=1)
            result = {"crafted": "diamond_pickaxe", "gained": 1}
        elif route == "move_to":
            actions.append(route)
            assert scene in {"opens", "still_closed", "lost_support"} and body["stop_on"] == ["hurt", "death"]
            assert body["timeout"] <= 1500
            status["pos"] = [body["x"], body["y"], body["z"]]
            assert status["pos"] == [37698.5, -49, -33071.5]
            result = {"pos": status["pos"]}
        elif route == "equip":
            actions.append(route)
            result = {}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        result = json.loads(McToolset(bot).mc_skill_craft_gear("diamond_pickaxe"))

    if scene == "opens":
        assert result["ok"] and result["crafted"] == "diamond_pickaxe" and bag["diamond_pickaxe"] == 1
        assert result["workbench_approached"] == reported
        assert actions == ["craft", "move_to", "craft", "equip"]
    else:
        assert not result["ok"] and result["requires_replan"]
        assert result["error"] == "no_window" and result["table"] == reported
        expected = ["craft"]
        if scene in {"still_closed", "lost_support"}:
            expected.append("move_to")
        if scene == "still_closed":
            expected.append("craft")
        assert actions == expected
        assert bag == {"diamond": 4, "stick": 4, "crafting_table": 1}

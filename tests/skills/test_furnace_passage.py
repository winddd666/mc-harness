import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("entry", ["sync", "async"])
@pytest.mark.parametrize("layout,pocket", [
    ("straight", True), ("straight", False), ("corner", True), ("corner", False),
    ("shelf", True), ("shelf_blocked", False), ("shelf_unsupported", False), ("shelf_open_above", False),
])
def test_new_underground_furnace_leaves_return_passage_open(entry, layout, pocket):
    origin = [354885.5, 16.0, 367998.5]
    passage = [354885, 16, 367999]
    recess = [354886, 16, 367998]
    # The standing cell has no opposite exit,
    # while the upcoming passage connects to the rest of the mine.
    exit_cell = (354885, 368000) if layout == "straight" else (354884, 367999)
    walk = {(354885, 367998), (354885, 367999), exit_cell}
    shelf_blocks = {}
    if layout.startswith("shelf"):
        walk = {(354885, z) for z in range(367996, 368001)}
        recess = [354887, 17, 367998]
        shelf_blocks = {
            tuple(recess): "air",
            (354886, 17, 367998): "bedrock" if layout == "shelf_blocked" else "air",
            (354886, 18, 367998): "air",
            (354887, 16, 367998): "water" if layout == "shelf_unsupported" else "stone",
            (354887, 18, 367998): "air" if layout == "shelf_open_above" else "stone",
        }
    elif pocket:
        walk.add((354886, 367998))
    contents = {"raw_iron": 6, "coal": 2, "furnace": 1, "stone_pickaxe": 1}
    placed = []
    loads = []
    furnace_output = 0

    def handle(request):
        nonlocal furnace_output
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": origin, "on_ground": True, "dimension": "overworld", "alive": True, "health": 20}
        elif route == "inventory":
            result = {"items": [{"name": name, "count": count} for name, count in contents.items() if count]}
        elif route == "find_blocks":
            result = {"blocks": []}
        elif route == "get_block":
            x, y, z = body["pos"]
            name = "stone" if y < 16 else "bedrock"
            if [x, y, z] in placed:
                name = "furnace"
            elif (x, y, z) in shelf_blocks:
                name = shelf_blocks[(x, y, z)]
            elif y in (16, 17) and (x, z) in walk:
                name = "air"
            result = {"name": name}
        elif route == "place":
            assert body["item"] == "furnace"
            pos = body.get("pos", passage)
            placed.append(pos)
            contents["furnace"] -= 1
            result = {"placed": "furnace", "pos": pos}
        elif route == "view":
            result = {
                "window": "furnace", "info": {"burning": True},
                "sections": {"input": [], "fuel": [], "output": (
                    [{"name": "iron_ingot", "count": furnace_output}] if furnace_output else []
                )},
            }
        elif route == "act":
            if body["ops"][0]["op"] == "put":
                loads.append(body["target"]["pos"])
                furnace_output = 6
                result = {"done": [{"put": "raw_iron", "count": 6, "to": "input"}]}
            else:
                result = {"done": [{"took": {"iron_ingot": furnace_output}}]}
                contents["iron_ingot"] = furnace_output
                furnace_output = 0
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        if entry == "sync":
            result = json.loads(tools.mc_skill_smelt("raw_iron", 6))
        else:
            result = tools.skills.smelt_start("raw_iron", 6, allow_multi_furnace=False)

    assert passage not in placed
    if pocket:
        assert result["ok"] and placed == loads == [recess]
    else:
        assert result["error"] == "no_safe_utility_position" and result["requires_replan"]
        assert not placed and not loads and contents["furnace"] == 1

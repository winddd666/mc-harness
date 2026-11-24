"""W52 macro reliability regressions."""
import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills


def reply(result):
    return httpx.Response(200, json={"ok": True, "result": result})


def test_null_workbench_receipt_waits_for_world_update():
    target = [1, 24, 0]
    placed = False
    reads = 0
    writes = 0
    status = {"pos": [.5, 24, .5], "on_ground": True, "alive": True, "dimension": "overworld"}

    def handler(request):
        nonlocal placed, reads, writes
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            return reply(status)
        if route == "inventory":
            return reply({"items": [{"name": "crafting_table", "count": int(not placed)}]})
        if route == "get_block":
            if placed and body["pos"] == target:
                reads += 1
                return reply({"name": "air" if reads == 1 else "crafting_table"})
            return reply({"name": "air"})
        if route == "place":
            writes += 1
            placed = True
            return reply({"pos": None})
        raise AssertionError(route)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        result = skills._place_local_workbench(skills._workbench_stance(status), (target, "air"), [])
    assert result["ok"] and result["pos"] == target and writes == 1 and reads >= 2


@pytest.mark.parametrize("layout", ["step", "carve", "hazard"])
def test_unstick_underground_centers_then_short_exit(layout):
    pos = [.72, 32, .5]
    center = [.5, 32, .5]
    landing = [1.5, 33 if layout == "step" else 32, .5]
    air = {(0, 32, 0), (0, 33, 0), (0, 34, 0)}
    if layout == "step":
        air.update({(1, 33, 0), (1, 34, 0)})
    if layout == "hazard":
        air.update({(1, 32, 0), (1, 33, 0)})
    moves = []
    cuts = []
    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            return reply({"pos": pos, "dimension": "overworld", "on_ground": True, "alive": True, "health": 20})
        if route == "get_block":
            cell = tuple(body["pos"])
            if cell in air:
                return reply({"name": "air", "diggable": False})
            if layout == "hazard" and cell == (1, 31, 0):
                return reply({"name": "lava", "diggable": False})
            if layout == "carve" and cell in {(1, 32, 0), (1, 33, 0)}:
                return reply({"name": "stone", "diggable": True})
            return reply({"name": "bedrock", "diggable": False})
        if route == "inventory":
            return reply({"items": []})
        if route == "dig":
            cell = tuple(body["pos"])
            assert cell in {(1, 32, 0), (1, 33, 0)}
            cuts.append(cell)
            air.add(cell)
            return reply({"dug": "stone"})
        if route == "move_to":
            pos[:] = [body["x"], body["y"], body["z"]]
            moves.append(pos.copy())
            return reply({"pos": pos})
        raise AssertionError(route)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = MacroSkills(bot).unstick()
    assert moves[0] == center
    if layout == "hazard":
        assert moves == [center] and not cuts
    else:
        assert result["ok"] and result["exit_confirmed"] and moves[-1] == landing
        assert len(cuts) == (2 if layout == "carve" else 0)


def test_harvest_clears_first_leaf_and_retries_trunk():
    trunk = [2, 64, 0]
    leaf = [1, 64, 0]
    cuts = []
    cleared = False
    def handler(request):
        nonlocal cleared
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            return reply({"pos": [.5, 64, .5], "on_ground": True, "dimension": "overworld"})
        if route == "inventory":
            return reply({"items": []})
        if route == "find_blocks":
            return reply({"blocks": [{"name": "oak_log", "pos": trunk, "dist": 2}]})
        if route == "get_block":
            return reply({"name": "oak_leaves" if body["pos"] == leaf and not cleared else "air"})
        if route == "dig":
            cuts.append(body["pos"])
            if body["pos"] == leaf:
                cleared = True
                return reply({"dug": "oak_leaves"})
            if not cleared:
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
            return reply({"dug": "oak_log", "gained": {"oak_log": 1}})
        raise AssertionError(route)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = MacroSkills(bot).harvest_logs(target_logs=1)
    assert result["ok"] and cuts == [trunk, leaf, trunk]


def test_stone_drop_visible_only_on_second_scan(monkeypatch):
    monkeypatch.setattr("mc_agent.skills.macro.gather.time.sleep", lambda _: None)
    pos = [.5, 64, .5]
    drop = [1.5, 64, .5]
    mined = picked = False
    scans = 0
    def handler(request):
        nonlocal mined, picked, scans
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            return reply({"pos": pos, "on_ground": True, "dimension": "overworld"})
        if route == "inventory":
            return reply({"items": [{"name": "wooden_pickaxe", "count": 1}, {"name": "cobblestone", "count": int(picked)}]})
        if route == "equip":
            return reply({"held": {"name": "wooden_pickaxe"}})
        if route == "find_blocks":
            return reply({"blocks": [] if mined else [{"name": "stone", "pos": [1, 64, 0], "dist": 1}]})
        if route == "dig":
            mined = True
            return reply({"dug": "stone", "gained": {}})
        if route == "get_entities":
            scans += 1
            return reply({"entities": [] if scans == 1 or picked else [{"id": 1, "item": "cobblestone", "pos": drop}]})
        if route == "get_block":
            return reply({"name": "stone" if body["pos"][1] == 63 else "air"})
        if route == "move_to":
            pos[:] = drop
            picked = True
            return reply({"pos": pos})
        raise AssertionError(route)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = MacroSkills(bot).mine_blocks(["stone"], count=1)
    assert result["ok"] and result["target_gained"] == {"cobblestone": 1} and scans >= 2

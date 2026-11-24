"""Regression tests for dig_cover_pocket entry sealing and bare self-mining."""

from __future__ import annotations

import json

import httpx

from mc_agent.bot import BotSession
from mc_agent.skills import MacroSkills
from mc_agent.skills.macro import cover_pocket


def test_dig_cover_pocket_seals_entry_behind_bot_with_self_mined_dirt(monkeypatch):
    monkeypatch.setattr(cover_pocket.time, "sleep", lambda _: None)
    origin = [10, 64, 20]
    pos = [10.5, 64.0, 20.5]
    bag: dict[str, int] = {}
    dug: list[list[int]] = []
    placed: list[list[int]] = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": [{"name": k, "count": v} for k, v in bag.items() if v > 0]}
        elif route == "status":
            result = {"pos": pos, "alive": True, "ready": True, "on_ground": True}
        elif route == "get_block":
            cell = body["pos"]
            if cell in placed:
                name = "dirt"
            elif cell in dug or (cell[0] == origin[0] and cell[2] == origin[2] and cell[1] in (64, 65)):
                name = "air"
            else:
                name = "dirt"
            result = {"name": name}
        elif route == "dig":
            cell = body["pos"]
            dug.append(cell)
            bag["dirt"] = bag.get("dirt", 0) + 1
            result = {"dug": "dirt"}
        elif route == "move_to":
            pos[0], pos[1], pos[2] = body["x"], float(body["y"]), body["z"]
            result = {"arrived": True}
        elif route == "place":
            cell = body["pos"]
            # Must seal the entry behind the bot ([10, 64, 20] & [10, 65, 20]), never the pocket itself!
            assert cell in ([10, 64, 20], [10, 65, 20])
            bag["dirt"] -= 1
            placed.append(cell)
            result = {"placed": "dirt"}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).dig_cover_pocket()

    assert res["ok"] is True
    assert dug == [[11, 64, 20], [11, 65, 20]]
    assert placed == [[10, 64, 20], [10, 65, 20]]
    assert res["entry"] == [[10, 64, 20], [10, 65, 20]]


def test_dig_cover_pocket_rejects_if_bot_fails_to_enter_pocket(monkeypatch):
    monkeypatch.setattr(cover_pocket.time, "sleep", lambda _: None)
    pos = [10.5, 64.0, 20.5]
    placed: list[list[int]] = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": [{"name": "cobblestone", "count": 4}]}
        elif route == "status":
            result = {"pos": pos, "alive": True, "ready": True, "on_ground": True}
        elif route == "get_block":
            result = {"name": "dirt"}
        elif route == "dig":
            result = {"dug": "dirt"}
        elif route == "move_to":
            # Bot stays at origin, never enters pocket [11, 64, 20]
            result = {"arrived": False}
        elif route == "place":
            placed.append(body["pos"])
            result = {"placed": "cobblestone"}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).dig_cover_pocket()

    assert res["ok"] is False
    assert res["reason"] == "pocket_entry_not_confirmed"
    assert placed == []

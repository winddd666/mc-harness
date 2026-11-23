import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("stop_reason, owned_storage", [
    ("return_collar_progress", False),
    ("return_collar_progress", True),
    ("backtrack_blocked@404050,17,350968", False),
    ("returned_to_collar", False),
])
def test_return_collar_prefers_storage_and_defers_dropping_until_arrival(stop_reason, owned_storage):
    arrived = stop_reason == "returned_to_collar"
    position = [404002.3, 58, 350968.5] if arrived else [404051.2, 17, 350968.5]
    origin = position.copy()
    x, y, z = map(math.floor, origin)
    chest = [x, y, z + 1]
    bag = initial = 332 if arrived else 328
    stored = 0
    drops = []
    moves = []
    looks = []

    def window():
        return {"window": "generic_9x3", "sections": {
            "container": [{"name": "cobblestone", "count": stored}] if stored else [],
        }}

    def handler(request):
        nonlocal bag, stored
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": position, "yaw": 1.0, "on_ground": True, "dimension": "overworld"}
        elif route == "inventory":
            result = {"items": [
                {"name": "cobblestone", "count": min(64, bag - offset)} for offset in range(0, bag, 64)
            ]}
        elif route == "get_block":
            pos = body["pos"]
            name = "stone" if pos[1] < y else "air"
            result = {"name": "chest" if owned_storage and pos == chest else name}
        elif route == "view":
            assert owned_storage and body["target"]["pos"] == chest
            result = window()
        elif route == "act":
            assert owned_storage and body["target"]["pos"] == chest
            amount = sum(op["count"] for op in body["ops"])
            stored += amount
            bag -= amount
            result = {"window": window()}
        elif route == "look":
            looks.append(body)
            result = {}
        elif route == "drop":
            assert body["item"] == "cobblestone"
            drops.append(body["count"])
            bag -= body["count"]
            result = {}
        elif route == "move_to":
            moves.append(body)
            position[:] = [body["x"], body["y"], body["z"]]
            result = {"pos": position}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    def return_slice(**kwargs):
        assert kwargs["action"] == "return_collar"
        receipt = {"ok": arrived or stop_reason == "return_collar_progress", "action": "return_collar",
                   "stop_reason": stop_reason, "pos_after": origin}
        # A slice interrupted by its time limit may omit collar_reached entirely.
        if stop_reason != "return_collar_progress":
            receipt["collar_reached"] = arrived
        return receipt

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        tools.skills.mine_dfs = return_slice
        if owned_storage:
            tools.skills.remember_placed_storage("chest", chest, "overworld")
        result = json.loads(tools.mc_skill_mine_dfs(action="return_collar"))

    assert result["stop_reason"] == stop_reason
    if arrived or owned_storage:
        assert result["inventory_cleaned"] == [{"item": "cobblestone", "count": initial - 192}]
        assert bag == 192
    if arrived:
        assert sum(drops) == 140 and len(moves) == 1 and math.dist(origin, position) >= 2.8
        assert result["pos_after"] == position
    else:
        assert not (drops or moves or looks) and result["pos_after"] == origin
        if owned_storage:
            assert result["inventory_cleanup"]["method"] == "owned_storage" and stored == 136
        else:
            assert result["inventory_cleanup"]["error"] == "cleanup_return_route_active"
            assert "inventory_cleaned" not in result and bag == initial

import json
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("followup", ["new_floor", "same_gap", "same_failed_approach", "shifted_stance"])
def test_mining_pickup_cooldown_rechecks_changed_routes(monkeypatch, followup):
    monkeypatch.setattr(time, "sleep", lambda _: None)
    stand = [528633.5, 55, 588664.4]
    drop = [528635.1, 55, 588665.9]
    stones = [[528634, 55, 588664], [528635, 55, 588664]]
    dug = []
    moves = []
    supported = followup in {"same_failed_approach", "shifted_stance"}
    after_mining = False
    collected = False

    def handler(request):
        nonlocal collected
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            items = [{"name": "stone_pickaxe", "count": 1}]
            if collected:
                items.append({"name": "cobblestone", "count": 1})
            result = {"items": items}
        elif route == "status":
            result = {"pos": drop if collected else stand, "dimension": "overworld", "on_ground": True}
        elif route == "find_blocks":
            result = {"blocks": [{"name": "stone", "pos": p, "dist": i + 1}
                                 for i, p in enumerate(stones) if p not in dug]}
        elif route == "equip":
            result = {"equipped": "stone_pickaxe"}
        elif route == "dig":
            dug.append(body["pos"])
            result = {"dug": "stone", "gained": {}}
        elif route == "get_block":
            x, y, z = body["pos"]
            has_floor = y == 54 and (supported or (x, z) == (528633, 588664))
            result = {"name": "stone" if has_floor else "air"}
        elif route == "get_entities":
            result = {"entities": [] if collected else [{"id": 3081720, "item": "cobblestonex1", "pos": drop}]}
        elif route == "move_to":
            assert supported
            moves.append(body)
            collected = after_mining
            result = {"pos": drop if collected else stand}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        mine = json.loads(tools.mc_skill_mine_blocks(["stone"], count=2, radius=8))
        assert mine["dug_count"] == 2 and mine["error"] == "no_drops_collected"
        assert mine["nearby_drops"] == [{"item": "cobblestonex1", "pos": drop}]
        assert len(moves) == int(supported)

        after_mining = True
        if followup == "new_floor":
            supported = True
        elif followup == "shifted_stance":
            stand[0] -= 0.25  # Still within the original block.
        prior_moves = len(moves)
        pickup = json.loads(tools.mc_skill_collect_drops(radius=6, max_pickups=10, item_types=["cobblestone"]))

    if followup in {"new_floor", "shifted_stance"}:
        assert len(moves) == prior_moves + 1
        assert pickup["ok"] and pickup["gained"] == {"cobblestone": 1}
        assert pickup["moved_to"][0]["pos"] == drop
    else:
        assert len(moves) == prior_moves and pickup["attempts"] == []
        assert not pickup["gained"]
        assert pickup["skipped"][0]["reason"] == ("unsafe_route" if followup == "same_gap" else "retry_cooldown")

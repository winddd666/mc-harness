import json
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.geofence import VoidGeofence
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


@pytest.mark.parametrize("depth", [2, 3])
@pytest.mark.parametrize("supported", [False, True])
def test_low_wood_pickup_requires_a_locally_supported_approach(monkeypatch, depth, supported):
    monkeypatch.setattr(time, "sleep", lambda _: None)
    upper = [424777.5, 78, 365283.5]
    drop = [424777.9, 76, 365283.7] if depth == 2 else [424778.1, 75, 365283.9]
    landing = [424776.5, drop[1], 365283.5]
    actual_pos = upper
    collected = False
    moves = []

    def handler(request):
        nonlocal actual_pos, collected
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": actual_pos, "dimension": "overworld", "alive": True, "on_ground": True}
        elif route == "inventory":
            result = {"items": [{"name": "dark_oak_log", "count": 1}] if collected else []}
        elif route == "get_entities":
            result = {"entities": [] if collected else [{"id": 3133607, "item": "dark_oak_logx1", "pos": drop}]}
        elif route == "get_block":
            x, y, z = body["pos"]
            floor = y == drop[1] - 1 and (supported or (x, z) == (424776, 365283))
            result = {"name": "dirt" if floor else "air"}
        elif route == "move_to":
            assert supported and actual_pos == landing
            actual_pos = [body[axis] for axis in ("x", "y", "z")]
            moves.append(actual_pos)
            collected = True
            result = {"pos": actual_pos}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        upper_result = json.loads(tools.mc_skill_collect_drops(radius=6, item_types=["dark_oak_log", "oak_log"]))
        assert not moves and not upper_result["gained"]
        assert upper_result["pos_after"] == upper
        assert upper_result["skipped"][0]["reason"] == "height_difference"
        assert upper_result["skipped"][0]["height_difference"] == -depth
        assert upper_result["nearest_unreachable_drop"]["pos"] == drop
        assert "已确认" in upper_result["approach_hint"]
        assert "mc_skill_staircase" not in upper_result["approach_hint"]

        actual_pos = landing  # A separate, already confirmed dry stair approach.
        lower_result = json.loads(tools.mc_skill_collect_drops(radius=6, item_types=["dark_oak_log", "oak_log"]))
        bag = json.loads(tools.mc_inventory())["result"]["items"]

    if supported:
        assert moves == [drop]
        assert lower_result["ok"] and lower_result["gained"] == {"dark_oak_log": 1}
        assert bag == [{"name": "dark_oak_log", "count": 1}]
    else:
        assert not moves and not bag
        assert lower_result["attempted_pickups"] == 0
        assert lower_result["pos_after"] == landing
        assert lower_result["skipped"][0]["reason"] == "unsafe_route"


@pytest.mark.parametrize("terrain", ["dry_step", "gap", "water", "airborne", "fence", "two_steps"])
def test_targeted_pickup_can_descend_only_from_a_supported_dry_step(monkeypatch, terrain):
    monkeypatch.setattr(time, "sleep", lambda _: None)
    bx, by, bz = 373009, 39, 395011
    position = [bx + 0.65, by, bz + 0.5]
    drop = [bx + 2.65, by - (2 if terrain == "two_steps" else 1), bz + 0.5]
    fence = VoidGeofence(center_x=position[0], center_z=position[2], radius=1.25, margin=0) if terrain == "fence" else None
    moves = []
    collected = False

    def handler(request):
        nonlocal collected, position
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": position, "dimension": "overworld", "on_ground": terrain != "airborne"}
        elif route == "inventory":
            result = {"items": [{"name": "raw_iron", "count": 1}] if collected else []}
        elif route == "get_entities":
            result = {"entities": [] if collected else [{"id": 3316033, "item": "raw_ironx1", "pos": drop}]}
        elif route == "get_block":
            x, y, z = body["pos"]
            name = "air"
            if z == bz:
                if x <= bx and y == by - 1:
                    name = "stone"
                elif x > bx and y == drop[1] - 1 and terrain != "gap":
                    name = "water" if terrain == "water" else "stone"
            result = {"name": name}
        elif route == "move_to":
            assert terrain == "dry_step"
            moves.append(body)
            position = [body[k] for k in ("x", "y", "z")]
            collected = True
            result = {"pos": position}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot, geofence=fence)
        outcome = json.loads(tools.mc_skill_collect_drops(radius=6, max_pickups=1, item_types=["raw_iron"]))
        bag = json.loads(tools.mc_inventory())["result"]["items"]

    if terrain == "dry_step":
        assert outcome["ok"] and outcome["gained"] == {"raw_iron": 1}
        assert bag == [{"name": "raw_iron", "count": 1}]
        assert outcome["moved_to"][0]["pos"] == drop
        move, = moves
        assert [move[k] for k in ("x", "y", "z")] == drop and move["range"] == 0.25
        assert move["stop_on"] == ["hurt", "death"] and move["timeout"] <= 1600
    else:
        assert not moves and not bag and not outcome["gained"]
        assert outcome["attempted_pickups"] == 0
        assert outcome["skipped"][0]["reason"] == ("height_difference" if terrain == "two_steps" else "unsafe_route")

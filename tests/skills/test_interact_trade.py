from tests.skills._common import *  # noqa: F401,F403
from tests.skills._common import _SurfaceScoutBackend

@pytest.mark.parametrize("scene", [
    "view_approach", "view_moved", "view_unconfirmed", "view_far", "view_six",
    "trade_near", "trade_approach", "trade_fence", "trade_walks_after_view", "trade_open_failure",
    "trade_offer_changed", "trade_partial", "trade_timeout",
])
def test_merchant_window_rechecks_approach_and_never_replays_uncertain_trade(monkeypatch, scene) -> None:
    from mc_agent.harness.geofence import VoidGeofence
    from mc_agent.harness.mc_tools import McToolset

    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    initial_distance = {
        "view_six": 6.0, "view_approach": 3.5, "view_unconfirmed": 3.5, "view_far": 9.0, "trade_approach": 12.0, "trade_fence": 12.0,
    }.get(scene, 2.0)
    merchant = [initial_distance, 64.0, 0.0]
    pos = [0.0, 64.0, 0.0]
    bag = {"emerald": 1, "bread": 0}
    calls = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        calls.append(route)
        if route == "get_entities":
            distance = 12.0 if scene == "trade_approach" else math.dist(merchant, pos)
            result = {"entities": [{"id": 17, "name": "villager", "pos": merchant, "dist": distance}]}
        elif route == "status":
            result = {"pos": list(pos), "alive": True, "on_ground": True}
        elif route == "move_to":
            assert body == {
                "entity_id": 17, "range": 1.5,
                "timeout": 4200 if scene in {"trade_approach", "view_six"} else 1800, "stop_on": ["hurt", "death"],
            }
            if scene != "view_unconfirmed":
                pos[0] = merchant[0] - 1.5
            if scene == "view_approach":
                return httpx.Response(200, json={"ok": False, "error": {
                    "code": "movement_not_confirmed", "message": "position receipt incomplete",
                }})
            result = {"pos": pos}
        elif route == "view":
            assert body == {"target": {"entity_id": 17}}
            assert math.dist(merchant, pos) <= 2.5
            first = calls.count("view") == 1
            if first and scene in {"view_moved", "trade_walks_after_view"}:
                merchant[0] = 3.5
                if scene == "view_moved":
                    return httpx.Response(200, json={"ok": False, "error": {"code": "out_of_reach", "message": "villager walked away"}})
            output = "apple" if scene == "trade_offer_changed" and not first else "bread"
            result = {"window": "merchant", "options": [
                {"index": 0, "give": [{"name": "emerald", "count": 1}], "get": {"name": output, "count": 6}, "available": True},
            ]}
        elif route == "act":
            assert body == {"target": {"entity_id": 17}, "ops": [{"op": "select", "option": 0, "times": 1}]}
            assert math.dist(merchant, pos) <= 2.5
            if calls.count("act") == 1 and scene in {"trade_open_failure", "trade_offer_changed"}:
                merchant[0] = 3.5
                return httpx.Response(200, json={"ok": False, "error": {"code": "out_of_reach", "message": "before opening"}})
            assert bag["emerald"] == 1
            bag.update(emerald=0, bread=6)
            done = [{"op": "select", "times": 1}]
            if scene == "trade_partial":
                return httpx.Response(200, json={"ok": False, "error": {
                    "code": "out_of_reach", "message": "after selection", "failed_op": 0, "done": done,
                }})
            if scene == "trade_timeout":
                clock[0] += request.extensions["timeout"]["read"]
                raise httpx.ReadTimeout("ambiguous selection", request=request)
            result = {"done": done}
        elif route == "stop":
            result = {"released": True}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot, geofence=VoidGeofence(radius=16 if scene == "trade_fence" else 32))
        raw = json.dumps(tools.skills.merchant_window_view(17, None, max_duration_s=14)) if scene == "view_six" else tools.mc_window_view(entity_id=17) if scene.startswith("view") else tools.mc_skill_trade(entity_id=17, option=0)
        result = json.loads(raw)

    assert calls.count("move_to") == int(scene in {
        "view_approach", "view_moved", "view_unconfirmed", "view_six", "trade_approach",
        "trade_walks_after_view", "trade_open_failure", "trade_offer_changed",
    })
    no_trade = scene.startswith("view") or scene == "trade_fence"
    assert calls.count("act") == (0 if no_trade else 2 if scene == "trade_open_failure" else 1)
    if scene in {"view_unconfirmed", "view_far"}:
        assert result["error"]["code"] == "out_of_reach" and "view" not in calls
    elif scene == "trade_fence":
        assert result["error"] == "void_geofence_blocked" and "view" not in calls
    elif scene == "trade_offer_changed":
        assert result["error"] == "trade_changed" and bag == {"emerald": 1, "bread": 0}
    elif scene == "trade_partial":
        assert result["error"] == "out_of_reach" and result["done"] == [{"op": "select", "times": 1}]
        assert bag == {"emerald": 0, "bread": 6}
    elif scene == "trade_timeout":
        assert result["error"]["code"] == "trade_time_budget" and result["error"]["action_released"] is True
        assert calls[-2:] == ["act", "stop"] and bag == {"emerald": 0, "bread": 6}
    else:
        assert result["ok"]
        if scene.startswith("view"):
            assert result["result"]["options"][0]["get"]["name"] == "bread"
        else:
            assert result["done"] == [{"op": "select", "times": 1}] and bag == {"emerald": 0, "bread": 6}


@pytest.mark.parametrize("action, op", [
    ("GET", "take"), (" withdraw ", "take"), ("store", "put"), ("deposit", "put"),
])
def test_skill_container_normalizes_action_aliases(action, op) -> None:
    from mc_agent.harness.mc_tools import McToolset

    sent = []
    pos = [1, 64, 0]

    def handler(request):
        if request.url.path.endswith("/get_block"):
            return httpx.Response(200, json={"ok": True, "result": {"name": "chest", "pos": pos}})
        assert request.url.path.endswith("/window/act")
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {"done": []}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_container(
            [{"item": "iron_ingot", "count": 2}], action=action, x=pos[0], y=pos[1], z=pos[2],
        ))

    assert result["ok"] is True
    assert result["action"] == op
    assert sent == [{"target": {"pos": pos}, "ops": [
        {"op": op, "item": "iron_ingot", "count": 2, "from" if op == "take" else "to": "container"},
    ]}]


@pytest.mark.parametrize("items, options, message", [
    ([], {"action": "take", "block": "chest"}, "物品名和数量"),
    ([{"item": "iron_ingot", "count": 2}], {"action": "take", "x": 1}, "完整坐标"),
    ([{"item": "iron_ingot", "count": 2}], {"action": "inspect", "block": "chest"}, "mc_window_view"),
    ([{"item": "iron_ingot", "count": 2}], {"block": "chest"}, "action"),
    ([{"item": "wheat", "count": 1}, {"item": "coal", "items": 20}], {"action": "store", "block": "chest"}, "count"),
])
def test_skill_container_explains_invalid_requests_without_opening(items, options, message) -> None:
    from mc_agent.harness.mc_tools import McToolset

    def handler(request):
        raise AssertionError(request.url.path)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_container(items, **options))

    assert result["ok"] is False
    assert result["error"] == "bad_args"
    assert message in result["message"]


def test_skill_container_registry_requires_an_action() -> None:
    from mc_agent.harness.mc_tools import McToolset

    def handler(request):
        raise AssertionError(request.url.path)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        registry = McToolset(bot).registry()
        call = {"function": {"name": "mc_skill_container", "arguments": json.dumps({
            "items": [{"item": "iron_ingot", "count": 16}], "x": -6401, "y": 67, "z": -6380,
        })}}
        result = registry.execute(call)

    assert "必填：action, items" in result


def test_skill_container_marks_confirmed_transfers_on_batch_failure() -> None:
    from mc_agent.harness.mc_tools import McToolset

    stored = {}
    calls = []

    def handler(request):
        if request.url.path.endswith("/get_block"):
            return httpx.Response(200, json={"ok": True, "result": {"name": "chest"}})
        assert request.url.path.endswith("/window/act")
        ops = json.loads(request.content)["ops"]
        calls.append(ops)
        done = []
        for op in ops:
            if op["item"] == "gold_ingot":
                return httpx.Response(200, json={"ok": False, "error": {
                    "code": "missing_item", "message": "no gold_ingot in inventory", "failed_op": 2, "done": done,
                }})
            stored[op["item"]] = op["count"]
            done.append({"op": "put", "put": op["item"], "count": op["count"], "to": "container"})
        raise AssertionError("batch should fail after the first two transfers")

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_container(
            [{"item": "diamond_pickaxe"}, {"item": "diamond", "count": 4},
             {"item": "gold_ingot", "count": 16}, {"item": "wheat", "count": 24}],
            action="store", x=-7032, y=123, z=5801,
        ))

    assert len(calls) == 1 and stored == {"diamond_pickaxe": 1, "diamond": 4}
    assert result["ok"] is False and result["error"] == "missing_item"
    assert result["partial_transfer"] is True and result["requires_replan"] is True
    assert result["failed_op"] == 2 and {entry["put"]: entry["count"] for entry in result["done"]} == stored
    assert "done" in result["message"] and "复查" in result["message"]


@pytest.mark.parametrize("block, observed, error", [
    ("minecraft:furnace", "furnace", "unsupported_container_target"),
    (None, "minecraft:furnace", "unsupported_container_target"),
    ("chest", "furnace", "unsupported_container_target"),
    (None, "blast_furnace", "unsupported_container_target"),
    ("smoker", None, "unsupported_container_target"),
    ("furnace", "chest", "container_target_mismatch"),
    ("barrel", "chest", "container_target_mismatch"),
    (None, "air", "unsupported_container_target"),
    (None, "", "container_target_unconfirmed"),
])
def test_skill_container_rejects_wrong_window_before_transfer(block, observed, error) -> None:
    from mc_agent.harness.mc_tools import McToolset

    pos = [37752, -42, -33035]
    coordinates = dict(zip(("x", "y", "z"), pos)) if observed is not None else {}
    furnace_output = 5
    inventory = 0
    writes = []

    def handler(request):
        nonlocal furnace_output, inventory
        route = request.url.path.removeprefix("/api/v1/")
        body = json.loads(request.content) if request.content else {}
        if route == "get_block":
            assert body == {"pos": pos}
            result = {"name": observed, "pos": pos}
        elif route == "status":
            result = {"pos": [37753.5, -42, -33035.5], "dimension": "overworld", "alive": True}
        elif route == "events":
            result = {"events": []}
        elif route == "window/view":
            assert body["target"]["pos"] == pos
            result = {"window": "furnace", "sections": {"output": [{"name": "iron_ingot", "count": furnace_output}]}}
        elif route == "window/act":
            assert body["target"]["pos"] == pos
            writes.extend(body["ops"])
            assert writes == [{"op": "take", "from": "output", "count": 5}]
            inventory, furnace_output = furnace_output, 0
            result = {"done": [{"op": "take", "from": "output", "took": {"iron_ingot": inventory}}]}
        elif route == "inventory":
            result = {"items": [{"name": "iron_ingot", "count": inventory}]}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        batch = json.loads(tools.mc_skill_container(
            [{"item": "iron_ingot", "count": 5, "section": "output"}], action="take", block=block, **coordinates,
        ))
        assert not batch["ok"] and batch["error"] == error and batch["done"] == []
        assert not writes and furnace_output == 5 and inventory == 0
        if observed in {"furnace", "minecraft:furnace", "blast_furnace"} or block == "smoker":
            assert "mc_window_act" in batch["message"] and "output" in batch["message"]
        if observed == "furnace":
            view = json.loads(tools.mc_window_view(block="furnace", **coordinates))
            assert view["ok"] and view["result"]["sections"]["output"][0]["count"] == 5
            take = json.loads(tools.mc_window_act(
                [{"op": "take", "from": "output", "count": 5}], block="furnace", **coordinates,
            ))
            assert take["ok"] and take["result"]["done"][0]["took"] == {"iron_ingot": 5}
            assert furnace_output == 0 and inventory == 5
            assert json.loads(tools.mc_inventory())["result"]["items"] == [{"name": "iron_ingot", "count": 5}]


def test_brew_bottle_alias_accepts_water_bottle_shape() -> None:
    from mc_agent.skills.library import _window_item_entries

    entries = _window_item_entries([{"item": "minecraft:water_bottle", "slot": 0}])
    assert entries == [{"item": "potion", "potion": "water", "count": 1, "slot": 0}]


def test_brew_missing_item_reports_inventory_counts() -> None:
    def handler(request):
        path = request.url.path
        if path.endswith("/window/act"):
            return httpx.Response(
                200, json={"ok": False, "error": {"code": "missing_item", "message": "no blaze_powder"}}
            )
        if path.endswith("/inventory"):
            return httpx.Response(200, json={"ok": True, "result": {"items": [{"name": "cobblestone", "count": 5}]}})
        raise AssertionError(path)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = MacroSkills(bot).brew_once(
            "nether_wart",
            bottles=[{"item": "water_bottle"}],
            fuel_item="blaze_powder",
            block="brewing_stand",
            x=10,
            y=64,
            z=10,
            wait=False,
        )
    assert result["ok"] is False
    assert result["error"] == "missing_item"
    assert result["inventory"]["cobblestone"] == 5
    assert "inventory" in result["message"]


def test_brew_no_window_reports_wrong_block_at_coordinates() -> None:
    """r16 brewing used a coordinate that actually held cobblestone."""
    calls = []

    def handler(request):
        path = request.url.path
        calls.append(path)
        if path.endswith("/window/act"):
            return httpx.Response(
                200, json={"ok": False, "error": {"code": "no_window", "message": "cobblestone did not open a GUI"}}
            )
        if path.endswith("/get_block"):
            return httpx.Response(200, json={"ok": True, "result": {"name": "cobblestone"}})
        raise AssertionError(path)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = MacroSkills(bot).brew_once(
            "nether_wart",
            bottles=[{"item": "potion", "count": 1}],
            block="brewing_stand",
            x=10,
            y=64,
            z=10,
            wait=False,
        )
    assert result["ok"] is False
    assert result["error"] == "window_target_mismatch"
    assert result["actual"] == "cobblestone"
    assert len(calls) == 2
    assert calls[0].endswith("/window/act")
    assert calls[1].endswith("/get_block")


def test_merchant_trade_chases_moving_villager_over_multiple_attempts() -> None:
    from mc_agent.harness.mc_tools import McToolset

    pos = [0.0, 64.0, 0.0]
    villager = [6.0, 64.0, 0.0]
    move_calls = 0

    def handler(request):
        nonlocal move_calls
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "get_entities":
            assert body.get("radius") == 64
            return httpx.Response(200, json={"ok": True, "result": {"entities": [
                {"id": 17, "name": "villager", "pos": list(villager), "dist": math.dist(pos, villager)},
            ]}})
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "alive": True}})
        if route == "move_to":
            move_calls += 1
            if move_calls == 1:
                # Villager keeps walking away during first approach -> still 4.2m apart
                pos[0] = 5.0
                villager[0] = 9.2
            else:
                # Second chase catches up within 1.5m
                pos[0] = villager[0] - 1.4
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos)}})
        if route == "view":
            return httpx.Response(200, json={"ok": True, "result": {
                "window": "merchant",
                "options": [{"index": 0, "give": [{"name": "wheat", "count": 20}], "get": {"name": "emerald", "count": 1}, "available": True}],
            }})
        if route == "act":
            return httpx.Response(200, json={"ok": True, "result": {"done": [{"op": "select", "times": 1}]}})
        raise AssertionError(route)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_skill_trade(entity_id=17))

    assert res["ok"] is True
    assert res["entity_id"] == 17
    assert move_calls == 2


def test_merchant_trade_observes_villager_beyond_32m() -> None:
    from mc_agent.harness.mc_tools import McToolset

    pos = [0.0, 64.0, 0.0]
    villager = [40.0, 64.0, 0.0]

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "get_entities":
            assert body.get("radius") == 64
            return httpx.Response(200, json={"ok": True, "result": {"entities": [
                {"id": 42, "name": "villager", "pos": list(villager), "dist": math.dist(pos, villager)},
            ]}})
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "alive": True}})
        if route == "move_to":
            pos[0] = villager[0] - 1.5
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos)}})
        if route == "view":
            return httpx.Response(200, json={"ok": True, "result": {
                "window": "merchant",
                "options": [{"index": 0, "give": [{"name": "stick", "count": 32}], "get": {"name": "emerald", "count": 1}, "available": True}],
            }})
        if route == "act":
            return httpx.Response(200, json={"ok": True, "result": {"done": [{"op": "select", "times": 1}]}})
        raise AssertionError(route)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_skill_trade(entity_id=42))

    assert res["ok"] is True
    assert res["entity_id"] == 42


@pytest.mark.parametrize("primary_failure", ["no_window", "no_affordable_trade"])
def test_merchant_trade_falls_back_to_nearby_villager_when_unspecified(primary_failure: str) -> None:
    from mc_agent.harness.mc_tools import McToolset

    pos = [0.0, 64.0, 0.0]
    villagers = {
        17: [1.5, 64.0, 0.0],
        18: [8.0, 64.0, 0.0],
    }

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "get_entities":
            ents = [
                {"id": vid, "name": "villager", "pos": list(vpos), "dist": math.dist(pos, vpos)}
                for vid, vpos in villagers.items()
            ]
            return httpx.Response(200, json={"ok": True, "result": {"entities": ents}})
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "alive": True}})
        if route == "move_to":
            eid = body["entity_id"]
            pos[0] = villagers[eid][0] - 1.2
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos)}})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [{"name": "stick", "count": 32}]}})
        if route == "view":
            eid = body["target"]["entity_id"]
            if eid == 17:
                if primary_failure == "no_window":
                    return httpx.Response(200, json={"ok": False, "error": {"code": "no_window", "message": "unemployed"}})
                return httpx.Response(200, json={"ok": True, "result": {
                    "window": "merchant",
                    "options": [{"index": 0, "give": [{"name": "emerald", "count": 3}], "get": {"name": "cod_bucket", "count": 1}, "available": False}],
                }})
            return httpx.Response(200, json={"ok": True, "result": {
                "window": "merchant",
                "options": [{"index": 0, "give": [{"name": "stick", "count": 32}], "get": {"name": "emerald", "count": 1}, "available": True}],
            }})
        if route == "act":
            assert body["target"]["entity_id"] == 18
            return httpx.Response(200, json={"ok": True, "result": {"done": [{"op": "select", "times": 1}]}})
        raise AssertionError(route)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_skill_trade(entity_id=17))

    assert res["ok"] is True
    assert res["entity_id"] == 18
    assert res["switched_from_entity_id"] == 17
    assert res["tried_entity_ids"] == [17, 18]


def test_merchant_trade_does_not_switch_when_option_is_explicit() -> None:
    from mc_agent.harness.mc_tools import McToolset

    pos = [0.0, 64.0, 0.0]

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        if route == "get_entities":
            return httpx.Response(200, json={"ok": True, "result": {"entities": [
                {"id": 17, "name": "villager", "pos": [1.5, 64.0, 0.0], "dist": 1.5},
                {"id": 18, "name": "villager", "pos": [2.0, 64.0, 0.0], "dist": 2.0},
            ]}})
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "alive": True}})
        if route == "view":
            return httpx.Response(200, json={"ok": False, "error": {"code": "no_window", "message": "unemployed"}})
        raise AssertionError(route)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_skill_trade(entity_id=17, option=0))

    assert res["ok"] is False
    assert res["error"] == "no_window"


def test_merchant_trade_unaffordable_reports_exact_craft_actions_and_emerald_only_hint() -> None:
    from mc_agent.harness.mc_tools import McToolset

    pos = [0.0, 64.0, 0.0]

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "get_entities":
            return httpx.Response(200, json={"ok": True, "result": {"entities": [
                {"id": 17, "name": "villager", "pos": [1.5, 64.0, 0.0], "dist": 1.5},
                {"id": 18, "name": "villager", "pos": [2.0, 64.0, 0.0], "dist": 2.0},
            ]}})
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "alive": True}})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [
                {"name": "wheat", "count": 8},
                {"name": "hay_block", "count": 2},
            ]}})
        if route == "view":
            eid = body["target"]["entity_id"]
            if eid == 17:
                return httpx.Response(200, json={"ok": True, "result": {
                    "window": "merchant",
                    "options": [{"index": 0, "give": [{"name": "emerald", "count": 3}], "get": {"name": "cod_bucket", "count": 1}, "available": False}],
                }})
            return httpx.Response(200, json={"ok": True, "result": {
                "window": "merchant",
                "options": [{"index": 0, "give": [{"name": "wheat", "count": 20}], "get": {"name": "emerald", "count": 1}, "available": False}],
            }})
        raise AssertionError(route)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_skill_trade(entity_id=17))

    assert res["ok"] is False
    assert res["error"] == "no_affordable_trade"
    # Prefers villager 18 because it has actionable craft_actions
    assert res["entity_id"] == 18
    assert res["craft_actions"] == [{"item": "wheat", "count": 18, "source": "hay_block"}]
    assert res["relevant_inventory"] == {"wheat": 8, "hay_block": 2}
    assert len(res["tried_merchants"]) == 2



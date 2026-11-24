from tests.skills._common import *  # noqa: F401,F403
from tests.skills._common import _SurfaceScoutBackend


def test_same_life_preempted_furnace_writes_resume_only_confirmed_material() -> None:
    from mc_agent.harness.mc_tools import McToolset
    from mc_agent.harness.world_memory import WorldMemory

    furnace = [424999, 58, 343010]
    bag = {"raw_iron": 1, "coal": 1, "stick": 2, "spruce_planks": 4}
    output = 2
    writes = []
    take_done = [{"op": "take", "from": "output", "took": {"iron_ingot": 1}}]

    def handler(request):
        nonlocal output
        route = request.url.path.rsplit("/", 1)[-1]
        if route == "inventory":
            result = {"items": [{"name": item, "count": n} for item, n in bag.items() if n], "empty_slots": 30}
        elif route == "status":
            result = {"pos": [424999.6, 57, 343009.5], "dimension": "overworld", "health": 20, "food": 20}
        elif route == "find_blocks":
            result = {"blocks": [{"name": "furnace", "pos": furnace, "dist": 1.3}]}
        else:
            body = json.loads(request.content)
            assert body["target"] == {"pos": furnace}
            if route == "view":
                result = {"sections": {"input": [], "output": [{"name": "iron_ingot", "count": output}]},
                          "info": {"burning": False}}
            else:
                assert route == "act"
                ops = body["ops"]
                assert ops == [{"op": "take", "from": "output", "count": output}]
                writes.append(ops)
                output -= 1
                bag["iron_ingot"] = bag.get("iron_ingot", 0) + 1
                if len(writes) == 1:
                    return httpx.Response(200, json={"ok": False, "error": {"code": "interrupted", "done": take_done}})
                result = {"done": take_done}
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        memory = WorldMemory()
        tools = McToolset(bot, world_memory=memory)
        transfer = tools.skills.record_preempted_smelt_transfer
        transfer(furnace, "overworld", [])
        assert memory.get_in_conversion_counts() == {}
        transfer(furnace, "overworld", [
            {"op": "put", "put": "raw_iron", "count": 2, "to": "input"},
            {"op": "put", "put": "coal", "count": 1, "to": "fuel"},
        ])
        assert memory.get_in_conversion_counts() == {"iron_ingot": 2}
        pending = json.loads(tools.mc_skill_smelt("raw_iron", count=3, fuel_item="coal"))
        assert pending["error"] == "pending_smelt_batch" and pending["pending_count"] == 2 and not writes

        bag.pop("raw_iron")
        interrupted = json.loads(tools.mc_skill_smelt("raw_iron", count=3, fuel_item="coal"))
        assert interrupted["error"]["code"] == "interrupted" and len(writes) == 1
        transfer(furnace, "the_nether", take_done)
        transfer(furnace, "overworld", [{"op": "take", "from": "input", "took": {"iron_ingot": 1}}])
        assert memory.get_in_conversion_counts() == {"iron_ingot": 2}
        transfer(furnace, "overworld", take_done)
        transfer(furnace, "overworld", take_done)
        assert memory.get_in_conversion_counts() == {"iron_ingot": 1}

        resumed = json.loads(tools.mc_skill_smelt("raw_iron", count=3, fuel_item="coal"))
        assert resumed["ok"] and resumed["resumed_pending_batch"]
        assert resumed["collected"] == [{"name": "iron_ingot", "count": 1}]
        assert bag["iron_ingot"] == len(writes) == 2 and output == 0
        assert memory.get_in_conversion_counts() == {}


@pytest.mark.parametrize("receipt", ["confirmed", "unconfirmed", "partial_error"])
def test_partial_smelt_hands_off_same_furnace_output_to_window_tools(monkeypatch, receipt) -> None:
    from mc_agent.harness.mc_tools import McToolset

    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    furnace = [186840, 18, 184384]
    bag = {"raw_iron": 6, "coal": 1, "stick": 2, "spruce_planks": 1}
    loaded = output = 0
    writes = []

    def window():
        return {
            "window": "furnace", "target": "furnace",
            "sections": {
                "input": [{"name": "raw_iron", "count": loaded}] if loaded else [],
                "output": [{"name": "iron_ingot", "count": output}] if output else [],
            },
            "info": {"burning": loaded > 0},
        }

    def handler(request):
        nonlocal loaded, output
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": [{"name": item, "count": n} for item, n in bag.items() if n]}
        elif route == "status":
            result = {"pos": [186839.5, 18.0, 184384.5], "dimension": "overworld", "health": 20, "food": 20}
        elif route == "find_blocks":
            result = {"blocks": [{"name": "furnace", "pos": furnace, "dist": 1}]}
        elif route == "view":
            assert body["target"] == {"pos": furnace}
            result = window()
        elif route == "act":
            assert body["target"] == {"pos": furnace}
            ops = body["ops"]
            writes.append(ops)
            if ops[0]["op"] == "put":
                assert ops == [
                    {"op": "put", "item": "raw_iron", "count": 6, "to": "input"},
                    {"op": "put", "item": "coal", "count": 1, "to": "fuel"},
                ]
                bag["raw_iron"] = bag["coal"] = 0
                loaded = 6
                result = {"done": [{"op": "put", "put": "raw_iron", "to": "input", "count": loaded}]}
            else:
                assert ops[0] == {"op": "take", "from": "output"} and output == 6
                done = []
                if receipt != "unconfirmed":
                    bag["iron_ingot"] = output
                    done.append({"op": "take", "from": "output", "took": {"iron_ingot": output}})
                    output = 0
                if receipt == "partial_error":
                    assert len(ops) == 2 and ops[1]["from"] == "invalid"
                    return httpx.Response(200, json={"ok": False, "error": {
                        "code": "bad_section", "done": done, "window": window(),
                    }})
                result = {"done": done, "window": window()}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    target = {"block": "furnace", "x": furnace[0], "y": furnace[1], "z": furnace[2]}
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        tools._episode_deadline_mono = 14.0
        partial = json.loads(tools.mc_skill_smelt("raw_iron", count=6))
        assert partial["error"] == "partial_smelt" and partial["collected"] == []
        assert partial["furnace_pos"] == furnace and len(writes) == 1
        assert partial["next_actions"] == [
            {"name": "mc_window_view", "arguments": target},
            {"name": "mc_window_act", "arguments": {**target, "ops": [{"op": "take", "from": "output"}]}},
        ]
        bag["raw_iron"] = 1
        pending = json.loads(tools.mc_skill_smelt("raw_iron"))
        assert pending["error"] == "pending_smelt_batch" and pending["pending_count"] == 6
        assert pending["next_actions"] == partial["next_actions"] and len(writes) == 1

        loaded, output = 0, 6
        tools.world_memory.register_conversion_job(
            pos=furnace, input_item="raw_iron", output_item="iron_ingot", count=2,
            dim="the_nether", kind="sync_furnace",
        )
        inspect, take = partial["next_actions"]
        view = json.loads(getattr(tools, inspect["name"])(**inspect["arguments"]))
        assert view["result"]["sections"]["output"] == [{"name": "iron_ingot", "count": 6}]
        if receipt == "partial_error":
            take["arguments"]["ops"].append({"op": "take", "from": "invalid"})
        result = json.loads(getattr(tools, take["name"])(**take["arguments"]))

        assert len(writes) == 2
        assert result["ok"] is (receipt != "partial_error")
        confirmed = receipt != "unconfirmed"
        assert bag.get("iron_ingot", 0) == (6 if confirmed else 0)
        assert bag["stick"] == 2 and bag["spruce_planks"] == 1
        assert output == (0 if confirmed else 6)
        assert tools.world_memory.get_in_conversion_counts(dim="overworld") == ({} if confirmed else {"iron_ingot": 6})
        assert tools.world_memory.get_in_conversion_counts(dim="the_nether") == {"iron_ingot": 2}


@pytest.mark.parametrize("refill_when", ["first_call", "surplus_log", "retry", "no_spare_fuel", "different_input"])
def test_sync_smelt_refills_tracked_furnace_without_reloading_input(monkeypatch, refill_when):
    from mc_agent.harness.mc_tools import McToolset

    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    furnace = [280043, 112, 285199]
    bag = {"raw_iron": 3, "coal": 1, "stick": 2, "spruce_planks": 6 if refill_when == "first_call" else 1}
    if refill_when == "surplus_log":
        bag.update(spruce_planks=0, spruce_log=2)
    loaded = output = 0
    loaded_item = "raw_iron"
    writes = []
    immediate = refill_when in {"first_call", "surplus_log"}
    refill = {"item": "spruce_planks", "count": 2} if immediate else {"item": "coal", "count": 1}

    def window():
        return {"window": "furnace", "sections": {
            "input": [{"name": loaded_item, "count": loaded}] if loaded else [],
            "fuel": [],
            "output": [{"name": "iron_ingot", "count": output}] if output else [],
        }, "info": {"burning": False}}

    def handler(request):
        nonlocal loaded, output
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": [{"name": item, "count": n} for item, n in bag.items() if n]}
        elif route == "status":
            result = {"pos": [280042.5, 112.0, 285199.5], "dimension": "overworld", "health": 20, "food": 20}
        elif route == "find_blocks":
            result = {"blocks": [{"pos": furnace, "dist": 1}]}
        elif route == "view":
            assert body["target"] == {"pos": furnace}
            result = window()
        elif route == "craft":
            assert refill_when == "surplus_log" and body["item"] == "spruce_planks"
            bag["spruce_log"] -= 1
            bag["spruce_planks"] += 4
            result = {"crafted": "spruce_planks"}
        elif route == "act":
            assert body["target"] == {"pos": furnace}
            ops = body["ops"]
            writes.append(ops)
            if len(writes) == 1:
                assert ops == [
                    {"op": "put", "item": "raw_iron", "count": 3, "to": "input"},
                    {"op": "put", "item": "coal", "count": 1, "to": "fuel"},
                ]
                bag["raw_iron"] = bag["coal"] = 0
                loaded, output = 2, 1
                result = {}
            elif ops[0]["op"] == "put":
                assert ops == [{"op": "put", **refill, "to": "fuel"}] and loaded == 2
                assert bag[refill["item"]] >= refill["count"]
                bag[refill["item"]] -= refill["count"]
                output += loaded
                loaded = 0
                result = {"done": ops, "window": window()}
            else:
                assert ops == [{"op": "take", "from": "output", "count": output}] and output > 0
                bag["iron_ingot"] = bag.get("iron_ingot", 0) + output
                result = {"done": [{"took": {"iron_ingot": output}}]}
                output = 0
                result["window"] = window()
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        initial = json.loads(tools.mc_skill_smelt("raw_iron", count=3))
        if not immediate:
            assert initial["error"] == "partial_smelt" and initial["furnace_state"] == "needs_fuel"
            assert bag["raw_iron"] == 0 and bag["iron_ingot"] == 1 and len(writes) == 2
            assert tools.world_memory.get_in_conversion_counts() == {"iron_ingot": 2}
            if refill_when == "retry":
                bag["coal"] = 1
            if refill_when == "different_input":
                loaded_item = "raw_gold"
                bag["coal"] = 1
            result = json.loads(tools.mc_skill_smelt("raw_iron", count=3))
            assert result["resumed_pending_batch"] and result["requested_count"] == 2
        else:
            result = initial
        if refill_when == "different_input":
            assert result["error"] == "furnace_batch_mismatch" and result["requires_replan"]
            assert len(writes) == 2 and bag["coal"] == 1
        elif refill_when == "no_spare_fuel":
            assert result["error"] == "partial_smelt" and result["furnace_state"] == "needs_fuel"
            assert "先补煤或额外木料" in result["message"]
            assert tools.world_memory.get_in_conversion_counts() == {"iron_ingot": 2}
            assert len(writes) == 2 and loaded == 2 and bag["iron_ingot"] == 1
        else:
            assert result["ok"] and result["refilled_fuel"] == refill
            assert bag["iron_ingot"] == 3 and not tools.world_memory.get_in_conversion_counts()
            assert sum(len(ops) for ops in writes if ops[0]["op"] == "put") == 3
    assert bag["stick"] == 2
    if refill_when == "surplus_log":
        assert bag["spruce_log"] == 1 and bag["spruce_planks"] == 2
    else:
        assert bag["spruce_planks"] == (4 if refill_when == "first_call" else 1)


@pytest.mark.parametrize("fuel_put_failed", [False, True])
def test_skill_smelt_recovers_tracked_output_before_mining(monkeypatch, fuel_put_failed) -> None:
    from mc_agent.harness.mc_tools import McToolset

    now = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(time, "sleep", lambda delay: now.__setitem__(0, now[0] + delay))
    furnace = [1, 64, 0]
    phase = "smelt"
    takes = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "act":
            assert body["target"]["pos"] == furnace
            op = body["ops"][0]
            if op["op"] == "put":
                done = [{"op": "put", "to": "input", "put": "raw_iron", "count": 6}]
                if fuel_put_failed:
                    return httpx.Response(200, json={"ok": False, "error": {
                        "code": "section_full", "message": "fuel slot occupied", "done": done,
                    }})
            else:
                takes.append(phase)
                # The take receipt is authoritative when the preview is stale.
                done = [{"op": "take", "from": "output", "took": {"iron_ingot": 5 if phase == "smelt" else 1}}]
            result = {"done": done}
        elif route == "view":
            assert body["target"]["pos"] == furnace
            if phase == "mine":
                now[0] += 1.0
            result = {"sections": {
                "input": [{"name": "raw_iron", "count": 1}] if phase == "smelt" else [],
                "output": [{"name": "iron_ingot", "count": 6 if phase == "smelt" else 1}],
            }, "info": {"burning": phase == "smelt"}}
        else:
            result = {
                "inventory": {"items": [{"name": "raw_iron", "count": 6}, {"name": "coal", "count": 1}]},
                "find_blocks": {"blocks": [{"name": "furnace", "pos": furnace, "dist": 1}]},
                "status": {
                    "pos": [0.5, 64.0, 0.5], "health": 20, "food": 20,
                    "dimension": "the_nether" if phase == "other_dimension" else "overworld",
                },
            }[route]
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        toolset = McToolset(bot)
        result = json.loads(toolset.mc_skill_smelt("raw_iron", count=6))
        jobs = toolset.world_memory.get_conversion_jobs()
        assert [(j["pos"], j["dim"], j["output_item"], j["remaining"]) for j in jobs] == [
            (furnace, "overworld", "iron_ingot", 6 if fuel_put_failed else 1),
        ]
        if fuel_put_failed:
            assert result["error"]["code"] == "section_full"
            assert result["error"]["furnace_pos"] == furnace
            assert takes == []
            return
        assert result["error"] == "partial_smelt"
        assert result["collected"] == [{"name": "iron_ingot", "count": 5}]

        def mine(**kwargs):
            assert takes == (["smelt", "mine"] if phase == "mine" else ["smelt"])
            assert kwargs["max_duration_s"] == (31.0 if phase == "mine" else 32.0)
            return {"ok": True}

        monkeypatch.setattr(toolset.skills, "mine_dfs", mine)
        phase = "other_dimension"
        assert json.loads(toolset.mc_skill_mine_dfs(target="diamond"))["ok"]
        phase = "mine"
        result = json.loads(toolset.mc_skill_mine_dfs(target="diamond"))
        assert result["furnace_recovered"] == {"pos": furnace, "took": {"iron_ingot": 1}}
        assert toolset.world_memory.get_conversion_jobs() == []


@pytest.mark.parametrize("receipt", ["empty", "absent", "no_took", "inventory_timeout", "take_timeout"])
def test_skill_smelt_keeps_4_plus_2_job_until_empty_take_receipt_is_verified(receipt) -> None:
    from mc_agent.harness.mc_tools import McToolset

    furnace = [-12268, 31, -6065]
    phase = "load"
    owned = 0
    fail_inventory = False
    operations = []

    def handler(request):
        nonlocal owned, fail_inventory
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            if fail_inventory:
                fail_inventory = False
                raise httpx.ReadTimeout("offline post-take inventory read", request=request)
            result = {"items": [
                {"name": "raw_iron", "count": 6}, {"name": "coal", "count": 1},
                {"name": "iron_ingot", "count": owned},
            ]}
        elif route == "status":
            result = {"pos": [-12267.5, 31.0, -6064.5], "health": 20, "food": 20, "dimension": "overworld"}
        elif route == "find_blocks":
            result = {"blocks": [{"pos": furnace, "dist": 1.0}]}
        elif route == "view":
            count = {"load": 6, "waiting": 0, "empty_receipt": 2, "confirmed": max(0, 6 - owned)}[phase]
            result = {"sections": {"output": [{"name": "iron_ingot", "count": count}] if count else []}}
        elif route == "stop":
            result = {"released": True}
        elif route == "act":
            assert body["target"]["pos"] == furnace
            op = body["ops"][0]
            operations.append((phase, op["op"]))
            if phase == "load" and op["op"] == "put":
                result = {"done": [{"put": "raw_iron", "count": 6, "to": "input"}]}
            elif phase == "load":
                owned += 4
                result = {"done": [{"took": {"iron_ingot": 4}}]}
            else:
                if phase == "confirmed":
                    owned += 2
                    if receipt == "take_timeout":
                        raise httpx.ReadTimeout("offline lost take response", request=request)
                    fail_inventory = receipt == "inventory_timeout"
                result = {
                    "absent": {},
                    "no_took": {"done": [{"op": "take"}]},
                }.get(receipt, {"done": []})
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        first = json.loads(tools.mc_skill_smelt("raw_iron", count=6))
        assert first["collected"] == [{"name": "iron_ingot", "count": 4}]
        assert tools.world_memory.get_in_conversion_counts() == {"iron_ingot": 2}
        phase = "waiting"
        if receipt == "take_timeout":
            repeated = json.loads(tools.mc_skill_smelt("raw_iron", count=2))
            assert repeated["error"] == "pending_smelt_batch"
            assert repeated["furnace_pos"] == furnace and repeated["pending_count"] == 2
        assert tools.skills.collect_nearby_smelt_output(5.0) is None
        phase = "empty_receipt"
        assert tools.skills.collect_nearby_smelt_output(5.0) is None
        assert tools.world_memory.get_in_conversion_counts() == {"iron_ingot": 2}
        phase = "confirmed"
        if receipt in {"inventory_timeout", "take_timeout"}:
            assert tools.skills.collect_nearby_smelt_output(5.0) is None
            assert tools.world_memory.get_in_conversion_counts() == {"iron_ingot": 2}
        assert tools.skills.collect_nearby_smelt_output(5.0) == {"pos": furnace, "took": {"iron_ingot": 2}}
        assert tools.skills.collect_nearby_smelt_output(5.0) is None
        assert tools.world_memory.get_conversion_jobs() == []
        assert operations == [("load", "put"), ("load", "take"), ("empty_receipt", "take"), ("confirmed", "take")]


@pytest.mark.parametrize("code", ["no_window", "missing_item"])
def test_skill_smelt_tries_a_second_nearby_furnace_only_after_open_failure(code) -> None:
    from mc_agent.harness.mc_tools import McToolset

    near = [-5284, 42, -7713]
    alternate = [-5284, 43, -7713]
    far = [-5284, 49, -7713]
    actions = []

    def handler(request):
        operation = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if operation == "act":
            actions.append(body)
            if body["target"]["pos"] == near:
                return httpx.Response(200, json={
                    "ok": False, "error": {"code": code, "message": "furnace action failed"},
                })
        if operation == "view":
            assert body["target"]["pos"] == alternate
        responses = {
            "inventory": {"items": [{"name": "cobblestone", "count": 12}, {"name": "coal", "count": 2}]},
            "find_blocks": {"blocks": [
                {"pos": far, "dist": 9.1}, {"pos": alternate, "dist": 3.1}, {"pos": near, "dist": 2.2},
            ]},
            "status": {"pos": [-5283.5, 40, -7712.3], "health": 20, "food": 20},
            "act": {"done": [{"took": {"stone": 12}}]} if operation == "act" and body["ops"][0]["op"] == "take" else {},
            "view": {"sections": {"output": [{"name": "stone", "count": 12}]}},
        }
        return httpx.Response(200, json={"ok": True, "result": responses[operation]})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        toolset = McToolset(bot)
        result = json.loads(toolset.mc_skill_smelt("cobblestone", count=12, fuel_item="coal"))
        assert toolset.world_memory.get_conversion_jobs() == []

    if code == "no_window":
        assert [action["target"]["pos"] for action in actions] == [near, alternate, alternate]
        assert actions[0]["ops"] == actions[1]["ops"]
        assert actions[2]["ops"] == [{"op": "take", "from": "output", "count": 12}]
        assert result["ok"] is True
        assert result["furnace_pos"] == alternate
    else:
        assert [action["target"]["pos"] for action in actions] == [near]
        assert result["error"]["code"] == code


@pytest.mark.parametrize("site", ["new_empty", "new_burning", "new_lit", "new_with_fuel", "reused"])
def test_skill_smelt_only_reclaims_its_empty_unlit_underground_furnace(site) -> None:
    from mc_agent.harness.mc_tools import McToolset

    furnace = [1, 27, 0]
    present = site == "reused"
    burning = False
    fuel_left = False
    output = 0
    digs = []

    def handler(request):
        nonlocal present, burning, fuel_left, output
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            result = {"items": [
                {"name": "raw_iron", "count": 2}, {"name": "coal", "count": 1},
                {"name": "furnace", "count": int(not present)}, {"name": "stone_pickaxe", "count": 1},
            ]}
        elif route == "status":
            result = {
                "pos": [0.5, 27.0, 0.5], "health": 20, "food": 20,
                "dimension": "overworld", "on_ground": True,
            }
        elif route == "find_blocks":
            result = {"blocks": [{"pos": furnace, "dist": 1}]} if present else {"blocks": []}
        elif route == "place":
            present = True
            result = {"pos": furnace, "placed": "furnace"}
        elif route == "act":
            assert body["target"]["pos"] == furnace and present
            if body["ops"][0]["op"] == "put":
                output = 2
                result = {"done": [{"op": "put", "put": "raw_iron", "count": 2, "to": "input"}]}
            else:
                output = 0
                burning = site == "new_burning"
                fuel_left = site == "new_with_fuel"
                result = {"done": [{"op": "take", "took": {"iron_ingot": 2}}]}
        elif route == "view":
            assert body["target"]["pos"] == furnace and present
            result = {
                "window": "furnace", "info": {"burning": burning},
                "sections": {"input": [], "fuel": [{"name": "coal", "count": 1}] if fuel_left else [],
                             "output": [{"name": "iron_ingot", "count": output}] if output else []},
            }
        elif route == "get_block":
            x, y, z = body["pos"]
            if body["pos"] == furnace and present:
                result = {"name": "furnace", "properties": {"lit": site == "new_lit"}}
            else:
                recess = y in (27, 28) and (x, z) in {(0, 0), (1, 0)}
                result = {"name": "air" if recess else "stone"}
        elif route == "dig":
            assert present and not burning and not fuel_left and not output
            assert body["pos"] == furnace and body["collect"] is True
            digs.append(body["pos"])
            present = False
            result = {"dug": "furnace", "gained": {"furnace": 1}}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        result = json.loads(tools.mc_skill_smelt("raw_iron", count=2))
        assert result["ok"] is True
        if site == "new_empty":
            assert result["furnace_cleanup"] == {"pos": furnace, "removed": True, "recovered": 1}
            assert digs == [furnace]
        elif site == "new_burning":
            assert not digs
            burning = False
            recovered = tools.skills.collect_nearby_smelt_output(5.0)
            assert recovered["furnace_cleanup"] == {"pos": furnace, "removed": True, "recovered": 1}
            assert tools.skills.collect_nearby_smelt_output(5.0) is None
        else:
            assert not digs and present


def test_skill_smelt_stops_pending_furnace_view_after_timeout(monkeypatch) -> None:
    from mc_agent.harness.mc_tools import McToolset

    now = 0.0
    monkeypatch.setattr(time, "monotonic", lambda: now)
    calls = []

    def handler(request):
        nonlocal now
        route = request.url.path.rsplit("/", 1)[-1]
        calls.append(route)
        if route == "view":
            if calls.count(route) == 1:
                now += request.extensions["timeout"]["read"]
                raise httpx.ReadTimeout("furnace view action still pending", request=request)
            return httpx.Response(200, json={
                "ok": False, "error": {"code": "busy", "message": "running window_view"},
            })
        responses = {
            "inventory": {"items": [{"name": "raw_iron", "count": 6}, {"name": "coal", "count": 1}]},
            "find_blocks": {"blocks": [{"name": "furnace", "pos": [1, 64, 0], "dist": 1}]},
            "status": {"pos": [0.5, 64, 0.5], "health": 20, "food": 20},
            "act": {},
            "stop": {"released": False},
        }
        return httpx.Response(200, json={"ok": True, "result": responses[route]})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        toolset = McToolset(bot)
        result = json.loads(toolset.mc_skill_smelt("raw_iron", count=6, fuel_item="coal"))
        assert toolset.world_memory.get_in_conversion_counts() == {"iron_ingot": 6}

    assert now == pytest.approx(48.0)
    assert calls.count("act") == 1
    assert calls.count("view") == 1
    assert calls[-2:] == ["view", "stop"]
    assert result["error"] == "partial_smelt"
    assert result["fuel"] == {"item": "coal", "count": 1}
    assert result["collected"] == []


def test_sync_iron_smelt_takes_ready_pick_material_before_an_oversized_batch_finishes(monkeypatch) -> None:
    from mc_agent.harness.mc_tools import McToolset

    now = 0.0
    monkeypatch.setattr(time, "monotonic", lambda: now)

    def sleep(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(time, "sleep", sleep)
    furnace = [356940, 12, 404128]
    table = [356939, 12, 404129]
    bag = {"raw_iron": 11, "coal": 2, "stick": 2, "crafting_table": 1}
    unprocessed = produced = 0
    writes = []
    held = {}
    views = 0

    def window():
        return {
            "window": "furnace", "info": {"burning": bool(unprocessed)},
            "sections": {
                "input": [{"name": "raw_iron", "count": unprocessed}] if unprocessed else [],
                "fuel": [{"name": "coal", "count": 1}] if unprocessed else [],
                "output": [{"name": "iron_ingot", "count": produced}] if produced else [],
            },
        }

    def handler(request):
        nonlocal unprocessed, produced, views
        route = request.url.path.rsplit("/", 1)[-1]
        if route == "status":
            result = {"pos": [356939.5, 12, 404128.5], "dimension": "overworld", "health": 20, "food": 20}
        elif route == "inventory":
            result = {"items": [{"name": item, "count": n} for item, n in bag.items() if n], "empty_slots": 21, "held": held}
        elif route == "find_blocks":
            types = json.loads(request.content)["types"]
            result = {"blocks": [{"pos": table if types == ["crafting_table"] else furnace, "dist": 1}]}
        elif route == "craft":
            assert json.loads(request.content) == {"item": "iron_pickaxe", "count": 1}
            assert bag["iron_ingot"] == 3 and bag["stick"] == 2
            bag.update(iron_ingot=0, stick=0, iron_pickaxe=1)
            result = {"crafted": "iron_pickaxe", "gained": 1}
        elif route == "equip":
            assert json.loads(request.content) == {"item": "iron_pickaxe", "slot": "hand"}
            assert bag["iron_pickaxe"] == 1
            held.update(name="iron_pickaxe", count=1)
            result = {"held": held}
        elif route == "stop":
            result = {"released": False}
        else:
            body = json.loads(request.content)
            assert body["target"] == {"pos": furnace}
            if route == "view":
                views += 1
                if views == 1:
                    sleep(34.0)
                    unprocessed, produced = 8, 3
                elif unprocessed and request.extensions["timeout"]["read"] <= 12.0:
                    sleep(request.extensions["timeout"]["read"])
                    raise httpx.ReadTimeout("mock extra poll reaches its cap", request=request)
                result = window()
            else:
                assert route == "act"
                writes.append(body["ops"])
                if body["ops"][0]["op"] == "put":
                    unprocessed = bag["raw_iron"]
                    bag["raw_iron"] = bag["coal"] = 0
                    result = {}
                else:
                    assert body["ops"] == [{"op": "take", "from": "output", "count": produced}]
                    taken, produced = produced, 0
                    bag["iron_ingot"] = bag.get("iron_ingot", 0) + taken
                    result = {"done": [{"took": {"iron_ingot": taken}}], "window": window()}
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        partial = json.loads(tools.mc_skill_smelt("raw_iron", count=11))
        assert partial["ok"] and "error" not in partial and partial["furnace_state"] == "processing"
        assert partial["batch_complete"] is False and partial["remaining_count"] == 8
        assert partial["collected"] == [{"name": "iron_ingot", "count": 3}]
        assert partial["enough_for_iron_pickaxe"] is True and now == 34.0
        assert tools.world_memory.get_in_conversion_counts() == {"iron_ingot": 8}
        assert bag["iron_ingot"] == 3 and bag["raw_iron"] == 0 and unprocessed == 8
        crafted = json.loads(tools.mc_skill_craft_gear("iron_pickaxe"))
        assert crafted["ok"] and crafted["gained"] == 1 and crafted["equipped_slot"] == "hand"
        assert tools.world_memory.get_in_conversion_counts() == {"iron_ingot": 8}

        produced, unprocessed = unprocessed, 0
        final = json.loads(tools.mc_skill_smelt("raw_iron", count=11))
        assert final["ok"] and final["resumed_pending_batch"]
        assert final["collected"] == [{"name": "iron_ingot", "count": 8}]
        assert tools.world_memory.get_in_conversion_counts() == {}

    assert [ops[0]["op"] for ops in writes] == ["put", "take", "take"]
    assert bag["iron_ingot"] == 8 and bag["iron_pickaxe"] == 1 and bag["crafting_table"] == 1


def test_smelt_collect_survives_read_timeout() -> None:
    """BUG-035: a transient ReadTimeout in world-job collection killed the run."""
    from mc_agent.harness.world_memory import WorldMemory

    def handler(request):
        path = request.url.path.rsplit("/", 1)[-1]
        if path == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": [1000.5, 64.0, 1000.5], "dimension": "overworld"}})
        if path == "move_to":
            return httpx.Response(200, json={"ok": True, "result": {}})
        if path == "view":
            raise httpx.ReadTimeout("offline furnace timeout", request=request)
        raise AssertionError(path)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        skills.world_memory = WorldMemory()
        result = skills.smelt_collect(furnace_pos=[1000, 64, 1000], wait_remaining_s=0)
    assert result["ok"] is False
    assert result["failures"]
    assert result["failures"][0]["error"] == "ReadTimeout"


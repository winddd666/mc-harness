import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.harness.world_memory import WorldMemory


@pytest.mark.parametrize("case, pending", [
    ("confirmed", 9), ("partial", 2), ("mixed", 3), ("unconfirmed", 0),
    ("new_life", 0), ("other_dimension", 0), ("other_window", 0),
])
def test_manual_furnace_load_resumes_from_confirmed_same_life_receipts(case, pending):
    pos = [7813, 14, 2668]
    loaded = 2 if case == "partial" else 3 if case == "mixed" else 9
    old_output = 3 if case == "mixed" else 0
    bag = {"raw_iron": 9, "coal": 9}
    status = {"pos": [7814.5, 14, 2668.5], "dimension": "overworld", "last_death": 1,
              "ready": True, "alive": True, "health": 20, "food": 20, "on_ground": True}
    put = {"op": "put", "item": "raw_iron", "to": "input", "count": 9}
    fuel = {"op": "put", "item": "coal", "to": "fuel", "count": 9}
    ops = [{"op": "take", "from": "output", "count": old_output}, put, fuel] if old_output else [put, fuel]
    window_type = "chest" if case == "other_window" else "furnace"
    writes = []
    views = []
    output = 0

    def window():
        return {"window": window_type, "info": {"burning": False},
                "sections": {"input": [], "fuel": [], "output": [{"name": "iron_ingot", "count": output}] if output else []}}

    def handle(request):
        nonlocal output
        route = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "inventory":
            result = {"items": [{"name": name, "count": count} for name, count in bag.items() if count]}
        elif route == "get_block":
            assert payload == {"pos": pos}
            result = {"name": window_type}
        elif route == "find_blocks":
            result = {"blocks": [{"pos": pos, "dist": 1.5}]}
        elif route == "view":
            views.append(payload["target"])
            assert payload["target"] == {"pos": pos}
            result = window()
        elif route == "act":
            assert payload["target"] == {"pos": pos}
            writes.append(payload["ops"])
            if len(writes) == 1:
                assert writes[0] == ops
                output = loaded
                if case == "partial":
                    bag["raw_iron"] -= loaded
                else:
                    bag.clear()
                done = []
                if old_output:
                    done.append({"op": "take", "from": "output", "took": {"iron_ingot": old_output}})
                    bag["iron_ingot"] = old_output
                done += [{"op": "put", "put": "raw_iron", "to": "input", "count": loaded},
                         {"op": "put", "put": "coal", "to": "fuel", "count": 9}]
                if case == "partial":
                    return httpx.Response(200, json={"ok": False, "error": {"code": "missing_item", "done": done[:1]}})
                if case == "unconfirmed":
                    done[0]["count"] = True
                if case == "new_life":
                    status["last_death"] += 1
                if case == "other_dimension":
                    status["dimension"] = "the_nether"
                result = {"done": done, "window": window()}
            else:
                assert output == pending
                assert writes[-1] == [{"op": "take", "from": "output", "count": pending}]
                bag["iron_ingot"] = bag.get("iron_ingot", 0) + output
                result = {"done": [{"op": "take", "from": "output", "took": {"iron_ingot": output}}]}
                output = 0
        else:
            raise AssertionError((route, payload))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        memory = WorldMemory()
        if old_output:
            memory.register_conversion_job(pos=pos, input_item="raw_iron", output_item="iron_ingot", count=2,
                                           dim="overworld", kind="sync_furnace")
        tools = McToolset(bot, world_memory=memory)
        receipt = json.loads(tools.mc_window_act(ops=ops, block="furnace", x=pos[0], y=pos[1], z=pos[2]))
        assert receipt["ok"] is (case != "partial")
        assert memory.get_in_conversion_counts() == ({"iron_ingot": pending} if pending else {})
        if case == "partial":
            rejected = json.loads(tools.mc_skill_smelt("raw_iron", count=9))
            assert rejected["error"] == "pending_smelt_batch" and rejected["pending_count"] == 2
            assert bag == {"raw_iron": 7, "coal": 9}
            assert len(writes) == 1 and views == []
            bag.clear()  # The next episode resumes the same batch with an empty bag.
        result = json.loads(tools.mc_skill_smelt("raw_iron", count=9))
        if pending:
            assert result["ok"] and result["resumed_pending_batch"]
            assert result["collected"] == [{"name": "iron_ingot", "count": pending}]
            assert bag["iron_ingot"] == pending + old_output
            assert len(writes) == 2 and views and output == 0
        else:
            assert result["error"] == "missing_ingredients"
            assert len(writes) == 1 and views == []
        assert memory.get_in_conversion_counts() == {}

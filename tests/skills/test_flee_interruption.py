import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.harness.mc_tools import McToolset
from mc_agent.harness.world_memory import WorldMemory
from mc_agent.skills.mining_dfs import MiningDFSEngine, ShaftEdge, ShaftNode


@pytest.mark.parametrize("case", ["shaft_hurt", "shaft_receipt", "shaft_declined", "open_death", "open_unknown"])
def test_flee_stops_on_movement_interrupt_without_replaying(monkeypatch, case):
    origin = [0.5, 30, 1.5]
    interrupted = [0.5, 30.4, 1.25]
    position = origin.copy()
    writes = []
    receipt = {
        "ok": False, "requires_replan": True, "mode": "retreat_shaft", "stop_reason": "hurt",
        "pos_before": origin, "pos_after": interrupted,
    }

    if case in {"shaft_receipt", "shaft_declined"}:
        shaft_result = receipt if case == "shaft_receipt" else {"ok": False, "reason": "not_in_shaft"}
        monkeypatch.setattr(MiningDFSEngine, "retreat_into_shaft", lambda *args, **kwargs: shaft_result)

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": position, "dimension": "overworld", "alive": True, "ready": True,
                      "on_ground": True, "health": 20}
        elif route == "get_block":
            block = body["pos"]
            result = {"name": "stone" if block[1] < 30 or (case == "shaft_hurt" and block == [0, 30, 0]) else "air"}
        elif route in {"events", "get_entities", "inventory"}:
            result = {{"events": "events", "get_entities": "entities", "inventory": "items"}[route]: []}
        else:
            assert route == "control" and not writes
            writes.append(body)
            if case == "shaft_declined":
                position[2] -= 7
                result = {"pos": position}
            elif case == "shaft_hurt":
                assert body["jump"] is True and body["stop_on"] == ["hurt", "death"]
                result = {"interrupted_by": "hurt", "pos": interrupted}
            elif case == "open_death":
                assert body["stop_on"] == ["death"]
                result = {"interrupted_by": "death", "pos": interrupted}
            else:
                assert case == "open_unknown"
                result = {"interrupted_by": "death"}
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot, world_memory=WorldMemory())
        engine = tools.skills.mining_dfs
        if case.startswith("shaft"):
            assert engine.run(action="status")["ok"]
            collar, lower = (0, 31, 0), (0, 30, 1)
            engine.nodes = {
                1: ShaftNode(1, "collar", collar, None, None, []),
                2: ShaftNode(2, "spine", lower, 1, ShaftEdge("spine_forward", "south", [collar, lower]), []),
            }
            engine.collar_node_id, engine.active_node_id = 1, 2
        guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
        result = json.loads(guard.run_tool_with_reflex("mc_skill_flee", lambda: tools.mc_skill_flee(distance=20)))
        if case.startswith("shaft"):
            assert engine.active_node_id == 2

    assert len(writes) == (0 if case == "shaft_receipt" else 1)
    if case == "shaft_receipt":
        assert result == receipt
    elif case == "shaft_declined":
        assert result["ok"] and result["mode"] == "flee" and result["moved_dist"] == 7.0
    else:
        reason = "hurt" if case == "shaft_hurt" else "life_changed"
        assert result["ok"] is False and result["requires_replan"] is True
        assert result["stop_reason"] == reason
        assert (result.get("error") or {}).get("code", result.get("reason")) == reason
        assert result["pos_before"] == origin
        if case == "open_unknown":
            assert result["pos_after"] is None and result["last_confirmed_pos"] == origin
        else:
            assert result["pos_after"] == interrupted

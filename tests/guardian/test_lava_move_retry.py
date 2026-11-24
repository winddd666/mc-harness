import json
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("case", [
    "same_goal", "mid_move_contact", "brief_contact", "narrower_range", "explicit_height", "wider_range", "another_goal", "new_life",
    "elsewhere", "expired", "burn_only",
])
def test_recent_lava_contact_blocks_only_the_same_nearby_move(monkeypatch, case):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    status = {
        "pos": [32812.5, 57, -19983.5], "dimension": "overworld", "last_death": {"t": 1},
        "health": 20, "ready": True, "alive": True, "on_ground": True, "in_lava": False, "in_water": False,
    }
    goal = {"x": 32809, "z": -19989}
    contact = [32809.2, 52.2, -19985.3]
    shore = [32810.7, 57, -19982.6]
    history, moves, escapes, emitted = [], [], [], []

    def touch_lava():
        status.update(pos=contact, health=16, on_ground=False, in_lava=case not in {"brief_contact", "burn_only"})
        history.append({"seq": 1, "type": "hurt", "source": "on_fire" if case == "burn_only" else "lava"})

    def handle(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "status":
            result = dict(status)
        elif endpoint == "events":
            since = int(request.url.params.get("since", "0"))
            result = {"events": [event for event in history if event["seq"] > since]}
        elif endpoint == "move_to":
            moves.append(json.loads(request.content))
            if len(moves) == 1:
                if case == "mid_move_contact":
                    touch_lava()
                return httpx.Response(409, json={"ok": False, "error": {"code": "interrupted", "message": "hurt"}})
            result = {"pos": status["pos"]}
        elif endpoint == "inventory":
            result = {"items": []}
        elif endpoint == "stop":
            result = {"released": True}
        elif endpoint == "get_entities":
            result = {"entities": []}
        else:
            assert endpoint == "get_block"
            result = {"name": "air"}
        return httpx.Response(200, json={"ok": True, "result": result})

    def escape(**_kwargs):
        escapes.append(status["pos"])
        status.update(pos=shore, in_lava=False, on_ground=True)
        return {"ok": True, "in_lava": False, "pos_after": shore}

    with BotSession("cached", bot_username="Bot", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        guard = GenerationGuard(bot, EventSink(emitted.append), checkpoint=lambda: None)
        monkeypatch.setattr(guard.combat_env, "escape_lava", escape)

        def move(**target):
            return guard.run_tool_with_reflex("mc_move_to", lambda: tools.mc_move_to(**target))

        first = move(**goal)
        if case != "mid_move_contact":
            assert json.loads(first)["error"]["code"] == "interrupted"
            touch_lava()
            guard.stabilize_after_tools([first])
        else:
            assert json.loads(first)["reflex_mode"] == "lava_escape"
        assert len(moves) == 1
        assert escapes == ([] if case == "burn_only" else [contact])
        if case == "burn_only":
            status.update(pos=shore, on_ground=True)
        if case == "new_life":
            status["last_death"] = {"t": 2}
        if case == "elsewhere":
            status["pos"] = [32820.7, 57, -19982.6]
        if case == "expired":
            clock[0] += 31

        retry = dict(goal)
        if case == "explicit_height":
            retry["y"] = 57
        elif case == "wider_range":
            retry["range"] = 4
        elif case == "narrower_range":
            retry["range"] = 1
        elif case == "another_goal":
            retry["x"] += 2
        result = json.loads(move(**retry))

    if case in {"same_goal", "mid_move_contact", "brief_contact", "narrower_range"}:
        assert len(moves) == 1
        assert result["requires_replan"] and result["error"]["code"] == "lava_route_reentry"
        assert result["error"]["lava_contact"] == contact
        blocked, = [event for event in emitted if event["type"] == "guardian.lava_move_retry_blocked"]
        assert blocked["target"] == [goal["x"], None, goal["z"]]
    else:
        assert len(moves) == 2 and result["ok"]

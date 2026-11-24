import json
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("case", ["hard_first", "soft_then_hard", "soft", "carried_pickaxe", "held_pickaxe"])
def test_staircase_descent_checks_known_rock_before_digging(monkeypatch, case):
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    origin = [34030.3, 30, 21029.5]
    status = {"pos": origin, "on_ground": True, "alive": True, "ready": True, "dimension": "overworld"}
    first_face = (34031, 30, 21029)
    second_face = (34032, 29, 21029)
    terrain = {
        (34030, 29, 21029): "stone", (34031, 28, 21029): "stone", (34032, 27, 21029): "stone",
        first_face: "dirt" if case in {"soft", "soft_then_hard"} else "stone",
        second_face: "deepslate",
    }
    pickaxe = {"name": "stone_pickaxe", "count": 1}
    if case == "held_pickaxe":
        status["held"] = pickaxe
    actions = []

    def handle(request):
        clock[0] += 0.006
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "status":
            result = status
        elif route == "inventory":
            result = {"items": [pickaxe] if case == "carried_pickaxe" else []}
        elif route == "get_block":
            result = {"name": terrain.get(tuple(body["pos"]), "air")}
        elif route == "equip":
            actions.append(("equip", body["item"]))
            status["held"] = pickaxe
            result = {"held": pickaxe}
        elif route == "dig":
            pos = tuple(body["pos"])
            actions.append(("dig", pos))
            block = terrain.get(pos, "air")
            if block != "dirt" and not status.get("held"):
                clock[0] += request.extensions["timeout"]["read"]
                raise httpx.ReadTimeout("offline bare-hand rock timeout", request=request)
            result = {"dug": terrain.pop(pos)}
        elif route == "move_to":
            status["pos"] = [body[key] for key in ("x", "y", "z")]
            actions.append(("move_to", status["pos"]))
            result = {"pos": status["pos"]}
        elif route == "stop":
            actions.append(("stop", None))
            result = {"released": True}
        else:
            raise AssertionError((route, body))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        result = json.loads(tools.mc_skill_staircase(
            direction="east", vertical="down", steps=2 if case == "soft_then_hard" else 1, stop_on_ore=False,
        ))

    if case in {"hard_first", "soft_then_hard"}:
        blocked_pos = first_face if case == "hard_first" else second_face
        assert not result["ok"] and result["requires_replan"]
        assert result["stop_reason"] == result["error"]["code"] == "tool_tier_insufficient"
        assert result["last_error"]["pos"] == list(blocked_pos)
        assert result["last_error"]["block"] == terrain[blocked_pos]
        assert result["last_error"]["required_tier"] == 1
        assert result["steps_done"] == result["dug_count"] == int(case == "soft_then_hard")
        if case == "hard_first":
            assert not actions and clock[0] - 100.0 < 0.2
        else:
            assert actions == [("dig", first_face), ("move_to", status["pos"])]
            assert result["pos_after"] == status["pos"] and status["pos"][1] == 29
        return

    assert result["ok"] and result["steps_done"] == result["dug_count"] == 1
    expected = [("dig", first_face), ("move_to", status["pos"])]
    if case == "carried_pickaxe":
        expected.insert(0, ("equip", "stone_pickaxe"))
    assert actions == expected

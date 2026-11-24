import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset
from mc_agent.skills.macro import gather


def test_harvest_prefers_verified_grounded_trunk_over_closer_floating_log():
    floating = [2, 64, 0]
    trunk = [5, 63, 0]
    digs = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        data = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": [0.5, 64, 0.5], "on_ground": True, "dimension": "overworld"}
        elif route == "inventory":
            result = {"items": []}
        elif route == "find_blocks":
            result = {"blocks": [
                {"name": "oak_log", "pos": floating, "dist": 2},
                {"name": "oak_log", "pos": trunk, "dist": 5},
            ]}
        elif route == "get_block":
            result = {"name": "rooted_dirt" if data["pos"] == [5, 62, 0] else "air"}
        elif route == "dig":
            digs.append(data["pos"])
            result = {"dug": "oak_log", "gained": {"oak_log": 1}}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).mc_skill_harvest_logs(target_logs=1))
    assert result["ok"] and result["gained"] == {"oak_log": 1}
    assert digs == [trunk]


@pytest.mark.parametrize("reset", ["ttl", "stance"])
def test_harvest_skips_failed_high_trunk_column_across_calls(monkeypatch, reset):
    clock = [0.]
    monkeypatch.setattr(gather.time, "monotonic", lambda: clock[0])
    first, another, orphan = [4, 68, 0], [7, 68, 0], [2, 69, 0]
    candidates = [first, another]
    standing = [0.5, 64, 0.5]

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        data = json.loads(request.content) if request.content else {}
        if route == "status":
            result = {"pos": standing, "on_ground": True, "dimension": "overworld"}
        elif route == "inventory":
            result = {"items": []}
        elif route == "find_blocks":
            result = {"blocks": [{"name": "oak_log", "pos": target} for target in candidates]}
        elif route == "get_block":
            x, y, z = data["pos"]
            connected = z == 0 and x in {4, 7} and y in {67, 68}
            result = {"name": "oak_log" if connected else ("air" if y >= 68 else "water")}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)

        def harvest():
            return json.loads(tools.mc_skill_harvest_logs(target_logs=1))

        assert harvest()["log_approach"]["log"] == first
        # The next scan returns a different Y in the same blocked tree column.
        candidates[:] = [[4, 69, 0], another, orphan]
        assert harvest()["log_approach"]["log"] == another
        skip = harvest()
        assert skip["stop_reason"] == "unreachable_targets" and "log_approach" not in skip
        assert skip["log_selection"] == {"cooldown_columns": 2, "isolated_high_logs": 1}
        candidates[:] = [first]
        if reset == "ttl":
            clock[0] += 61
        else:
            standing[0] -= 4
        assert harvest()["log_approach"]["log"] == first

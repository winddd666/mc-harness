import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.harness.mc_tools import McToolset, sensing


@pytest.mark.parametrize("tool", ["mc_window_view", "mc_window_act"])
@pytest.mark.parametrize("timeout_kind", ["slow_path", "connection_closed"])
def test_ordinary_window_uses_remaining_episode_budget_once(monkeypatch, tool, timeout_kind):
    now = [78.55]
    finish = now[0] + 7.915
    monkeypatch.setattr(sensing.time, "monotonic", lambda: now[0])
    routes = []

    def handler(request):
        route = request.url.path.removeprefix("/api/v1/")
        routes.append(route)
        timeout = request.extensions["timeout"]
        assert 0 < timeout["read"] < 4.0
        assert now[0] + sum(timeout.values()) <= finish - 4.0 + 1e-6
        if route == "stop":
            now[0] += 0.05
            return httpx.Response(200, json={"ok": True, "result": {"released": True}})
        payload = json.loads(request.content)
        assert payload["target"] == {"pos": [402777, 68, 415606]}
        if timeout_kind == "connection_closed":
            raise httpx.RemoteProtocolError("reply lost after dispatch", request=request)
        now[0] += timeout["read"]
        raise httpx.ReadTimeout("a 25.506s route exceeded the read cap", request=request)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        tools._episode_deadline_mono = finish
        args = {"block": "crafting_table", "x": 402777, "y": 68, "z": 415606}
        if tool == "mc_window_act":
            args["ops"] = [{"op": "take", "from": "output"}]
        result = json.loads(getattr(tools, tool)(**args))

    assert result["stop_reason"] == result["error"]["code"] == "window_time_budget"
    assert result["ok"] is False and result["requires_replan"] and result["action_released"]
    assert routes == [tool.removeprefix("mc_").replace("_", "/"), "stop"]
    assert now[0] < finish


def test_guarded_window_act_does_not_replay_a_timed_out_write(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(sensing.time, "monotonic", lambda: now[0])
    routes = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        routes.append(route)
        if route == "act":
            timeout = request.extensions["timeout"]["read"]
            assert timeout <= 3.915
            now[0] += timeout
            raise httpx.ReadTimeout("response lost after furnace take", request=request)
        assert route == "stop"
        return httpx.Response(200, json={"ok": True, "result": {"released": True}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        tools._episode_deadline_mono = 17.915
        guard = GenerationGuard(bot, EventSink(on_event=lambda _: None), checkpoint=lambda: None)
        result = json.loads(guard.run_tool_with_reflex(
            "mc_window_act", lambda: tools.mc_window_act([{"op": "take", "from": "output"}], block="furnace"),
        ))
    assert result["error"]["code"] == "window_time_budget"
    assert result["action_released"] and routes == ["act", "stop"]


@pytest.mark.parametrize("tool", ["mc_window_view", "mc_window_act"])
def test_ordinary_window_does_no_probes_when_deadline_is_imminent(monkeypatch, tool):
    monkeypatch.setattr(sensing.time, "monotonic", lambda: 10.0)

    def no_request(_request):
        raise AssertionError("window preflight should be skipped")

    with BotSession("offline", transport=httpx.MockTransport(no_request)) as bot:
        tools = McToolset(bot)
        tools._episode_deadline_mono = 15.5
        args = {"entity_id": 42} if tool == "mc_window_view" else {
            "x": 0, "y": 64, "z": 0, "ops": [{"op": "take"}],
        }
        result = json.loads(getattr(tools, tool)(**args))
    assert result["stop_reason"] == result["error"]["code"] == "episode_deadline_imminent"
    assert result["requires_replan"]


@pytest.mark.parametrize("write_result", ["complete", "partial_timeout"])
def test_window_keeps_confirmed_furnace_take_receipts_and_bookkeeping(monkeypatch, write_result):
    now = [10.0]
    monkeypatch.setattr(sensing.time, "monotonic", lambda: now[0])
    furnace = [2, 65, 1]
    done = [{"op": "take", "from": "output", "took": {"iron_ingot": 1}}]
    window = {"window": "furnace", "sections": {"output": [{"name": "iron_ingot", "count": 1}]}}
    requests = []

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        requests.append(route)
        assert 0 < request.extensions["timeout"]["read"] <= 3.915
        if route == "view":
            return httpx.Response(200, json={"ok": True, "result": window})
        if route == "act":
            payload = {"done": done, "window": {"window": "furnace", "sections": {"output": []}}}
            if write_result == "partial_timeout":
                return httpx.Response(409, json={"ok": False, "error": {
                    "code": "action_timeout", "message": "timed out after taking the first output", **payload,
                }})
            return httpx.Response(200, json={"ok": True, "result": payload})
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"dimension": "overworld"}})
        assert route == "stop" and write_result == "partial_timeout"
        return httpx.Response(200, json={"ok": True, "result": {"released": True}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        tools._episode_deadline_mono = 17.915
        tools.world_memory.register_conversion_job(
            pos=furnace, input_item="raw_iron", output_item="iron_ingot", count=1,
            dim="overworld", kind="sync_furnace",
        )
        target = {"block": "furnace", "x": furnace[0], "y": furnace[1], "z": furnace[2]}
        view = json.loads(tools.mc_window_view(**target))
        assert view == {"ok": True, "result": window}
        take = json.loads(tools.mc_window_act([{"op": "take", "from": "output"}], **target))
        assert not tools.world_memory.get_in_conversion_counts()

    if write_result == "complete":
        assert take["ok"] and take["result"]["done"] == done
        assert requests == ["view", "status", "act", "status"]
    else:
        assert not take["ok"] and take["error"]["code"] == "action_timeout"
        assert take["error"]["done"] == done and take["action_released"] and take["requires_replan"]
        assert requests == ["view", "status", "act", "status", "stop"]

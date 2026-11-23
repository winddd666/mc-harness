import json
import threading

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.harness.mc_tools import McToolset


FURNACE_POS = [424999, 58, 343010]
CONFIRMED_LOAD = [{"op": "put", "put": "raw_iron", "count": 2, "to": "input"}]


@pytest.mark.parametrize("case", [
    "success", "partial_error", "no_ack", "malformed", "timeout", "new_life", "death_during_reflex",
    "dimension_change_during_reflex", "status_lost_after_reflex", "death_event_during_reflex", "normal_error", "next_call",
])
def test_bug179_keeps_only_the_preempted_furnace_write_receipt(monkeypatch, case):
    writes = []
    credited = []
    stopped = threading.Event()
    dig_started = False
    reflex_finished = False
    base_status = {
        "pos": [424999.6, 57, 343009.5], "dimension": "overworld", "health": 17,
        "ready": True, "alive": True, "on_ground": True,
    }

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal dig_started
        endpoint = request.url.path.removeprefix("/api/v1/")
        if endpoint == "status":
            result = dict(base_status)
            if (writes and case not in {"normal_error", "next_call"}) or dig_started:
                result["nearest_hostile"] = {"id": 3565238, "name": "skeleton", "dist": 5.3}
            if writes and case == "new_life":
                result["last_death"] = {"t": 12}
            if reflex_finished and case == "death_during_reflex":
                result["last_death"] = {"t": 13}
            if reflex_finished and case == "dimension_change_during_reflex":
                result["dimension"] = "the_nether"
            if reflex_finished and case == "status_lost_after_reflex":
                raise httpx.ReadTimeout("final identity unavailable", request=request)
            if writes and case == "timeout":
                result["in_lava"] = True
        elif endpoint == "events":
            result = {"events": []}
            if reflex_finished and case == "death_event_during_reflex":
                result["events"] = [{"type": "death", "seq": 1}]
        elif endpoint == "inventory":
            result = {"items": [{"slot": 36, "name": "raw_iron", "count": 3}, {"slot": 37, "name": "coal", "count": 1}]}
        elif endpoint == "find_blocks":
            result = {"blocks": [{"pos": FURNACE_POS, "dist": 1.3}]}
        elif endpoint == "window/act":
            writes.append(json.loads(request.content))
            if case == "timeout":
                assert stopped.wait(timeout=2.0), "watcher did not reach stop"
                raise httpx.ReadTimeout("furnace reply lost", request=request)
            if case in {"success", "next_call"}:
                result = {"done": CONFIRMED_LOAD}
                if case == "success":
                    result["interrupted_by"] = "hurt"
            else:
                error = {"code": "interrupted", "message": "Offline furnace interruption"}
                if case in {
                    "partial_error", "normal_error", "new_life", "death_during_reflex",
                    "dimension_change_during_reflex", "status_lost_after_reflex", "death_event_during_reflex",
                }:
                    # Some server replies omit the operation name on a confirmed `put`.
                    error["done"] = [{k: v for k, v in CONFIRMED_LOAD[0].items() if k != "op"}]
                if case == "malformed":
                    error["done"] = [{"op": "put", "put": "raw_iron", "count": True, "to": "input"}]
                return httpx.Response(200, json={"ok": False, "error": error})
        elif endpoint == "dig" and case == "next_call":
            dig_started = True
            return httpx.Response(200, json={"ok": False, "error": {"code": "interrupted", "message": "Dig interrupted"}})
        elif endpoint == "stop":
            stopped.set()
            result = {"stopped": True, "action": None, "released": True}
        else:
            pytest.fail(f"unexpected offline endpoint {endpoint}")
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(respond)) as bot:
        toolset = McToolset(bot)
        guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None, skills=toolset.skills)
        monkeypatch.setattr(toolset.skills, "record_preempted_smelt_transfer", lambda *a: credited.append(a), raising=False)
        def combat(_trigger):
            nonlocal reflex_finished
            reflex_finished = True
            return {"handled": True, "status_after": base_status}

        monkeypatch.setattr(guard, "_run_subcortical_combat", combat)
        monkeypatch.setattr(guard.combat_env, "escape_lava", lambda: {"ok": False, "in_lava": True})

        def invoke():
            if case == "next_call":
                bot.call("window/act", {"target": {"pos": FURNACE_POS}, "ops": [{"op": "put", "to": "input", "count": 3}]})
                bot.call("dig", {"pos": FURNACE_POS})
            return toolset.mc_skill_smelt("raw_iron", 3, "coal")

        receipt = json.loads(guard.run_tool_with_reflex("mc_skill_smelt", invoke))
        jobs = toolset.world_memory.get_conversion_jobs(dim="overworld")

    assert len(writes) == 1 and writes[0]["target"]["pos"] == FURNACE_POS
    assert writes[0]["ops"][0]["count"] == 3
    if case == "normal_error":
        assert receipt["error"]["code"] == "interrupted" and jobs[0]["count"] == 2
    else:
        assert receipt["error"]["code"] == "guardian_preempted"
    if case in {"normal_error", "next_call"}:
        assert "furnace_transfer" not in receipt and not credited
        return
    expected = {"furnace_pos": FURNACE_POS, "requires_window_read": True, "confirmation": "unconfirmed"}
    confirmed = case in {"success", "partial_error"}
    if confirmed:
        expected.update(response_received=True, confirmation="confirmed", done=CONFIRMED_LOAD)
    elif case in {"no_ack", "malformed", "timeout"}:
        expected["done"] = []
    assert receipt["furnace_transfer"] == expected
    assert credited == ([(FURNACE_POS, "overworld", CONFIRMED_LOAD)] if confirmed else [])

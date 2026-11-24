import time

import pytest

from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.skills.library import MacroSkills


@pytest.mark.parametrize("landing", ["same_tile", "airborne", "hurt", "water", "moved", "new_life", "partial"])
def test_bug186_bunker_retries_only_after_confirmed_landing(monkeypatch, landing):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    origin = [33976.8, 64, 21014.6]
    zombie = {"id": 47, "name": "zombie", "dist": 2.3, "pos": [33978.9, 64, 21014.6]}
    status = {
        "pos": origin, "dimension": "overworld", "last_death": {"t": 1}, "health": 6.5,
        "food": 20, "ready": True, "alive": True, "on_ground": True, "is_day": False,
        "nearest_hostile": zombie,
    }
    calls = []

    class BunkerBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                if calls == ["bunker"] and clock[0] >= 1000.05 and landing != "airborne":
                    status.update(pos=origin, on_ground=True)
                    if landing == "hurt":
                        status["health"] = 5.0
                    elif landing == "water":
                        status["in_water"] = True
                    elif landing == "moved":
                        status["pos"] = [33975.8, 64, 21014.6]
                    elif landing == "new_life":
                        status["last_death"] = {"t": 2}
                return dict(status)
            if action == "events":
                hit = {"type": "hurt", "seq": 1, "source": "mob_attack", "source_entity": zombie}
                return {"events": [hit] if kwargs["params"]["since"] == 0 else []}
            if action == "inventory":
                return {"items": [{"name": "dirt", "count": 3}]}
            if action == "get_block":
                return {"name": "stone" if body["pos"][1] < 64 else "air"}
            raise AssertionError(action)

    def bunker(_skills, *, urgent):
        assert urgent
        calls.append("bunker")
        if len(calls) == 1:
            status.update(on_ground=False, pos=[origin[0], 64.45, origin[2]])
            partial = {"dug": [[33976, 63, 21014]]} if landing == "partial" else {}
            return {"ok": False, "reason": "not_grounded", **partial}
        assert landing == "same_tile"
        assert status["on_ground"] is True and status["pos"] == origin
        return {"ok": True, "inside_shaft": True, "roof_placed": True}

    def retreat(*_args, **_options):
        calls.append("retreat")
        return {"ok": True, "mode": "evaded"}

    guard = GenerationGuard(BunkerBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(MacroSkills, "dig_safety_bunker", bunker)
    monkeypatch.setattr(guard, "_defend_or_flee", retreat)

    incident = guard.poll()

    action = incident["actions"][0]
    assert action["action"] == "emergency_bunker"
    if landing == "same_tile":
        assert calls == ["bunker", "bunker"] and action["ok"]
    elif landing == "new_life":
        assert calls == ["bunker"] and action["result"]["respawned"]
        assert "death_or_connection_changed" in incident["reasons"]
    else:
        assert calls == ["bunker", "retreat"] and action["result"]["reason"] == "not_grounded"
    assert clock[0] <= 1000.3

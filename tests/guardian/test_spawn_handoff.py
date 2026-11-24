import time

import pytest

from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard


@pytest.mark.parametrize(("delivery", "handoff"), [
    ("unready_poll", "same_life"),
    ("first_ready", "same_life"),
    ("tool_boundary", "same_life"),
    ("ready_boundary", "same_life"),
    ("unready_poll", "new_life"),
    ("unready_poll", "new_death"),
    ("unready_poll", "expired"),
    ("unready_poll", "healed"),
    ("unready_poll", "fall"),
])
def test_bug186_trident_during_loading_reaches_first_ready_poll(monkeypatch, delivery, handoff):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    origin = [5216.5, 64.1, 7786.5]
    drowned = {"id": 47, "name": "drowned", "dist": 7, "pos": [5217.5, 63, 7780]}
    status = {
        "pos": origin, "health": 20, "food": 20, "dimension": "overworld", "last_death": {"t": 1},
        "ready": False, "alive": True, "on_ground": False,
    }
    events = [
        {"seq": 1, "type": "hurt", "source": "trident"},
        {"seq": 2, "type": "death"},
        {"seq": 3, "type": "spawn"},
    ]
    actions = []
    emitted = []

    class RiverBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                return {"events": [row for row in events if row["seq"] > kwargs["params"]["since"]]}
            if status["ready"] and action == "inventory":
                return {"items": []}
            if status["ready"] and action == "get_entities":
                return {"entities": [drowned]}
            raise AssertionError(action)

    guard = GenerationGuard(RiverBot(), EventSink(emitted.append), checkpoint=lambda: None)
    monkeypatch.setattr(guard.combat_env, "probe_retreat", lambda *_a, **_kw: None)
    monkeypatch.setattr(guard, "_run_recovery_macro", lambda *_a, **_kw: {"ok": False, "reason": "no_filler_block"})

    def retreat(current, attacker, _counts, *, ranged, **_options):
        assert attacker == drowned and ranged is True
        assert current["ready"] is True and current["last_death"] == {"t": 1}
        actions.append("retreat")
        return {"ok": True, "mode": "flee", "moved_dist": 6}

    monkeypatch.setattr(guard, "_defend_or_flee", retreat)
    if delivery == "tool_boundary":
        assert guard.stabilize_after_tools() is None
    else:
        first = guard.poll()
        assert "death_or_connection_changed" in first["reasons"] and first["actions"] == []

    events.append({
        "seq": 4, "type": "hurt", "source": "fall" if handoff == "fall" else "trident", "source_entity": drowned,
    })
    status["health"] = 7
    clock[0] += 0.5
    if delivery == "tool_boundary":
        assert guard.stabilize_after_tools() is None
    elif delivery == "unready_poll":
        assert guard.poll() is None
    assert actions == []

    if handoff == "new_death":
        events.append({"seq": 5, "type": "death"})
    status.update(ready=True, on_ground=True)
    if delivery == "ready_boundary":
        # The boundary has no nearest-hostile sample and does not react to this hit.
        assert guard.stabilize_after_tools() is None
    status["nearest_hostile"] = drowned
    if handoff == "new_life":
        status["last_death"] = {"t": 2}
    elif handoff == "healed":
        status["health"] = 20
    clock[0] += 4.1 if handoff == "expired" else 0.5
    outcome = guard.poll()
    if handoff == "same_life":
        assert outcome["reasons"] == ["fresh_hurt"] and outcome["requires_replan"]
        assert outcome["actions"][-1]["action"] == "combat_or_flee"
    clock[0] += 0.5
    guard.poll()

    assert actions == (["retreat"] if handoff == "same_life" else [])
    resumed = [event["event_seqs"] for event in emitted if event["type"] == "guardian.spawn_hurt_resumed"]
    assert resumed == ([[4]] if handoff == "same_life" else [])

import time

from mc_agent.harness.mc_tools.death_site import recent_dangerous_death_site
from mc_agent.skills.combat_env import CombatEnv


def test_death_site_cooldown_only_blocks_approach():
    status = {"last_death": {"pos": [0, 70, 0], "t": time.time() * 1000}, "pos": [12, 70, 0],
              "dimension": "overworld", "is_day": False}
    assert recent_dangerous_death_site(status, {"x": 3, "z": 0}) == [0, 70, 0]
    assert recent_dangerous_death_site(status, {"x": 20, "z": 0}) is None
    status["last_death"]["t"] -= 61000
    assert recent_dangerous_death_site(status, {"x": 3, "z": 0}) is None


def test_short_retreat_rechecks_landing_and_life(monkeypatch):
    state = {"pos": [0.5, 70, 0.5], "on_ground": True, "ready": True, "alive": True,
             "dimension": "overworld", "last_death": {"t": 1}}
    calls = []

    class Bot:
        def status(self):
            return dict(state)

        def call(self, action, body=None, **kwargs):
            assert action == "move_to"
            calls.append(body)
            state["pos"] = [body["x"], body["y"], body["z"]]
            return {"ok": True}

    env = CombatEnv(Bot())
    monkeypatch.setattr(env, "_safe_status", lambda *a, **kw: dict(state))
    monkeypatch.setattr(env, "probe_retreat", lambda pos, yaw, length, **kw: (69, False) if length == 6 else None)
    monkeypatch.setattr(env, "has_safe_footing", lambda *a, **kw: True)
    result = env._fallback_short_retreat(dict(state), [0.5, 70, 4.5], 0, distance=14,
                                         allowed=True, deadline=None, seal=None)
    assert result["ok"] and result["short_retreat"] == 6 and len(calls) == 1


def test_healthy_wood_sword_counters_single_close_skeleton(monkeypatch):
    from mc_agent.skills.combat_env import CombatControllerSlot

    enemy = {"id": 42, "name": "skeleton", "dist": 2, "pos": [2.5, 70, 0.5]}
    sword = {"name": "wooden_sword", "count": 1}
    state = {"pos": [0.5, 70, 0.5], "health": 20, "food": 20, "ready": True, "alive": True,
             "dimension": "overworld", "on_ground": True, "held": sword, "nearest_hostile": enemy}
    attacks = []

    class Bot:
        def status(self):
            return dict(state)

        def call(self, action, body=None, **kwargs):
            if action == "inventory":
                return {"items": [sword], "held": sword}
            if action == "get_entities":
                return {"entities": [] if attacks else [enemy]}
            if action == "attack":
                attacks.append(body)
                state.pop("nearest_hostile", None)
                return {"hits": 1, "killed": True}
            return {"ok": True}

    env = CombatEnv(Bot())
    monkeypatch.setattr(env, "arena_snapshot", lambda *_: {"enclosure": "surface"})
    outcome = CombatControllerSlot().handle(env, {"source": "pre_hurt_ranged", "primary_type": "skeleton",
                                                   "primary_entity_id": 42, "distance": 2.0})
    assert outcome["mode"] == "counter_killed"
    assert len(attacks) == 1 and attacks[0]["entity_id"] == 42
    assert attacks[0]["chase"] is False


def test_full_health_spawn_close_threat_bypasses_reaction_cooldown(monkeypatch):
    from mc_agent.harness.events import EventSink
    from mc_agent.harness.guardian import GenerationGuard

    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    enemy = {"id": 42, "name": "zombie", "dist": 2, "pos": [2.5, 70, 0.5]}
    state = {"pos": [0.5, 70, 0.5], "health": 20, "food": 20, "ready": False, "alive": True,
             "dimension": "overworld", "last_death": {"t": 1}, "on_ground": False}
    events = [{"seq": 1, "type": "spawn"}]
    attacks = []

    class Bot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(state)
            if action == "events":
                return {"events": [e for e in events if e["seq"] > kwargs["params"]["since"]]}
            if action == "inventory":
                return {"items": []}
            if action == "get_entities":
                return {"entities": [enemy]}
            raise AssertionError(action)

    guard = GenerationGuard(Bot(), EventSink(lambda _: None), checkpoint=lambda: None)

    def counter(trigger):
        attacks.append(trigger)
        state.pop("nearest_hostile", None)
        return {"ok": True, "mode": "counter_killed", "actions": []}

    monkeypatch.setattr(guard, "_run_subcortical_combat", counter)
    monkeypatch.setattr(guard.combat_env, "has_los", lambda *a, **kw: {"clear": True})
    guard.poll()
    state.update(ready=True, on_ground=True, nearest_hostile=enemy)
    clock[0] += max(0.5, guard.interval_s + 0.01)
    guard.poll()
    assert len(attacks) == 1

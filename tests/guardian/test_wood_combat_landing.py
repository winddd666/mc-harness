import time

import pytest

from mc_agent.skills.combat_env import CombatControllerSlot, CombatEnv, yaw_to_unit_xz


@pytest.mark.parametrize("landing", ["grounded", "dry", "airborne", "water", "respawned", "new_life_before_retreat"])
def test_armed_melee_warning_checks_landing_after_late_knockback(monkeypatch, landing):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    origin = [0.5, 64, 0.5]
    spider = {"id": 31, "name": "spider", "pos": [-1.5, 64, 0.5], "dist": 2}
    hostiles = [spider, {"id": 32, "name": "zombie", "pos": [-4.5, 64, 0.5], "dist": 5},
                {"id": 33, "name": "zombie", "pos": [-5.5, 64, 0.5], "dist": 6}]
    sword = {"name": "wooden_sword", "count": 1}
    spawn = [20.5, 64, 0.5]
    status = {
        "pos": origin, "dimension": "overworld", "last_death": {"t": 1}, "health": 18,
        "alive": True, "ready": True, "on_ground": True, "held": sword, "nearest_hostile": spider,
    }
    moves = []
    arena_reads = []

    class WoodCombatBot:
        yaw = 0.0

        def status(self):
            if not status["on_ground"] and clock[0] >= 1000.19 and landing != "airborne":
                status.update(on_ground=True, pos=origin)
                if landing == "water":
                    status["in_water"] = True
                if landing == "respawned":
                    status.update(pos=spawn, last_death={"t": 2})
            return dict(status)

        def call(self, endpoint, body=None, **kwargs):
            if endpoint == "status":
                return self.status()
            if endpoint == "inventory":
                return {"items": [sword], "held": sword}
            if endpoint == "get_entities":
                return {"entities": hostiles}
            if endpoint == "get_block":
                return {"name": "stone" if body["pos"][1] < 64 else "air"}
            if endpoint == "look" and "yaw" in body:
                self.yaw = body["yaw"]
            if endpoint == "control" and body.get("forward"):
                assert status["on_ground"] and not status.get("in_water") and status["last_death"] == {"t": 1}
                dx, dz = yaw_to_unit_xz(self.yaw)
                status["pos"] = [origin[0] + 4 * dx, 64, origin[2] + 4 * dz]
                moves.append(clock[0])
            if endpoint == "move_to":
                assert moves
                status["pos"] = [body["x"], body["y"], body["z"]]
            assert endpoint != "attack"
            return {"ok": True}

    def arena_snapshot(_pos):
        if not arena_reads and landing != "grounded":
            if landing == "new_life_before_retreat":
                status.update(pos=spawn, last_death={"t": 2})
            else:
                status.update(pos=[0.5, 64.4, 0.5], on_ground=False)
        arena_reads.append(clock[0])
        return {"enclosure": "surface"}

    env = CombatEnv(WoodCombatBot())
    monkeypatch.setattr(env, "arena_snapshot", arena_snapshot)
    outcome = CombatControllerSlot().handle(env, {
        "source": "pre_hurt_melee", "primary_type": "spider", "primary_entity_id": spider["id"], "distance": 2.0,
    })
    retreat = next(action for action in outcome["actions"] if action["action"] == "flee")

    if landing in {"grounded", "dry"}:
        assert retreat["ok"] and retreat["moved"] >= 4
        assert moves[0] >= (1000.19 if landing == "dry" else 1000.0)
    else:
        assert not moves and not retreat["ok"] and retreat["moved"] == 0.0
        if landing in {"respawned", "new_life_before_retreat"}:
            assert retreat["respawned"] and outcome["mode"] == "life_unavailable"
        else:
            assert retreat["reason"] == "unsafe_landing"

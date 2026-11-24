import time

import httpx
import pytest

from mc_agent.skills.combat_env import CombatControllerSlot, CombatEnv


@pytest.mark.parametrize("scene", [
    "close_survivor", "axe", "timeout", "second_survivor", "blocked", "airborne",
    "low_health", "new_life", "lost_weapon", "budget", "target_moved", "scan_partial", "lava_after_strike",
])
def test_w49_counter_can_strike_one_confirmed_nearby_survivor(monkeypatch, scene):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    origin = [34009.4, 64, 26986.7]
    primary = {"id": 2561127, "name": "zombie", "pos": [34011.7, 64, 26986.7], "dist": 2.3, "blocked_by_wall": False}
    survivor = {"id": 2561125, "name": "zombie", "pos": [34008.1, 64, 26986.7], "dist": 1.3,
                "blocked_by_wall": scene == "blocked"}
    weapon = {"name": "iron_axe" if scene == "axe" else "wooden_sword", "count": 1}
    status = {
        "pos": origin, "health": 20, "food": 20, "dimension": "overworld", "last_death": {"t": 1},
        "ready": True, "alive": True, "on_ground": True, "held": weapon, "nearest_hostile": primary,
    }
    attacks, resets = [], []

    class WoodCombatBot:
        def status(self):
            return dict(status)

        def call(self, endpoint, body=None, **kwargs):
            if endpoint == "status":
                return self.status()
            if endpoint == "inventory":
                return {"items": [weapon], "held": weapon}
            if endpoint == "get_entities":
                if not attacks:
                    return {"entities": [primary, survivor]}
                entities = [dict(survivor)]
                if scene == "second_survivor":
                    entities.append({**primary, "id": primary["id"] + 1})
                if scene == "new_life":
                    status["last_death"] = {"t": 2}
                if scene == "lost_weapon":
                    status["held"] = {"name": "cobblestone", "count": 8}
                if scene == "target_moved":
                    status["nearest_hostile"] = {**survivor, "dist": 2.8}
                return {"entities": entities, "partial": scene == "scan_partial"}
            if endpoint == "attack":
                attacks.append(body)
                if len(attacks) == 1:
                    clock[0] += 5.8 if scene == "budget" else 4.7
                    status.update(
                        health=12.5 if scene == "low_health" else 16,
                        nearest_hostile={key: survivor[key] for key in ("id", "name", "dist")},
                        on_ground=scene != "airborne",
                    )
                    return {"hits": 1, "killed": True}
                assert status["last_death"] == {"t": 1} and status["on_ground"]
                if scene == "timeout":
                    raise httpx.ReadTimeout("follow-up reply missing")
                if scene == "lava_after_strike":
                    status.update(in_lava=True, on_ground=False)
                return {"connected_hits": 1}
            assert endpoint in {"stop", "control", "posture"} and not body.get("forward")
            resets.append((endpoint, status["last_death"]["t"]))
            return {"ok": True}

    env = CombatEnv(WoodCombatBot())

    def escape_lava():
        assert status["in_lava"]
        status.update(in_lava=False, on_ground=True)
        return {"ok": True, "in_lava": False}

    monkeypatch.setattr(env, "escape_lava", escape_lava)
    trigger = {"source": "pre_hurt_melee", "primary_type": "zombie", "primary_entity_id": primary["id"], "distance": 2.3}
    if scene == "timeout":
        with pytest.raises(httpx.ReadTimeout, match="follow-up reply missing"):
            CombatControllerSlot().handle(env, trigger)
        assert len(attacks) == 2
        return

    result = CombatControllerSlot().handle(env, trigger)
    assert attacks[0]["entity_id"] == primary["id"]
    if scene in {"close_survivor", "axe", "lava_after_strike"}:
        strike = attacks[1]
        assert len(attacks) == 2 and strike["entity_id"] == survivor["id"]
        assert strike["chase"] is False and strike["max_hits"] == 1 and strike["stop_on"] == ["hurt", "death"]
        assert strike["timeout"] >= (1250 if scene == "axe" else 625)
        followup, = [action for action in result["actions"] if action["action"] == "followup_melee_attack"]
        assert followup["ok"]
        if scene == "lava_after_strike":
            assert result["mode"] == "lava_escape" and result["actions"][-1]["action"] == "escape_lava"
    else:
        assert len(attacks) == 1
    if scene == "new_life":
        assert result["mode"] == "life_unavailable"
        assert resets == [("stop", 1), ("control", 1)]

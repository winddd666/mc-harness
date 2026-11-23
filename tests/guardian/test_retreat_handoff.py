import pytest

from mc_agent.skills.combat_env import CombatEnv


class RetreatBot:
    def __init__(self):
        self.state = {
            "pos": [4.5, 72, 3619.5], "dimension": "overworld", "last_death": None,
            "ready": True, "alive": True, "on_ground": True, "health": 17.0,
        }
        self.writes = []

    def call(self, endpoint, body=None, **kwargs):
        if endpoint == "status":
            return self.status()
        self.writes.append(endpoint)
        if endpoint == "control":
            self.state["pos"] = [2.5, 72, 3619.5]
        if endpoint == "move_to":
            self.state["pos"] = [body["x"], body["y"], body["z"]]
        return {"ok": True}

    def status(self):
        return dict(self.state)


@pytest.mark.parametrize("change", [{}, {"last_death": 8}, {"in_water": True}, {"in_lava": True}, {"on_ground": False}])
def test_second_retreat_leg_rechecks_the_actual_landing_after_probing(monkeypatch, change):
    bot = RetreatBot()
    env = CombatEnv(bot)

    def probe(origin, _yaw, _distance, **_options):
        if origin[0] == 2.5:
            bot.state.update(change)
        return 72, False

    monkeypatch.setattr(env, "probe_retreat", probe)
    result = env.flee([5.5, 72, 3619.5], expected_life=("overworld", None), allow_shaft_seal=False)

    assert bot.writes == (["look", "control"] if change else ["look", "control", "move_to"])
    if "last_death" in change:
        assert result["respawned"] and result["moved_dist"] == 0.0
    elif change:
        assert not result["ok"] and result["reason"] == "unsafe_landing"
        assert result["moved_dist"] == 2.0
    else:
        assert result["ok"] and result["moved_dist"] == 8.0

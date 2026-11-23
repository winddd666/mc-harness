import pytest

from mc_agent.errors import ApiError
from mc_agent.skills.combat_env import CombatEnv


@pytest.mark.parametrize(
    "second", ["low_bank", "no_low_bank", "unknown_bank", "unreachable_low_bank", "new_life", "dies_during_probe"],
)
def test_bug098_does_not_repeat_unclimbable_high_lips_in_a_submerged_mine(second):
    first_lip = (381030, 18, 373974)
    other_lip = (381030, 18, 373975)
    low_bank = (381032, 16, 373974)
    status = {
        "pos": [381030.5, 16.2, 373974.7], "health": 14.83, "oxygen": 0,
        "ready": True, "alive": True, "on_ground": False, "in_water": True, "submerged": True,
        "dimension": "overworld", "last_death": None,
    }
    moves = []
    forward_pulses = []

    class WaterloggedMine:
        def status(self):
            return dict(status)

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return self.status()
            if action == "get_block":
                x, y, z = body["pos"]
                for bx, by, bz in (first_lip, other_lip, low_bank):
                    if (x, z) == (bx, bz):
                        if (x, y, z) == low_bank and second == "unknown_bank":
                            return {}
                        return {"name": "air" if y > by else "stone" if y == by else "water"}
                return {"name": "water"}
            if action == "find_blocks":
                banks = [first_lip] if not moves else [first_lip, other_lip]
                if moves and second in {"low_bank", "unknown_bank", "unreachable_low_bank", "dies_during_probe"}:
                    banks.append(low_bank)
                if moves and second == "dies_during_probe":
                    status.update(last_death=12, pos=[381032.5, 16.2, 373974.7], health=20)
                return {"blocks": [{"name": "stone", "pos": bank} for bank in banks if "stone" in body["types"]]}
            if action == "move_to":
                point = [body["x"], body["y"], body["z"]]
                moves.append(point)
                if point[1] == 19:
                    raise ApiError("path_not_found", "high lip is above the swimmer")
                if second == "unreachable_low_bank":
                    raise ApiError("no_path", "low bank is separated from the swimmer")
                status.update(pos=point, in_water=False, submerged=False, on_ground=True)
            if action == "control" and body.get("forward"):
                forward_pulses.append(body)
            return {"ok": True}

    env = CombatEnv(WaterloggedMine())
    first = env.escape_deep_water_to_shore(surface_first=True)
    expected_first = [381030.5, 19.0, 373974.5]
    assert first["shore_target"] == expected_first and first["in_water"]
    forward_pulses.clear()
    if second == "new_life":
        status["last_death"] = 12
    result = env.escape_deep_water_to_shore(surface_first=True)

    if second == "new_life":
        assert moves == [expected_first, expected_first]
    elif second == "low_bank":
        assert moves == [expected_first, [381032.5, 17.0, 373974.5]]
        assert result["ok"] and not result["in_water"]
    elif second == "unreachable_low_bank":
        assert moves == [expected_first, [381032.5, 17.0, 373974.5]]
        assert result["in_water"] and not forward_pulses
    else:
        assert moves == [expected_first] and not forward_pulses
        assert not result["ok"]
        assert result["mode"] == ("respawned" if second == "dies_during_probe" else "surface_retreat")
        if second != "dies_during_probe":
            assert result["reason"] == "deep_shore_unconfirmed" and result["in_water"]

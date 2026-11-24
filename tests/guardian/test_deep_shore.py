import httpx
import pytest

from mc_agent.errors import ApiError
from mc_agent.skills.combat_env import CombatEnv


@pytest.mark.parametrize("scene", ["far_only", "after_ascent", "near_bank", "new_life", "lost_status", "breathing"])
def test_bug098_critical_submerged_miner_checks_local_bank_before_distant_shore(scene):
    rim = [32959.3, 16.2, -20008.1]
    distant_bank = (32937, 15, -20009)
    nearby_bank = (32960 if scene == "lost_status" else 32961, 16, -20009)
    terrain = {distant_bank: "grass_block"}
    if scene in {"near_bank", "lost_status"}:
        terrain[nearby_bank] = "stone"
    status = {
        "pos": rim if scene != "after_ascent" else [32959.3, 3.0, -20008.1],
        "health": 12, "oxygen": 20 if scene in {"after_ascent", "breathing"} else 0,
        "ready": True, "alive": True, "on_ground": False, "in_water": True,
        "submerged": scene != "breathing", "dimension": "overworld", "last_death": {"t": 1},
    }
    moves, forward_pulses, scans = [], [], []

    class MinePoolBot:
        def status(self):
            return dict(status)

        def call(self, endpoint, body=None, **kwargs):
            if endpoint == "status":
                if scene == "lost_status" and moves:
                    raise httpx.ReadTimeout("shore approach status not received")
                return self.status()
            if endpoint == "get_block":
                x, y, z = body["pos"]
                for (bx, by, bz), block in terrain.items():
                    if (x, z) == (bx, bz):
                        return {"name": "air" if y > by else block if y == by else "water"}
                return {"name": "water"}
            if endpoint == "find_blocks":
                scans.append(body["radius"])
                if scene == "new_life":
                    status.update(last_death={"t": 2}, pos=[32867.5, 63.1, -20030.5], in_water=False, submerged=False)
                return {"blocks": [{"name": block, "pos": pos} for pos, block in terrain.items() if block in body["types"]]}
            if endpoint == "control":
                if body.get("forward"):
                    forward_pulses.append(body)
                elif scene == "after_ascent":
                    status.update(pos=rim, oxygen=5)
            if endpoint == "move_to":
                point = [body["x"], body["y"], body["z"]]
                moves.append(point)
                if scene != "lost_status":
                    status.update(pos=point, in_water=False, submerged=False, on_ground=True)
            return {"ok": True}

    env = CombatEnv(MinePoolBot())
    if scene == "after_ascent":
        env.remember_dry_bank({**status, "pos": [32937.5, 16, -20008.5], "in_water": False, "submerged": False, "on_ground": True})
    result = env.escape_deep_water_to_shore(surface_first=scene not in {"after_ascent", "breathing"})

    assert not forward_pulses
    if scene in {"near_bank", "lost_status", "breathing"}:
        bank_x, bank_y, bank_z = distant_bank if scene == "breathing" else nearby_bank
        assert moves == [[bank_x + 0.5, bank_y + 1, bank_z + 0.5]]
        if scene == "lost_status":
            assert result["mode"] == "not_ready" and result["in_water"] and not result["ok"]
        else:
            assert result["ok"] and not result["in_water"]
    elif scene == "new_life":
        assert not moves and result["mode"] == "respawned"
    else:
        assert not moves and result["shore_target"] is None
        assert result["reason"] == "deep_shore_unconfirmed" and result["pos_after"] == rim
        assert result["in_water"] and not result["ok"]
    if scene != "breathing":
        assert scans and max(scans) <= 8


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

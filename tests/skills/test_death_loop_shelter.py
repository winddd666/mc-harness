import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills import MacroSkills
from mc_agent.skills.macro import combat_portal


@pytest.mark.parametrize(
    "scene, expected_reason, max_hold",
    [
        ("sealed", None, 8.0),
        ("hostile_behind_wall", None, 8.0),
        ("open_shaft", "shelter_not_sealed", 0.0),
        ("empty_shaft", "shelter_not_sealed", 0.0),
        ("false_bunker_success", "shelter_not_sealed", 0.0),
        ("death_receipt", "shelter_life_changed", 0.0),
        ("partial_wall", "shelter_not_sealed", 0.0),
        ("inside_hostile", "shelter_hostile_exposed", 0.0),
        ("unreadable_hostiles", "shelter_threat_unconfirmed", 0.0),
        ("hurt", "hurt_during_shelter_wait", 0.5),
        ("life_changed", "shelter_life_changed", 0.5),
        ("moves_cell", "left_shelter", 0.5),
        ("new_opening", "shelter_not_sealed", 2.0),
        ("new_hostile", "shelter_hostile_exposed", 2.0),
    ],
)
def test_death_loop_shelter_only_waits_while_current_bunker_is_verified(monkeypatch, scene, expected_reason, max_hold):
    now = 0.0
    origin = [401614.5, 77.0, 401581.5]
    cell = tuple(map(int, origin))
    reads = []
    recoveries = []

    def sleep(dt):
        nonlocal now
        now += dt

    monkeypatch.setattr(combat_portal.time, "monotonic", lambda: now)
    monkeypatch.setattr(combat_portal.time, "sleep", sleep)

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        reads.append(route)
        if route == "status":
            state_pos = [origin[0], origin[1], origin[2] + 1] if scene == "moves_cell" and now >= 0.5 else origin
            result = {"pos": state_pos, "health": 17 if scene == "hurt" and now >= 0.5 else 20,
                      "last_death": {"t": 2 if scene == "life_changed" and now >= 0.5 else 1},
                      "dimension": "overworld", "alive": True, "ready": True, "on_ground": True}
        elif route == "get_block":
            x, y, z = body["pos"]
            name = "stone"
            if (x, z) == (cell[0], cell[2]) and y in (77, 78):
                name = "air"
            if x == cell[0] and abs(z - cell[2]) == 1 and scene in {
                "open_shaft", "empty_shaft", "false_bunker_success", "death_receipt",
            }:
                name = "air"
            if (x, z) == (cell[0], cell[2] + 1):
                if scene == "new_opening" and now >= 1:
                    name = "air"
                if scene == "partial_wall":
                    name = "oak_trapdoor"
            result = {"name": name}
        elif route == "get_entities":
            if scene == "unreadable_hostiles":
                return httpx.Response(200, json={"ok": False, "error": {"code": "not_loaded"}})
            enemy_pos = None
            if scene == "inside_hostile" or (scene == "new_hostile" and now >= 1):
                enemy_pos = [origin[0], origin[1], origin[2] + 0.1]
            elif scene in {"open_shaft", "hostile_behind_wall"}:
                enemy_pos = [origin[0], origin[1], origin[2] + 1.9]
            result = {"entities": [{"id": 12, "name": "zombie", "pos": enemy_pos}] if enemy_pos else []}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    def refused(action):
        def run(**kwargs):
            recoveries.append(action)
            if action == "bunker" and scene == "false_bunker_success":
                return {"ok": True, "inside_shaft": True, "roof_placed": True}
            if action == "bunker" and scene == "death_receipt":
                return {"ok": False, "life_unavailable": True}
            return {"ok": False}
        return run

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        skills.descend_canopy = refused("descend")
        skills.dig_safety_bunker = refused("bunker")
        skills.flee_hostiles = refused("flee")
        result = skills.emergency_death_loop_shelter(hold_until_mono=8.0)

    assert result["ok"] is (expected_reason is None)
    assert result["sheltered"] is result["ok"]
    assert result.get("reason") == expected_reason
    assert result["held_s"] == pytest.approx(max_hold)
    if max_hold:
        assert not recoveries
        assert reads.count("status") > 1
    if scene in {"false_bunker_success", "death_receipt"}:
        assert recoveries == ["descend", "bunker"]

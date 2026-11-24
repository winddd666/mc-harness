from __future__ import annotations

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("case", [
    "airborne_start", "airborne_after_step", "settles", "water_start", "water_after_step", "lava_start", "submerged",
])
def test_climb_out_checks_footing_before_cutting_escape_stairs(monkeypatch, case) -> None:
    start_y = 26
    world = _MockMineWorld(start_pos=(0.5, float(start_y), 0.5), surface_y=64, dimension="overworld")
    world.blocks[0, start_y, 0] = world.blocks[0, start_y + 1, 0] = "air"
    unsafe_writes = []
    water_escapes = []
    airborne_reads = 0
    on_ground = True
    submerged = False
    in_water = False
    in_lava = False

    def handler(request):
        nonlocal airborne_reads, on_ground, in_water, in_lava, submerged
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"control", "dig", "move_to", "place"} and (
            not on_ground or in_water or in_lava or submerged
        ):
            unsafe_writes.append(endpoint)
        response = world.handler(request)
        if endpoint != "status":
            return response
        on_ground = not (
            case == "airborne_start" or (case == "airborne_after_step" and world.pos[1] > start_y)
            or (case == "settles" and airborne_reads < 5)
        )
        if not on_ground:
            airborne_reads += 1
        in_water = case == "water_start" or (case == "water_after_step" and world.pos[1] > start_y)
        in_lava = case == "lava_start"
        submerged = case == "submerged"
        payload = response.json()
        payload["result"].update(on_ground=on_ground, in_water=in_water, in_lava=in_lava, submerged=submerged)
        return httpx.Response(200, json=payload)

    def escape_water():
        water_escapes.append(True)
        return {"in_water": False}

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        airborne_reads = 0
        engine.collar_ceiling_y = 46
        monkeypatch.setattr(engine.skills, "escape_water", escape_water)
        result = engine.run(action="climb_out", max_duration_s=10)

    assert not unsafe_writes
    assert len(water_escapes) == int(case in {"water_start", "water_after_step"})
    if case == "settles":
        assert result["stop_reason"] == "climb_target_reached"
        assert result["climb"]["climbed"] == 2
    else:
        reason = "not_grounded" if case.startswith("airborne") else "entered_fluid"
        assert result["stop_reason"] == result["climb"]["interrupted_by"] == reason
        assert result["climb"]["attempts"] == (1 if case.endswith("after_step") else 0)
        assert result["requires_replan"] and "next_action" not in result

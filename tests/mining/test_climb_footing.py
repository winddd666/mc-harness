from __future__ import annotations

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("case", ["airborne_start", "airborne_after_step", "settles"])
def test_climb_out_checks_footing_before_cutting_escape_stairs(monkeypatch, case) -> None:
    start_y = 26
    world = _MockMineWorld(start_pos=(0.5, float(start_y), 0.5), surface_y=64, dimension="overworld")
    world.blocks[0, start_y, 0] = world.blocks[0, start_y + 1, 0] = "air"
    unsafe_writes = []
    airborne_reads = 0
    on_ground = True

    def handler(request):
        nonlocal airborne_reads, on_ground
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"control", "dig", "move_to", "place"} and not on_ground:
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
        payload = response.json()
        payload["result"]["on_ground"] = on_ground
        return httpx.Response(200, json=payload)

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        airborne_reads = 0
        engine.collar_ceiling_y = 46
        result = engine.run(action="climb_out", max_duration_s=10)

    assert not unsafe_writes
    if case == "settles":
        assert result["stop_reason"] == "climb_target_reached"
        assert result["climb"]["climbed"] == 2
    else:
        assert result["stop_reason"] == result["climb"]["interrupted_by"] == "not_grounded"
        assert result["climb"]["attempts"] == (1 if case == "airborne_after_step" else 0)
        assert result["requires_replan"] and "next_action" not in result

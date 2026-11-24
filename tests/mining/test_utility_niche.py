from __future__ import annotations

import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import MiningDFSEngine, WorldLedger
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("case", ["dry", "lava", "open_cave", "hurt", "short_budget", "high_shaft", "high_open_cave"])
def test_iron_slice_reserves_enclosed_niche_without_changing_return_lane(tmp_path, case):
    """W43 GLM HY5 finished the iron quota in the middle of a dry, same-level edge."""
    y = 61 if case.startswith("high_") else 14
    stand = (0, y, 0)
    corridor = [(-1, y, 0), stand, (1, y, 0)]
    world = _MockMineWorld(start_pos=(0.4, y, 0.5), surface_y=64, dimension="overworld")
    for x, y, z in corridor:
        world.blocks[x, y, z] = world.blocks[x, y + 1, z] = "air"
    first_ore = (2, y, 0)
    world.blocks[first_ore] = "iron_ore"
    for side in (-1, 1):
        if case == "lava":
            world.blocks[0, y - 1, side] = "lava"
        if case in {"open_cave", "high_open_cave"}:
            world.blocks[0, y, 2 * side] = "air"
    interrupted = False
    niche_origin = None

    def handler(request):
        nonlocal interrupted, niche_origin
        assert not interrupted, "niche preparation must stop on damage"
        if request.url.path.endswith("/dig") and world.block_at(tuple(json.loads(request.content)["pos"])) == "stone":
            niche_origin = list(world.pos)
            if case == "hurt":
                interrupted = True
                return httpx.Response(200, json={"ok": True, "result": {"interrupted_by": "hurt"}})
        return world.handler(request)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        engine = MiningDFSEngine(skills, ledger_path=tmp_path / "ledger.json")
        skills._mining_dfs = engine
        assert engine.run(action="status")["ok"]
        for cell in corridor:
            engine._record_corridor(cell)
        engine._init_collar(stand, target_y=y, geofence=None, viable_dirs=["east"])

        result = skills.mine_dfs(
            target="iron", target_y=y, goal_count=1, max_duration_s=5 if case == "short_budget" else 32,
        )
        assert result["target_gained"] == world._count("raw_iron") == 1
        if case == "hurt":
            assert interrupted and result["stop_reason"] == "hurt" and result["requires_replan"]
            assert result["pos_after"] is None and result["last_confirmed_pos"] == world.pos
        else:
            assert result["stop_reason"] == "quota_reached"
        if niche_origin is not None:
            assert world.pos == niche_origin
        assert all(world.block_at(cell) == "air" for cell in corridor)

        if case not in {"dry", "high_shaft"}:
            assert [cell for cell, _, _ in world.dig_log] == [first_ore]
            assert not engine.ledger.utility_niches
            assert "utility_niche" not in result
        else:
            placement = tuple(result["utility_niche"]["placement"])
            assert result["utility_niche"]["stand"] == list(stand)
            assert placement[0:2] == stand[0:2] and abs(placement[2]) == 1
            assert [cell for cell, _, _ in world.dig_log] == [first_ore, (0, y + 1, placement[2]), placement]
            assert skills._corridor_side_recess(world.pos) == (list(placement), True)
            assert skills._local_workbench_site(bot.status(), furnace=True) == (list(placement), "air")
            assert engine.ledger.utility_niches == [(stand, placement)]
            assert WorldLedger(engine.ledger.path).utility_niches == [(stand, placement)]
            assert placement not in engine.known_corridor_positions
            world.blocks[2, y + 1, 0] = "iron_ore"
            assert skills.mine_dfs(target="iron", target_y=y, goal_count=1)["target_gained"] == 1
            assert sum(name == "stone" for _, name, _ in world.dig_log) == 2

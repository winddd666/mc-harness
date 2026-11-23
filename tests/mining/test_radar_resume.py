import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec, ShaftEdge
from tests.mining._common import _MiningClock, _MockMineWorld


@pytest.mark.parametrize("plan", ["new_direction", "pending_direction", "pruned_direction", "stale_radar", "fishbone"])
def test_resume_target_layer_uses_newly_detected_nearby_ore(monkeypatch, plan):
    anchor, collar, ore = (0, 17, 0), (0, 17, -3), (4, 18, -4)
    world = _MockMineWorld(
        start_pos=(0.5, 17.0, 0.5), surface_y=64, simulate_realistic_reach_and_pockets=True,
    )
    for z in range(-3, 1):
        world.blocks[(0, 17, z)] = world.blocks[(0, 18, z)] = "air"
    for z in range(-3, 0):
        world.blocks[(4, 17, z)] = world.blocks[(4, 18, z)] = "air"
    if plan != "stale_radar":
        world.blocks[ore] = "iron_ore"
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", clock.sleep)

    south = BranchSpec("spine_forward", "south", 3)
    branches = [south]
    if plan in {"pending_direction", "pruned_direction"}:
        east = BranchSpec("spine_forward", "east", 4)
        if plan == "pruned_direction":
            east.status, east.prune_reason = "pruned", "fluid_or_bedrock"
        branches.append(east)

    def handler(request):
        clock.now += 0.025
        if plan == "stale_radar" and request.url.path.endswith("/find_blocks"):
            args = json.loads(request.content)
            if "iron_ore" in args.get("types", ()):
                return httpx.Response(200, json={"ok": True, "result": {"blocks": [{"name": "iron_ore", "pos": list(ore)}]}})
        response = world.handler(request)
        if plan in {"pruned_direction", "stale_radar", "fishbone"} and world.dig_log:
            clock.now += 20
        return response

    with BotSession("tok", bot_username="ResumeWithNearbyRadar", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        root = engine._create_node(kind="collar", anchor=collar, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = root.node_id
        spine = engine._create_node(
            kind="spine", anchor=anchor, parent_id=root.node_id,
            edge_from_parent=ShaftEdge("spine_forward", "south", [collar, anchor]), branches=branches,
        )
        engine.target_y = 16
        result = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=20,
                            strategy="fishbone" if plan == "fishbone" else "radar")

    first = world.dig_log[0][0]
    if plan in {"new_direction", "pending_direction"}:
        assert (first[0], first[2]) == (1, 0)
        assert result["target_gained"] == world._count("raw_iron") == 1
        assert result["stop_reason"] == "quota_reached"
        assert south.status == "pending"
        assert sum(branch.direction == "east" for branch in spine.branches) == 1
    else:
        assert (first[0], first[2]) == (0, 1)
        if plan == "pruned_direction":
            assert east.status == "pruned" and east.prune_reason == "fluid_or_bedrock"

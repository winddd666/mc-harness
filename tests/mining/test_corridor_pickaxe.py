import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from tests.mining._common import _MiningClock, _MockMineWorld


@pytest.mark.parametrize("path", ["vein", "stair", "stair_without_diamond"])
def test_ancient_debris_uses_the_required_pickaxe(monkeypatch, path):
    y = 15 if path == "vein" else 17
    stone = {"name": "stone_pickaxe", "count": 1, "slot": 9}
    diamond = {"name": "diamond_pickaxe", "count": 1, "slot": 10}
    inventory = [stone, {"name": "cobblestone", "count": 8, "slot": 11}]
    if path != "stair_without_diamond":
        inventory.append(diamond)
    ore = (1, y if path == "vein" else y - 1, 0)
    world = _MockMineWorld(
        start_pos=(0.5, float(y), 0.5), surface_y=80, dimension="the_nether", inventory_items=inventory,
    )
    world.blocks[(0, y, 0)] = world.blocks[(0, y + 1, 0)] = "air"
    world.blocks[ore] = "ancient_debris"

    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        skills = MacroSkills(bot)
        engine = skills.mining_dfs
        assert engine.run(action="status")["ok"]
        engine.target_y = 15
        collar = engine._init_collar((0, y, 0), target_y=15, geofence=None, viable_dirs=["east"])
        if path == "stair_without_diamond":
            result = engine._dig_stair_down_edge(
                direction="east", max_steps=1, target_y=15, target_blocks=("nether_quartz_ore",),
                parent_node_id=collar.node_id, geofence=None, deadline=math.inf, min_hp_ref=[20.0],
            )
            assert result["stop_reason"] == "insufficient_pickaxe_tier"
            assert world.block_at(ore) == "ancient_debris"
            assert engine.deferred_ores[ore].required_tier == 4
        else:
            result = skills.mine_dfs(target="ancient_debris", target_y=15, goal_count=1, max_duration_s=8)
            assert [tool for _, block, tool in world.dig_log if block == "ancient_debris"] == ["diamond_pickaxe"]
            assert result["stop_reason"] == "quota_reached"
            assert result["target_gained"] == world._count("ancient_debris") == 1
        if path != "vein":
            assert any(block == "stone" and tool == "stone_pickaxe" for _, block, tool in world.dig_log)


@pytest.mark.parametrize("stone_uses", [0, 1, 23])
def test_diamond_descent_selects_pickaxe_again_for_rock_after_ore(stone_uses):
    iron = {"name": "iron_pickaxe", "count": 1, "slot": 9, "durability": [15, 250]}
    stone = {"name": "stone_pickaxe", "count": 1, "slot": 10, "durability": [stone_uses, 131]}
    world = _MockMineWorld(
        start_pos=(0.5, 16.0, 0.5), surface_y=64, track_durability=True,
        inventory_items=[iron, stone] if stone_uses else [iron],
    )
    shield = {"name": "shield", "count": 1, "slot": 45}
    world.offhand = dict(shield)
    world.blocks[(0, 16, 0)] = world.blocks[(0, 17, 0)] = "air"
    world.blocks[(1, 17, 0)] = "diamond_ore"

    with BotSession("tok", bot_username="DescentPickaxe", transport=httpx.MockTransport(world.handler)) as bot:
        result = MacroSkills(bot).mining_dfs._dig_stair_down_edge(
            direction="east", max_steps=1, target_y=-54, target_blocks=("diamond_ore",),
            parent_node_id=0, geofence=None, deadline=math.inf, min_hp_ref=[20.0],
        )

    expected_rock_tools = ["stone_pickaxe" if index < stone_uses else "iron_pickaxe" for index in range(2)]
    assert result["steps_done"] == 1
    assert world.dig_log == [
        ((1, 17, 0), "diamond_ore", "iron_pickaxe"),
        ((1, 16, 0), "stone", expected_rock_tools[0]),
        ((1, 15, 0), "stone", expected_rock_tools[1]),
    ]
    assert world._count("diamond") == 1
    remaining_iron = next(row["durability"][0] for row in world.items if row["name"] == "iron_pickaxe")
    assert remaining_iron == 14 - expected_rock_tools.count("iron_pickaxe")
    assert world.offhand == shield


@pytest.mark.parametrize("outcome", [
    "completed", "deadline", "already_parked", "previous_offhand", "wet", "busy", "respawned", "unreleased", "fake_swap",
])
def test_dfs_hands_back_parked_iron_pickaxe_when_safe(monkeypatch, outcome):
    clock = _MiningClock()
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.monotonic", clock.monotonic)
    iron = {"name": "iron_pickaxe", "count": 1, "slot": 9, "durability": [23, 250]}
    items = [
        {"name": "stone_pickaxe", "count": 1, "slot": 10, "durability": [51, 131]},
        {"name": "cobblestone", "count": 32, "slot": 11},
    ]
    world = _MockMineWorld(inventory_items=items if outcome == "already_parked" else [*items, iron])
    if outcome == "already_parked":
        world.offhand = {**iron, "slot": 45}
    elif outcome == "previous_offhand":
        world.offhand = {"name": "torch", "count": 2, "slot": 45}
    finished = False
    post_actions = []

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if finished and endpoint == "equip":
            post_actions.append(json.loads(request.content))
            if outcome == "fake_swap":
                return httpx.Response(200, json={"ok": True, "result": {"equipped": {"name": "cobblestone"}}})
        if finished and endpoint == "dig" and outcome == "unreleased":
            raise httpx.ReadTimeout("dig still pending", request=request)
        response = world.handler(request)
        if endpoint == "status" and finished and outcome in {"wet", "busy", "respawned"}:
            body = response.json()
            body["result"].update({
                "wet": {"in_water": True}, "busy": {"busy": "dig"}, "respawned": {"last_death": {"t": 2}},
            }[outcome])
            return httpx.Response(200, json=body)
        return response

    with BotSession("tok", bot_username="PickaxeHandoff", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs

        def excavate(**kwargs):
            nonlocal finished
            engine.bot.status()
            chosen, _, _, _ = engine._equip_for_block_tier(1)
            assert chosen["name"] == "stone_pickaxe"
            assert world.offhand["name"] == "iron_pickaxe"
            finished = True
            if outcome == "deadline":
                clock.now = engine._budget_session.deadline
                engine.bot.status()
            elif outcome == "unreleased":
                engine.bot.call("dig", {"pos": [0, 79, 0]})
            return {"ok": True, "stop_reason": "quota_reached"}

        monkeypatch.setattr(engine, "_run", excavate)
        result = engine.run(target="diamond", max_duration_s=20)
        if outcome in {"completed", "deadline", "already_parked", "previous_offhand"}:
            replacement = "torch" if outcome == "previous_offhand" else "cobblestone"
            assert world.offhand["name"] == replacement
            assert world.held["name"] == "stone_pickaxe"
            assert post_actions == [{"item": replacement, "slot": "off-hand"}]
            assert result["pickaxe_handoff"] == {"item": "iron_pickaxe", "restored": True}
            held = bot.call("equip", {"item": "iron_pickaxe", "slot": "hand"})["held"]
            assert held["name"] == iron["name"] and held["durability"] == iron["durability"]
        elif outcome == "fake_swap":
            assert world.offhand["name"] == "iron_pickaxe"
            assert post_actions == [{"item": "cobblestone", "slot": "off-hand"}]
            assert result["pickaxe_handoff"] == {"item": "iron_pickaxe", "restored": False}
        else:
            assert not post_actions
            assert world.offhand["name"] == "iron_pickaxe"
            if outcome == "respawned":
                assert result["stop_reason"] == "life_changed"
            elif outcome == "unreleased":
                assert result["timeout_path"] == "dig"
        assert clock.now <= 1020.0

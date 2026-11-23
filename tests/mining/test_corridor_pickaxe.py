import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from tests.mining._common import _MockMineWorld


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

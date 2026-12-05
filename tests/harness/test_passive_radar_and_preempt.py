"""Tests for PassiveSpatialRadar (128m/64m) and 3-item hard-preempt whitelist."""

from __future__ import annotations

import time

from mc_agent.harness.passive_radar import (
    BLOCK_SCAN_RADIUS,
    ENTITY_SCAN_RADIUS,
    OVERWORLD_RADAR_BLOCKS,
    PassiveSpatialRadar,
    radar_blocks_for_dimension,
)
from mc_agent.harness.stage3_prep import detect_stage3_surface_preempt
from mc_agent.harness.world_memory import WorldMemory


def test_overworld_radar_includes_underground_treasures_and_excludes_temples() -> None:
    blocks = set(radar_blocks_for_dimension("overworld"))
    for must_have in ("bell", "bee_nest", "pumpkin", "amethyst_cluster", "trial_spawner", "vault", "sculk_catalyst", "end_portal_frame"):
        assert must_have in blocks
    for must_exclude in ("chiseled_sandstone", "stone_pressure_plate", "tripwire", "mossy_cobblestone"):
        assert must_exclude not in blocks
    assert set(OVERWORLD_RADAR_BLOCKS) == blocks


def test_passive_radar_displacement_throttling_and_ingestion() -> None:
    calls: list[tuple[str, dict]] = []

    class _FakeBot:
        def call(self, endpoint: str, body: dict, timeout_s: float = 2.0):
            calls.append((endpoint, dict(body)))
            if endpoint == "find_blocks":
                return {"blocks": [{"name": "amethyst_cluster", "pos": [12, -20, 15]}]}
            if endpoint == "get_entities":
                return {"entities": [{"name": "axolotl", "id": 7, "pos": [10, -20, 10], "distance": 5.0}]}
            return {}

    wm = WorldMemory()
    radar = PassiveSpatialRadar()
    bot = _FakeBot()

    st1 = radar.maybe_scan(bot, wm, pos=[0, 70, 0], dim="overworld")
    assert st1["blocks_recorded"] >= 1
    assert any(ep == "find_blocks" and body["radius"] == BLOCK_SCAN_RADIUS for ep, body in calls)
    assert any(ep == "get_entities" and body["radius"] == ENTITY_SCAN_RADIUS for ep, body in calls)
    assert len(calls) == 2

    # Small move (<32m): neither block nor entity radar should fire
    radar.maybe_scan(bot, wm, pos=[10, 70, 10], dim="overworld")
    assert len(calls) == 2

    # Medium move (>=32m, <64m): entity radar fires, block radar stays throttled
    radar.maybe_scan(bot, wm, pos=[35, 70, 0], dim="overworld")
    assert len(calls) == 3
    assert calls[-1][0] == "get_entities"

    # Large move (>=64m from [0,70,0]): block radar fires again
    radar.maybe_scan(bot, wm, pos=[70, 70, 0], dim="overworld")
    assert any(ep == "find_blocks" for ep, _ in calls[3:])


def test_preempt_blocks_static_targets_and_allows_only_3_whitelist_items() -> None:
    wm = WorldMemory()
    wm.observe_blocks([{"name": "lava", "x": 5, "y": 64, "z": 5}], dim="overworld")
    wm.observe_entities([{"name": "villager", "id": 1, "pos": [4, 64, 4]}], dim="overworld")

    # Static/frequent targets (villager trade, lava_bucket) must NEVER hard-preempt
    assert detect_stage3_surface_preempt(
        current_key="minecraft:story/enchant_item",
        pos=[0, 64, 0],
        norm_dim="overworld",
        completed_advs=set(),
        combined_counts={"emerald": 5, "bucket": 1, "iron_ingot": 6},
        cooldowns={},
        wm=wm,
        surface_confirmed_fn=lambda: True,
    ) is None

    # 1) Axolotl + water_bucket -> triggers +30
    assert detect_stage3_surface_preempt(
        current_key="minecraft:story/mine_diamond",
        pos=[0, -20, 0],
        norm_dim="overworld",
        completed_advs=set(),
        combined_counts={"water_bucket": 1},
        cooldowns={},
        wm=wm,
        surface_confirmed_fn=lambda: False,
        nearby_entities=[{"name": "axolotl", "distance": 8.0}],
    ) == "minecraft:husbandry/axolotl_in_a_bucket"

    # 2) Parrot + spyglass -> triggers +15
    assert detect_stage3_surface_preempt(
        current_key="minecraft:story/enchant_item",
        pos=[0, 70, 0],
        norm_dim="overworld",
        completed_advs=set(),
        combined_counts={"spyglass": 1},
        cooldowns={},
        wm=wm,
        surface_confirmed_fn=lambda: True,
        nearby_entities=[{"name": "parrot", "distance": 14.0}],
    ) == "minecraft:adventure/spyglass_at_parrot"

    # 3) Ghast + spyglass in Nether (safe vs melee pressure)
    assert detect_stage3_surface_preempt(
        current_key="minecraft:nether/find_fortress",
        pos=[0, 60, 0],
        norm_dim="the_nether",
        completed_advs=set(),
        combined_counts={"spyglass": 1},
        cooldowns={},
        wm=wm,
        surface_confirmed_fn=lambda: True,
        nearby_entities=[{"name": "ghast", "distance": 30.0}],
        hostile_melee_near=False,
    ) == "minecraft:adventure/spyglass_at_ghast"

    assert detect_stage3_surface_preempt(
        current_key="minecraft:nether/find_fortress",
        pos=[0, 60, 0],
        norm_dim="the_nether",
        completed_advs=set(),
        combined_counts={"spyglass": 1},
        cooldowns={},
        wm=wm,
        surface_confirmed_fn=lambda: True,
        nearby_entities=[{"name": "ghast", "distance": 30.0}],
        hostile_melee_near=True,
    ) is None

    # Cooldown suppresses repeat trigger
    assert detect_stage3_surface_preempt(
        current_key="minecraft:story/mine_diamond",
        pos=[0, -20, 0],
        norm_dim="overworld",
        completed_advs=set(),
        combined_counts={"water_bucket": 1},
        cooldowns={"minecraft:husbandry/axolotl_in_a_bucket": time.monotonic() + 300.0},
        wm=wm,
        surface_confirmed_fn=lambda: False,
        nearby_entities=[{"name": "axolotl", "distance": 8.0}],
    ) is None

"""Tests for Stage 3 catalog, evidence gating, multiplayer night mining, and combat tool gating."""

from __future__ import annotations

from mc_agent.harness.stage3_catalog import (
    BLOCKED_STAGE3_ADVANCEMENTS,
    STAGE3_CATALOG,
    collect_stage3_catalog_candidates,
    decide_next_trip,
    is_allowed_at_night,
    should_expose_combat_tool,
)
from mc_agent.harness.stage3_prep import can_attempt_stage3_target
from mc_agent.harness.world_memory import WorldMemory


def test_blocked_advancements_and_evidence_gating() -> None:
    assert "minecraft:husbandry/make_a_sign_glow" in BLOCKED_STAGE3_ADVANCEMENTS
    assert can_attempt_stage3_target("minecraft:husbandry/make_a_sign_glow", {}, has_iron_or_better=True) is False

    wm = WorldMemory()
    # Without fish habitat or pumpkin evidence, evidence-gated targets are blocked
    assert can_attempt_stage3_target(
        "minecraft:husbandry/tactical_fishing",
        {"water_bucket": 1},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is False
    assert can_attempt_stage3_target(
        "minecraft:adventure/summon_iron_golem",
        {"iron_ingot": 40},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is False

    # Once pumpkin POI is observed in WorldMemory, iron golem passes evidence gate
    wm.observe_blocks([{"name": "pumpkin", "pos": [15, 64, 10]}], dim="overworld")
    assert can_attempt_stage3_target(
        "minecraft:adventure/summon_iron_golem",
        {"iron_ingot": 40},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is None  # passes Stage 3 evidence gate to fall through to core material check


def test_night_routing_and_combat_tool_gating() -> None:
    assert is_allowed_at_night("minecraft:story/enchant_item") is True
    assert is_allowed_at_night("minecraft:adventure/use_lodestone") is True
    assert is_allowed_at_night("minecraft:husbandry/tactical_fishing") is False

    assert should_expose_combat_tool("minecraft:nether/obtain_blaze_rod") is True
    assert should_expose_combat_tool("minecraft:story/deflect_arrow") is True
    assert should_expose_combat_tool("minecraft:adventure/trade") is False
    assert should_expose_combat_tool("minecraft:story/enchant_item") is False

    # Probe pool includes the 3 live-test candidates
    for key in (
        "minecraft:adventure/summon_iron_golem",
        "minecraft:adventure/crafters_crafting_crafters",
        "minecraft:adventure/read_power_of_chiseled_bookshelf",
    ):
        assert STAGE3_CATALOG[key].pool == "probe"


def test_night_underground_mine_and_spyglass_candidates() -> None:
    wm = WorldMemory()
    cands = collect_stage3_catalog_candidates(
        v_anchor=[100.0, 64.0, 100.0],
        vb=[100, 64, 102],
        world_memory=wm,
        completed=set(),
        bag_counts={"diamond": 5, "iron_pickaxe": 1},
        counts={"diamond": 5, "iron_pickaxe": 1, "amethyst_shard": 1, "copper_ingot": 2},
        origin_pos=[100.0, 64.0, 100.0],
        is_dusk_or_night=True,
        is_cooled=lambda _: False,
    )
    keys = [t.key for _, t in cands]
    assert "stage3_craft_spyglass" in keys
    assert "stage3_night_underground_mine" in keys

    # Pluggable decision boundary falls back cleanly if planner raises
    picked = decide_next_trip(cands, planner_fn=lambda _: (_ for _ in ()).throw(RuntimeError("timeout")))
    assert picked is not None
    assert picked.key == "stage3_craft_spyglass"


def test_nether_dimension_isolation_and_structure_evidence_gates() -> None:
    wm = WorldMemory()
    # Overworld-only targets must never be dispatched while in the_nether
    for target in (
        "minecraft:husbandry/breed_an_animal",
        "minecraft:adventure/trade",
        "minecraft:story/enchant_item",
        "minecraft:story/enter_the_nether",
        "minecraft:adventure/use_lodestone",
    ):
        assert can_attempt_stage3_target(
            target,
            {"emerald": 10, "crossbow": 1, "compass": 1, "diamond": 5, "obsidian": 4, "book": 1, "wheat": 4},
            has_iron_or_better=True,
            world_memory=wm,
            origin=[0, 64, 0],
            dim="the_nether",
        ) is False

    # Permanently blocked ultra-low-ROI / API-unsupported targets
    for target in (
        "minecraft:husbandry/make_a_sign_glow",
        "minecraft:husbandry/place_dried_ghast_in_water",
        "minecraft:adventure/sniper_duel",
        "minecraft:nether/get_wither_skull",
        "minecraft:nether/distract_piglin",
    ):
        assert target in BLOCKED_STAGE3_ADVANCEMENTS
        assert can_attempt_stage3_target(target, {}, has_iron_or_better=True, dim="overworld") is False

    # Condition-gated targets: blocked without evidence/items, unlocked once WorldMemory or item satisfies gate
    for target in (
        "minecraft:adventure/avoid_vibration",
        "minecraft:adventure/minecraft_trials_edition",
        "minecraft:adventure/brush_armadillo",
        "minecraft:adventure/salvage_sherd",
        "minecraft:adventure/play_jukebox_in_meadows",
        "minecraft:story/follow_ender_eye",
    ):
        assert can_attempt_stage3_target(
            target,
            {},
            has_iron_or_better=True,
            world_memory=wm,
            origin=[0, 64, 0],
            dim="overworld",
        ) is False

    # Music disc unlocks play_jukebox_in_meadows
    assert can_attempt_stage3_target(
        "minecraft:adventure/play_jukebox_in_meadows",
        {"music_disc_cat": 1},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is None

    # WorldMemory radar discoveries unlock sculk / trials / stronghold (0 eyes needed!) / sherd
    wm.observe_blocks(
        [
            {"name": "sculk_catalyst", "pos": [40, -30, 20]},
            {"name": "trial_spawner", "pos": [-50, -20, 30]},
            {"name": "end_portal_frame", "pos": [120, -10, 80]},
            {"name": "suspicious_sand", "pos": [30, 64, -20]},
        ],
        dim="overworld",
    )
    for target in (
        "minecraft:adventure/avoid_vibration",
        "minecraft:adventure/minecraft_trials_edition",
        "minecraft:story/follow_ender_eye",
        "minecraft:adventure/salvage_sherd",
    ):
        assert can_attempt_stage3_target(
            target,
            {},
            has_iron_or_better=True,
            world_memory=wm,
            origin=[0, 64, 0],
            dim="overworld",
        ) is None

    # Re-enter existing Nether portal candidate fires once enter_the_nether is done and portal is memorized
    wm.observe_blocks([{"name": "nether_portal", "pos": [12, 64, 8]}], dim="overworld")
    cands = collect_stage3_catalog_candidates(
        v_anchor=[0.0, 64.0, 0.0],
        vb=[0, 64, 2],
        world_memory=wm,
        completed={"minecraft:story/enter_the_nether"},
        bag_counts={"iron_pickaxe": 1},
        counts={"iron_pickaxe": 1},
        origin_pos=[0.0, 64.0, 0.0],
        is_dusk_or_night=False,
        is_cooled=lambda _: False,
    )
    assert "stage3_reenter_nether_portal" in [t.key for _, t in cands]


def test_root_child_and_item_driven_unlocks() -> None:
    wm = WorldMemory()
    # All 10 formerly-ungated root-child targets are blocked without item/POI evidence
    for target in (
        "minecraft:adventure/trim_with_any_armor_pattern",
        "minecraft:adventure/voluntary_exile",
        "minecraft:adventure/heart_transplanter",
        "minecraft:adventure/spyglass_at_parrot",
        "minecraft:adventure/under_lock_and_key",
        "minecraft:husbandry/allay_deliver_item_to_player",
        "minecraft:husbandry/obtain_sniffer_egg",
        "minecraft:husbandry/ride_a_boat_with_a_goat",
        "minecraft:husbandry/silk_touch_nest",
        "minecraft:husbandry/tadpole_in_a_bucket",
        "minecraft:husbandry/obtain_netherite_hoe",
        "minecraft:husbandry/wax_on",
        "minecraft:husbandry/wax_off",
        "minecraft:nether/ride_strider",
        "minecraft:nether/charge_respawn_anchor",
        "minecraft:nether/brew_potion",
    ):
        assert can_attempt_stage3_target(
            target,
            {},
            has_iron_or_better=True,
            world_memory=wm,
            origin=[0, 64, 0],
            dim="the_nether" if target.startswith("minecraft:nether/") else "overworld",
        ) is False

    # Item-driven unlocks fire immediately once required items arrive
    assert can_attempt_stage3_target(
        "minecraft:husbandry/obtain_netherite_hoe",
        {"ancient_debris": 4, "netherite_upgrade_smithing_template": 1},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is None
    assert can_attempt_stage3_target(
        "minecraft:nether/charge_respawn_anchor",
        {"crying_obsidian": 6, "glowstone": 4},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="the_nether",
    ) is None
    assert can_attempt_stage3_target(
        "minecraft:husbandry/wax_on",
        {"honeycomb": 1, "copper_block": 1},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is None
    assert can_attempt_stage3_target(
        "minecraft:adventure/trim_with_any_armor_pattern",
        {"snout_armor_trim_smithing_template": 1},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is None
    assert can_attempt_stage3_target(
        "minecraft:nether/brew_potion",
        {"blaze_rod": 1},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is True
    wm.observe_blocks([{"name": "vault", "pos": [20, -10, 15]}], dim="overworld")
    assert can_attempt_stage3_target(
        "minecraft:adventure/under_lock_and_key",
        {"trial_key": 1},
        has_iron_or_better=True,
        world_memory=wm,
        origin=[0, 64, 0],
        dim="overworld",
    ) is None

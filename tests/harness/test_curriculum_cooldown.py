"""Unit tests for smart curriculum cooldowns, backbone protection, and event-driven wake-ups."""

from __future__ import annotations

from types import SimpleNamespace

from mc_agent.harness.curriculum_cooldown import (
    PROTECTED_BACKBONE_TARGETS,
    update_smart_cooldown,
    wake_cooled_targets_on_evidence,
)


def test_backbone_stage1_stage2_targets_never_get_600s_cooldown() -> None:
    cooldowns: dict[str, float] = {}
    fails: dict[str, int] = {}
    for key in PROTECTED_BACKBONE_TARGETS:
        for _ in range(5):
            switched = update_smart_cooldown(
                cooldowns, fails, target_key=key,
                objective_verified=False, material_progress=False, now=100.0,
            )
            assert not switched
            assert key not in cooldowns


def test_stage3_branch_progress_exemption_and_two_zero_progress_switch() -> None:
    cooldowns: dict[str, float] = {}
    fails: dict[str, int] = {}
    # 1st zero-progress fail -> no 600s switch yet
    assert not update_smart_cooldown(
        cooldowns, fails, target_key="stage3_harvest_obsidian",
        objective_verified=False, material_progress=False, now=100.0,
    )
    # Material progress (e.g. obsidian 4 -> 8) resets fail counter
    assert not update_smart_cooldown(
        cooldowns, fails, target_key="stage3_harvest_obsidian",
        objective_verified=False, material_progress=True, now=120.0,
    )
    assert fails["stage3_harvest_obsidian"] == 0
    # Two consecutive zero-progress fails -> 600s branch switch
    assert not update_smart_cooldown(
        cooldowns, fails, target_key="stage3_harvest_obsidian",
        objective_verified=False, material_progress=False, now=140.0,
    )
    assert update_smart_cooldown(
        cooldowns, fails, target_key="stage3_harvest_obsidian",
        objective_verified=False, material_progress=False, now=160.0,
    )
    assert cooldowns["stage3_harvest_obsidian"] >= 760.0


def test_event_driven_early_wakeup_clears_cooldown() -> None:
    cooldowns = {
        "minecraft:story/enter_the_nether": 900.0,
        "stage3_harvest_obsidian": 900.0,
    }
    wm = SimpleNamespace(
        query_pois=lambda names, origin, dim, limit=1: (
            [{"name": "lava", "pos": [10, 60, 10], "dist": 12.0}] if "lava" in names else []
        )
    )
    woken = wake_cooled_targets_on_evidence(
        cooldowns,
        cur_dim="overworld",
        counts={"obsidian": 10, "flint_and_steel": 1, "water_bucket": 1},
        world_memory=wm,
        origin_pos=[0.0, 64.0, 0.0],
        now=200.0,
    )
    assert "minecraft:story/enter_the_nether" in woken
    assert "stage3_harvest_obsidian" in woken
    assert not cooldowns

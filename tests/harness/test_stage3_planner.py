"""Unit tests for Stage 3 Home-Centric Strategic Planner (single-purpose expeditions)."""
from __future__ import annotations

from mc_agent.harness.stage3_planner import (
    check_stage3_planner_complete,
    collect_stage3_home_candidates,
    is_stage3_home_ready,
)
from mc_agent.harness.world_memory import WorldMemory


def _make_settled_village_wm(tmp_path, *, include_old_stash: bool = False):
    wm = WorldMemory(path=tmp_path / "wm_s3.json")
    wm.observe_entities([{"type": "passive", "name": "villager", "pos": [300.5, 64.0, 0.5]}], dim="overworld")
    wm.record_bed_spawn([303, 64, 2], dim="overworld")
    wm.update_container([304, 64, 2], {"diamond_pickaxe": 1, "iron_ingot": 2, "diamond": 2}, block_name="barrel", dim="overworld")
    if include_old_stash:
        wm.update_container([10, 65, 10], {"diamond_pickaxe": 1}, block_name="chest", dim="overworld")
    return wm


def test_stage3_home_ready_requires_relocation_complete(tmp_path) -> None:
    wm_pending = _make_settled_village_wm(tmp_path, include_old_stash=True)
    ready, _, _ = is_stage3_home_ready(wm_pending, cur_dim="overworld", leash_active=False)
    assert ready is False

    wm_done = _make_settled_village_wm(tmp_path, include_old_stash=False)
    ready2, anchor, vb = is_stage3_home_ready(wm_done, cur_dim="overworld", leash_active=False)
    assert ready2 is True
    assert anchor is not None
    assert vb == [304, 64, 2]


def test_stage3_planner_emits_single_purpose_expeditions(tmp_path) -> None:
    wm = _make_settled_village_wm(tmp_path)
    bag = {"stone_sword": 1, "bread": 8}
    total = {"stone_sword": 1, "bread": 8, "diamond_pickaxe": 1, "iron_ingot": 2, "diamond": 2}
    cands = collect_stage3_home_candidates(
        cur_dim="overworld",
        leash_active=False,
        world_memory=wm,
        completed={"minecraft:story/shiny_gear"},
        bag_counts=bag,
        counts=total,
        origin_pos=[302.0, 64.0, 1.0],
        is_dusk_or_night=False,
        is_cooled=lambda _: False,
    )
    keys = [t.key for _, t in cands]
    assert "stage3_village_trade_prep" in keys
    assert "stage3_fetch_books" in keys
    assert "stage3_mine_lapis_and_diamonds" in keys
    assert "stage3_harvest_obsidian" in keys

    lapis_t = next(t for _, t in cands if t.key == "stage3_mine_lapis_and_diamonds")
    assert "x=304, y=64, z=2" in lapis_t.task
    assert "lapis" in lapis_t.task


def test_stage3_planner_return_and_bank_only_on_surface(tmp_path) -> None:
    wm = _make_settled_village_wm(tmp_path)
    # Underground at y=40 -> must NOT force surface climb at night
    cands_ug = collect_stage3_home_candidates(
        cur_dim="overworld",
        leash_active=False,
        world_memory=wm,
        completed={"minecraft:story/shiny_gear", "minecraft:adventure/trade"},
        bag_counts={"diamond_pickaxe": 1, "obsidian": 6},
        counts={"diamond_pickaxe": 1, "obsidian": 6, "diamond": 2},
        origin_pos=[450.0, 40.0, 0.0],
        is_dusk_or_night=True,
        is_cooled=lambda _: False,
    )
    assert all(t.key != "stage3_return_and_bank" for _, t in cands_ug)

    # Surface at y=64 -> emit return_and_bank
    cands_surf = collect_stage3_home_candidates(
        cur_dim="overworld",
        leash_active=False,
        world_memory=wm,
        completed={"minecraft:story/shiny_gear", "minecraft:adventure/trade"},
        bag_counts={"diamond_pickaxe": 1, "obsidian": 6},
        counts={"diamond_pickaxe": 1, "obsidian": 6, "diamond": 2},
        origin_pos=[450.0, 64.0, 0.0],
        is_dusk_or_night=True,
        is_cooled=lambda _: False,
    )
    assert cands_surf[0][1].key == "stage3_return_and_bank"
    assert check_stage3_planner_complete("stage3_return_and_bank", wm, {}, set(), origin_pos=[305.0, 64.0, 2.0]) == "stage3_returned_home"


def test_stage3_planner_objective_completion_hooks(tmp_path) -> None:
    wm = _make_settled_village_wm(tmp_path)
    assert check_stage3_planner_complete("stage3_fetch_books", wm, {}, set()) is None
    assert check_stage3_planner_complete("stage3_fetch_books", wm, {"book": 1}, set()) == "stage3_books_ready"

    assert check_stage3_planner_complete("stage3_mine_lapis_and_diamonds", wm, {}, set()) is None
    assert check_stage3_planner_complete("stage3_mine_lapis_and_diamonds", wm, {"lapis_lazuli": 1}, set()) == "stage3_lapis_diamonds_ready"

    # With books + lapis + 2 diamonds ready, 4 obsidian completes enchanting milestone
    assert check_stage3_planner_complete("stage3_harvest_obsidian", wm, {"book": 1, "lapis_lazuli": 1, "obsidian": 3}, set()) is None
    assert check_stage3_planner_complete("stage3_harvest_obsidian", wm, {"book": 1, "lapis_lazuli": 1, "obsidian": 4}, set()) == "stage3_obsidian_ready"

    assert check_stage3_planner_complete("stage3_prepare_flint_and_steel", wm, {}, set()) is None
    assert check_stage3_planner_complete("stage3_prepare_flint_and_steel", wm, {"flint_and_steel": 1}, set()) == "stage3_flint_and_steel_ready"

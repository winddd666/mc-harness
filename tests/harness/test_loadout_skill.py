"""Tests for batch loadout skill, outbound Gate Check, and dual-threshold stop-loss."""

from __future__ import annotations

from mc_agent.skills.macro.loadout_skill import (
    clamp_return_thresholds,
    compute_loadout_diff,
    evaluate_loadout_gate_check,
    evaluate_return_stop_loss,
    run_prepare_loadout,
)


def test_compute_loadout_diff_stashes_excess_valuables_and_withdraws_missing() -> None:
    bag = {"diamond": 8, "emerald": 4, "iron_sword": 1, "obsidian": 12}
    to_put, to_take = compute_loadout_diff(
        bag,
        keep_items={"obsidian": 10},
        withdraw_items={"water_bucket": 1, "shield": 1},
        stash_valuables=True,
    )
    put_map = {x["item"]: x["count"] for x in to_put}
    take_map = {x["item"]: x["count"] for x in to_take}
    assert put_map == {"diamond": 8, "emerald": 4, "obsidian": 2}
    assert take_map == {"shield": 1, "water_bucket": 1}


def test_gate_check_blocks_t2_t3_until_cap_or_barrel_full() -> None:
    bag = {"diamond": 5, "iron_pickaxe": 1}
    assert evaluate_loadout_gate_check(bag, danger_tier="T0")["passed"] is True
    assert evaluate_loadout_gate_check(bag, danger_tier="T1")["passed"] is True

    g1 = evaluate_loadout_gate_check(bag, danger_tier="T3", prior_blocks=0)
    assert g1["passed"] is False and g1["blocked"] is True
    assert g1["unbanked_valuables"] == {"diamond": 5}

    # Anti-deadlock cap: after 2 blocks, force pass
    g_cap = evaluate_loadout_gate_check(bag, danger_tier="T3", prior_blocks=2)
    assert g_cap["passed"] is True and g_cap.get("forced_pass") is True

    # Barrel full fallback: never deadlock
    g_full = evaluate_loadout_gate_check(bag, danger_tier="T2", barrel_full=True)
    assert g_full["passed"] is True and g_full.get("reason") == "barrel_full_fallback"


def test_stop_loss_clamps_planner_thresholds_and_enforces_hard_return() -> None:
    clamped = clamp_return_thresholds({"blaze_rod": 50, "diamond": 99})
    assert clamped == {"blaze_rod": 6, "diamond": 12}

    # Hard survival stop-loss: out of food
    r1 = evaluate_return_stop_loss(
        {"iron_sword": 1}, danger_tier="T3", health=16.0, food=4.0, food_items_in_bag=0
    )
    assert r1["action"] == "hard_return" and r1["reason"] == "out_of_food"

    # Hard survival stop-loss: low HP carrying rare loot
    r2 = evaluate_return_stop_loss(
        {"blaze_rod": 1}, danger_tier="T3", health=6.0, food=18.0, food_items_in_bag=5
    )
    assert r2["action"] == "hard_return" and r2["reason"] == "low_hp_with_rare_loot"

    # Soft return when clamped threshold hit
    r3 = evaluate_return_stop_loss(
        {"blaze_rod": 6}, danger_tier="T3", health=18.0, food=18.0, food_items_in_bag=5, return_when={"blaze_rod": 50}
    )
    assert r3["action"] == "soft_return" and r3["reason"] == "loot_threshold_reached"


def test_run_prepare_loadout_end_to_end() -> None:
    class _FakeBot:
        def __init__(self) -> None:
            self.items = [{"name": "diamond", "count": 4}, {"name": "iron_sword", "count": 1}]

        def inventory(self):
            return {"items": list(self.items)}

    class _FakeSkills:
        def __init__(self) -> None:
            self.bot = _FakeBot()
            self.calls = []

        def container_batch(self, items, *, action, **kwargs):
            self.calls.append((action, list(items)))
            if action == "put":
                self.bot.items = [it for it in self.bot.items if it["name"] != "diamond"]
            elif action == "take":
                self.bot.items.append({"name": "water_bucket", "count": 1})
            return {"ok": True}

    sk = _FakeSkills()
    res = run_prepare_loadout(
        sk, x=10, y=64, z=20, withdraw_items=[{"item": "water_bucket", "count": 1}], danger_tier="T2"
    )
    assert res["ok"] is True
    assert res["gate_check"]["passed"] is True
    assert [c[0] for c in sk.calls] == ["put", "take"]

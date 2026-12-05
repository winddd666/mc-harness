"""Tests for 0-LLM Naked Suicide Scout preconditions and WorldMemory sweep loop."""

from __future__ import annotations

from typing import Any

from mc_agent.harness.naked_scout import (
    can_launch_naked_scout,
    is_bag_safe_for_naked_scout,
    run_naked_scout_sweep,
)
from mc_agent.harness.world_memory import WorldMemory


class _FakeScoutBot:
    def __init__(self) -> None:
        self.pos = [0.0, 64.0, 0.0]
        self.move_calls: list[dict[str, Any]] = []
        self.scan_calls = 0

    def status(self) -> dict[str, Any]:
        return {"pos": list(self.pos), "health": 20.0, "dimension": "overworld"}

    def call(self, route: str, payload: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        if route == "move_to":
            self.move_calls.append(dict(payload))
            self.pos[0] = float(payload["x"])
            self.pos[2] = float(payload["z"])
            return {"ok": True}
        if route == "find_blocks":
            self.scan_calls += 1
            if self.pos[0] >= 64.0:
                return {
                    "blocks": [
                        {"name": "end_portal_frame", "pos": [int(self.pos[0]) + 10, -12, 0]},
                        {"name": "bee_nest", "pos": [int(self.pos[0]) + 5, 68, 4]},
                    ]
                }
            return {"blocks": []}
        if route == "get_entities":
            return {"entities": []}
        return {"ok": True}


def test_naked_scout_safety_preconditions() -> None:
    wm = WorldMemory()
    assert is_bag_safe_for_naked_scout({}) == (True, [])
    assert is_bag_safe_for_naked_scout({"bread": 8, "dirt": 16}) == (True, [])
    safe, blocked = is_bag_safe_for_naked_scout({"bread": 4, "diamond_pickaxe": 1, "emerald": 5})
    assert safe is False
    assert blocked == ["diamond_pickaxe", "emerald"]

    ok, reason = can_launch_naked_scout(completed=set(), bag_counts={}, world_memory=wm)
    assert ok is False and reason == "spawn_bed_not_bound"

    ok2, reason2 = can_launch_naked_scout(
        completed={"minecraft:adventure/sleep_in_bed"},
        bag_counts={"iron_sword": 1},
        world_memory=wm,
    )
    assert ok2 is False and "iron_sword" in reason2

    ok3, reason3 = can_launch_naked_scout(
        completed={"minecraft:adventure/sleep_in_bed"},
        bag_counts={"bread": 8},
        world_memory=wm,
    )
    assert ok3 is True and reason3 == "ok"


def test_naked_scout_sweep_ignores_hurt_and_maps_world_memory() -> None:
    bot = _FakeScoutBot()
    wm = WorldMemory()
    steps_seen = 0

    def _stop_after_three() -> bool:
        nonlocal steps_seen
        steps_seen += 1
        return steps_seen > 3

    res = run_naked_scout_sweep(
        bot,
        wm,
        directions=("east",),
        max_duration_s=30.0,
        step_dist=32,
        stop_check=_stop_after_three,
    )
    assert res["ok"] is True
    assert res["steps"] == 3
    assert res["max_dist_m"] >= 96.0
    assert "end_portal_frame" in res["notable_discoveries"]
    assert "bee_nest" in res["notable_discoveries"]
    assert all(c.get("ignore_hurt") is True and c.get("allow_partial") is True for c in bot.move_calls)


def test_naked_scout_nether_simultaneous_fortress_and_bastion() -> None:
    wm = WorldMemory()
    ok, reason = can_launch_naked_scout(
        completed={"minecraft:adventure/sleep_in_bed"},
        bag_counts={},
        world_memory=wm,
        cur_dim="the_nether",
    )
    assert ok is True and reason == "ok"

    class _FakeNetherBot:
        def __init__(self) -> None:
            self.pos = [0.0, 64.0, 0.0]
            self.move_calls: list[dict[str, Any]] = []

        def status(self) -> dict[str, Any]:
            return {"pos": list(self.pos), "health": 20.0, "dimension": "the_nether"}

        def call(self, route: str, payload: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
            if route == "move_to":
                self.move_calls.append(dict(payload))
                self.pos[0] = float(payload["x"])
                self.pos[2] = float(payload["z"])
                return {"ok": True}
            if route == "find_blocks":
                return {
                    "blocks": [
                        {"name": "nether_bricks", "pos": [45, 64, 10]},
                        {"name": "gilded_blackstone", "pos": [-30, 64, 50]},
                    ]
                }
            return {"entities": []}

    bot = _FakeNetherBot()
    steps = 0

    def _stop() -> bool:
        nonlocal steps
        steps += 1
        return steps > 2

    res = run_naked_scout_sweep(bot, wm, dim="the_nether", max_duration_s=20.0, stop_check=_stop)
    assert res["ok"] is True
    assert res["dim"] == "the_nether"
    assert "nether_bricks" in res["notable_discoveries"]
    assert "gilded_blackstone" in res["notable_discoveries"]
    # First move sprints directly toward discovered Fortress coordinates (45, 10)
    assert bot.move_calls[0]["x"] == 45 and bot.move_calls[0]["z"] == 10

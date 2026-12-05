"""Offline unit tests for safe bucket/fluid interaction in McToolset.mc_interact."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


def _make_world_handler(
    *,
    pos: list[float],
    blocks: dict[tuple[int, int, int], dict[str, Any] | str],
    default_block: str = "air",
    inventory: dict[str, Any] | None = None,
    interact_response: dict[str, Any] | None = None,
    move_fn: Any = None,
):
    calls: list[tuple[str, dict[str, Any]]] = []

    def _lookup(x: int, y: int, z: int) -> dict[str, Any]:
        entry = blocks.get((x, y, z))
        if isinstance(entry, dict):
            return entry
        name = entry if isinstance(entry, str) else default_block
        return {"name": name, "pos": [x, y, z], "properties": {}}

    def handler(request: httpx.Request) -> httpx.Response:
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        calls.append((route, body))
        if route == "get_block":
            bx, by, bz = body["pos"]
            return httpx.Response(200, json={"ok": True, "result": _lookup(int(bx), int(by), int(bz))})
        if route == "status":
            return httpx.Response(
                200,
                json={"ok": True, "result": {"pos": list(pos), "dimension": "overworld", "alive": True, "ready": True}},
            )
        if route == "inventory":
            inv = inventory or {"held": {"name": "bucket", "count": 1}, "items": [{"name": "bucket", "count": 1}]}
            return httpx.Response(200, json={"ok": True, "result": inv})
        if route == "move_to":
            if move_fn is not None:
                return move_fn(body, pos)
            pos[:] = [float(body["x"]), float(body["y"]), float(body["z"])]
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos)}})
        if route == "interact":
            resp = interact_response or {
                "ok": True,
                "result": {
                    "block": "air",
                    "target": body.get("pos"),
                    "before": "lava",
                    "after": "air",
                    "changed": True,
                    "used": {"bucket": 1},
                    "gained": {"lava_bucket": 1},
                },
            }
            return httpx.Response(200, json=resp)
        raise AssertionError(f"Unexpected route: {route}")

    return handler, calls


def test_bucket_interact_blocks_4m_below_through_stone_floor_like_r47() -> None:
    """R47 ep#1/#2: bot at y=68, lava source at y=64 under stone floor must fail fast without /interact."""
    blocks: dict[tuple[int, int, int], dict[str, Any] | str] = {
        (11947, 64, 10408): {"name": "lava", "properties": {"level": 0}},
        (11946, 67, 10408): "stone",
        (11947, 67, 10408): "stone",
        (11947, 66, 10408): "stone",
        (11947, 65, 10408): "stone",
    }
    handler, calls = _make_world_handler(pos=[11946.5, 68.0, 10408.5], blocks=blocks)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_interact(x=11947, y=64, z=10408, item="bucket"))

    assert res["ok"] is False
    assert res["requires_replan"] is True
    assert res["error"]["code"] == "out_of_reach_vertical"
    assert res["error"]["blocking_block"]["name"] == "stone"
    assert "mc_skill_staircase" in res["error"]["message"]
    assert all(route != "interact" for route, _ in calls)


def test_bucket_interact_blocks_walled_underground_lava_like_r50_ep10() -> None:
    """R50 ep#10: bot at y=23, lava source at y=20 behind solid stone wall returns fluid_blocked_by_wall."""
    blocks: dict[tuple[int, int, int], dict[str, Any] | str] = {
        (10128, 20, 2608): {"name": "lava", "properties": {"level": 0}},
    }
    handler, calls = _make_world_handler(
        pos=[10128.3, 23.0, 2605.5],
        blocks=blocks,
        default_block="stone",
    )
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_interact(x=10128, y=20, z=2608, item="bucket"))

    assert res["ok"] is False
    assert res["requires_replan"] is True
    assert res["error"]["code"] == "fluid_blocked_by_wall"
    assert res["error"]["blocking_block"]["name"] == "stone"
    assert all(route != "interact" for route, _ in calls)


def test_bucket_interact_safely_approaches_dry_shore_then_scoops_lava() -> None:
    """When lava source is 5.5m away on same level, step onto verified dry shore (never lava) and scoop."""
    blocks: dict[tuple[int, int, int], dict[str, Any] | str] = {
        (6, 64, 0): {"name": "lava", "properties": {"level": 0}},
        (5, 64, 0): {"name": "lava", "properties": {"level": 0}},
        (5, 63, 0): "stone",
        (6, 63, 0): "stone",
    }
    # Solid stone floor at y=63 around x=0..4, z=-2..2; air above.
    for sx in range(0, 5):
        for sz in range(-2, 3):
            blocks[(sx, 63, sz)] = "stone"
    handler, calls = _make_world_handler(pos=[0.5, 64.0, 0.5], blocks=blocks, default_block="air")
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_interact(x=6, y=64, z=0, item="bucket"))

    assert res["ok"] is True
    assert res["result"]["gained"] == {"lava_bucket": 1}
    move_calls = [body for route, body in calls if route == "move_to"]
    assert len(move_calls) == 1
    moved_cell = (int(move_calls[0]["x"]), int(move_calls[0]["y"]), int(move_calls[0]["z"]))
    assert moved_cell not in {(5, 64, 0), (6, 64, 0)}
    assert move_calls[0]["stop_on"] == ["hurt", "death"]
    assert any(route == "interact" for route, _ in calls)


def test_bucket_interact_never_steps_into_lava_pool_or_void_when_no_safe_shore() -> None:
    """If every cell around lava source is lava or air chasm, never move_to and return fluid_out_of_reach."""
    blocks: dict[tuple[int, int, int], dict[str, Any] | str] = {
        (6, 64, 0): {"name": "lava", "properties": {"level": 0}},
    }
    for dx in range(-3, 4):
        for dz in range(-3, 4):
            if dx == 0 and dz == 0:
                continue
            blocks[(6 + dx, 63, dz)] = "lava"
            blocks[(6 + dx, 64, dz)] = "lava"
    handler, calls = _make_world_handler(pos=[0.5, 64.0, 0.5], blocks=blocks, default_block="air")
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_interact(x=6, y=64, z=0, item="bucket"))

    assert res["ok"] is False
    assert res["requires_replan"] is True
    assert res["error"]["code"] == "fluid_out_of_reach"
    assert all(route not in {"move_to", "interact"} for route, _ in calls)


def test_bucket_interact_direct_scoop_within_reach_does_not_move() -> None:
    """R51 ep#16: already on clear shore <=4.3m away -> go straight to /interact without move_to."""
    blocks: dict[tuple[int, int, int], dict[str, Any] | str] = {
        (6619, 85, 5704): {"name": "lava", "properties": {"level": 0}},
    }
    handler, calls = _make_world_handler(pos=[6621.6, 85.0, 5704.4], blocks=blocks, default_block="air")
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_interact(x=6619, y=85, z=5704, item="bucket"))

    assert res["ok"] is True
    assert all(route != "move_to" for route, _ in calls)
    assert any(route == "interact" for route, _ in calls)


def test_bucket_interact_normalizes_minecraft_namespace_for_flowing_lava() -> None:
    blocks: dict[tuple[int, int, int], dict[str, Any] | str] = {
        (1, 64, 0): {"name": "minecraft:lava", "properties": {"level": 2}},
    }
    handler, calls = _make_world_handler(pos=[0.5, 64.0, 0.5], blocks=blocks)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_interact(x=1, y=64, z=0, item="minecraft:bucket"))

    assert res["ok"] is False
    assert res["error"]["code"] == "interact_flowing_fluid"
    assert [r for r, _ in calls] == ["get_block"]


@pytest.mark.parametrize(
    "inv,expected_code",
    [
        ({"held": None, "offhand": {"name": "bucket", "count": 1}, "items": []}, "bucket_in_offhand"),
        ({"held": None, "offhand": None, "items": [{"name": "cobblestone", "count": 16}]}, "missing_item"),
    ],
)
def test_bucket_interact_detects_missing_or_offhand_empty_bucket(inv, expected_code) -> None:
    blocks: dict[tuple[int, int, int], dict[str, Any] | str] = {
        (2, 64, 0): {"name": "lava", "properties": {"level": 0}},
    }
    handler, calls = _make_world_handler(pos=[0.5, 64.0, 0.5], blocks=blocks, inventory=inv)
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        bot._last_inventory = inv
        res = json.loads(McToolset(bot).mc_interact(x=2, y=64, z=0, item="bucket"))

    assert res["ok"] is False
    assert res["requires_replan"] is True
    assert res["error"]["code"] == expected_code
    assert all(route != "interact" for route, _ in calls)


def test_bucket_interact_enriches_backend_path_not_found_with_replan_hint() -> None:
    blocks: dict[tuple[int, int, int], dict[str, Any] | str] = {
        (2, 64, 0): {"name": "lava", "properties": {"level": 0}},
    }
    backend_err = {
        "ok": False,
        "error": {
            "code": "path_not_found",
            "message": "No path to the goal!",
            "kb_hint": "对目标点水平跑图时省略 y",
        },
    }
    handler, _ = _make_world_handler(
        pos=[0.5, 64.0, 0.5],
        blocks=blocks,
        default_block="air",
        interact_response=backend_err,
    )
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = json.loads(McToolset(bot).mc_interact(x=2, y=64, z=0, item="bucket"))

    assert res["ok"] is False
    assert res["requires_replan"] is True
    assert res["error"]["code"] == "path_not_found"
    assert "不要用省略 y 的 mc_move_to 绕回地表" in res["error"]["kb_hint"]

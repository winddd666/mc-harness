"""Regression tests for the subtractive refactor (BUG-223, BUG-240..BUG-246)."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from mc_agent.bot import BotSession
from mc_agent.harness.agent import run_mc_agent
from mc_agent.harness.curriculum import CURRICULUM_PLAYBOOKS, select_next_target
from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.harness.mc_tools import McToolset
from mc_agent.harness.world_memory import WorldMemory
from mc_agent.skills.macro.workbench import _WorkbenchMixin


def test_bug240_bootstrap_iron_age_slim_copy() -> None:
    pb = CURRICULUM_PLAYBOOKS["bootstrap_iron_age"]
    assert "10 根原木" in pb.task
    assert "12 根原木" not in pb.task
    assert "首 3 块铁锭必须先" in pb.task


def test_bug242_episode_aborts_immediately_on_mid_episode_death_respawn() -> None:
    state = {"last_death": None, "calls": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/api/v1")
        if path == "/status":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "pos": [0.5, 64.0, 0.5],
                        "dimension": "overworld",
                        "health": 20.0,
                        "food": 20,
                        "ready": True,
                        "alive": True,
                        "on_ground": True,
                        "last_death": state["last_death"],
                    },
                },
            )
        if path == "/inventory":
            if state["calls"] >= 1:
                state["last_death"] = {"t": 12345, "pos": [10, 64, 10]}
            return httpx.Response(200, json={"ok": True, "result": {"items": []}})
        if path == "/events":
            return httpx.Response(200, json={"ok": True, "result": {"last_seq": 0, "events": []}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    def chat_fn(messages, tools=None, **kwargs):
        state["calls"] += 1
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": f"c{state['calls']}", "type": "function", "function": {"name": "mc_inventory", "arguments": "{}"}}
            ],
        }

    with BotSession("tok", bot_username="DeathAbortBot", transport=httpx.MockTransport(handler)) as bot:
        report = run_mc_agent(
            "test task",
            bot,
            chat_fn=chat_fn,
            max_calls=5,
            survival_guard=False,
            episode_gate=lambda frame: {"action": "continue"},
        )
    assert report["status"] == "aborted"
    assert report["gate_reason"] == "death_respawn"
    assert state["calls"] == 1


def test_bug244_force_final_passes_max_tokens_256() -> None:
    seen_max_tokens: list[int | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/api/v1")
        if path == "/status":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "pos": [0.5, 64.0, 0.5],
                        "dimension": "overworld",
                        "health": 20.0,
                        "food": 20,
                        "ready": True,
                        "alive": True,
                        "on_ground": True,
                    },
                },
            )
        if path == "/inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": []}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    def chat_fn(messages, tools=None, max_tokens=None, **kwargs):
        seen_max_tokens.append(max_tokens)
        if tools:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": f"c{len(seen_max_tokens)}", "type": "function", "function": {"name": "mc_inventory", "arguments": "{}"}}
                ],
            }
        return {"role": "assistant", "content": "ok"}

    with BotSession("tok", bot_username="MaxTokBot", transport=httpx.MockTransport(handler)) as bot:
        report = run_mc_agent("test", bot, chat_fn=chat_fn, max_calls=4, survival_guard=False)
    assert report["status"] == "limit_reached"
    assert seen_max_tokens[-1] == 256
    assert all(v is None for v in seen_max_tokens[:-1])


def test_bug244_craft_gear_shortage_hint_matches_missing_material() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/api/v1")
        if path == "/inventory":
            return httpx.Response(
                200,
                json={"ok": True, "result": {"items": [{"name": "stick", "count": 4}, {"name": "cobblestone", "count": 64}]}},
            )
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("tok", bot_username="CraftHintBot", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        res = json.loads(tools.mc_skill_craft_gear("iron_pickaxe"))
    assert not res["ok"] and res["error"] == "missing_ingredients"
    assert "mc_skill_smelt('raw_iron')" in res["message"]
    assert "mc_skill_harvest_logs" not in res["message"]


def test_bug243_ineffective_cover_or_flee_sets_8s_cooldown_but_keeps_creeper(monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    class Bot:
        def call(self, action, body=None, **kwargs):
            return {}

    guard = GenerationGuard(Bot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard.combat_env, "has_los", lambda *a, **kw: {"clear": True})

    guard._note_subcortical_outcome({
        "mode": "cover_or_flee",
        "actions": [{"action": "flee", "ok": False, "moved": 0.0}],
        "status_after": {"pos": [10.5, 64.0, 10.5]},
    })
    zombie_st = {
        "pos": [11.0, 64.0, 10.5],
        "health": 20.0,
        "nearest_hostile": {"id": 1, "name": "zombie", "dist": 2.0, "pos": [12.5, 64.0, 10.5]},
    }
    assert guard._detect_pre_hurt_trigger(zombie_st) is None

    creeper_st = {
        "pos": [11.0, 64.0, 10.5],
        "health": 20.0,
        "nearest_hostile": {"id": 2, "name": "creeper", "dist": 3.0, "pos": [13.5, 64.0, 10.5]},
    }
    trig = guard._detect_pre_hurt_trigger(creeper_st)
    assert trig is not None and trig["source"] == "pre_hurt_creeper"

    clock[0] += 8.5
    trig_after = guard._detect_pre_hurt_trigger(zombie_st)
    assert trig_after is not None and trig_after["source"] == "pre_hurt_melee"


def test_bug245_naked_early_death_skips_recover_death_drop_and_night_shelter() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/api/v1")
        if path == "/status":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "pos": [10.5, 68.0, 10.5],
                        "dimension": "minecraft:overworld",
                        "time_of_day": 14000,
                        "is_day": False,
                        "in_water": False,
                        "alive": True,
                    },
                },
            )
        if path == "/inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": []}})
        if path == "/advancements":
            return httpx.Response(200, json={"ok": True, "result": {"advancements": []}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    wm = WorldMemory()
    wm.last_death = {"dim": "overworld", "pos": [15, 68, 12], "t": 100.0}
    with BotSession("tok", bot_username="NakedBot", transport=httpx.MockTransport(handler)) as bot:
        target, _ = select_next_target(bot, world_memory=wm, now=120.0)
    assert target.key == "bootstrap_stone_age"


def test_bug246_open_hillside_message_bans_digging_air() -> None:
    mixin = _WorkbenchMixin()
    err = mixin._no_safe_utility_position(narrow=False)
    assert err["error"] == "no_safe_utility_position"
    assert err["narrow_corridor"] is False
    assert "严禁对着空气调 mc_dig" in err["message"]

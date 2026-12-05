"""Unit tests for Stage 1 closure stash chest, deep-Y reversal guard, and empty-air shaft rejoin recovery."""

from __future__ import annotations

import httpx

from mc_agent.bot import BotSession
from mc_agent.harness import curriculum as cur
from mc_agent.harness.world_memory import WorldMemory
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import BranchSpec, ShaftEdge


class _Stage1Bot:
    def __init__(self, *, pos=None, is_day=True, items=None):
        self.st = {
            "pos": pos or [0.5, 64.0, 0.5],
            "dimension": "overworld",
            "ready": True,
            "alive": True,
            "on_ground": True,
            "is_day": is_day,
            "time_of_day": 2000 if is_day else 15000,
        }
        self.items = items or []

    def status(self):
        return dict(self.st)

    def inventory(self):
        return {"items": list(self.items)}

    def call(self, endpoint, body=None, **kwargs):
        if endpoint == "find_blocks":
            return {"blocks": [{"name": "grass_block", "pos": [0, int(self.st["pos"][1]) - 1, 0]}]}
        if endpoint == "get_block":
            return {"name": "stone" if body["pos"][1] < self.st["pos"][1] else "air"}
        if endpoint == "get_entities":
            return {"entities": []}
        return {"ok": True}


def test_stage1_stash_chest_dispatched_before_day2_village_search_and_skipped_after_stash(monkeypatch, tmp_path) -> None:
    from mc_agent.harness.stage1_stash import has_stashed_diamond_pickaxe

    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    bot = _Stage1Bot(
        pos=[0.5, 64.0, 0.5],
        is_day=True,
        items=[
            {"name": "iron_pickaxe", "count": 1},
            {"name": "diamond_boots", "count": 1},
            {"name": "diamond", "count": 2},
            {"name": "iron_ingot", "count": 5},
        ],
    )
    t0, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t0.key == "stage1_diamond_pickaxe"

    bot.items = [
        {"name": "iron_pickaxe", "count": 1},
        {"name": "diamond_pickaxe", "count": 1},
        {"name": "diamond_boots", "count": 1},
        {"name": "iron_ingot", "count": 5},
    ]
    t1, _ = cur.select_next_target(bot, now=110.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t1.key == "stage1_stash_chest"
    assert "diamond_boots x" not in t1.task

    wm.update_container([2, 64, 0], {"diamond_pickaxe": 1, "iron_ingot": 5}, block_name="barrel", dim="overworld")
    assert has_stashed_diamond_pickaxe(wm) is True
    bot.items = [{"name": "stone_sword", "count": 1}, {"name": "stone_pickaxe", "count": 1}, {"name": "shield", "count": 1}, {"name": "diamond_boots", "count": 1}]
    t2, _ = cur.select_next_target(bot, now=120.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t2.key == "day2_village_search"


def test_day1_night_iron_prep_does_not_preempt_deep_diamond_layer(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools"],
        "frontier": [{"id": "minecraft:story/shiny_gear"}],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    bot = _Stage1Bot(
        pos=[10.5, -53.0, 10.5],
        is_day=False,
        items=[{"name": "iron_pickaxe", "count": 1}, {"name": "stone_pickaxe", "count": 1}],
    )
    t, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True)
    assert t.key != "day1_night_iron_prep"


def test_empty_air_backtrack_blocked_at_target_y_reanchors_instead_of_shaft_rejoin_blocked() -> None:
    pos = [0.5, 17.0, 0.5]

    def handler(request):
        route = request.url.path.rsplit("/", 1)[-1]
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {
                "pos": pos, "alive": True, "ready": True, "on_ground": True, "health": 20.0, "dimension": "overworld",
            }})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {
                "items": [{"name": "stone_pickaxe", "count": 1, "slot": 9, "durability": [120, 131]}],
                "held": {"name": "stone_pickaxe", "count": 1, "slot": 9},
            }})
        if route == "get_block":
            import json
            bx, by, bz = json.loads(request.content)["pos"]
            return httpx.Response(200, json={"ok": True, "result": {"name": "air" if by >= 17 else "stone"}})
        if route == "find_blocks":
            return httpx.Response(200, json={"ok": True, "result": {"blocks": []}})
        if route == "move_to":
            return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found", "message": "blocked"}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("tok", bot_username="AirBacktrack", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        collar = engine._create_node(kind="collar", anchor=(0, 64, 0), parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        engine.collar_ceiling_y = 64
        node = engine._create_node(
            kind="switchback", anchor=(0, 17, 4), parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "south", [(0, 64, 0), (0, 17, 4)]),
            branches=[BranchSpec("stair_down", "east", 5)],
        )
        engine.active_node_id = node.node_id
        res = engine.run(target="iron", target_y=16, goal_count=1, max_duration_s=5)

    assert res.get("stop_reason") != "shaft_rejoin_blocked"


def test_curriculum_episode_nudges_text_only_reply_without_tool_calls() -> None:
    from mc_agent.harness.agent import run_mc_agent

    calls = 0
    events: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/api/v1")
        if path == "/status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": [0.5, 64.0, 0.5], "dimension": "overworld", "health": 20.0, "food": 20, "alive": True, "ready": True, "on_ground": True}})
        if path == "/inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": []}})
        if path == "/events":
            return httpx.Response(200, json={"ok": True, "result": {"last_seq": 0, "events": []}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    def chat_fn(messages, tools=None, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"role": "assistant", "content": "准备向东移动探索地表。"}
        if calls == 2:
            return {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "mc_inventory", "arguments": "{}"}}]}
        return {"role": "assistant", "content": "探索结束"}

    with BotSession("tok", bot_username="NudgeBot", transport=httpx.MockTransport(handler)) as bot:
        rep = run_mc_agent(
            "向东探索村庄",
            bot,
            chat_fn=chat_fn,
            max_calls=5,
            survival_guard=False,
            include_initial_snapshot=False,
            episode_gate=lambda frame: {"action": "complete", "reason": "done"} if frame.get("episode_step", 0) >= 1 else {"action": "continue"},
            on_event=events.append,
        )
    assert calls >= 2
    assert any(e["type"] == "harness.no_tool_nudge" and e["attempt"] == 1 for e in events)
    assert rep["status"] == "goal_satisfied" and rep.get("gate_reason") == "done"


def test_stage1_stash_chest_waits_for_shiny_gear_before_preempting_iron_stage(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools"],
        "frontier": [{"id": "minecraft:story/shiny_gear"}],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    bot = _Stage1Bot(
        pos=[0.5, 64.0, 0.5],
        is_day=True,
        items=[
            {"name": "iron_pickaxe", "count": 1},
            {"name": "iron_chestplate", "count": 1},
            {"name": "shield", "count": 1},
            {"name": "raw_iron", "count": 8},
        ],
    )
    t, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t.key != "stage1_stash_chest"


def test_sleep_in_bed_eligible_at_night_when_village_poi_known_without_bed_positions(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [{"id": "minecraft:adventure/sleep_in_bed"}],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    wm.record_poi("bell", [10, 64, 10], dim="overworld")
    bot = _Stage1Bot(
        pos=[12.5, 64.0, 12.5],
        is_day=False,
        items=[{"name": "iron_pickaxe", "count": 1}, {"name": "iron_sword", "count": 1}, {"name": "shield", "count": 1}],
    )
    t, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t.key == "minecraft:adventure/sleep_in_bed"


def test_bind_bed_spawn_reports_slept_false_during_day_and_true_when_occupied() -> None:
    state = {"is_day": True, "occupied": False}

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {
                "pos": [10.5, 64.0, 10.5], "dimension": "overworld", "alive": True, "ready": True, "is_day": state["is_day"],
            }})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [{"name": "stick", "count": 1}]}})
        if route == "interact":
            return httpx.Response(200, json={"ok": True, "result": {
                "block": "yellow_bed", "after": {"name": "yellow_bed", "properties": {"occupied": state["occupied"]}},
            }})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("tok", bot_username="BedBot", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        day_res = skills.bind_bed_spawn(10, 64, 10)
        assert day_res["ok"] is True and day_res["is_day"] is True and day_res["slept"] is False
        assert "note" in day_res
        state["is_day"] = False
        state["occupied"] = True
        night_res = skills.bind_bed_spawn(10, 64, 10)
        assert night_res["ok"] is True and night_res["is_day"] is False and night_res["slept"] is True
        assert "note" not in night_res


def test_white_bed_mixed_planks_no_result_crafts_oak_planks_and_retries() -> None:
    import json

    counts = {"white_wool": 3, "jungle_planks": 4, "oak_planks": 2, "oak_log": 4}
    crafted = []

    def handler(request):
        path = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if path == "inventory":
            result = {"items": [{"name": k, "count": v} for k, v in counts.items() if v > 0], "empty_slots": 25}
            return httpx.Response(200, json={"ok": True, "result": result})
        assert path == "craft"
        crafted.append((body["item"], body["count"]))
        if body["item"] == "oak_planks":
            counts["oak_log"] -= 1
            counts["oak_planks"] += 4
            return httpx.Response(200, json={"ok": True, "result": {"crafted": "oak_planks", "gained": 4}})
        if body["item"] == "white_bed" and counts["oak_planks"] < 3:
            return httpx.Response(200, json={"ok": False, "error": {"code": "missing_ingredients", "message": "could not craft white_bed: server placed no result"}})
        counts["white_wool"] -= 3
        counts["oak_planks"] -= 3
        counts["white_bed"] = 1
        return httpx.Response(200, json={"ok": True, "result": {"crafted": "white_bed", "gained": 1}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        skills.ensure_crafting_table = lambda **kwargs: {"ok": True, "reused": True}
        result = skills.craft_gear("white_bed")
    assert result["ok"] is True
    assert result["crafted"] == "white_bed"
    assert crafted == [("white_bed", 1), ("oak_planks", 4), ("white_bed", 1)]


def test_merchant_trade_auto_selects_available_option_or_reports_no_affordable_trade() -> None:
    import json

    state = {"avail": [False, True]}
    acted = []

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "view":
            return httpx.Response(200, json={"ok": True, "result": {
                "window": "merchant",
                "options": [
                    {"index": 0, "give": [{"name": "emerald", "count": 5}], "get": {"name": "bread", "count": 4}, "available": state["avail"][0]},
                    {"index": 1, "give": [{"name": "stick", "count": 32}], "get": {"name": "emerald", "count": 1}, "available": state["avail"][1]},
                ],
            }})
        if route == "act":
            acted.append(body["ops"])
            return httpx.Response(200, json={"ok": True, "result": {"done": body["ops"], "window": {"window": "merchant"}}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        res_ok = skills.merchant_trade(entity_id=101)
        assert res_ok["ok"] is True and res_ok["option"] == 1
        state["avail"] = [False, False]
        res_none = skills.merchant_trade(entity_id=101)
        assert res_none["ok"] is False and res_none["error"] == "no_affordable_trade"
        assert len(res_none["options"]) == 2
    assert len(acted) == 1


def test_scout_surface_overworld_liquid_ahead_falls_back_to_short_dry_hop() -> None:
    import json
    import math

    pos = [0.5, 64.0, 0.5]

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {
                "pos": list(pos), "dimension": "overworld", "alive": True, "ready": True, "on_ground": True,
                "health": 20.0, "in_water": False, "submerged": False, "biome": "plains",
            }})
        if route == "get_block":
            bx, _, bz = body["pos"]
            dist = math.hypot(bx + 0.5 - pos[0], bz + 0.5 - pos[2])
            return httpx.Response(200, json={"ok": True, "result": {"name": "water" if dist >= 14.8 else "grass_block"}})
        if route == "move_to":
            pos[0], pos[2] = float(body["x"]), float(body["z"])
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "dist": 0.0}})
        if route == "find_blocks":
            return httpx.Response(200, json={"ok": True, "result": {"blocks": []}})
        if route == "get_entities":
            return httpx.Response(200, json={"ok": True, "result": {"entities": []}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).scout_surface(direction="east", target_types=["bell"], max_duration_s=10.0, step_dist=30.0)
    assert res["distance_traveled"] > 0.0
    assert res["segments_completed"] >= 1


def test_equip_slot_aliases_normalize_mainhand_and_offhand() -> None:
    import json
    from mc_agent.harness.mc_tools import McToolset

    seen_slots: list[str] = []
    inv_items = [{"name": "iron_ingot", "count": 2, "slot": 0}, {"name": "stick", "count": 1, "slot": 1}]
    held_item: dict | None = None

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal held_item
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "equip":
            seen_slots.append(body["slot"])
            held_item = {"name": body["item"], "count": 1, "slot": 2}
            return httpx.Response(200, json={"ok": True, "result": {"slot": body["slot"], "item": body["item"]}})
        if route == "craft":
            inv_items.clear()
            inv_items.append({"name": "iron_sword", "count": 1, "slot": 2})
            return httpx.Response(200, json={"ok": True, "result": {"crafted": "iron_sword", "gained": 1}})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {
                "items": list(inv_items), **({"held": held_item} if held_item else {}), "empty_slots": 20,
            }})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        tools.skills.ensure_crafting_table = lambda **kwargs: {"ok": True, "reused": True}
        res_eq = json.loads(tools.mc_equip("iron_sword", slot="mainhand"))
        assert res_eq["ok"] is True
        held_item = None
        res_craft = tools.skills.craft_gear("iron_sword", equip_slot="mainhand")
        assert res_craft["ok"] is True
    assert seen_slots == ["hand", "hand"]


def test_merchant_approach_uses_extended_timeout_beyond_12m_and_recovers_on_timeout() -> None:
    import json

    pos = [0.0, 64.0, 0.0]
    seen_timeouts: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "alive": True, "on_ground": True}})
        if route == "get_entities":
            return httpx.Response(200, json={"ok": True, "result": {
                "entities": [{"id": 77, "name": "villager", "pos": [20.0, 64.0, 0.0]}],
            }})
        if route == "move_to":
            seen_timeouts.append(body["timeout"])
            pos[0] = 18.0
            return httpx.Response(200, json={"ok": False, "error": {"code": "timeout", "message": "partial timeout"}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        MacroSkills(bot)._prepare_merchant_window(77, approach_limit=32.0)
    assert seen_timeouts == [9500]


def test_merchant_approach_accepts_post_move_dist_3_0_without_breaking_3_5_rejection() -> None:
    import json
    import pytest
    from mc_agent.errors import ApiError

    pos = [0.0, 64.0, 0.0]

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "alive": True, "on_ground": True}})
        if route == "get_entities":
            return httpx.Response(200, json={"ok": True, "result": {
                "entities": [{"id": 88, "name": "villager", "pos": [10.0, 64.0, 0.0]}],
            }})
        if route == "move_to":
            pos[0] = 7.1 if pos[0] == 0.0 else 6.5
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos)}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        skills._prepare_merchant_window(88, approach_limit=32.0)
        pos[0] = 0.01
        with pytest.raises(ApiError) as exc_info:
            skills._prepare_merchant_window(88, approach_limit=32.0)
        assert exc_info.value.code == "out_of_reach"


def test_merchant_no_affordable_trade_suggests_crafting_wheat_from_hay_block() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        if route == "view":
            return httpx.Response(200, json={"ok": True, "result": {
                "window": "merchant",
                "options": [{"index": 0, "give": [{"name": "wheat", "count": 20}], "get": {"name": "emerald", "count": 1}, "available": False}],
            }})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [{"name": "hay_block", "count": 4}]}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).merchant_trade(entity_id=99)
    assert res["ok"] is False and res["error"] == "no_affordable_trade"
    assert "hay_block" in res["message"] and "mc_skill_craft_gear('wheat'" in res["message"]


def test_day1_night_iron_prep_skips_underground_iron_band_to_allow_diamond_push(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools"],
        "frontier": [{"id": "minecraft:story/shiny_gear"}],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    bot = _Stage1Bot(pos=[10.5, 16.0, 10.5], is_day=False, items=[{"name": "iron_pickaxe", "count": 1}])
    t, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True)
    assert t.key != "day1_night_iron_prep"


def test_arena_snapshot_detects_carved_shaft_on_underground_staircase() -> None:
    import json
    from mc_agent.skills.combat_env import CombatEnv

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        if route == "get_block":
            bx, by, bz = json.loads(req.content)["pos"]
            if by <= 19:
                return httpx.Response(200, json={"ok": True, "result": {"name": "stone"}})
            if (bx, bz) == (0, 0) and by in (20, 21, 22):
                return httpx.Response(200, json={"ok": True, "result": {"name": "air"}})
            return httpx.Response(200, json={"ok": True, "result": {"name": "stone"}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        snap = CombatEnv(bot).arena_snapshot([0.5, 20.0, 0.5])
    assert snap["enclosure"] == "carved_shaft"


def test_move_exact_falls_through_verify_runout_block_to_second_move_to() -> None:
    import json

    pos = [0.5, 16.0, 0.5]
    move_calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos), "on_ground": True, "alive": True, "ready": True, "health": 20.0}})
        if route == "move_to":
            move_calls.append(json.loads(req.content))
            if len(move_calls) >= 2:
                pos[0] = 1.5
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(pos)}})
        if route == "get_block":
            return httpx.Response(200, json={"ok": True, "result": {"name": "stone"}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        eng = MacroSkills(bot).mining_dfs
        eng._control_runout_is_safe = lambda *a, **kw: False
        assert eng._move_exact((1, 16, 0), verify_runout=True, min_hp=20.0) is True
    assert len(move_calls) == 2


def test_corridor_torch_placed_at_step_4(tmp_path) -> None:
    import json
    import time
    from mc_agent.skills.mining._budget import _BudgetSession

    placed = []

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": [4.5, 16.0, 0.5], "dimension": "overworld", "alive": True, "ready": True, "on_ground": True, "health": 20.0, "busy": False}})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [{"name": "torch", "count": 4}], "empty_slots": 20}})
        if route == "get_block":
            bx, by, bz = body["pos"]
            if (bx, by, bz) == (3, 17, 0):
                return httpx.Response(200, json={"ok": True, "result": {"name": "wall_torch" if placed else "air"}})
            return httpx.Response(200, json={"ok": True, "result": {"name": "stone"}})
        if route == "place":
            placed.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"placed": True}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        eng = MacroSkills(bot).mining_dfs
        eng._ledger_dimension = "overworld"
        eng._budget_session = _BudgetSession(bot, deadline=time.monotonic() + 30.0)
        assert eng._maybe_place_corridor_torch((3, 16, 0), steps_done=2) is True
        assert len(eng._budget_session.torch_confirmations) == 1
    assert len(placed) == 1


def test_stage2_scout_suppression_ring_resources_and_daytime_relocation(monkeypatch, tmp_path) -> None:
    from mc_agent.harness.stage2_scout import is_suppressed_side_frontier, next_ring_scout_plan

    assert is_suppressed_side_frontier("minecraft:adventure/avoid_vibration", cur_dim="overworld", completed=set()) is True
    assert is_suppressed_side_frontier("minecraft:husbandry/tadpole_in_a_bucket", cur_dim="overworld", completed=set()) is True
    assert is_suppressed_side_frontier("minecraft:husbandry/place_dried_ghast_in_water", cur_dim="overworld", completed=set()) is True
    assert is_suppressed_side_frontier("minecraft:adventure/sleep_in_bed", cur_dim="overworld", completed=set()) is False

    wm = WorldMemory(path=tmp_path / "wm.json")
    wm.set_home([0, 64, 0], dim="overworld")
    plan0 = next_ring_scout_plan(wm, [5.0, 64.0, 0.0])
    plan1 = next_ring_scout_plan(wm, [5.0, 64.0, 0.0])
    assert plan1["primary_dir"] != plan0["primary_dir"]
    plan = next_ring_scout_plan(wm, [300.0, 64.0, 0.0])
    assert plan["cmd_dir"] == plan["arc_dir"]

    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [{"id": "minecraft:adventure/avoid_vibration"}, {"id": "minecraft:adventure/trade"}],
    })
    wm.record_poi("bell", [300, 64, 10], dim="overworld")
    bot = _Stage1Bot(pos=[300.5, 64.0, 12.5], is_day=True, items=[{"name": "iron_pickaxe", "count": 1}, {"name": "shield", "count": 1}])
    t_res, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_res.key == "stage2_village_resources"

    wm.update_container([2, 64, 0], {"diamond_boots": 1, "iron_ingot": 5}, block_name="barrel", dim="overworld")
    wm.update_container([302, 64, 12], {"hay_block": 4}, block_name="barrel", dim="overworld")
    wm.record_bed_spawn([301, 64, 12], dim="overworld")
    t_rel, _ = cur.select_next_target(bot, now=120.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_rel.key == "stage2_relocate_stash"
    bot.st["is_day"] = False
    bot.st["time_of_day"] = 14000
    t_night, _ = cur.select_next_target(bot, now=130.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_night.key != "stage2_relocate_stash"


def test_corridor_torch_crafts_from_raw_log_and_ignores_hitbox_edge() -> None:
    import json
    import time
    from mc_agent.skills.mining._budget import _BudgetSession

    counts = {"oak_log": 1, "stick": 2, "coal": 4, "stone_pickaxe": 1}
    placed = []

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": [3.8, 16.0, 0.5], "dimension": "overworld", "alive": True, "ready": True, "on_ground": True, "health": 20.0, "busy": False}})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [{"name": k, "count": v} for k, v in counts.items() if v > 0], "empty_slots": 20}})
        if route == "craft":
            item = body["item"]
            if item == "oak_planks":
                counts["oak_log"] -= 1
                counts["oak_planks"] = counts.get("oak_planks", 0) + 4
                return httpx.Response(200, json={"ok": True, "result": {"crafted": "oak_planks", "gained": 4}})
            if item == "stick":
                counts["oak_planks"] -= 2
                counts["stick"] = counts.get("stick", 0) + 4
                return httpx.Response(200, json={"ok": True, "result": {"crafted": "stick", "gained": 4}})
            if item == "torch":
                counts["coal"] -= 1
                counts["stick"] -= 1
                counts["torch"] = counts.get("torch", 0) + 4
                return httpx.Response(200, json={"ok": True, "result": {"crafted": "torch", "gained": 4}})
        if route == "get_block":
            bx, by, bz = body["pos"]
            if (bx, by, bz) == (3, 17, 0):
                return httpx.Response(200, json={"ok": True, "result": {"name": "wall_torch" if placed else "air"}})
            return httpx.Response(200, json={"ok": True, "result": {"name": "stone"}})
        if route == "place":
            placed.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"placed": True}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        eng = MacroSkills(bot).mining_dfs
        eng._ledger_dimension = "overworld"
        eng._budget_session = _BudgetSession(bot, deadline=time.monotonic() + 30.0)
        assert eng._maybe_place_corridor_torch((3, 16, 0), steps_done=2) is True
        assert len(eng._budget_session.torch_confirmations) == 1
    assert len(placed) == 1


def test_stage2_night_dig3_shelter_gating(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    wm.update_container([0, 64, 0], {"diamond_pickaxe": 1}, block_name="barrel", dim="overworld")
    bot = _Stage1Bot(pos=[310.5, 64.0, 12.5], is_day=False, items=[{"name": "stone_sword", "count": 1}, {"name": "stone_pickaxe", "count": 1}, {"name": "shield", "count": 1}])
    t_night, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_night.key == "stage2_night_dig3_shelter"
    bot.st["pos"] = [310.5, 20.0, 12.5]
    t_ug, _ = cur.select_next_target(bot, now=110.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_ug.key != "stage2_night_dig3_shelter"
    bot.st["pos"] = [310.5, 64.0, 12.5]
    bot.st["is_day"] = True
    bot.st["time_of_day"] = 2000
    t_day, _ = cur.select_next_target(bot, now=120.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_day.key == "day2_village_search"


def test_interactive_curriculum_inbox_stays_open_across_episodes() -> None:
    import json
    from mc_agent.harness.agent import run_mc_agent
    from mc_agent.harness.runtime_input import InputInbox, build_interactive_override_target

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": [0.5, 64.0, 0.5], "dimension": "overworld", "alive": True, "ready": True, "on_ground": True, "health": 20.0}})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [], "empty_slots": 36}})
        if route == "events":
            return httpx.Response(200, json={"ok": True, "result": {"events": []}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    inbox = InputInbox()
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        report = run_mc_agent(
            "检查背包并等待指令",
            bot,
            chat_fn=lambda *a, **kw: {"content": "已确认完毕", "tool_calls": []},
            max_calls=2,
            inbox=inbox,
            keep_inbox_open=True,
            include_initial_snapshot=False,
        )
    assert report["status"] == "answered"
    assert inbox._closed is False
    inbox.submit("先去砍 4 根木头")
    assert inbox.has_pending() is True
    queued = [it["text"] for it in inbox.drain_events() if it.get("kind") == "user"]
    override = build_interactive_override_target(queued)
    assert override.key == "user_interactive_override"
    assert "先去砍 4 根木头" in override.task


def test_harvest_logs_unsafe_landing_emits_escape_approach_hint() -> None:
    import json

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": [0.5, 62.0, 0.5], "dimension": "overworld", "alive": True, "ready": True, "on_ground": True, "health": 20.0}})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [], "empty_slots": 36}})
        if route == "find_blocks":
            return httpx.Response(200, json={"ok": True, "result": {"blocks": [{"pos": [10, 72, 0], "name": "oak_log", "dist": 13.8}]}})
        if route == "get_block":
            pos = body["pos"]
            if pos == [10, 71, 0]:
                return httpx.Response(200, json={"ok": True, "result": {"name": "dirt"}})
            return httpx.Response(200, json={"ok": True, "result": {"name": "water"}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).harvest_logs(target_logs=4, radius=32)

    assert res["ok"] is False
    assert res["stop_reason"] == "unreachable_targets"
    assert "approach_hint" in res
    assert "mc_skill_staircase" in res["approach_hint"] or "mc_move_to" in res["approach_hint"]


def test_stage1_empty_chest_and_diamond_pickaxe_graduation_gate(monkeypatch, tmp_path) -> None:
    from mc_agent.harness.stage1_stash import has_overworld_stash, has_stashed_diamond_pickaxe

    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    bot = _Stage1Bot(
        pos=[0.5, 64.0, 0.5],
        is_day=True,
        items=[{"name": "iron_pickaxe", "count": 1}, {"name": "diamond_boots", "count": 1}, {"name": "diamond", "count": 2}],
    )
    t_mine, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_mine.key == "stage1_diamond_pickaxe"
    bot.items = [{"name": "stone_pickaxe", "count": 1}, {"name": "stone_sword", "count": 1}, {"name": "diamond_boots", "count": 1}, {"name": "diamond", "count": 2}, {"name": "raw_iron", "count": 3}]
    t_smelt_pick, _ = cur.select_next_target(bot, now=102.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_smelt_pick.key == "stage1_diamond_pickaxe" and "mc_skill_smelt" in t_smelt_pick.task
    bot.items = [{"name": "stone_pickaxe", "count": 1}, {"name": "stone_sword", "count": 1}, {"name": "diamond_boots", "count": 1}, {"name": "diamond", "count": 2}]
    t_need_iron, _ = cur.select_next_target(bot, now=104.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_need_iron.key == "stage1_diamond_pickaxe" and "target='iron'" in t_need_iron.task and "target='diamond', target_y=-54" not in t_need_iron.task

    # Simulate empty-container bug: chest recorded without diamond_pickaxe must NOT graduate Stage 1.
    wm.update_container([1, 64, 0], {}, block_name="chest", dim="overworld")
    assert has_overworld_stash(wm) is True
    assert has_stashed_diamond_pickaxe(wm) is False
    bot.items = [
        {"name": "iron_pickaxe", "count": 1},
        {"name": "diamond_pickaxe", "count": 1},
        {"name": "diamond_boots", "count": 1},
    ]
    t_stash, _ = cur.select_next_target(bot, now=110.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_stash.key == "stage1_stash_chest"
    assert "diamond_boots x" not in t_stash.task
    assert "stone_pickaxe" in t_stash.task

    # Once barrel genuinely holds diamond_pickaxe, daytime transitions to day2_village_search and night to shelter.
    wm.update_container([0, 64, 0], {"diamond_pickaxe": 1}, block_name="barrel", dim="overworld")
    assert has_stashed_diamond_pickaxe(wm) is True
    bot.items = [{"name": "stone_sword", "count": 1}, {"name": "stone_pickaxe", "count": 1}, {"name": "shield", "count": 1}, {"name": "diamond_boots", "count": 1}]
    t_day, _ = cur.select_next_target(bot, now=120.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_day.key == "day2_village_search"
    bot.st["is_day"] = False
    bot.st["time_of_day"] = 14000
    t_night, _ = cur.select_next_target(bot, now=130.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_night.key == "stage2_night_dig3_shelter"


def test_stage1_layer_stash_banks_iron_layer_and_reuses_base_barrel(monkeypatch, tmp_path) -> None:
    from mc_agent.harness.stage1_stash import check_stage1_stash_episode_complete

    adv_state = {"completed": ["minecraft:story/iron_tools"], "frontier": [{"id": "minecraft:story/shiny_gear"}]}
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {"completed_ids": adv_state["completed"], "frontier": adv_state["frontier"]})
    wm = WorldMemory(path=tmp_path / "wm.json")
    bot = _Stage1Bot(
        pos=[0.5, 16.0, 0.5],
        is_day=True,
        items=[{"name": "iron_pickaxe", "count": 2}, {"name": "iron_ingot", "count": 5}, {"name": "raw_iron", "count": 9}, {"name": "coal", "count": 24}],
    )
    t_iron, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_iron.key == "stage1_layer_stash"
    assert "iron_pickaxe" in t_iron.task and "1x iron_pickaxe" in t_iron.task

    bot.st["pos"] = [0.5, -54.0, 0.5]
    bot.items = [{"name": "iron_pickaxe", "count": 1}, {"name": "diamond", "count": 2}]
    t_deep, _ = cur.select_next_target(bot, now=110.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_deep.key != "stage1_layer_stash"

    bot.st["pos"] = [0.5, 16.0, 0.5]
    bot.items = [{"name": "iron_pickaxe", "count": 1}, {"name": "diamond", "count": 4}]
    t_boots, _ = cur.select_next_target(bot, now=120.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_boots.key != "stage1_layer_stash"

    wm.update_container([4, 64, 2], {"iron_pickaxe": 1, "iron_ingot": 5, "raw_iron": 4}, block_name="barrel", dim="overworld")
    bot.items = [{"name": "iron_pickaxe", "count": 1}, {"name": "stone_pickaxe", "count": 1}, {"name": "shield", "count": 1}, {"name": "coal", "count": 16}]
    bag = {"iron_pickaxe": 1, "stone_pickaxe": 1, "shield": 1, "coal": 16}
    assert check_stage1_stash_episode_complete("stage1_layer_stash", wm, bag, set(adv_state["completed"])) == "stage1_layer_stash_deposited"
    t_next, _ = cur.select_next_target(bot, now=130.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_next.key == "minecraft:story/shiny_gear"

    adv_state["completed"] = ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"]
    adv_state["frontier"] = []
    bot.st["pos"] = [0.5, 64.0, 0.5]
    bot.items = [{"name": "diamond_pickaxe", "count": 1}, {"name": "diamond_boots", "count": 1}, {"name": "stone_pickaxe", "count": 1}, {"name": "stone_sword", "count": 1}, {"name": "shield", "count": 1}]
    t_grad, _ = cur.select_next_target(bot, now=140.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_grad.key == "stage1_stash_chest"
    assert "[4, 64, 2]" in t_grad.task
    assert "iron_ingot x5" not in t_grad.task

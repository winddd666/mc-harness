"""Unit tests for Stage 2 village barrel settlement, 16m water escape, and stance interrupts."""

from __future__ import annotations

import json

import httpx

from mc_agent.bot import BotSession
from mc_agent.harness.stage2_scout import should_dispatch_stage2_village_resources
from mc_agent.harness.world_memory import WorldMemory
from mc_agent.skills.library import MacroSkills


def test_stage2_village_resources_requires_settled_barrel_not_natural_chest(tmp_path) -> None:
    wm = WorldMemory(path=tmp_path / "wm.json")
    wm.observe_entities([{"type": "passive", "name": "villager", "pos": [300.5, 64.0, 0.5]}], dim="overworld")
    wm.update_container([302, 64, 2], {"bread": 3}, block_name="chest", dim="overworld")
    assert should_dispatch_stage2_village_resources(
        cur_dim="overworld", leash_active=False, enable_island_recon=True,
        world_memory=wm, has_village_known=True, is_dusk_or_night=False,
        counts={"bread": 16}, is_cooled=lambda _: False,
    ) is True
    wm.update_container([304, 64, 2], {"bread": 2}, block_name="barrel", dim="overworld")
    assert should_dispatch_stage2_village_resources(
        cur_dim="overworld", leash_active=False, enable_island_recon=True,
        world_memory=wm, has_village_known=True, is_dusk_or_night=False,
        counts={"bread": 16}, is_cooled=lambda _: False,
    ) is True
    wm.record_bed_spawn([303, 64, 2], dim="overworld")
    assert should_dispatch_stage2_village_resources(
        cur_dim="overworld", leash_active=False, enable_island_recon=True,
        world_memory=wm, has_village_known=True, is_dusk_or_night=False,
        counts={"bread": 16}, is_cooled=lambda _: False,
    ) is False


def test_scout_surface_recovers_from_water_using_16m_fallback() -> None:
    state = {"pos": [0.5, 62.0, 0.5], "wet": True}

    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {
                "pos": list(state["pos"]), "dimension": "overworld", "alive": True,
                "ready": True, "on_ground": not state["wet"], "in_water": state["wet"],
                "submerged": False, "health": 20.0,
            }})
        if route == "find_blocks":
            r = body.get("radius")
            if r == 10:
                return httpx.Response(200, json={"ok": True, "result": {"blocks": []}})
            if r == 16:
                return httpx.Response(200, json={"ok": True, "result": {"blocks": [{"name": "grass_block", "pos": [12, 63, 0]}]}})
            return httpx.Response(200, json={"ok": True, "result": {"blocks": []}})
        if route == "get_entities":
            return httpx.Response(200, json={"ok": True, "result": {"entities": []}})
        if route == "get_block":
            _, y, _ = body["pos"]
            return httpx.Response(200, json={"ok": True, "result": {"name": "grass_block" if y <= 63 else "air"}})
        if route == "move_to":
            state["wet"] = False
            state["pos"] = [float(body["x"]), float(body.get("y") or 64.0), float(body["z"])]
            return httpx.Response(200, json={"ok": True, "result": {"pos": list(state["pos"])}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).scout_surface(direction="east")

    assert res.get("shore_recoveries") == 1
    assert res["segments_completed"] >= 1
    assert res["distance_traveled"] > 0


def test_mine_dfs_stance_interrupt_message_mentions_water_escape() -> None:
    with BotSession("offline", transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True, "result": {}}))) as bot:
        msg = MacroSkills(bot).mining_dfs._stance_interrupt_message({"in_water": True})
    assert "水中" in msg and "mc_skill_mine_dfs" in msg


def test_craft_gear_barrel_auto_crafts_table_planks_and_slabs() -> None:
    counts = {"oak_log": 4}
    table_placed = False

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal table_placed
        route = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": [0.5, 64.0, 0.5], "dimension": "overworld", "alive": True, "ready": True, "on_ground": True, "health": 20.0}})
        if route == "inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [{"name": k, "count": v} for k, v in counts.items() if v > 0], "empty_slots": 30}})
        if route == "find_blocks":
            blocks = [{"name": "crafting_table", "pos": [1, 64, 0], "dist": 1.0}] if table_placed and "crafting_table" in (body.get("types") or []) else []
            return httpx.Response(200, json={"ok": True, "result": {"blocks": blocks}})
        if route == "get_block":
            pos = body["pos"]
            if pos[1] <= 63:
                return httpx.Response(200, json={"ok": True, "result": {"name": "grass_block"}})
            if table_placed and pos == [1, 64, 0]:
                return httpx.Response(200, json={"ok": True, "result": {"name": "crafting_table"}})
            return httpx.Response(200, json={"ok": True, "result": {"name": "air"}})
        if route == "place":
            if body.get("item") == "crafting_table":
                counts["crafting_table"] = counts.get("crafting_table", 0) - 1
                table_placed = True
            return httpx.Response(200, json={"ok": True, "result": {"placed": True}})
        if route == "craft":
            it = body["item"]
            if it == "oak_planks":
                logs = max(1, (int(body.get("count", 4)) + 3) // 4)
                counts["oak_log"] -= logs
                counts["oak_planks"] = counts.get("oak_planks", 0) + logs * 4
                return httpx.Response(200, json={"ok": True, "result": {"crafted": "oak_planks", "gained": logs * 4}})
            if it == "crafting_table":
                counts["oak_planks"] -= 4
                counts["crafting_table"] = counts.get("crafting_table", 0) + 1
                return httpx.Response(200, json={"ok": True, "result": {"crafted": "crafting_table", "gained": 1}})
            if it == "oak_slab":
                counts["oak_planks"] -= 3
                counts["oak_slab"] = counts.get("oak_slab", 0) + 6
                return httpx.Response(200, json={"ok": True, "result": {"crafted": "oak_slab", "gained": 6}})
            if it == "barrel":
                assert table_placed is True
                assert counts.get("oak_planks", 0) >= 6
                assert counts.get("oak_slab", 0) >= 2
                counts["oak_planks"] -= 6
                counts["oak_slab"] -= 2
                counts["barrel"] = counts.get("barrel", 0) + 1
                return httpx.Response(200, json={"ok": True, "result": {"crafted": "barrel", "gained": 1}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).craft_gear("barrel", 1)

    assert res["ok"] is True
    assert counts.get("barrel", 0) == 1


def test_island_recon_sweep_skipped_once_village_known(monkeypatch, tmp_path) -> None:
    from mc_agent.harness import curriculum as cur

    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    wm.observe_entities([{"type": "passive", "name": "villager", "pos": [300.5, 64.0, 0.5]}], dim="overworld")

    class _Bot:
        def status(self):
            return {
                "pos": [301.5, 64.0, 2.5], "dimension": "overworld",
                "ready": True, "alive": True, "on_ground": True,
                "is_day": True, "time_of_day": 2000,
            }

        def inventory(self):
            return {"items": [{"name": "stone_sword", "count": 1}, {"name": "stone_pickaxe", "count": 1}, {"name": "shield", "count": 1}]}

    target, _ = cur.select_next_target(
        _Bot(), now=100.0, world_memory=wm, enable_island_recon=True, recon_done=False,
    )
    assert target.key == "stage2_village_resources"


def test_scout_surface_ravine_y_below_60_emits_staircase_up_hint() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        if route == "status":
            return httpx.Response(200, json={"ok": True, "result": {"pos": [100.5, 42.0, 100.5], "dimension": "overworld", "alive": True, "ready": True, "on_ground": True, "in_water": False, "submerged": False, "health": 20.0}})
        if route == "find_blocks":
            return httpx.Response(200, json={"ok": True, "result": {"blocks": []}})
        if route == "get_entities":
            return httpx.Response(200, json={"ok": True, "result": {"entities": []}})
        if route == "get_block":
            return httpx.Response(200, json={"ok": True, "result": {"name": "stone"}})
        if route == "move_to":
            return httpx.Response(400, json={"ok": False, "error": {"code": "path_not_found", "message": "No path"}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).scout_surface(direction="east")

    assert res["ok"] is False
    assert "mc_skill_staircase" in res["error"]["message"] and "vertical='up'" in res["error"]["message"]


def test_merchant_trade_no_window_warns_to_switch_villager() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        route = req.url.path.rsplit("/", 1)[-1]
        if route == "view":
            return httpx.Response(400, json={"ok": False, "error": {"code": "no_window", "message": "villager did not open a GUI"}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        res = MacroSkills(bot).merchant_trade(entity_id=77)

    assert res["ok"] is False
    assert res["error"] == "no_window"
    assert "77" in res["message"]
    assert "另一名" in res["message"] and "composter" in res["message"]


def test_stage1_stash_underground_medium_budget_and_night_hold(monkeypatch, tmp_path) -> None:
    from mc_agent.harness import curriculum as cur

    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [{"id": "minecraft:story/lava_bucket"}],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")

    class _PickBot:
        def __init__(self, y: float, is_day: bool) -> None:
            self.st = {
                "pos": [0.5, y, 0.5], "dimension": "overworld", "ready": True, "alive": True,
                "on_ground": True, "is_day": is_day, "time_of_day": 2000 if is_day else 15000,
            }

        def status(self):
            return dict(self.st)

        def inventory(self):
            return {"items": [{"name": "diamond_pickaxe", "count": 1}, {"name": "diamond_boots", "count": 1}]}

        def call(self, endpoint, body=None, **kwargs):
            if endpoint == "find_blocks":
                return {"blocks": [{"name": "grass_block", "pos": [0, int(self.st["pos"][1]) - 1, 0]}]}
            if endpoint == "get_block":
                return {"name": "stone" if body["pos"][1] < self.st["pos"][1] else "air"}
            return {"entities": [], "ok": True}

    t_ug, _ = cur.select_next_target(_PickBot(-54.0, True), now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_ug.key == "stage1_stash_chest" and t_ug.budget_class == "deep"

    t_surf, _ = cur.select_next_target(_PickBot(64.0, True), now=110.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_surf.key == "stage1_stash_chest" and t_surf.budget_class == "short"

    t_night, _ = cur.select_next_target(_PickBot(-54.0, False), now=120.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_night.key == "stage1_night_hold_underground"
    t_night_cooled, _ = cur.select_next_target(_PickBot(-54.0, False), cooldowns={"stage1_night_hold_underground": 999.0}, now=120.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t_night_cooled.key == "stage1_night_hold_underground"


def test_stage2_ring_anchor_persists_without_home_base_and_steers_clockwise_ring(tmp_path) -> None:
    from mc_agent.harness.stage2_scout import attach_overworld_ring_steering, next_ring_scout_plan

    wm = WorldMemory(path=tmp_path / "wm.json")
    p0 = next_ring_scout_plan(wm, [0.0, 64.0, 0.0])
    assert p0["current_radius_m"] == 0.0
    p1 = next_ring_scout_plan(wm, [320.0, 64.0, 0.0])
    assert p1["current_radius_m"] == 320.0 and p1["cmd_dir"] == "south"

    r_far = {"ok": True, "stop_reason": "segment_limit", "final_pos": [500.0, 64.0, 0.0]}
    attach_overworld_ring_steering(r_far, wm, direction="east", blocked_dirs=[], found_target=False)
    assert r_far["ring_phase"] == "ring_sweep" and r_far["recommended_next_direction"] in {"southwest", "south"}

    r_s = {"ok": True, "stop_reason": "segment_limit", "final_pos": [0.0, 64.0, 220.0]}
    attach_overworld_ring_steering(r_s, wm, direction="south", blocked_dirs=[], found_target=False)
    assert r_s["recommended_next_direction"] in {"west", "northwest"}

    r_w = {"ok": True, "stop_reason": "segment_limit", "final_pos": [-320.0, 64.0, 0.0]}
    attach_overworld_ring_steering(r_w, wm, direction="west", blocked_dirs=[], found_target=False)
    assert r_w["recommended_next_direction"] in {"north", "northeast"}

    r_wat = {"ok": False, "stop_reason": "in_water", "final_pos": [100.0, 64.0, 0.0]}
    attach_overworld_ring_steering(r_wat, wm, direction="east", blocked_dirs=[], found_target=False)
    assert r_wat["recommended_next_direction"] != "east"
    assert r_wat["recommended_next_direction"] not in {"west", "northwest", "southwest"}

    import math
    from mc_agent.harness.stage2_scout import _SECTOR_VECTORS
    sim_pos = [320.0, 64.0, 0.0]
    radii, quads = [], set()
    cur_dir = "east"
    for _ in range(6):
        step_res = {"ok": True, "stop_reason": "segment_limit", "final_pos": list(sim_pos)}
        attach_overworld_ring_steering(step_res, wm, direction=cur_dir, blocked_dirs=[], found_target=False)
        cur_dir = step_res["recommended_next_direction"]
        vx, vz, _ = _SECTOR_VECTORS[cur_dir]
        sim_pos = [sim_pos[0] + vx * 160.0, 64.0, sim_pos[2] + vz * 160.0]
        radii.append(math.hypot(sim_pos[0], sim_pos[2]))
        quads.add(int(((math.degrees(math.atan2(sim_pos[2], sim_pos[0])) + 45.0) % 360.0) // 90.0))
    assert min(radii) >= 160.0 and max(radii) <= 420.0
    assert len(quads) >= 3


def test_stage2_ring_remembers_local_blocked_directions_across_calls(tmp_path) -> None:
    from mc_agent.harness.stage2_scout import attach_overworld_ring_steering, next_ring_scout_plan

    wm = WorldMemory(path=tmp_path / "wm.json")
    next_ring_scout_plan(wm, [0.0, 64.0, 0.0])

    r1 = {"ok": False, "stop_reason": "path_not_found", "distance_traveled": 0.2, "final_pos": [230.0, 64.0, 230.0]}
    attach_overworld_ring_steering(r1, wm, direction="southwest", blocked_dirs=[], found_target=False)
    d1 = r1["recommended_next_direction"]
    assert d1 != "southwest"

    r2 = {"ok": False, "stop_reason": "path_not_found", "distance_traveled": 0.3, "final_pos": [231.0, 64.0, 230.5]}
    attach_overworld_ring_steering(r2, wm, direction=d1, blocked_dirs=[], found_target=False)
    assert r2["recommended_next_direction"] not in {"southwest", d1}
    assert "step_dist=16" in r2["ring_hint"]

    r3 = {"ok": True, "stop_reason": "segment_limit", "final_pos": [-320.0, 64.0, 0.0]}
    attach_overworld_ring_steering(r3, wm, direction="west", blocked_dirs=[], found_target=False)
    assert r3["recommended_next_direction"] in {"north", "northeast"}

    r_sat = {"ok": False, "stop_reason": "path_not_found", "distance_traveled": 0.4, "final_pos": [60.0, 64.0, 60.0]}
    attach_overworld_ring_steering(
        r_sat, wm, direction="southwest",
        blocked_dirs=["southwest", "west", "south", "east", "northeast", "southeast", "north", "northwest"],
        found_target=False,
    )
    assert r_sat["recommended_next_direction"] != "southwest"


def test_stage1_diamond_pickaxe_uses_valid_explore_action_and_handles_missing_sticks() -> None:
    from mc_agent.harness.stage1_stash import build_stage1_diamond_pickaxe_target

    t_mine = build_stage1_diamond_pickaxe_target([0.5, -54.0, 0.5], {"diamond": 1, "stick": 2, "iron_pickaxe": 1})
    assert "action='explore'" in t_mine.task and "descend_or_rejoin" not in t_mine.task and "action='mine'" not in t_mine.task

    # Deep without iron_pickaxe or >=3 iron must ascend via return_collar instead of mining diamonds bare-handed.
    t_nopick = build_stage1_diamond_pickaxe_target([0.5, -54.0, 0.5], {"diamond": 1, "stick": 2})
    assert "action='return_collar'" in t_nopick.task and "iron_pickaxe" in t_nopick.task

    t_nostick = build_stage1_diamond_pickaxe_target([0.5, -54.0, 0.5], {"diamond": 5, "stick": 1})
    assert t_nostick.budget_class == "deep"
    assert "return_collar" in t_nostick.task and "harvest_logs" in t_nostick.task

    t_ready = build_stage1_diamond_pickaxe_target([0.5, -54.0, 0.5], {"diamond": 5, "stick": 2})
    assert t_ready.budget_class == "short" and "mc_skill_craft_gear('diamond_pickaxe')" in t_ready.task


def test_adventure_trade_playbook_includes_container_and_job_site_tools() -> None:
    from mc_agent.harness import curriculum as cur

    pb = cur.CURRICULUM_PLAYBOOKS["minecraft:adventure/trade"]
    assert "mc_skill_container" in pb.extra_tools and "mc_place" in pb.extra_tools
    assert "composter" in pb.task and "fletching_table" in pb.task

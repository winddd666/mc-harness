"""Regression tests for sim_v2 P0/P1 survival, shelter, and barehanded Stage 2 scouting fixes."""

from __future__ import annotations

from types import SimpleNamespace

from mc_agent.harness import curriculum as cur
from mc_agent.harness.stage2_scout import (
    attach_overworld_ring_steering,
    should_suppress_storage_hint,
    try_zero_llm_dawn_breakout,
    try_zero_llm_night_shelter,
)
from mc_agent.harness.world_memory import WorldMemory
from mc_agent.skills.macro.scout_nav import _ScoutNavMixin
from mc_agent.skills.mining.vein_extract import _VeinExtractMixin


class _BotStub:
    def __init__(self, *, pos=None, is_day=True, items=None, blocks=None) -> None:
        self.st = {
            "dimension": "overworld",
            "pos": list(pos or [0.5, 64.0, 0.5]),
            "alive": True,
            "ready": True,
            "health": 20.0,
            "food": 20,
            "is_day": is_day,
            "time_of_day": 1000 if is_day else 14000,
            "in_water": False,
            "in_lava": False,
            "on_ground": True,
            "equipment": {},
            "nearest_hostile": None,
        }
        self.items = list(items or [])
        self.blocks: dict[tuple[int, int, int], str] = dict(blocks or {})
        self.calls: list[tuple[str, dict]] = []

    def status(self):
        return dict(self.st)

    def inventory(self):
        return {"items": list(self.items), "armor": {}, "held": None, "offhand": None}

    def call(self, endpoint: str, body: dict | None = None, **_kwargs):
        body = dict(body or {})
        self.calls.append((endpoint, body))
        if endpoint == "get_block":
            pos = tuple(int(v) for v in body["pos"])
            return {"name": self.blocks.get(pos, "air")}
        if endpoint == "dig":
            pos = tuple(int(v) for v in body["pos"])
            dug = self.blocks.get(pos, "air")
            self.blocks[pos] = "air"
            if dug == "grass_block":
                self.items.append({"name": "dirt", "count": 1})
            elif dug not in ("", "air"):
                self.items.append({"name": dug, "count": 1})
            if pos[0] == int(self.st["pos"][0]) and pos[2] == int(self.st["pos"][2]) and pos[1] < int(self.st["pos"][1]):
                self.st["pos"][1] = float(pos[1])
            return {"ok": True}
        if endpoint == "place":
            pos = tuple(int(v) for v in body["pos"])
            self.blocks[pos] = str(body["item"])
            return {"ok": True}
        if endpoint == "find_blocks":
            if float(self.st["pos"][1]) >= 55.0:
                return {"blocks": [{"name": "grass_block", "pos": [int(self.st["pos"][0]), int(self.st["pos"][1]) - 1, int(self.st["pos"][2])]}]}
            return {"blocks": []}
        if endpoint == "get_entities":
            return {"entities": []}
        return {"ok": True}


def test_stage2_graduated_barehanded_skips_stone_age_and_scouts_directly(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    wm.update_container([0, 64, 0], {"diamond_pickaxe": 1}, block_name="barrel", dim="overworld")

    t_day, _ = cur.select_next_target(
        _BotStub(is_day=True, items=[], blocks={(0, 63, 0): "grass_block"}),
        now=100.0,
        world_memory=wm,
        enable_island_recon=True,
        recon_done=True,
    )
    assert t_day.key == "day2_village_search"

    t_night, _ = cur.select_next_target(
        _BotStub(is_day=False, items=[], blocks={(0, 63, 0): "grass_block"}),
        now=110.0,
        world_memory=wm,
        enable_island_recon=True,
        recon_done=True,
    )
    assert t_night.key == "stage2_night_dig3_shelter"


def test_naked_stage1_night_shelter_stays_active_when_stone_age_cooled_no_iron_dispatch(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/mine_stone", "minecraft:story/upgrade_tools"],
        "frontier": [],
    })
    wm = WorldMemory(path=tmp_path / "wm.json")
    t, _ = cur.select_next_target(
        _BotStub(is_day=False, items=[]),
        cooldowns={"bootstrap_stone_age": 999.0, "night_shelter_no_surface_logs": 999.0},
        now=100.0,
        world_memory=wm,
        enable_night_shelter=True,
    )
    assert t.key == "night_shelter_no_surface_logs"


def test_zero_llm_night_shelter_and_dawn_breakout_flow() -> None:
    blocks = {
        (0, 63, 0): "grass_block",
        (0, 62, 0): "dirt",
        (0, 61, 0): "dirt",
        (0, 60, 0): "stone",
        (1, 63, 0): "dirt",
    }
    bot = _BotStub(pos=[0.5, 64.0, 0.5], is_day=False, items=[], blocks=blocks)
    res = try_zero_llm_night_shelter(bot)
    assert res is not None and res["ok"] is True
    assert bot.st["pos"][1] == 61.0
    assert bot.blocks[(0, 63, 0)] == "dirt"

    def _stair_up(**kwargs):
        bot.st["pos"][1] = 64.0
        return {"ok": True}

    assert try_zero_llm_dawn_breakout(bot, SimpleNamespace(staircase=_stair_up)) is True
    assert bot.blocks[(0, 63, 0)] == "air"

    # Refuse to dig into a cave/air drop at y-4
    unsafe_blocks = {(0, 63, 0): "dirt", (0, 62, 0): "dirt", (0, 61, 0): "dirt", (0, 60, 0): "air", (1, 63, 0): "dirt"}
    assert try_zero_llm_night_shelter(_BotStub(pos=[0.5, 64.0, 0.5], is_day=False, blocks=unsafe_blocks)) is None


def test_storage_hint_suppressed_for_stage2_lava_bucket_and_underground_bootstrap(tmp_path) -> None:
    wm = WorldMemory(path=tmp_path / "wm.json")
    wm.update_container([2, 64, 0], {"diamond_pickaxe": 1, "diamond": 7}, block_name="barrel", dim="overworld")
    assert should_suppress_storage_hint("minecraft:story/lava_bucket", wm, [0.5, 64.0, 0.5]) is True
    assert should_suppress_storage_hint("day2_village_search", wm, [0.5, 64.0, 0.5]) is True
    assert should_suppress_storage_hint("minecraft:story/enchant_item", wm, [0.5, 64.0, 0.5]) is True

    wm_no_dpick = WorldMemory(path=tmp_path / "wm2.json")
    wm_no_dpick.update_container([2, -49, 0], {"diamond": 7}, block_name="chest", dim="overworld")
    assert should_suppress_storage_hint("bootstrap_stone_age", wm_no_dpick, [0.5, -49.0, 0.5]) is True
    assert should_suppress_storage_hint("minecraft:story/enchant_item", wm_no_dpick, [0.5, 64.0, 0.5]) is False


def test_stage2_multi_ring_expands_outward_after_six_sectors(tmp_path) -> None:
    wm = WorldMemory(path=tmp_path / "wm.json")
    wm._stage2_scout_anchor = [0.0, 64.0, 0.0]
    import math
    for sec in range(6):
        ang = (sec + 0.2) * (math.pi / 4.0)
        res = {"ok": True, "stop_reason": "segment_limit", "final_pos": [300.0 * math.cos(ang), 64.0, 300.0 * math.sin(ang)]}
        attach_overworld_ring_steering(res, wm, direction="east", blocked_dirs=[], found_target=False)
    assert getattr(wm, "_stage2_ring_idx", 0) == 1
    assert res["ring_radius_m"] == 460.0


def test_daytime_neutral_spider_ignored_unless_hurt_night_or_close() -> None:
    st_day = {
        "dimension": "overworld", "pos": [0.5, 64.0, 0.5], "alive": True, "ready": True,
        "health": 20.0, "is_day": True, "nearest_hostile": {"name": "spider", "dist": 5.0},
    }
    assert _ScoutNavMixin._scout_danger(st_day, dimension="overworld", health_before=20.0) is None
    assert _ScoutNavMixin._scout_danger(st_day, dimension="overworld", health_before=20.0 - 0.0) is None
    assert _ScoutNavMixin._scout_danger({**st_day, "health": 18.0}, dimension="overworld", health_before=20.0) == "hurt"
    assert _ScoutNavMixin._scout_danger({**st_day, "is_day": False}, dimension="overworld", health_before=20.0) == "nearby_hostile"
    assert _ScoutNavMixin._scout_danger({**st_day, "nearest_hostile": {"name": "spider", "dist": 2.5}}, dimension="overworld") == "nearby_hostile"


def test_deepslate_single_iron_pickaxe_recrafts_stone_burner() -> None:
    dummy = _VeinExtractMixin()
    rock = {"name": "deepslate", "tier": 3}
    assert dummy._should_recraft_burner_pickaxe(rock, 240, in_deepslate=True) is True
    assert dummy._should_recraft_burner_pickaxe(rock, 350, in_deepslate=True) is False


def test_container_batch_falls_back_to_remembered_placed_barrel_pos(tmp_path) -> None:
    from mc_agent.harness.stage1_stash import has_stashed_diamond_pickaxe
    from mc_agent.skills.library import MacroSkills

    class _BarrelPutBot(_BotStub):
        def call(self, endpoint: str, body: dict | None = None, **_kwargs):
            if endpoint == "find_blocks":
                return {"blocks": []}
            if endpoint == "window/act":
                self.calls.append((endpoint, dict(body or {})))
                return {
                    "done": [{"op": "put", "put": "diamond_pickaxe", "count": 1, "to": "container"}],
                    "window": {
                        "window": "generic_9x3",
                        "target": "barrel",
                        "sections": {"container": [{"name": "diamond_pickaxe", "count": 1}]},
                    },
                }
            return super().call(endpoint, body, **_kwargs)

    bot = _BarrelPutBot(
        pos=[39980.6, 73.0, -32886.4],
        blocks={(39983, 72, -32885): "barrel"},
    )
    wm = WorldMemory(path=tmp_path / "wm_barrel.json")
    skills = MacroSkills(bot)
    skills.world_memory = wm
    skills.remember_placed_storage("barrel", [39983, 72, -32885], "overworld")

    res = skills.container_batch(
        [{"item": "diamond_pickaxe", "count": 1}],
        action="put",
        block="barrel",
        dim="overworld",
    )
    assert res["ok"] is True
    assert res["container_pos"] == [39983, 72, -32885]
    assert res["memory_synced"] is True
    assert has_stashed_diamond_pickaxe(wm) is True


def test_stage2_relocate_target_uses_xyz_block_and_completes_when_deposited(tmp_path) -> None:
    from mc_agent.harness.stage1_stash import (
        build_stage2_relocate_target,
        check_stage1_stash_episode_complete,
    )

    wm = WorldMemory(path=tmp_path / "wm_reloc.json")
    wm.observe_entities([{"type": "passive", "name": "villager", "pos": [300.5, 64.0, 0.5]}], dim="overworld")
    wm.record_bed_spawn([303, 64, 2], dim="overworld")
    wm.update_container([304, 64, 2], {"bread": 2}, block_name="barrel", dim="overworld")
    wm.update_container([10, 65, 10], {"diamond_pickaxe": 1, "iron_ingot": 6}, block_name="chest", dim="overworld")

    t = build_stage2_relocate_target(wm)
    assert t is not None and t.key == "stage2_relocate_stash"
    assert t.budget_class == "expedition"
    assert "pos=[" not in t.task
    assert "block='chest', x=10, y=65, z=10" in t.task
    assert "block='barrel', x=304, y=64, z=2" in t.task
    assert check_stage1_stash_episode_complete("stage2_relocate_stash", wm, {}, set()) is None

    # Empty old chest, still not deposited in village barrel -> not complete yet
    wm.update_container([10, 65, 10], {}, block_name="chest", dim="overworld")
    assert check_stage1_stash_episode_complete("stage2_relocate_stash", wm, {"diamond_pickaxe": 1}, set()) is None

    # Deposit valuables into village barrel -> complete!
    wm.update_container([304, 64, 2], {"bread": 2, "diamond_pickaxe": 1, "iron_ingot": 6}, block_name="barrel", dim="overworld")
    assert check_stage1_stash_episode_complete("stage2_relocate_stash", wm, {}, set()) == "stage2_relocate_stash_complete"


def test_stage1_surface_stash_and_spare_diamonds_do_not_block_stage2_search(monkeypatch, tmp_path) -> None:
    from mc_agent.harness.stage1_stash import has_stashed_diamond_pickaxe

    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": ["minecraft:story/iron_tools", "minecraft:story/shiny_gear"],
        "frontier": [{"id": "minecraft:story/lava_bucket"}, {"id": "minecraft:story/enchant_item"}],
    })
    wm = WorldMemory(path=tmp_path / "wm_surf.json")
    # Underground barrel at Y=44 must NOT count as Stage 1 graduation
    wm.update_container([10, 44, 10], {"diamond_pickaxe": 1}, block_name="barrel", dim="overworld")
    assert has_stashed_diamond_pickaxe(wm) is False

    # Surface barrel at Y=68 graduates Stage 1, and carrying >=3 spare diamonds must NOT block day2_village_search
    wm.update_container([10, 68, 10], {"diamond_pickaxe": 1}, block_name="barrel", dim="overworld")
    assert has_stashed_diamond_pickaxe(wm) is True
    bot = _BotStub(is_day=True, items=[{"name": "stone_pickaxe", "count": 1}, {"name": "diamond", "count": 4}])
    t, _ = cur.select_next_target(bot, now=100.0, world_memory=wm, enable_island_recon=True, recon_done=True)
    assert t.key == "day2_village_search"


def test_opportunistic_preempt_skips_stage_transition_keys(tmp_path) -> None:
    wm = WorldMemory(path=tmp_path / "wm_preempt.json")
    wm.observe_entities([{"type": "passive", "name": "villager", "pos": [10.5, 64.0, 10.5]}], dim="overworld")
    from mc_agent.harness.passive_radar import PassiveSpatialRadar

    runner = cur.CurriculumSupervisor.__new__(cur.CurriculumSupervisor)
    runner.toolset = type("TS", (), {"world_memory": wm})()
    runner.bot = _BotStub(is_day=True, items=[])
    runner.cooldowns = {}
    runner.passive_radar = PassiveSpatialRadar()
    for key in ("stage1_stash_chest", "day2_village_search", "stage2_village_resources", "stage2_relocate_stash"):
        res = runner._detect_surface_preempt_opportunity(
            current_key=key,
            pos=[10.0, 64.0, 10.0],
            dim="overworld",
            is_day=True,
            completed_advs=set(),
            combined_counts={"emerald": 3, "iron_ingot": 6},
        )
        assert res is None


def test_zero_llm_underground_seal_closes_corridor_into_bunker() -> None:
    from mc_agent.harness.stage2_scout import try_zero_llm_night_shelter

    class _MineBot:
        def __init__(self):
            self.blocks = {(0, 20, 0): "air", (0, 21, 0): "air", (0, 20, 1): "air", (0, 21, 1): "air"}
            self.placed = []

        def status(self):
            return {"dimension": "overworld", "pos": [0.5, 20.0, 0.5], "ready": True, "alive": True, "on_ground": True}

        def inventory(self):
            return {"items": [{"name": "cobblestone", "count": 8}]}

        def call(self, name, payload=None):
            if name == "get_entities":
                return {"entities": [{"id": 99, "name": "zombie", "pos": [12.5, 20.0, 0.5]}]}
            if name == "get_block":
                return {"name": self.blocks.get(tuple(payload["pos"]), "stone")}
            if name == "place":
                p = tuple(payload["pos"])
                self.blocks[p] = payload["item"]
                self.placed.append((payload["item"], p))
                return {"ok": True}
            return {}

    bot = _MineBot()
    assert cur._shelter_satisfied(bot) is False
    res = try_zero_llm_night_shelter(bot)
    assert res is not None and res["ok"] is True and res["sealed_blocks"] == 2
    assert cur._shelter_satisfied(bot) is True


def test_zero_llm_night_shelter_finds_dry_slope_within_radius_3() -> None:
    from mc_agent.harness.stage2_scout import try_zero_llm_night_shelter

    class _SlopeBot:
        def __init__(self):
            self.pos = [0.5, 64.0, 0.5]
            self.dug = []
            self.placed = []

        def status(self):
            return {"dimension": "overworld", "pos": list(self.pos), "ready": True, "alive": True}

        def inventory(self):
            return {"items": [{"name": "dirt", "count": 4}]}

        def call(self, name, payload=None):
            if name == "get_block":
                x, y, z = payload["pos"]
                if x == 2 and z == 0:
                    if y in (65, 66):
                        return {"name": "air"}
                    if y in (64, 63, 62, 61):
                        return {"name": "dirt"}
                if y == 64 and x in (1, 3) and z == 0:
                    return {"name": "dirt"}
                if y <= 63:
                    return {"name": "water"}
                return {"name": "air"}
            if name == "move_to":
                self.pos = [payload["x"], float(payload.get("y", self.pos[1])), payload["z"]]
                return {"ok": True}
            if name == "dig":
                self.dug.append(tuple(payload["pos"]))
                self.pos[1] = float(payload["pos"][1])
                return {"ok": True}
            if name == "place":
                self.placed.append((payload["item"], tuple(payload["pos"])))
                return {"ok": True}
            return {"ok": True}

    bot = _SlopeBot()
    res = try_zero_llm_night_shelter(bot)
    assert res is not None and res["ok"] is True
    assert res["pos"] == [2, 62, 0]
    assert bot.placed == [("dirt", (2, 64, 0))]


def test_zero_llm_night_shelter_bare_handed_dig2_over_stone() -> None:
    from mc_agent.harness.stage2_scout import try_zero_llm_night_shelter

    class _TwoDirtBot:
        def __init__(self):
            self.pos = [0.5, 64.0, 0.5]
            self.items = []
            self.placed = []

        def status(self):
            return {"dimension": "overworld", "pos": list(self.pos), "ready": True, "alive": True}

        def inventory(self):
            return {"items": list(self.items)}

        def call(self, name, payload=None):
            if name == "get_block":
                x, y, z = payload["pos"]
                if y == 63:
                    return {"name": "grass_block"}
                if y == 62:
                    return {"name": "dirt"}
                if y <= 61:
                    return {"name": "stone"}
                return {"name": "air"}
            if name == "dig":
                self.pos[1] = float(payload["pos"][1])
                self.items.append({"name": "dirt", "count": 1})
                return {"ok": True}
            if name == "place":
                self.placed.append((payload["item"], tuple(payload["pos"])))
                return {"ok": True}
            return {"ok": True}

    bot = _TwoDirtBot()
    res = try_zero_llm_night_shelter(bot)
    assert res is not None and res["ok"] is True
    assert res["pos"] == [0, 62, 0]
    assert ("dirt", (1, 64, 0)) in bot.placed and ("dirt", (0, 64, 0)) in bot.placed


def test_bare_handed_cannot_dispatch_adventure_trade() -> None:
    assert cur._can_attempt_target("minecraft:adventure/trade", {}, has_iron_or_better=False) is False
    assert cur._can_attempt_target("minecraft:adventure/trade", {"stone_sword": 1}, has_iron_or_better=False) is False
    assert cur._can_attempt_target("minecraft:adventure/trade", {"emerald": 1}, has_iron_or_better=False) is True
    assert cur._can_attempt_target("minecraft:adventure/trade", {"wheat": 20}, has_iron_or_better=False) is True
    assert cur._can_attempt_target("minecraft:adventure/trade", {}, has_iron_or_better=True) is False
    assert cur._can_attempt_target("minecraft:story/enchant_item", {"diamond_pickaxe": 1}, has_iron_or_better=True) is False
    assert cur._can_attempt_target("minecraft:story/enchant_item", {"enchanting_table": 1, "lapis_lazuli": 1}, has_iron_or_better=True) is True


def test_scout_danger_ignore_hostiles_allows_empty_handed_sprint() -> None:
    from mc_agent.skills.macro.scout_nav import _ScoutNavMixin

    st = {
        "dimension": "overworld",
        "pos": [0.5, 64.0, 0.5],
        "health": 16.0,
        "alive": True,
        "ready": True,
        "nearest_hostile": {"name": "zombie", "dist": 4.0},
    }
    assert _ScoutNavMixin._scout_danger(st, dimension="overworld", health_before=20.0, ignore_hostiles=False) == "hurt"
    assert _ScoutNavMixin._scout_danger(st, dimension="overworld", health_before=16.0, ignore_hostiles=False) == "nearby_hostile"
    assert _ScoutNavMixin._scout_danger(st, dimension="overworld", health_before=20.0, ignore_hostiles=True) is None


def test_stage2_waypoint_advances_on_same_sector_stall_and_guides_target_found(tmp_path) -> None:
    wm = WorldMemory(path=tmp_path / "wm_stall.json")
    wm._stage2_scout_anchor = [0.0, 64.0, 0.0]
    r1 = {"ok": True, "stop_reason": "time_budget", "final_pos": [320.0, 64.0, 0.0]}
    attach_overworld_ring_steering(r1, wm, direction="east", blocked_dirs=[], found_target=False)
    assert getattr(wm, "_stage2_wp_idx", -1) == 1
    r2 = {"ok": True, "stop_reason": "time_budget", "final_pos": [315.0, 64.0, 10.0]}
    attach_overworld_ring_steering(r2, wm, direction="south", blocked_dirs=[], found_target=False)
    assert getattr(wm, "_stage2_wp_idx", -1) == 2

    r_hit = {"ok": True, "stop_reason": "target_found", "final_pos": [300.0, 64.0, 50.0], "detected_pois": [{"name": "composter", "pos": [320, 64, 70]}]}
    attach_overworld_ring_steering(r_hit, wm, direction="south", blocked_dirs=[], found_target=True)
    assert "mc_move_to(x=320, z=70, allow_partial=True)" in r_hit.get("ring_hint", "")

"""0-LLM closed-loop verification suite for the major v19 overhaul.

Covers:
1. Surface village anchor Y >= 50 filter (rejecting Y=-14 Trial Chamber false positives).
2. Empty-handed village start -> 0-LLM barrel auto-inspect -> pre-expedition 0-LLM auto-bank.
3. Creeper continuous re-flee clearance in Guardian subcortex (no melee, no premature LLM handoff).
4. `l3_scene_presets` empty-handed village + stocked barrel + lit Overworld portal RCON generation.
5. `mc_skill_bridge` and `mc_skill_barter_piglin` registration & Nether/Piglin auto-exposure.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from mc_agent.harness.agent import _infer_extra_tools_for_task
from mc_agent.harness.guardian.desperate_combat import maybe_run_desperate_counterattack
from mc_agent.harness.stage1_stash import find_village_anchor
from mc_agent.harness.stage3_planner import (
    try_auto_bank_before_expedition,
    try_inspect_nearby_village_barrel,
)


def test_trial_chamber_underground_beds_not_mistaken_for_surface_village() -> None:
    wm = SimpleNamespace(
        habitats={},
        pois={
            ("overworld", "red_bed", 6241, -14, -6423): SimpleNamespace(dim="overworld", name="red_bed", pos=[6241, -14, -6423]),
            ("overworld", "red_bed", 6242, -14, -6427): SimpleNamespace(dim="overworld", name="red_bed", pos=[6242, -14, -6427]),
            ("overworld", "bell", 6240, 14, -6420): SimpleNamespace(dim="overworld", name="bell", pos=[6240, 14, -6420]),
        },
    )
    assert find_village_anchor(wm) is None
    # Adding a real surface village POI (Y=66) succeeds immediately
    wm.pois[("overworld", "bell", 100, 66, 200)] = SimpleNamespace(dim="overworld", name="bell", pos=[100, 66, 200])
    assert find_village_anchor(wm) == [100.0, 66.0, 200.0]


def test_empty_handed_village_barrel_inspect_and_pre_expedition_auto_bank() -> None:
    batch_calls: list[dict[str, Any]] = []
    relocated: list[list[int]] = []

    class _FakeSkills:
        def container_batch(self, **kwargs: Any) -> dict[str, Any]:
            batch_calls.append(kwargs)
            return {"ok": True}

    class _FakeBot:
        def __init__(self, items: list[dict[str, Any]]) -> None:
            self._items = items

        def status(self) -> dict[str, Any]:
            return {"dimension": "overworld", "pos": [100.5, 64.0, 200.5], "alive": True}

        def inventory(self) -> dict[str, Any]:
            return {"items": self._items}

    wm = SimpleNamespace(
        habitats={("overworld", "villager"): [{"pos": [100.0, 64.0, 200.0]}]},
        pois={},
        containers={},
        query_pois=lambda names, origin, dim, limit=2: [{"name": "barrel", "pos": [102, 64, 200], "dist": 2.0}],
        mark_village_relocation_done=lambda pos: relocated.append(pos),
    )
    skills = _FakeSkills()
    # 1) Empty-handed spawn: 0-LLM opens & indexes barrel within 16m
    res_inspect = try_inspect_nearby_village_barrel(_FakeBot([]), skills, wm, pos=[100.5, 64.0, 200.5], dim="overworld")
    assert res_inspect == {"ok": True}
    assert batch_calls[-1]["action"] == "list"
    assert relocated == [[102, 64, 200]]

    # 2) Pre-expedition auto-bank: deposits wheat/paper/emerald/diamond/iron_block, keeps pickaxe & water_bucket
    wm.containers[("overworld", 102, 64, 200)] = {"block": "barrel", "items": {"oak_log": 16}}
    bot_loaded = _FakeBot([
        {"name": "diamond_pickaxe", "count": 1},
        {"name": "water_bucket", "count": 1},
        {"name": "wheat", "count": 24},
        {"name": "emerald", "count": 16},
        {"name": "diamond", "count": 4},
        {"name": "iron_block", "count": 3},
    ])
    res_bank = try_auto_bank_before_expedition(bot_loaded, skills, wm, "stage3_harvest_obsidian")
    assert res_bank == {"ok": True}
    put_call = next(c for c in batch_calls if c["action"] == "put")
    take_call = next(c for c in batch_calls if c["action"] == "take")
    stashed_names = {r["item"] for r in put_call["items"]}
    assert stashed_names == {"wheat", "emerald", "diamond", "iron_block"}
    assert "diamond_pickaxe" not in stashed_names and "water_bucket" not in stashed_names
    assert {r["item"] for r in take_call["items"]} == {"oak_log"}


def test_creeper_continuous_reflee_clearance_never_melees() -> None:
    statuses = [
        {"alive": True, "ready": True, "in_lava": False, "dimension": "overworld", "last_death": None,
         "nearest_hostile": {"id": 91, "name": "creeper", "distance": 5.5, "pos": [5, 64, 5], "blocked_by_wall": False}},
        {"alive": True, "ready": True, "in_lava": False, "dimension": "overworld", "last_death": None,
         "nearest_hostile": {"id": 91, "name": "creeper", "distance": 7.0, "pos": [7, 64, 5], "blocked_by_wall": False}},
        {"alive": True, "ready": True, "in_lava": False, "dimension": "overworld", "last_death": None,
         "nearest_hostile": {"id": 91, "name": "creeper", "distance": 12.5, "pos": [12, 64, 5], "blocked_by_wall": False}},
    ]
    step_calls: list[Any] = []
    combat_calls: list[Any] = []

    class _FakeEnv:
        def _safe_status(self, timeout_s: float = 0.6) -> dict[str, Any]:
            return statuses.pop(0) if statuses else {"alive": True, "ready": True, "dimension": "overworld", "last_death": None}

        def step_away_from_melee(self, st: Any, pos: Any, *, deadline: float, target_id: int) -> dict[str, Any]:
            step_calls.append(target_id)
            return {"ok": True}

    guardian = SimpleNamespace(
        combat_env=_FakeEnv(),
        combat_slot=SimpleNamespace(controller=object()),
        _action=lambda name, fn: {"action": name, "ok": True, "result": fn()},
        _run_subcortical_combat=lambda trig: combat_calls.append(trig),
    )
    out = maybe_run_desperate_counterattack(
        guardian,
        status={"dimension": "overworld", "last_death": None, "on_ground": True},
        cf_result={"ok": True, "mode": "flee", "moved_dist": 2.0},
        threat_name="creeper",
        threat_id=91,
        threat_dist=5.5,
        threat_pos=[5, 64, 5],
        has_melee_weapon=True,
        has_shield=True,
        hp_val=20.0,
    )
    assert out is not None and out["action"] == "creeper_flee_clearance"
    assert len(step_calls) == 2  # kept fleeing until distance >= 10m!
    assert len(combat_calls) == 0  # NEVER meleed the creeper!


def test_l3_scene_presets_empty_handed_barrel_and_portal() -> None:
    spec = importlib.util.spec_from_file_location(
        "l3_scene_presets", Path(__file__).resolve().parents[2] / "scripts" / "l3_scene_presets.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    v_adv = mod.village_chest_advancement_cmds("BOT1", "village")
    assert not any("give " in c for c in v_adv)  # ZERO direct pocket gives!
    v_ground = mod.village_chest_ground_cmds("BOT1", "village", 100, 64, 200)
    assert any("minecraft:barrel replace" in c for c in v_ground)
    assert any("item replace block 102 64 200 container.0 with minecraft:diamond_pickaxe 1" in c for c in v_ground)
    assert not any("minecraft:nether_portal[" in c for c in v_ground)

    vn_ground = mod.village_chest_ground_cmds("BOT1", "village_nether", 100, 64, 200)
    assert any("minecraft:nether_portal[axis=z]" in c for c in vn_ground)
    assert any("item replace block 102 64 200 container." in c for c in vn_ground)


def test_bridge_and_piglin_barter_auto_exposed_for_nether_tasks() -> None:
    nether_extras = _infer_extra_tools_for_task("前往下界要塞与猪灵堡垒易物获取哭泣黑曜石")
    assert "mc_skill_bridge" in nether_extras
    assert "mc_skill_barter_piglin" in nether_extras


def test_naked_nether_portal_scout_triggers_tier0_in_nether() -> None:
    from mc_agent.harness.stage3_planner import collect_stage3_home_candidates

    wm = SimpleNamespace(bed_spawn={"dim": "overworld", "pos": [100, 64, 200]}, containers={})
    # Arriving in the_nether naked with bed bound -> immediately dispatches tier=0 stage3_naked_scout!
    cands = collect_stage3_home_candidates(
        cur_dim="the_nether",
        leash_active=False,
        world_memory=wm,
        completed={"minecraft:story/enter_the_nether"},
        bag_counts={"cobblestone": 8},
        counts={"cobblestone": 8},
        origin_pos=[12.0, 64.0, 25.0],
        is_dusk_or_night=False,
        is_cooled=lambda _: False,
    )
    assert len(cands) == 1
    sort_key, target = cands[0]
    assert target.key == "stage3_naked_scout"
    assert sort_key[0] == 0  # tier=0 top priority!


def test_naked_first_portal_banks_all_valuables_and_skips_withdraw() -> None:
    """Regression: when a lit nether_portal is within 48m, strip ALL valuables & never withdraw gear."""
    from mc_agent.harness.stage3_planner import try_auto_bank_before_expedition
    from mc_agent.harness.world_memory import WorldMemory

    wm = WorldMemory()
    wm.record_poi("bell", [100, 65, 200], dim="overworld")
    wm.containers[("overworld", 102, 65, 200)] = {"block": "barrel", "items": {"iron_chestplate": 1, "diamond_pickaxe": 1}}
    wm.record_poi("nether_portal", [105, 65, 200], dim="overworld")

    calls: list[dict] = []

    class _Bot:
        def status(self):
            return {"dimension": "minecraft:overworld", "pos": [101.5, 65.0, 200.5], "alive": True}

        def inventory(self):
            return {
                "items": [
                    {"name": "minecraft:obsidian", "count": 10},
                    {"name": "minecraft:flint_and_steel", "count": 1},
                    {"name": "minecraft:diamond_pickaxe", "count": 1},
                    {"name": "minecraft:iron_chestplate", "count": 1},
                    {"name": "minecraft:cobblestone", "count": 16},
                ]
            }

        def call(self, endpoint, payload=None, timeout_s=2.0):
            return {"ok": True}

    class _Skills:
        def container_batch(self, **kwargs):
            calls.append(kwargs)
            return {"ok": True}

    res = try_auto_bank_before_expedition(_Bot(), _Skills(), wm, "minecraft:story/enter_the_nether")
    assert res and res.get("ok") is True
    assert len(calls) == 1
    assert calls[0]["action"] == "put"
    put_names = {r["item"] for r in calls[0]["items"]}
    assert {"obsidian", "flint_and_steel", "diamond_pickaxe", "iron_chestplate"} <= put_names
    assert "cobblestone" not in put_names


def test_stage2_canopy_surface_and_underground_ascend_and_pillar_breakout(tmp_path) -> None:
    import httpx
    from types import SimpleNamespace
    from mc_agent.bot import BotSession
    from mc_agent.harness.curriculum import select_next_target
    from mc_agent.harness.stage2_scout import try_zero_llm_dawn_breakout
    from mc_agent.harness.world_memory import WorldMemory

    state = {"pos": [10.5, 93.0, 10.5], "overhead": "birch_leaves"}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/api/v1")
        if path == "/status":
            return httpx.Response(200, json={"ok": True, "result": {
                "ready": True, "alive": True, "dimension": "overworld",
                "pos": list(state["pos"]), "health": 20.0, "food": 20, "is_day": True, "time_of_day": 2000,
            }})
        if path == "/inventory":
            return httpx.Response(200, json={"ok": True, "result": {"items": [
                {"name": "stone_sword", "count": 1}, {"name": "cobblestone", "count": 32},
            ]}})
        if path == "/advancements":
            return httpx.Response(200, json={"ok": True, "result": {"ready": True, "advancements": [
                {"id": "minecraft:story/mine_stone", "status": "completed"},
                {"id": "minecraft:story/upgrade_tools", "status": "completed"},
                {"id": "minecraft:story/smelt_iron", "status": "completed"},
                {"id": "minecraft:story/iron_tools", "status": "completed"},
                {"id": "minecraft:story/shiny_gear", "status": "completed"},
            ]}})
        if path == "/get_block":
            return httpx.Response(200, json={"ok": True, "result": {"name": state["overhead"]}})
        if path == "/find_blocks":
            x, y, z = state["pos"]
            if y >= 58:
                return httpx.Response(200, json={"ok": True, "result": {"blocks": [{"name": "grass_block", "pos": [x, y, z]}]}})
            return httpx.Response(200, json={"ok": True, "result": {"blocks": []}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    wm = WorldMemory(path=tmp_path / "wm.json")
    wm.update_container([10, 93, 10], {"diamond_pickaxe": 1}, block_name="barrel", dim="overworld")
    with BotSession("tok", bot_username="Stage2Fix", transport=httpx.MockTransport(handler)) as bot:
        # 1) Under birch tree canopy at Y=93 with grass_block nearby -> MUST dispatch day2_village_search!
        t_canopy, _ = select_next_target(bot, world_memory=wm, enable_island_recon=True, recon_done=True)
        assert t_canopy.key == "day2_village_search"
        # 2) Trapped underground at Y=-20 after Stage 1 stash -> MUST dispatch stage2_ascend_to_surface, NOT free_explore_scoring!
        state["pos"] = [10.5, -20.0, 10.5]
        state["overhead"] = "deepslate"
        t_ug, _ = select_next_target(bot, world_memory=wm, enable_island_recon=True, recon_done=True)
        assert t_ug.key == "stage2_ascend_to_surface"

    # 3) try_zero_llm_dawn_breakout uses _dig_pillar_up to pop straight out of 3-deep pit without pickaxe
    pit_pos = [0.5, 89.0, 0.5]
    class _PitBot:
        def status(self):
            return {"pos": list(pit_pos)}
        def call(self, ep, payload=None):
            if ep == "get_block":
                return {"name": "dirt" if payload["pos"][1] == 91 else "air"}
            return {"ok": True}
    def _pillar(steps=4, stop_on_ore=False):
        pit_pos[1] += 3.0
        return {"ok": True}
    assert try_zero_llm_dawn_breakout(_PitBot(), SimpleNamespace(_dig_pillar_up=_pillar)) is True
    assert pit_pos[1] == 92.0

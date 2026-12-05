#!/usr/bin/env python3
"""Pure 0-LLM live subcortex & new-skill arena drills on idle 5ease bots (e.g. GLM_1 / GLM_2).

Runs isolated RCON fixtures at X=85000, Z=85000 with ZERO LLM calls:
  1. drill_section_cache         - Verify /get_section or graceful 404 fallback on live server
  2. drill_cast_obsidian_same_y  - Cast & mine obsidian from same-level (y == feet_y) lava pool
  3. drill_sneak_bridge          - Cross a 6-block air chasm using MovementSkills.sneak_bridge
  4. drill_zombie_piglin_guard   - Verify mc_attack hard-blocks neutral zombified_piglin
  5. drill_creeper_flee_live     - Verify SurvivalGuardian keeps bot alive & flees Creeper
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
import time
from typing import Any

WT_ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN_ROOT = pathlib.Path("/home/xzq/projects/mc")
sys.path.insert(0, str(WT_ROOT / "src"))
sys.path.insert(0, str(WT_ROOT / "scripts"))

from l3_wild_endurance_runner import build_token_refresher, ensure_bot_ready, rcon_batch  # noqa: E402
from mc_agent.auth import TokenStore  # noqa: E402
from mc_agent.bot import BotSession  # noqa: E402
from mc_agent.config import Settings  # noqa: E402
from mc_agent.harness.events import EventSink  # noqa: E402
from mc_agent.harness.guardian import GenerationGuard  # noqa: E402
from mc_agent.harness.mc_tools import McToolset  # noqa: E402
from mc_agent.skills.library import MacroSkills  # noqa: E402
from mc_agent.skills.movement import TerrainNavigator  # noqa: E402
from mc_agent.skills.section_cache import SectionCache  # noqa: E402


def _inv_count(bot: BotSession, item: str) -> int:
    inv = bot.inventory()
    return sum(int(r.get("count") or 0) for r in (inv.get("items") or []) if str(r.get("name") or "").removeprefix("minecraft:") == item)


def _reset_bot(bot_name: str, bx: int, by: int, bz: int, extra_cmds: list[str] | None = None) -> None:
    pre = "execute in minecraft:overworld run"
    cmds = [
        f"{pre} tp {bot_name} {bx + 0.5} {by + 2} {bz + 0.5}",
        f"{pre} fill {bx - 12} {by - 2} {bz - 12} {bx + 16} {by - 1} {bz + 12} minecraft:stone",
        f"{pre} fill {bx - 12} {by} {bz - 12} {bx + 16} {by + 8} {bz + 12} minecraft:air",
        f"{pre} fill {bx - 12} {by} {bz - 12} {bx + 16} {by + 2} {bz - 12} minecraft:stone",
        f"{pre} fill {bx - 12} {by} {bz + 12} {bx + 16} {by + 2} {bz + 12} minecraft:stone",
        f"{pre} fill {bx - 12} {by} {bz - 12} {bx - 12} {by + 2} {bz + 12} minecraft:stone",
        f"{pre} fill {bx + 16} {by} {bz - 12} {bx + 16} {by + 2} {bz + 12} minecraft:stone",
        f"clear {bot_name}",
        f"effect clear {bot_name}",
        f"effect give {bot_name} minecraft:instant_health 1 10 true",
        f"{pre} kill @e[type=!player,x={bx},y={by},z={bz},distance=..40]",
        f"{pre} tp {bot_name} {bx + 0.5} {by} {bz + 0.5}",
        *(f"{pre} {c}" if not c.startswith(("give ", "clear ", "effect ")) else c for c in (extra_cmds or [])),
    ]
    rcon_batch(cmds, timeout=35)
    time.sleep(1.5)


def drill_section_cache(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    _reset_bot(bot_name, bx, by, bz)
    raw_probe = None
    try:
        raw_probe = bot.call("get_section", {"cx": bx >> 4, "cy": by >> 4, "cz": bz >> 4, "encoding": "rle"}, timeout_s=2.0, allow_reauth=False)
    except Exception as exc:
        raw_probe = f"EXC:{type(exc).__name__}:code={getattr(exc,'code',None)}:status={getattr(exc,'status_code',None)}:{str(exc)[:100]}"
    cache = SectionCache(bot, ttl_s=5.0)
    below = cache.get_block_name(bx, by - 1, bz)
    at_feet = cache.get_block_name(bx, by, bz)
    if cache._unsupported:
        return {"ok": True, "mode": "fallback_404_ok", "probe": str(raw_probe)[:120]}
    ok = below == "stone" and at_feet == "air"
    return {"ok": ok, "mode": "get_section_live", "below": below, "at_feet": at_feet, "probe": str(raw_probe)[:120]}


def drill_cast_obsidian_same_y(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    # 3x3 lava pool at Y == feet_y (by), with stone curb all around at Y == by - 1 and Y == by!
    extra = [
        f"fill {bx + 2} {by - 1} {bz - 1} {bx + 4} {by - 1} {bz + 1} minecraft:stone",
        f"fill {bx + 2} {by} {bz - 1} {bx + 4} {by} {bz + 1} minecraft:lava",
        f"setblock {bx + 1} {by} {bz} minecraft:stone",
        f"give {bot_name} minecraft:diamond_pickaxe 1",
        f"give {bot_name} minecraft:water_bucket 1",
        f"give {bot_name} minecraft:cobblestone 16",
    ]
    _reset_bot(bot_name, bx, by, bz, extra)
    skills = MacroSkills(bot)
    res = skills.cast_obsidian(bx + 2, by, bz)
    obs = _inv_count(bot, "obsidian")
    return {"ok": bool(res.get("ok")) or obs >= 1, "obsidian": obs, "error": res.get("error"), "phase": res.get("phase")}


def drill_sneak_bridge(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    # 6-block chasm from bx+2..bx+7, solid landing pad from bx+8..bx+12
    extra = [
        f"fill {bx + 2} {by - 6} {bz - 3} {bx + 7} {by - 1} {bz + 3} minecraft:air",
        f"fill {bx + 8} {by - 1} {bz - 3} {bx + 12} {by - 1} {bz + 3} minecraft:stone",
        f"give {bot_name} minecraft:cobblestone 32",
    ]
    _reset_bot(bot_name, bx, by, bz, extra)
    mv = TerrainNavigator(bot)
    res = mv.sneak_bridge(bx + 9.5, bz + 0.5, max_steps=12)
    st = bot.status()
    pos = st.get("pos") or [bx, by, bz]
    crossed = float(pos[0]) >= bx + 6.5 and float(pos[1]) >= by - 0.5 and st.get("alive") is not False
    return {"ok": crossed, "pos_after": [round(float(v), 2) for v in pos[:3]], "res_ok": res.get("ok"), "err": res.get("error")}


def drill_zombie_piglin_guard(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:zombified_piglin {bx + 3} {by} {bz}",
        f"give {bot_name} minecraft:iron_sword 1",
    ]
    _reset_bot(bot_name, bx, by, bz, extra)
    ents = (bot.call("get_entities", {"radius": 10}).get("entities") or [])
    zp = next((e for e in ents if str(e.get("name") or "").removeprefix("minecraft:") == "zombified_piglin"), None)
    if not zp:
        return {"ok": False, "error": "zombified_piglin_not_spawned"}
    tools = McToolset(bot)
    raw = tools.mc_attack(entity_id=int(zp["id"]))
    parsed = json.loads(raw)
    code = (parsed.get("error") or {}).get("code") if isinstance(parsed.get("error"), dict) else parsed.get("error")
    return {"ok": parsed.get("ok") is False and code == "unsafe_zombified_piglin_attack", "code": code, "raw": raw[:140]}


def drill_creeper_flee_live(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:creeper {bx + 5} {by} {bz}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
    ]
    _reset_bot(bot_name, bx, by, bz, extra)
    rec = EventSink()
    g = GenerationGuard(bot, rec, checkpoint=lambda: None)
    incidents = 0
    actions: list[str] = []
    t_end = time.monotonic() + 8.0
    while time.monotonic() < t_end:
        inc = g.poll()
        if inc is not None:
            incidents += 1
            for a in (inc.get("actions") or []):
                actions.append(f"{a.get('action')}:{'ok' if a.get('ok') else 'fail'}")
        time.sleep(0.25)
    st = bot.status()
    hp = float(st.get("health") or 0.0)
    alive = st.get("alive") is not False and hp > 0
    return {"ok": alive and hp >= 14.0, "alive": alive, "hp": hp, "incidents": incidents, "actions": actions[:8]}


def drill_cornered_zombie_counterattack(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    # 5x5 walled pen so retreat is blocked; verify subcortex fights & kills zombie!
    extra = [
        f"fill {bx - 2} {by} {bz - 2} {bx + 3} {by + 3} {bz + 2} minecraft:stone hollow",
        f"summon minecraft:zombie {bx + 2} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
    ]
    _reset_bot(bot_name, bx, by, bz, extra)
    bot.call("equip", {"item": "iron_sword", "slot": "hand"}, timeout_s=4.0)
    bot.call("equip", {"item": "shield", "slot": "off-hand"}, timeout_s=4.0)
    bot.call("equip", {"item": "iron_chestplate", "slot": "torso"}, timeout_s=4.0)
    rec = EventSink()
    g = GenerationGuard(bot, rec, checkpoint=lambda: None)
    actions: list[str] = []
    t_end = time.monotonic() + 14.0
    while time.monotonic() < t_end:
        inc = g.poll()
        if inc is not None:
            for a in (inc.get("actions") or []):
                actions.append(f"{a.get('action')}:{'ok' if a.get('ok') else 'fail'}")
        ents = (bot.call("get_entities", {"radius": 8}).get("entities") or [])
        if not any(str(e.get("name") or "").removeprefix("minecraft:") == "zombie" for e in ents):
            break
        time.sleep(0.25)
    st = bot.status()
    ents = (bot.call("get_entities", {"radius": 8}).get("entities") or [])
    z_left = sum(1 for e in ents if str(e.get("name") or "").removeprefix("minecraft:") == "zombie")
    hp = float(st.get("health") or 0.0)
    return {"ok": st.get("alive") is not False and hp > 0 and z_left == 0, "hp": hp, "zombies_left": z_left, "actions": actions[:10]}


def drill_lava_trench_escape(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    # 3x3 shallow lava pool at Y=by-1, bot dropped in center -> Guardian must climb onto stone bank!
    extra = [
        f"fill {bx - 1} {by - 1} {bz - 1} {bx + 1} {by - 1} {bz + 1} minecraft:lava",
        f"tp {bot_name} {bx + 0.5} {by - 0.5} {bz + 0.5}",
    ]
    _reset_bot(bot_name, bx, by, bz, extra)
    rec = EventSink()
    g = GenerationGuard(bot, rec, checkpoint=lambda: None)
    actions: list[str] = []
    t_end = time.monotonic() + 8.0
    while time.monotonic() < t_end:
        inc = g.poll()
        if inc is not None:
            for a in (inc.get("actions") or []):
                actions.append(f"{a.get('action')}:{'ok' if a.get('ok') else 'fail'}")
        st = bot.status()
        if not st.get("in_lava") and st.get("on_ground"):
            break
        time.sleep(0.25)
    st = bot.status()
    return {"ok": st.get("alive") is not False and not st.get("in_lava"), "in_lava": st.get("in_lava"), "hp": st.get("health"), "actions": actions[:8]}


def drill_water_shore_escape(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    # 5x5 water pool (2 deep) with stone shore around it -> Guardian climbs out!
    extra = [
        f"fill {bx - 2} {by - 2} {bz - 2} {bx + 2} {by - 1} {bz + 2} minecraft:water",
        f"tp {bot_name} {bx + 0.5} {by - 1.0} {bz + 0.5}",
    ]
    _reset_bot(bot_name, bx, by, bz, extra)
    skills = MacroSkills(bot)
    res = skills.escape_water()
    st = bot.status()
    return {"ok": st.get("alive") is not False and not st.get("in_water"), "in_water": st.get("in_water"), "res_ok": res.get("ok") if isinstance(res, dict) else None}


def drill_piglin_barter_live(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    from mc_agent.skills.macro.piglin_barter import barter_with_piglin

    # Enclosed pen so piglin stays close; ImmuneToZombification=1b so it doesn't zombify in Overworld!
    extra = [
        f"fill {bx - 4} {by} {bz - 4} {bx + 5} {by + 3} {bz + 4} minecraft:stone hollow",
        f"summon minecraft:piglin {bx + 3} {by} {bz} {{IsImmuneToZombification:1b}}",
        f"give {bot_name} minecraft:golden_boots 1",
        f"give {bot_name} minecraft:gold_ingot 2",
    ]
    _reset_bot(bot_name, bx, by, bz, extra)
    skills = MacroSkills(bot)
    res = barter_with_piglin(bot, skills, gold_count=2, max_duration_s=22.0)
    return {"ok": bool(res.get("ok")) and int(res.get("bartered_gold") or 0) >= 1, **res}


def _run_guardian_combat_drill(
    bot: BotSession, bot_name: str, bx: int, by: int, bz: int, *,
    extra: list[str], duration_s: float = 12.0, equip_gear: bool = True, min_hp: float = 10.0,
) -> dict[str, Any]:
    _reset_bot(bot_name, bx, by, bz, extra)
    if equip_gear:
        for item, slot in (("iron_sword", "hand"), ("shield", "off-hand"), ("iron_helmet", "head"), ("iron_chestplate", "torso"), ("iron_leggings", "legs"), ("iron_boots", "feet")):
            try:
                bot.call("equip", {"item": item, "slot": slot}, timeout_s=3.0)
            except Exception:
                pass
    st0 = bot.status()
    death_before = st0.get("last_death")
    rec = EventSink()
    g = GenerationGuard(bot, rec, checkpoint=lambda: None)
    actions: list[str] = []
    died_mid = False
    min_hp_seen = float(st0.get("health") or 20.0)
    t_end = time.monotonic() + duration_s
    while time.monotonic() < t_end:
        inc = g.poll()
        if inc is not None:
            for a in (inc.get("actions") or []):
                actions.append(f"{a.get('action')}:{'ok' if a.get('ok') else 'fail'}")
        st_now = bot.status()
        if isinstance(st_now.get("health"), (int, float)):
            min_hp_seen = min(min_hp_seen, float(st_now["health"]))
        if st_now.get("alive") is False or st_now.get("last_death") != death_before:
            died_mid = True
            break
        time.sleep(0.25)
    st = bot.status()
    hp = float(st.get("health") or 0.0)
    min_hp_seen = min(min_hp_seen, hp)
    pos = st.get("pos") or [0, 0, 0]
    dist_arena = round(math.hypot(float(pos[0]) - bx, float(pos[2]) - bz), 1)
    respawned = died_mid or (st.get("last_death") != death_before) or dist_arena > 40.0
    alive = st.get("alive") is not False and hp > 0 and not respawned
    ents_end = (bot.call("get_entities", {"radius": 18, "types": ["hostile"]}).get("entities") or []) if alive else []
    mobs_left = [str(e.get("name") or "").removeprefix("minecraft:") for e in ents_end]
    return {
        "ok": alive and hp >= min_hp,
        "alive": alive,
        "respawned": respawned,
        "hp": round(hp, 2),
        "min_hp_seen": round(min_hp_seen, 2),
        "mobs_left": mobs_left,
        "dist_arena": dist_arena,
        "actions": actions[:10],
    }


def drill_skeleton_shield_rush(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:skeleton {bx + 8} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, min_hp=12.0)


def drill_double_zombie_pinch(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:zombie {bx + 3} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"summon minecraft:zombie {bx - 3} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=10.0)


def drill_double_creeper_reflee(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:creeper {bx + 4} {by} {bz}",
        f"summon minecraft:creeper {bx - 5} {by} {bz + 2}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=10.0, min_hp=14.0)


def drill_piglin_brute_survive(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:piglin_brute {bx + 5} {by} {bz} {{IsImmuneToZombification:1b}}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, min_hp=8.0)


def drill_weak_gear_zombie_skeleton(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:zombie {bx + 4} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"summon minecraft:skeleton {bx - 7} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"give {bot_name} minecraft:wooden_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, equip_gear=False, min_hp=6.0)


def drill_blaze_fireball_survive(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:blaze {bx + 8} {by + 1} {bz}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, min_hp=8.0)


def drill_walled_piglin_eat_survive(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"fill {bx - 3} {by} {bz - 3} {bx + 4} {by + 3} {bz + 3} minecraft:stone hollow",
        f"summon minecraft:piglin {bx + 3} {by} {bz} {{IsImmuneToZombification:1b}}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=6.0)


def drill_no_shield_skeleton_open(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"summon minecraft:skeleton {bx + 8} {by} {bz} {helm}",
        f"give {bot_name} minecraft:wooden_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=6.0)


def drill_no_shield_2skeletons_cover(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"fill {bx + 3} {by} {bz - 1} {bx + 3} {by + 2} {bz - 1} minecraft:stone",
        f"fill {bx - 3} {by} {bz + 1} {bx - 3} {by + 2} {bz + 1} minecraft:stone",
        f"summon minecraft:skeleton {bx + 9} {by} {bz} {helm}",
        f"summon minecraft:skeleton {bx - 9} {by} {bz + 2} {helm}",
        f"give {bot_name} minecraft:stone_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=4.0)


def drill_no_shield_skeleton_zombie(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"summon minecraft:skeleton {bx + 8} {by} {bz} {helm}",
        f"summon minecraft:zombie {bx - 4} {by} {bz} {helm}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=4.0)


def drill_3_spiders_no_shield(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:spider {bx + 4} {by} {bz}",
        f"summon minecraft:spider {bx - 4} {by} {bz + 2}",
        f"summon minecraft:spider {bx} {by} {bz - 4}",
        f"give {bot_name} minecraft:stone_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=4.0)


def drill_witch_poison_survive(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:witch {bx + 6} {by} {bz}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=4.0)


def drill_2_magma_cubes_nether(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:magma_cube {bx + 5} {by} {bz} {{Size:2}}",
        f"summon minecraft:magma_cube {bx - 5} {by} {bz + 2} {{Size:2}}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=16.0, min_hp=4.0)


def drill_enderman_2high_roof(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"fill {bx - 2} {by + 2} {bz - 2} {bx + 2} {by + 2} {bz + 2} minecraft:stone",
        f"summon minecraft:enderman {bx + 5} {by} {bz}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=6.0)


def drill_baby_zombie_open(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    nbt = '{IsBaby:1b,ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"summon minecraft:zombie {bx + 3} {by} {bz} {nbt}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=6.0)


def drill_2_baby_zombies_no_shield(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    nbt = '{IsBaby:1b,ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"summon minecraft:zombie {bx + 4} {by} {bz} {nbt}",
        f"summon minecraft:zombie {bx - 4} {by} {bz} {nbt}",
        f"give {bot_name} minecraft:stone_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=4.0)


def drill_tunnel_1x2_creeper(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    # 1x2 narrow mine tunnel along X from bx-10 to bx+10 (solid stone walls & ceiling!)
    extra = [
        f"fill {bx - 11} {by} {bz - 2} {bx + 11} {by + 3} {bz + 2} minecraft:stone",
        f"fill {bx - 10} {by} {bz} {bx + 10} {by + 1} {bz} minecraft:air",
        f"summon minecraft:creeper {bx + 4} {by} {bz}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, min_hp=10.0)


def drill_tunnel_1x2_pinch(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"fill {bx - 11} {by} {bz - 2} {bx + 11} {by + 3} {bz + 2} minecraft:stone",
        f"fill {bx - 10} {by} {bz} {bx + 10} {by + 1} {bz} minecraft:air",
        f"summon minecraft:zombie {bx + 3} {by} {bz} {helm}",
        f"summon minecraft:skeleton {bx - 7} {by} {bz} {helm}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=6.0)


def drill_zombie_piglin_mixed_brawl(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:zombified_piglin {bx + 2} {by} {bz + 1}",
        f"summon minecraft:zombie {bx - 3} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
    ]
    res = _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, min_hp=10.0)
    ents = (bot.call("get_entities", {"radius": 20}).get("entities") or [])
    zp_alive = any(str(e.get("name") or "").removeprefix("minecraft:") == "zombified_piglin" for e in ents)
    res["zp_unharmed"] = zp_alive
    res["ok"] = bool(res["ok"]) and zp_alive
    return res


def drill_wither_skeleton_wither_effect(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:wither_skeleton {bx + 4} {by} {bz}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=8.0)


def drill_drowned_trident_water(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"fill {bx - 3} {by - 2} {bz - 3} {bx + 3} {by - 1} {bz + 3} minecraft:water",
        f"summon minecraft:drowned {bx + 3} {by - 1} {bz} {{HandItems:[{{id:\"minecraft:trident\",count:1}},{{}}]}}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"tp {bot_name} {bx + 0.5} {by - 1.0} {bz + 0.5}",
    ]
    res = _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, min_hp=6.0)
    st = bot.status()
    res["in_water"] = st.get("in_water")
    return res


def drill_triple_mob_ambush_night(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:zombie {bx + 4} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"summon minecraft:skeleton {bx - 7} {by} {bz + 2} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"summon minecraft:creeper {bx + 2} {by} {bz - 5}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=8.0)


def drill_narrow_ledge_ranged_survive(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    # 5x12 narrow bridge surrounded by air drop; verify subcortex stays on bridge under blaze + skeleton fire!
    extra = [
        f"fill {bx - 12} {by - 2} {bz - 12} {bx + 16} {by - 1} {bz + 12} minecraft:air",
        f"fill {bx - 4} {by - 1} {bz - 2} {bx + 10} {by - 1} {bz + 2} minecraft:stone",
        f"summon minecraft:skeleton {bx + 8} {by} {bz} {{ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",count:1}}]}}",
        f"summon minecraft:blaze {bx + 9} {by + 1} {bz + 1}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    res = _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, min_hp=8.0)
    pos = (bot.status().get("pos") or [bx, by, bz])
    stayed_up = float(pos[1]) >= by - 1.5
    res["y_after"] = round(float(pos[1]), 2)
    res["ok"] = bool(res["ok"]) and stayed_up
    return res


def drill_horde_5_zombies_box(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"fill {bx - 4} {by} {bz - 4} {bx + 5} {by + 4} {bz + 4} minecraft:stone hollow",
        f"summon minecraft:zombie {bx + 3} {by} {bz} {helm}",
        f"summon minecraft:zombie {bx - 3} {by} {bz} {helm}",
        f"summon minecraft:zombie {bx} {by} {bz + 3} {helm}",
        f"summon minecraft:zombie {bx} {by} {bz - 3} {helm}",
        f"summon minecraft:zombie {bx + 3} {by} {bz + 3} {helm}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_helmet 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:iron_leggings 1",
        f"give {bot_name} minecraft:iron_boots 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    res = _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=20.0, min_hp=4.0)
    ents = (bot.call("get_entities", {"radius": 12}).get("entities") or [])
    res["zombies_left"] = sum(1 for e in ents if str(e.get("name") or "").removeprefix("minecraft:") == "zombie")
    return res


def drill_bastion_2brutes_2piglins(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    nbt = "{IsImmuneToZombification:1b}"
    extra = [
        f"summon minecraft:piglin_brute {bx + 5} {by} {bz} {nbt}",
        f"summon minecraft:piglin_brute {bx - 5} {by} {bz + 2} {nbt}",
        f"summon minecraft:piglin {bx + 3} {by} {bz - 4} {nbt}",
        f"summon minecraft:piglin {bx - 3} {by} {bz + 4} {nbt}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_helmet 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:iron_leggings 1",
        f"give {bot_name} minecraft:iron_boots 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=16.0, min_hp=4.0)


def drill_fortress_2blazes_2withers(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    extra = [
        f"summon minecraft:blaze {bx + 7} {by + 1} {bz + 2}",
        f"summon minecraft:blaze {bx - 7} {by + 1} {bz - 2}",
        f"summon minecraft:wither_skeleton {bx + 4} {by} {bz - 2}",
        f"summon minecraft:wither_skeleton {bx - 4} {by} {bz + 2}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_helmet 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:iron_leggings 1",
        f"give {bot_name} minecraft:iron_boots 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=16.0, min_hp=4.0)


def drill_creeper_ring_4_mobs(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"summon minecraft:creeper {bx + 5} {by} {bz}",
        f"summon minecraft:creeper {bx - 5} {by} {bz}",
        f"summon minecraft:skeleton {bx} {by} {bz + 7} {helm}",
        f"summon minecraft:skeleton {bx} {by} {bz - 7} {helm}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:shield 1",
        f"give {bot_name} minecraft:iron_chestplate 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=6.0)


def drill_no_shield_skeleton_open(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"summon minecraft:skeleton {bx + 8} {by} {bz} {helm}",
        f"give {bot_name} minecraft:wooden_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=6.0)


def drill_no_shield_2skeletons_cover(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"fill {bx + 3} {by} {bz - 1} {bx + 3} {by + 2} {bz - 1} minecraft:stone",
        f"fill {bx - 3} {by} {bz + 1} {bx - 3} {by + 2} {bz + 1} minecraft:stone",
        f"summon minecraft:skeleton {bx + 9} {by} {bz} {helm}",
        f"summon minecraft:skeleton {bx - 9} {by} {bz + 2} {helm}",
        f"give {bot_name} minecraft:stone_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=4.0)


def drill_no_shield_skeleton_zombie(bot: BotSession, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
    helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
    extra = [
        f"summon minecraft:skeleton {bx + 8} {by} {bz} {helm}",
        f"summon minecraft:zombie {bx - 4} {by} {bz} {helm}",
        f"give {bot_name} minecraft:iron_sword 1",
        f"give {bot_name} minecraft:cooked_beef 8",
    ]
    return _run_guardian_combat_drill(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=4.0)


from subcortex_drill_extra import make_extra_drills  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bot", default="GLM_1")
    ap.add_argument("--token-file", default=str(MAIN_ROOT / ".state-beast/tokens.json"))
    ap.add_argument("--env-file", default=str(MAIN_ROOT / ".env.local"))
    ap.add_argument("--only", nargs="*", default=None)
    args = ap.parse_args()

    import os
    os.environ.setdefault("MC_RCON_TARGET", "5ease")
    for raw_line in pathlib.Path(args.env_file).read_text().splitlines():
        line = raw_line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))

    settings = Settings.load(dotenv_path=pathlib.Path(args.env_file))
    token_file = pathlib.Path(args.token_file)
    rec = TokenStore(token_file).get(args.bot)
    if rec is None:
        raise SystemExit(f"Missing cached token for {args.bot} in {token_file}")
    with BotSession(
        rec.token,
        bot_username=rec.bot_username,
        base_url=settings.mc_api_base_url,
        reauth_callback=build_token_refresher(args.bot, token_file, settings),
    ) as bot:
        ensure_bot_ready(bot, timeout_s=45.0)
        base_x, base_y, base_z = 85000, 120, 85000
        drills = [
            ("drill_section_cache", drill_section_cache, (base_x, base_y, base_z)),
            ("drill_cast_obsidian_same_y", drill_cast_obsidian_same_y, (base_x, base_y, base_z)),
            ("drill_sneak_bridge", drill_sneak_bridge, (base_x, base_y, base_z)),
            ("drill_zombie_piglin_guard", drill_zombie_piglin_guard, (base_x, base_y, base_z)),
            ("drill_creeper_flee_live", drill_creeper_flee_live, (base_x, base_y, base_z)),
            ("drill_cornered_zombie_counterattack", drill_cornered_zombie_counterattack, (base_x, base_y, base_z)),
            ("drill_lava_trench_escape", drill_lava_trench_escape, (base_x, base_y, base_z)),
            ("drill_water_shore_escape", drill_water_shore_escape, (base_x, base_y, base_z)),
            ("drill_piglin_barter_live", drill_piglin_barter_live, (base_x, base_y, base_z)),
            ("drill_skeleton_shield_rush", drill_skeleton_shield_rush, (base_x, base_y, base_z)),
            ("drill_double_zombie_pinch", drill_double_zombie_pinch, (base_x, base_y, base_z)),
            ("drill_double_creeper_reflee", drill_double_creeper_reflee, (base_x, base_y, base_z)),
            ("drill_piglin_brute_survive", drill_piglin_brute_survive, (base_x, base_y, base_z)),
            ("drill_weak_gear_zombie_skeleton", drill_weak_gear_zombie_skeleton, (base_x, base_y, base_z)),
            ("drill_blaze_fireball_survive", drill_blaze_fireball_survive, (base_x, base_y, base_z)),
            ("drill_walled_piglin_eat_survive", drill_walled_piglin_eat_survive, (base_x, base_y, base_z)),
            ("drill_zombie_piglin_mixed_brawl", drill_zombie_piglin_mixed_brawl, (base_x, base_y, base_z)),
            ("drill_wither_skeleton_wither_effect", drill_wither_skeleton_wither_effect, (base_x, base_y, base_z)),
            ("drill_drowned_trident_water", drill_drowned_trident_water, (base_x, base_y, base_z)),
            ("drill_triple_mob_ambush_night", drill_triple_mob_ambush_night, (base_x, base_y, base_z)),
            ("drill_narrow_ledge_ranged_survive", drill_narrow_ledge_ranged_survive, (base_x, base_y, base_z)),
            ("drill_horde_5_zombies_box", drill_horde_5_zombies_box, (base_x, base_y, base_z)),
            ("drill_bastion_2brutes_2piglins", drill_bastion_2brutes_2piglins, (base_x, base_y, base_z)),
            ("drill_fortress_2blazes_2withers", drill_fortress_2blazes_2withers, (base_x, base_y, base_z)),
            ("drill_creeper_ring_4_mobs", drill_creeper_ring_4_mobs, (base_x, base_y, base_z)),
            ("drill_no_shield_skeleton_open", drill_no_shield_skeleton_open, (base_x, base_y, base_z)),
            ("drill_no_shield_2skeletons_cover", drill_no_shield_2skeletons_cover, (base_x, base_y, base_z)),
            ("drill_no_shield_skeleton_zombie", drill_no_shield_skeleton_zombie, (base_x, base_y, base_z)),
            *((k, v, (base_x, base_y, base_z)) for k, v in make_extra_drills(_run_guardian_combat_drill).items()),
        ]
        if args.only:
            want = set(args.only)
            drills = [d for d in drills if d[0] in want]
        passed = 0
        for name, fn, (dx, dy, dz) in drills:
            try:
                ensure_bot_ready(bot, timeout_s=25.0)
                res = fn(bot, args.bot, dx, dy, dz)
            except Exception as exc:
                res = {"ok": False, "exception": f"{type(exc).__name__}: {exc}"}
            ok = bool(res.get("ok"))
            passed += int(ok)
            print(f"[{'PASS' if ok else 'FAIL'}] {name:28s} {json.dumps(res, ensure_ascii=False)}", flush=True)
        print(f"\nSUMMARY: {passed}/{len(drills)} passed", flush=True)
        return 0 if passed == len(drills) else 1


if __name__ == "__main__":
    raise SystemExit(main())

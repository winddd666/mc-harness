"""0-LLM macro skill for `minecraft:adventure/fall_from_world_height` (+60 pts, Caves & Cliffs).

Safe 4-phase procedure:
1. Dig a sealed 1x2 dual-column vertical shaft (drop_col + stand_col) down to bedrock (Y <= -59),
   sealing any cave air pockets or water/lava walls around the shaft so mobs/fluids cannot enter.
2. Place a verified water pool at the bottom of drop_col (Y <= -59).
3. Pillar straight up on stand_col to Y >= 320 while keeping drop_col clear.
4. Step sideways from stand_col into drop_col and splash down into the bedrock water pool (+60 pts).
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable

_FILLER_BLOCKS: tuple[str, ...] = (
    "cobbled_deepslate",
    "cobblestone",
    "netherrack",
    "dirt",
    "stone",
    "andesite",
    "diorite",
    "granite",
    "tuff",
    "deepslate",
    "oak_planks",
    "spruce_planks",
)
_FLUID_BLOCKS: frozenset[str] = frozenset({"water", "lava", "flowing_water", "flowing_lava"})
_AIR_BLOCKS: frozenset[str] = frozenset({"air", "cave_air", "void_air"})
_PICKAXE_ORDER: tuple[str, ...] = ("netherite_pickaxe", "diamond_pickaxe", "iron_pickaxe", "stone_pickaxe")


def _clean(name: Any) -> str:
    return str(name or "").removeprefix("minecraft:").strip().lower()


def _inv_counts(bot: Any) -> dict[str, int]:
    inv = bot.inventory() or {}
    out: dict[str, int] = {}
    for row in (inv.get("items") if isinstance(inv, dict) else inv) or []:
        if isinstance(row, dict) and row.get("name"):
            nm = _clean(row["name"])
            out[nm] = out.get(nm, 0) + int(row.get("count") or 0)
    return out


def _pick_filler(counts: dict[str, int]) -> str | None:
    for b in _FILLER_BLOCKS:
        if counts.get(b, 0) > 0:
            return b
    return None


def _total_fillers(counts: dict[str, int]) -> int:
    return sum(counts.get(b, 0) for b in _FILLER_BLOCKS)


def _get_block(bot: Any, x: int, y: int, z: int) -> str:
    try:
        r = bot.call("get_block", {"pos": [int(x), int(y), int(z)]}, timeout_s=1.5)
        if isinstance(r, dict):
            return _clean(r.get("name") or (r.get("result") or {}).get("name"))
    except Exception:
        pass
    return ""


def _dig_if_solid(bot: Any, x: int, y: int, z: int, *, pickaxe: str | None = None, counts: dict[str, int] | None = None, need_equip: bool = False) -> tuple[bool, str]:
    nm = _get_block(bot, x, y, z)
    if not nm or nm in _AIR_BLOCKS:
        return True, nm
    if nm == "bedrock":
        return False, "bedrock"
    if nm in _FLUID_BLOCKS:
        if counts is not None and (filler := _pick_filler(counts)):
            if _place_block(bot, x, y, z, filler):
                counts[filler] = max(0, counts.get(filler, 0) - 1)
                nm = filler
                need_equip = True
            else:
                return False, f"fluid:{nm}"
        else:
            return False, f"fluid:{nm}"
    if need_equip and pickaxe:
        try:
            bot.call("equip", {"item": pickaxe, "slot": "hand"}, timeout_s=1.5)
        except Exception:
            pass
    last_err = ""
    for attempt in range(3):
        try:
            r = bot.call("dig", {"pos": [int(x), int(y), int(z)]}, timeout_s=8.0)
            if isinstance(r, dict) and r.get("ok") is not False:
                return True, nm
            last_err = str((r.get("error") if isinstance(r, dict) else r) or "dig_false")[:60]
        except Exception as exc:
            last_err = str(exc)[:60]
        time.sleep(0.4 if "hurt" in last_err.lower() else 0.15)
        if _get_block(bot, x, y, z) in _AIR_BLOCKS:
            return True, nm
    return False, f"{nm}:{last_err}"


def _place_block(bot: Any, x: int, y: int, z: int, item: str) -> bool:
    try:
        r = bot.call("place", {"item": item, "pos": [int(x), int(y), int(z)]}, timeout_s=1.8)
        return isinstance(r, dict) and r.get("ok") is not False
    except Exception:
        return False


def _seal_shaft_ring(bot: Any, sx: int, y: int, sz: int, counts: dict[str, int], *, seal_air: bool) -> int:
    """Seal fluids (always) and cave air pockets (underground) around the 1x2 shaft (sx..sx+1, sz)."""
    ring = (
        (sx - 1, y, sz),
        (sx + 2, y, sz),
        (sx, y, sz - 1),
        (sx, y, sz + 1),
        (sx + 1, y, sz - 1),
        (sx + 1, y, sz + 1),
    )
    placed = 0
    for wx, wy, wz in ring:
        blk = _get_block(bot, wx, wy, wz)
        need_seal = (blk in _FLUID_BLOCKS) or (seal_air and blk in _AIR_BLOCKS)
        if not need_seal:
            continue
        filler = _pick_filler(counts)
        if not filler:
            break
        if _place_block(bot, wx, wy, wz, filler):
            counts[filler] = max(0, counts.get(filler, 0) - 1)
            placed += 1
    return placed


def _center_on(bot: Any, tx: float, tz: float, *, timeout_ms: int = 3500) -> None:
    try:
        bot.call("move_to", {"x": tx, "z": tz, "range": 0.25, "allow_partial": True, "timeout_ms": timeout_ms}, timeout_s=4.5)
    except Exception:
        pass


def run_fall_from_world_height(
    bot: Any,
    *,
    max_duration_s: float = 720.0,
    target_peak_y: int = 320,
    target_bottom_y: int = -59,
    stop_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Execute 0-LLM Caves & Cliffs (+60 pts): sealed 1x2 shaft to Y=-59 -> water -> pillar to Y=320 -> jump."""
    t0 = time.monotonic()
    deadline = t0 + max(60.0, float(max_duration_s))

    st0 = bot.status() or {}
    dim = _clean(st0.get("dimension") or "overworld")
    if dim != "overworld":
        return {"ok": False, "reason": f"wrong_dimension:{dim}"}
    pos0 = st0.get("pos") or [0.0, 64.0, 0.0]
    start_x, start_y, start_z = math.floor(float(pos0[0])), math.floor(float(pos0[1]) + 0.05), math.floor(float(pos0[2]))
    counts = _inv_counts(bot)
    if counts.get("water_bucket", 0) < 1:
        return {"ok": False, "reason": "missing_water_bucket"}
    pickaxe = next((p for p in _PICKAXE_ORDER if counts.get(p, 0) > 0), None)
    if pickaxe is None:
        return {"ok": False, "reason": "missing_pickaxe"}

    # drop_col = (sx, sz), stand_col = (sx + 1, sz)
    sx, sz = start_x - 1, start_z
    stand_x = start_x
    surface_y = start_y

    # Phase 1: Dig sealed 1x2 shaft down to target_bottom_y (-59) or bedrock
    cur_y = start_y
    sealed_count = 0
    _center_on(bot, stand_x + 0.5, sz + 0.5)
    try:
        bot.call("equip", {"item": pickaxe, "slot": "hand"}, timeout_s=1.5)
    except Exception:
        pass
    while cur_y > target_bottom_y and time.monotonic() < deadline - 210.0:
        if stop_check is not None and stop_check():
            return {"ok": False, "reason": "stopped_in_descent", "cur_y": cur_y}
        next_y = cur_y - 1
        below_stand = _get_block(bot, stand_x, next_y, sz)
        below_drop = _get_block(bot, sx, next_y, sz)
        if below_stand == "bedrock" or below_drop == "bedrock":
            break
        # Check for lava right underneath before digging
        below2_stand = _get_block(bot, stand_x, next_y - 1, sz)
        if below2_stand in _FLUID_BLOCKS:
            return {"ok": False, "reason": f"fluid_under_shaft:{below2_stand}", "cur_y": cur_y}
        # Refresh inventory periodically for newly mined deepslate/cobble & backup pickaxe
        need_re_equip = False
        if cur_y % 12 == 0:
            counts = _inv_counts(bot)
            pickaxe = next((p for p in _PICKAXE_ORDER if counts.get(p, 0) > 0), pickaxe)
            need_re_equip = True
        # Seal surrounding fluids/caves every 2 layers (keeps caves/water sealed while 2x faster)
        seal_air = cur_y < surface_y - 3
        if cur_y % 2 == 0:
            s_now = _seal_shaft_ring(bot, sx, cur_y, sz, counts, seal_air=seal_air)
            sealed_count += s_now
            if s_now > 0:
                need_re_equip = True
        # Dig drop_col next_y first, then stand_col next_y
        ok_d, info_d = _dig_if_solid(bot, sx, next_y, sz, pickaxe=pickaxe, counts=counts, need_equip=need_re_equip)
        if not ok_d:
            return {"ok": False, "reason": f"drop_col_dig_failed:{info_d}", "cur_y": cur_y}
        ok_s, info_s = _dig_if_solid(bot, stand_x, next_y, sz, pickaxe=pickaxe, counts=counts, need_equip=False)
        if not ok_s:
            return {"ok": False, "reason": f"stand_col_dig_failed:{info_s}", "cur_y": cur_y}
        time.sleep(0.18)
        st = bot.status() or {}
        if st.get("alive") is False or float(st.get("health") or 0) <= 0:
            return {"ok": False, "reason": "died_in_descent", "cur_y": cur_y}
        p = st.get("pos") or [stand_x + 0.5, next_y, sz + 0.5]
        cur_y = math.floor(float(p[1]) + 0.05)
        if abs(float(p[0]) - (stand_x + 0.5)) > 0.35 or abs(float(p[2]) - (sz + 0.5)) > 0.35:
            _center_on(bot, stand_x + 0.5, sz + 0.5, timeout_ms=2000)

    bottom_y = cur_y
    if bottom_y > -57:
        return {"ok": False, "reason": f"did_not_reach_bedrock:y={bottom_y}", "bottom_y": bottom_y}

    # Phase 2: Seal bottom ring and place water_bucket in drop_col at bottom_y
    counts = _inv_counts(bot)
    sealed_count += _seal_shaft_ring(bot, sx, bottom_y, sz, counts, seal_air=True)
    # Ensure solid floor under drop_col
    if _get_block(bot, sx, bottom_y - 1, sz) in _AIR_BLOCKS:
        f0 = _pick_filler(counts)
        if f0:
            _place_block(bot, sx, bottom_y - 1, sz, f0)
    # Place water in drop_col (sx, bottom_y, sz) by interacting with floor (sx, bottom_y - 1, sz)
    water_ok = False
    for _ in range(3):
        try:
            bot.call("interact", {"pos": [sx, bottom_y - 1, sz], "item": "water_bucket"}, timeout_s=2.5)
            time.sleep(0.25)
            if _get_block(bot, sx, bottom_y, sz) in {"water", "flowing_water"}:
                water_ok = True
                break
        except Exception:
            time.sleep(0.2)
    if not water_ok:
        return {"ok": False, "reason": "water_pool_not_confirmed", "bottom_y": bottom_y}

    # Verify enough filler blocks to pillar up to target_peak_y
    counts = _inv_counts(bot)
    need_blocks = max(0, target_peak_y - bottom_y)
    have_blocks = _total_fillers(counts)
    if have_blocks < need_blocks:
        return {"ok": False, "reason": f"insufficient_blocks:{have_blocks}<{need_blocks}", "bottom_y": bottom_y}

    # Phase 3: Pillar straight up on stand_col (stand_x, sz) to target_peak_y (320) while sneaking to prevent slip-offs
    _center_on(bot, stand_x + 0.5, sz + 0.5, timeout_ms=2500)
    try:
        bot.call("posture", {"sneak": True}, timeout_s=1.5)
    except Exception:
        pass
    stalls = 0
    try:
        while cur_y < target_peak_y and time.monotonic() < deadline - 25.0:
            if stop_check is not None and stop_check():
                return {"ok": False, "reason": "stopped_in_pillar", "cur_y": cur_y}
            filler = _pick_filler(counts)
            if not filler:
                counts = _inv_counts(bot)
                filler = _pick_filler(counts)
                if not filler:
                    return {"ok": False, "reason": "ran_out_of_blocks", "cur_y": cur_y}
            # Clear head obstacle if any when climbing through ceiling
            if cur_y <= surface_y + 4:
                head_blk = _get_block(bot, stand_x, cur_y + 2, sz)
                if head_blk and head_blk not in _AIR_BLOCKS:
                    _dig_if_solid(bot, stand_x, cur_y + 2, sz, pickaxe=pickaxe)
            try:
                bot.call("control", {"jump": True, "ms": 220, "wait": False}, timeout_s=1.5)
                time.sleep(0.19)
                ok_p = _place_block(bot, stand_x, cur_y, sz, filler)
                if ok_p:
                    counts[filler] = max(0, counts.get(filler, 0) - 1)
                time.sleep(0.05)
            except Exception:
                pass
            st = bot.status() or {}
            if st.get("alive") is False or float(st.get("health") or 0) <= 0:
                return {"ok": False, "reason": "died_in_pillar", "cur_y": cur_y}
            p = st.get("pos") or [stand_x + 0.5, cur_y, sz + 0.5]
            new_y = math.floor(float(p[1]) + 0.05)
            if new_y > cur_y:
                cur_y = new_y
                stalls = 0
            else:
                stalls += 1
                if stalls % 3 == 0:
                    _center_on(bot, stand_x + 0.5, sz + 0.5, timeout_ms=2000)
                    counts = _inv_counts(bot)
                if stalls >= 15:
                    return {"ok": False, "reason": "pillar_stalled", "cur_y": cur_y}
    finally:
        try:
            bot.call("posture", {"sneak": False}, timeout_s=1.5)
        except Exception:
            pass

    peak_y = cur_y
    if peak_y < 319:
        return {"ok": False, "reason": f"peak_too_low:y={peak_y}", "peak_y": peak_y, "bottom_y": bottom_y}

    # Phase 4: Look directly into drop_col (sx + 0.5, sz + 0.5) and take a short 0.7-block nudge so we never overshoot!
    try:
        bot.call("look", {"pos": [sx + 0.5, peak_y - 1.0, sz + 0.5]}, timeout_s=1.5)
        time.sleep(0.1)
        for nudge_ms in (160, 120, 100):
            bot.call("control", {"forward": True, "ms": nudge_ms}, timeout_s=2.0)
            time.sleep(0.15)
            st_chk = bot.status() or {}
            if float((st_chk.get("pos") or [0, peak_y, 0])[1]) < peak_y - 0.8:
                break
    except Exception:
        pass
    land_y = peak_y
    in_water = False
    alive = True
    t_fall = time.monotonic() + 14.0
    while time.monotonic() < t_fall:
        time.sleep(0.35)
        st = bot.status() or {}
        alive = st.get("alive") is not False and float(st.get("health") or 0) > 0
        p = st.get("pos") or [sx + 0.5, land_y, sz + 0.5]
        land_y = float(p[1])
        in_water = bool(st.get("in_water"))
        if not alive or (land_y <= bottom_y + 2.5 and (in_water or st.get("on_ground") is True)):
            break

    return {
        "ok": alive and land_y <= bottom_y + 2.5,
        "alive": alive,
        "bottom_y": bottom_y,
        "peak_y": peak_y,
        "land_y": round(land_y, 2),
        "in_water": in_water,
        "sealed_blocks": sealed_count,
        "elapsed_s": round(time.monotonic() - t0, 1),
    }


def try_zero_llm_caves_cliffs_episode(
    bot: Any,
    world_memory: Any,
    skills: Any,
    *,
    completed: set[str],
    remaining_s: float,
    total_duration_s: float,
    stop_check: Callable[[], bool] | None = None,
) -> dict[str, Any] | None:
    """Late-game (final 1.5h of >=2h match) 0-LLM +60pt Caves & Cliffs trigger with zero diamond-gear risk."""
    if total_duration_s < 7200.0 or remaining_s > 5400.0 or remaining_s < 420.0:
        return None
    if "minecraft:adventure/fall_from_world_height" in completed or world_memory is None or skills is None:
        return None
    if not getattr(world_memory, "bed_spawn", None):
        return None
    try:
        st = bot.status() or {}
        if _clean(st.get("dimension")) != "overworld" or st.get("alive") is False:
            return None
        pos = st.get("pos") or []
        if len(pos) < 3 or float(pos[1]) < 58.0:
            return None
        from mc_agent.harness.naked_scout import _NAKED_SCOUT_VALUABLE_EXACT, _NAKED_SCOUT_VALUABLE_PREFIXES
        from mc_agent.harness.stage1_stash import find_village_anchor, find_village_barrel

        v_anc = find_village_anchor(world_memory)
        vb = find_village_barrel(world_memory, v_anc, radius_m=80.0) if v_anc else None
        if vb is None or math.hypot(float(pos[0]) - vb[0], float(pos[2]) - vb[2]) > 48.0:
            return None
        # Check combined bag + barrel has water_bucket + iron_pickaxe + >=260 filler blocks
        bag = _inv_counts(bot)
        rec = (getattr(world_memory, "containers", None) or {}).get(("overworld", int(vb[0]), int(vb[1]), int(vb[2]))) or {}
        b_items = {str(k): int(v or 0) for k, v in (rec.get("items") or {}).items()}
        comb = dict(bag)
        for k, v in b_items.items():
            comb[k] = comb.get(k, 0) + v
        if comb.get("water_bucket", 0) < 1 or comb.get("iron_pickaxe", 0) < 1 or _total_fillers(comb) < 260:
            return None
        # Method 1: unequip & bank ALL valuables (including diamond_pickaxe & armor) into village barrel!
        for slot in ("head", "torso", "legs", "feet", "off-hand"):
            try:
                bot.call("unequip", {"slot": slot}, timeout_s=2.0)
            except Exception:
                pass
        bag = _inv_counts(bot)
        keep_cheap = {"water_bucket", "iron_pickaxe", "cooked_beef", "bread", *_FILLER_BLOCKS}
        put_items = [
            {"item": k, "count": v}
            for k, v in bag.items()
            if v > 0 and k not in keep_cheap and (k in _NAKED_SCOUT_VALUABLE_EXACT or k.startswith(_NAKED_SCOUT_VALUABLE_PREFIXES))
        ]
        if put_items:
            skills.container_batch(action="put", block="barrel", x=int(vb[0]), y=int(vb[1]), z=int(vb[2]), items=put_items)
        # Withdraw cheap kit: up to 2 iron_pickaxe, 1 water_bucket, 8 cooked_beef, and filler blocks
        bag = _inv_counts(bot)
        take_items: list[dict[str, Any]] = []
        for it, want in (("iron_pickaxe", 2), ("water_bucket", 1), ("cooked_beef", 8)):
            if bag.get(it, 0) < want and b_items.get(it, 0) > 0:
                take_items.append({"item": it, "count": min(want - bag.get(it, 0), b_items[it])})
        need_f = max(0, 320 - _total_fillers(bag))
        for fb in _FILLER_BLOCKS:
            if need_f <= 0:
                break
            avail = b_items.get(fb, 0)
            if avail > 0:
                take_items.append({"item": fb, "count": min(need_f, avail)})
                need_f -= min(need_f, avail)
        if take_items:
            skills.container_batch(action="take", block="barrel", x=int(vb[0]), y=int(vb[1]), z=int(vb[2]), items=take_items)
        # Step 8 blocks away from village barrel so shaft does not touch village buildings
        _center_on(bot, float(vb[0]) + 8.5, float(vb[2]) + 8.5, timeout_ms=5000)
        res = run_fall_from_world_height(bot, max_duration_s=min(720.0, remaining_s - 60.0), stop_check=stop_check)
        return {"status": "goal_satisfied" if res.get("ok") else "answered", "actor_requests": 0, "model_requests": 0, "caves_cliffs": res}
    except Exception:
        return None

"""Bounded level excavation; pathfinding itself never needs to break blocks."""
from __future__ import annotations

import math
import time

from ..errors import ApiError

AIR = {"air", "cave_air", "void_air"}
FLUID = {"water", "lava", "flowing_water", "flowing_lava"}
GROUND = {"stone", "deepslate", "granite", "diorite", "andesite", "tuff", "calcite",
          "dirt", "grass_block", "coarse_dirt", "rooted_dirt", "cobblestone", "cobbled_deepslate"}
ORE = {"coal_ore", "iron_ore", "copper_ore", "gold_ore", "redstone_ore", "lapis_ore",
       "diamond_ore", "emerald_ore"}
ORE |= {"deepslate_" + name for name in ORE}
TUNNEL_SUPPORT = GROUND | ORE | {"obsidian", "basalt", "polished_blackstone_bricks", "nether_bricks"}


class _TunnelDeadline(Exception):
    pass


def dig_level_tunnel(bot, direction="north", steps=4, stop_on_ore=True, *, deadline=None):
    # The library and mining modules also use this primitive.
    from .library import BLOCK_MIN_PICKAXE_TIER, _inventory_counts, _inventory_snapshot_and_counts, _positive_inv_delta
    from .mining._base import _choose_pickaxe_for_tier, _extract_item_remaining_durability, _pickaxe_inventory_summary

    directions = {"north": (0, -1), "south": (0, 1), "east": (1, 0), "west": (-1, 0)}
    direction = str(direction).strip().lower()
    if isinstance(steps, float) and steps.is_integer():
        steps = int(steps)
    if direction not in directions or not isinstance(steps, int) or isinstance(steps, bool):
        return {"ok": False, "error": "bad_args", "requires_replan": True,
                "message": "direction 必须为 north/south/east/west；steps 必须为整数。"}
    steps = max(1, min(8, steps))
    dx, dz = directions[direction]
    deadline = min(time.monotonic() + 35.0,
                   float(deadline) if deadline is not None else float("inf"),
                   float(getattr(bot, "_mining_deadline", float("inf"))))
    if time.monotonic() >= deadline:
        return {"ok": False, "requires_replan": True, "stop_reason": "time_slice",
                "direction": direction, "steps_requested": steps, "steps_done": 0,
                "dug": [], "gained": {}}
    initial_inventory, before = _inventory_snapshot_and_counts(bot)
    unavailable_picks: set[str] = set()
    initial = bot.status()
    origin = initial.get("pos")
    last_death = (initial.get("last_death") or {}).get("t")
    minimum_health = initial.get("health")
    done, dug, ore_faces = 0, [], []
    reason, error = "completed", None
    blocker: dict | None = None
    hint: str | None = None

    def check_time():
        if time.monotonic() >= deadline:
            raise _TunnelDeadline

    def available_picks(inv):
        return [pick for pick in _pickaxe_inventory_summary(inv)[0] if pick["name"] not in unavailable_picks]

    def held_pickaxe(inv):
        held = inv.get("held")
        if isinstance(held, dict):
            held = held.get("name") if _extract_item_remaining_durability(held) > 0 else None
        return held.removeprefix("minecraft:") if isinstance(held, str) else None

    def strongest_pickaxe(picks):
        return max(picks, key=lambda pick: pick["tier"], default=None)

    def tier_blocker(pos, name, strongest):
        required = BLOCK_MIN_PICKAXE_TIER.get(name, 1)
        current = strongest["name"] if strongest else None
        tier = strongest["tier"] if strongest else 0
        return {
            "pos": list(pos), "block": name, "relation": "insufficient_pickaxe_tier",
            "required_tier": required, "current_pickaxe": current, "current_tier": tier,
        }, f"前方 {name}@{list(pos)} 需要至少等级 {required} 的镐，当前最高为 {current or '无镐'}(等级 {tier})。"

    def equip_for_block(name, inventory, status):
        required = BLOCK_MIN_PICKAXE_TIER.get(name, 1)
        while True:
            picks = available_picks(inventory)
            chosen = _choose_pickaxe_for_tier(picks, required, prefer_stone=name not in ORE)
            if chosen is None:
                return False, strongest_pickaxe(picks)
            item = chosen["name"]
            if held_pickaxe(inventory if "held" in inventory else status) == item:
                return True, None
            try:
                check_time()
                equipped = bot.call("equip", {"item": item, "slot": "hand"})
            except ApiError as err:
                if err.code != "missing_item":
                    raise
                unavailable_picks.add(item)
                check_time()
                inventory = bot.inventory()
                continue
            check_time()
            if equipped.get("interrupted_by"):
                raise ApiError(equipped["interrupted_by"], "换镐时已中断")
            observed = equipped if equipped.get("held") is not None else bot.inventory()
            if "held" not in observed and "held" in status:
                check_time()
                observed = bot.status()
            check_time()
            if held_pickaxe(observed) == item:
                return True, None
            # Older adapters with a single possible pickaxe can omit held metadata.
            if all("held" not in reply for reply in (inventory, equipped, observed)) and all(
                pick["name"] == item for pick in picks
            ):
                return True, None
            raise ApiError("pickaxe_equip_unconfirmed", f"未确认主手已装备 {item}")

    def block(pos):
        check_time()
        result = bot.call("get_block", {"pos": list(pos)})
        check_time()
        name = result.get("name") or result.get("block")
        # Missing data is never evidence of air.
        if not name:
            raise ApiError("unknown_block", "无法确认前方方块", context={"pos": list(pos)})
        return str(name).removeprefix("minecraft:")

    def _first_match(coords, pred):
        for coord in coords:
            bname = exposed[coord]
            if pred(bname):
                return coord, bname
        return None, None

    last_status = initial

    def checkpoint():
        nonlocal last_status
        check_time()
        status = bot.status()
        last_status = status
        check_time()
        if not status.get("pos") or status.get("ready") is False or status.get("alive") is False:
            return status, "not_ready"
        if status.get("in_water") or status.get("in_lava"):
            return status, "entered_fluid"
        if (status.get("last_death") or {}).get("t") != last_death:
            return status, "body_changed"
        if isinstance(minimum_health, (int, float)) and isinstance(status.get("health"), (int, float)) and status["health"] < minimum_health:
            return status, "hurt"
        if status.get("on_ground") is not True:
            return status, "not_grounded"
        return status, None

    try:
        status, failure = checkpoint()
        if failure:
            reason = failure
        elif not available_picks(initial_inventory):
            reason = "missing_pickaxe"
            hint = "背包内没有可用镐，请先合成镐后再水平开矿道。"
        if reason == "completed":
            step_inventory = initial_inventory
            for _ in range(steps):
                status, failure = checkpoint()
                if failure:
                    reason = failure
                    break
                x, y, z = (math.floor(float(v)) for v in status["pos"])
                nx, nz = x + dx, z + dz
                faces = [(nx, y, nz), (nx, y + 1, nz)]
                floor = block((nx, y - 1, nz))
                if floor not in TUNNEL_SUPPORT:
                    reason = "unsafe_or_unknown_floor"
                    blocker = {"pos": [nx, y - 1, nz], "block": floor, "relation": "unsafe_floor"}
                    hint = f"前方脚下地板 {[nx, y - 1, nz]} 为 {floor}（空洞/流体或非常规支撑方块），无法继续向 {direction} 平推。"
                    break
                # Check every newly exposed neighbor, including ceiling, for
                # fluid or falling material before opening either face block.
                neighbors = {(px + ax, py + ay, pz + az) for px, py, pz in faces
                             for ax, ay, az in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))}
                ordered_probe = list(faces) + [p for p in sorted(neighbors) if p not in faces]
                exposed = {p: block(p) for p in ordered_probe}
                fluid_pos, fluid_name = _first_match(ordered_probe, lambda n: n in FLUID)
                if fluid_pos is not None:
                    reason = "fluid_adjacent"
                    blocker = {
                        "pos": list(fluid_pos),
                        "block": fluid_name,
                        "relation": "in_path" if fluid_pos in faces else "adjacent_fluid",
                    }
                    hint = f"前方邻接流体 {fluid_name}@{list(fluid_pos)}，已停挖防淹没，请换方向。"
                    break
                falling_set = {"gravel", "sand", "red_sand", "suspicious_gravel", "suspicious_sand"}
                fall_pos, fall_name = _first_match(ordered_probe, lambda n: n in falling_set)
                if fall_pos is not None:
                    reason = "falling_material_adjacent"
                    blocker = {"pos": list(fall_pos), "block": fall_name, "relation": "falling_block"}
                    hint = f"前方邻接易塌方块 {fall_name}@{list(fall_pos)}，自动矿道停挖防塌方。"
                    break
                ore_faces = [{"name": exposed[p], "pos": list(p)} for p in faces if exposed[p] in ORE]
                if stop_on_ore and ore_faces:
                    reason = "ore_at_face"
                    break
                unsup_pos, unsup_name = _first_match(faces, lambda n: n not in AIR | GROUND | ORE)
                if unsup_pos is not None:
                    reason = "unsupported_face_block"
                    blocker = {"pos": list(unsup_pos), "block": unsup_name, "relation": "unsupported_face_block"}
                    hint = (
                        f"前方断面 {list(unsup_pos)} 为非常规方块 {unsup_name}（非普通岩石/泥土/矿石），"
                        f"自动矿道已停下；可据该方块类型改调 mc_dig({unsup_pos[0]}, {unsup_pos[1]}, {unsup_pos[2]}) 清理或换方向。"
                    )
                    break
                if step_inventory is None:
                    check_time()
                    step_inventory = bot.inventory()
                strongest = strongest_pickaxe(available_picks(step_inventory))
                tier = strongest["tier"] if strongest else 0
                tier_pos, tier_name = _first_match(
                    faces,
                    lambda n: n not in AIR and BLOCK_MIN_PICKAXE_TIER.get(n, 1) > tier,
                )
                if tier_pos is not None:
                    reason = "insufficient_pickaxe_tier"
                    blocker, hint = tier_blocker(tier_pos, tier_name, strongest)
                    break
                # Head first; stay on the original floor until both blocks
                # are authoritatively air. Never follow a failed dig with move.
                for pos in reversed(faces):
                    status, failure = checkpoint()
                    if failure:
                        reason = failure
                        break
                    name = block(pos)
                    if name in AIR:
                        continue
                    check_time()
                    if step_inventory is None:
                        step_inventory = bot.inventory()
                    equipped, strongest = equip_for_block(name, step_inventory, status)
                    if not equipped:
                        reason = "insufficient_pickaxe_tier"
                        blocker, hint = tier_blocker(pos, name, strongest)
                        break
                    check_time()
                    dig_result = bot.call("dig", {"pos": list(pos), "collect": False, "stop_on": ["hurt", "death"]})
                    step_inventory = None  # The tool may have broken or changed while digging.
                    if dig_result.get("interrupted_by"):
                        raise ApiError(dig_result["interrupted_by"], "挖掘时已中断")
                    rem = block(pos)
                    if rem not in AIR:
                        reason = "dig_not_confirmed"
                        blocker = {"pos": list(pos), "block": rem, "relation": "dig_not_confirmed"}
                        hint = f"挖掘 {list(pos)} 后方块仍为 {rem}，未能清除障碍。"
                        break
                    dug.append({"pos": list(pos), "block": name})
                if reason != "completed":
                    break
                status, failure = checkpoint()
                if failure:
                    reason = failure
                    break
                # Recheck support after digging. No bridge, jump or blind
                # control fallback is attempted on a failed path.
                post_floor = block((nx, y - 1, nz))
                if post_floor not in TUNNEL_SUPPORT:
                    reason = "support_changed"
                    blocker = {"pos": [nx, y - 1, nz], "block": post_floor, "relation": "support_changed"}
                    hint = f"挖掘后脚下支撑 { [nx, y - 1, nz] } 变为 {post_floor}，已停步。"
                    break
                check_time()
                bot.call("move_to", {"x": nx + 0.5, "y": y, "z": nz + 0.5, "range": 0.3,
                                     "timeout": 4000, "stop_on": ["hurt", "death"]})
                time.sleep(min(0.15, max(0.0, deadline - time.monotonic())))
                status, failure = checkpoint()
                if failure:
                    reason = failure
                    break
                actual = status["pos"]
                if abs(float(actual[1]) - y) > 0.25 or math.dist([float(actual[0]), float(actual[2])], [nx + 0.5, nz + 0.5]) > 0.6:
                    reason = "movement_not_confirmed"
                    blocker = {"pos": [nx, y, nz], "actual_pos": actual, "relation": "movement_not_confirmed"}
                    hint = f"已挖开前格但未能走入 {[nx, y, nz]}（当前 {actual}），可能撞墙角/实体挡路。"
                    break
                done += 1
                step_inventory = None
    except _TunnelDeadline:
        reason = "time_slice"
    except ApiError as exc:
        reason = "api_error"
        error = {"code": exc.code, "message": exc.message, **exc.context}
    if time.monotonic() >= deadline:
        # Final observations are work too; do not restart I/O after the cutoff.
        reason = "time_slice"
        after, final = before, last_status
    else:
        after = _inventory_counts(bot)
        final = bot.status() if time.monotonic() < deadline else last_status
        if time.monotonic() >= deadline:
            reason = "time_slice"
    result = {
        "ok": reason in {"completed", "ore_at_face"},
        "requires_replan": reason not in {"completed", "ore_at_face"},
        "direction": direction,
        "steps_requested": steps,
        "steps_done": done,
        "stop_reason": reason,
    }
    if blocker is not None:
        result["blocker"] = blocker
    if error is not None:
        result["last_error"] = error
    if hint is not None:
        result["hint"] = hint
    result.update({
        "ore_at_face": ore_faces,
        "pos_before": origin,
        "pos_after": final.get("pos"),
        "gained": _positive_inv_delta(before, after),
        "dug": dug,
        "inventory_after": after,
        "note": "仅 gained 是实际入包增量；挖掘数不是材料取得数。",
    })
    return result

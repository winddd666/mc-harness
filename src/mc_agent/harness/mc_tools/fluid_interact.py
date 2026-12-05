"""Safe fluid/bucket interaction helpers for McToolset.mc_interact."""

from __future__ import annotations

import json
import math
from typing import Any

import httpx

from mc_agent.errors import ApiError
from mc_agent.harness.mc_tools._base import is_passable_sight_block

BUCKET_ITEMS = frozenset({"bucket", "water_bucket", "lava_bucket"})
FLUID_BLOCKS = frozenset({"lava", "water", "flowing_lava", "flowing_water"})
LAVA_BLOCKS = frozenset({"lava", "flowing_lava"})

_UNSAFE_STAND_BLOCKS = frozenset({
    "lava", "flowing_lava", "water", "flowing_water",
    "fire", "soul_fire", "campfire", "soul_campfire",
    "magma_block", "cactus", "sweet_berry_bush", "wither_rose",
    "powder_snow", "cobweb",
})
_NON_SOLID_FLOOR_BLOCKS = frozenset({
    "air", "cave_air", "void_air", "unknown",
    "short_grass", "tall_grass", "fern", "large_fern", "dead_bush",
    "vine", "glow_lichen", "torch", "wall_torch", "soul_torch",
    "redstone_torch", "lever", "tripwire", "string", "snow",
    "sugar_cane", "kelp", "kelp_plant", "seagrass", "tall_seagrass",
}) | _UNSAFE_STAND_BLOCKS
_PASSABLE_STAND_BLOCKS = frozenset({
    "air", "cave_air", "void_air",
    "short_grass", "tall_grass", "fern", "large_fern", "dead_bush",
    "torch", "wall_torch", "soul_torch", "redstone_torch",
    "snow", "carpet", "rail", "powered_rail", "detector_rail",
    "activator_rail", "lever", "tripwire", "string", "vine",
    "glow_lichen", "wildflowers", "leaf_litter", "pink_petals",
})

_DIRECT_REACH_MAX = 4.3
_SAFE_APPROACH_MAX_HORIZ = 10.0
_SAFE_APPROACH_MAX_DY = 3.0


def _valid_pos(raw: Any) -> tuple[float, float, float] | None:
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        x, y, z = raw[:3]
        if all(type(v) in (int, float) and math.isfinite(v) for v in (x, y, z)):
            return float(x), float(y), float(z)
    return None


def _get_block_cached(
    bot: Any,
    x: int,
    y: int,
    z: int,
    cache: dict[tuple[int, int, int], str],
    *,
    budget: list[int] | None = None,
) -> str:
    key = (int(x), int(y), int(z))
    if key in cache:
        return cache[key]
    if budget is not None:
        if budget[0] <= 0:
            return "unknown"
        budget[0] -= 1
    try:
        blk = bot.call("get_block", {"pos": [key[0], key[1], key[2]]}, timeout_s=1.0)
        name = str((blk or {}).get("name") or "").removeprefix("minecraft:")
        name = name or "unknown"
    except (ApiError, httpx.HTTPError, TypeError, ValueError, RuntimeError):
        name = "unknown"
    cache[key] = name
    return name


def _ray_blocker_to_point(
    bot: Any,
    origin: tuple[float, float, float],
    target_block: tuple[int, int, int],
    aim: tuple[float, float, float],
    cache: dict[tuple[int, int, int], str],
    budget: list[int],
) -> dict[str, Any] | None:
    sx, sy, sz = origin[0], origin[1] + 1.62, origin[2]
    ex, ey, ez = aim
    dist = math.dist((sx, sy, sz), (ex, ey, ez))
    if dist < 0.8:
        return None
    bx, by, bz = math.floor(origin[0]), math.floor(origin[1]), math.floor(origin[2])
    skip = {(bx, by, bz), (bx, by + 1, bz), target_block}
    steps = max(2, int(math.ceil(dist * 3.0)))
    visited: set[tuple[int, int, int]] = set()
    for idx in range(1, steps):
        t = idx / steps
        cell = (
            math.floor(sx + (ex - sx) * t),
            math.floor(sy + (ey - sy) * t),
            math.floor(sz + (ez - sz) * t),
        )
        if cell in skip or cell in visited:
            continue
        visited.add(cell)
        bname = _get_block_cached(bot, cell[0], cell[1], cell[2], cache, budget=budget)
        if bname == "unknown":
            return None
        if bname in FLUID_BLOCKS:
            continue
        if not is_passable_sight_block(bname):
            return {"name": bname, "pos": [cell[0], cell[1], cell[2]]}
    return None


def block_ray_blocker(
    bot: Any,
    origin: tuple[float, float, float],
    target_block: tuple[int, int, int],
    cache: dict[tuple[int, int, int], str],
    *,
    budget: list[int] | None = None,
) -> dict[str, Any] | None:
    """Return a solid blocker dict if both center and top-face rays are occluded."""
    tx, ty, tz = target_block
    rem = budget if budget is not None else [24]
    first = _ray_blocker_to_point(bot, origin, target_block, (tx + 0.5, ty + 0.5, tz + 0.5), cache, rem)
    if first is None:
        return None
    second = _ray_blocker_to_point(bot, origin, target_block, (tx + 0.5, ty + 0.9, tz + 0.5), cache, rem)
    return None if second is None else first


def _is_safe_stand_cell(
    bot: Any,
    sx: int,
    sy: int,
    sz: int,
    target_block: tuple[int, int, int],
    is_lava: bool,
    cache: dict[tuple[int, int, int], str],
    budget: list[int],
) -> bool:
    if (sx, sy, sz) == target_block or (sx, sy - 1, sz) == target_block:
        return False
    feet = _get_block_cached(bot, sx, sy, sz, cache, budget=budget)
    if feet not in _PASSABLE_STAND_BLOCKS:
        return False
    head = _get_block_cached(bot, sx, sy + 1, sz, cache, budget=budget)
    if head not in _PASSABLE_STAND_BLOCKS:
        return False
    floor = _get_block_cached(bot, sx, sy - 1, sz, cache, budget=budget)
    if floor in _NON_SOLID_FLOOR_BLOCKS:
        return False
    if is_lava:
        above = _get_block_cached(bot, sx, sy + 2, sz, cache, budget=budget)
        if above in LAVA_BLOCKS:
            return False
    stand_origin = (sx + 0.5, float(sy), sz + 0.5)
    eye_dist = math.dist(
        (stand_origin[0], stand_origin[1] + 1.62, stand_origin[2]),
        (target_block[0] + 0.5, target_block[1] + 0.5, target_block[2] + 0.5),
    )
    if eye_dist > 4.2:
        return False
    return block_ray_blocker(bot, stand_origin, target_block, cache, budget=budget) is None


def find_safe_fluid_stands(
    bot: Any,
    origin: tuple[float, float, float],
    target_block: tuple[int, int, int],
    *,
    is_lava: bool,
    geofence: Any = None,
    cache: dict[tuple[int, int, int], str],
) -> list[tuple[int, int, int]]:
    """Find nearby dry, solid, unobstructed shore cells to scoop a fluid safely."""
    tx, ty, tz = target_block
    raw_candidates: list[tuple[float, int, int, int]] = []
    for dy in (0, 1, -1):
        sy = ty + dy
        if abs(sy - origin[1]) > 3.5:
            continue
        for dx in range(-3, 4):
            for dz in range(-3, 4):
                if dx == 0 and dz == 0:
                    continue
                hd = math.hypot(dx, dz)
                if hd < 1.0 or hd > 3.3:
                    continue
                sx, sz = tx + dx, tz + dz
                if geofence is not None and geofence.check_point(sx + 0.5, sz + 0.5, action="mc_interact") is not None:
                    continue
                eye_d = math.dist((sx + 0.5, sy + 1.62, sz + 0.5), (tx + 0.5, ty + 0.5, tz + 0.5))
                if eye_d > 4.2:
                    continue
                bot_d = math.dist(origin, (sx + 0.5, float(sy), sz + 0.5))
                # Prefer close shore cells at y or y+1, with ~1.5-2.8m horizontal margin from lava.
                margin_pen = 0.6 if (is_lava and hd < 1.35) else 0.0
                level_pen = 0.8 if dy == -1 else 0.0
                score = bot_d + margin_pen + level_pen
                raw_candidates.append((score, sx, sy, sz))

    raw_candidates.sort(key=lambda row: row[0])
    budget = [48]
    safe: list[tuple[int, int, int]] = []
    for _, sx, sy, sz in raw_candidates:
        if budget[0] <= 4:
            break
        if _is_safe_stand_cell(bot, sx, sy, sz, target_block, is_lava, cache, budget):
            safe.append((sx, sy, sz))
            if len(safe) >= 3:
                break
    return safe


def _fetch_live_pos(tools: Any) -> tuple[float, float, float] | None:
    try:
        st = tools.bot.call("status", method="GET", timeout_s=1.0)
        if isinstance(st, dict) and _valid_pos(st.get("pos")) is not None:
            tools._update_status_cache(st)
            return _valid_pos(st.get("pos"))
    except Exception:
        pass
    cached = getattr(tools, "_last_status", None)
    if isinstance(cached, dict):
        pos = _valid_pos(cached.get("pos"))
        if pos is not None:
            return pos
    try:
        st = tools.bot.status()
        if isinstance(st, dict):
            tools._update_status_cache(st)
            return _valid_pos(st.get("pos"))
    except Exception:
        pass
    return None


def _check_empty_bucket_available(tools: Any) -> str | None:
    cached_inv = getattr(tools.bot, "_last_inventory", None)
    if not isinstance(cached_inv, dict):
        return None
    if _has_bucket_in_main(cached_inv):
        return None
    try:
        live_inv = tools.bot.inventory()
    except (ApiError, httpx.HTTPError, RuntimeError, ValueError):
        return None
    if not isinstance(live_inv, dict) or _has_bucket_in_main(live_inv):
        return None
    offhand = live_inv.get("offhand") if isinstance(live_inv.get("offhand"), dict) else None
    if str((offhand or {}).get("name") or "").removeprefix("minecraft:") == "bucket":
        return json.dumps(
            {
                "ok": False,
                "requires_replan": True,
                "error": {
                    "code": "bucket_in_offhand",
                    "message": "空铁桶 bucket 当前在副手(off-hand)，无法直接用于主手舀取流体。请先装备其他物品到 off-hand 腾出空桶再调 mc_interact。",
                },
            },
            ensure_ascii=False,
        )
    return json.dumps(
        {
            "ok": False,
            "requires_replan": True,
            "error": {
                "code": "missing_item",
                "item": "bucket",
                "message": "背包中没有空铁桶(bucket)，无法舀取流体。请先调用 mc_skill_craft_gear(item='bucket') 合成空桶。",
            },
        },
        ensure_ascii=False,
    )


def _has_bucket_in_main(inv: dict[str, Any]) -> bool:
    held = inv.get("held")
    if isinstance(held, dict) and str(held.get("name") or "").removeprefix("minecraft:") == "bucket":
        return True
    for row in inv.get("items") or []:
        if isinstance(row, dict) and str(row.get("name") or "").removeprefix("minecraft:") == "bucket":
            if int(row.get("count") or 0) > 0:
                return True
    return False


def _try_safe_shore_approach(
    tools: Any,
    origin: tuple[float, float, float],
    target_block: tuple[int, int, int],
    *,
    is_lava: bool,
    cache: dict[tuple[int, int, int], str],
) -> tuple[tuple[float, float, float] | None, bool]:
    stands = find_safe_fluid_stands(
        tools.bot,
        origin,
        target_block,
        is_lava=is_lava,
        geofence=getattr(tools, "geofence", None),
        cache=cache,
    )
    if not stands:
        return None, False
    tx, ty, tz = target_block
    for sx, sy, sz in stands[:2]:
        move_timeout, imminent = tools._clamp_tool_budget(4.5, max_s=4.5, min_s=2.0, reserve_s=3.0)
        if imminent:
            return None, True
        try:
            tools.bot.call(
                "move_to",
                {
                    "x": sx + 0.5,
                    "y": float(sy),
                    "z": sz + 0.5,
                    "range": 0.65,
                    "stop_on": ["hurt", "death"],
                },
                timeout_s=move_timeout,
            )
        except (ApiError, httpx.HTTPError, RuntimeError, ValueError):
            continue
        new_pos = _fetch_live_pos(tools)
        if new_pos is None:
            continue
        eye_dist = math.dist(
            (new_pos[0], new_pos[1] + 1.62, new_pos[2]),
            (tx + 0.5, ty + 0.5, tz + 0.5),
        )
        if eye_dist <= _DIRECT_REACH_MAX and block_ray_blocker(tools.bot, new_pos, target_block, cache) is None:
            return new_pos, True
    return None, True


def prepare_bucket_interact(
    tools: Any,
    x: int,
    y: int,
    z: int,
    item_name: str,
) -> tuple[str | None, dict[str, Any]]:
    """Pre-check bucket block interaction and safely approach shore if needed.

    Returns `(early_error_json, context_dict)`. When `early_error_json` is not None,
    `mc_interact` should return it directly without calling `/interact`.
    """
    ctx: dict[str, Any] = {"target": [x, y, z], "item": item_name}
    block_cache: dict[tuple[int, int, int], str] = {}
    bname = ""
    level_int: int | None = None
    try:
        blk = tools.bot.call("get_block", {"pos": [x, y, z]}, timeout_s=2.0)
        if isinstance(blk, dict):
            bname = str(blk.get("name") or "").removeprefix("minecraft:")
            if bname:
                block_cache[(x, y, z)] = bname
            level = (blk.get("properties") or {}).get("level")
            if bname in FLUID_BLOCKS and level is not None:
                level_int = int(level)
                if level_int > 0:
                    return (
                        json.dumps(
                            {
                                "ok": False,
                                "requires_replan": True,
                                "error": {
                                    "code": "interact_flowing_fluid",
                                    "target": [x, y, z],
                                    "block": bname,
                                    "level": level_int,
                                    "message": (
                                        f"目标 {bname} 是流动流体(level={level_int})，桶只能舀源头(level=0)。"
                                        "请沿流体上游/中心寻找源头，或先用方块封堵流向；不要对同一格重复右键。"
                                    ),
                                },
                            },
                            ensure_ascii=False,
                        ),
                        ctx,
                    )
    except (ApiError, httpx.HTTPError, TypeError, ValueError):
        pass

    ctx["block"] = bname
    ctx["level"] = level_int

    if item_name == "bucket":
        missing_err = _check_empty_bucket_available(tools)
        if missing_err is not None:
            return missing_err, ctx

    origin = _fetch_live_pos(tools)
    if origin is None:
        return None, ctx
    ctx["bot_pos"] = [round(origin[0], 2), round(origin[1], 2), round(origin[2], 2)]

    bot_x, bot_y, bot_z = origin
    dy = float(y) - bot_y
    abs_dy = abs(dy)
    eye_dist = math.dist((bot_x, bot_y + 1.62, bot_z), (x + 0.5, y + 0.5, z + 0.5))
    horiz_dist = math.hypot(x + 0.5 - bot_x, z + 0.5 - bot_z)

    # Vertical reach guard: eyes are at bot_y+1.62, so a block >=4.0m below feet is >=5.12m below eyes.
    if abs_dy >= 5.0 or (bot_y - float(y) >= 4.0):
        blocker = block_ray_blocker(tools.bot, origin, (x, y, z), block_cache) if bname in FLUID_BLOCKS else None
        steps_hint = max(2, int(round(abs_dy)))
        if dy < 0:
            block_note = (
                f"且视线被 {blocker['name']}@{blocker['pos']} 阻挡。"
                if blocker is not None
                else "眼睛无法直接触及。"
            )
            msg = (
                f"目标方块 y={y} 低于当前站位 y={bot_y:.1f}（相差 {abs_dy:.1f} 格），{block_note}"
                f"直接右键桶会触发 path_not_found/寻路卡死；请先用 mc_skill_staircase(vertical='down', steps={steps_hint}) "
                f"安全下探至 y≈{y + 1} 同层岸边（切勿原地 mc_move_to 省略 y 绕圈或垂直挖穿岩浆顶），再调 mc_interact。"
            )
        else:
            msg = (
                f"目标方块 y={y} 与当前高度 y={bot_y:.1f} 相差 {abs_dy:.1f} 格，"
                "直接右键桶会寻路卡死；请先用 mc_skill_staircase 移动到接近目标高度后再调 mc_interact。"
            )
        err_obj: dict[str, Any] = {
            "code": "out_of_reach_vertical",
            "target": [x, y, z],
            "bot_pos": ctx["bot_pos"],
            "dy": round(dy, 1),
            "message": msg,
        }
        if blocker is not None:
            err_obj["blocking_block"] = blocker
        return json.dumps({"ok": False, "requires_replan": True, "error": err_obj}, ensure_ascii=False), ctx

    is_fluid_source = bname in {"lava", "water"} and (level_int is None or level_int == 0)
    if item_name != "bucket" or not is_fluid_source:
        return None, ctx

    is_lava = bname in LAVA_BLOCKS
    blocker = block_ray_blocker(tools.bot, origin, (x, y, z), block_cache)
    if eye_dist <= _DIRECT_REACH_MAX and blocker is None:
        return None, ctx

    # Within local reach band: try stepping onto a verified dry, unobstructed shore cell.
    if abs_dy <= _SAFE_APPROACH_MAX_DY and horiz_dist <= _SAFE_APPROACH_MAX_HORIZ:
        new_pos, _ = _try_safe_shore_approach(
            tools,
            origin,
            (x, y, z),
            is_lava=is_lava,
            cache=block_cache,
        )
        if new_pos is not None:
            ctx["approached_pos"] = [round(new_pos[0], 2), round(new_pos[1], 2), round(new_pos[2], 2)]
            return None, ctx

    if blocker is not None:
        return (
            json.dumps(
                {
                    "ok": False,
                    "requires_replan": True,
                    "error": {
                        "code": "fluid_blocked_by_wall",
                        "target": [x, y, z],
                        "block": bname,
                        "bot_pos": ctx["bot_pos"],
                        "dy": round(dy, 1),
                        "eye_dist": round(eye_dist, 1),
                        "blocking_block": blocker,
                        "message": (
                            f"目标 {bname}@{[x, y, z]} 与当前站位之间被实心方块 {blocker['name']}@{blocker['pos']} 遮挡，"
                            "无法直接用桶舀取，也未找到可直接走到的同层无遮挡岸边。"
                            "请先安全挖开侧向通道或用 mc_skill_staircase 下到目标同层(y≈"
                            f"{y})后再舀，切勿在当前位置重复调 mc_interact。"
                        ),
                    },
                },
                ensure_ascii=False,
            ),
            ctx,
        )

    return (
        json.dumps(
            {
                "ok": False,
                "requires_replan": True,
                "error": {
                    "code": "fluid_out_of_reach",
                    "target": [x, y, z],
                    "block": bname,
                    "bot_pos": ctx["bot_pos"],
                    "dy": round(dy, 1),
                    "eye_dist": round(eye_dist, 1),
                    "message": (
                        f"目标 {bname}@{[x, y, z]} 距当前视线 {eye_dist:.1f}m（超过直接舀取距离 4.3m），"
                        "且周围未找到可直接抵达的安全干燥岸边格。请先移动到目标同层 2~3 格内的干燥岸边，"
                        "或换一个更易到达的露头源头后再调 mc_interact。"
                    ),
                },
            },
            ensure_ascii=False,
        ),
        ctx,
    )


def enrich_bucket_interact_error(
    raw: str,
    x: int | None,
    y: int | None,
    z: int | None,
    item_name: str,
    ctx: dict[str, Any],
) -> str:
    """Enrich backend path_not_found/no_path errors on bucket interact with actionable guidance."""
    if item_name not in BUCKET_ITEMS or x is None or y is None or z is None:
        return raw
    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(parsed, dict) or parsed.get("ok") is not False:
        return raw
    err = parsed.get("error")
    if not isinstance(err, dict):
        return raw
    code = str(err.get("code") or "")
    if code not in {"path_not_found", "no_path"}:
        return raw
    parsed["requires_replan"] = True
    err["kb_hint"] = (
        f"用 {item_name} 对 {[x, y, z]} 交互时服务端寻路失败（流体格不可站立或存在高度差/墙体阻隔）。"
        f"切勿在当前站位重复调 mc_interact，也不要用省略 y 的 mc_move_to 绕回地表；"
        f"请先安全移动到目标同层(y≈{y}) 2~3 格内无遮挡干燥岸边，或换一个露头源头后再试。"
    )
    if ctx.get("bot_pos"):
        err.setdefault("bot_pos", ctx["bot_pos"])
    return json.dumps(parsed, ensure_ascii=False)

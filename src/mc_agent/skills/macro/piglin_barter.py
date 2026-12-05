"""Piglin bartering macro skill (`mc_skill_barter_piglin`).

Safely ensures gold armor is worn, approaches a nearby adult Piglin (never Piglin Brute
or Zombified Piglin), drops gold ingots one by one, waits for barter drops, and collects
loot (crying_obsidian, ender_pearl, obsidian, fire_resistance potion, etc.).
"""

from __future__ import annotations

import math
import time
from typing import Any

_GOLD_ARMOR_SLOTS: tuple[tuple[str, str], ...] = (
    ("golden_boots", "feet"),
    ("golden_helmet", "head"),
    ("golden_chestplate", "torso"),
    ("golden_leggings", "legs"),
)
_GOLD_ARMOR_NAMES: frozenset[str] = frozenset(k for k, _ in _GOLD_ARMOR_SLOTS)


def _inv_counts(bot: Any) -> dict[str, int]:
    inv = bot.inventory()
    out: dict[str, int] = {}
    for row in (inv.get("items") if isinstance(inv, dict) else inv) or []:
        if isinstance(row, dict) and row.get("name"):
            name = str(row["name"]).removeprefix("minecraft:")
            out[name] = out.get(name, 0) + int(row.get("count", 0) or 0)
    return out


def _has_gold_armor_worn(status: dict[str, Any]) -> bool:
    eq = status.get("equipment") or status.get("armor") or {}
    if isinstance(eq, dict):
        for val in eq.values():
            name = str(val.get("name") if isinstance(val, dict) else val or "").removeprefix("minecraft:")
            if name in _GOLD_ARMOR_NAMES:
                return True
    elif isinstance(eq, list):
        for val in eq:
            name = str(val.get("name") if isinstance(val, dict) else val or "").removeprefix("minecraft:")
            if name in _GOLD_ARMOR_NAMES:
                return True
    return False


def barter_with_piglin(
    bot: Any,
    skills: Any,
    *,
    gold_count: int = 4,
    radius: int = 24,
    max_duration_s: float = 45.0,
) -> dict[str, Any]:
    """Trade up to `gold_count` gold ingots with the nearest adult Piglin and collect drops."""
    want = max(1, min(12, int(gold_count)))
    deadline = time.monotonic() + max(12.0, float(max_duration_s))

    st = bot.status()
    if st.get("alive") is False:
        return {"ok": False, "error": "bot_dead", "message": "当前已死亡，无法交易。"}

    before_counts = _inv_counts(bot)
    # 1) Ensure gold armor is equipped so Piglins stay neutral.
    if not _has_gold_armor_worn(st):
        equipped_gold = False
        for item, slot in _GOLD_ARMOR_SLOTS:
            if before_counts.get(item, 0) >= 1:
                try:
                    bot.call("equip", {"item": item, "slot": slot}, timeout_s=4.0)
                    equipped_gold = True
                    break
                except Exception:
                    continue
        if not equipped_gold:
            return {
                "ok": False,
                "error": "missing_gold_armor",
                "message": "与猪灵交易前必须先穿戴至少一件金甲（推荐先用 4 金锭合成 golden_boots），否则猪灵会主动攻击！",
            }

    avail_gold = before_counts.get("gold_ingot", 0)
    if avail_gold < 1:
        return {"ok": False, "error": "missing_gold_ingot", "message": "背包缺少 gold_ingot，无法与猪灵交易。"}
    want = min(want, avail_gold)

    # 2) Find nearest safe adult Piglin (avoid Piglin Brute proximity).
    ents = (bot.call("get_entities", {"radius": radius}).get("entities") or [])
    brutes = [
        e for e in ents
        if str(e.get("name") or "").removeprefix("minecraft:") == "piglin_brute"
        and isinstance(e.get("dist"), (int, float)) and float(e["dist"]) <= 12.0
    ]
    if brutes:
        return {
            "ok": False,
            "error": "piglin_brute_nearby",
            "message": f"附近 {brutes[0].get('dist')}m 内有猪灵蛮兵（无视金甲），请先远离或清理后再交易。",
        }
    piglins = [
        e for e in ents
        if str(e.get("name") or "").removeprefix("minecraft:") == "piglin"
        and isinstance(e.get("id"), int)
    ]
    if not piglins:
        return {"ok": False, "error": "no_piglin_nearby", "message": f"{radius}m 内未发现成年猪灵。"}
    piglins.sort(key=lambda e: float(e.get("dist", 999.0)))
    target = piglins[0]
    pid = int(target["id"])
    t_pos = target.get("pos")

    # 3) Move to safe bartering range (3.5-4.5m).
    if isinstance(t_pos, (list, tuple)) and len(t_pos) >= 3 and float(target.get("dist", 99.0)) > 5.0:
        try:
            bot.call(
                "move_to",
                {"x": float(t_pos[0]), "z": float(t_pos[2]), "range": 4.0, "allow_partial": True, "timeout": 8000, "stop_on": ["hurt", "death"]},
                timeout_s=9.0,
            )
        except Exception:
            pass

    traded = 0
    stop_reason = "completed"
    for _ in range(want):
        if time.monotonic() >= deadline - 7.0:
            stop_reason = "time_budget"
            break
        cur = bot.status()
        if cur.get("alive") is False or cur.get("in_lava"):
            stop_reason = "interrupted_danger"
            break
        hp_before = float(cur.get("health") or 20.0)
        try:
            bot.call("look", {"entity_id": pid}, timeout_s=2.0)
            drop_res = bot.call("drop", {"item": "gold_ingot", "count": 1}, timeout_s=3.0)
            if isinstance(drop_res, dict) and drop_res.get("ok") is False:
                stop_reason = "drop_failed"
                break
            traded += 1
        except Exception:
            stop_reason = "drop_error"
            break
        # Piglin inspects gold for ~6 seconds before tossing loot.
        wait_until = min(deadline - 2.0, time.monotonic() + 6.5)
        while time.monotonic() < wait_until:
            time.sleep(min(1.0, max(0.1, wait_until - time.monotonic())))
            st_mid = bot.status()
            if st_mid.get("alive") is False or float(st_mid.get("health") or 20.0) < hp_before - 1.5:
                stop_reason = "hurt_during_barter"
                break
        if stop_reason == "hurt_during_barter":
            break
        if skills is not None and hasattr(skills, "collect_drops"):
            try:
                skills.collect_drops(radius=8, max_pickups=6, max_duration_s=4.0)
            except Exception:
                pass

    after_counts = _inv_counts(bot)
    gained = {
        k: after_counts[k] - before_counts.get(k, 0)
        for k in after_counts
        if after_counts[k] > before_counts.get(k, 0)
    }
    return {
        "ok": traded > 0,
        "piglin_id": pid,
        "bartered_gold": traded,
        "gained": gained,
        "stop_reason": stop_reason,
    }

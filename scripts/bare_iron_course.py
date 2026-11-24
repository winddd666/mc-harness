"""Inventory, crafting, and equipment recovery guidance for bare lessons."""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Callable
from typing import Any


SURFACE_PREP_Y = 52
SHINY_GEAR = "minecraft:story/shiny_gear"


def _install_bare_drop_recovery_guidance(scene_bot: Any) -> None:
    """Expose verified pickup and inventory tools to the bare recovery course."""
    from mc_agent.harness import curriculum

    select_next_target = curriculum.select_next_target

    def select_with_recovery_tools(bot: Any, **kwargs: Any):
        target, frontier = select_next_target(bot, **kwargs)
        if bot is not scene_bot or target.key != "recover_death_drop":
            return target, frontier
        task = target.task + (
            "临近掉落物后先用 mc_inventory 记下持有量，"
            "再用 mc_get_entities(types=['item'], radius=6) 核对仍在地面的镐、盾或铁料。"
            "确认有安全近路时，按所见物品名定向拾取，例如 mc_skill_collect_drops(radius=6, item_types=['stone_pickaxe'])。"
            "掉落坐标用于定位实体和接近拾取。遇高差、隔墙、水或近敌且无安全路线时结束回收。"
            "回收后再用 mc_inventory 核对装备或材料是否实际入包。"
        )
        tools = tuple(dict.fromkeys((*target.extra_tools, "mc_skill_collect_drops", "mc_inventory")))
        return dataclasses.replace(target, task=task, extra_tools=tools), frontier

    curriculum.select_next_target = select_with_recovery_tools


def _read_observation(toolset: Any, endpoint: str, body: dict[str, Any] | None = None) -> dict[str, Any] | None:
    timeout_s, imminent = toolset._clamp_tool_budget(2.0, max_s=2.0, min_s=0.0)
    if imminent:
        return None
    try:
        result = toolset.bot.call(
            endpoint, body=body, method="POST" if body is not None else "GET",
            timeout_s=timeout_s, allow_reauth=False,
        )
    except Exception:
        return None
    return result if isinstance(result, dict) and result.get("ready") is not False else None


def _nearby_furnace(toolset: Any, origin: list[float] | tuple[float, ...]) -> bool:
    scan = _read_observation(toolset, "find_blocks", {"radius": 4, "types": ["furnace"], "limit": 6})
    blocks = (scan or {}).get("blocks")
    if not isinstance(blocks, list):
        return False
    for block in blocks:
        if not isinstance(block, dict) or str(block.get("name") or "").removeprefix("minecraft:") != "furnace":
            continue
        pos = block.get("pos")
        if (
            isinstance(pos, (list, tuple)) and len(pos) >= 3
            and all(type(value) in (int, float) and math.isfinite(value) for value in pos[:3])
            and abs(pos[1] - origin[1]) <= 1.0
            and math.dist(origin[:3], (pos[0] + 0.5, pos[1], pos[2] + 0.5)) <= 4.0
        ):
            return True
    return False


def _iron_descent_supply_gap(
    toolset: Any, counts: dict[str, int], target_y: int | None, *, smelt_only: bool, smelt_count: int,
) -> tuple[int, bool]:
    """Check station materials and first-pick fuel before beginning a deep shaft."""
    from mc_agent.kb import normalize_dimension
    from mc_agent.skills.ensure import effective_item_count

    if target_y is not None and target_y >= SURFACE_PREP_Y:
        return 0, False
    if smelt_only and counts.get("furnace", 0):
        return 0, False
    table_planks = 0 if counts.get("crafting_table") else 4
    stick_planks = 0 if smelt_only or counts.get("stick", 0) >= 2 else 2
    plank_stock = effective_item_count("any_planks", counts) + 4 * effective_item_count("any_log", counts)
    missing = max(0, table_planks + stick_planks - plank_stock)
    missing_fuel = False
    if smelt_count > 0:
        fuel, convertible_log, _ = toolset.skills._plan_sync_smelt_fuel(counts, "raw_iron", smelt_count, None)
        missing_fuel = fuel[0] is None and convertible_log is None
    if not (missing or missing_fuel):
        return 0, False
    status = _read_observation(toolset, "status")
    if (
        status is None or status.get("ready") is not True or status.get("alive") is False
        or not status.get("dimension") or normalize_dimension(status["dimension"]) != "overworld"
        or status.get("on_ground") is not True or status.get("in_water") or status.get("in_lava")
    ):
        return 0, False
    pos = status.get("pos")
    if (
        not isinstance(pos, (list, tuple)) or len(pos) < 3
        or not all(type(value) in (int, float) and math.isfinite(value) for value in pos[:3])
        or pos[1] < SURFACE_PREP_Y
    ):
        return 0, False
    return (0 if smelt_only and _nearby_furnace(toolset, pos) else missing), missing_fuel


def _bare_iron_dfs_budget(
    toolset: Any, goal_count: int, target_y: int | None = None, *, smelt_only: bool = False,
) -> int | str:
    """Check the materials for the active bare iron lesson before iron exploration."""
    from mc_agent.skills import total_owned_counts

    try:
        inv = toolset.bot.inventory()
        counts = total_owned_counts(inv) if isinstance(inv.get("items"), list) and inv.get("ready") is not False else None
    except Exception:
        counts = None
    if counts is None:
        code = "iron_bootstrap_inventory_unavailable"
        message = "暂未读到可靠背包，先用 mc_inventory 核对铁锭、铁块与粗铁，再按当前目标安排采掘。"
    else:
        iron_ingot, iron_block, raw_iron = (counts.get(item, 0) for item in ("iron_ingot", "iron_block", "raw_iron"))
        required_iron = 1 if smelt_only else 3
        deficit = required_iron - iron_ingot - raw_iron - 9 * iron_block
        if not smelt_only and counts.get("iron_pickaxe", 0):
            code = "iron_bootstrap_pickaxe_owned"
            message = "实包已有铁镐。核对手持与铁器进度。"
        elif deficit > 0:
            smelt_count = 0 if smelt_only else required_iron - iron_ingot - 9 * iron_block
            missing, missing_fuel = _iron_descent_supply_gap(
                toolset, counts, target_y, smelt_only=smelt_only, smelt_count=smelt_count,
            )
            if not (missing or missing_fuel):
                return goal_count if smelt_only else max(1, min(int(goal_count), deficit))
            code = "iron_bootstrap_missing_station_supplies"
            if not missing:
                code = "iron_bootstrap_missing_smelting_fuel"
                message = (
                    f"首把铁镐预计还需烧 {smelt_count} 份粗铁，实包余料不足。"
                    "开深井前保留台料和两根木棍，先补一块煤或木炭，或补足可作燃料的余木。"
                    "附近有已确认的成品可先从原炉取出，地表露铁可就近采入。"
                )
            elif smelt_only:
                message = (
                    f"开深井前还缺 {missing} 块可用木板做工作台。先补木并带上台料或便携熔炉，"
                    "也可利用附近已确认的同层熔炉。带燃料或沿安全通路补煤；地表露铁可先就近采入。"
                )
            else:
                message = (
                    f"首把铁镐的工作台和两根木棍还缺 {missing} 块可用木板。"
                    "先在地表补木，带上工作台或保留台料和棍，再往下探。"
                    "备好便携熔炉，或用可用镐采 8 圆石配工作台制炉。"
                    "地表有露铁时可先就近采入。"
                )
        elif smelt_only:
            code = "iron_smelt_materials_ready"
            if iron_ingot:
                message = "实包已有铁锭，先核对熔铁成就。"
            elif iron_block:
                message = "实包已有铁块，先拆成铁锭并核对熔铁成就。"
            else:
                message = "实包已有粗铁。优先从安全炉位收已炼铁锭，或熔炼一份并取出。缺炉或燃料时先准备好再继续。"
        else:
            code = "iron_bootstrap_materials_ready"
            message = (
                "首把铁镐的铁料已齐。若站位不安全，沿已知通路撤回。"
                "在安全位置先收已起炉的铁锭，或拆铁块/熔炼缺的铁锭；实包够三锭就合成并验证铁镐。"
            )
    return json.dumps({
        "ok": False, "requires_replan": True, "gained": {}, "stop_reason": code,
        "error": {"code": code, "message": message},
    }, ensure_ascii=False)


def _guard_bare_iron_crafting(toolset: Any, craft: Callable[..., str]) -> Callable[..., str]:
    from mc_agent.kb import resolve_item_alias
    from mc_agent.kb.data_1_21_11 import BARE_IRON_STICK_RESERVE_HINT
    from mc_agent.skills import total_owned_counts
    from mc_agent.skills.mining._base import _pickaxe_inventory_summary

    def reserve_sticks(count: int) -> bool:
        try:
            inv = _read_observation(toolset, "inventory")
            if inv is None or not isinstance(inv.get("items"), list):
                return False
            counts = total_owned_counts(inv)
            iron = counts.get("iron_ingot", 0) + counts.get("raw_iron", 0) + 9 * counts.get("iron_block", 0)
            sticks_after = counts.get("stick", 0) - 2 * max(1, min(64, int(count)))
            iron_ready = iron >= 3 and not counts.get("iron_pickaxe")
            return iron_ready and sticks_after < 2 and _pickaxe_inventory_summary(inv)[1] >= 2
        except Exception:
            return False

    def guarded(item: str, count: int = 1, **kwargs: Any) -> str:
        if resolve_item_alias(item) == "stone_pickaxe" and reserve_sticks(count):
            return json.dumps({
                "ok": False, "requires_replan": True,
                "error": {"code": "first_iron_pickaxe_sticks_reserved", "message": BARE_IRON_STICK_RESERVE_HINT},
            }, ensure_ascii=False)
        return craft(item=item, count=count, **kwargs)

    return guarded


def _install_bare_diamond_guard(toolset: Any) -> None:
    """Reserve the first four diamonds for boots during the bare course."""
    from mc_agent.harness import agent as actor
    from mc_agent.harness import curriculum as cur
    from mc_agent.kb import normalize_dimension
    from mc_agent.skills import total_owned_counts
    from mc_agent.skills.ensure import effective_item_count

    playbook = cur.CURRICULUM_PLAYBOOKS[SHINY_GEAR]
    boots_first = (
        "开集及每次钻石 DFS 后用 mc_inventory 核对散钻。已带钻石靴就先在安全位置用 "
        "mc_equip(item='diamond_boots', slot='feet') 穿上。包中够 4 钻时先在安全处用 "
        "mc_skill_craft_gear(item='diamond_boots', equip_slot='feet')，复核脚槽和成就。"
        "缺工作台时在安全位置用现有木板合成工作台，或沿已确认通道返回可用工作台。"
    )
    boots_handoff = (
        "已确认四钻入包。站位安全时，先就地用 mc_skill_craft_gear(item='diamond_boots', equip_slot='feet')，"
        "再核对脚部和进度。附近无安全台位或需要脱险时，沿已确认通道撤离。"
    )
    task = (
        boots_first
        + "钻石靴尚未完成且散钻不足 4 颗时，确认手持铁镐或更高等级镐。补矿使用 "
          "mc_skill_mine_dfs(action='explore', target='diamond', target_y=-54, max_duration_s=90)，"
          "goal_count 填 4 减实包散钻数。下潜和探巷都沿相邻 DFS 切片继续，撤离时走已确认的干燥路线。"
          "确认穿靴成就后，按主控允许的 150 秒窗口在同井顺采至多 5 颗。"
    )
    cur.CURRICULUM_PLAYBOOKS[SHINY_GEAR] = dataclasses.replace(
        playbook, task=task, post_ensure_task=task,
        extra_tools=tuple(dict.fromkeys((*playbook.extra_tools, "mc_inventory", "mc_equip", "mc_craft", "mc_advancements"))),
    )
    run_agent = actor.run_mc_agent

    def replan(code: str, message: str, *, requires_replan: bool = True, **details: Any) -> str:
        return json.dumps({
            "ok": False, "requires_replan": requires_replan, "gained": {}, "stop_reason": code,
            "error": {"code": code, "message": message}, **details,
        }, ensure_ascii=False)

    def read_observation(path: str, *, method: str, body: dict[str, Any] | None = None) -> dict[str, Any] | str | None:
        timeout_s, imminent = toolset._clamp_tool_budget(2.0, max_s=2.0, min_s=0.0)
        if imminent:
            return replan(
                "episode_deadline_imminent", "本集剩余时间不足以核对钻石装备。请结束本集。",
                requires_replan=False,
            )
        try:
            result = toolset.bot.call(path, body, method=method, timeout_s=timeout_s, allow_reauth=False)
        except Exception:
            return None
        return result if isinstance(result, dict) and result.get("ready") is not False else None

    def read_boots_progress() -> bool | str | None:
        progress = read_observation("advancements", method="POST", body={"status": "completed", "include_recipes": False})
        if isinstance(progress, str):
            return progress
        completed = progress.get("advancements") if isinstance(progress, dict) else None
        if not isinstance(completed, list):
            return None
        return any(
            isinstance(row, dict) and row.get("status") == "completed"
            and row.get("id") in (SHINY_GEAR, "story/shiny_gear") for row in completed
        )

    def run_with_diamond_guard(*args: Any, **kwargs: Any) -> dict:
        if kwargs.get("toolset") is not toolset or kwargs.get("target_advancement") != SHINY_GEAR:
            return run_agent(*args, **kwargs)
        mine_dfs = toolset.mc_skill_mine_dfs
        boots_verified = False
        retreat_advised = False

        def can_suggest_local_crafting(counts: dict[str, int], has_boots: bool) -> bool:
            wood = effective_item_count("any_planks", counts) + 4 * effective_item_count("any_log", counts)
            if not (has_boots or counts.get("crafting_table", 0) or wood >= 4):
                return False
            status = read_observation("status", method="GET")
            health = status.get("health") if isinstance(status, dict) else None
            return (
                isinstance(status, dict) and status.get("ready") is True and status.get("alive") is True
                and bool(status.get("dimension")) and normalize_dimension(status["dimension"]) == "overworld"
                and status.get("on_ground") is True and type(health) in (int, float) and health > 10
                and not any(status.get(key) for key in ("in_water", "in_lava", "submerged", "on_fire", "nearest_hostile", "busy"))
            )

        def guarded_diamond_dfs(
            target: str = "iron", goal_count: int = 6, target_y: int | None = None,
            action: str = "explore", max_duration_s: float = 32.0,
        ) -> str:
            nonlocal boots_verified, retreat_advised
            ore = str(target or "").strip().lower().removeprefix("minecraft:")
            mode = str(action or "").strip().lower()
            diamond_explore = mode == "explore" and ore in {"diamond", "diamond_ore", "deepslate_diamond_ore"}
            first_retreat = mode == "return_collar" and not retreat_advised
            if not boots_verified and (diamond_explore or first_retreat):
                inventory = read_observation("inventory", method="GET")
                if diamond_explore and isinstance(inventory, str):
                    return inventory
                try:
                    counts = total_owned_counts(inventory) if isinstance(inventory, dict) and isinstance(inventory.get("items"), list) else None
                except (TypeError, ValueError, OverflowError):
                    counts = None
                if counts is None and diamond_explore:
                    return replan(
                        "shiny_gear_inventory_unavailable",
                        "未能确认当前钻石数量。先复查背包，再决定补矿或穿靴；需要脱险时沿已确认通道撤离。",
                    )
                diamonds = (counts or {}).get("diamond", 0)
                has_boots = (counts or {}).get("diamond_boots", 0) > 0
                if diamond_explore and diamonds < 4 and not has_boots:
                    goal_count = max(1, min(int(goal_count), 4 - diamonds))
                elif diamonds >= 4 or has_boots:
                    progress = read_boots_progress()
                    if diamond_explore and isinstance(progress, str):
                        return progress
                    boots_verified = progress is True
                    if not boots_verified and diamond_explore:
                        return replan("shiny_gear_boots_pending", boots_first, diamond_count=diamonds, boots_owned=has_boots)
                    if progress is False and can_suggest_local_crafting(counts or {}, has_boots):
                        retreat_advised = True
                        return json.dumps({
                            "action": "return_collar", "skipped": True, "collar_reached": False,
                            "requires_replan": True, "stop_reason": "shiny_gear_local_crafting_first",
                            "message": boots_first if has_boots else boots_handoff,
                            "diamond_count": diamonds, "boots_owned": has_boots,
                        }, ensure_ascii=False)
            raw = mine_dfs(target=target, goal_count=goal_count, target_y=target_y, action=action, max_duration_s=max_duration_s)
            if diamond_explore and not boots_verified:
                try:
                    receipt = json.loads(raw)
                except (TypeError, ValueError):
                    return raw
                confirmed = receipt.get("target_inventory_count") if isinstance(receipt, dict) else None
                if type(confirmed) is int and confirmed >= 4 and receipt.get("ok") is True:
                    progress = read_boots_progress()
                    boots_verified = progress is True
                    if progress is False:
                        receipt["message"] = (boots_handoff + " " + str(receipt.get("message") or "")).strip()
                        return json.dumps({"message": receipt["message"], **receipt}, ensure_ascii=False)
            return raw

        toolset.mc_skill_mine_dfs = guarded_diamond_dfs
        try:
            return run_agent(*args, **kwargs)
        finally:
            toolset.mc_skill_mine_dfs = mine_dfs

    actor.run_mc_agent = run_with_diamond_guard

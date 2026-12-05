"""Stage 1 closure stash-chest and Stage 2 daytime village relocation helpers."""

from __future__ import annotations

import math
from typing import Any, Callable, Sequence

VILLAGE_POI_NAMES = frozenset({
    "bell", "hay_block", "lectern", "dirt_path", "composter", "fletching_table",
    "smoker", "blast_furnace", "cartography_table", "loom", "grindstone",
    "smithing_table", "stonecutter", "brewing_stand",
})
VALUABLE_STASH_ITEMS = frozenset({
    "diamond", "diamond_boots", "diamond_pickaxe", "diamond_sword", "netherite_pickaxe",
    "iron_ingot", "iron_pickaxe", "raw_iron", "iron_chestplate", "iron_leggings", "iron_helmet",
    "gold_ingot", "raw_gold", "emerald", "lapis_lazuli", "redstone",
})


_VILLAGE_MIN_SURFACE_Y = 50.0


def find_village_anchor(world_memory: Any) -> list[float] | None:
    """Return an overworld surface village anchor [x, y, z] (y >= 50) from WorldMemory habitats or POIs."""
    if world_memory is None:
        return None
    v_habs = (getattr(world_memory, "habitats", None) or {}).get(("overworld", "villager")) or []
    for cl in reversed(v_habs):
        pos = cl.get("pos") if isinstance(cl, dict) else None
        if isinstance(pos, (list, tuple)) and len(pos) >= 3 and float(pos[1]) >= _VILLAGE_MIN_SURFACE_Y:
            return [float(pos[0]), float(pos[1]), float(pos[2])]
    pois = getattr(world_memory, "pois", None) or {}
    for entry in reversed(list(pois.values())):
        if (
            getattr(entry, "dim", "") == "overworld"
            and getattr(entry, "name", "") in VILLAGE_POI_NAMES
            and len(getattr(entry, "pos", ())) >= 3
            and float(entry.pos[1]) >= _VILLAGE_MIN_SURFACE_Y
        ):
            return [float(entry.pos[0]), float(entry.pos[1]), float(entry.pos[2])]
    beds = [
        e for e in pois.values()
        if getattr(e, "dim", "") == "overworld"
        and str(getattr(e, "name", "")).endswith("_bed")
        and len(getattr(e, "pos", ())) >= 3
        and float(e.pos[1]) >= _VILLAGE_MIN_SURFACE_Y
    ]
    if len(beds) >= 2:
        b = beds[-1]
        return [float(b.pos[0]), float(b.pos[1]), float(b.pos[2])]
    return None


def has_overworld_stash(world_memory: Any) -> bool:
    """Return True once at least one overworld container has been recorded in WorldMemory."""
    if world_memory is None:
        return False
    containers = getattr(world_memory, "containers", None) or {}
    return any(str(k[0]).lower() == "overworld" for k in containers)


def has_overworld_barrel_stash(world_memory: Any) -> bool:
    """Return True once at least one overworld barrel has been recorded in WorldMemory."""
    if world_memory is None:
        return False
    containers = getattr(world_memory, "containers", None) or {}
    return any(
        len(k) >= 4 and str(k[0]).lower() == "overworld" and isinstance(rec, dict)
        and str(rec.get("block") or "").removeprefix("minecraft:") == "barrel"
        for k, rec in containers.items()
    )


def has_container_near(world_memory: Any, anchor: list[float], *, radius_m: float = 80.0) -> bool:
    """Return True if an overworld container is recorded within `radius_m` of `anchor`."""
    if world_memory is None or anchor is None:
        return False
    containers = getattr(world_memory, "containers", None) or {}
    for key in containers:
        if len(key) < 4 or str(key[0]).lower() != "overworld":
            continue
        if math.hypot(float(key[1]) - anchor[0], float(key[3]) - anchor[2]) <= radius_m:
            return True
    return False


def has_settled_barrel_near(world_memory: Any, anchor: Sequence[float] | None, *, radius_m: float = 80.0) -> bool:
    """Return True only if a crafted/placed barrel is recorded within `radius_m` of `anchor`."""
    return find_village_barrel(world_memory, anchor, radius_m=radius_m, barrel_only=True) is not None


def find_village_barrel(
    world_memory: Any, anchor: Sequence[float] | None, *, radius_m: float = 80.0, barrel_only: bool = False,
) -> list[int] | None:
    """Return `[x, y, z]` of a settled village barrel (or fallback container) within `radius_m` of `anchor`."""
    if world_memory is None or anchor is None:
        return None
    containers = getattr(world_memory, "containers", None) or {}
    fallback: list[int] | None = None
    for key, rec in containers.items():
        if len(key) < 4 or str(key[0]).lower() != "overworld" or int(key[2]) < 50 or not isinstance(rec, dict):
            continue
        if math.hypot(float(key[1]) - float(anchor[0]), float(key[3]) - float(anchor[2])) > radius_m:
            continue
        pos = [int(key[1]), int(key[2]), int(key[3])]
        if str(rec.get("block") or "").removeprefix("minecraft:") == "barrel":
            return pos
        if not barrel_only and fallback is None:
            fallback = pos
    return fallback


def has_village_bed_spawn(world_memory: Any, anchor: Sequence[float] | None, *, radius_m: float = 96.0) -> bool:
    """Return True if WorldMemory records an overworld bed respawn point near the village anchor."""
    if world_memory is None or anchor is None:
        return False
    bed = getattr(world_memory, "bed_spawn", None)
    if not isinstance(bed, dict) or str(bed.get("dim") or "").lower() != "overworld":
        return False
    pos = bed.get("pos")
    if not isinstance(pos, (list, tuple)) or len(pos) < 3:
        return False
    return math.hypot(float(pos[0]) - float(anchor[0]), float(pos[2]) - float(anchor[2])) <= radius_m


def _find_relocate_source(world_memory: Any, village_anchor: list[float]) -> tuple[list[int], dict[str, int]] | None:
    res = _find_relocate_source_with_block(world_memory, village_anchor)
    return (res[0], res[1]) if res is not None else None


def _find_relocate_source_with_block(
    world_memory: Any, village_anchor: list[float],
) -> tuple[list[int], dict[str, int], str] | None:
    containers = getattr(world_memory, "containers", None) or {}
    for key, rec in containers.items():
        if len(key) < 4 or str(key[0]).lower() != "overworld":
            continue
        if math.hypot(float(key[1]) - village_anchor[0], float(key[3]) - village_anchor[2]) < 80.0:
            continue
        items = (rec.get("items") if isinstance(rec, dict) else None) or {}
        valuables = {k: int(v) for k, v in items.items() if k in VALUABLE_STASH_ITEMS and int(v) > 0}
        src_tag = rec.get("source") if isinstance(rec, dict) else None
        has_diamond_asset = any(k in {"diamond", "diamond_boots", "diamond_pickaxe", "diamond_sword"} for k in valuables)
        if valuables and (has_diamond_asset or src_tag in {"deposit", "container_deposit", "stage1_stash"}):
            blk = str((rec.get("block") if isinstance(rec, dict) else None) or "barrel").removeprefix("minecraft:")
            return [int(key[1]), int(key[2]), int(key[3])], valuables, blk
    return None


def find_base_stash_container(world_memory: Any) -> tuple[list[int], str] | None:
    """Return `(pos, block_name)` for the unified overworld base container away from any village."""
    if world_memory is None:
        return None
    containers = getattr(world_memory, "containers", None) or {}
    v_anchor = find_village_anchor(world_memory)
    candidates: list[tuple[int, list[int], str]] = []
    for key, rec in containers.items():
        if len(key) < 4 or str(key[0]).lower() != "overworld" or int(key[2]) < 50 or not isinstance(rec, dict):
            continue
        pos = [int(key[1]), int(key[2]), int(key[3])]
        if v_anchor is not None and math.hypot(pos[0] - v_anchor[0], pos[2] - v_anchor[2]) < 80.0:
            continue
        blk = str(rec.get("block") or "chest").removeprefix("minecraft:")
        rank = 0 if (pos[1] >= 50 and blk == "barrel") else (1 if pos[1] >= 50 else 2)
        candidates.append((rank, pos, blk))
    if not candidates:
        return None
    candidates.sort(key=lambda row: row[0])
    _, best_pos, best_blk = candidates[0]
    return best_pos, best_blk


def has_stashed_diamond_pickaxe(world_memory: Any) -> bool:
    """Return True only when an overworld container in WorldMemory holds a diamond or netherite pickaxe."""
    if world_memory is None:
        return False
    containers = getattr(world_memory, "containers", None) or {}
    for key, rec in containers.items():
        if len(key) < 4 or str(key[0]).lower() != "overworld" or int(key[2]) < 50 or not isinstance(rec, dict):
            continue
        items = rec.get("items") or {}
        if isinstance(items, dict) and (
            int(items.get("diamond_pickaxe", 0) or 0) >= 1
            or int(items.get("netherite_pickaxe", 0) or 0) >= 1
        ):
            return True
    return False


def should_dispatch_stage1_diamond_pickaxe(
    *,
    cur_dim: str,
    leash_active: bool,
    world_memory: Any,
    completed: set[str],
    day2_village_pending: bool,
    is_dusk_or_night: bool,
    origin_pos: list[float] | None,
    counts: dict[str, int],
    is_cooled: Callable[[str], bool],
) -> bool:
    """Gate diamond pickaxe acquisition before Stage 1 stash closure and Stage 2 scouting."""
    if leash_active or cur_dim != "overworld" or world_memory is None:
        return False
    if has_stashed_diamond_pickaxe(world_memory) or is_cooled("stage1_diamond_pickaxe"):
        return False
    if not (day2_village_pending and "minecraft:story/shiny_gear" in completed):
        return False
    if counts.get("diamond_pickaxe", 0) >= 1 or counts.get("netherite_pickaxe", 0) >= 1:
        return False
    underground = origin_pos is not None and float(origin_pos[1]) < 52.0
    if is_dusk_or_night and not underground and counts.get("diamond", 0) < 3:
        return False
    return True


def build_stage1_diamond_pickaxe_target(origin_pos: list[float] | None, counts: dict[str, int]) -> Any:
    """Build Stage 1 graduation step to obtain a diamond pickaxe before stashing into the base barrel."""
    from .curriculum import CurriculumTarget

    diamonds = int(counts.get("diamond", 0) or 0)
    stick_equiv = (
        int(counts.get("stick", 0) or 0)
        + sum(int(v or 0) for k, v in counts.items() if k.endswith("_planks")) * 2
        + sum(int(v or 0) for k, v in counts.items() if k.endswith(("_log", "_stem"))) * 8
    )
    underground = origin_pos is not None and float(origin_pos[1]) < 52.0
    if diamonds >= 3:
        if stick_equiv < 2 and underground:
            body = (
                f"1) 你已有 diamond x{diamonds}（≥3），但当前在地下且木棍/木料不足（仅等效 {stick_equiv} 根木棍，严禁在地下无木原地反复调 craft_gear）；\n"
                "2) 立即调用 mc_skill_mine_dfs(action='return_collar') 或 climb_out 回到地表 -> 调 mc_skill_harvest_logs(target_logs=2) 补木料；\n"
                "3) 有 >=2 根木棍或木板后立即调用 mc_skill_craft_gear('diamond_pickaxe') 合出钻石镐。"
            )
            budget = "deep"
        elif stick_equiv < 2:
            body = (
                f"1) 你已有 diamond x{diamonds}（≥3），但缺木棍/木料（等效 {stick_equiv} 根木棍）：先调 mc_skill_harvest_logs(target_logs=2) 补木料；\n"
                "2) 立即调用 mc_skill_craft_gear('diamond_pickaxe') 合出钻石镐。"
            )
            budget = "short"
        else:
            body = (
                f"1) 你已穿戴钻石靴且背包已有 diamond x{diamonds}（≥3），立即直接调用 mc_skill_craft_gear('diamond_pickaxe') 合出钻石镐；\n"
                "2) 合出 diamond_pickaxe 即完成本目标，勿浪费铁镐耐久。"
            )
            budget = "short"
    else:
        need = max(1, 3 - diamonds)
        has_iron_pick = int(counts.get("iron_pickaxe", 0) or 0) >= 1
        iron_ingots = int(counts.get("iron_ingot", 0) or 0)
        raw_irons = int(counts.get("raw_iron", 0) or 0)
        wood_note = (
            " 若还缺木棍且包内无木板/原木，凑满钻石后调 return_collar / climb_out 回地表 mc_skill_harvest_logs(target_logs=2) 再合镐；"
            if stick_equiv < 2
            else ""
        )
        if not has_iron_pick and (iron_ingots + raw_irons) < 3:
            cur_y = float(origin_pos[1]) if origin_pos is not None else 64.0
            if cur_y < 10.0:
                climb_hint = (
                    "2) 你当前位于深层 y="
                    + str(int(cur_y))
                    + "，严禁直接调 mc_skill_mine_dfs(target_y=16)（会被 layer_switch_upward_refused 拒绝）！"
                    + "请先调 mc_skill_mine_dfs(action='return_collar') 或 mc_skill_staircase(vertical='up', steps=12) 爬升回 Y>=16（若无石镐或木料不足则先爬回地表补木/石镐），再采铁合出 iron_pickaxe；\n"
                )
            else:
                climb_hint = "2) 立即调用 mc_skill_mine_dfs(action='explore', target='iron', target_y=16, goal_count=4, max_duration_s=90) 采铁并熔炼后调用 mc_skill_craft_gear('iron_pickaxe') 合出铁镐；\n"
            body = (
                f"1) 你已穿戴钻石靴但当前背包没有 iron_pickaxe，且铁料不足（仅 iron_ingot x{iron_ingots} + raw_iron x{raw_irons} < 3，石镐无法挖钻石！严禁在无铁镐时调 mc_skill_mine_dfs(target='diamond')）；\n"
                + climb_hint
                + f"3) 拥有 iron_pickaxe 后再继续下探 Y=-54 补齐 {need} 颗 diamond 合出钻石镐。"
            )
        else:
            pick_prefix = ""
            if not has_iron_pick and iron_ingots >= 3:
                pick_prefix = f"0) 当前缺少 iron_pickaxe（石镐无法挖钻石），包内已有 iron_ingot x{iron_ingots}：先调用 mc_skill_craft_gear('iron_pickaxe')（缺木棍先补）合出铁镐再挖钻；\n"
            elif not has_iron_pick:
                need_smelt = max(1, 3 - iron_ingots)
                pick_prefix = (
                    f"0) 当前缺少 iron_pickaxe（石镐无法挖钻石），包内已有 iron_ingot x{iron_ingots} + raw_iron x{raw_irons}："
                    f"直接调 mc_skill_smelt(input_item='raw_iron', count={need_smelt}) 炼铁后调用 mc_skill_craft_gear('iron_pickaxe') 合出铁镐再挖钻；\n"
                )
            body = (
                pick_prefix
                + f"1) 你已穿戴钻石靴（75分），Stage 1 毕业还要求合出钻石镐并存入基地箱/桶（当前还缺 {need} 颗 diamond）；\n"
                + "2) 立即调用 mc_skill_mine_dfs(action='explore', target='diamond', target_y=-54, goal_count=3, max_duration_s=90) 下探或沿深层巷道采满至少 3 颗 diamond（仅用 action='explore'，勿传无效 action）；\n"
                + f"3) 凑满 3 颗 diamond 后{wood_note}立即调用 mc_skill_craft_gear('diamond_pickaxe') 合出钻石镐，合出即止，勿在地下久留。"
            )
        budget = "deep"
    return CurriculumTarget(
        key="stage1_diamond_pickaxe",
        title="Stage 1 收尾：备齐钻石镐再存桶毕业",
        points=0,
        tier=0,
        budget_class=budget,
        pre_ensure=(("any_planks", 4),) if (not underground and stick_equiv < 4) else (),
        extra_tools=(),
        advancement_id=None,
        task=(
            "[Stage 1 毕业硬前置：必须先持有至少 1 把 diamond_pickaxe 并存入基地箱/桶，之后才解锁 Stage 2 寻村]\n"
            + body
        ),
    )


def should_dispatch_stage1_stash(
    *,
    cur_dim: str,
    leash_active: bool,
    world_memory: Any,
    completed: set[str],
    has_iron_or_better: bool,
    day2_village_pending: bool,
    is_dusk_or_night: bool,
    counts: dict[str, int],
    armor_points_now: int,
    is_cooled: Callable[[str], bool],
) -> bool:
    """Gate the one-time pre-scout stash chest between Stage 1 mining and Stage 2 scouting."""
    if leash_active or cur_dim != "overworld" or world_memory is None or is_dusk_or_night:
        return False
    if has_stashed_diamond_pickaxe(world_memory) or is_cooled("stage1_stash_chest"):
        return False
    if not (day2_village_pending and "minecraft:story/shiny_gear" in completed):
        return False
    return counts.get("diamond_pickaxe", 0) >= 1 or counts.get("netherite_pickaxe", 0) >= 1


def stage1_layer_stash_surplus(bag_counts: dict[str, int], completed: set[str]) -> dict[str, int]:
    """Compute surplus backpack resources worth banking into the unified base barrel between Stage 1 layers."""
    if "minecraft:story/shiny_gear" not in completed and int(bag_counts.get("diamond", 0) or 0) >= 4:
        return {}
    if "minecraft:story/shiny_gear" in completed and (
        int(bag_counts.get("diamond_pickaxe", 0) or 0) >= 1
        or int(bag_counts.get("netherite_pickaxe", 0) or 0) >= 1
        or int(bag_counts.get("diamond", 0) or 0) >= 3
    ):
        return {}
    iron_reserve = 0 if int(bag_counts.get("shield", 0) or 0) >= 1 else 1
    raw_surplus = {
        "iron_pickaxe": max(0, int(bag_counts.get("iron_pickaxe", 0) or 0) - 1),
        "iron_ingot": max(0, int(bag_counts.get("iron_ingot", 0) or 0) - iron_reserve),
        "raw_iron": int(bag_counts.get("raw_iron", 0) or 0),
        "diamond": int(bag_counts.get("diamond", 0) or 0),
        "gold_ingot": int(bag_counts.get("gold_ingot", 0) or 0),
        "raw_gold": int(bag_counts.get("raw_gold", 0) or 0),
        "emerald": int(bag_counts.get("emerald", 0) or 0),
        "lapis_lazuli": int(bag_counts.get("lapis_lazuli", 0) or 0),
        "redstone": int(bag_counts.get("redstone", 0) or 0),
        "coal": max(0, int(bag_counts.get("coal", 0) or 0) - 16),
    }
    surplus = {k: v for k, v in raw_surplus.items() if v > 0}
    if (
        surplus.get("iron_pickaxe", 0) >= 1
        or (surplus.get("iron_ingot", 0) + surplus.get("raw_iron", 0)) >= 4
        or surplus.get("diamond", 0) >= 1
        or (surplus.get("gold_ingot", 0) + surplus.get("raw_gold", 0)) >= 4
        or surplus.get("emerald", 0) >= 1
    ):
        return surplus
    return {}


def should_dispatch_stage1_layer_stash(
    *,
    cur_dim: str,
    leash_active: bool,
    world_memory: Any,
    completed: set[str],
    day2_village_pending: bool,
    is_dusk_or_night: bool,
    origin_pos: list[float] | None,
    bag_counts: dict[str, int],
    is_cooled: Callable[[str], bool],
) -> bool:
    """Gate intermediate Stage 1 base-barrel checkpointing to prevent single-death full resets."""
    if leash_active or cur_dim != "overworld" or world_memory is None or is_dusk_or_night or not day2_village_pending:
        return False
    if has_stashed_diamond_pickaxe(world_memory) or is_cooled("stage1_layer_stash"):
        return False
    if "minecraft:story/iron_tools" not in completed:
        return False
    surplus = stage1_layer_stash_surplus(bag_counts, completed)
    if not surplus:
        return False
    cur_y = float(origin_pos[1]) if origin_pos is not None else 64.0
    if cur_y < 52.0 and bag_counts.get("iron_pickaxe", 0) < 1 and bag_counts.get("stone_pickaxe", 0) < 1:
        return False
    if cur_y < 52.0 and not (
        surplus.get("iron_pickaxe", 0) >= 2 or (surplus.get("iron_ingot", 0) + surplus.get("raw_iron", 0)) >= 12
    ):
        return False
    return True


def build_stage1_layer_stash_target(
    origin_pos: list[float] | None,
    bag_counts: dict[str, int],
    completed: set[str],
    world_memory: Any,
) -> Any:
    """Build intermediate Stage 1 task to bank layer surplus in the unified surface base barrel."""
    from .curriculum import CurriculumTarget

    surplus = stage1_layer_stash_surplus(bag_counts, completed)
    items_payload = [{"item": k, "count": v} for k, v in surplus.items()]
    summary = "、".join(f"{k} x{v}" for k, v in surplus.items()) or "富余矿产与备镐"
    underground = origin_pos is not None and float(origin_pos[1]) < 52.0
    climb_prefix = (
        "1) 你当前在地下，先调 mc_skill_mine_dfs(action='return_collar') 或 climb_out 回到地表/井口安全干地；"
        "若报 not_grounded / entered_fluid / missing_step_support，先调 mc_skill_unstick 或移 2~4 格到实体干地站稳，再换方向调 mc_skill_staircase(vertical='up', steps=16) 爬升至 Y>=55（严禁在 Y<50 地下提前放桶）；\n"
        if underground
        else "1) 你当前在地表安全区域；\n"
    )
    existing = find_base_stash_container(world_memory)
    if existing is not None and existing[0][1] >= 50:
        pos, blk = existing
        store_step = (
            f"2) 基地已有 {blk}@{pos}：走向该容器后直接调用 "
            f"mc_skill_container(action='put', block='{blk}', x={pos[0]}, y={pos[1]}, z={pos[2]}, items={items_payload}) 存入本层富余战利品（{summary}）；\n"
        )
    else:
        store_step = (
            "2) 基地尚无地表木桶：先调用 mc_skill_craft_gear('barrel') 并用 mc_place('barrel') 放在井口旁平稳干地，记住放置回执里的坐标 x, y, z；\n"
            f"   再调用 mc_skill_container(action='put', block='barrel', x=..., y=..., z=..., items={items_payload})（传入刚放置的坐标）存入本层富余战利品（{summary}）；\n"
        )
    return CurriculumTarget(
        key="stage1_layer_stash",
        title="Stage 1 分层回基地存桶：锁存富余矿产与备镐防死亡归零",
        points=0,
        tier=0,
        budget_class="deep" if underground else "short",
        pre_ensure=(),
        extra_tools=("mc_skill_container", "mc_place", "mc_skill_unstick"),
        advancement_id=None,
        task=(
            "[Stage 1 分层存箱留底：把每层已采富余矿产、备镐锁进唯一基地木桶防死亡归零，只带必要装备继续下层]\n"
            + climb_prefix
            + store_step
            + "3) **严禁把已穿戴护甲或主动采矿套全部存空**：身边务必保留 `1x iron_pickaxe + 1x stone_pickaxe + 剑 + shield + <=16 coal + 食物 + 火把 + 原木/圆石`；\n"
            + "4) 确认 mc_skill_container 返回 ok=true 即完成本层留底。"
        ),
    )


def should_dispatch_stage2_relocate(
    *,
    cur_dim: str,
    leash_active: bool,
    world_memory: Any,
    has_village_known: bool,
    is_dusk_or_night: bool,
    is_cooled: Callable[[str], bool],
) -> bool:
    """Gate daytime relocation of Stage 1 stash valuables to the settled village barrel."""
    if leash_active or cur_dim != "overworld" or is_dusk_or_night or not has_village_known or world_memory is None:
        return False
    if is_cooled("stage2_relocate_stash"):
        return False
    v_anchor = find_village_anchor(world_memory)
    if v_anchor is None or not has_village_bed_spawn(world_memory, v_anchor) or not has_container_near(world_memory, v_anchor, radius_m=80.0):
        return False
    return _find_relocate_source(world_memory, v_anchor) is not None


def build_stage1_stash_target(origin_pos: list[float] | None, counts: dict[str, int], world_memory: Any = None) -> Any:
    """Build the short Stage 1 closure task to lock diamond_pickaxe and valuables in base barrel."""
    from .curriculum import CurriculumTarget

    underground = origin_pos is not None and float(origin_pos[1]) < 52.0
    climb_prefix = (
        "1) 你当前在地下，先调 mc_skill_mine_dfs(action='return_collar') 或 climb_out 回到地表/井口安全干地；"
        "若报 not_grounded / entered_fluid / missing_step_support，先调 mc_skill_unstick 或移 2~4 格到实体干地站稳，再换方向调 mc_skill_staircase(vertical='up', steps=16) 爬升至 Y>=55（严禁在 Y<50 地下提前放桶）；\n"
        if underground
        else "1) 你当前在地表安全区域；\n"
    )
    kit_missing = []
    if counts.get("stone_pickaxe", 0) < 1:
        kit_missing.append("mc_skill_craft_gear('stone_pickaxe')")
    if counts.get("stone_sword", 0) < 1:
        kit_missing.append("mc_skill_craft_gear('stone_sword')")
    if counts.get("shield", 0) < 1 and counts.get("iron_ingot", 0) >= 1:
        kit_missing.append("mc_skill_craft_gear('shield')")
    kit_step = (
        f"2) **锁铁/钻镐前先补齐轻装**：先调用 {'、'.join(kit_missing)}，确保身上有 stone_sword + stone_pickaxe（有铁锭顺手合 shield）；\n"
        if kit_missing
        else "2) 身上轻装已就绪（保留 stone_sword + stone_pickaxe + shield）；\n"
    )
    stash_items = [
        f"{name} x{counts[name]}"
        for name in ("diamond_pickaxe", "netherite_pickaxe", "diamond", "iron_pickaxe", "iron_ingot", "raw_iron")
        if counts.get(name, 0) >= 1
    ]
    spare_hint = "、".join(stash_items) or "diamond_pickaxe x1 与其余散钻/铁锭/铁镐"
    existing = find_base_stash_container(world_memory)
    if existing is not None and existing[0][1] >= 50:
        pos, blk = existing
        deposit_steps = (
            f"3) **直接复用基地现有 {blk}@{pos}**（勿重复建新箱），靠近后调用 "
            f"mc_skill_container(action='put', block='{blk}', x={pos[0]}, y={pos[1]}, z={pos[2]}, items=[{{'item':'diamond_pickaxe','count':1}}, ...]) "
            f"将主背包高价值物品存入（优先：{spare_hint}；**绝对不要把已穿戴在脚上的 diamond_boots 传进 items，否则会因背包缺失而整批存桶失败**）；\n"
        )
    else:
        deposit_steps = (
            "3) 调用 mc_skill_craft_gear('barrel') 合出木桶并用 mc_place('barrel') 放在身边平稳干地，记住放置回执里的坐标 x, y, z（若改放 chest 则正上方 1 格必须为 air）；\n"
            + f"4) 调 mc_skill_container(action='put', block='barrel', x=..., y=..., z=..., items=[{{'item':'diamond_pickaxe','count':1}}, ...])（务必传入刚放置的坐标）将主背包高价值物品存入桶（优先：{spare_hint}；**绝对不要把已穿戴在脚上的 diamond_boots 传进 items，否则会因背包缺失而整批存桶失败**）；\n"
        )
    return CurriculumTarget(
        key="stage1_stash_chest",
        title="Stage 1 收尾：钻石镐与家当锁入基地木桶，轻装出发寻村",
        points=0,
        tier=0,
        budget_class="deep" if underground else "short",
        pre_ensure=(),
        extra_tools=("mc_skill_container", "mc_place", "mc_skill_unstick"),
        advancement_id=None,
        task=(
            "[Stage 1 毕业存底：钻石镐必须真正确认存入基地木桶/箱子才算 Stage 1 完成；之后仅带轻装寻村，定居村庄后再挑白天一次性搬家！]\n"
            + climb_prefix
            + kit_step
            + deposit_steps
            + "5) 存桶后身上**只保留轻装跑图必需品**（stone_sword + stone_pickaxe + shield + 食物 + 圆石 + 木头/木板 + 火把），确认 mc_skill_container 返回 ok=true 且箱内含 diamond_pickaxe 即完成毕业。"
        ),
    )


def collect_stage1_stash_candidates(
    *,
    cur_dim: str,
    leash_active: bool,
    world_memory: Any,
    completed: set[str],
    has_iron_or_better: bool,
    day2_village_pending: bool,
    is_dusk_or_night: bool,
    origin_pos: list[float] | None,
    bag_counts: dict[str, int],
    armor_points_now: int,
    is_cooled: Callable[[str], bool],
) -> list[tuple[tuple[int, int, int, str], Any]]:
    """Collect active Stage 1 diamond-pickaxe, graduation stash, and layer checkpoint candidates."""
    out: list[tuple[tuple[int, int, int, str], Any]] = []
    if should_dispatch_stage1_diamond_pickaxe(
        cur_dim=cur_dim, leash_active=leash_active, world_memory=world_memory, completed=completed,
        day2_village_pending=day2_village_pending, is_dusk_or_night=is_dusk_or_night,
        origin_pos=origin_pos, counts=bag_counts, is_cooled=is_cooled,
    ):
        out.append(((0, 0, -96, "stage1_diamond_pickaxe"), build_stage1_diamond_pickaxe_target(origin_pos, bag_counts)))
    if should_dispatch_stage1_stash(
        cur_dim=cur_dim, leash_active=leash_active, world_memory=world_memory, completed=completed,
        has_iron_or_better=has_iron_or_better, day2_village_pending=day2_village_pending,
        is_dusk_or_night=is_dusk_or_night, counts=bag_counts, armor_points_now=armor_points_now, is_cooled=is_cooled,
    ):
        out.append(((0, 0, -95, "stage1_stash_chest"), build_stage1_stash_target(origin_pos, bag_counts, world_memory=world_memory)))
    if (
        not leash_active and cur_dim == "overworld" and world_memory is not None and is_dusk_or_night
        and day2_village_pending and "minecraft:story/shiny_gear" in completed
        and not has_stashed_diamond_pickaxe(world_memory)
        and (bag_counts.get("diamond_pickaxe", 0) >= 1 or bag_counts.get("netherite_pickaxe", 0) >= 1)
        and origin_pos is not None and float(origin_pos[1]) < 48.0
    ):
        from .curriculum import CurriculumTarget

        out.append(((0, 0, -95, "stage1_night_hold_underground"), CurriculumTarget(
            key="stage1_night_hold_underground",
            title="Stage 1 夜间井下护镐待旦：封口守矿待天亮再存桶",
            points=0,
            tier=0,
            budget_class="short",
            pre_ensure=(),
            extra_tools=(),
            advancement_id=None,
            task=(
                "[夜间井下护镐待旦：你已持有 diamond_pickaxe，当前地表已入夜，严禁贸然升至黑夜地表遭夜怪截杀，也严禁转去做 lava_bucket 冒险！]\n"
                "1) 停留在安全矿道或升至安全地下中层(Y=16~40，切勿破开地表暴露于夜怪前)，封堵来路并插火把照明；\n"
                "2) 确认安全掩体后即结束本集等待天亮，天亮后第一时间回地表将 diamond_pickaxe 锁入基地木桶毕业 Stage 1。"
            ),
        )))
    if should_dispatch_stage1_layer_stash(
        cur_dim=cur_dim, leash_active=leash_active, world_memory=world_memory, completed=completed,
        day2_village_pending=day2_village_pending, is_dusk_or_night=is_dusk_or_night,
        origin_pos=origin_pos, bag_counts=bag_counts, is_cooled=is_cooled,
    ):
        out.append(((0, 0, -94, "stage1_layer_stash"), build_stage1_layer_stash_target(origin_pos, bag_counts, completed, world_memory)))
    return out


def check_stage1_stash_episode_complete(
    key: str,
    world_memory: Any,
    bag_counts: dict[str, int],
    completed: set[str],
) -> str | None:
    """Return completion reason when a Stage 1 pickaxe/layer-stash/closure target is objectively satisfied."""
    if key == "stage1_stash_chest" and has_stashed_diamond_pickaxe(world_memory):
        return "stage1_stash_chest_recorded"
    if key == "stage1_diamond_pickaxe" and (bag_counts.get("diamond_pickaxe", 0) >= 1 or bag_counts.get("netherite_pickaxe", 0) >= 1):
        return "stage1_diamond_pickaxe_crafted"
    if key == "stage1_layer_stash" and has_overworld_stash(world_memory) and not stage1_layer_stash_surplus(bag_counts, completed):
        return "stage1_layer_stash_deposited"
    if key == "stage2_village_resources":
        from .stage2_scout import has_settled_barrel_near

        v_anchor = find_village_anchor(world_memory)
        if v_anchor is not None and has_village_bed_spawn(world_memory, v_anchor, radius_m=96.0) and has_settled_barrel_near(world_memory, v_anchor, radius_m=80.0):
            return "stage2_village_settled"
    if key == "stage2_relocate_stash":
        v_anchor = find_village_anchor(world_memory)
        if v_anchor is not None and _find_relocate_source(world_memory, v_anchor) is None:
            containers = getattr(world_memory, "containers", None) or {}
            for ckey, crec in containers.items():
                if len(ckey) < 4 or str(ckey[0]).lower() != "overworld" or not isinstance(crec, dict):
                    continue
                if math.hypot(float(ckey[1]) - float(v_anchor[0]), float(ckey[3]) - float(v_anchor[2])) > 80.0:
                    continue
                citems = crec.get("items") or {}
                if isinstance(citems, dict) and any(int(citems.get(k, 0) or 0) > 0 for k in VALUABLE_STASH_ITEMS):
                    return "stage2_relocate_stash_complete"
    return None


def build_stage2_relocate_target(world_memory: Any) -> Any | None:
    """Build daytime one-shot stash relocation task from Stage 1 container to village barrel."""
    from .curriculum import CurriculumTarget

    v_anchor = find_village_anchor(world_memory)
    if v_anchor is None:
        return None
    src = _find_relocate_source_with_block(world_memory, v_anchor)
    if src is None:
        return None
    src_pos, valuables, src_blk = src
    take_items = [{"item": k, "count": v} for k, v in valuables.items()]
    item_summary = "、".join(f"{k} x{v}" for k, v in list(valuables.items())[:6])
    vx, vy, vz = int(round(v_anchor[0])), int(round(v_anchor[1])), int(round(v_anchor[2]))
    vb = find_village_barrel(world_memory, v_anchor, radius_m=80.0)
    if vb is not None:
        put_hint = (
            f"靠近村庄木桶 {vb} 后调 mc_skill_container(action='put', block='barrel', "
            f"x={vb[0]}, y={vb[1]}, z={vb[2]}, items={take_items}) 存入村庄据点（穿好主装备），完成搬家会师。"
        )
    else:
        put_hint = "将带回的物资存入村庄木桶（无桶时先合出 barrel 放置）并穿好主装备，完成搬家会师。"
    return CurriculumTarget(
        key="stage2_relocate_stash",
        title="Stage 2 白天一次性搬家：取回基地家当安放村庄据点",
        points=0,
        tier=0,
        budget_class="expedition",
        pre_ensure=(),
        extra_tools=("mc_skill_container", "mc_move_to", "mc_find_blocks"),
        advancement_id=None,
        task=(
            f"[白天一次性搬家闭环] 村庄据点已在 [{vx}, {vy}, {vz}] 稳定定居，现趁白天取回基地 {src_blk}@{src_pos} 的存货（{item_summary}）：\n"
            f"1) 分段调 mc_move_to(x={src_pos[0]}, z={src_pos[2]}, allow_partial=true) 前往 {src_pos}（遇到水域可绕行或用船），靠近后调 "
            f"mc_skill_container(action='take', block='{src_blk}', x={src_pos[0]}, y={src_pos[1]}, z={src_pos[2]}, items={take_items}) 取走全部高价值物资"
            "（若该格报 air，先调 mc_find_blocks(radius=8, types=['barrel','chest']) 核对精确坐标再取）；\n"
            f"2) 立即沿原路分段 mc_move_to(x={vx}, z={vz}, allow_partial=true) 返回村庄 [{vx}, {vy}, {vz}]，{put_hint}"
        ),
    )

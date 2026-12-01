"""Stage 1 closure stash-chest and Stage 2 daytime village relocation helpers."""

from __future__ import annotations

import math
from typing import Any, Callable

VILLAGE_POI_NAMES = frozenset({"bell", "hay_block", "lectern", "dirt_path", "composter", "fletching_table"})
VALUABLE_STASH_ITEMS = frozenset({
    "diamond", "diamond_boots", "diamond_pickaxe", "diamond_sword",
    "iron_ingot", "iron_pickaxe", "raw_iron", "iron_chestplate", "iron_leggings", "iron_helmet",
})


def find_village_anchor(world_memory: Any) -> list[float] | None:
    """Return an overworld village anchor [x, y, z] from WorldMemory habitats or POIs."""
    if world_memory is None:
        return None
    v_habs = (getattr(world_memory, "habitats", None) or {}).get(("overworld", "villager")) or []
    for cl in reversed(v_habs):
        pos = cl.get("pos") if isinstance(cl, dict) else None
        if isinstance(pos, (list, tuple)) and len(pos) >= 3:
            return [float(pos[0]), float(pos[1]), float(pos[2])]
    pois = getattr(world_memory, "pois", None) or {}
    for entry in reversed(list(pois.values())):
        if getattr(entry, "dim", "") == "overworld" and getattr(entry, "name", "") in VILLAGE_POI_NAMES:
            return [float(entry.pos[0]), float(entry.pos[1]), float(entry.pos[2])]
    return None


def has_overworld_stash(world_memory: Any) -> bool:
    """Return True once at least one overworld container has been recorded in WorldMemory."""
    if world_memory is None:
        return False
    containers = getattr(world_memory, "containers", None) or {}
    return any(str(k[0]).lower() == "overworld" for k in containers)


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


def _find_relocate_source(world_memory: Any, village_anchor: list[float]) -> tuple[list[int], dict[str, int]] | None:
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
            return [int(key[1]), int(key[2]), int(key[3])], valuables
    return None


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
    if has_overworld_stash(world_memory) or is_cooled("stage1_stash_chest"):
        return False
    if not (day2_village_pending and "minecraft:story/shiny_gear" in completed):
        return False
    return (
        counts.get("diamond", 0) >= 1
        or counts.get("diamond_pickaxe", 0) >= 1
        or counts.get("iron_ingot", 0) >= 3
        or counts.get("iron_pickaxe", 0) >= 2
        or counts.get("raw_iron", 0) >= 4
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
    if v_anchor is None or not has_container_near(world_memory, v_anchor, radius_m=80.0):
        return False
    return _find_relocate_source(world_memory, v_anchor) is not None


def build_stage1_stash_target(origin_pos: list[float] | None, counts: dict[str, int]) -> Any:
    """Build the short Stage 1 closure task to lock all valuables in base barrel for light-kit scouting."""
    from .curriculum import CurriculumTarget

    underground = origin_pos is not None and float(origin_pos[1]) < 52.0
    climb_prefix = (
        "1) 你当前在地下，先调 mc_skill_mine_dfs(action='return_collar') 或 climb_out 回到地表/井口安全干地；\n"
        if underground
        else "1) 你当前在地表安全区域；\n"
    )
    stash_items = [
        f"{name} x{counts[name]}"
        for name in ("diamond_boots", "diamond_pickaxe", "diamond", "iron_pickaxe", "iron_ingot", "raw_iron")
        if counts.get(name, 0) >= 1
    ]
    spare_hint = "、".join(stash_items) or "全部钻石装/散钻/铁锭/铁镐"
    return CurriculumTarget(
        key="stage1_stash_chest",
        title="Stage 1 收尾：基地木桶全锁高价值家当，轻装出发寻村",
        points=0,
        tier=0,
        budget_class="short",
        pre_ensure=(),
        extra_tools=("mc_skill_container", "mc_place"),
        advancement_id=None,
        task=(
            "[Stage 1 收尾建桶存底：寻村容易野外暴毙，先把全部高价值资产锁进基地木桶记入世界记忆，只带低损失轻装找村，定居村庄后再挑白天一次性搬家！]\n"
            + climb_prefix
            + "2) 优先用 mc_skill_craft_gear('barrel') 合出木桶并用 mc_place('barrel') 放在身边平稳干地（若改放 chest 则正上方 1 格必须为 air）；\n"
            + f"3) 调 mc_skill_container(action='deposit', block='barrel', items=...) 将高价值资产全存入桶（优先：{spare_hint}；先拆下已穿钻石靴一并存桶）；\n"
            + "4) 身上**只保留轻装跑图必需品**：stone_sword + stone_pickaxe + shield（1 铁盾）+ 食物 + 圆石 + 少量原木/木板 + 火把（若无石剑/石镐可顺手合一把）；\n"
            + "5) 存箱返回 ok=true 即完成收尾。"
        ),
    )


def build_stage2_relocate_target(world_memory: Any) -> Any | None:
    """Build daytime one-shot stash relocation task from Stage 1 barrel to village barrel."""
    from .curriculum import CurriculumTarget

    v_anchor = find_village_anchor(world_memory)
    if v_anchor is None:
        return None
    src = _find_relocate_source(world_memory, v_anchor)
    if src is None:
        return None
    src_pos, valuables = src
    item_summary = "、".join(f"{k} x{v}" for k, v in list(valuables.items())[:6])
    vx, vy, vz = int(round(v_anchor[0])), int(round(v_anchor[1])), int(round(v_anchor[2]))
    return CurriculumTarget(
        key="stage2_relocate_stash",
        title="Stage 2 白天一次性搬家：取回基地木桶家当安放村庄据点",
        points=0,
        tier=0,
        budget_class="medium",
        pre_ensure=(),
        extra_tools=("mc_skill_container", "mc_move_to"),
        advancement_id=None,
        task=(
            f"[白天一次性搬家闭环] 村庄据点已在 [{vx}, {vy}, {vz}] 稳定定居，现趁白天取回基地木桶 {src_pos} 的存货（{item_summary}）：\n"
            f"1) 分段调 mc_move_to 前往基地木桶 {src_pos}（遇到水域可绕行或用船），靠近后调 mc_skill_container(action='take', pos={src_pos}, ...) 取走全部高价值物资；\n"
            f"2) 立即沿原路返回村庄 [{vx}, {vy}, {vz}]，把带回的物资存入村庄木桶/穿好主装备，完成转 Stage 3 前的资源会师。"
        ),
    )

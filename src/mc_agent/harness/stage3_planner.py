"""Stage 3 Home-Centric Strategic Planner: one clear goal per expedition, kit up at home, early-complete on receipt."""
from __future__ import annotations

import math
from typing import Any, Callable, Sequence

from .stage1_stash import (
    _find_relocate_source,
    find_village_anchor,
    find_village_barrel,
    has_village_bed_spawn,
)
from .stage2_scout import has_settled_barrel_near
from .stage3_catalog import STAGE3_CATALOG_KEYS, collect_stage3_catalog_candidates
from .stage3_prep import _find_reachable_lava_poi, _has_trade_currency, _iron_equiv

STAGE3_PLANNER_KEYS = frozenset({
    "stage3_return_and_bank",
    "stage3_village_trade_prep",
    "stage3_fetch_books",
    "stage3_mine_lapis_and_diamonds",
    "stage3_fill_water_bucket",
    "stage3_harvest_obsidian",
    "stage3_prepare_flint_and_steel",
}) | STAGE3_CATALOG_KEYS


def is_stage3_home_ready(
    world_memory: Any,
    *,
    cur_dim: str,
    leash_active: bool,
) -> tuple[bool, list[float] | None, list[int] | None]:
    """Return (ready, village_anchor, village_barrel) once Stage 2 village settlement & relocation are done."""
    if cur_dim != "overworld" or leash_active or world_memory is None:
        return False, None, None
    v_anchor = find_village_anchor(world_memory)
    if v_anchor is None:
        return False, None, None
    if not has_village_bed_spawn(world_memory, v_anchor, radius_m=96.0):
        return False, None, None
    if not has_settled_barrel_near(world_memory, v_anchor, radius_m=80.0):
        return False, None, None
    if _find_relocate_source(world_memory, v_anchor) is not None:
        return False, None, None
    vb = find_village_barrel(world_memory, v_anchor, radius_m=80.0)
    return True, v_anchor, vb


def _village_barrel_counts(world_memory: Any, vb: list[int] | None) -> dict[str, int]:
    if world_memory is None or vb is None:
        return {}
    containers = getattr(world_memory, "containers", None) or {}
    for ckey, crec in containers.items():
        if len(ckey) < 4 or str(ckey[0]).lower() != "overworld" or not isinstance(crec, dict):
            continue
        if [int(ckey[1]), int(ckey[2]), int(ckey[3])] == [int(vb[0]), int(vb[1]), int(vb[2])]:
            items = crec.get("items") or {}
            if isinstance(items, dict):
                return {str(k): int(v or 0) for k, v in items.items() if int(v or 0) > 0}
    return {}


def _has_book_materials(counts: dict[str, int]) -> bool:
    if int(counts.get("book", 0) or 0) >= 1 or int(counts.get("bookshelf", 0) or 0) >= 1:
        return True
    has_paper = int(counts.get("paper", 0) or 0) >= 3 or int(counts.get("sugar_cane", 0) or 0) >= 3
    return int(counts.get("leather", 0) or 0) >= 1 and has_paper


def _barrel_withdraw_hint(vb: list[int] | None, bag: dict[str, int], barrel: dict[str, int], wanted: Sequence[str], *, danger_tier: str = "T2") -> str:
    if vb is None:
        return ""
    to_take = [item for item in wanted if int(bag.get(item, 0) or 0) <= 0 and int(barrel.get(item, 0) or 0) > 0]
    items_arg = [{"item": it, "count": 1} for it in to_take]
    if not to_take:
        return (
            f"0) **出门前先在村桶 {vb} 锁家底**：调 mc_skill_prepare_loadout(danger_tier='{danger_tier}', "
            f"block='barrel', x={vb[0]}, y={vb[1]}, z={vb[2]}) 自动将非本趟必需的高价值家底存桶防爆装；\n"
        )
    return (
        f"0) **出门前先在村桶 {vb} 批量存家底并取装备**：调 mc_skill_prepare_loadout(danger_tier='{danger_tier}', "
        f"block='barrel', x={vb[0]}, y={vb[1]}, z={vb[2]}, withdraw_items={items_arg}) 一键锁家底并取出 {', '.join(to_take)}；\n"
    )


def _has_flint_and_steel_ready(counts: dict[str, int]) -> bool:
    return int(counts.get("flint_and_steel", 0) or 0) >= 1 or (
        _iron_equiv(counts) >= 1 and int(counts.get("flint", 0) or 0) >= 1
    )


def _obsidian_goal(counts: dict[str, int], completed: set[str]) -> int:
    """Target 4 obsidian first when enchanting_table is next; yield to ready enchant_item before mining 10."""
    enchant_pending = "minecraft:story/enchant_item" not in completed and int(counts.get("enchanting_table", 0) or 0) < 1
    enchant_mats_ready = (
        _has_book_materials(counts)
        and int(counts.get("lapis_lazuli", 0) or 0) >= 1
        and int(counts.get("diamond", 0) or 0) >= 2
    )
    if enchant_pending and enchant_mats_ready:
        if int(counts.get("obsidian", 0) or 0) < 4:
            return 4
        # Already have >=4 obsidian and all enchanting materials -> yield so enchant_item (+30) runs first!
        return 0
    if "minecraft:story/enter_the_nether" not in completed and int(counts.get("obsidian", 0) or 0) < 10:
        return 10
    return 0


def collect_stage3_home_candidates(
    *,
    cur_dim: str,
    leash_active: bool,
    world_memory: Any,
    completed: set[str],
    bag_counts: dict[str, int],
    counts: dict[str, int],
    origin_pos: Sequence[float] | None,
    is_dusk_or_night: bool,
    is_cooled: Callable[[str], bool],
) -> list[tuple[tuple[int, int, int, str], Any]]:
    """Build single-purpose Stage 3 home-centric expedition targets after Stage 2 relocation."""
    from .curriculum import CurriculumTarget

    if cur_dim == "the_nether" and world_memory is not None and not is_cooled("stage3_naked_scout"):
        from .naked_scout import can_launch_naked_scout
        both_known = "minecraft:nether/find_fortress" in completed and "minecraft:nether/find_bastion" in completed
        if not both_known and can_launch_naked_scout(completed=completed, world_memory=world_memory, bag_counts=bag_counts)[0]:
            return [(
                (0, 0, -95, "stage3_naked_scout"),
                CurriculumTarget(
                    key="stage3_naked_scout",
                    title="Stage 3 0-LLM 下界空手斥候（零战损 r=128 同步扫要塞与堡垒）",
                    points=60,
                    tier=0,
                    budget_class="short",
                    pre_ensure=(),
                    extra_tools=(),
                    advancement_id=None,
                    task="[0-LLM 下界空手斥候] 当前空手无贵重品进入下界，立即执行 0-LLM 疾跑 r=128 同步扫要塞与堡垒并冲线解锁（死亡免费回主世界床，零战损）。",
                ),
            )]

    ready, v_anchor, vb = is_stage3_home_ready(world_memory, cur_dim=cur_dim, leash_active=leash_active)
    if not ready or v_anchor is None:
        return []

    barrel = _village_barrel_counts(world_memory, vb)
    # Merge live village barrel counts so dispatch & early-complete share identical inventory accounting
    eff_counts = {
        k: max(int(counts.get(k, 0) or 0), int(bag_counts.get(k, 0) or 0) + int(barrel.get(k, 0) or 0))
        for k in set(counts) | set(bag_counts) | set(barrel)
    }
    counts = eff_counts
    vx, vy, vz = int(round(v_anchor[0])), int(round(v_anchor[1])), int(round(v_anchor[2]))
    on_surface = origin_pos is None or len(origin_pos) < 3 or float(origin_pos[1]) >= 52.0
    dist_home = (
        math.hypot(float(origin_pos[0]) - v_anchor[0], float(origin_pos[2]) - v_anchor[2])
        if origin_pos is not None and len(origin_pos) >= 3
        else 0.0
    )
    has_dpick_total = int(counts.get("diamond_pickaxe", 0) or 0) > 0 or int(counts.get("netherite_pickaxe", 0) or 0) > 0
    out: list[tuple[tuple[int, int, int, str], Any]] = []

    # 0) Surface dusk/night return home & bank expedition loot (never force climb-out from safe underground)
    carrying_haul = (
        int(bag_counts.get("obsidian", 0) or 0) >= 4
        or (int(bag_counts.get("lapis_lazuli", 0) or 0) >= 1 and int(bag_counts.get("book", 0) or 0) >= 1)
    )
    if (
        is_dusk_or_night
        and on_surface
        and dist_home > 80.0
        and carrying_haul
        and vb is not None
        and not is_cooled("stage3_return_and_bank")
    ):
        out.append((
            (1, 0, -35, "stage3_return_and_bank"),
            CurriculumTarget(
                key="stage3_return_and_bank",
                title="Stage 3 满载归家：返回村庄据点存货并安全过夜",
                points=0,
                tier=1,
                budget_class="medium",
                pre_ensure=(),
                extra_tools=("mc_move_to", "mc_skill_container", "mc_skill_bind_bed"),
                advancement_id=None,
                task=(
                    f"[居家战略：你目前在地表距村庄 [{vx}, {vy}, {vz}] 约 {int(dist_home)}m 且已携带远征收获，天暗优先回村入库]\n"
                    f"1) 分段调 mc_move_to(x={vx}, z={vz}, allow_partial=true) 返回村庄 [{vx}, {vy}, {vz}]；\n"
                    f"2) 回到村桶 {vb} 旁将多余贵重物资存入村桶，并就近村床过夜。"
                ),
            ),
        ))

    # 1) Village trade currency prep (+15pt unlock right at home)
    if (
        "minecraft:adventure/trade" not in completed
        and not is_dusk_or_night
        and not _has_trade_currency(counts)
        and not is_cooled("stage3_village_trade_prep")
    ):
        out.append((
            (1, 0, -32, "stage3_village_trade_prep"),
            CurriculumTarget(
                key="stage3_village_trade_prep",
                title="Stage 3 居家备货：筹集村庄交易通货（干草块/小麦或木棍）",
                points=15,
                tier=1,
                budget_class="short",
                pre_ensure=(),
                extra_tools=("mc_find_blocks", "mc_skill_mine_blocks", "mc_skill_harvest_logs", "mc_skill_craft_gear"),
                advancement_id=None,
                task=(
                    f"[居家规划 -> 交易线(+15分)] 村庄据点 [{vx}, {vy}, {vz}] 就在身旁，本集只做一件事——备齐交易通货：\n"
                    "1) 优先调 mc_find_blocks(radius=48, types=['hay_block']) 采收 3 块 hay_block（合成 27 小麦），"
                    "或就近砍 4 根原木合成 32 根 stick；\n"
                    "2) 凑齐 wheat>=20 或 stick>=32 即自动结集。"
                ),
            ),
        ))

    # 2A) Fetch books / sugar_cane + leather for enchanting_table (single-purpose surface task)
    if (
        "minecraft:story/enchant_item" not in completed
        and int(counts.get("enchanting_table", 0) or 0) < 1
        and not _has_book_materials(counts)
        and not is_dusk_or_night
        and not is_cooled("stage3_fetch_books")
    ):
        out.append((
            (1, 0, -28, "stage3_fetch_books"),
            CurriculumTarget(
                key="stage3_fetch_books",
                title="Stage 3 单目的出门：获取书本（村内书架或甘蔗+牛皮）",
                points=15,
                tier=1,
                budget_class="short",
                pre_ensure=(),
                extra_tools=("mc_find_blocks", "mc_skill_mine_blocks", "mc_get_entities", "mc_attack"),
                advancement_id=None,
                task=(
                    f"[居家规划 -> 附魔前置 1/3：只拿书本] 家在村庄 [{vx}, {vy}, {vz}]，本集只干一件事——拿 >=1 本 book：\n"
                    "1) 立即调 mc_find_blocks(radius=48, types=['bookshelf']) 搜索村内图书馆书架，找到直接用斧/手挖 1 块即掉 3 本 book（最快！）；\n"
                    "2) 若村内无书架，调 mc_find_blocks(radius=48, types=['sugar_cane']) 采 3 根甘蔗 + 找近处 cow 击杀拿 1 块 leather；\n"
                    "3) 拿到 book>=1 或 (sugar_cane>=3 + leather>=1) 即自动结集。"
                ),
            ),
        ))

    # 2B) Mine lapis_lazuli (Y=0) & spare 2 diamonds (Y=-54) for enchanting
    need_lapis = int(counts.get("lapis_lazuli", 0) or 0) < 1
    need_enc_dia = int(counts.get("enchanting_table", 0) or 0) < 1 and int(counts.get("diamond", 0) or 0) < 2
    if (
        "minecraft:story/enchant_item" not in completed
        and has_dpick_total
        and (need_lapis or need_enc_dia)
        and not is_cooled("stage3_mine_lapis_and_diamonds")
    ):
        withdraw = _barrel_withdraw_hint(vb, bag_counts, barrel, ("diamond_pickaxe", "iron_pickaxe"))
        steps: list[str] = []
        if need_lapis:
            steps.append("1) 调 mc_skill_mine_dfs(action='explore', target='lapis', target_y=0, goal_count=3, max_duration_s=90) 下探 Y=0 采 >=1 颗 lapis_lazuli；")
        if need_enc_dia:
            need_d = 2 - int(counts.get("diamond", 0) or 0)
            steps.append(f"2) 附魔台还缺 {need_d} 颗散钻：调 mc_skill_mine_dfs(action='explore', target='diamond', target_y=-54, goal_count={need_d}, max_duration_s=90) 补齐；")
        out.append((
            (1, 0, -26, "stage3_mine_lapis_and_diamonds"),
            CurriculumTarget(
                key="stage3_mine_lapis_and_diamonds",
                title="Stage 3 单目的下矿：采集青金石与附魔台备钻",
                points=20,
                tier=1,
                budget_class="deep",
                pre_ensure=(),
                extra_tools=("mc_skill_prepare_loadout", "mc_skill_container", "mc_skill_mine_dfs"),
                advancement_id=None,
                task=(
                    f"[居家规划 -> 附魔前置 2/3：专程下矿采青金石/备钻] 家在村庄 [{vx}, {vy}, {vz}]，本集只采矿不干别的：\n"
                    + withdraw
                    + "\n".join(steps)
                    + "\n下探后严禁中途调 return_collar 爬回地表！凑齐 lapis_lazuli>=1 且 diamond>=2 即自动结集。"
                ),
            ),
        ))

    # 3a) Pre-fill water_bucket on surface before descending for obsidian casting
    obs_goal = _obsidian_goal(counts, completed)
    has_water_bucket_total = int(counts.get("water_bucket", 0) or 0) >= 1
    if has_dpick_total and obs_goal > 0 and not has_water_bucket_total and not is_cooled("stage3_fill_water_bucket"):
        withdraw_b = _barrel_withdraw_hint(vb, bag_counts, barrel, ("water_bucket", "bucket", "iron_ingot"))
        out.append((
            (1, 0, -31, "stage3_fill_water_bucket"),
            CurriculumTarget(
                key="stage3_fill_water_bucket",
                title="Stage 3 黑曜石前置：地表备满 1 桶水（water_bucket）",
                points=25,
                tier=1,
                budget_class="short",
                pre_ensure=(),
                extra_tools=("mc_skill_container", "mc_skill_craft_gear", "mc_find_blocks", "mc_move_to", "mc_interact"),
                advancement_id=None,
                task=(
                    "[居家规划 -> 黑曜石前置：地表装满 1 桶水] 严禁带空桶下矿！本集只在地表办一件事——拿到至少 1 桶 `water_bucket`：\n"
                    + withdraw_b
                    + "1) 若包内既无 `water_bucket` 也无空 `bucket`，先用 3 个 `iron_ingot` 合成 1 个 `bucket`；\n"
                    + "2) 在地表找最近水源（`mc_find_blocks(['water'], radius=48)`），走到水边调 `mc_interact(x, y, z, item='bucket')` 舀满 1 桶 `water_bucket`；\n"
                    + "3) 拿到 `water_bucket>=1` 即自动结集，下一集直接带水桶下井浇筑黑曜石！"
                ),
            ),
        ))

    # 3b) Harvest obsidian (4 for enchanting_table first, or 10 for enter_the_nether)
    if has_dpick_total and obs_goal > 0 and not is_cooled("stage3_harvest_obsidian"):
        cur_obs = int(counts.get("obsidian", 0) or 0)
        withdraw = _barrel_withdraw_hint(vb, bag_counts, barrel, ("diamond_pickaxe", "water_bucket", "bucket"))
        l0 = _find_reachable_lava_poi(world_memory, origin_pos, cur_dim)
        l_hint = (
            f"已知可达岩浆 {l0['pos']}（{l0['dist']}m），先备好 water_bucket 前往静止岩浆旁侧 entity 方块倒水生成黑曜石"
            if l0
            else "优先扫 48m 内现成 obsidian / 露头静止岩浆；若地表无岩浆，直接下探 Y=-54 天然岩浆湖层倒水浇铸"
        )
        out.append((
            (1, 0, -30, "stage3_harvest_obsidian"),
            CurriculumTarget(
                key="stage3_harvest_obsidian",
                title=f"Stage 3 单目的远征：采集黑曜石（目标 {obs_goal} 块）",
                points=25,
                tier=1,
                budget_class="deep",
                pre_ensure=(),
                extra_tools=("mc_skill_prepare_loadout", "mc_skill_container", "mc_skill_mine_blocks", "mc_skill_mine_dfs", "mc_skill_cast_obsidian", "mc_interact", "mc_find_blocks"),
                advancement_id=None,
                task=(
                    f"[居家规划 -> 黑曜石专程采集（当前 {cur_obs}/{obs_goal} 块）] 本集只办一件事——持钻镐把黑曜石采满 {obs_goal} 块：\n"
                    + withdraw
                    + f"1) 确保包内有 diamond_pickaxe 与 water_bucket（若为空桶先就近舀 1 桶水）；\n"
                    + f"2) {l_hint}（下探深层请直接用 mc_skill_mine_dfs(target='diamond', target_y=-54)，勿反复手调 mc_skill_staircase；若在村道/台阶/水边报 unsafe_stance，立刻 mc_move_to 移出建筑 8–12 格到平地草坪再下井）；"
                    + f"遇到静止 lava 优先调 mc_skill_cast_obsidian 浇铸，再用 mc_skill_mine_blocks(['obsidian'], count={obs_goal}) 挖满入包（靠近 magma_block 请潜行防烫伤；严禁中途 return_collar 回地表）；\n"
                    + f"3) 累计达到 {obs_goal} 块 obsidian 即自动结集！"
                ),
            ),
        ))

    # 4) Prepare flint_and_steel once 10 obsidian are ready
    if (
        "minecraft:story/enter_the_nether" not in completed
        and int(counts.get("obsidian", 0) or 0) >= 10
        and not _has_flint_and_steel_ready(counts)
        and not is_cooled("stage3_prepare_flint_and_steel")
    ):
        out.append((
            (1, 0, -29, "stage3_prepare_flint_and_steel"),
            CurriculumTarget(
                key="stage3_prepare_flint_and_steel",
                title="Stage 3 临门一脚：挖砂砾合成打火石开启下界",
                points=20,
                tier=1,
                budget_class="short",
                pre_ensure=(),
                extra_tools=("mc_find_blocks", "mc_skill_mine_blocks", "mc_skill_craft_gear"),
                advancement_id=None,
                task=(
                    "[居家规划 -> 已有 10 块黑曜石，只差打火石！]\n"
                    "1) 调 mc_find_blocks(radius=48, types=['gravel']) 反复挖掘砂砾直到掉出 1 块 flint；\n"
                    "2) 调 mc_skill_craft_gear('flint_and_steel') 合出打火石即自动结集，下集立刻建门进下界 +30 分！"
                ),
            ),
        ))

    out.extend(
        collect_stage3_catalog_candidates(
            v_anchor=v_anchor,
            vb=vb,
            world_memory=world_memory,
            completed=completed,
            bag_counts=bag_counts,
            counts=counts,
            origin_pos=origin_pos,
            is_dusk_or_night=is_dusk_or_night,
            is_cooled=is_cooled,
        )
    )
    return out


def check_stage3_planner_complete(
    key: str,
    world_memory: Any,
    bag_counts: dict[str, int],
    completed: set[str],
    origin_pos: Sequence[float] | None = None,
) -> str | None:
    """Objective early-completion hook for single-purpose Stage 3 expedition targets."""
    v_anchor = find_village_anchor(world_memory) if world_memory is not None else None
    vb = find_village_barrel(world_memory, v_anchor, radius_m=80.0) if v_anchor is not None else None
    barrel = _village_barrel_counts(world_memory, vb)
    total = {k: int(bag_counts.get(k, 0) or 0) + int(barrel.get(k, 0) or 0) for k in set(bag_counts) | set(barrel)}

    if key == "stage3_village_trade_prep":
        if "minecraft:adventure/trade" in completed or _has_trade_currency(bag_counts):
            return "stage3_trade_currency_ready"
    if key == "stage3_fetch_books":
        if "minecraft:story/enchant_item" in completed or _has_book_materials(total):
            return "stage3_books_ready"
    if key == "stage3_mine_lapis_and_diamonds":
        has_lapis = int(total.get("lapis_lazuli", 0) or 0) >= 1
        has_dia = int(total.get("enchanting_table", 0) or 0) >= 1 or int(total.get("diamond", 0) or 0) >= 2
        if "minecraft:story/enchant_item" in completed or (has_lapis and has_dia):
            return "stage3_lapis_diamonds_ready"
    if key == "stage3_fill_water_bucket":
        if int(total.get("water_bucket", 0) or 0) >= 1 or "minecraft:story/enter_the_nether" in completed:
            return "stage3_water_bucket_ready"
    if key == "stage3_harvest_obsidian":
        obs = int(total.get("obsidian", 0) or 0)
        goal = _obsidian_goal(total, completed)
        if goal <= 0 or obs >= goal or "minecraft:story/enter_the_nether" in completed:
            return "stage3_obsidian_ready"
    if key == "stage3_prepare_flint_and_steel":
        if "minecraft:story/enter_the_nether" in completed or int(total.get("flint_and_steel", 0) or 0) >= 1:
            return "stage3_flint_and_steel_ready"
    if key == "stage3_craft_spyglass":
        if int(total.get("spyglass", 0) or 0) >= 1:
            return "stage3_spyglass_ready"
    if key == "stage3_return_and_bank" and v_anchor is not None and origin_pos is not None and len(origin_pos) >= 3:
        if math.hypot(float(origin_pos[0]) - v_anchor[0], float(origin_pos[2]) - v_anchor[2]) <= 32.0:
            return "stage3_returned_home"
    return None


_EXPEDITION_STASH_TARGETS: frozenset[str] = frozenset({
    "stage3_harvest_obsidian",
    "stage3_mine_lapis_and_diamonds",
    "stage3_night_underground_mine",
    "minecraft:story/enter_the_nether",
})
_EXPEDITION_BANK_ITEMS: frozenset[str] = frozenset({
    "wheat", "hay_block", "paper", "book", "bookshelf", "emerald", "lapis_lazuli",
    "diamond", "iron_block", "gold_block", "raw_iron", "raw_gold", "redstone",
    "rotten_flesh", "bone", "string", "spider_eye", "gunpowder", "sugar_cane",
    "leather", "wheat_seeds", "beetroot_seeds", "pumpkin_seeds", "melon_seeds",
    "feather", "egg", "ink_sac", "glow_ink_sac", "copper_ingot", "raw_copper",
    "amethyst_shard",
})
_TARGET_WITHDRAW_SPECS: dict[str, tuple[tuple[str, int], ...]] = {
    "minecraft:story/enchant_item": (
        ("enchanting_table", 1), ("obsidian", 4), ("diamond", 2), ("book", 1),
        ("lapis_lazuli", 3), ("oak_log", 2), ("iron_sword", 1), ("diamond_pickaxe", 1),
    ),
    "stage3_fill_water_bucket": (("water_bucket", 1), ("bucket", 1), ("iron_ingot", 3), ("cooked_beef", 8)),
    "stage3_harvest_obsidian": (
        ("diamond_pickaxe", 1), ("water_bucket", 1), ("bucket", 1), ("iron_sword", 1),
        ("shield", 1), ("iron_chestplate", 1), ("diamond_boots", 1), ("cooked_beef", 16), ("cobblestone", 32), ("oak_log", 8),
    ),
    "minecraft:story/enter_the_nether": (
        ("diamond_pickaxe", 1), ("iron_sword", 1), ("shield", 1), ("golden_boots", 1),
        ("iron_helmet", 1), ("iron_chestplate", 1), ("iron_leggings", 1), ("diamond_boots", 1),
        ("flint_and_steel", 1), ("obsidian", 10), ("cooked_beef", 16), ("cobblestone", 48), ("torch", 16), ("bow", 1), ("arrow", 32),
    ),
    "stage3_reenter_nether_portal": (
        ("diamond_pickaxe", 1), ("iron_sword", 1), ("shield", 1), ("golden_boots", 1),
        ("iron_helmet", 1), ("iron_chestplate", 1), ("iron_leggings", 1), ("diamond_boots", 1),
        ("cooked_beef", 16), ("bread", 16), ("cobblestone", 32), ("torch", 16), ("bow", 1), ("arrow", 32),
    ),
}
_AUTO_EQUIP_ARMOR: tuple[tuple[str, str], ...] = (
    ("golden_boots", "feet"), ("diamond_boots", "feet"), ("iron_chestplate", "torso"),
    ("iron_helmet", "head"), ("iron_leggings", "legs"), ("shield", "off-hand"),
)


def try_auto_bank_before_expedition(
    bot: Any,
    skills: Any,
    world_memory: Any,
    target_key: str,
) -> dict[str, Any] | None:
    """0-LLM pre-episode barrel logistics: stash clutter before expeditions & withdraw required mission kit."""
    want_bank = target_key in _EXPEDITION_STASH_TARGETS
    want_withdraw = target_key in _TARGET_WITHDRAW_SPECS
    if (not want_bank and not want_withdraw) or world_memory is None or skills is None:
        return None
    try:
        st = bot.status()
        dim = str(st.get("dimension") or "").removeprefix("minecraft:")
        pos = st.get("pos") or []
        if dim != "overworld" or len(pos) < 3 or st.get("alive") is False:
            return None
        v_anchor = find_village_anchor(world_memory)
        if v_anchor is None:
            return None
        vb = find_village_barrel(world_memory, v_anchor, radius_m=80.0)
        if vb is None or math.hypot(float(pos[0]) - vb[0], float(pos[2]) - vb[2]) > 48.0:
            return None
        inv = bot.inventory()
        counts: dict[str, int] = {}
        for row in (inv.get("items") if isinstance(inv, dict) else inv) or []:
            if isinstance(row, dict) and row.get("name"):
                name = str(row["name"]).removeprefix("minecraft:")
                counts[name] = counts.get(name, 0) + int(row.get("count", 0) or 0)
        res = None
        # First-time naked portal scout: if a lit nether_portal is already within 48m, strip ALL valuables
        # into the village barrel and walk through NAKED (0-risk Nether Fortress/Bastion scouting!).
        naked_first_portal = False
        if target_key == "minecraft:story/enter_the_nether":
            p_hits = world_memory.query_pois(["nether_portal"], origin=pos, dim="overworld", limit=1) if hasattr(world_memory, "query_pois") else []
            if p_hits and float(p_hits[0].get("dist", 999.0)) <= 48.0:
                naked_first_portal = True
            elif hasattr(bot, "call"):
                try:
                    fb = bot.call("find_blocks", {"types": ["nether_portal"], "radius": 48, "limit": 1}, timeout_s=3.0)
                    blocks = (fb.get("blocks") if isinstance(fb, dict) else None) or []
                    if blocks:
                        naked_first_portal = True
                        bp = blocks[0].get("pos")
                        if isinstance(bp, (list, tuple)) and len(bp) >= 3 and hasattr(world_memory, "remember_poi"):
                            world_memory.remember_poi("nether_portal", [int(bp[0]), int(bp[1]), int(bp[2])], dim="overworld")
                except Exception:
                    pass
            if naked_first_portal:
                want_withdraw = False
                want_bank = True
        if want_bank:
            if naked_first_portal:
                from .naked_scout import _NAKED_SCOUT_VALUABLE_EXACT, _NAKED_SCOUT_VALUABLE_PREFIXES
                if hasattr(bot, "call"):
                    for slot in ("head", "torso", "legs", "feet", "off-hand"):
                        try:
                            bot.call("unequip", {"slot": slot}, timeout_s=2.0)
                        except Exception:
                            pass
                    inv2 = bot.inventory()
                    counts = {}
                    for row in (inv2.get("items") if isinstance(inv2, dict) else inv2) or []:
                        if isinstance(row, dict) and row.get("name"):
                            nm = str(row["name"]).removeprefix("minecraft:")
                            counts[nm] = counts.get(nm, 0) + int(row.get("count", 0) or 0)
                put_items = [
                    {"item": k, "count": v}
                    for k, v in counts.items()
                    if v > 0 and (
                        k in _EXPEDITION_BANK_ITEMS
                        or k in _NAKED_SCOUT_VALUABLE_EXACT
                        or k.startswith(_NAKED_SCOUT_VALUABLE_PREFIXES)
                    )
                ]
            else:
                put_items = [{"item": k, "count": v} for k, v in counts.items() if k in _EXPEDITION_BANK_ITEMS and v > 0]
            if put_items:
                res = skills.container_batch(action="put", block="barrel", x=int(vb[0]), y=int(vb[1]), z=int(vb[2]), items=put_items)
            if naked_first_portal:
                return {**(res if isinstance(res, dict) else {"ok": True}), "naked_first_portal": True}
        if want_withdraw:
            barrel = _village_barrel_counts(world_memory, vb)
            take_items: list[dict[str, Any]] = []
            for item, need in _TARGET_WITHDRAW_SPECS[target_key]:
                have = counts.get(item, 0)
                avail = barrel.get(item, 0)
                if have < need and avail > 0:
                    take_items.append({"item": item, "count": min(need - have, avail)})
            if take_items:
                res = skills.container_batch(action="take", block="barrel", x=int(vb[0]), y=int(vb[1]), z=int(vb[2]), items=take_items)
                if hasattr(bot, "call"):
                    taken_names = {r["item"] for r in take_items}
                    for item, slot in _AUTO_EQUIP_ARMOR:
                        if item in taken_names:
                            try:
                                bot.call("equip", {"item": item, "slot": slot}, timeout_s=3.0)
                            except Exception:
                                pass
        return res
    except Exception:
        return None


def try_inspect_nearby_village_barrel(
    bot: Any,
    skills: Any,
    world_memory: Any,
    *,
    pos: Sequence[float] | None,
    dim: str,
    toolset: Any = None,
) -> dict[str, Any] | None:
    """0-LLM startup/respawn barrel discovery: if an uninspected barrel is within 16m, open & index it."""
    if dim != "overworld" or world_memory is None or skills is None or not pos or len(pos) < 3:
        return None
    try:
        for k, rec in (getattr(world_memory, "containers", None) or {}).items():
            if k[0] == "overworld" and str((rec or {}).get("block") or "").endswith("barrel"):
                if math.hypot(float(pos[0]) - k[1], float(pos[2]) - k[3]) <= 64.0 and (rec or {}).get("items"):
                    return None
        bp = None
        hits = world_memory.query_pois(["barrel"], origin=pos, dim="overworld", limit=2) if hasattr(world_memory, "query_pois") else []
        if hits and float(hits[0].get("dist", 999.0)) <= 16.0:
            bp = hits[0].get("pos")
        if bp is None and hasattr(bot, "call"):
            fb = bot.call("find_blocks", {"types": ["barrel"], "radius": 16, "limit": 2})
            blocks = (fb.get("blocks") if isinstance(fb, dict) else None) or []
            if blocks:
                bp = blocks[0].get("pos")
        if not isinstance(bp, (list, tuple)) or len(bp) < 3:
            return None
        bx, by, bz = int(bp[0]), int(bp[1]), int(bp[2])
        if toolset is not None and hasattr(toolset, "mc_window_view"):
            import json as _json
            raw = toolset.mc_window_view(block="barrel", x=bx, y=by, z=bz)
            res = _json.loads(raw) if isinstance(raw, str) else raw
        else:
            res = skills.container_batch(action="list", block="barrel", x=bx, y=by, z=bz)
        if isinstance(res, dict) and res.get("ok"):
            if hasattr(world_memory, "mark_village_relocation_done"):
                world_memory.mark_village_relocation_done([bx, by, bz])
        return res if isinstance(res, dict) else None
    except Exception:
        return None

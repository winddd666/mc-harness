"""Stage 2 -> Stage 3 target gating, world-memory POI filtering, tiering, and preemption."""
from __future__ import annotations

import dataclasses
import math
import time
from typing import Any, Callable, Sequence

STAGE3_FAST_COOLDOWN_TARGETS = frozenset({
    "minecraft:adventure/trade",
    "minecraft:story/lava_bucket",
    "minecraft:story/form_obsidian",
    "minecraft:story/enchant_item",
    "minecraft:story/deflect_arrow",
    "minecraft:husbandry/axolotl_in_a_bucket",
    "minecraft:adventure/spyglass_at_parrot",
    "minecraft:adventure/spyglass_at_ghast",
    "stage3_village_trade_prep",
    "stage3_fetch_books",
    "stage3_mine_lapis_and_diamonds",
    "stage3_harvest_obsidian",
    "stage3_prepare_flint_and_steel",
    "stage3_return_and_bank",
})

_BUCKET_ITEMS = ("bucket", "water_bucket", "lava_bucket", "cod_bucket", "salmon_bucket")


def _iron_equiv(counts: dict[str, int]) -> int:
    return (
        int(counts.get("iron_ingot", 0) or 0)
        + int(counts.get("raw_iron", 0) or 0)
        + int(counts.get("iron_block", 0) or 0) * 9
    )


def _has_bucket(counts: dict[str, int]) -> bool:
    return any(int(counts.get(k, 0) or 0) > 0 for k in _BUCKET_ITEMS)


def _has_diamond_pick(counts: dict[str, int]) -> bool:
    return int(counts.get("diamond_pickaxe", 0) or 0) > 0 or int(counts.get("netherite_pickaxe", 0) or 0) > 0


def _trade_currency_summary(counts: dict[str, int]) -> list[str]:
    """Return human-readable tradeable currency holdings currently available."""
    out: list[str] = []
    if int(counts.get("emerald", 0) or 0) >= 1:
        out.append(f"emerald x{counts['emerald']}")
    if int(counts.get("hay_block", 0) or 0) >= 3:
        out.append(f"hay_block x{counts['hay_block']} (可合 wheat)")
    elif int(counts.get("wheat", 0) or 0) >= 20:
        out.append(f"wheat x{counts['wheat']}")
    if int(counts.get("stick", 0) or 0) >= 32:
        out.append(f"stick x{counts['stick']}")
    if int(counts.get("coal", 0) or 0) >= 15:
        out.append(f"coal x{counts['coal']}")
    if int(counts.get("iron_ingot", 0) or 0) >= 4:
        out.append(f"iron_ingot x{counts['iron_ingot']}")
    if int(counts.get("paper", 0) or 0) >= 24:
        out.append(f"paper x{counts['paper']}")
    logs = sum(int(v or 0) for k, v in counts.items() if k.endswith(("_log", "_stem")))
    if logs >= 4:
        out.append(f"logs x{logs} (可合 stick)")
    return out


def _has_trade_currency(counts: dict[str, int]) -> bool:
    return bool(_trade_currency_summary(counts))


def _pos_dist_2d(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[2]) - float(b[2]))


def _find_reachable_lava_poi(
    world_memory: Any,
    origin: Sequence[float] | None,
    dim: str,
) -> dict[str, Any] | None:
    """Return nearest reachable lava POI, filtering out deep-cave traps from surface."""
    if world_memory is None:
        return None
    hits = world_memory.query_pois(["lava"], origin=origin, dim=dim, limit=6)
    if not hits:
        return None
    if origin is None or len(origin) < 3:
        return hits[0]
    oy = float(origin[1])
    underground = oy < 48.0
    for h in hits:
        lpos = h.get("pos")
        if not isinstance(lpos, (list, tuple)) or len(lpos) < 3:
            continue
        dy = abs(float(lpos[1]) - oy)
        d2 = _pos_dist_2d(origin, lpos)
        d3 = float(h.get("dist", math.hypot(d2, dy)))
        if underground:
            if d3 <= 48.0 and dy <= 16.0:
                return h
        else:
            if d2 <= 80.0 and dy <= 12.0:
                return h
    return None


def _find_nearby_trade_anchor(
    world_memory: Any,
    origin: Sequence[float] | None,
    dim: str,
) -> tuple[str, dict[str, Any]] | None:
    """Return ('villager', hit) within 96m or ('poi', hit) within 64m."""
    if world_memory is None:
        return None
    v_hits = world_memory.query_habitats(["villager"], origin=origin, dim=dim, limit=1)
    if v_hits:
        v0 = v_hits[0]
        if origin is None or float(v0.get("dist", 0.0)) <= 96.0:
            return ("villager", v0)
    poi_hits = world_memory.query_pois(["lectern", "bell", "composter", "blast_furnace"], origin=origin, dim=dim, limit=1)
    if poi_hits:
        p0 = poi_hits[0]
        if origin is None or float(p0.get("dist", 0.0)) <= 64.0:
            return ("poi", p0)
    return None


def can_attempt_stage3_target(
    adv_id: str,
    counts: dict[str, int],
    *,
    has_iron_or_better: bool,
    world_memory: Any = None,
    origin: Sequence[float] | None = None,
    dim: str = "overworld",
) -> bool | None:
    """Strict physical readiness gate for Stage 2 -> Stage 3 targets; returns None for other targets."""
    from .stage3_catalog import (
        BLOCKED_STAGE3_ADVANCEMENTS,
        OVERWORLD_ONLY_ADVANCEMENTS,
        OVERWORLD_ONLY_PREFIXES,
        STAGE3_CATALOG,
        has_evidence_for_entry,
    )

    if adv_id in BLOCKED_STAGE3_ADVANCEMENTS:
        return False

    norm_dim = str(dim or "overworld").removeprefix("minecraft:").lower()
    if norm_dim == "the_nether" and (
        adv_id in OVERWORLD_ONLY_ADVANCEMENTS or adv_id.startswith(OVERWORLD_ONLY_PREFIXES)
    ):
        return False

    cat_entry = STAGE3_CATALOG.get(adv_id)
    if (
        cat_entry is not None
        and (cat_entry.evidence_pois or cat_entry.evidence_habitats)
        and adv_id not in {"minecraft:story/lava_bucket", "minecraft:story/form_obsidian"}
    ):
        ok_ev, _ = has_evidence_for_entry(
            cat_entry, world_memory=world_memory, origin=origin, dim=norm_dim, counts=counts
        )
        if not ok_ev:
            return False

    iron_eq = _iron_equiv(counts)
    has_bkt = _has_bucket(counts)
    has_dpick = _has_diamond_pick(counts)

    if adv_id == "minecraft:adventure/trade":
        if not _has_trade_currency(counts):
            return False
        if world_memory is not None and origin is not None:
            anc = _find_nearby_trade_anchor(world_memory, origin, dim)
            return anc is not None and anc[0] == "villager"
        return True

    if adv_id == "minecraft:story/lava_bucket":
        if not (has_bkt or int(counts.get("iron_ingot", 0) or 0) >= 3 or iron_eq >= 3):
            return False
        if world_memory is not None and origin is not None:
            return _find_reachable_lava_poi(world_memory, origin, dim) is not None
        return True

    if adv_id == "minecraft:story/form_obsidian":
        if not (has_dpick or int(counts.get("obsidian", 0) or 0) >= 1):
            return False
        if int(counts.get("obsidian", 0) or 0) >= 1:
            return True
        if world_memory is not None and origin is not None:
            obs_hits = world_memory.query_pois(["obsidian"], origin=origin, dim=dim, limit=1)
            if obs_hits and float(obs_hits[0].get("dist", 999.0)) <= 64.0:
                return True
            if not (has_bkt or iron_eq >= 3):
                return False
            return _find_reachable_lava_poi(world_memory, origin, dim) is not None
        return has_dpick

    if adv_id == "minecraft:story/enchant_item":
        has_table = int(counts.get("enchanting_table", 0) or 0) >= 1
        has_book = (
            int(counts.get("book", 0) or 0) >= 1
            or int(counts.get("bookshelf", 0) or 0) >= 1
            or (
                int(counts.get("leather", 0) or 0) >= 1
                and (int(counts.get("paper", 0) or 0) >= 3 or int(counts.get("sugar_cane", 0) or 0) >= 3)
            )
        )
        can_craft_table = (
            int(counts.get("obsidian", 0) or 0) >= 4
            and int(counts.get("diamond", 0) or 0) >= 2
            and has_book
        )
        has_lapis = int(counts.get("lapis_lazuli", 0) or 0) >= 1
        return (has_table or can_craft_table) and has_lapis

    if adv_id == "minecraft:adventure/shoot_arrow":
        return int(counts.get("bow", 0) or 0) >= 1 and int(counts.get("arrow", 0) or 0) >= 1

    if adv_id == "minecraft:nether/brew_potion":
        return int(counts.get("brewing_stand", 0) or 0) >= 1 or int(counts.get("blaze_rod", 0) or 0) >= 1

    if adv_id == "minecraft:nether/summon_wither":
        skulls = int(counts.get("wither_skeleton_skull", 0) or 0)
        souls = int(counts.get("soul_sand", 0) or 0) + int(counts.get("soul_soil", 0) or 0)
        return skulls >= 3 and souls >= 4

    if adv_id == "minecraft:nether/netherite_armor":
        if int(counts.get("netherite_ingot", 0) or 0) >= 1:
            return True
        debris = int(counts.get("ancient_debris", 0) or 0) + int(counts.get("netherite_scrap", 0) or 0)
        has_tpl = int(counts.get("netherite_upgrade_smithing_template", 0) or 0) >= 1
        return debris >= 4 and has_tpl

    if adv_id == "minecraft:story/enter_the_nether":
        has_steel = int(counts.get("flint_and_steel", 0) or 0) >= 1 or (
            iron_eq >= 1 and int(counts.get("flint", 0) or 0) >= 1
        )
        if int(counts.get("obsidian", 0) or 0) >= 10 and has_steel:
            return True
        if world_memory is not None and origin is not None:
            portal_hits = world_memory.query_pois(["nether_portal"], origin=origin, dim=dim, limit=1)
            if portal_hits and float(portal_hits[0].get("dist", 999.0)) <= 96.0:
                return True
        return False

    return None


def enrich_stage3_target(
    adv_id: str,
    *,
    world_memory: Any,
    bag_counts: dict[str, int],
    chest_counts: dict[str, int],
    origin: Sequence[float] | None,
    dim: str,
) -> tuple[list[str], list[str], bool] | None:
    """World-memory coordinate & safety hint injection for Stage 2 -> Stage 3 targets."""
    if adv_id not in {
        "minecraft:adventure/trade",
        "minecraft:story/lava_bucket",
        "minecraft:story/form_obsidian",
        "minecraft:story/enter_the_nether",
        "minecraft:story/follow_ender_eye",
    }:
        return None

    notes: list[str] = []
    extra_add: list[str] = []
    boosted = False
    combined = {k: int(bag_counts.get(k, 0) or 0) + int(chest_counts.get(k, 0) or 0) for k in set(bag_counts) | set(chest_counts)}

    if adv_id == "minecraft:adventure/trade":
        anchor = _find_nearby_trade_anchor(world_memory, origin, dim)
        cur_list = _trade_currency_summary(combined)
        cur_hint = f"当前可用交易通货：{', '.join(cur_list[:4])}；" if cur_list else ""
        if anchor is not None:
            kind, hit = anchor
            if kind == "villager":
                notes.append(
                    f"[记忆库提权：已探明 villager 聚落位于 {hit['approx_pos']}（距此 {hit['dist']}m，{hit['bearing']}），"
                    f"{cur_hint}前往扫描实体后调 mc_skill_trade 完成交易]"
                )
            else:
                notes.append(
                    f"[记忆库提权：已探明村庄职业方块 {hit['name']}@{hit['pos']}（{hit['dist']}m），"
                    f"{cur_hint}前往寻找有职业村民调 mc_skill_trade 完成交易]"
                )
            extra_add.extend(["mc_skill_trade", "mc_window_view"])
            boosted = bool(cur_list)
        return notes, extra_add, boosted

    if adv_id in {"minecraft:story/lava_bucket", "minecraft:story/form_obsidian"}:
        obs_hits = world_memory.query_pois(["obsidian"], origin=origin, dim=dim, limit=1)
        if adv_id == "minecraft:story/form_obsidian" and obs_hits and _has_diamond_pick(combined):
            o0 = obs_hits[0]
            if origin is None or float(o0.get("dist", 999.0)) <= 64.0:
                notes.append(f"[记忆库地标：已知现成 obsidian@{o0['pos']}（{o0['dist']}m），可直接持钻石镐前往采集]")
                return notes, extra_add, True
        l0 = _find_reachable_lava_poi(world_memory, origin, dim)
        if l0 is not None:
            if adv_id == "minecraft:story/lava_bucket":
                notes.append(
                    f"[记忆库地标：已知可达 lava@{l0['pos']}（{l0['dist']}m，{l0['bearing']}）；"
                    "先安全靠近至 |dy|<=2 干燥岸边取静止源头(level=0)，遇 fluid_blocked_by_wall 侧向挖通，"
                    "地下移动务必传 y 或用 mc_skill_tunnel，严禁调 mc_skill_mine_dfs 找岩浆]"
                )
            else:
                notes.append(
                    f"[记忆库地标：已知可达 lava@{l0['pos']}（{l0['dist']}m，{l0['bearing']}），"
                    "先备好 water_bucket 对静止岩浆旁侧实体方块倒水生成黑曜石，再持钻石镐挖取入包]"
                )
            boosted = True
        return notes, extra_add, boosted

    if adv_id == "minecraft:story/enter_the_nether":
        portal_hits = world_memory.query_pois(["nether_portal", "obsidian"], origin=origin, dim=dim, limit=1)
        if portal_hits and (origin is None or float(portal_hits[0].get("dist", 999.0)) <= 96.0):
            p0 = portal_hits[0]
            notes.append(f"[记忆库地标：已知 {p0['name']}@{p0['pos']}（{p0['dist']}m），优先复用；靠近岩浆块请保持潜行防烫伤]")
            boosted = True
        l0 = _find_reachable_lava_poi(world_memory, origin, dim)
        if l0 is not None:
            notes.append(
                f"[记忆库岩浆：已知可达 lava@{l0['pos']}（{l0['dist']}m），可直接带水桶前往浇铸黑曜石，严禁调 mc_skill_mine_dfs 找岩浆]"
            )
            boosted = True
        return notes, extra_add, boosted

    if adv_id == "minecraft:story/follow_ender_eye":
        ep_hits = world_memory.query_pois(["end_portal_frame"], origin=origin, dim=dim, limit=1)
        if ep_hits and (origin is None or float(ep_hits[0].get("dist", 999.0)) <= 512.0):
            ep0 = ep_hits[0]
            notes.append(
                f"[记忆库要塞直挖（无需末影之眼）：128m 雷达已探明 end_portal_frame@{ep0['pos']}（距此 {ep0['dist']}m），"
                "直接奔赴该坐标上方并定向下挖进入要塞房间即可白拿 +60 分，严禁盲抛末影之眼]"
            )
            boosted = True
        return notes, extra_add, boosted

    return None


def adjust_stage3_tier(
    key: str,
    enriched_pb: Any,
    *,
    cur_dim: str,
    completed: set[str],
    counts: dict[str, int],
    bag_counts: dict[str, int],
    mem_boosted: bool,
    world_memory: Any = None,
    origin: Sequence[float] | None = None,
) -> tuple[Any, bool]:
    """Adjust tier for enter_the_nether, village T0 trade, and Nether proximity routing."""
    if key == "minecraft:story/enter_the_nether" and cur_dim == "overworld":
        if origin is not None and len(origin) >= 3:
            from .stage1_stash import find_village_anchor
            oy = float(origin[1])
            v_anc = find_village_anchor(world_memory) if world_memory is not None else None
            p_note = ""
            if oy < 55.0:
                v_str = f"并优先前往村庄 [{int(v_anc[0])}, {int(v_anc[1])}, {int(v_anc[2])}] 旁平地" if v_anc else ""
                p_note = f"[地表建门硬要求：你当前在地下 y={int(oy)}，严禁在地下矿洞建传送门！请先调 mc_skill_mine_dfs(action='return_collar') 或 mc_skill_staircase(vertical='up', steps=12) 回到地表，{v_str}再调 mc_skill_build_portal()，方便死后从村床秒重进！]\n"
            elif v_anc is not None and math.hypot(float(origin[0]) - v_anc[0], float(origin[2]) - v_anc[2]) > 48.0:
                p_note = f"[村庄旁建门要求：请优先返回村庄据点 [{int(v_anc[0])}, {int(v_anc[1])}, {int(v_anc[2])}] 旁平地再调 mc_skill_build_portal()，方便死后从村床秒重进门并存村桶！]\n"
            if p_note:
                enriched_pb = dataclasses.replace(enriched_pb, task=p_note + enriched_pb.task, post_ensure_task=(p_note + enriched_pb.post_ensure_task) if enriched_pb.post_ensure_task else None)
        if int(counts.get("obsidian", 0) or 0) >= 10 and int(counts.get("flint_and_steel", 0) or 0) >= 1:
            return dataclasses.replace(enriched_pb, tier=0), True
        if _has_diamond_pick(bag_counts) and "minecraft:story/shiny_gear" in completed and mem_boosted:
            return dataclasses.replace(enriched_pb, tier=1), True
    # Promote ready-to-cash T0 village/indoor achievements ahead of unfinished obsidian/nether trips
    if cur_dim == "overworld" and "minecraft:story/shiny_gear" in completed:
        if key in {
            "minecraft:story/enchant_item",
            "minecraft:adventure/use_lodestone",
            "minecraft:adventure/crafters_crafting_crafters",
            "minecraft:husbandry/obtain_netherite_hoe",
            "minecraft:husbandry/wax_on",
            "minecraft:husbandry/wax_off",
            "minecraft:adventure/trim_with_any_armor_pattern",
            "minecraft:nether/brew_potion",
        }:
            return dataclasses.replace(enriched_pb, tier=0), True
        if key == "minecraft:adventure/ol_betsy" and int(counts.get("crossbow", 0) or 0) >= 1 and int(counts.get("arrow", 0) or 0) >= 1:
            return dataclasses.replace(enriched_pb, tier=0), True
        if key == "minecraft:husbandry/plant_seed" and any(
            int(counts.get(s, 0) or 0) >= 1 for s in ("wheat_seeds", "carrot", "potato", "beetroot_seeds")
        ):
            return dataclasses.replace(enriched_pb, tier=0), True
        if key == "minecraft:adventure/trade" and _has_trade_currency(counts) and world_memory is not None and bool(world_memory.query_habitats(["villager"], origin=origin, dim=cur_dim, limit=1)):
            return dataclasses.replace(enriched_pb, tier=0), True
        if key in {
            "minecraft:husbandry/plant_seed",
            "minecraft:husbandry/breed_an_animal",
            "minecraft:adventure/summon_iron_golem",
            "minecraft:husbandry/tactical_fishing",
            "minecraft:husbandry/tame_an_animal",
            "minecraft:husbandry/safely_harvest_honey",
            "minecraft:adventure/ol_betsy",
        } and mem_boosted:
            return dataclasses.replace(enriched_pb, tier=0), True
    if cur_dim == "the_nether":
        if key in {"minecraft:nether/find_fortress", "minecraft:nether/find_bastion"} and not any(
            int(bag_counts.get(p, 0) or 0) > 0 for p in ("wooden_pickaxe", "stone_pickaxe", "iron_pickaxe", "diamond_pickaxe", "netherite_pickaxe")
        ):
            naked_note = "[空手斥候提示：你当前无镐无方块，严禁调 mc_skill_tunnel / mc_dig；若 128m 内已有要塞/堡垒地标请直接跑图逼近，若被悬崖/岩浆阻断请主动跳崖或入岩浆免费回村穿装备再进门！]\n"
            enriched_pb = dataclasses.replace(enriched_pb, task=naked_note + enriched_pb.task)
        if key == "minecraft:nether/obtain_blaze_rod" and "minecraft:nether/find_fortress" in completed:
            return dataclasses.replace(enriched_pb, tier=0), True
        if key == "minecraft:nether/loot_bastion" and "minecraft:nether/find_bastion" in completed:
            return dataclasses.replace(enriched_pb, tier=0), True
        if key == "minecraft:nether/obtain_ancient_debris":
            nether_mains_done = (
                "minecraft:nether/obtain_blaze_rod" in completed
                and "minecraft:nether/loot_bastion" in completed
            )
            debris_seen = False
            if world_memory is not None and hasattr(world_memory, "query_pois"):
                d_hits = world_memory.query_pois(["ancient_debris"], origin=origin, dim="the_nether", limit=1)
                debris_seen = bool(d_hits and float(d_hits[0].get("dist", 999.0)) <= 64.0)
            if not nether_mains_done and not debris_seen:
                return dataclasses.replace(enriched_pb, tier=2), False
        if (
            key == "minecraft:nether/find_fortress"
            and "minecraft:nether/find_bastion" in completed
            and "minecraft:nether/loot_bastion" not in completed
        ):
            return dataclasses.replace(enriched_pb, tier=1), True
        if key == "minecraft:nether/charge_respawn_anchor":
            return dataclasses.replace(enriched_pb, tier=0), True
        # Proximity routing: if 128m radar sees bastion blocks right here and no fortress bricks, grab find_bastion first!
        if (
            key in {"minecraft:nether/find_bastion", "minecraft:nether/find_fortress"}
            and world_memory is not None
            and hasattr(world_memory, "query_pois")
        ):
            b_hits = world_memory.query_pois(
                ["gilded_blackstone", "polished_blackstone_bricks", "cracked_polished_blackstone_bricks", "chiseled_polished_blackstone", "respawn_anchor"],
                origin=origin, dim="the_nether", limit=1,
            )
            f_hits = world_memory.query_pois(["nether_bricks", "nether_brick_fence"], origin=origin, dim="the_nether", limit=1)
            b_near = bool(b_hits and float(b_hits[0].get("dist", 999.0)) <= 128.0)
            f_near = bool(f_hits and float(f_hits[0].get("dist", 999.0)) <= 128.0)
            if b_near and not f_near and "minecraft:nether/find_bastion" not in completed:
                if key == "minecraft:nether/find_bastion":
                    return dataclasses.replace(enriched_pb, tier=0), True
                if key == "minecraft:nether/find_fortress":
                    return dataclasses.replace(enriched_pb, tier=1), True
    return enriched_pb, mem_boosted


HARD_PREEMPT_WHITELIST: frozenset[str] = frozenset(
    {
        "minecraft:husbandry/axolotl_in_a_bucket",
        "minecraft:adventure/spyglass_at_parrot",
        "minecraft:adventure/spyglass_at_ghast",
    }
)


def _entity_near(
    wm: Any,
    entity_type: str,
    *,
    pos: Sequence[float],
    dim: str,
    max_dist: float,
    nearby_entities: Sequence[dict[str, Any]] | None = None,
) -> bool:
    """Check whether a fleeting target entity is currently observed within `max_dist`."""
    if nearby_entities:
        for ent in nearby_entities:
            if not isinstance(ent, dict):
                continue
            name = str(ent.get("name") or ent.get("type") or "").removeprefix("minecraft:").lower()
            if name != entity_type:
                continue
            dist = ent.get("distance")
            if isinstance(dist, (int, float)) and float(dist) <= max_dist:
                return True
            epos = ent.get("pos")
            if isinstance(epos, (list, tuple)) and len(epos) >= 3:
                d = math.dist(
                    (float(pos[0]), float(pos[1]), float(pos[2])),
                    (float(epos[0]), float(epos[1]), float(epos[2])),
                )
                if d <= max_dist:
                    return True
    if wm is not None and hasattr(wm, "query_habitats"):
        hits = wm.query_habitats([entity_type], origin=pos, dim=dim, limit=1)
        if hits and float(hits[0].get("dist", 999.0)) <= max_dist:
            return True
    return False


def detect_stage3_surface_preempt(
    *,
    current_key: str,
    pos: Sequence[float],
    norm_dim: str,
    completed_advs: set[str],
    combined_counts: dict[str, int],
    cooldowns: dict[str, float],
    wm: Any,
    surface_confirmed_fn: Callable[[], bool],
    nearby_entities: Sequence[dict[str, Any]] | None = None,
    hostile_melee_near: bool = False,
) -> str | None:
    """Detect only the 3 ultra-narrow fleeting hard-preempt whitelist events.

    Static/frequent targets (villagers, lava pools, pumpkins, bee nests, portals)
    are NEVER hard-preempted; they are recorded in WorldMemory for next-trip weighting.
    """
    _ = surface_confirmed_fn  # retained for call-site compatibility
    now = time.monotonic()

    # 1) Axolotl + water_bucket -> husbandry/axolotl_in_a_bucket (+30)
    axolotl_id = "minecraft:husbandry/axolotl_in_a_bucket"
    if (
        norm_dim == "overworld"
        and axolotl_id != current_key
        and axolotl_id not in completed_advs
        and cooldowns.get(axolotl_id, 0.0) <= now
        and int(combined_counts.get("water_bucket", 0) or 0) >= 1
        and _entity_near(wm, "axolotl", pos=pos, dim=norm_dim, max_dist=24.0, nearby_entities=nearby_entities)
    ):
        return axolotl_id

    has_spyglass = int(combined_counts.get("spyglass", 0) or 0) >= 1
    if not has_spyglass:
        return None

    # 2) Parrot + spyglass -> adventure/spyglass_at_parrot (+15)
    parrot_id = "minecraft:adventure/spyglass_at_parrot"
    if (
        norm_dim == "overworld"
        and parrot_id != current_key
        and parrot_id not in completed_advs
        and cooldowns.get(parrot_id, 0.0) <= now
        and _entity_near(wm, "parrot", pos=pos, dim=norm_dim, max_dist=32.0, nearby_entities=nearby_entities)
    ):
        return parrot_id

    # 3) Ghast + spyglass (when not under melee pressure) -> adventure/spyglass_at_ghast (+15)
    ghast_id = "minecraft:adventure/spyglass_at_ghast"
    if (
        norm_dim == "the_nether"
        and not hostile_melee_near
        and ghast_id != current_key
        and ghast_id not in completed_advs
        and cooldowns.get(ghast_id, 0.0) <= now
        and _entity_near(wm, "ghast", pos=pos, dim=norm_dim, max_dist=48.0, nearby_entities=nearby_entities)
    ):
        return ghast_id

    return None


def should_fast_cooldown_stage3(key: str, status: str) -> bool:
    """Trigger 1-strike cooldown on Stage 3 resource targets after non-transient failures."""
    return key in STAGE3_FAST_COOLDOWN_TARGETS and status in {"answered", "limit_reached", "timeout"}

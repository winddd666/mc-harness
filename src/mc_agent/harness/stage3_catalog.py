"""Stage 3 prior-tiered achievement catalog, evidence gating, and multiplayer night-mining router."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence

from mc_agent.skills.macro.loadout_skill import evaluate_loadout_gate_check

# API-unsupported or ultra-low-ROI advancements excluded from blind scheduling.
# Note: rare-biome/structure achievements (meadows jukebox, armadillo, sherd, honey, sculk, trials, stronghold)
# are NOT hard-blocked here — they are condition-gated via STAGE3_CATALOG + has_evidence_for_entry().
BLOCKED_STAGE3_ADVANCEMENTS: frozenset[str] = frozenset(
    {
        "minecraft:husbandry/make_a_sign_glow",
        "minecraft:husbandry/place_dried_ghast_in_water",
        "minecraft:husbandry/froglights",
        "minecraft:husbandry/leash_all_frog_variants",
        "minecraft:adventure/sniper_duel",
        "minecraft:adventure/arbalistic",
        "minecraft:adventure/two_birds_one_arrow",
        "minecraft:adventure/bullseye",
        "minecraft:adventure/trade_at_world_height",
        "minecraft:adventure/totem_of_undying",
        "minecraft:adventure/hero_of_the_village",
        "minecraft:adventure/revaulting",
        "minecraft:story/cure_zombie_villager",
        "minecraft:nether/get_wither_skull",
        "minecraft:nether/summon_wither",
        "minecraft:nether/create_beacon",
        "minecraft:nether/create_full_beacon",
        "minecraft:nether/distract_piglin",
        "minecraft:nether/uneasy_alliance",
        "minecraft:nether/all_potions",
        "minecraft:nether/all_effects",
        "minecraft:nether/ride_strider_in_overworld_lava",
    }
)

# Overworld-only advancements that must NEVER be dispatched while the bot is in `the_nether`.
OVERWORLD_ONLY_PREFIXES: tuple[str, ...] = ("minecraft:husbandry/",)
OVERWORLD_ONLY_ADVANCEMENTS: frozenset[str] = frozenset(
    {
        "minecraft:adventure/avoid_vibration",
        "minecraft:adventure/minecraft_trials_edition",
        "minecraft:adventure/spyglass_at_parrot",
        "minecraft:adventure/brush_armadillo",
        "minecraft:adventure/salvage_sherd",
        "minecraft:adventure/craft_decorated_pot_using_only_sherds",
        "minecraft:adventure/play_jukebox_in_meadows",
        "minecraft:adventure/trade",
        "minecraft:adventure/sleep_in_bed",
        "minecraft:adventure/summon_iron_golem",
        "minecraft:adventure/use_lodestone",
        "minecraft:adventure/crafters_crafting_crafters",
        "minecraft:adventure/read_power_of_chiseled_bookshelf",
        "minecraft:adventure/ol_betsy",
        "minecraft:adventure/shoot_arrow",
        "minecraft:adventure/heart_transplanter",
        "minecraft:adventure/under_lock_and_key",
        "minecraft:adventure/voluntary_exile",
        "minecraft:adventure/whos_the_pillager_now",
        "minecraft:adventure/throw_trident",
        "minecraft:adventure/kill_mob_near_sculk_catalyst",
        "minecraft:adventure/walk_on_powder_snow_with_leather_boots",
        "minecraft:adventure/who_needs_rockets",
        "minecraft:adventure/lighten_up",
        "minecraft:adventure/fall_from_world_height",
        "minecraft:adventure/honey_block_slide",
        "minecraft:story/deflect_arrow",
        "minecraft:story/enchant_item",
        "minecraft:story/lava_bucket",
        "minecraft:story/form_obsidian",
        "minecraft:story/enter_the_nether",
        "minecraft:story/mine_diamond",
        "minecraft:story/obtain_armor",
        "minecraft:story/shiny_gear",
        "minecraft:story/follow_ender_eye",
        "minecraft:story/enter_the_end",
    }
)

STAGE3_CATALOG_KEYS: frozenset[str] = frozenset(
    {
        "stage3_night_underground_mine",
        "stage3_craft_spyglass",
        "stage3_craft_golden_boots",
        "stage3_reenter_nether_portal",
        "stage3_naked_scout",
    }
)


@dataclass(frozen=True)
class Stage3CatalogEntry:
    adv_id: str
    points: int
    danger_tier: str  # "T0" | "T1" | "T2" | "T3"
    pool: str  # "core" | "probe" | "evidence"
    indoor_night_ok: bool = False
    combat_needed: bool = False
    evidence_pois: tuple[str, ...] = ()
    evidence_habitats: tuple[str, ...] = ()
    max_evidence_dist: float = 96.0


STAGE3_CATALOG: dict[str, Stage3CatalogEntry] = {
    # --- High-certainty core ---
    "minecraft:adventure/trade": Stage3CatalogEntry("minecraft:adventure/trade", 15, "T0", "core", indoor_night_ok=True),
    "minecraft:husbandry/plant_seed": Stage3CatalogEntry("minecraft:husbandry/plant_seed", 5, "T0", "core", indoor_night_ok=True),
    "minecraft:adventure/use_lodestone": Stage3CatalogEntry("minecraft:adventure/use_lodestone", 15, "T0", "core", indoor_night_ok=True),
    "minecraft:story/enchant_item": Stage3CatalogEntry("minecraft:story/enchant_item", 30, "T0", "core", indoor_night_ok=True),
    "minecraft:nether/brew_potion": Stage3CatalogEntry("minecraft:nether/brew_potion", 15, "T0", "core", indoor_night_ok=True),
    "minecraft:adventure/ol_betsy": Stage3CatalogEntry("minecraft:adventure/ol_betsy", 15, "T0", "core", indoor_night_ok=True),
    "minecraft:adventure/shoot_arrow": Stage3CatalogEntry("minecraft:adventure/shoot_arrow", 5, "T0", "core", indoor_night_ok=True),
    "minecraft:story/lava_bucket": Stage3CatalogEntry("minecraft:story/lava_bucket", 15, "T1", "core", evidence_pois=("lava",)),
    "minecraft:story/form_obsidian": Stage3CatalogEntry("minecraft:story/form_obsidian", 15, "T2", "core"),
    "minecraft:story/enter_the_nether": Stage3CatalogEntry("minecraft:story/enter_the_nether", 30, "T3", "core", indoor_night_ok=True),
    "minecraft:nether/find_fortress": Stage3CatalogEntry("minecraft:nether/find_fortress", 30, "T3", "core", indoor_night_ok=True),
    "minecraft:nether/obtain_blaze_rod": Stage3CatalogEntry("minecraft:nether/obtain_blaze_rod", 30, "T3", "core", indoor_night_ok=True, combat_needed=True),
    "minecraft:nether/find_bastion": Stage3CatalogEntry("minecraft:nether/find_bastion", 30, "T3", "core", indoor_night_ok=True),
    "minecraft:nether/loot_bastion": Stage3CatalogEntry("minecraft:nether/loot_bastion", 30, "T3", "core", indoor_night_ok=True),
    # --- Probe pool (test live success rate before keeping or demoting) ---
    "minecraft:adventure/summon_iron_golem": Stage3CatalogEntry(
        "minecraft:adventure/summon_iron_golem", 30, "T0", "probe", indoor_night_ok=True,
        evidence_pois=("pumpkin", "carved_pumpkin"), max_evidence_dist=128.0,
    ),
    "minecraft:adventure/crafters_crafting_crafters": Stage3CatalogEntry(
        "minecraft:adventure/crafters_crafting_crafters", 15, "T0", "probe", indoor_night_ok=True,
    ),
    "minecraft:adventure/read_power_of_chiseled_bookshelf": Stage3CatalogEntry(
        "minecraft:adventure/read_power_of_chiseled_bookshelf", 15, "T0", "probe", indoor_night_ok=True,
    ),
    # --- Evidence-gated opportunistic pool (never blind-search without WorldMemory evidence) ---
    "minecraft:husbandry/tactical_fishing": Stage3CatalogEntry(
        "minecraft:husbandry/tactical_fishing", 15, "T1", "evidence",
        evidence_habitats=("cod", "salmon", "tropical_fish"), max_evidence_dist=96.0,
    ),
    "minecraft:husbandry/tame_an_animal": Stage3CatalogEntry(
        "minecraft:husbandry/tame_an_animal", 15, "T1", "evidence",
        evidence_habitats=("cat", "wolf"), max_evidence_dist=96.0,
    ),
    "minecraft:husbandry/breed_an_animal": Stage3CatalogEntry(
        "minecraft:husbandry/breed_an_animal", 5, "T1", "evidence",
        evidence_habitats=("cow", "sheep", "pig", "chicken"), max_evidence_dist=64.0,
    ),
    "minecraft:husbandry/safely_harvest_honey": Stage3CatalogEntry(
        "minecraft:husbandry/safely_harvest_honey", 15, "T1", "evidence",
        evidence_pois=("bee_nest", "beehive"), max_evidence_dist=256.0,
    ),
    "minecraft:adventure/avoid_vibration": Stage3CatalogEntry(
        "minecraft:adventure/avoid_vibration", 15, "T2", "evidence",
        evidence_pois=("sculk_catalyst", "sculk_shrieker", "sculk_sensor"), max_evidence_dist=256.0,
    ),
    "minecraft:adventure/minecraft_trials_edition": Stage3CatalogEntry(
        "minecraft:adventure/minecraft_trials_edition", 30, "T2", "evidence",
        evidence_pois=("trial_spawner", "vault"), max_evidence_dist=256.0,
    ),
    "minecraft:adventure/brush_armadillo": Stage3CatalogEntry(
        "minecraft:adventure/brush_armadillo", 15, "T1", "evidence",
        evidence_habitats=("armadillo",), max_evidence_dist=256.0,
    ),
    "minecraft:adventure/salvage_sherd": Stage3CatalogEntry(
        "minecraft:adventure/salvage_sherd", 15, "T1", "evidence",
        evidence_pois=("suspicious_sand", "suspicious_gravel"), max_evidence_dist=256.0,
    ),
    "minecraft:adventure/play_jukebox_in_meadows": Stage3CatalogEntry(
        "minecraft:adventure/play_jukebox_in_meadows", 30, "T1", "evidence",
        evidence_pois=("jukebox",), max_evidence_dist=256.0,
    ),
    "minecraft:story/follow_ender_eye": Stage3CatalogEntry(
        "minecraft:story/follow_ender_eye", 60, "T2", "evidence",
        evidence_pois=("end_portal_frame",), max_evidence_dist=512.0,
    ),
    # --- Remaining root-child & item-driven gates (never blind-search without item/POI evidence) ---
    "minecraft:adventure/trim_with_any_armor_pattern": Stage3CatalogEntry(
        "minecraft:adventure/trim_with_any_armor_pattern", 30, "T0", "evidence", indoor_night_ok=True,
        evidence_pois=("smithing_table",), max_evidence_dist=256.0,
    ),
    "minecraft:adventure/voluntary_exile": Stage3CatalogEntry(
        "minecraft:adventure/voluntary_exile", 30, "T2", "evidence", combat_needed=True,
        evidence_habitats=("pillager",), max_evidence_dist=128.0,
    ),
    "minecraft:adventure/heart_transplanter": Stage3CatalogEntry(
        "minecraft:adventure/heart_transplanter", 30, "T2", "evidence",
        evidence_pois=("creaking_heart",), max_evidence_dist=256.0,
    ),
    "minecraft:adventure/spyglass_at_parrot": Stage3CatalogEntry(
        "minecraft:adventure/spyglass_at_parrot", 15, "T1", "evidence",
        evidence_habitats=("parrot",), max_evidence_dist=96.0,
    ),
    "minecraft:adventure/under_lock_and_key": Stage3CatalogEntry(
        "minecraft:adventure/under_lock_and_key", 30, "T2", "evidence",
        evidence_pois=("vault",), max_evidence_dist=256.0,
    ),
    "minecraft:husbandry/allay_deliver_item_to_player": Stage3CatalogEntry(
        "minecraft:husbandry/allay_deliver_item_to_player", 30, "T1", "evidence",
        evidence_habitats=("allay",), max_evidence_dist=128.0,
    ),
    "minecraft:husbandry/obtain_sniffer_egg": Stage3CatalogEntry(
        "minecraft:husbandry/obtain_sniffer_egg", 30, "T2", "evidence",
        evidence_pois=("suspicious_sand",), max_evidence_dist=256.0,
    ),
    "minecraft:husbandry/ride_a_boat_with_a_goat": Stage3CatalogEntry(
        "minecraft:husbandry/ride_a_boat_with_a_goat", 30, "T1", "evidence",
        evidence_habitats=("goat",), max_evidence_dist=128.0,
    ),
    "minecraft:husbandry/silk_touch_nest": Stage3CatalogEntry(
        "minecraft:husbandry/silk_touch_nest", 30, "T1", "evidence",
        evidence_pois=("bee_nest", "beehive"), max_evidence_dist=256.0,
    ),
    "minecraft:husbandry/tadpole_in_a_bucket": Stage3CatalogEntry(
        "minecraft:husbandry/tadpole_in_a_bucket", 30, "T1", "evidence",
        evidence_habitats=("tadpole",), max_evidence_dist=128.0,
    ),
    "minecraft:husbandry/obtain_netherite_hoe": Stage3CatalogEntry(
        "minecraft:husbandry/obtain_netherite_hoe", 60, "T0", "evidence", indoor_night_ok=True,
        evidence_pois=("smithing_table",), max_evidence_dist=256.0,
    ),
    "minecraft:husbandry/wax_on": Stage3CatalogEntry(
        "minecraft:husbandry/wax_on", 15, "T0", "evidence", indoor_night_ok=True,
        evidence_pois=("bee_nest", "beehive"), max_evidence_dist=256.0,
    ),
    "minecraft:husbandry/wax_off": Stage3CatalogEntry(
        "minecraft:husbandry/wax_off", 5, "T0", "evidence", indoor_night_ok=True,
        evidence_pois=("bee_nest", "beehive"), max_evidence_dist=256.0,
    ),
    "minecraft:nether/ride_strider": Stage3CatalogEntry(
        "minecraft:nether/ride_strider", 30, "T2", "evidence",
        evidence_habitats=("strider",), max_evidence_dist=96.0,
    ),
    "minecraft:nether/obtain_crying_obsidian": Stage3CatalogEntry(
        "minecraft:nether/obtain_crying_obsidian", 30, "T1", "evidence",
        evidence_pois=("crying_obsidian",), max_evidence_dist=128.0,
    ),
    "minecraft:nether/charge_respawn_anchor": Stage3CatalogEntry(
        "minecraft:nether/charge_respawn_anchor", 30, "T1", "evidence", indoor_night_ok=True,
        evidence_pois=("crying_obsidian",), max_evidence_dist=256.0,
    ),
    "minecraft:adventure/throw_trident": Stage3CatalogEntry(
        "minecraft:adventure/throw_trident", 30, "T1", "evidence",
        evidence_pois=("__require_trident__",), max_evidence_dist=0.0,
    ),
    "minecraft:adventure/whos_the_pillager_now": Stage3CatalogEntry(
        "minecraft:adventure/whos_the_pillager_now", 30, "T1", "evidence",
        evidence_habitats=("pillager",), max_evidence_dist=96.0, combat_needed=True,
    ),
    "minecraft:adventure/spyglass_at_ghast": Stage3CatalogEntry(
        "minecraft:adventure/spyglass_at_ghast", 15, "T1", "evidence",
        evidence_habitats=("ghast",), max_evidence_dist=96.0,
    ),
    "minecraft:adventure/kill_mob_near_sculk_catalyst": Stage3CatalogEntry(
        "minecraft:adventure/kill_mob_near_sculk_catalyst", 30, "T1", "evidence",
        evidence_pois=("sculk_catalyst",), max_evidence_dist=96.0, combat_needed=True,
    ),
    "minecraft:adventure/walk_on_powder_snow_with_leather_boots": Stage3CatalogEntry(
        "minecraft:adventure/walk_on_powder_snow_with_leather_boots", 15, "T1", "evidence",
        evidence_pois=("powder_snow",), max_evidence_dist=96.0,
    ),
    "minecraft:adventure/lighten_up": Stage3CatalogEntry(
        "minecraft:adventure/lighten_up", 15, "T1", "evidence",
        evidence_pois=("copper_bulb", "exposed_copper_bulb", "weathered_copper_bulb", "oxidized_copper_bulb"), max_evidence_dist=96.0,
    ),
    "minecraft:adventure/who_needs_rockets": Stage3CatalogEntry(
        "minecraft:adventure/who_needs_rockets", 30, "T1", "evidence",
        evidence_pois=("trial_spawner", "vault"), max_evidence_dist=96.0,
    ),
    "minecraft:adventure/craft_decorated_pot_using_only_sherds": Stage3CatalogEntry(
        "minecraft:adventure/craft_decorated_pot_using_only_sherds", 30, "T1", "evidence",
        evidence_pois=("suspicious_sand", "suspicious_gravel"), max_evidence_dist=128.0,
    ),
    "minecraft:husbandry/axolotl_in_a_bucket": Stage3CatalogEntry(
        "minecraft:husbandry/axolotl_in_a_bucket", 30, "T1", "evidence",
        evidence_habitats=("axolotl",), max_evidence_dist=96.0,
    ),
    "minecraft:husbandry/kill_axolotl_target": Stage3CatalogEntry(
        "minecraft:husbandry/kill_axolotl_target", 30, "T2", "evidence",
        evidence_habitats=("axolotl",), max_evidence_dist=96.0, combat_needed=True,
    ),
    "minecraft:husbandry/remove_wolf_armor": Stage3CatalogEntry(
        "minecraft:husbandry/remove_wolf_armor", 30, "T2", "evidence",
        evidence_habitats=("armadillo",), max_evidence_dist=128.0,
    ),
    "minecraft:husbandry/repair_wolf_armor": Stage3CatalogEntry(
        "minecraft:husbandry/repair_wolf_armor", 30, "T2", "evidence",
        evidence_habitats=("armadillo",), max_evidence_dist=128.0,
    ),
    "minecraft:nether/netherite_armor": Stage3CatalogEntry(
        "minecraft:nether/netherite_armor", 100, "T2", "evidence",
        evidence_pois=("ancient_debris",), max_evidence_dist=64.0,
    ),
    "minecraft:nether/explore_nether": Stage3CatalogEntry(
        "minecraft:nether/explore_nether", 30, "T2", "evidence",
        evidence_habitats=("strider",), max_evidence_dist=96.0,
    ),
    "minecraft:adventure/fall_from_world_height": Stage3CatalogEntry(
        "minecraft:adventure/fall_from_world_height", 60, "T2", "evidence",
        evidence_pois=("__late_game_world_height__",), max_evidence_dist=0.0,
    ),
    "minecraft:adventure/honey_block_slide": Stage3CatalogEntry(
        "minecraft:adventure/honey_block_slide", 15, "T1", "evidence",
        evidence_pois=("bee_nest", "beehive"), max_evidence_dist=256.0,
    ),
    "minecraft:nether/return_to_sender": Stage3CatalogEntry(
        "minecraft:nether/return_to_sender", 30, "T2", "evidence",
        evidence_habitats=("ghast",), max_evidence_dist=96.0, combat_needed=True,
    ),
    "minecraft:story/deflect_arrow": Stage3CatalogEntry(
        "minecraft:story/deflect_arrow", 15, "T1", "evidence", combat_needed=True,
    ),
}


def has_evidence_for_entry(
    entry: Stage3CatalogEntry,
    *,
    world_memory: Any,
    origin: Sequence[float] | None,
    dim: str,
    counts: dict[str, int],
) -> tuple[bool, float]:
    """Return `(has_evidence, best_dist_m)` for condition/item/evidence-gated catalog entries."""
    aid = entry.adv_id

    # Item-in-hand/barrel satisfies pumpkin evidence directly for iron golem
    if aid == "minecraft:adventure/summon_iron_golem":
        if int(counts.get("pumpkin", 0) or 0) >= 1 or int(counts.get("carved_pumpkin", 0) or 0) >= 1:
            return True, 0.0

    # Music disc in bag/barrel is mandatory for play_jukebox_in_meadows
    if aid == "minecraft:adventure/play_jukebox_in_meadows":
        has_disc = any(k.startswith("music_disc_") and int(v or 0) >= 1 for k, v in counts.items())
        return (True, 0.0) if has_disc else (False, 999.0)

    # Armor trim: requires at least one armor trim smithing template in bag/barrel
    if aid == "minecraft:adventure/trim_with_any_armor_pattern":
        has_trim = any(k.endswith("_armor_trim_smithing_template") and int(v or 0) >= 1 for k, v in counts.items())
        return (True, 0.0) if has_trim else (False, 999.0)

    # 1-ingot Netherite Hoe (+60!): requires template + (1 netherite_ingot OR >=4 debris/scrap)
    if aid == "minecraft:husbandry/obtain_netherite_hoe":
        has_tpl = int(counts.get("netherite_upgrade_smithing_template", 0) or 0) >= 1
        has_ingot = int(counts.get("netherite_ingot", 0) or 0) >= 1
        debris_eq = int(counts.get("ancient_debris", 0) or 0) + int(counts.get("netherite_scrap", 0) or 0)
        return (True, 0.0) if (has_tpl and (has_ingot or debris_eq >= 4)) else (False, 999.0)

    # Wax on / off (+20 total): requires honeycomb in bag/barrel (plus copper)
    if aid in {"minecraft:husbandry/wax_on", "minecraft:husbandry/wax_off"}:
        has_comb = int(counts.get("honeycomb", 0) or 0) >= 1
        has_copper = (
            int(counts.get("copper_block", 0) or 0) >= 1
            or int(counts.get("copper_ingot", 0) or 0) >= 9
            or int(counts.get("raw_copper", 0) or 0) >= 9
        )
        return (True, 0.0) if (has_comb and has_copper) else (False, 999.0)

    # Charge respawn anchor (+30): requires (respawn_anchor or >=6 crying_obsidian) + >=4 glowstone
    if aid == "minecraft:nether/charge_respawn_anchor":
        has_anchor = int(counts.get("respawn_anchor", 0) or 0) >= 1 or int(counts.get("crying_obsidian", 0) or 0) >= 6
        has_glow = int(counts.get("glowstone", 0) or 0) >= 4 or int(counts.get("glowstone_dust", 0) or 0) >= 16
        return (True, 0.0) if (has_anchor and has_glow) else (False, 999.0)

    # Under lock and key (+30): requires trial_key in bag/barrel AND vault POI in WorldMemory
    if aid == "minecraft:adventure/under_lock_and_key":
        if int(counts.get("trial_key", 0) or 0) < 1 and int(counts.get("ominous_trial_key", 0) or 0) < 1:
            return False, 999.0

    # Spyglass at parrot (+15): requires spyglass in bag/barrel AND parrot habitat
    if aid == "minecraft:adventure/spyglass_at_parrot":
        if int(counts.get("spyglass", 0) or 0) < 1:
            return False, 999.0

    # Ride strider (+30): requires saddle + warped_fungus_on_a_stick (or saddle + warped_fungus) AND strider habitat
    if aid == "minecraft:nether/ride_strider":
        if int(counts.get("saddle", 0) or 0) < 1:
            return False, 999.0

    # Silk touch nest (+30): never blind-attempt without explicit silk_touch book/tool (not reliably detectable in plain counts)
    if aid == "minecraft:husbandry/silk_touch_nest":
        return False, 999.0

    # Stronghold: unlocked either by >=12 ender_eye OR passive radar spotting end_portal_frame (0 eyes!)
    if aid == "minecraft:story/follow_ender_eye":
        if int(counts.get("ender_eye", 0) or 0) >= 12:
            return True, 0.0

    if not entry.evidence_pois and not entry.evidence_habitats:
        return True, 0.0
    if world_memory is None:
        return False, 999.0

    best = 999.0
    if entry.evidence_pois and hasattr(world_memory, "query_pois"):
        hits = world_memory.query_pois(list(entry.evidence_pois), origin=origin, dim=dim, limit=1)
        if hits:
            best = min(best, float(hits[0].get("dist", 999.0)))
    if entry.evidence_habitats and hasattr(world_memory, "query_habitats"):
        hits = world_memory.query_habitats(list(entry.evidence_habitats), origin=origin, dim=dim, limit=1)
        if hits:
            best = min(best, float(hits[0].get("dist", 999.0)))
    return best <= entry.max_evidence_dist, best


def is_allowed_at_night(adv_id: str) -> bool:
    """In multiplayer servers beds cannot skip night; only T0 indoor or T2/T3 trips run at night."""
    entry = STAGE3_CATALOG.get(adv_id)
    if entry is None:
        return True
    return entry.indoor_night_ok or entry.danger_tier in {"T0", "T2", "T3"}


def should_expose_combat_tool(adv_id: str) -> bool:
    """Expose `mc_skill_combat` ONLY on explicit combat/mob-drop trips."""
    entry = STAGE3_CATALOG.get(adv_id)
    return bool(entry and entry.combat_needed)


def collect_stage3_catalog_candidates(
    *,
    v_anchor: Sequence[float],
    vb: list[int] | None,
    world_memory: Any,
    completed: set[str],
    bag_counts: dict[str, int],
    counts: dict[str, int],
    origin_pos: Sequence[float] | None,
    is_dusk_or_night: bool,
    is_cooled: Callable[[str], bool],
) -> list[tuple[tuple[int, int, int, str], Any]]:
    """Generate multiplayer night-mining & spyglass-craft targets for Stage 3 home loop."""
    from .curriculum import CurriculumTarget

    out: list[tuple[tuple[int, int, int, str], Any]] = []
    vx, vy, vz = int(round(v_anchor[0])), int(round(v_anchor[1])), int(round(v_anchor[2]))
    has_pick = any(
        int(counts.get(k, 0) or 0) > 0
        for k in ("diamond_pickaxe", "iron_pickaxe", "netherite_pickaxe")
    )

    # 1) Opportunistic 0-risk spyglass craft once amethyst_shard + 2 copper are available
    if (
        int(counts.get("spyglass", 0) or 0) < 1
        and int(counts.get("amethyst_shard", 0) or 0) >= 1
        and (int(counts.get("copper_ingot", 0) or 0) + int(counts.get("raw_copper", 0) or 0)) >= 2
        and not is_cooled("stage3_craft_spyglass")
    ):
        out.append((
            (1, 0, -24, "stage3_craft_spyglass"),
            CurriculumTarget(
                key="stage3_craft_spyglass",
                title="Stage 3 居家顺手合成：望远镜（解锁恶魂/鹦鹉白捡分）",
                points=15,
                tier=1,
                budget_class="short",
                pre_ensure=(),
                extra_tools=("mc_skill_prepare_loadout", "mc_skill_craft_gear"),
                advancement_id=None,
                task=(
                    f"[居家 T0 零风险合成] 已有 amethyst_shard 与铜，合 1 把 spyglass 随身常驻：\n"
                    f"1) 若材料在村桶 {vb} 内先调 mc_skill_prepare_loadout 取出；\n"
                    "2) 调 mc_skill_craft_gear('spyglass') 合出望远镜即可结集。"
                ),
            ),
        ))

    # 1.2) Opportunistic 0-risk golden_boots craft once >=4 gold is available (Piglin neutrality in Nether)
    has_gold_armor = any(
        int(counts.get(k, 0) or 0) >= 1
        for k in ("golden_boots", "golden_helmet", "golden_chestplate", "golden_leggings")
    )
    if (
        not has_gold_armor
        and (int(counts.get("gold_ingot", 0) or 0) + int(counts.get("raw_gold", 0) or 0)) >= 4
        and not is_cooled("stage3_craft_golden_boots")
    ):
        out.append((
            (1, 0, -26, "stage3_craft_golden_boots"),
            CurriculumTarget(
                key="stage3_craft_golden_boots",
                title="Stage 3 居家顺手合成：金靴子（进下界防猪灵敌对）",
                points=15,
                tier=1,
                budget_class="short",
                pre_ensure=(),
                extra_tools=("mc_skill_prepare_loadout", "mc_skill_craft_gear", "mc_skill_smelt"),
                advancement_id=None,
                task=(
                    f"[居家 T0 防猪灵备装] 已有 >=4 金锭/粗金但暂无金甲，合 1 双 golden_boots 供下界防猪灵敌对：\n"
                    f"1) 若金锭/粗金在村桶 {vb} 内先取出，粗金则调 mc_skill_smelt 烧成 4 个 gold_ingot；\n"
                    "2) 调 mc_skill_craft_gear('golden_boots') 合出金靴子即可结集。"
                ),
            ),
        ))

    # 1.5) Re-enter existing Nether portal after dying back to overworld while high-value Nether goals remain
    _CORE_NETHER_GOALS = (
        "minecraft:nether/find_fortress",
        "minecraft:nether/obtain_blaze_rod",
        "minecraft:nether/find_bastion",
        "minecraft:nether/obtain_ancient_debris",
        "minecraft:nether/loot_bastion",
    )
    if (
        "minecraft:story/enter_the_nether" in completed
        and any(g not in completed for g in _CORE_NETHER_GOALS)
        and has_pick
        and world_memory is not None
        and hasattr(world_memory, "query_pois")
        and not is_cooled("stage3_reenter_nether_portal")
    ):
        p_hits = world_memory.query_pois(["nether_portal"], origin=origin_pos, dim="overworld", limit=1)
        if p_hits and float(p_hits[0].get("dist", 999.0)) <= 256.0:
            ppos = p_hits[0].get("pos")
            pdist = p_hits[0].get("dist", 0)
            barrel_line = (
                f"0) 若背包缺食物/护甲/武器/垫脚块，先到村桶 {vb} 调 mc_skill_prepare_loadout(danger_tier='T3') 取基础装备；\n"
                if vb is not None
                else ""
            )
            out.append((
                (0, 0, -45, "stage3_reenter_nether_portal"),
                CurriculumTarget(
                    key="stage3_reenter_nether_portal",
                    title="Stage 3 重返已有下界传送门继续收割下界高分",
                    points=45,
                    tier=0,
                    budget_class="short",
                    pre_ensure=(),
                    extra_tools=("mc_skill_prepare_loadout", "mc_move_to"),
                    advancement_id=None,
                    task=(
                        f"[重返已有下界传送门] 主世界已有激活传送门 nether_portal@{ppos}（距此 {pdist}m），下界仍有高分成就未完成：\n"
                        + barrel_line
                        + f"1) 直接 mc_move_to(x={int(ppos[0])}, y={int(ppos[1])}, z={int(ppos[2])}, range=1, allow_partial=True) 走到门框内并站稳等待切维；\n"
                        "2) 用 mc_status 核对 dimension == 'the_nether' 即完成本集。"
                    ),
                ),
            ))

    # 1.7) 0-LLM Naked Suicide Scout: once bed is bound & village barrel exists, run a 3m zero-risk
    #      128m-radar sweep to light up strongholds/trials/deep dark/beehives/pumpkins/geodes/lava in WorldMemory.
    #      Promoted ahead of obsidian digging when preparing for Nether without a known nearby lava/portal POI!
    if (
        ("minecraft:adventure/sleep_in_bed" in completed or bool(getattr(world_memory, "bed_spawn", None)) or bool(getattr(world_memory, "bed_positions", None)))
        and vb is not None
        and world_memory is not None
        and not is_cooled("stage3_naked_scout")
    ):
        _scout_targets = {"end_portal_frame", "trial_spawner", "vault", "sculk_catalyst", "bee_nest", "amethyst_cluster", "crying_obsidian", "pumpkin"}
        known_special = sum(
            1 for e in getattr(world_memory, "pois", {}).values()
            if getattr(e, "dim", "") == "overworld" and getattr(e, "name", "") in _scout_targets
        )
        need_pre_nether_scout = (
            "minecraft:story/enter_the_nether" not in completed
            and int(counts.get("obsidian", 0) or 0) < 10
            and not (
                hasattr(world_memory, "query_pois")
                and (
                    (h := world_memory.query_pois(["lava", "nether_portal"], origin=origin_pos or [0.0, 64.0, 0.0], dim="overworld", limit=1))
                    and float(h[0].get("dist", 999.0)) <= 96.0
                )
            )
        )
        if need_pre_nether_scout or known_special < 3:
            scout_prio = -32 if need_pre_nether_scout else -28
            out.append((
                (1, 0, scout_prio, "stage3_naked_scout"),
                CurriculumTarget(
                    key="stage3_naked_scout",
                    title="Stage 3 0-LLM 进下界前斥候开图（存桶零战损 r=128 扫地表岩浆/废弃门/地标）",
                    points=30,
                    tier=1,
                    budget_class="short",
                    pre_ensure=(),
                    extra_tools=("mc_skill_container",),
                    advancement_id=None,
                    task=f"[0-LLM 裸奔斥候开图] 将贵重品存入村桶 {vb} 后执行 0-LLM 疾跑扫图（不打架、不挖洞、死亡免费回床，定位地表岩浆池与废弃传送门）。",
                ),
            ))

    # 2) Multiplayer night default workhorse: safe underground mining from village base
    #    (restocks iron/redstone/lapis/diamonds + penetrates amethyst_cluster via 128m radar)
    if is_dusk_or_night and has_pick and not is_cooled("stage3_night_underground_mine"):
        gate = evaluate_loadout_gate_check(bag_counts, danger_tier="T2")
        loadout_line = (
            f"0) 出发下矿前先在村桶 {vb} 调 mc_skill_prepare_loadout(danger_tier='T2', "
            "withdraw_items=[{'item':'water_bucket','count':1},{'item':'iron_pickaxe','count':1}]) "
            "将多余钻石/绿宝石/战利品锁入村桶；\n"
            if vb is not None and not gate.get("passed")
            else ""
        )
        # Choose most-needed ore family
        if int(counts.get("lapis_lazuli", 0) or 0) < 3:
            mine_call = "mc_skill_mine_dfs(action='explore', target='lapis', target_y=0, goal_count=4, max_duration_s=90)"
        elif int(counts.get("redstone", 0) or 0) < 8:
            mine_call = "mc_skill_mine_dfs(action='explore', target='redstone', target_y=-54, goal_count=8, max_duration_s=90)"
        elif int(counts.get("iron_ingot", 0) or 0) + int(counts.get("raw_iron", 0) or 0) < 36:
            mine_call = "mc_skill_mine_dfs(action='explore', target='iron', target_y=16, goal_count=16, max_duration_s=90)"
        else:
            mine_call = "mc_skill_mine_dfs(action='explore', target='diamond', target_y=-54, goal_count=4, max_duration_s=90)"

        out.append((
            (2, 0, -18, "stage3_night_underground_mine"),
            CurriculumTarget(
                key="stage3_night_underground_mine",
                title="Stage 3 多人服夜间主力：村内安全下矿补给（铁/红石/青金石/钻石/紫水晶）",
                points=15,
                tier=2,
                budget_class="standard",
                pre_ensure=(),
                extra_tools=("mc_skill_prepare_loadout", "mc_skill_mine_dfs", "mc_find_blocks"),
                advancement_id=None,
                task=(
                    f"[多人服夜间黄金下矿窗口] 多人服无法睡觉跳夜，此时在村庄 [{vx}, {vy}, {vz}] 安全下矿收益最高（天亮后立即收工回地表）：\n"
                    + loadout_line
                    + f"1) 调 {mine_call} 补充紧缺矿物（单次最多跑 1–2 轮即收工，严禁拖到天亮后）；\n"
                    "2) 若被动雷达或扫描发现 32m 内有成熟紫水晶簇 amethyst_cluster 且暂无 spyglass，可顺手敲 1 个碎片（勿敲 amethyst_block/budding_amethyst）。"
                ),
            ),
        ))

    return out


def decide_next_trip(
    candidates: Sequence[tuple[tuple[int, int, int, str], Any]],
    *,
    planner_fn: Callable[[Sequence[tuple[tuple[int, int, int, str], Any]]], Any | None] | None = None,
) -> Any | None:
    """Pluggable Stage 3 decision boundary: defaults to deterministic sort, ready for Thinking A/B."""
    if not candidates:
        return None
    if planner_fn is not None:
        try:
            picked = planner_fn(candidates)
            if picked is not None:
                return picked
        except Exception:
            pass
    ordered = sorted(candidates, key=lambda item: item[0])
    return ordered[0][1]

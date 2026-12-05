"""Realistic village-start empty-handed + stocked-barrel test scene presets for l3_wild_endurance_runner."""

from __future__ import annotations

VILLAGE_CHEST_STAGES: frozenset[str] = frozenset({"village", "village_nether", "overworld_portal_nether"})

_VILLAGE_BARREL_ITEMS: tuple[tuple[str, int], ...] = (
    ("diamond_pickaxe", 1),
    ("iron_sword", 1),
    ("shield", 1),
    ("diamond_boots", 1),
    ("iron_chestplate", 1),
    ("emerald", 16),
    ("iron_block", 4),
    ("shears", 1),
    ("obsidian", 4),
    ("book", 2),
    ("diamond", 4),
    ("lapis_lazuli", 12),
    ("wheat", 24),
    ("paper", 24),
    ("coal", 20),
    ("bucket", 1),
    ("oak_log", 16),
    ("cooked_beef", 16),
)

_VILLAGE_NETHER_BARREL_ITEMS: tuple[tuple[str, int], ...] = (
    ("diamond_pickaxe", 1),
    ("iron_sword", 1),
    ("shield", 1),
    ("golden_boots", 1),
    ("iron_helmet", 1),
    ("iron_chestplate", 1),
    ("iron_leggings", 1),
    ("bow", 1),
    ("arrow", 32),
    ("cobblestone", 64),
    ("oak_log", 16),
    ("torch", 32),
    ("flint_and_steel", 1),
    ("cooked_beef", 24),
    ("water_bucket", 1),
    ("obsidian", 14),
)


def _barrel_fill_cmds(pre: str, bx: int, by: int, bz: int, items: tuple[tuple[str, int], ...]) -> list[str]:
    cmds = [f"{pre} setblock {bx} {by} {bz} minecraft:barrel replace"]
    for slot, (item, count) in enumerate(items):
        cmds.append(f"{pre} item replace block {bx} {by} {bz} container.{slot} with minecraft:{item} {count}")
    return cmds


def village_chest_ground_cmds(bot_name: str, stage: str, ix: int, iy: int, iz: int) -> list[str]:
    """Place a village base camp with bed + stocked barrel (and optional lit surface portal).

    Bot spawns empty-handed and must withdraw only mission-appropriate gear from the village barrel.
    """
    pre = "execute in minecraft:overworld run"
    bx, by, bz = ix + 2, iy, iz
    items = _VILLAGE_BARREL_ITEMS if stage == "village" else _VILLAGE_NETHER_BARREL_ITEMS
    cmds = [
        f"{pre} fill {ix - 3} {iy - 1} {iz - 3} {ix + 4} {iy - 1} {iz + 3} minecraft:cobblestone",
        f"{pre} fill {ix - 3} {iy} {iz - 3} {ix + 4} {iy + 5} {iz + 3} minecraft:air",
        f"{pre} setblock {ix - 2} {iy} {iz} minecraft:red_bed[part=foot,facing=south]",
        f"{pre} setblock {ix - 2} {iy} {iz + 1} minecraft:red_bed[part=head,facing=south]",
        f"{pre} setblock {ix} {iy} {iz - 2} minecraft:torch",
        *_barrel_fill_cmds(pre, bx, by, bz, items),
    ]
    if stage == "village":
        # Clear any leftover portal from prior village_nether waves on recycled village sites!
        cmds.extend([
            f"{pre} fill {ix - 18} {iy - 6} {iz - 18} {ix + 18} {iy + 14} {iz + 18} minecraft:air replace minecraft:nether_portal",
            f"{pre} fill {ix - 18} {iy - 6} {iz - 18} {ix + 18} {iy + 14} {iz + 18} minecraft:air replace minecraft:obsidian",
        ])
    elif stage in {"village_nether", "overworld_portal_nether"}:
        # Real lit 4x5 Overworld Nether portal right in the village camp -> natural Nether terrain entry!
        cmds.extend([
            f"{pre} fill {ix + 4} {iy} {iz - 1} {ix + 4} {iy + 4} {iz + 2} minecraft:obsidian",
            f"{pre} fill {ix + 4} {iy + 1} {iz} {ix + 4} {iy + 3} {iz + 1} minecraft:nether_portal[axis=z]",
        ])
    cmds.extend([
        f"{pre} tp {bot_name} {ix + 0.5} {iy:.1f} {iz + 0.5}",
        f"{pre} spawnpoint {bot_name} {ix - 2} {iy} {iz + 1}",
    ])
    return cmds


def village_chest_advancement_cmds(bot_name: str, stage: str) -> list[str]:
    """Grant only prior-stage advancements (NO direct `give` into pockets — supplies are in the barrel!)."""
    cmds = [
        f"advancement grant {bot_name} only minecraft:story/mine_stone",
        f"advancement grant {bot_name} only minecraft:story/upgrade_tools",
        f"advancement grant {bot_name} only minecraft:story/smelt_iron",
        f"advancement grant {bot_name} only minecraft:story/iron_tools",
        f"advancement grant {bot_name} only minecraft:story/mine_diamond",
        f"advancement grant {bot_name} only minecraft:story/shiny_gear",
        f"xp set {bot_name} 15 levels",
    ]
    if stage in {"village_nether", "overworld_portal_nether"}:
        cmds.extend([
            f"advancement grant {bot_name} only minecraft:story/lava_bucket",
            f"advancement grant {bot_name} only minecraft:story/form_obsidian",
        ])
    return cmds

"""Dedicated combat drill scenes for isolated combat trajectory collection.

Provides 3 natural-surface combat archetypes (wearing sun-safe leather helmets on undead so
24/7 combat drills never alter global world time for concurrent `bare` bots) plus 1 narrow
1x2 underground mine-tunnel encounter (`combat_tunnel`).
"""

from __future__ import annotations

from typing import Any

COMBAT_DRILL_STAGES = frozenset(
    {
        "combat_surface_wood",
        "combat_surface_iron",
        "combat_surface_bow",
        "combat_tunnel",
    }
)

_SUN_HELM = '{equipment:{head:{id:"minecraft:leather_helmet",count:1}}}'

COMBAT_DRILL_FOCUS: dict[str, dict[str, Any]] = {
    "combat_surface_wood": {
        "key": "minecraft:adventure/kill_a_mob",
        "title": "战斗专项：地表弱装木剑求生与击杀",
        "points": 5,
        "tier": 1,
        "budget_class": "short",
        "task": (
            "你在自然地表遭遇僵尸与蜘蛛，背包仅有木剑、16圆石与熟牛肉。"
            "优先利用地形拉开距离、垫脚/修掩体或逐个击杀敌怪；低血量及时吃肉回血，不要被双敌前后夹击站桩。"
        ),
        "extra_tools": ("mc_posture",),
        "advancement_id": "minecraft:adventure/kill_a_mob",
    },
    "combat_surface_iron": {
        "key": "minecraft:adventure/kill_a_mob",
        "title": "战斗专项：地表铁套+盾多敌反杀",
        "points": 5,
        "tier": 2,
        "budget_class": "short",
        "task": (
            "你在自然地表遭遇僵尸、骷髅与苦力怕，背包有全套铁甲、铁剑、盾牌与熟牛肉。"
            "先穿齐铁甲并 mc_posture(shield=True) 举盾格挡箭矢与爆炸，优先拉离苦力怕并逐个击杀所有敌怪。"
        ),
        "extra_tools": ("mc_posture",),
        "advancement_id": "minecraft:adventure/kill_a_mob",
    },
    "combat_surface_bow": {
        "key": "minecraft:adventure/kill_a_mob",
        "title": "战斗专项：地表弓箭+石剑远近切换作战",
        "points": 5,
        "tier": 2,
        "budget_class": "short",
        "task": (
            "你在自然地表遭遇骷髅、苦力怕与僵尸，背包有弓、32箭、石剑、皮革胸甲与熟牛肉。"
            "中远距优先用 mc_shoot 弓箭点射苦力怕与骷髅，敌怪贴脸时切石剑近战或后撤拉距，保持安全血线。"
        ),
        "extra_tools": ("mc_posture", "mc_shoot"),
        "advancement_id": "minecraft:adventure/kill_a_mob",
    },
    "combat_tunnel": {
        "key": "minecraft:adventure/kill_a_mob",
        "title": "战斗专项：地下 1x2 窄矿道遇敌作战",
        "points": 5,
        "tier": 1,
        "budget_class": "short",
        "task": (
            "你身处地下 1x2 窄矿道（带两侧避险侧巷），前后有僵尸与骷髅逼近，背包有石镐、石剑、24圆石、火把与熟牛肉。"
            "利用矿道地形与侧巷规避箭矢，可用圆石封口分割敌怪再逐个击杀，低血量退入侧巷回血。"
        ),
        "extra_tools": ("mc_posture",),
        "advancement_id": "minecraft:adventure/kill_a_mob",
    },
}


def combat_drill_ground_cmds(bot_name: str, stage: str, ix: int, iy: int, iz: int) -> list[str] | None:
    """Return RCON arena + mob-summon commands for a combat drill stage, or None if not a drill."""
    if stage not in COMBAT_DRILL_STAGES:
        return None
    if stage == "combat_tunnel":
        interior = f"x={ix - 1},y={iy},z={iz - 8},dx=5,dy=2,dz=16"
        return [
            f"fill {ix - 2} {iy - 1} {iz - 10} {ix + 4} {iy + 3} {iz + 10} minecraft:cobblestone",
            f"fill {ix} {iy} {iz - 8} {ix} {iy + 1} {iz + 8} minecraft:air",
            f"fill {ix + 1} {iy} {iz - 4} {ix + 3} {iy + 1} {iz - 4} minecraft:air",
            f"fill {ix + 1} {iy} {iz + 4} {ix + 3} {iy + 1} {iz + 4} minecraft:air",
            f"setblock {ix} {iy + 1} {iz - 7} minecraft:torch",
            f"setblock {ix} {iy + 1} {iz} minecraft:torch",
            f"setblock {ix} {iy + 1} {iz + 7} minecraft:torch",
            f"execute positioned {ix} {iy} {iz} run kill @e[type=minecraft:item,distance=..16]",
            f"execute unless entity @e[type=minecraft:zombie,{interior}] run summon minecraft:zombie {ix + 0.5} {iy} {iz + 5.5}",
            f"execute unless entity @e[type=minecraft:skeleton,{interior}] run summon minecraft:skeleton {ix + 0.5} {iy} {iz - 6.5}",
            f"execute unless entity @e[type=minecraft:creeper,{interior}] run summon minecraft:creeper {ix + 2.5} {iy} {iz + 4.5}",
            f"tp {bot_name} {ix + 0.5} {iy} {iz + 0.5}",
            f"spawnpoint {bot_name} {ix} {iy} {iz}",
        ]
    near = f"x={ix},y={iy},z={iz},distance=..24"
    cmds = [f"execute positioned {ix} {iy} {iz} run kill @e[type=minecraft:item,distance=..24]"]
    if stage == "combat_surface_wood":
        cmds.extend(
            [
                f"execute unless entity @e[type=minecraft:zombie,{near}] run summon minecraft:zombie {ix + 6.5} {iy + 1} {iz + 1.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:zombie,x={ix - 6},y={iy},z={iz - 4},distance=..10] run summon minecraft:zombie {ix - 6.5} {iy + 1} {iz - 3.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:skeleton,{near}] run summon minecraft:skeleton {ix + 1.5} {iy + 1} {iz - 7.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:spider,{near}] run summon minecraft:spider {ix - 5.5} {iy + 1} {iz + 4.5}",
            ]
        )
    elif stage == "combat_surface_iron":
        cmds.extend(
            [
                f"execute unless entity @e[type=minecraft:zombie,{near}] run summon minecraft:zombie {ix + 6.5} {iy + 1} {iz + 1.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:zombie,x={ix - 6},y={iy},z={iz - 4},distance=..10] run summon minecraft:zombie {ix - 6.5} {iy + 1} {iz - 3.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:skeleton,{near}] run summon minecraft:skeleton {ix - 6.5} {iy + 1} {iz + 4.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:skeleton,x={ix + 6},y={iy},z={iz - 6},distance=..10] run summon minecraft:skeleton {ix + 6.5} {iy + 1} {iz - 5.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:creeper,{near}] run summon minecraft:creeper {ix + 2.5} {iy + 1} {iz - 6.5}",
            ]
        )
    else:  # combat_surface_bow
        cmds.extend(
            [
                f"execute unless entity @e[type=minecraft:skeleton,{near}] run summon minecraft:skeleton {ix + 8.5} {iy + 1} {iz + 1.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:zombie,{near}] run summon minecraft:zombie {ix - 7.5} {iy + 1} {iz + 3.5} {_SUN_HELM}",
                f"execute unless entity @e[type=minecraft:creeper,{near}] run summon minecraft:creeper {ix + 1.5} {iy + 1} {iz - 8.5}",
            ]
        )
    return cmds


def combat_drill_loadout_cmds(bot_name: str, stage: str) -> list[str]:
    """Return RCON give commands to restock a combat drill bot on startup / death / episode reset."""
    if stage == "combat_surface_wood":
        items = [("wooden_sword", 1), ("cobblestone", 16), ("cooked_beef", 12)]
    elif stage == "combat_surface_iron":
        items = [
            ("iron_sword", 1),
            ("shield", 1),
            ("iron_helmet", 1),
            ("iron_chestplate", 1),
            ("iron_leggings", 1),
            ("iron_boots", 1),
            ("cobblestone", 16),
            ("cooked_beef", 24),
        ]
    elif stage == "combat_surface_bow":
        items = [
            ("bow", 1),
            ("arrow", 32),
            ("stone_sword", 1),
            ("leather_chestplate", 1),
            ("cobblestone", 16),
            ("cooked_beef", 16),
        ]
    elif stage == "combat_tunnel":
        items = [
            ("stone_pickaxe", 1),
            ("stone_sword", 1),
            ("cobblestone", 24),
            ("torch", 16),
            ("cooked_beef", 16),
        ]
    else:
        return []
    return [f"give {bot_name} minecraft:{item} {count}" for item, count in items]

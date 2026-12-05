"""Extra 0-LLM live subcortex combat & 1x2 mine-tunnel drills."""

from __future__ import annotations

from typing import Any, Callable


def make_extra_drills(run_combat: Callable[..., dict[str, Any]]) -> dict[str, Callable[..., dict[str, Any]]]:
    def drill_3_spiders_no_shield(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        extra = [
            f"summon minecraft:spider {bx + 4} {by} {bz}",
            f"summon minecraft:spider {bx - 4} {by} {bz + 2}",
            f"summon minecraft:spider {bx} {by} {bz - 4}",
            f"give {bot_name} minecraft:stone_sword 1",
            f"give {bot_name} minecraft:cooked_beef 8",
            f"give {bot_name} minecraft:cobblestone 16",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=4.0)

    def drill_witch_poison_survive(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        extra = [
            f"summon minecraft:witch {bx + 6} {by} {bz}",
            f"give {bot_name} minecraft:iron_sword 1",
            f"give {bot_name} minecraft:shield 1",
            f"give {bot_name} minecraft:iron_chestplate 1",
            f"give {bot_name} minecraft:cooked_beef 8",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=4.0)

    def drill_2_magma_cubes_nether(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        extra = [
            f"summon minecraft:magma_cube {bx + 5} {by} {bz} {{Size:2}}",
            f"summon minecraft:magma_cube {bx - 5} {by} {bz + 2} {{Size:2}}",
            f"give {bot_name} minecraft:iron_sword 1",
            f"give {bot_name} minecraft:shield 1",
            f"give {bot_name} minecraft:iron_chestplate 1",
            f"give {bot_name} minecraft:cooked_beef 8",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=16.0, min_hp=4.0)

    def drill_enderman_2high_roof(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        extra = [
            f"fill {bx - 2} {by + 2} {bz - 2} {bx + 2} {by + 2} {bz + 2} minecraft:stone",
            f"summon minecraft:enderman {bx + 5} {by} {bz}",
            f"give {bot_name} minecraft:iron_sword 1",
            f"give {bot_name} minecraft:shield 1",
            f"give {bot_name} minecraft:iron_chestplate 1",
            f"give {bot_name} minecraft:cooked_beef 8",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=6.0)

    def drill_baby_zombie_open(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        nbt = '{IsBaby:1b,ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
        extra = [
            f"summon minecraft:zombie {bx + 3} {by} {bz} {nbt}",
            f"give {bot_name} minecraft:iron_sword 1",
            f"give {bot_name} minecraft:shield 1",
            f"give {bot_name} minecraft:iron_chestplate 1",
            f"give {bot_name} minecraft:cooked_beef 8",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=6.0)

    def drill_2_baby_zombies_no_shield(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        nbt = '{IsBaby:1b,ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
        extra = [
            f"summon minecraft:zombie {bx + 4} {by} {bz} {nbt}",
            f"summon minecraft:zombie {bx - 4} {by} {bz} {nbt}",
            f"give {bot_name} minecraft:stone_sword 1",
            f"give {bot_name} minecraft:cooked_beef 8",
            f"give {bot_name} minecraft:cobblestone 16",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, equip_gear=False, min_hp=4.0)

    def drill_tunnel_1x2_creeper(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        extra = [
            f"fill {bx - 11} {by} {bz - 2} {bx + 11} {by + 3} {bz + 2} minecraft:stone",
            f"fill {bx - 10} {by} {bz} {bx + 10} {by + 1} {bz} minecraft:air",
            f"summon minecraft:creeper {bx + 4} {by} {bz}",
            f"give {bot_name} minecraft:iron_sword 1",
            f"give {bot_name} minecraft:shield 1",
            f"give {bot_name} minecraft:iron_chestplate 1",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=12.0, min_hp=10.0)

    def drill_tunnel_1x2_pinch(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
        extra = [
            f"fill {bx - 11} {by} {bz - 2} {bx + 11} {by + 3} {bz + 2} minecraft:stone",
            f"fill {bx - 10} {by} {bz} {bx + 10} {by + 1} {bz} minecraft:air",
            f"summon minecraft:zombie {bx + 3} {by} {bz} {helm}",
            f"summon minecraft:skeleton {bx - 7} {by} {bz} {helm}",
            f"give {bot_name} minecraft:iron_sword 1",
            f"give {bot_name} minecraft:shield 1",
            f"give {bot_name} minecraft:iron_chestplate 1",
            f"give {bot_name} minecraft:cooked_beef 8",
            f"give {bot_name} minecraft:cobblestone 16",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=6.0)

    def drill_cave_spider_poison_tunnel(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        extra = [
            f"fill {bx - 11} {by} {bz - 2} {bx + 11} {by + 3} {bz + 2} minecraft:stone",
            f"fill {bx - 10} {by} {bz} {bx + 10} {by + 1} {bz} minecraft:air",
            f"summon minecraft:cave_spider {bx + 4} {by} {bz}",
            f"summon minecraft:cave_spider {bx + 6} {by} {bz}",
            f"give {bot_name} minecraft:iron_sword 1",
            f"give {bot_name} minecraft:shield 1",
            f"give {bot_name} minecraft:iron_chestplate 1",
            f"give {bot_name} minecraft:cooked_beef 8",
            f"give {bot_name} minecraft:cobblestone 16",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=4.0)

    def drill_1x2_tunnel_zombie_skeleton_no_shield(bot: Any, bot_name: str, bx: int, by: int, bz: int) -> dict[str, Any]:
        helm = '{ArmorItems:[{},{},{},{id:"minecraft:leather_helmet",count:1}]}'
        extra = [
            f"fill {bx - 11} {by} {bz - 2} {bx + 11} {by + 3} {bz + 2} minecraft:stone",
            f"fill {bx - 10} {by} {bz} {bx + 10} {by + 1} {bz} minecraft:air",
            f"summon minecraft:zombie {bx + 3} {by} {bz} {helm}",
            f"summon minecraft:skeleton {bx - 7} {by} {bz} {helm}",
            f"give {bot_name} minecraft:iron_sword 1",
            f"give {bot_name} minecraft:iron_chestplate 1",
            f"give {bot_name} minecraft:cooked_beef 8",
            f"give {bot_name} minecraft:cobblestone 16",
        ]
        return run_combat(bot, bot_name, bx, by, bz, extra=extra, duration_s=14.0, min_hp=4.0)

    return {
        "drill_3_spiders_no_shield": drill_3_spiders_no_shield,
        "drill_witch_poison_survive": drill_witch_poison_survive,
        "drill_2_magma_cubes_nether": drill_2_magma_cubes_nether,
        "drill_enderman_2high_roof": drill_enderman_2high_roof,
        "drill_baby_zombie_open": drill_baby_zombie_open,
        "drill_2_baby_zombies_no_shield": drill_2_baby_zombies_no_shield,
        "drill_tunnel_1x2_creeper": drill_tunnel_1x2_creeper,
        "drill_tunnel_1x2_pinch": drill_tunnel_1x2_pinch,
        "drill_cave_spider_poison_tunnel": drill_cave_spider_poison_tunnel,
        "drill_1x2_tunnel_zombie_skeleton_no_shield": drill_1x2_tunnel_zombie_skeleton_no_shield,
    }

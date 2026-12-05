"""Zero-LLM passive spatial radar: find_blocks(radius=128) + get_entities(radius=64).

Runs silently on displacement thresholds (64m for blocks, 32m for entities) or dimension
changes, feeding achievement-oriented landmarks directly into `WorldMemory` without
polluting the LLM conversation context.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from .world_memory import normalize_dimension

BLOCK_SCAN_RADIUS: int = 128
ENTITY_SCAN_RADIUS: int = 64
BLOCK_SCAN_STRIDE_M: float = 64.0
ENTITY_SCAN_STRIDE_M: float = 32.0

# Overworld unified radar: covers surface landmarks AND penetrates vertically down to
# underground geodes (amethyst_cluster), trial chambers, ancient cities, and strongholds.
# Explicitly excludes desert_temple / jungle_temple blocks (no scoring advancement, trap risk).
OVERWORLD_RADAR_BLOCKS: tuple[str, ...] = (
    # Village & stations
    "bell",
    "hay_block",
    "bookshelf",
    "fletching_table",
    "brewing_stand",
    "smithing_table",
    # Ruined / active portals
    "crying_obsidian",
    "obsidian",
    "gold_block",
    "nether_portal",
    # High-ROI surface ecology
    "bee_nest",
    "beehive",
    "pumpkin",
    "carved_pumpkin",
    "sugar_cane",
    "lava",
    # Underground penetration treasures (exposed to internal air pockets)
    "amethyst_cluster",
    "trial_spawner",
    "vault",
    "sculk_catalyst",
    "sculk_shrieker",
    "end_portal_frame",
    "suspicious_sand",
    "suspicious_gravel",
    "spawner",
    "cobweb",
)

NETHER_RADAR_BLOCKS: tuple[str, ...] = (
    # Fortress
    "nether_bricks",
    "nether_brick_fence",
    "nether_wart",
    "spawner",
    # Bastion
    "gilded_blackstone",
    "gold_block",
    "polished_blackstone_bricks",
    "chest",
    # Scarce high-ROI Nether resources
    "ancient_debris",
    "crying_obsidian",
    "glowstone",
    "nether_quartz_ore",
)

OVERWORLD_RADAR_ENTITIES: tuple[str, ...] = (
    "parrot",
    "axolotl",
    "cod",
    "salmon",
    "tropical_fish",
    "villager",
    "cat",
    "wolf",
    "cow",
    "sheep",
    "pig",
    "chicken",
    "spider",
    "armadillo",
)

NETHER_RADAR_ENTITIES: tuple[str, ...] = (
    "ghast",
    "blaze",
    "piglin",
    "enderman",
    "strider",
)


def radar_blocks_for_dimension(dim: str) -> tuple[str, ...]:
    """Return the achievement-oriented block radar list for a normalized dimension."""
    norm = normalize_dimension(dim)
    if norm == "the_nether":
        return NETHER_RADAR_BLOCKS
    if norm == "overworld":
        return OVERWORLD_RADAR_BLOCKS
    return ()


def radar_entities_for_dimension(dim: str) -> tuple[str, ...]:
    """Return the achievement-oriented entity radar list for a normalized dimension."""
    norm = normalize_dimension(dim)
    if norm == "the_nether":
        return NETHER_RADAR_ENTITIES
    if norm == "overworld":
        return OVERWORLD_RADAR_ENTITIES
    return ()


def _horiz_dist(a: Sequence[float] | None, b: Sequence[float] | None) -> float:
    if a is None or b is None or len(a) < 3 or len(b) < 3:
        return 1e9
    return math.hypot(float(a[0]) - float(b[0]), float(a[2]) - float(b[2]))


class PassiveSpatialRadar:
    """Displacement-throttled 0-LLM radar that populates WorldMemory in the background."""

    def __init__(
        self,
        *,
        block_stride_m: float = BLOCK_SCAN_STRIDE_M,
        entity_stride_m: float = ENTITY_SCAN_STRIDE_M,
    ) -> None:
        self.block_stride_m = float(block_stride_m)
        self.entity_stride_m = float(entity_stride_m)
        self._last_block_pos: tuple[float, float, float] | None = None
        self._last_block_dim: str = ""
        self._last_entity_pos: tuple[float, float, float] | None = None
        self._last_entity_dim: str = ""
        self.last_entities: list[dict[str, Any]] = []

    def should_scan_blocks(self, pos: Sequence[float] | None, dim: str) -> bool:
        if pos is None or len(pos) < 3:
            return False
        norm = normalize_dimension(dim)
        if not radar_blocks_for_dimension(norm):
            return False
        if norm != self._last_block_dim or self._last_block_pos is None:
            return True
        return _horiz_dist(pos, self._last_block_pos) >= self.block_stride_m

    def should_scan_entities(self, pos: Sequence[float] | None, dim: str) -> bool:
        if pos is None or len(pos) < 3:
            return False
        norm = normalize_dimension(dim)
        if not radar_entities_for_dimension(norm):
            return False
        if norm != self._last_entity_dim or self._last_entity_pos is None:
            return True
        return _horiz_dist(pos, self._last_entity_pos) >= self.entity_stride_m

    def maybe_scan(
        self,
        bot: Any,
        world_memory: Any,
        *,
        pos: Sequence[float] | None,
        dim: str,
        force: bool = False,
    ) -> dict[str, int]:
        """Run throttled block/entity scans and silently ingest results into `world_memory`."""
        stats = {"blocks_recorded": 0, "entities_recorded": 0}
        if pos is None or len(pos) < 3 or bot is None or world_memory is None:
            return stats
        norm = normalize_dimension(dim)
        cur_pos = (float(pos[0]), float(pos[1]), float(pos[2]))

        if force or self.should_scan_blocks(cur_pos, norm):
            b_types = list(radar_blocks_for_dimension(norm))
            if b_types:
                try:
                    raw = bot.call(
                        "find_blocks",
                        {"types": b_types, "radius": BLOCK_SCAN_RADIUS, "limit": 64},
                        timeout_s=2.0,
                    )
                    blocks = raw.get("blocks") if isinstance(raw, dict) else None
                    if isinstance(blocks, list) and blocks:
                        stats["blocks_recorded"] = int(world_memory.observe_blocks(blocks, dim=norm) or 0)
                    self._last_block_pos = cur_pos
                    self._last_block_dim = norm
                except Exception:
                    pass

        if force or self.should_scan_entities(cur_pos, norm):
            e_types = list(radar_entities_for_dimension(norm))
            if e_types:
                try:
                    raw = bot.call(
                        "get_entities",
                        {"types": e_types, "radius": ENTITY_SCAN_RADIUS},
                        timeout_s=2.0,
                    )
                    ents = raw.get("entities") if isinstance(raw, dict) else None
                    if isinstance(ents, list):
                        self.last_entities = [e for e in ents if isinstance(e, dict)]
                        if self.last_entities:
                            stats["entities_recorded"] = int(
                                world_memory.observe_entities(self.last_entities, dim=norm) or 0
                            )
                    self._last_entity_pos = cur_pos
                    self._last_entity_dim = norm
                except Exception:
                    pass

        return stats

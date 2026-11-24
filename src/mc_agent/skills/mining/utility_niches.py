"""Prepare bounded, enclosed work sites beside recorded mining corridors."""

from __future__ import annotations

import math
import time
from typing import Any

from mc_agent.errors import ApiError

from ._base import AIR_BLOCKS, DIRECTIONS, PASSABLE_BLOCKS, PICKAXE_TIERS, _extract_item_remaining_durability, _floor_pos
from ._budget import _BudgetSession, _MiningMovementInterrupted

# These blocks are recognized as stable enclosure by the workbench skill.
_NICHE_WALLS = frozenset({
    "stone", "deepslate", "dirt", "cobblestone", "cobbled_deepslate",
    "andesite", "granite", "tuff", "netherrack",
})
_AXES = ((1, 0), (0, 1))
_MIN_NICHE_BUDGET_S = 10.0
_RECEIPT_RESERVE_S = 3.0
_RECRAFT_TABLE_TTL_S = 180.0


class _UtilityNicheMixin:
    def _craft_burner_pickaxe(self, scoped: _BudgetSession | None) -> dict[str, Any]:
        if scoped is None:
            return self.skills.craft_gear(item="stone_pickaxe", count=1)
        placements: dict[tuple[int, int, int], tuple[Any, float]] = {}
        scoped.recraft_workbenches = placements
        try:
            return self.skills.craft_gear(item="stone_pickaxe", count=1)
        finally:
            scoped.recraft_workbenches = None
            if self.matches_dimension(scoped.last_status):
                self._pending_recraft_workbenches.update(placements)

    def _recraft_workbench_receipt(self, status: dict[str, Any]) -> list[list[int]]:
        if not self.matches_dimension(status):
            return []
        pending = self._pending_recraft_workbenches
        now = time.monotonic()
        for cell, (death, placed_at) in tuple(pending.items()):
            if status.get("alive") is False or status.get("last_death") != death or now - placed_at > _RECRAFT_TABLE_TTL_S:
                del pending[cell]
        return [list(cell) for cell in pending]

    def _recover_recraft_workbench(self, waypoint: tuple[int, int, int], *, min_hp: float) -> bool:
        x, y, z = waypoint
        pending = self._pending_recraft_workbenches
        scoped = self._budget_session
        if scoped is None or scoped.deadline - time.monotonic() < 3.0:
            return False
        for cell in (waypoint, (x, y + 1, z)):
            if cell not in pending or self._geofence_blocked(self._active_geofence, x, z, action="mine_dfs_workbench_cleanup"):
                continue
            try:
                status = self.bot.status()
                if list(cell) not in self._recraft_workbench_receipt(status):
                    continue
                if (
                    self._short_walk_stance_error(status, min_hp) or status.get("busy") or status.get("nearest_hostile")
                    or status.get("alive") is not True or not isinstance(status.get("health"), (int, float))
                    or math.dist(_floor_pos(status["pos"]), cell) > 2.0
                ):
                    return False
                if self._get_block_name(cell) != "crafting_table":
                    del pending[cell]
                    continue
                current = self.bot.status()
                if (
                    current.get("pos") != status["pos"] or current.get("busy") or current.get("nearest_hostile")
                    or current.get("alive") is not True or current.get("last_death") != status.get("last_death")
                    or not self.matches_dimension(current) or self._short_walk_stance_error(current, float(status["health"]))
                    or scoped.deadline - time.monotonic() < 0.5
                ):
                    return False
                # An unacknowledged dig cannot be safely retried using the old placement receipt.
                del pending[cell]
                result = self.bot.call("dig", {"pos": list(cell), "collect": True, "stop_on": ["hurt", "death"]})
                if cause := result.get("interrupted_by"):
                    raise _MiningMovementInterrupted(str(cause), result.get("pos"))
                return result.get("dug") in ("crafting_table", "minecraft:crafting_table")
            except ApiError as exc:
                if exc.code in {"hurt", "dead", "death", "interrupted", "not_ready"}:
                    cause = exc.context.get("cause") if exc.code == "interrupted" else exc.code
                    raise _MiningMovementInterrupted(str(cause), exc.context.get("pos")) from exc
                return False
        return False

    def _prepare_utility_niche(self, scoped: _BudgetSession) -> dict[str, Any] | None:
        """Prepare one two-block recess after a productive iron slice, without moving."""
        status = scoped.last_status
        held = status.get("held")
        if (
            scoped.deadline - time.monotonic() < _MIN_NICHE_BUDGET_S
            or not self.matches_dimension(status) or status.get("on_ground") is not True
            or self._recorded_walk_interruption(status) or status.get("submerged")
            or status.get("busy") or status.get("nearest_hostile")
            or not isinstance(status.get("health"), (int, float))
            or not isinstance(held, dict)
            or str(held.get("name") or "").removeprefix("minecraft:") not in PICKAXE_TIERS
            or _extract_item_remaining_durability(held) <= 2
        ):
            return None
        origin = _floor_pos(status["pos"])
        if origin not in self.known_corridor_positions:
            return None
        if any(
            stand[1] == origin[1] and abs(stand[0] - origin[0]) + abs(stand[2] - origin[2]) <= 2
            for stand, _ in self.ledger.utility_niches
        ):
            return None

        try:
            candidate = self._find_utility_niche(origin)
            if candidate is None:
                return None
            stand, placement = candidate
            x, y, z = placement
            for cell in ((x, y + 1, z), placement):
                if scoped.deadline - time.monotonic() < _RECEIPT_RESERVE_S:
                    return None
                self._require_excavated_step_stance(float(status["health"]))
                current = scoped.last_status
                if _floor_pos(current["pos"]) != origin or current.get("nearest_hostile") or current.get("busy"):
                    return None
                block = self._get_block_name(cell)
                if block in AIR_BLOCKS:
                    continue
                if block not in _NICHE_WALLS or self.skills._is_block_avoided(cell):
                    return None
                result = self.bot.call("dig", {"pos": list(cell), "collect": False, "stop_on": ["hurt", "death"]})
                if cause := result.get("interrupted_by"):
                    raise _MiningMovementInterrupted(str(cause), result.get("pos"))
                if self._get_block_name(cell) not in AIR_BLOCKS:
                    return None
                self._record_excavated(cell)
            self._require_excavated_step_stance(float(status["health"]))
            if _floor_pos(scoped.last_status["pos"]) != origin:
                return None
            self.ledger.record_utility_niche(stand, placement)
            self.ledger.save()
            return {"stand": list(stand), "placement": list(placement)}
        except ApiError as exc:
            if exc.code in {"hurt", "dead", "death", "interrupted", "not_ready"}:
                cause = exc.context.get("cause") if exc.code == "interrupted" else exc.code
                raise _MiningMovementInterrupted(str(cause), exc.context.get("pos")) from exc
            return None

    def _find_utility_niche(
        self, origin: tuple[int, int, int],
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
        x, y, z = origin
        candidates = (origin, (x + 1, y, z), (x - 1, y, z), (x, y, z + 1), (x, y, z - 1))
        cache: dict[tuple[int, int, int], str] = {}
        for stand in candidates:
            if stand not in self.known_corridor_positions:
                continue
            x, y, z = stand
            for dx, dz in _AXES:
                lane = ((x - dx, y, z - dz), stand, (x + dx, y, z + dz))
                if not all(pt in self.known_corridor_positions for pt in lane):
                    continue
                if not all(
                    self._get_block_name((lx, ly + dy, lz), cache) in AIR_BLOCKS
                    for lx, ly, lz in lane for dy in (0, 1)
                ):
                    continue
                if not all(self._get_block_name((lx, ly - 1, lz), cache) in _NICHE_WALLS for lx, ly, lz in lane):
                    continue
                for side in (1, -1):
                    sx, sz = side * dz, side * dx
                    if placement := self._enclosed_utility_flank(stand, (dx, dz), (sx, sz), cache):
                        return stand, placement
        return self._stair_landing_utility_niche(origin, cache)

    def _stair_landing_utility_niche(
        self, origin: tuple[int, int, int], cache: dict[tuple[int, int, int], str],
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
        node = self.nodes.get(self.active_node_id)
        if node is None or node.anchor != origin:
            return None
        edge = node.edge_from_parent
        if (
            edge is None or edge.edge_kind != "stair_down"
            or len(edge.waypoints) < 2 or edge.waypoints[-1] != origin
        ):
            return None
        axis = DIRECTIONS.get(edge.direction)
        if axis is None:
            return None
        dx, dz = axis
        x, y, z = origin
        last = edge.waypoints[-2]
        gap = last[1] - y
        # A descending edge may store only every second step.
        if gap not in (1, 2) or last != (x - gap * dx, y + gap, z - gap * dz):
            return None
        prior = (x - dx, y + 1, z - dz)
        for lx, ly, lz in (origin, prior):
            if (
                self._geofence_blocked(self._active_geofence, lx, lz, action="mine_dfs_utility_niche")
                or self._get_block_name((lx, ly - 1, lz), cache) not in _NICHE_WALLS
                or any(self._get_block_name((lx, ly + h, lz), cache) not in PASSABLE_BLOCKS for h in (0, 1, 2))
            ):
                return None
        for side in (1, -1):
            placement = self._enclosed_utility_flank(origin, axis, (side * dz, side * dx), cache)
            if placement is None:
                continue
            px, py, pz = placement
            # An adjacent recorded lane can run above the recess. Keep its support intact.
            if not any(
                (px, py + h, pz) in self.known_corridor_positions
                or self._is_recorded_shaft_position((px, py + h, pz))
                for h in (0, 1, 2)
            ):
                return origin, placement
        return None

    def _enclosed_utility_flank(
        self,
        stand: tuple[int, int, int],
        axis: tuple[int, int],
        side: tuple[int, int],
        cache: dict[tuple[int, int, int], str],
    ) -> tuple[int, int, int] | None:
        x, y, z = stand
        dx, dz = axis
        sx, sz = side
        px, pz = x + sx, z + sz
        placement = (px, y, pz)
        if self._geofence_blocked(self._active_geofence, px, pz, action="mine_dfs_utility_niche"):
            return None
        for cell in (placement, (px, y + 1, pz)):
            if cell in self.known_corridor_positions or self.skills._is_block_avoided(cell):
                return None
            if self._get_block_name(cell, cache) not in _NICHE_WALLS | AIR_BLOCKS:
                return None
        # Inspect every face of the planned recess except its opening onto the lane.
        shell = [
            (px + ax, y + dy, pz + az)
            for ax, az in ((sx, sz), (dx, dz), (-dx, -dz)) for dy in (0, 1)
        ]
        shell.extend(((px, y - 1, pz), (px, y + 2, pz)))
        if all(self._get_block_name(cell, cache) in _NICHE_WALLS for cell in shell):
            return placement
        return None

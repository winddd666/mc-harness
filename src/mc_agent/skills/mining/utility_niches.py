"""Manage work sites and lighting along recorded mining corridors."""

from __future__ import annotations

import math
import time
from typing import Any

from mc_agent.errors import ApiError
from mc_agent.skills.combat_env import _hitbox_columns

from ._base import (
    AIR_BLOCKS, DIRECTIONS, PASSABLE_BLOCKS, PICKAXE_TIERS, ShaftNode,
    _compute_empty_slots, _extract_item_remaining_durability, _floor_pos, _inventory_snapshot_and_counts, _total_planks,
)
from ._budget import _BudgetSession, _MiningMovementInterrupted, _RecraftWorkbenchPlacements

# These blocks are recognized as stable enclosure by the workbench skill.
_NICHE_WALLS = frozenset({
    "stone", "deepslate", "dirt", "cobblestone", "cobbled_deepslate",
    "andesite", "granite", "tuff", "netherrack",
})
_AXES = ((1, 0), (0, 1))
_MIN_NICHE_BUDGET_S = 10.0
_RECEIPT_RESERVE_S = 3.0
_RECRAFT_TABLE_TTL_S = 180.0
_TORCH_BLOCKS = frozenset({"torch", "wall_torch"})


class _UtilityNicheMixin:
    def _place_torch_cell(
        self, cell: tuple[int, int, int], status: dict[str, Any], counts: dict[str, int],
        inventory: dict[str, Any], scoped: _BudgetSession,
    ) -> bool:
        if not self._same_shaft_lighting_stance(status) or scoped.deadline - time.monotonic() < 3.0:
            return False
        if not counts.get("torch"):
            if not self._craft_shaft_torches(counts, inventory) or not self._same_shaft_lighting_stance(status):
                return False
            if scoped.deadline - time.monotonic() < 3.0:
                return False
        placed = self.bot.call("place", {"item": "torch", "pos": list(cell)}, timeout_s=2.0)
        if cause := placed.get("interrupted_by"):
            raise _MiningMovementInterrupted(str(cause), placed.get("pos"))
        block = self._get_block_name(cell)
        lit = block in _TORCH_BLOCKS
        if lit:
            scoped.torch_confirmations.append({
                "pos": list(cell), "block": block, "confirmed_at_unix_s": time.time(),
            })
        return lit

    def _maybe_place_torch_at_node(self, node: ShaftNode) -> bool:
        scoped = self._budget_session
        if node.torch_placed or scoped is None or scoped.deadline - time.monotonic() < 8.0:
            return False
        try:
            inventory, counts = _inventory_snapshot_and_counts(self.bot)
            if not (counts.get("torch") or counts.get("coal") or counts.get("charcoal")):
                return False
            status = self.bot.status()
            if not self._shaft_lighting_stance(status):
                return False
            site = self._shaft_torch_site(node, status["pos"])
            if site is None:
                return False
            cell, lit = site
            if not lit:
                lit = self._place_torch_cell(cell, status, counts, inventory, scoped)
            node.torch_placed = lit
            return lit
        except ApiError as exc:
            if exc.code in {"hurt", "dead", "death", "interrupted", "not_ready"}:
                cause = exc.context.get("cause") if exc.code == "interrupted" else exc.code
                raise _MiningMovementInterrupted(str(cause), exc.context.get("pos")) from exc
            return False

    def _maybe_place_corridor_torch(self, anchor_cell: tuple[int, int, int], steps_done: int) -> bool:
        scoped = self._budget_session
        if (steps_done != 2 and (steps_done <= 0 or steps_done % 8 != 0)) or scoped is None:
            return False
        if scoped.deadline - time.monotonic() < 8.0:
            return False
        try:
            inventory, counts = _inventory_snapshot_and_counts(self.bot)
            if not (counts.get("torch") or counts.get("coal") or counts.get("charcoal")):
                return False
            status = self.bot.status()
            if not self._shaft_lighting_stance(status):
                return False
            pos = status["pos"]
            cache: dict[tuple[int, int, int], str] = {}
            head_cell = _floor_pos(pos)
            for x, y, z in dict.fromkeys((anchor_cell, head_cell)):
                if math.dist(pos, (x + 0.5, y + 1.5, z + 0.5)) > 2.5:
                    continue
                if self._geofence_blocked(self._active_geofence, x, z, action="mine_dfs_lighting"):
                    continue
                cell = (x, y + 1, z)
                block = self._get_block_name(cell, cache)
                if block in _TORCH_BLOCKS:
                    return True
                if block in AIR_BLOCKS and any(
                    self._is_solid_floor((x + dx, y + 1, z + dz), cache) for dx, dz in DIRECTIONS.values()
                ):
                    return self._place_torch_cell(cell, status, counts, inventory, scoped)
            return False
        except ApiError as exc:
            if exc.code in {"hurt", "dead", "death", "interrupted", "not_ready"}:
                cause = exc.context.get("cause") if exc.code == "interrupted" else exc.code
                raise _MiningMovementInterrupted(str(cause), exc.context.get("pos")) from exc
            return False

    def _shaft_lighting_stance(self, status: dict[str, Any]) -> bool:
        health = status.get("health")
        return (
            self.matches_dimension(status) and status.get("alive") is True
            and isinstance(health, (int, float)) and health > 0 and self._short_walk_stance_error(status, 0.0) is None
            and not status.get("busy") and not status.get("nearest_hostile")
        )

    def _same_shaft_lighting_stance(self, status: dict[str, Any]) -> bool:
        current = self.bot.status()
        return (
            self._shaft_lighting_stance(current) and current["pos"] == status["pos"]
            and current["health"] >= status["health"] and current.get("last_death") == status.get("last_death")
        )

    def _shaft_torch_site(
        self, node: ShaftNode, pos: list[float],
    ) -> tuple[tuple[int, int, int], bool] | None:
        edge = node.edge_from_parent
        # The head cell of the current stance is occupied. The last recorded step can hold a wall torch.
        feet_cells = [node.anchor, *(reversed(edge.waypoints[-3:-1]) if edge else ())]
        occupied = _hitbox_columns(pos[0], pos[2])
        cache: dict[tuple[int, int, int], str] = {}
        for x, y, z in feet_cells:
            cell = (x, y + 1, z)
            if (
                (x, z) in occupied or math.dist(pos, (x + 0.5, y + 1.5, z + 0.5)) > 2.5
                or self._geofence_blocked(self._active_geofence, x, z, action="mine_dfs_lighting")
                or not self._level_walk_is_clear((x, y, z), (x, y, z), cache=cache)
            ):
                continue
            block = self._get_block_name(cell, cache)
            if block in _TORCH_BLOCKS:
                return cell, True
            if block in AIR_BLOCKS and any(
                self._is_solid_floor((x + dx, y + 1, z + dz), cache) for dx, dz in DIRECTIONS.values()
            ):
                return cell, False
        return None

    def _craft_shaft_torches(self, counts: dict[str, int], inventory: dict[str, Any]) -> bool:
        fuel = counts.get("coal", 0) + counts.get("charcoal", 0)
        iron_ingots = counts.get("iron_ingot", 0)
        needs_iron_pick = self._ledger_dimension == "overworld" and not any(
            tier >= PICKAXE_TIERS["iron_pickaxe"] and counts.get(item) for item, tier in PICKAXE_TIERS.items()
        )
        free_slots = _compute_empty_slots(inventory)
        if not fuel or (needs_iron_pick and iron_ingots < 3 and fuel == 1) or free_slots < 1:
            return False
        if counts.get("stick", 0) <= (2 if needs_iron_pick else 0):
            planks_needed = 2
            if _total_planks(counts) < planks_needed and free_slots >= 2:
                log_item = next((k for k, v in counts.items() if k.endswith("_log") and v >= 1), None)
                if log_item:
                    crafted = self.bot.call("craft", {"item": f"{log_item[:-4]}_planks", "count": 4}, timeout_s=2.0)
                    if crafted.get("gained", 0) >= 4:
                        inventory, counts = _inventory_snapshot_and_counts(self.bot)
                        free_slots = _compute_empty_slots(inventory)
            if _total_planks(counts) < planks_needed or (not counts.get("stick") and free_slots < 2):
                return False
            sticks = self.bot.call("craft", {"item": "stick", "count": 4}, timeout_s=2.0)
            if sticks.get("crafted") != "stick" or sticks.get("gained", 0) < 4:
                return False
        torches = self.bot.call("craft", {"item": "torch", "count": 4}, timeout_s=2.0)
        return torches.get("crafted") == "torch" and torches.get("gained", 0) >= 4

    def _craft_burner_pickaxe(self, scoped: _BudgetSession | None) -> dict[str, Any]:
        # The macro wrapper handles confirmed temporary Overworld tables when its cleanup is active.
        macro_owns_cleanup = self._ledger_dimension == "overworld" and getattr(self.skills, "_dfs_workbench_reports", None) is not None
        if scoped is None or macro_owns_cleanup:
            return self.skills.craft_gear(item="stone_pickaxe", count=1)
        placements = _RecraftWorkbenchPlacements()
        scoped.recraft_workbenches = placements
        try:
            return self.skills.craft_gear(item="stone_pickaxe", count=1)
        finally:
            scoped.recraft_workbenches = None
            if self.matches_dimension(scoped.last_status):
                self._pending_recraft_workbenches.update(placements.confirmed)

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
        walk_clearance = AIR_BLOCKS | _TORCH_BLOCKS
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
                    self._get_block_name((lx, ly + dy, lz), cache) in walk_clearance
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
        x, y, z = origin
        for node in self.nodes.values():
            edge = node.edge_from_parent
            if edge is None or edge.edge_kind != "stair_down" or edge.direction not in DIRECTIONS:
                continue
            resumed = self._route_at_position(edge.waypoints, origin, edge.edge_kind, probe_terrain=False)
            if resumed is None or resumed[1] == 0:
                continue
            route, index = resumed
            dx, dz = DIRECTIONS[edge.direction]
            last = route[index - 1]
            gap = last[1] - y
            if gap not in (1, 2) or last != (x - gap * dx, y + gap, z - gap * dz):
                continue
            # A descending edge may store only every second step.
            prior = (x - dx, y + 1, z - dz)
            if any(
                self._geofence_blocked(self._active_geofence, lx, lz, action="mine_dfs_utility_niche")
                or self._get_block_name((lx, ly - 1, lz), cache) not in _NICHE_WALLS
                or any(self._get_block_name((lx, ly + h, lz), cache) not in PASSABLE_BLOCKS for h in (0, 1, 2))
                for lx, ly, lz in (origin, prior)
            ):
                continue
            for side in (1, -1):
                placement = self._enclosed_utility_flank(origin, (dx, dz), (side * dz, side * dx), cache)
                if placement is None:
                    continue
                px, py, pz = placement
                # Preserve the support of any recorded lane above the recess.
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

    def _stance_interrupt_message(self, last_st: dict[str, Any]) -> str:
        """Return concrete recovery guidance for movement/grounding mining interruptions."""
        if last_st.get("in_water") or last_st.get("submerged"):
            return "当前正处于水中/浮水状态，无法直接下井或掘进。请先调用 mc_skill_unstick 或 mc_move_to 游上附近干燥平地，严禁在水中重复调用 mc_skill_mine_dfs。"
        if last_st.get("in_lava"):
            return "当前接触熔岩，请立即撤离至安全干燥平地并恢复血量。"
        if last_st.get("on_ground") is False:
            return "当前未落地站稳(on_ground=False)，请先 mc_skill_unstick 或移动到附近干燥实地上站稳再继续 mc_skill_mine_dfs。"
        return "本轮采矿已中断。请核对当前站位和背包，再决定如何继续。"

    def _try_surface_collar_relocation(
        self, cur_pos: tuple[int, int, int], *, geofence: Any, deadline: float, min_hp_ref: list[float],
    ) -> bool:
        """Archive exhausted shaft and anchor a fresh collar when currently at surface height."""
        self._archive_current_shaft_to_ledger(mark_exhausted=True)
        new_site = self._relocate_to_fresh_collar_site(cur_pos, geofence=geofence, deadline=deadline, min_hp_ref=min_hp_ref)
        new_dirs = self._probe_collar_dirs(new_site, geofence=geofence)
        if new_site != cur_pos and new_dirs:
            self._clear_active_tree_only()
            self._init_collar(new_site, target_y=self.target_y, geofence=geofence, viable_dirs=new_dirs)
            return True
        return False

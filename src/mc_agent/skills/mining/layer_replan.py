"""Replan stale mining branches while retaining the known way back."""

from __future__ import annotations

import math
import time
from dataclasses import replace
from typing import Any

from mc_agent.errors import ApiError

from ._base import (
    DIG_TIMEOUT_COOLDOWN_S, DIRECTIONS, LAYER_SWITCH_MIN_DELTA, OFFSET_RETRY_STEPS, RADAR_SPINE_DESCEND_MIN_DELTA,
    SCAN_BAND, BranchSpec, ShaftEdge, ShaftNode, _floor_pos, _interpolate_cells, _inventory_counts_from_raw,
)
from ._budget import _BudgetSession


_DRY_SLICES_BEFORE_HINT = 3
_ANCIENT_DEBRIS_STALL_LIMIT = 3
_ANCIENT_DEBRIS_DRY_EXITS = frozenset({
    "dig_cell_avoided", "movement_not_confirmed", "needs_descent", "no_progress", "shaft_exhausted",
    "shaft_rejoin_blocked", "time_slice", "time_slice_progress",
})


class _LayerReplanMixin:
    @staticmethod
    def _report_target_inventory(
        result: dict[str, Any],
        inventory: dict[str, Any] | None,
        expected_items: tuple[str, ...],
        requested: int,
        *,
        target: str,
    ) -> None:
        if inventory is None:
            return
        counts = _inventory_counts_from_raw(inventory)
        target_items = {item: counts[item] for item in expected_items if counts.get(item, 0) > 0}
        total = sum(target_items.values())
        result["target_inventory_items"] = target_items
        result["target_inventory_count"] = total
        result["target_inventory_meets_goal"] = total >= requested
        if target == "iron":
            ingots, raw_iron = counts.get("iron_ingot", 0), counts.get("raw_iron", 0)
            result["iron_pickaxe_materials"] = {
                "iron_ingot": ingots,
                "raw_iron": raw_iron,
                "additional_iron_needed": max(0, 3 - ingots - raw_iron),
            }
            if raw_iron == 0 and ingots < 3:
                ore = {item: counts[item] for item in ("iron_ore", "deepslate_iron_ore") if counts.get(item, 0)}
                missing = max(0, 3 - ingots - sum(ore.values()))
                message = "raw_iron=0 且铁锭不足3：不要空烧 raw_iron 或在铁锭不足时反复合成铁镐。"
                if ore:
                    message += "背包有可熔炼的铁矿方块，熔炼时使用实际物品名。"
                hint = {"missing_iron": missing, "message": message}
                if missing:
                    hint["message"] += (
                        "先处理当前回执的安全/工具/路线阻塞，再用 mc_skill_mine_dfs(action='explore', "
                        "target='iron', target_y=16) 补矿。"
                    )
                    hint["retry_with"] = {"action": "explore", "target": "iron", "target_y": 16, "goal_count": missing}
                if ore:
                    hint["smeltable_items"] = ore
                result["iron_supply_hint"] = hint

    def _level_branch_steps(
        self, scoped: _BudgetSession | None, anchor: tuple[int, int, int], branch: BranchSpec, direction: str,
    ) -> int:
        offset = branch.kind == "offset_retry"
        steps = OFFSET_RETRY_STEPS if offset else branch.steps
        remaining = scoped.high_lateral_steps_remaining if scoped is not None else None
        if remaining is None or remaining >= steps or not self._far_above_target(anchor[1]):
            return steps
        # The excavation allowance is separate from traversing an already open, recorded passage.
        x, y, z = _floor_pos(scoped.last_status["pos"])
        dx, dz = DIRECTIONS[direction]
        cache: dict[tuple[int, int, int], str] = {}
        try:
            for distance in range(1, steps - remaining + 1):
                cell = (x + distance * dx, y, z + distance * dz)
                if cell not in self.known_corridor_positions or not self._level_walk_is_clear(cell, cell, cache=cache):
                    break
                remaining += 1
        except ApiError:
            pass
        return 0 if offset and remaining < steps else min(steps, remaining)

    def _report_explore_yield(self, result: dict[str, Any], scoped: _BudgetSession, *, target: str, requested_y: int) -> None:
        status = scoped.last_status
        collar = self.nodes.get(self.collar_node_id)
        context = (target, self.target_y, collar.anchor if collar else None, status.get("last_death"))
        grounded = (
            self._can_use_spatial_state(status) and scoped.positions
            and self._short_walk_stance_error(status, 0.0) is None
        )
        dry = result.get("target_gained") == 0 and result.get("target_gained_known", True)
        if (
            dry and grounded and collar is not None and scoped.first_pos
            and result.get("stop_reason") == "time_slice_progress"
            and abs(_floor_pos(scoped.first_pos)[1] - self.target_y) <= SCAN_BAND
            and abs(scoped.positions[-1][1] - self.target_y) <= SCAN_BAND
        ):
            previous, count = self._target_dry_streak or (None, 0)
            count = count + 1 if previous == context else 1
            self._target_dry_streak = (context, count)
            result["target_dry_slices"] = count
            if count >= _DRY_SLICES_BEFORE_HINT:
                hint = f"本井已在目标层附近连续 {count} 片无目标矿净增。请优先核对可达矿簇或改走安全的同层分支；需要换井时沿已记录的矿道回撤。"
                result.update(message=hint, recovery_hint=hint)
        else:
            self._target_dry_streak = None

        if (
            result.get("stop_reason") == "movement_not_confirmed" and dry and grounded
            and len(scoped.positions) == 1 and not scoped.dug_count and scoped.last_move_target is not None
        ):
            cluster = (self.locked_cluster or {}).get("rep")
            approach = (context, scoped.positions[0], scoped.last_move_target, cluster)
            if approach == self._last_stalled_move:
                hint = "同一落脚点向同一目标格移动再次未获确认。请先换一处有支撑的同层踏点或沿已记录矿道回撤，再继续探矿。"
                result.update(message=hint, recovery_hint=hint, unconfirmed_waypoint=list(scoped.last_move_target))
            self._last_stalled_move = approach
        else:
            self._last_stalled_move = None

        self._track_ancient_debris_stall(result, scoped, target=target, requested_y=requested_y)

    def _ancient_debris_context(self, status: dict[str, Any], target_y: int) -> tuple[Any, ...]:
        rep = (self.locked_cluster or {}).get("rep")
        return target_y, status.get("last_death"), tuple(rep) if rep else None

    @staticmethod
    def _ancient_debris_stall_receipt(count: int) -> dict[str, Any]:
        hint = "此下界路线已连续多片停留在古代残骸目标层上方。请从另一个已确认干燥的踏点进入，或沿已记录矿道回撤后再规划。"
        return {"ok": False, "requires_replan": True, "stop_reason": "ancient_debris_stalled",
                "stalled_slices": count, "message": hint, "recovery_hint": hint}

    def _track_ancient_debris_stall(
        self, result: dict[str, Any], scoped: _BudgetSession, *, target: str, requested_y: int,
    ) -> None:
        if result.get("stop_reason") == "ancient_debris_stalled":
            return  # A rejected retry did not add another mining attempt.
        previous = self._ancient_debris_streak
        self._ancient_debris_streak = None
        status = scoped.last_status
        if (
            target != "ancient_debris" or self._ledger_dimension != "the_nether" or not self.matches_dimension(status)
            or not scoped.first_pos or not scoped.positions or self._short_walk_stance_error(status, 0.0)
            or result.get("stop_reason") not in _ANCIENT_DEBRIS_DRY_EXITS
            or result.get("target_gained") != 0 or result.get("target_gained_known") is False
        ):
            return
        start, end = _floor_pos(scoped.first_pos), scoped.positions[-1]
        if start[1] <= requested_y + RADAR_SPINE_DESCEND_MIN_DELTA or end[1] < start[1]:
            return
        context = self._ancient_debris_context(status, requested_y)
        cluster = context[-1]
        if cluster is not None and math.dist(start, cluster) - math.dist(end, cluster) >= 2.0:
            return
        count = previous[2] + 1 if previous is not None and previous[:2] == (context, start) else 1
        self._ancient_debris_streak = (context, end, count, time.monotonic() + DIG_TIMEOUT_COOLDOWN_S)
        if count >= _ANCIENT_DEBRIS_STALL_LIMIT:
            result["previous_stop_reason"] = result["stop_reason"]
            result.update(self._ancient_debris_stall_receipt(count))

    def _blocked_ancient_debris_retry(self, profile: dict[str, Any]) -> dict[str, Any] | None:
        previous = self._ancient_debris_streak
        if profile["profile_key"] != "ancient_debris" or self._ledger_dimension != "the_nether" or previous is None:
            return None
        context, end, count, cooldown_until = previous
        if count < _ANCIENT_DEBRIS_STALL_LIMIT:
            return None
        status = self.bot.status()
        if (
            time.monotonic() >= cooldown_until or not self.matches_dimension(status) or self._short_walk_stance_error(status, 0.0)
            or self._ancient_debris_context(status, profile["target_y"]) != context or _floor_pos(status["pos"]) != end
        ):
            self._ancient_debris_streak = None
            return None
        pos = status.get("raw_pos", status["pos"])
        return dict(self._ancient_debris_stall_receipt(count), action="explore", target="ancient_debris",
                    target_gained=0, pos_before=pos, pos_after=pos, tree=self.snapshot())

    def _scan_for_explore_target(
        self, anchor: tuple[int, int, int], *, target_y: int, target_blocks: tuple[str, ...],
        max_tier: int, geofence: Any,
    ) -> bool:
        previous_y = self.target_y
        try:
            self.target_y = target_y
            self._scan_ore_radar(anchor, target_blocks=target_blocks, max_tier=max_tier, geofence=geofence, force=True)
        finally:
            self.target_y = previous_y

        self.target_y = target_y
        return previous_y - target_y >= LAYER_SWITCH_MIN_DELTA and self._prune_stale_ascents(target_y)

    def _prune_stale_ascents(self, target_y: int) -> bool:
        pruned = False
        for node in self.nodes.values():
            ore = self._best_radar_target_for_anchor(node.anchor, at_spine=True)
            for branch in node.branches:
                if (
                    branch.kind != "stair_up" or branch.status not in {"pending", "active"}
                    or branch.branch_target_y is None or branch.branch_target_y <= target_y + SCAN_BAND
                ):
                    continue
                dx, dz = DIRECTIONS.get(branch.direction, (0, 0))
                x, y, z = node.anchor
                if (
                    ore is not None and ore[1] > y and abs(ore[1] - branch.branch_target_y) <= SCAN_BAND
                    and (ore[0] - x) * dx + (ore[2] - z) * dz > 0
                ):
                    continue
                branch.status = "pruned"
                branch.prune_reason = "stale_ascent_for_target_layer"
                pruned = True
        return pruned

    def _shaft_anchor_at(
        self, pos: tuple[int, int, int],
    ) -> tuple[ShaftNode | None, int | None, ShaftEdge | None]:
        for node in self.nodes.values():
            if node.anchor == pos:
                return node, node.parent_id, node.edge_from_parent
        for child in self.nodes.values():
            edge, parent = child.edge_from_parent, self.nodes.get(child.parent_id)
            if edge is None or parent is None:
                continue
            route = self._route_at_position(edge.waypoints, pos, edge.edge_kind)
            if route is not None and route[0][0] == parent.anchor:
                waypoints, index = route
                return None, parent.node_id, replace(edge, waypoints=waypoints[:index + 1])
        return None, None, None

    def _replan_shallower_layer(
        self, stance: dict[str, Any], pos: tuple[int, int, int], *,
        target_y: int, geofence: Any, target_blocks: tuple[str, ...] = (), max_tier: int = 0,
        side_step_deadline: float | None = None, refresh_current: bool = False,
    ) -> bool:
        below_band = pos[1] < target_y - SCAN_BAND
        if (below_band and not refresh_current) or self._short_walk_stance_error(stance, 0.0):
            return False
        node, parent_id, incoming_edge = self._shaft_anchor_at(pos)
        try:
            if not self._level_walk_is_clear(pos, pos):
                return False
            if below_band:
                # An old radar branch can outlive its ore lead. Only continue
                # from the recorded shaft with a verified lead back toward the requested band.
                ore = self._best_radar_target_for_anchor(pos, at_spine=True)
                if (
                    (node is None and incoming_edge is None)
                    or (self.locked_cluster or {}).get("mob_nearby")
                    or ore is None or ore[1] < pos[1]
                    or abs(ore[1] - target_y) >= LAYER_SWITCH_MIN_DELTA
                    or self._get_block_name(ore) not in target_blocks
                ):
                    return False
                health = stance.get("health")
                current = self.bot.status()
                if (
                    self._short_walk_stance_error(current, float(health) if isinstance(health, (int, float)) else 0.0)
                    or current.get("busy") or _floor_pos(current["pos"]) != pos
                ):
                    return False
        except ApiError:
            return False

        previous_y = self.target_y
        try:
            self.target_y = target_y
            if target_blocks and not refresh_current:
                self._scan_ore_radar(pos, target_blocks=target_blocks, max_tier=max_tier, geofence=geofence, force=True)
            candidates = tuple(d for d in DIRECTIONS if not self._cuts_incoming_stair(pos, incoming_edge, d))
            blockers: dict[str, dict[str, Any]] = {}
            directions = self._probe_collar_dirs(pos, geofence=geofence, dry_only=True, directions=candidates, blockers=blockers)
            if not directions and side_step_deadline is not None and not below_band:
                origin = pos
                health = stance.get("health")
                pos, directions, _ = self._recover_collar_side_step(
                    origin, blockers, geofence=geofence, deadline=side_step_deadline,
                    min_hp_ref=[float(health) if isinstance(health, (int, float)) else 20.0], keep_return_step=True,
                )
                if not directions:
                    return False
                side_node, side_parent, side_edge = self._shaft_anchor_at(pos)
                if side_node is None and side_edge is None:
                    path = _interpolate_cells(origin, pos)
                    if node is not None:
                        dx, dz = path[1][0] - origin[0], path[1][2] - origin[2]
                        direction = next(d for d, delta in DIRECTIONS.items() if delta == (dx, dz))
                        side_parent, side_edge = node.node_id, ShaftEdge("offset_sidestep", direction, path)
                    elif incoming_edge is not None:
                        side_parent = parent_id
                        side_edge = replace(incoming_edge, waypoints=[*incoming_edge.waypoints, *path[1:]])
                node, parent_id, incoming_edge = side_node, side_parent, side_edge
                directions = [d for d in directions if not self._cuts_incoming_stair(pos, incoming_edge, d)]
            if not directions:
                return False
            kind, branches = self._collar_branch_plan(pos, directions, geofence=geofence)
            if below_band:
                branches = [branch for branch in branches if branch.kind != "stair_down" and branch.direction in directions]
                if not branches:
                    return False
        finally:
            self.target_y = previous_y

        if node is None and incoming_edge is not None:
            node = self._create_node(
                kind=kind, anchor=pos, parent_id=parent_id, edge_from_parent=incoming_edge, branches=[],
            )
        if node is None:
            self._archive_current_shaft_to_ledger(mark_exhausted=False)
            self._clear_active_tree_only()
            self.target_y = target_y
            self._init_collar(pos, target_y=target_y, geofence=geofence, viable_dirs=directions)
        else:
            for saved_node in self.nodes.values():
                saved_node.branches = [branch for branch in saved_node.branches if branch.status == "completed"]
            node.kind = "switchback" if kind == "collar" and node.parent_id is not None else kind
            node.branches.extend(branches)
            self.active_node_id = node.node_id
            self.target_y = target_y
            self.dry_calls = 0
        return True

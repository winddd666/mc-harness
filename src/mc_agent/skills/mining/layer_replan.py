"""Replan stale mining branches while retaining the known way back."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from mc_agent.errors import ApiError

from ._base import DIRECTIONS, LAYER_SWITCH_MIN_DELTA, SCAN_BAND, ShaftEdge, ShaftNode, _floor_pos, _interpolate_cells


class _LayerReplanMixin:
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

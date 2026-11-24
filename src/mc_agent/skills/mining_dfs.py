"""Path-compressed MiningDFS engine facade (implementation split under mc_agent.skills.mining)."""

from __future__ import annotations

from mc_agent.skills.mining._budget import (
    _MiningDeadline,
    _CollarResupplyDeadline,
    _MiningLifeChanged,
    _MiningMovementInterrupted,
    _BudgetSession,
)
from mc_agent.skills.mining._base import (
    deque,
    Callable,
    copy,
    dataclasses,
    inspect,
    json,
    math,
    os,
    pathlib,
    re,
    time,
    Any,
    httpx,
    ApiError,
    assess_world_target,
    normalize_dimension,
    BLOCK_MIN_PICKAXE_TIER,
    EXPECTED_BLOCK_DROPS,
    PICKAXE_TIERS,
    SHAFT_SEAL_BLOCKS,
    _best_pickaxe_in_inv,
    _compute_empty_slots,
    _expected_drops_for_blocks,
    _inventory_counts,
    _inventory_counts_from_raw,
    _inventory_snapshot_and_counts,
    _normalize_drop_name,
    _positive_inv_delta,
    _total_planks,
    DIRECTIONS,
    OPPOSITE_DIR,
    LEFT_RIGHT_DIRS,
    AIR_BLOCKS,
    FLUID_BLOCKS,
    LAVA_BLOCKS,
    FALLING_BLOCKS,
    UTILITY_BLOCKS,
    PASSABLE_BLOCKS,
    FLIMSY_FLOOR_BLOCKS,
    FLIMSY_FLOOR_SUFFIXES,
    HAZARD_FLOOR_BLOCKS,
    ROCK_BLOCKS,
    SURFACE_GROUND_BLOCKS,
    TRACKED_ORES,
    ORE_DFS_PROFILES,
    DEFAULT_MAX_DURABILITY,
    RADAR_SCAN_RADIUS,
    VEIN_HOOK_RADAR_RADIUS,
    VEIN_HOOK_FISHBONE_RADIUS,
    VEIN_HOOK_SCAN_RADIUS,
    DEPTH_RESET_THRESHOLD,
    SCAN_BAND,
    LAYER_SWITCH_MIN_DELTA,
    CLIMB_HEIGHT_TOLERANCE,
    OFFSET_RETRY_STEPS,
    NODE_REJOIN_DISTANCE,
    SPINE_DESCEND_MIN_DELTA,
    RADAR_SPINE_DESCEND_MIN_DELTA,
    RECRAFT_PICK_DURABILITY,
    MAX_IDLE_ITERATIONS,
    MAX_IDLE_SECONDS,
    DIG_TIMEOUT_COOLDOWN_S,
    DIG_RECOVERY_RESERVE_S,
    WATER_SHAFT_COOLDOWN_S,
    FLUID_ABORT_LIMIT,
    IDLE_CALLS_BEFORE_RELOCATE,
    DRY_CALLS_BEFORE_ABANDON,
    DROP_PICKUP_RADIUS_MANHATTAN,
    FLUID_ABORT_REASONS,
    EXHAUSTED_COLLAR_MIN_SEP,
    UNREACHABLE_ORE_COOLDOWN_S,
    normalize_dfs_strategy,
    BranchSpec,
    ShaftEdge,
    ShaftNode,
    _WaterInterruptedShaft,
    DeferredOreRecord,
    WorldLedger,
    _default_ledger_path_for_bot,
    _should_focus_target_only,
    _resolve_target_profile,
    _extract_item_remaining_durability,
    _pickaxe_inventory_summary,
    _choose_pickaxe_for_tier,
    _seal_reserve,
    _pick_seal_material,
    _stone_pickaxe_headroom,
    _pickaxe_low_hint,
    _has_collar_resupply_materials,
    _can_stack_expected_drop,
    _is_two_step_stair,
    _is_two_block_vertical_gap,
    _descent_start_beside_anchor,
    _descending_waypoint_prefix,
    _omitted_waypoint_index,
    _interpolate_cells,
    _floor_pos,
)

from mc_agent.skills.mining.navigation import _NavigationMixin
from mc_agent.skills.mining.collar_radar import _CollarRadarMixin
from mc_agent.skills.mining.climb_drops import _ClimbDropsMixin
from mc_agent.skills.mining.vein_extract import _VeinExtractMixin
from mc_agent.skills.mining.retreat import _RetreatMixin
from mc_agent.skills.mining.utility_niches import _UtilityNicheMixin
from mc_agent.skills.mining._dimension_ledger import _DimensionLedgerMixin
from mc_agent.skills.mining.edges_branches import _EdgesBranchesMixin
from mc_agent.skills.mining.layer_replan import _LayerReplanMixin
from mc_agent.skills.mining.runner import _RunnerMixin

class MiningDFSEngine(
    _NavigationMixin,
    _CollarRadarMixin,
    _ClimbDropsMixin,
    _VeinExtractMixin,
    _RetreatMixin,
    _UtilityNicheMixin,
    _DimensionLedgerMixin,
    _EdgesBranchesMixin,
    _LayerReplanMixin,
    _RunnerMixin,
):
    """Stateful path-compressed underground mining tree supporting 'fishbone' and 'radar' strategies."""
    def __init__(
        self,
        skills: Any,
        *,
        ledger_path: pathlib.Path | str | None = None,
        strategy: str | None = None,
    ) -> None:
        self.skills = skills
        self.bot = skills.bot
        self._explicit_strategy: str | None = normalize_dfs_strategy(strategy) if strategy is not None else None
        self.strategy: str = self._explicit_strategy or normalize_dfs_strategy(None)
        self._init_dimension_ledger(ledger_path)
        self.recrafted_picks: int = 0
        self.lost_drops: int = 0
        self.stone_pick_rock_equips: int = 0
        self.ore_pick_equips: int = 0
        self.dug_during_return: int = 0
        self.relocations_count: int = 0
        self.surgical_extractions: int = 0
        self.verified_ore_pickups: int = 0
        self.drop_receipts: dict[int, dict[str, Any]] = {}
        self._active_geofence: Any = None
        self._deadline: float | None = None
        self._budget_session: _BudgetSession | None = None



    def _refresh_strategy(self, override: str | None = None) -> str:
        if override is not None:
            self._explicit_strategy = normalize_dfs_strategy(override)
            self.strategy = self._explicit_strategy
        elif self._explicit_strategy is None:
            self.strategy = normalize_dfs_strategy(None)
        return self.strategy


    @property
    def radar_enabled(self) -> bool:
        return self.strategy in {"v5", "radar"}


    @property
    def surgical_enabled(self) -> bool:
        return self.strategy == "radar"


    def _clear_active_tree_only(self) -> None:
        self.nodes.clear()
        self.next_node_id = 1
        self.collar_node_id = None
        self.active_node_id = None
        self._explore_backtrack_stop = None
        self._last_stalled_move = self._target_dry_streak = None
        self.sealed_positions.clear()
        self._last_radar_anchor = None


    def _active_shaft_is_retired(self) -> bool:
        collar = self.nodes.get(self.collar_node_id)
        return collar is not None and (
            collar.anchor in self.exhausted_collars
            or any(
                shaft.get("retired") and tuple(shaft.get("collar_anchor") or ()) == collar.anchor
                for shaft in self.ledger.saved_shafts
            )
        )


    def _detach_retired_shaft(self) -> None:
        if self._active_shaft_is_retired():
            self._clear_active_tree_only()


    def _mark_ore_unreachable(self, pt: tuple[int, int, int], reason: str) -> None:
        self.unreachable_ores[pt] = (time.monotonic() + UNREACHABLE_ORE_COOLDOWN_S, reason)
        if pt in self.radar_targets:
            self.radar_targets = [p for p in self.radar_targets if p != pt]
        if self.locked_cluster and tuple(self.locked_cluster.get("rep") or ()) == pt:
            self.locked_cluster = None


    def _is_ore_unreachable(self, pt: tuple[int, int, int]) -> bool:
        rec = self.unreachable_ores.get(pt)
        if rec is None:
            return False
        if rec[0] <= time.monotonic():
            del self.unreachable_ores[pt]
            return False
        return True


    def _archive_current_shaft_to_ledger(self, *, mark_exhausted: bool = False) -> None:
        if self.collar_node_id is None or self.collar_node_id not in self.nodes:
            return
        collar_anc = self.nodes[self.collar_node_id].anchor
        exhausted = mark_exhausted or not self._tree_has_pending_branches()
        if exhausted and collar_anc not in self.exhausted_collars:
            self.exhausted_collars.append(collar_anc)
        # Always persist the node graph + waypoints. For an exhausted shaft this is the
        # "route home" we can walk later without re-digging stairs.
        self.ledger.upsert_shaft(
            {
                "collar_anchor": list(collar_anc),
                "target_y": self.target_y,
                "collar_node_id": self.collar_node_id,
                "active_node_id": self.active_node_id,
                "next_node_id": self.next_node_id,
                "nodes": [n.to_dict() for n in self.nodes.values()],
                "retired": bool(exhausted),
            }
        )
        if exhausted:
            self.ledger.record_exhausted_collar(collar_anc)
        self.ledger.save()


    def _tree_has_pending_branches(self) -> bool:
        for n in self.nodes.values():
            if any(b.status == "pending" for b in n.branches):
                return True
            if n.kind == "spine" and any(
                b.kind == "branch_leaf"
                and b.status == "completed"
                and b.prune_reason != "promoted_to_spine"
                and len(b.completed_waypoints) >= 3
                for b in n.branches
            ):
                return True
        return False

    def _next_explore_branch(
        self, node: ShaftNode, blocked_branches: set[int], *, target_blocks: tuple[str, ...], geofence: Any,
        min_hp_ref: list[float],
    ) -> BranchSpec | None:
        edge = node.edge_from_parent
        drop = node.anchor[1] - self.target_y
        descent_gap = RADAR_SPINE_DESCEND_MIN_DELTA if self.radar_enabled else SPINE_DESCEND_MIN_DELTA
        if (
            node.kind == "spine" and (edge is not None or self.radar_enabled) and drop > descent_gap
            and not any(b.kind == "stair_down" and b.branch_target_y == self.target_y for b in node.branches)
            and (not self.radar_enabled or self._best_radar_target_for_anchor(node.anchor, at_spine=True) is None)
        ):
            # Refresh a saved spine whose plan has no descent for the current target.
            forward = edge.direction if edge is not None else next(
                (branch.direction for branch in node.branches if branch.kind == "spine_forward"), "north",
            )
            plan = self._spine_branches(forward, node.anchor, geofence)
            if plan and plan[0].kind == "stair_down":
                node.branches.insert(0, plan[0])
        pending = [
            branch for branch in node.branches if branch.status == "pending" and id(branch) not in blocked_branches
        ]
        first = pending[0] if pending else None
        level_kinds = {"spine_forward", "branch_leaf"}
        if (
            first is not None and first.kind in level_kinds and node.kind == "spine"
            and self.radar_enabled and self._far_above_target(node.anchor[1])
        ):
            descent = next((branch for branch in pending if branch.kind == "stair_down"), None)
            if descent is not None:
                return descent
            first_new = len(node.branches)
            if edge is not None and self._retry_spine_descent_at_depth(node, edge, geofence=geofence, min_hp_ref=min_hp_ref):
                return node.branches[first_new]
        if (
            first is None or first.kind not in level_kinds or node.kind != "spine" or not self.surgical_enabled
            or abs(node.anchor[1] - self.target_y) > SCAN_BAND or (self.locked_cluster or {}).get("mob_nearby")
        ):
            return first
        target = self._best_radar_target_for_anchor(node.anchor, at_spine=True)
        if target is None or abs(target[1] - node.anchor[1]) > 3 or math.dist(target, node.anchor) > VEIN_HOOK_RADAR_RADIUS:
            return first
        if self._radar_direction_projection(node.anchor, first.direction, at_spine=True) > 0:
            return first

        forward = edge.direction if edge is not None else first.direction
        for candidate in self._spine_branches(forward, node.anchor, geofence):
            projection = self._radar_direction_projection(node.anchor, candidate.direction, at_spine=True)
            if candidate.kind not in level_kinds or projection <= 0:
                continue
            existing = [branch for branch in node.branches if branch.direction == candidate.direction and branch.kind in level_kinds]
            saved = next((branch for branch in existing if branch.status == "pending" and id(branch) not in blocked_branches), None)
            if existing and saved is None:
                continue
            try:
                if self._get_block_name(target) not in target_blocks:
                    break
            except ApiError:
                break
            if saved is not None:
                return saved
            node.branches.insert(node.branches.index(first), candidate)
            return candidate
        return first


    def _far_above_target(self, y: int) -> bool:
        return y - self.target_y > 30

    def _below_collar_relocation_height(self, y: int) -> bool:
        collar = self.nodes.get(self.collar_node_id)
        ceiling = self.collar_ceiling_y
        if collar is not None:
            ceiling = collar.anchor[1] if ceiling is None else max(ceiling, collar.anchor[1])
        return ceiling is not None and y <= ceiling - 20

    @staticmethod
    def _collar_climb_heights(ceiling_y: int) -> tuple[int, int]:
        """Return the climb target and minimum accepted height for this collar."""
        target_y = int(ceiling_y) - 16
        return target_y, target_y - CLIMB_HEIGHT_TOLERANCE

    def _connect_descent_entry(
        self, anchor: tuple[int, int, int], route: list[tuple[int, int, int]],
    ) -> list[tuple[int, int, int]]:
        if not route:
            return route
        entry = route[0]
        dx, drop, dz = entry[0] - anchor[0], anchor[1] - entry[1], entry[2] - anchor[2]
        if drop not in (0, 1, 2) or abs(dx) + abs(dz) != max(1, drop) or dx * dz:
            return route
        try:
            if drop == 0:
                return [anchor, *route] if self._level_walk_is_clear(entry, anchor) else route

            # A resumed descent can start below its saved node. Re-read both ends and
            # any skipped step before making the excavated prefix part of the return route.
            connection = _interpolate_cells(anchor, entry)
            cache: dict[tuple[int, int, int], str] = {}
            for index, (x, y, z) in enumerate(connection):
                clearance = [(x, y + offset, z) for offset in range(2 if index else 1, -1, -1)]
                if (
                    self._geofence_blocked(self._active_geofence, x, z, action="mine_dfs_rejoin") is not None
                    or not self._is_solid_floor((x, y - 1, z), cache)
                    or any(self._get_block_name(cell, cache) not in PASSABLE_BLOCKS for cell in clearance)
                    or self._adjacent_fluid_or_falling(clearance, cache) is not None
                ):
                    return route
        except ApiError:
            return route
        return [*connection[:-1], *route]

    @staticmethod
    def _offhand_item_name(inventory: dict[str, Any]) -> str | None:
        item = inventory.get("offhand") or next((
            row for row in inventory.get("items") or [] if isinstance(row, dict) and row.get("slot") == 45
        ), {})
        return str(item.get("name") or "").removeprefix("minecraft:") or None

    def _run_with_pickaxe_handoff(self, scoped: _BudgetSession, **kwargs: Any) -> dict[str, Any]:
        try:
            result = self._run(**kwargs)
            if result.get("ok") and result.get("target") == "iron" and result.get("target_gained", 0) > 0:
                try:
                    if niche := self._prepare_utility_niche(scoped):
                        result["utility_niche"] = niche
                except _MiningMovementInterrupted as exc:
                    if exc.position is None and result.get("pos_after") is not None:
                        result["last_confirmed_pos"] = result["pos_after"]
                    result.update(
                        ok=False, requires_replan=True, stop_reason=exc.stop_reason, pos_after=exc.position,
                        message="预留侧龛时动作中断。请先核对当前站位和附近威胁。",
                    )
                    return result
        except _MiningDeadline:
            self._finish_pickaxe_handoff(scoped)
            if str(kwargs.get("action") or "explore").strip().lower() == "explore":
                scoped.refresh_inventory_after_dig_timeout()
            raise
        if result.get("stop_reason") not in {"hurt", "not_ready", "not_grounded", "unsafe_stance", "interrupted"}:
            self._finish_pickaxe_handoff(scoped)
        if scoped.pickaxe_handoff is not None:
            result["pickaxe_handoff"] = scoped.pickaxe_handoff
        return result

    def _finish_pickaxe_handoff(self, scoped: _BudgetSession) -> None:
        deadline = scoped.pickaxe_handoff_deadline
        if deadline is None or scoped.timeout_path is not None or deadline - time.monotonic() <= 0.25:
            return
        work_deadline = scoped.deadline
        scoped.deadline = deadline
        try:
            inventory = self.bot.inventory()
            picks, _, _ = _pickaxe_inventory_summary(inventory)
            parked = next((pick for pick in picks if pick["in_offhand"] and pick["tier"] >= 3), None)
            if parked is None:
                return
            item = parked["name"]
            scoped.pickaxe_handoff = {"item": item, "restored": False}
            replacement = self._find_offhand_swap_item(inventory, max_exclude_tier=parked["tier"], original=scoped.original_offhand)
            status = self.bot.status()
            if (
                replacement is None or status.get("alive") is not True or status.get("ready") is not True
                or self._recorded_walk_interruption(status) or status.get("busy")
                or status.get("on_ground") is not True or status.get("submerged")
            ):
                return
            self.bot.call("equip", {"item": replacement, "slot": "off-hand"})
            after = self.bot.inventory()
            self.bot.status()  # The budget session rejects a change of life before accepting either slot.
            picks, _, _ = _pickaxe_inventory_summary(after)
            scoped.pickaxe_handoff["restored"] = self._offhand_item_name(after) == replacement and any(
                not pick["in_offhand"] and pick["name"] == item and pick["remaining"] == parked["remaining"]
                for pick in picks
            )
        except (ApiError, _MiningDeadline, httpx.HTTPError):
            return
        finally:
            scoped.deadline = work_deadline

    def _climb_arrival(self, climb: dict[str, Any]) -> dict[str, Any]:
        collar_y = climb["recorded_collar_y"]
        at_collar_height = collar_y is not None and climb["end_y"] >= collar_y
        climb["recorded_collar_height_reached"] = at_collar_height
        evidence = self._climb_surface_evidence(climb["end_y"]) if collar_y is None or at_collar_height else None
        climb["surface_confirmed"] = evidence is not None
        if evidence is not None:
            return {
                "stop_reason": "surface_reached",
                "message": f"已在地表落脚，当前位置为 {evidence['pos']}。",
                "surface_evidence": evidence,
            }
        return {"stop_reason": "climb_target_reached", "message": self._climb_arrival_message(climb)}

    def _climb_surface_evidence(self, end_y: int) -> dict[str, Any] | None:
        scoped = self._budget_session
        now = time.monotonic()
        if scoped is None or scoped.deadline - now < 0.25:
            return None
        status = scoped.last_status
        if (
            status.get("on_ground") is not True or not status.get("dimension")
            or normalize_dimension(status["dimension"]) != "overworld"
            or not self._climb_target_reached(status, end_y)
        ):
            return None
        x, y, z = _floor_pos(status["pos"])
        if y != end_y:
            return None

        # Use the same surface materials as staircase, with a clear column
        # above the actual landing. This probe cannot consume the whole slice.
        previous_deadline, previous_timeout = scoped.deadline, scoped.timeout_path
        scoped.deadline = min(previous_deadline, now + 1.5)
        try:
            floor = self._get_block_name((x, y - 1, z))
            if floor not in {"grass_block", "podzol", "mycelium", "sand", "red_sand", "snow_block"}:
                return None
            if all(self._get_block_name((x, y + offset, z)) in AIR_BLOCKS for offset in range(14)):
                return {"floor": floor, "pos": status.get("raw_pos", status["pos"]), "basis": "surface_ground_and_clear_column"}
        except (ApiError, _MiningDeadline):
            pass
        finally:
            scoped.deadline, scoped.timeout_path = previous_deadline, previous_timeout
        return None

    def _recorded_walk_interruption(self, status: dict[str, Any], min_hp: float | None = None) -> str | None:
        if not status.get("pos") or status.get("alive") is False or status.get("ready") is False:
            return "not_ready"
        health = status.get("health")
        if min_hp is not None and isinstance(health, (int, float)) and health < min_hp:
            return "hurt"
        if not status.get("on_ground", True) or status.get("in_water") or status.get("in_lava"):
            return "not_grounded"
        return None

    def _short_walk_stance_error(self, status: dict[str, Any], min_hp: float) -> str | None:
        error = self._recorded_walk_interruption(status, min_hp)
        if error is None and (status.get("on_ground") is not True or status.get("submerged")):
            return "not_grounded"
        return error

    def _follow_short_walk(
        self, route: list[tuple[int, int, int]], *, deadline: float, min_hp: float,
    ) -> tuple[bool, str | None]:
        for cell in route:
            try:
                if not self._move_short_distance(cell, deadline=deadline):
                    return False, "movement_not_confirmed"
                stance = self.bot.status()
            except ApiError as exc:
                if exc.code in {"hurt", "death", "interrupted"}:
                    return False, "hurt" if exc.code == "hurt" else "not_ready"
                return False, "movement_not_confirmed"
            if (error := self._short_walk_stance_error(stance, min_hp)) is not None:
                return False, error
            if _floor_pos(stance["pos"]) != cell:
                return False, "movement_not_confirmed"
        return True, None

    def _rejoin_short_ascent(
        self, start: tuple[int, int, int], goal: tuple[int, int, int], *, deadline: float | None, min_hp: float,
    ) -> tuple[bool, str | None]:
        dx, dy, dz = (b - a for a, b in zip(start, goal))
        if dy != 2 or abs(dx) + abs(dz) != 1:
            return False, None
        now = time.monotonic()
        limit = deadline if deadline is not None else math.inf
        if limit - now < 3.0:
            return False, None
        scoped = self._budget_session
        if scoped is not None:
            previous_deadline, previous_timeout = scoped.deadline, scoped.timeout_path
            scoped.deadline = min(previous_deadline, now + 2.0)
        try:
            route = self._plan_short_ascent(start, goal, sideways=(0, 1) if dx else (1, 0))
            if not route:
                return False, None
            stance = self.bot.status()
            if error := self._short_walk_stance_error(stance, min_hp):
                return False, error
            if _floor_pos(stance["pos"]) != start:
                return False, "movement_not_confirmed"
        except (ApiError, _MiningDeadline):
            return False, None
        finally:
            if scoped is not None:
                scoped.deadline, scoped.timeout_path = previous_deadline, previous_timeout
        return self._follow_short_walk(route, deadline=min(limit, now + 6.0), min_hp=min_hp)

    def _plan_short_ascent(
        self, start: tuple[int, int, int], goal: tuple[int, int, int], *, sideways: tuple[int, int],
    ) -> list[tuple[int, int, int]]:
        """Find a dry side lane with one level step and two supported one-block rises."""
        cache: dict[tuple[int, int, int], str] = {}
        step_x, step_z = sideways

        def foothold(point: tuple[int, int, int]) -> bool:
            x, y, z = point
            return (
                self._geofence_blocked(self._active_geofence, x, z, action="mine_dfs_rejoin") is None
                and not self.skills._is_block_avoided(point)
                and self._is_solid_floor((x, y - 1, z), cache)
                and all(self._get_block_name((x, y + i, z), cache) in PASSABLE_BLOCKS for i in range(2))
            )

        if not foothold(start) or not foothold(goal):
            return []
        for side in (1, -1):
            x0, z0 = start[0] + side * step_x, start[2] + side * step_z
            x1, z1 = goal[0] + side * step_x, goal[2] + side * step_z
            y = start[1]
            for level_step in range(3):
                first = (x0, y + int(level_step != 0), z0)
                second = (x1, goal[1] - int(level_step != 2), z1)
                if not foothold(first) or not foothold(second):
                    continue
                route = [start, first, second, goal]
                if all(
                    self._get_block_name((x, y0 + 2, z), cache) in PASSABLE_BLOCKS
                    for (x, y0, z), (_, y1, _) in zip(route, route[1:]) if y1 > y0
                ):
                    return route[1:]
        return []

    def _pickup_step_is_clear(self, start: tuple[int, int, int], lower: tuple[int, int, int]) -> bool:
        dx, dy, dz = (end - begin for begin, end in zip(start, lower))
        if dy != -1 or dx * dz or not 1 <= abs(dx) + abs(dz) <= 4:
            return False
        cells = _interpolate_cells(start, (lower[0], start[1], lower[2]))
        cache: dict[tuple[int, int, int], str] = {}
        for upper_end, (x, y, z) in reversed(list(zip(cells, cells[1:]))):
            # Check both legs and the clearance needed to climb back up.
            if (
                self._level_walk_is_clear(start, upper_end, cache=cache)
                and self._level_walk_is_clear((x, y - 1, z), lower, cache=cache)
                and self._get_block_name((x, y + 1, z), cache) in PASSABLE_BLOCKS
            ):
                return True
        return False

    def _target_drop_approach(
        self, current: tuple[int, int, int], origin: tuple[int, int, int],
        drop: tuple[int, int, int], ore: tuple[int, int, int], *, allow_ore_step: bool,
    ) -> tuple[int, int, int] | None:
        # Floor ore is already safe to approach from the confirmed side. For
        # other drops, use a verified lower ledge only when a level approach fails.
        if (
            allow_ore_step and current == origin and drop == ore
            and abs(current[0] - drop[0]) + abs(current[2] - drop[2]) == 1
            and self._pickup_step_is_clear(current, drop)
        ):
            return drop
        level = (drop[0], current[1], drop[2])
        if self._level_walk_is_clear(current, level):
            return level
        if current == origin and self._pickup_step_is_clear(current, drop):
            return drop
        return None

    def _confirmed_pickup_landing(self, goal: tuple[int, int, int], before: dict[str, Any]) -> bool:
        status = self.bot.status()
        old_health, health = before.get("health"), status.get("health")
        return (
            status.get("on_ground") is True and self._climb_target_reached(status, goal[1])
            and _floor_pos(status["pos"]) == goal
            and (status.get("dimension"), status.get("last_death")) == (before.get("dimension"), before.get("last_death"))
            and not (isinstance(old_health, (int, float)) and isinstance(health, (int, float)) and health < old_health)
        )

    def _utility_on_level_route(
        self, cells: list[tuple[int, int, int]],
    ) -> tuple[int, int, int] | None:
        cache: dict[tuple[int, int, int], str] = {}
        for x, y, z in cells:
            feet = self._get_block_name((x, y, z), cache)
            head = self._get_block_name((x, y + 1, z), cache)
            if feet in UTILITY_BLOCKS or head in UTILITY_BLOCKS:
                return (x, y, z)
            if feet not in PASSABLE_BLOCKS or head not in PASSABLE_BLOCKS or not self._is_solid_floor((x, y - 1, z), cache):
                break
        return None

    def _describe_backtrack_obstruction(self, start: tuple[int, int, int], waypoint: tuple[int, int, int]) -> str:
        dx, dy, dz = (end - begin for begin, end in zip(start, waypoint))
        try:
            if not dy and not dx * dz and 1 < abs(dx) + abs(dz) <= 6:
                waypoint = self._utility_on_level_route(_interpolate_cells(start, waypoint)[1:]) or waypoint
            x, y, z = waypoint
            feet = self._get_block_name(waypoint)
            head = self._get_block_name((x, y + 1, z))
        except ApiError:
            x, y, z = waypoint
            feet, head = "?", "?"
        return f"backtrack_blocked@{x},{y},{z}(feet={feet},head={head},from={start[0]},{start[1]},{start[2]})"

    def _plan_level_detour(
        self, start: tuple[int, int, int], destination: tuple[int, int, int],
        *, bypass: tuple[int, int, int] | None, deadline: float,
    ) -> list[tuple[int, int, int]]:
        dx, dy, dz = (end - begin for begin, end in zip(start, destination))
        length = abs(dx) + abs(dz)
        if dy or dx * dz or not 2 <= length <= 6:
            return []
        direct = _interpolate_cells(start, destination)
        if bypass is not None and bypass not in direct[1:-1]:
            return []

        def parallel_passage(rejoin: tuple[int, int, int]) -> list[tuple[int, int, int]]:
            for side in (1, -1):
                if deadline - time.monotonic() < 0.2:
                    break
                ox, oz = (0, side) if dx else (side, 0)
                side_start = (start[0] + ox, start[1], start[2] + oz)
                side_end = (rejoin[0] + ox, rejoin[1], rejoin[2] + oz)
                corners = (start, side_start, side_end, rejoin)
                if all(self._level_walk_is_clear(a, b) for a, b in zip(corners, corners[1:])):
                    return [*_interpolate_cells(side_start, side_end), rejoin]
            return []

        if length <= 4 and (route := parallel_passage(destination)):
            return route

        # A recorded segment can span farther than the parallel opening at the
        # furnace. Rejoin just after that block, then verify the rest in the old lane.
        candidates = [cell for cell in direct[1:min(4, length)] if bypass is None or cell == bypass]
        blocker = self._utility_on_level_route(candidates)
        if blocker is not None:
            for index in range(direct.index(blocker) + 1, min(4, length) + 1):
                rejoin = direct[index]
                if self._level_walk_is_clear(rejoin, destination) and (route := parallel_passage(rejoin)):
                    return [*route, *direct[index + 1:]]
        return []

    def _recover_collar_side_step(
        self, pos: tuple[int, int, int], blockers: dict[str, dict[str, Any]], *,
        geofence: Any, deadline: float, min_hp_ref: list[float], keep_return_step: bool = False,
    ) -> tuple[tuple[int, int, int], list[str], dict[str, Any] | None]:
        failure = {"stop_reason": "no_viable_collar_direction", "collar_blockers": blockers}
        candidates = [_floor_pos(row["safe_side_step"]) for row in blockers.values() if "safe_side_step" in row]
        if not candidates or pos[1] <= self.target_y + 10 or deadline - time.monotonic() < 2.0:
            return pos, [], failure
        if self._probe_dry_descent(pos, directions=(), geofence=geofence, min_hp_ref=min_hp_ref) is None:
            return pos, [], failure

        # A one-block ledge can continue onto a solid shoulder. Check the
        # neighboring cells first, then one more cell along each verified direction.
        farther = [(2 * x - pos[0], pos[1], 2 * z - pos[2]) for x, _, z in candidates]
        for stand in (*candidates, *farther):
            if deadline - time.monotonic() < 2.0:
                break
            try:
                if not self._level_walk_is_clear(pos, stand):
                    continue
                outward = tuple(d for d, (dx, dz) in DIRECTIONS.items()
                                if not keep_return_step or dx * (stand[0] - pos[0]) + dz * (stand[2] - pos[2]) >= 0)
                directions = self._probe_collar_dirs(stand, geofence=geofence, dry_only=True, directions=outward)
            except ApiError:
                continue
            if not directions:
                continue
            try:
                self._move_short_distance(stand, deadline=deadline)
            except ApiError:
                pass
            branches = self._probe_dry_descent(
                stand, directions=tuple(directions), geofence=geofence, min_hp_ref=min_hp_ref,
            )
            if branches:
                return stand, [branch.direction for branch in branches], None
            current = _floor_pos(self.bot.status()["pos"])
            if current != pos:
                return current, [], {"stop_reason": "no_viable_collar_direction"}
            break
        return pos, [], failure

    def _repair_recorded_descent_floor(self, start: tuple[int, int, int], step: tuple[int, int, int]) -> bool:
        x, y, z = step
        if start[1] != y + 1 or abs(start[0] - x) + abs(start[2] - z) != 1:
            return False
        support, head = (x, y - 1, z), (x, y + 1, z)
        cache: dict[tuple[int, int, int], str] = {}
        try:
            stance = self.bot.status()
            if (
                stance.get("alive") is False or stance.get("ready") is False
                or stance.get("on_ground") is not True or stance.get("in_water") or stance.get("in_lava")
                or not stance.get("pos") or _floor_pos(stance["pos"]) != start
                or self._geofence_blocked(self._active_geofence, x, z, action="mine_dfs_rejoin") is not None
                or self.skills._is_block_avoided(support)
                or self._get_block_name(support, cache) not in AIR_BLOCKS
                or any(self._get_block_name(cell, cache) not in PASSABLE_BLOCKS for cell in (step, head))
                or not self._is_solid_floor((start[0], start[1] - 1, start[2]), cache)
                or not self._is_solid_floor((x, y - 2, z), cache)
                or self._adjacent_fluid_or_falling([head, step, support], cache) is not None
            ):
                return False
            return self._place_bridge_block(support, cache, verify_support=True)
        except ApiError:
            return False

    def _active_deep_branch_pending(self) -> bool:
        active = self.nodes.get(self.active_node_id)
        return (
            active is not None and self._below_collar_relocation_height(active.anchor[1])
            and any(branch.status == "pending" for branch in active.branches)
        )

    def _resume_pending_ancestor_after_retreat(self, pos: tuple[int, int, int]) -> None:
        stop = self._explore_backtrack_stop
        active = self.nodes.get(self.active_node_id)
        if stop is None or active is None or active.kind != "switchback":
            return
        collar, target_y, landing, _ = stop
        if (
            collar is not self.nodes.get(self.collar_node_id) or target_y != self.target_y
            or active.anchor != _floor_pos(landing)
            or pos[1] <= landing[1] + DEPTH_RESET_THRESHOLD
            or any(branch.status == "pending" for branch in active.branches)
        ):
            return
        # The retreat passed the spent descent. Resume unfinished work along its approach.
        ancestor = self.nodes.get(active.parent_id)
        while ancestor is not None:
            if ancestor.anchor[1] <= pos[1] and any(branch.status == "pending" for branch in ancestor.branches):
                self.active_node_id = ancestor.node_id
                self._explore_backtrack_stop = None
                return
            ancestor = self.nodes.get(ancestor.parent_id)


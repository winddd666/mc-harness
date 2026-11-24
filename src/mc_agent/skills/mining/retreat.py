"""Retreat along recorded mining routes."""

from __future__ import annotations

import math
import time
from typing import Any

from ._base import (
    ApiError, PASSABLE_BLOCKS, UTILITY_BLOCKS, _floor_pos, _interpolate_cells,
    _is_two_block_vertical_gap, _is_two_step_stair,
)
from ._budget import _MiningDeadline, _MiningMovementInterrupted


class _RetreatMixin:
    def _return_to_collar(
        self, st0: dict[str, Any], cur_pos: tuple[int, int, int], *, min_hp_ref: list[float], deadline: float,
    ) -> dict[str, Any]:
        if self.collar_node_id is None or self.collar_node_id not in self.nodes:
            return {"ok": False, "requires_replan": True, "strategy": self.strategy, "stop_reason": "no_collar_recorded", "tree": self.snapshot()}
        dug_before = self.dug_during_return
        transient_errors = {"movement_not_confirmed", "not_grounded"}
        for attempt in range(2):
            ok_ret, err_ret = self._walk_to_collar(
                self.collar_node_id, min_hp_ref=min_hp_ref, deadline=deadline,
            )
            if err_ret == "walk_time_slice":
                raise _MiningDeadline
            st_after = self.bot.status()
            collar_anchor = self.nodes[self.collar_node_id].anchor
            stance_error = self._short_walk_stance_error(st_after, min_hp_ref[0])
            end = _floor_pos(st_after["pos"]) if stance_error is None else None
            # A transient walk failure can arrive just before the bot lands on the route.
            if ok_ret:
                err_ret = stance_error or ("movement_not_confirmed" if end != collar_anchor else None)
                ok_ret = err_ret is None
            elif err_ret in transient_errors and stance_error in {"hurt", "not_ready"}:
                err_ret = stance_error
            advanced_on_route = end is not None and self._advanced_on_recorded_walk(end)
            confirmed = (
                end is not None and not st_after.get("busy")
                and self._climb_target_reached(st_after, end[1] if advanced_on_route else cur_pos[1])
            )
            closer_to_collar = confirmed and math.dist(end, collar_anchor) < math.dist(cur_pos, collar_anchor)
            if not (
                attempt == 0 and err_ret in transient_errors and confirmed
                and end != collar_anchor and deadline - time.monotonic() >= 10.0
                and (advanced_on_route or (closer_to_collar and self._is_recorded_shaft_position(end)))
            ):
                break
        result = {
            "ok": ok_ret,
            "requires_replan": not ok_ret,
            "action": "return_collar",
            "strategy": self.strategy,
            "stop_reason": "returned_to_collar" if ok_ret else (err_ret or "return_failed"),
            "collar_reached": ok_ret,
            "pos_before": st0.get("raw_pos", st0.get("pos")),
            "pos_after": st_after.get("raw_pos", st_after.get("pos")),
            "collar_anchor": list(collar_anchor),
            "dug_during_return": self.dug_during_return - dug_before,
            "tree": self.snapshot(),
        }
        blocked = (err_ret or "").startswith("backtrack_blocked@")
        if (
            not ok_ret and confirmed
            and (blocked or err_ret in transient_errors | {"cannot_reach_collar", "cannot_reach_nearest_node"})
        ):
            if not blocked and end == collar_anchor:
                result.update(ok=True, requires_replan=False, stop_reason="returned_to_collar", collar_reached=True)
            elif advanced_on_route or (closer_to_collar and (blocked or self._is_recorded_shaft_position(end))):
                result.update(ok=True, stop_reason="return_collar_progress", rejoin_error=err_ret)
                if not blocked:
                    result["next_action"] = "return_collar"
            if blocked and end[1] < collar_anchor[1]:
                result["message"] = (
                    "已确认当前站位，记录的下一段回程受阻。若只需出井，可调用 action='climb_out' 查找安全上行路线。"
                    "若需要回原井口补给，请先按回执中的阻塞坐标核对踏点与绕路。"
                )
        return result

    def _advanced_on_recorded_walk(self, end: tuple[int, int, int]) -> bool:
        scoped = self._budget_session
        if scoped is None or not scoped.positions or scoped.positions[-1] != end or scoped.positions[0] == end:
            return False
        return any(
            end in route and set(route[:route.index(end)]).intersection(scoped.positions[start_index:-1])
            for start_index, route in scoped.recorded_walk_routes
        )

    def _recover_corridor_edge(
        self, stance: dict[str, Any], *, min_hp: float, deadline: float | None,
        route: list[tuple[int, int, int]] | None = None,
    ) -> tuple[int, int, int] | None:
        """Recenter a marginal stair landing, never treating a memory cell as proof of footing."""
        limit = min(deadline if deadline is not None else math.inf, time.monotonic() + 3.0)
        if not self.known_corridor_positions or limit - time.monotonic() < 0.6:
            return None

        def eligible(status: dict[str, Any]) -> bool:
            return (
                self._can_use_spatial_state(status)
                and self._recorded_walk_interruption(status, min_hp) in {None, "not_grounded"}
                and not any(status.get(key) for key in ("busy", "in_water", "in_lava", "submerged"))
            )

        def confirmed(status: dict[str, Any], cell: tuple[int, int, int]) -> bool:
            return (
                eligible(status) and self._short_walk_stance_error(status, min_hp) is None
                and _floor_pos(status["pos"]) == cell
                and math.hypot(status["pos"][0] - cell[0] - 0.5, status["pos"][2] - cell[2] - 0.5) <= 0.25
            )

        if not eligible(stance):
            return None
        pos = stance["pos"]
        bx, by, bz = _floor_pos(pos)
        # A centered bot just above a normal tread may really be falling.
        # Require a lateral edge or a fractional stair-height transition.
        if max(abs(pos[0] - bx - 0.5), abs(pos[2] - bz - 0.5)) < 0.27 and pos[1] - by < 0.45:
            return None
        candidates = [
            (x, y, z)
            for x in range(bx - 1, bx + 2)
            for y in range(by - 1, by + 2)
            for z in range(bz - 1, bz + 2)
            if (x, y, z) in self.known_corridor_positions
            and (route is None or (x, y, z) in route)
            and math.hypot(pos[0] - x - 0.5, pos[2] - z - 0.5) <= 0.9
            and abs(pos[1] - y) <= 0.8
        ]
        candidates.sort(key=lambda cell: math.dist(pos, (cell[0] + 0.5, cell[1], cell[2] + 0.5)))
        attempts = 0
        for cell in candidates:
            if attempts >= 2 or limit - time.monotonic() < 0.6:
                break
            try:
                if self.skills._is_block_avoided(cell) or not self._level_walk_is_clear(cell, cell):
                    continue
                fresh = self.bot.status()
            except ApiError:
                return None
            if not eligible(fresh) or math.dist(pos, fresh["pos"]) > 0.25:
                return None
            x, y, z = cell
            attempts += 1
            try:
                remaining = limit - time.monotonic()
                if remaining < 0.4:
                    return None
                # API v1.3.21 supports range=0 for exact alignment.
                self.bot.call("move_to", {
                    "x": x + 0.5, "y": y, "z": z + 0.5, "range": 0,
                    "timeout": min(1000, int(remaining * 1000)),
                    "stop_on": ["hurt", "death"],
                })
            except ApiError as error:
                if error.code not in {"path_not_found", "timeout", "not_grounded", "movement_not_confirmed"}:
                    return None
            landed = self.bot.status()
            if not eligible(landed):
                return None
            if confirmed(landed, cell):
                return cell
            # GoalNear can report success without moving the collision box.
            # Only nudge a still-stationary bot toward the live-checked cell;
            # do not chase a falling bot or cut diagonally through a corner.
            if math.dist(pos, landed["pos"]) > 0.25:
                return None
            lx, ly, lz = landed["pos"]
            dx, dz = x + 0.5 - lx, z + 0.5 - lz
            distance = math.hypot(dx, dz)
            if (
                0.05 < distance <= 0.9 and abs(ly - y) <= 0.8
                and abs(math.floor(lx) - x) + abs(math.floor(lz) - z) <= 1
                and limit - time.monotonic() >= 0.5
            ):
                try:
                    self.bot.call("control", {
                        "forward": True, "yaw": math.atan2(-dx, -dz),
                        "jump": bool(landed.get("on_ground") and y > ly + 0.25),
                        "ms": 100 if distance <= 0.45 else 160, "stop_on": ["hurt", "death"],
                    })
                except ApiError as error:
                    if error.code not in {"path_not_found", "timeout", "not_grounded", "movement_not_confirmed"}:
                        return None
                landed = self.bot.status()
                if not eligible(landed):
                    return None
                if landed.get("on_ground") is False:
                    landed = self._wait_for_excavated_step_landing(landed, cell, min_hp=min_hp, deadline=limit)
                if confirmed(landed, cell):
                    return cell
                if not eligible(landed) or math.dist(pos, landed["pos"]) > 0.25:
                    return None
        return None

    def _walk_waypoints(
        self,
        waypoints: list[tuple[int, int, int]],
        *,
        reverse: bool = False,
        min_hp_ref: list[float],
        deadline: float | None = None,
        resume_edge_kind: str | None = None,
        record_climb: bool = False,
    ) -> tuple[bool, str | None]:
        if deadline is None:
            deadline = getattr(self, "_deadline", None)
        ordered = list(reversed(waypoints)) if reverse else list(waypoints)
        if resume_edge_kind is not None and ordered:
            if deadline is not None and time.monotonic() >= deadline:
                return False, "walk_time_slice"
            stance = self.bot.status()
            if stance.get("on_ground", True):
                current = _floor_pos(stance["pos"])
                resumed = self._route_at_position(ordered, current, resume_edge_kind)
                if resumed is not None:
                    route, offset = resumed
                    ordered = route[offset:]
        scoped = self._budget_session
        if len(ordered) > 1 and scoped is not None and (record_climb or scoped.batch_recorded_walks):
            scoped.recorded_walk_routes.append((max(0, len(scoped.positions) - 1), ordered))
        batch_until = passed_waypoint = -1
        for index, wp in enumerate(ordered):
            if index <= passed_waypoint:
                continue
            if deadline is not None and time.monotonic() >= deadline:
                # Live n0211: a 60-waypoint walk held one tool call for 3+ minutes with the bot
                # unattended. Abort on the slice boundary and report it instead.
                return False, "walk_time_slice"
            st = self.bot.status()
            if issue := self._recorded_walk_interruption(st, min_hp_ref[0]):
                recovered = self._recover_corridor_edge(st, min_hp=min_hp_ref[0], deadline=deadline)
                if recovered is None:
                    return False, issue
                st = self.bot.status()
                if issue := self._short_walk_stance_error(st, min_hp_ref[0]):
                    return False, issue
            cur = _floor_pos(st["pos"])
            if cur == wp:
                continue
            recorded_segment = index > 0 and cur == ordered[index - 1]
            if scoped is not None and scoped.batch_recorded_walks and recorded_segment and index > batch_until:
                if batch := self._plan_recorded_walk_batch(ordered, index, cur):
                    batch_until, cells = batch
                    limit = min(scoped.deadline, deadline) if deadline is not None else scoped.deadline
                    landed, error = self._walk_recorded_batch(cells, deadline=limit, min_hp=min_hp_ref[0])
                    if error is not None:
                        return False, error
                    if landed is not None:
                        reached = cells[:cells.index(landed) + 1]
                        passed_waypoint = max(
                            (i for i in range(index, batch_until + 1) if ordered[i] in reached),
                            default=index - 1,
                        )
                        if passed_waypoint >= index:
                            continue
                        cur = landed
                        recorded_segment = cur == ordered[index - 1]
            mixed_stair = self._recorded_mixed_stair(cur, wp) if recorded_segment else None
            hops = mixed_stair or _interpolate_cells(cur, wp)
            if len(hops) > 1:
                # Recorded stairs can omit an intermediate stair or pillar step.
                recorded_stair = recorded_segment and _is_two_step_stair(cur, wp)
                recorded_vertical_gap = recorded_segment and _is_two_block_vertical_gap(cur, wp)
                stepped_all = True
                for previous, hop in zip(hops, hops[1:]):
                    if deadline is not None and time.monotonic() >= deadline:
                        return False, "walk_time_slice"
                    if (hop == wp or recorded_vertical_gap) and previous == (hop[0], hop[1] - 1, hop[2]):
                        if self._pillar_to_recorded_step(hop, deadline=deadline, min_hp=min_hp_ref[0]):
                            continue
                    if not self._step_to(hop, from_cell=previous, repair_support=(hop == wp or recorded_stair)):
                        recovered = self._recover_corridor_edge(
                            self.bot.status(), min_hp=min_hp_ref[0], deadline=deadline, route=[previous, hop],
                        )
                        if recovered == hop or (recovered == previous and self._step_to(
                            hop, from_cell=previous, repair_support=(hop == wp or recorded_stair),
                        )):
                            continue
                        if issue := self._recorded_walk_interruption(self.bot.status(), min_hp_ref[0]):
                            return False, issue
                        if (recorded_segment and (hop == wp or recorded_stair)
                                and self._repair_recorded_descent_floor(previous, hop)
                                and self._move_exact(hop, verify_runout=True)):
                            continue
                        if recorded_stair and hop != wp and hop[1] < previous[1] and self._drop_to_recorded_step(
                            hop, min_hp=min_hp_ref[0],
                        ):
                            continue
                        stepped_all = False
                        break
                if stepped_all:
                    continue
                if issue := self._recorded_walk_interruption(self.bot.status(), min_hp_ref[0]):
                    return False, issue
            if deadline is not None and time.monotonic() >= deadline:
                return False, "walk_time_slice"
            verify_runout = wp[1] <= cur[1]
            if self._move_exact(wp, verify_runout=verify_runout):
                continue
            recovered = self._recover_corridor_edge(
                self.bot.status(), min_hp=min_hp_ref[0], deadline=deadline,
            )
            if recovered == wp or (recovered is not None and self._move_exact(wp, verify_runout=verify_runout)):
                continue
            if issue := self._recorded_walk_interruption(self.bot.status(), min_hp_ref[0]):
                return False, issue
            dx_w = wp[0] - cur[0]
            dy_w = wp[1] - cur[1]
            dz_w = wp[2] - cur[2]
            next_wp = ordered[index + 1] if index + 1 < len(ordered) else None
            if dy_w == 0 or (recorded_segment and next_wp is not None):
                detour_deadline = min(deadline if deadline is not None else math.inf, time.monotonic() + 8.0)
                detoured, detour_error = self._walk_waypoint_detour(
                    wp, next_wp, level=dy_w == 0, min_hp=min_hp_ref[0], deadline=detour_deadline,
                )
                if detoured:
                    continue
                if detour_error:
                    return False, detour_error
            if self._recover_recraft_workbench(wp, min_hp=min_hp_ref[0]):
                self.dug_during_return += 1
                if self._move_exact(wp, verify_runout=verify_runout):
                    continue
                if issue := self._recorded_walk_interruption(self.bot.status(), min_hp_ref[0]):
                    return False, issue
            if max(abs(dx_w), abs(dz_w)) == 2 and abs(dy_w) in (0, 2):
                mid_wp = (cur[0] + dx_w // 2, cur[1] + (dy_w // 2), cur[2] + dz_w // 2)
                if self._move_exact(mid_wp, verify_runout=verify_runout) and self._move_exact(wp, verify_runout=verify_runout):
                    continue
                if issue := self._recorded_walk_interruption(self.bot.status(), min_hp_ref[0]):
                    return False, issue
            # A failed approach can still land directly below the recorded step.
            if dy_w > 0 and self._pillar_to_recorded_step(wp, deadline=deadline, min_hp=min_hp_ref[0]):
                continue
            cleared = self._clear_incidental_obstruction_only(wp)
            self.dug_during_return += cleared
            if cleared > 0:
                if self._move_exact(wp, verify_runout=verify_runout):
                    continue
                if issue := self._recorded_walk_interruption(self.bot.status(), min_hp_ref[0]):
                    return False, issue
            # A recorded corridor cell that got filled in (collapse / inflow debris) used to end
            # the walk here ("backtrack_blocked") and force a full staircase re-dig (live s12/s15).
            repaired = self._clear_route_obstruction(wp)
            if repaired > 0:
                self.dug_during_return += repaired
                if self._move_exact(wp, verify_runout=verify_runout):
                    continue
            return False, self._describe_backtrack_obstruction(cur, wp)
        return True, None

    def _plan_recorded_walk_batch(
        self, waypoints: list[tuple[int, int, int]], index: int, start: tuple[int, int, int],
    ) -> tuple[int, list[tuple[int, int, int]]] | None:
        if start not in self.known_corridor_positions:
            return None
        cells = [start]
        stride = None
        last = index - 1
        for i in range(index, min(len(waypoints), index + 8)):
            waypoint = waypoints[i]
            dx, dy, dz = (b - a for a, b in zip(cells[-1], waypoint))
            span = abs(dx) + abs(dz)
            if not span or dx * dz or abs(dy) not in {0, span} or len(cells) - 1 + span > 8:
                break
            step = (dx // span, dy // span, dz // span)
            if stride is not None and step != stride:
                break
            section = _interpolate_cells(cells[-1], waypoint)[1:]
            if any(cell not in self.known_corridor_positions for cell in section):
                break
            cells.extend(section)
            stride = step
            last = i
        return (last, cells) if len(cells) >= 5 else None

    def _walk_recorded_batch(
        self, cells: list[tuple[int, int, int]], *, deadline: float, min_hp: float,
    ) -> tuple[tuple[int, int, int] | None, str | None]:
        scoped = self._budget_session
        now = time.monotonic()
        if scoped is None or deadline - now < 3.0:
            return None, None
        cache: dict[tuple[int, int, int], str] = {}
        previous_deadline, previous_timeout = scoped.deadline, scoped.timeout_path
        scoped.deadline = min(previous_deadline, deadline, now + 2.0)
        try:
            if not all(
                not self.skills._is_block_avoided(cell) and self._level_walk_is_clear(cell, cell, cache=cache)
                for cell in cells
            ):
                return None, None
            lower_steps = [min(a, b, key=lambda cell: cell[1]) for a, b in zip(cells, cells[1:]) if a[1] != b[1]]
            if any(self._get_block_name((x, y + 2, z), cache) not in PASSABLE_BLOCKS for x, y, z in lower_steps):
                return None, None
        except (ApiError, _MiningDeadline):
            return None, None
        finally:
            scoped.deadline, scoped.timeout_path = previous_deadline, previous_timeout
        if deadline - time.monotonic() < 2.0:
            return None, None
        stance = self.bot.status()
        error = self._short_walk_stance_error(stance, min_hp)
        if error or _floor_pos(stance["pos"]) != cells[0] or stance.get("busy"):
            recovered = self._recover_corridor_edge(stance, min_hp=min_hp, deadline=deadline, route=cells)
            return (recovered, None) if recovered is not None else (None, error or "movement_not_confirmed")
        remaining = deadline - time.monotonic()
        if remaining < 2.0:
            return None, None
        x, y, z = cells[-1]
        scoped.recorded_walk_routes.append((max(0, len(scoped.positions) - 1), cells))
        try:
            self.bot.call("move_to", {
                "x": x + 0.5, "y": y, "z": z + 0.5, "range": 0.35,
                "timeout": min(4800, int((remaining - 0.3) * 1000)), "stop_on": ["hurt", "death"],
            })
        except ApiError as error:
            if error.code not in {"path_not_found", "timeout"}:
                raise
        final = self.bot.status()
        if final.get("on_ground") is False and final.get("pos") and not final.get("busy"):
            x, _, z = _floor_pos(final["pos"])
            landing = next((cell for cell in cells if cell[0] == x and cell[2] == z), None)
            if landing is not None:
                final = self._wait_for_excavated_step_landing(final, landing, min_hp=min_hp, deadline=deadline)
        error = self._short_walk_stance_error(final, min_hp)
        landed = _floor_pos(final["pos"]) if final.get("pos") else None
        if error or landed not in cells or final.get("busy") or landed == cells[0]:
            recovered = self._recover_corridor_edge(final, min_hp=min_hp, deadline=deadline, route=cells)
            if recovered is not None:
                return recovered, None
            if error or landed not in cells or final.get("busy"):
                return None, error or "movement_not_confirmed"
        return landed, None

    def _walk_waypoint_detour(
        self, blocked: tuple[int, int, int], rejoin: tuple[int, int, int] | None,
        *, level: bool, min_hp: float, deadline: float,
    ) -> tuple[bool, str | None]:
        if level:
            detoured, error = self._walk_level_detour(blocked, min_hp=min_hp, deadline=deadline)
            if detoured or error is not None or rejoin is None:
                return detoured, error
            return self._walk_level_detour(rejoin, min_hp=min_hp, deadline=deadline, bypass=blocked)
        if rejoin is None or deadline - time.monotonic() < 3.0:
            return False, None

        try:
            stance = self.bot.status()
            if not self._can_use_spatial_state(stance):
                return False, "shaft_dimension_changed"
            if error := self._short_walk_stance_error(stance, min_hp):
                return False, error
            start = _floor_pos(stance["pos"])
            route = self._plan_utility_stair_detour(start, blocked, rejoin)
            if not route:
                return False, None
            stance = self.bot.status()
            if not self._can_use_spatial_state(stance):
                return False, "shaft_dimension_changed"
            if error := self._short_walk_stance_error(stance, min_hp):
                return False, error
            if _floor_pos(stance["pos"]) != start:
                return False, "movement_not_confirmed"
        except ApiError:
            return False, None
        return self._follow_short_walk(route, deadline=deadline, min_hp=min_hp)

    def _plan_utility_stair_detour(
        self, start: tuple[int, int, int], blocked: tuple[int, int, int], rejoin: tuple[int, int, int],
    ) -> list[tuple[int, int, int]]:
        """Check a dry parallel lane around an occupied recorded stair step."""
        dx, dy, dz = (b - a for a, b in zip(start, blocked))
        x, y, z = blocked
        if (
            abs(dx) + abs(dz) != 1 or abs(dy) != 1
            or (rejoin[0], rejoin[2]) != (x + dx, z + dz) or rejoin[1] - y not in {0, dy}
        ):
            return []
        cache: dict[tuple[int, int, int], str] = {}
        if not any(self._get_block_name((x, y + offset, z), cache) in UTILITY_BLOCKS for offset in (0, 1)):
            return []
        for side in (1, -1):
            side_lane = [(x + side * dz, y, z + side * dx) for x, y, z in (start, blocked, rejoin)]
            route = [start, *side_lane, rejoin]
            if not all(
                not self.skills._is_block_avoided(cell) and self._level_walk_is_clear(cell, cell, cache=cache)
                for cell in route
            ):
                continue
            lower_steps = [min(a, b, key=lambda cell: cell[1]) for a, b in zip(route, route[1:]) if a[1] != b[1]]
            if all(self._get_block_name((x, y + 2, z), cache) in PASSABLE_BLOCKS for x, y, z in lower_steps):
                return route[1:]
        return []

    def retreat_into_shaft(
        self,
        *,
        min_hp_ref: list[float] | None = None,
        max_hops: int = 3,
        seal_behind: bool = True,
        threat_pos: tuple[float, float, float] | None = None,
    ) -> dict[str, Any]:
        """Back up the recorded tunnel and optionally seal the choke point.

        An interrupted retreat requires a fresh plan. The active node advances
        only after an entire recorded edge has been walked.
        """
        if not self.nodes or self.collar_node_id is None:
            return {"ok": False, "mode": "retreat_shaft", "reason": "no_shaft"}
        st = self.bot.status()
        if not self._can_use_spatial_state(st):
            return {"ok": False, "mode": "retreat_shaft", "reason": "shaft_dimension_changed"}
        if self._budget_session is not None:
            self._budget_session.require_dimension = self._ledger_dimension is not None
        pos = _floor_pos(st.get("pos") or [0, 64, 0])
        if not self.is_inside_shaft(pos):
            return {"ok": False, "mode": "retreat_shaft", "reason": "not_in_shaft", "pos": list(pos)}

        hp_ref = min_hp_ref if min_hp_ref is not None else [float(st.get("health") or 20.0)]
        hops = 0
        sealed = 0
        sealed_first = 0
        try:
            # Break line of sight before retreating from an adjacent mob.
            if threat_pos is not None:
                sealed_first = self._seal_toward_threat(pos, threat_pos)
                sealed += sealed_first
            cur = self.nodes.get(self.active_node_id)
            while hops < max(1, int(max_hops)) and cur is not None and cur.node_id != self.collar_node_id:
                parent = self.nodes.get(cur.parent_id)
                if parent is None:
                    break
                ok_walk, err = self._walk_waypoints(
                    cur.edge_from_parent.waypoints, reverse=True, min_hp_ref=hp_ref,
                )
                if not ok_walk:
                    if err in {"hurt", "not_ready", "not_grounded"}:
                        raise _MiningMovementInterrupted(err, None)
                    if hops == 0:
                        return {
                            "ok": False, "mode": "retreat_shaft",
                            "reason": err or "retreat_blocked", "pos": list(pos),
                        }
                    break
                self.active_node_id = parent.node_id
                hops += 1
                if seal_behind:
                    choke = [(cur.anchor[0], cur.anchor[1] + dy, cur.anchor[2]) for dy in (0, 1, 2)]
                    sealed += len(self._seal_breach(choke, {}, allow_corridor=True))
                cur = parent
        except _MiningMovementInterrupted as exc:
            receipt = {
                "ok": False,
                "mode": "retreat_shaft",
                "structure": "carved_shaft",
                "reason": exc.stop_reason,
                "stop_reason": exc.stop_reason,
                "interrupted_by": exc.stop_reason,
                "requires_replan": True,
                "hops": hops,
                "sealed_first": sealed_first,
                "sealed": sealed,
                "pos_before": st.get("raw_pos", st.get("pos")),
                "pos_after": exc.position,
                "active_node_id": self.active_node_id,
            }
            if exc.position is None:
                scoped = self._budget_session
                last_status = scoped.last_status if scoped is not None else st
                last_pos = last_status.get("raw_pos", last_status.get("pos"))
                if last_pos is not None:
                    receipt["last_confirmed_pos"] = last_pos
            return receipt

        st_end = self.bot.status()
        return {
            "ok": hops > 0,
            "mode": "retreat_shaft",
            "structure": "carved_shaft",
            "hops": hops,
            "sealed_first": sealed_first,
            "sealed": sealed,
            "pos_before": [round(float(v), 1) for v in pos],
            "pos_after": st_end.get("pos"),
            "requires_replan": hops > 0,
            "note": (
                "沿自建巷道后退并封堵来路：始终留在鱼骨巷道内，不进入未知洞穴。"
                if hops > 0
                else "已在井口节点，无需继续后退。"
            ),
        }

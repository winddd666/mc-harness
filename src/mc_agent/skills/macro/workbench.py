"""Safe placement of utility blocks beside an underground standing cell."""

from __future__ import annotations

import math
from collections import deque
from copy import copy
from dataclasses import dataclass
from typing import Any

import httpx

from ..combat_env import CombatEnv, HAZARD_BLOCK_TYPES, _hitbox_columns, _is_solid_ground
from ._base import (
    ApiError,
    PASSABLE_WALK_BLOCKS,
    PICKAXE_TIERS,
    STAIR_FILLER_BLOCKS,
    _cached_block_name,
    _clean_block,
    _inventory_counts,
    _SkillBudgetSession,
    _SkillDeadline,
    normalize_dimension,
)


_AIR = {"air", "cave_air", "void_air"}
_CARDINAL = ((1, 0), (0, 1), (-1, 0), (0, -1))
_DRY_WALK = PASSABLE_WALK_BLOCKS - {"water", "flowing_water", "lava", "flowing_lava"}
_SAFE_WORKBENCH_WALK = _DRY_WALK.difference(HAZARD_BLOCK_TYPES)
_MAX_WORKBENCH_ROUTE_STEPS = 8
_POCKET_TERRAIN = {
    *STAIR_FILLER_BLOCKS, "grass_block", "coarse_dirt", "podzol", "sandstone", "red_sandstone", "calcite",
}


@dataclass
class _WorkbenchPlacement:
    pos: tuple[int, int, int]
    before: int
    reported_pos: list[int] | None = None
    observed_block: str | None = None
    after: int | None = None
    placement_error: str | None = None

    def retry_required(self) -> dict[str, Any]:
        return {
            "ok": False, "error": "workbench_placement_unconfirmed", "requires_replan": True,
            "pos": list(self.pos), "reported_pos": self.reported_pos, "observed_block": self.observed_block,
            "table_count_before": self.before, "table_count_after": self.after,
            "placement_error": self.placement_error,
            "message": "无法确认临时工作台放置或回收。请先核对台位和背包，或换到干燥、有支撑的站位再试。",
        }


class _WorkbenchMixin:
    def _mining_in_dimension(self, status: dict[str, Any]) -> Any | None:
        engine = self._mining_dfs
        return engine if engine is not None and engine.matches_dimension(status) else None

    @staticmethod
    def _recorded_workbench_clearance(engine: Any, cell: tuple[int, int, int]) -> bool:
        x, y, z = cell
        return (
            cell in engine.known_corridor_positions or cell in engine.ledger.known_corridor_positions
            or engine._is_recorded_shaft_position(cell)
            or engine._is_recorded_shaft_position((x, y - 1, z))
        )

    def _requires_safe_workbench_site(self, status: dict[str, Any]) -> bool:
        pos = status.get("pos")
        if not pos:
            return False
        if pos[1] < 55:
            return True
        engine = self._mining_in_dimension(status)
        return engine is not None and self._recorded_workbench_clearance(engine, tuple(map(math.floor, pos[:3])))

    def _confirmed_mining_in_dimension(self, before: dict[str, Any]) -> Any | None:
        engine = self._mining_in_dimension(before)
        if engine is None:
            return None
        try:
            after = self.bot.call("status", method="GET", timeout_s=1.0)
        except (ApiError, httpx.HTTPError, _SkillDeadline):
            return None
        return engine if self._mining_in_dimension(after) is engine else None

    def _record_utility_in_ledger(self, block_name: str, pos: Any, status: dict[str, Any]) -> None:
        if isinstance(pos, (list, tuple)) and len(pos) >= 3 and (engine := self._confirmed_mining_in_dimension(status)):
            engine.ledger.record_utility(block_name, [int(v) for v in pos[:3]])

    def _navigate_to_distant_table(
        self, table_pos: list[int], *, cur_hp: float = 20.0,
        expected_dimension: str | None = None, verify_and_record: bool = False,
    ) -> bool:
        tx, ty, tz = table_pos
        center = (tx + 0.5, ty + 0.5, tz + 0.5)
        try:
            status = self.bot.status()
        except ApiError:
            status = {}
        dimension = expected_dimension or status.get("dimension")

        def in_dimension(observation: dict[str, Any]) -> bool:
            raw = observation.get("dimension")
            return not dimension or bool(raw and normalize_dimension(raw) == normalize_dimension(dimension))

        def near(observation: dict[str, Any], radius: float) -> bool:
            pos = observation.get("pos")
            return bool(pos and math.dist(pos[:3], center) <= radius)

        if not in_dimension(status):
            return False
        engine = self._mining_in_dimension(status)
        if engine is not None:
            if verify_and_record and _cached_block_name(self.bot, tx, ty, tz) == "crafting_table":
                if self._confirmed_mining_in_dimension(status) is not engine:
                    return False
                engine.ledger.record_utility("crafting_table", table_pos)
            nearest = min(engine.nodes.values(), key=lambda node: math.dist(node.anchor, table_pos), default=None)
            if nearest is not None and math.dist(nearest.anchor, table_pos) <= 16.0 and not near(status, 3.8):
                try:
                    _, reason = engine._navigate_to_node(nearest.node_id, min_hp_ref=[cur_hp])
                    if reason == "shaft_dimension_changed":
                        return False
                    status = self.bot.status()
                except ApiError:
                    status = {}
                if not in_dimension(status):
                    return False
        if near(status, 3.8):
            return True
        try:
            self.bot.call("move_to", {"x": center[0], "y": ty, "z": center[2], "range": 2.2})
        except ApiError:
            try:
                self.bot.call("move_to", {"x": center[0], "z": center[2], "range": 2.2})
            except ApiError:
                pass
        try:
            after = self.bot.status()
        except ApiError:
            return False
        return in_dimension(after) and near(after, 4.8)

    def _corridor_side_recess(self, origin: list[float]) -> tuple[list[int] | None, bool]:
        recesses, narrow = self._corridor_side_recesses(origin, first_only=True)
        return (recesses[0] if recesses else None), narrow

    def _corridor_side_recesses(self, origin: list[float], *, first_only: bool = False) -> tuple[list[list[int]], bool]:
        """Find enclosed recesses beside a through corridor or identify a closed narrow lane."""
        x, y, z = (math.floor(v) for v in origin[:3])
        if not 0 <= origin[1] - y < 0.1:
            return [], False
        air = {"air", "cave_air", "void_air"}
        cache: dict[tuple[int, int, int], str] = {}

        def block(dx: int, dy: int, dz: int) -> str:
            return _cached_block_name(self.bot, x + dx, y + dy, z + dz, cache)

        def is_solid(name: str) -> bool:
            return bool(name) and name != "unknown" and name not in HAZARD_BLOCK_TYPES and _is_solid_ground(name)

        recesses = []
        narrow = False
        for dx, dz in ((1, 0), (0, 1)):
            if not all(block(k * dx, dy, k * dz) in air for k in (-1, 1) for dy in (0, 1)):
                continue
            if not all(is_solid(block(k * dx, -1, k * dz)) for k in (-1, 1)):
                continue
            closed_flanks = 0
            for k in (1, -1):
                sx, sz = k * dz, k * dx
                flank = [block(sx, dy, sz) for dy in (0, 1)]
                # Either level of solid wall prevents a same-level walkable exit.
                wall = any(is_solid(name) for name in flank)
                if flank[0] not in air or not (flank[1] in air or is_solid(flank[1])):
                    closed_flanks += int(wall)
                    continue
                if not is_solid(block(sx, -1, sz)) or not is_solid(block(2 * sx, 0, 2 * sz)):
                    closed_flanks += int(wall)
                    continue
                if not all(is_solid(block(sx + bend * dx, 0, sz + bend * dz)) for bend in (-1, 1)):
                    closed_flanks += int(wall)
                    continue
                closed_flanks += 1
                if self.geofence and self.geofence.check_point(x + sx, z + sz, action="mc_place"):
                    continue
                recesses.append([x + sx, y, z + sz])
                if first_only:
                    return recesses, True
            if first_only and closed_flanks == 2:
                return [], True
            narrow |= closed_flanks == 2
        return recesses, narrow or bool(recesses)


    def _underground_utility_site(self, status: dict[str, Any]) -> tuple[list[int] | None, bool]:
        recesses, narrow = self._underground_utility_sites(status, first_only=True)
        return (recesses[0] if recesses else None), narrow

    def _underground_utility_sites(self, status: dict[str, Any], *, first_only: bool = False) -> tuple[list[list[int]], bool]:
        pos = status.get("pos")
        if (
            not self._requires_safe_workbench_site(status) or status.get("on_ground") is not True
            or status.get("in_water") or status.get("in_lava")
        ):
            return [], False
        return self._corridor_side_recesses(pos, first_only=first_only)


    def _no_safe_utility_position(self, *, narrow: bool | None = None, **context: Any) -> dict[str, Any]:
        is_narrow = getattr(self, "_last_utility_narrow", True) if narrow is None else bool(narrow)
        if is_narrow:
            msg = (
                "当前 1×2 矿道两侧无空侧格且无法安全开龛（严禁再调 mc_skill_tunnel 往前直挖）。"
                "请先退回宽敞处或人工用 mc_dig 挖掉身旁安全实心墙 1 格开出侧龛，再重调 mc_skill_smelt / mc_skill_craft_gear。"
            )
        else:
            msg = (
                "当前位置四周无平整实心支撑面（非 1×2 矿道，严禁对着空气调 mc_dig）。"
                "请向平地移动 2~3 格站稳后再调 mc_skill_smelt / mc_skill_craft_gear。"
            )
        return {
            "ok": False, "error": "no_safe_utility_position", "requires_replan": True,
            "narrow_corridor": is_narrow,
            "message": msg,
            **context,
        }

    @staticmethod
    def _workbench_stance(status: dict[str, Any]) -> tuple[Any, ...] | None:
        pos = status.get("pos")
        if (not pos or status.get("on_ground") is not True or status.get("alive") is False
                or status.get("in_water") or status.get("in_lava")):
            return None
        return (
            normalize_dimension(status.get("dimension")), str(status.get("last_death")),
            *map(math.floor, pos[:3]),
        )

    def _workbench_placements(self, *, create: bool = False) -> dict[tuple[Any, ...], _WorkbenchPlacement]:
        # The action-budget wrapper and skill are copied for each smelt call.
        owner = self.bot
        while isinstance(owner, _SkillBudgetSession):
            owner = owner.bot
        pending = getattr(owner, "_local_workbench_placements", None)
        if pending is None:
            pending = {}
            if create:
                owner._local_workbench_placements = pending
        return pending

    def _unsettled_workbench(self, stance: tuple[Any, ...] | None, carried: int) -> dict[str, Any] | None:
        placements = self._workbench_placements()
        previous = placements.get(stance)
        if previous is None:
            return None
        if previous.after is not None and previous.after < previous.before <= carried:
            del placements[stance]
            return None
        if previous.reported_pos in (None, list(previous.pos)) and previous.observed_block != "crafting_table" and previous.placement_error != "cleanup_unconfirmed":
            observed = _cached_block_name(self.bot, *previous.pos)
            if observed == "crafting_table" and previous.before - carried == 1:
                del placements[stance]
                return {"ok": True, "reused": True, "pos": list(previous.pos)}
            if observed in _AIR and carried == previous.before and previous.placement_error != "placement_timeout":
                del placements[stance]
                return None
        return previous.retry_required()

    def _furnace_blocks_passage(
        self, cell: tuple[int, int, int], cache: dict[tuple[int, int, int], str],
    ) -> bool:
        # Match the candidate's layout. The bot can be standing at a bend or a dead end.
        x, y, z = cell
        def walkable(dx: int, dz: int, *, confirmed: bool) -> bool:
            allowed = _DRY_WALK if confirmed else _DRY_WALK | {"unknown"}
            if any(_cached_block_name(self.bot, x + dx, y + h, z + dz, cache) not in allowed for h in (0, 1)):
                return False
            floor = _cached_block_name(self.bot, x + dx, y - 1, z + dz, cache)
            if floor == "unknown":
                return not confirmed
            return floor not in HAZARD_BLOCK_TYPES and _is_solid_ground(floor)

        if not walkable(0, 0, confirmed=False):
            return False
        exits = {offset for offset in _CARDINAL if walkable(*offset, confirmed=False)}
        if len(exits) < 2:
            return False
        detours = {offset: set() for offset in exits}
        for left, right in zip(_CARDINAL, (*_CARDINAL[1:], _CARDINAL[0])):
            if left not in exits or right not in exits:
                continue
            corner = left[0] + right[0], left[1] + right[1]
            if all(walkable(*offset, confirmed=True) for offset in (left, corner, right)):
                detours[left].add(right)
                detours[right].add(left)
        pending = [next(iter(exits))]
        seen = set(pending)
        while pending:
            for offset in detours[pending.pop()] - seen:
                seen.add(offset)
                pending.append(offset)
        return seen != exits

    def _corridor_side_wall_carve_candidates(
        self, origin: list[float], cache: dict[tuple[int, int, int], str],
    ) -> list[list[int]]:
        """Find dry solid-rock flank blocks beside an underground cell (corridor, staircase, corner, or dead-end)."""
        x, y, z = (math.floor(v) for v in origin[:3])
        if y >= 55 or not 0 <= origin[1] - y < 0.1:
            return []
        fluid_or_hazard = {"water", "flowing_water", "lava", "flowing_lava", *HAZARD_BLOCK_TYPES}
        # Prefer flanks perpendicular to a level 1x2 corridor when present; otherwise try all 4 cardinal walls.
        ordered_offsets: list[tuple[int, int]] = []
        for dx, dz in ((1, 0), (0, 1)):
            if all(_cached_block_name(self.bot, x + k * dx, y + dy, z + k * dz, cache) in _AIR for k in (-1, 1) for dy in (0, 1)):
                ordered_offsets.extend(((dz, dx), (-dz, -dx)))
        for off in _CARDINAL:
            if off not in ordered_offsets:
                ordered_offsets.append(off)
        candidates: list[list[int]] = []
        for ox, oz in ordered_offsets:
            tx, ty, tz = x + ox, y, z + oz
            block = _cached_block_name(self.bot, tx, ty, tz, cache)
            if block not in _POCKET_TERRAIN:
                continue
            floor = _cached_block_name(self.bot, tx, ty - 1, tz, cache)
            if floor == "unknown" or floor in HAZARD_BLOCK_TYPES or not _is_solid_ground(floor):
                continue
            if any(
                _cached_block_name(self.bot, tx + nx, ty + ny, tz + nz, cache) in fluid_or_hazard
                for nx, ny, nz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
            ):
                continue
            candidates.append([tx, ty, tz])
        return candidates

    def _local_workbench_site(
        self,
        status: dict[str, Any],
        *,
        furnace: bool = False,
        exclude: set[tuple[int, int, int]] | None = None,
        allow_auto_carve_override: bool = False,
    ) -> tuple[list[int], str] | None:
        stance = self._workbench_stance(status)
        if stance is None:
            return None
        dim, _, x, y, z = stance
        mining_workbench = not furnace and dim == "overworld" and getattr(self.bot, "_mining_deadline", None) is not None
        origin = status["pos"]
        engine = self._mining_in_dimension(status)
        occupied = _hitbox_columns(origin[0], origin[2])
        jobs = self.world_memory.get_conversion_jobs(dim=dim) if self.world_memory is not None else []
        protected = {tuple(job["pos"]) for job in jobs if job["remaining"] > 0} | self.protected_positions
        if exclude:
            protected = protected | set(exclude)
        preferred = frozenset(
            site for stand, site in engine.ledger.utility_niches if stand == (x, y, z)
        ) if engine is not None else frozenset()
        has_recorded_niches = bool(engine is not None and engine.ledger.utility_niches)
        recesses, narrow = self._underground_utility_sites(status)
        self._last_utility_narrow = bool(narrow or y < 55)
        cache: dict[tuple[int, int, int], str] = {}
        auto_carve_flanks: list[list[int]] = []
        if dim == "overworld" and y < 55 and not mining_workbench and (allow_auto_carve_override or not has_recorded_niches):
            auto_carve_flanks = self._corridor_side_wall_carve_candidates(origin, cache)
        base_targets = (recesses or auto_carve_flanks) if narrow else ([x + dx, y, z + dz] for dx, dz in _CARDINAL)
        targets = sorted(base_targets, key=lambda target: tuple(target) not in preferred)
        for flank in auto_carve_flanks:
            if flank not in targets:
                targets.append(flank)
        if furnace:
            # An already open shelf under a rock ceiling can hold a furnace
            # without closing a walking cell, even in a one-wide passage.
            targets.extend([x + dx * r, y + 1, z + dz * r] for r in (1, 2) for dx, dz in _CARDINAL)
        terrain = CombatEnv(self.bot)
        carve = None
        for target in targets:
            tx, ty, tz = target
            if (tx, tz) in occupied or tuple(target) in protected:
                continue
            if engine is not None and self._recorded_workbench_clearance(engine, (tx, ty, tz)):
                continue
            if self.geofence and self.geofence.check_point(tx + 0.5, tz + 0.5, action="mc_place"):
                continue
            floor = _cached_block_name(self.bot, tx, ty - 1, tz, cache)
            if floor == "unknown" or floor in HAZARD_BLOCK_TYPES or not _is_solid_ground(floor):
                continue
            block = _cached_block_name(self.bot, *target, cache)
            if (y >= 55 or mining_workbench) and block not in _AIR:
                continue
            if ty > y and (
                block not in _AIR or _cached_block_name(self.bot, tx, ty + 1, tz, cache) not in _POCKET_TERRAIN | {"bedrock"}
            ):
                continue
            if block not in _AIR and (
                (narrow and target not in auto_carve_flanks)
                or block not in _POCKET_TERRAIN
                or floor not in _POCKET_TERRAIN
            ):
                continue
            if (furnace or mining_workbench) and self._furnace_blocks_passage((tx, ty, tz), cache):
                continue
            center = (tx + 0.5, ty, tz + 0.5)
            if not terrain.has_los(origin, center, dst_height=0.85)["clear"]:
                if target not in recesses and target not in auto_carve_flanks:
                    continue
                if not terrain.has_los(origin, center, dst_height=0.15)["clear"]:
                    continue
            if block in _AIR:
                return target, block
            if carve is None:
                carve = target, block
        return carve

    def _dry_workbench_step(
        self, cell: tuple[int, int, int], cache: dict[tuple[int, int, int], str],
    ) -> bool:
        x, y, z = cell
        if self.geofence and self.geofence.check_point(x + 0.5, z + 0.5, action="mc_move_to"):
            return False
        floor = _cached_block_name(self.bot, x, y - 1, z, cache)
        return (
            floor != "unknown" and floor not in HAZARD_BLOCK_TYPES and _is_solid_ground(floor)
            and all(_cached_block_name(self.bot, x, y + h, z, cache) in _SAFE_WORKBENCH_WALK for h in (0, 1))
        )

    def _recorded_workbench_route(
        self, status: dict[str, Any], origin: tuple[int, int, int], engine: Any, receipt: dict[str, Any], *, furnace: bool,
    ) -> tuple[tuple[int, int, int], ...]:
        # Recesses prepared by DFS are on a confirmed level lane.
        stands = {stand for stand, _ in engine.ledger.utility_niches}
        collar = engine.nodes.get(engine.collar_node_id)
        if collar is not None:
            stands.add(collar.anchor)
        nearby = {stand for stand in stands if stand[1] == origin[1] and math.dist(origin, stand) <= _MAX_WORKBENCH_ROUTE_STEPS}
        receipt["recorded_stands"] = [list(stand) for stand in sorted(nearby)]
        if not nearby - {origin}:
            receipt["reason"] = "recorded_stand_has_no_site" if origin in nearby else "no_recorded_stand_in_range"
            return ()
        cells = engine.known_corridor_positions | engine.ledger.known_corridor_positions
        if origin not in cells:
            receipt["reason"] = "origin_not_recorded"
            return ()
        pending = deque([(origin, ())])
        seen = {origin}
        cache: dict[tuple[int, int, int], str] = {}
        receipt["reason"] = "recorded_route_blocked"
        while pending:
            cell, route = pending.popleft()
            x, y, z = cell
            if route and cell in nearby:
                site = self._local_workbench_site({**status, "pos": [x + 0.5, y, z + 0.5]}, furnace=furnace)
                if site is not None and site[1] in _AIR:
                    return route
                receipt["reason"] = "recorded_stand_has_no_site"
            if len(route) == _MAX_WORKBENCH_ROUTE_STEPS:
                continue
            for dx, dz in _CARDINAL:
                step = (x + dx, y, z + dz)
                if step in seen or step not in cells:
                    continue
                seen.add(step)
                if self._dry_workbench_step(step, cache):
                    pending.append((step, (*route, step)))
                else:
                    receipt.setdefault("blocked_step", list(step))
        return ()

    def _workbench_site_with_backtrack(
        self, status: dict[str, Any], *, furnace: bool = False,
    ) -> tuple[dict[str, Any], tuple[list[int], str] | None, dict[str, Any]]:
        site = self._local_workbench_site(status, furnace=furnace)
        stance = self._workbench_stance(status)
        engine = self._mining_in_dimension(status)
        receipt = {"station": "furnace" if furnace else "crafting_table", "pos_before": status.get("pos")}
        if site is not None:
            return status, site, receipt
        if stance is None or engine is None:
            receipt["reason"] = "unsafe_stance" if stance is None else "no_matching_mining_context"
            return status, None, receipt
        origin = stance[2:]
        route = self._recorded_workbench_route(status, origin, engine, receipt, furnace=furnace)
        for step in route:
            receipt["step"] = list(step)
            if not self._dry_workbench_step(step, {}):
                receipt["reason"] = "route_changed"
                return status, None, receipt
            current = self.bot.status()
            if (current.get("busy") or self._mining_in_dimension(current) is not engine
                    or self._workbench_stance(current) != (*stance[:2], *origin)):
                receipt["reason"] = "stance_changed"
                return current, None, receipt
            x, y, z = step
            moved = self.bot.call(
                "move_to",
                {"x": x + 0.5, "y": y, "z": z + 0.5, "range": 0.35, "timeout": 1500, "stop_on": ["hurt", "death"]},
                timeout_s=2.0,
            )
            status = self.bot.status()
            before_hp, after_hp = current.get("health"), status.get("health")
            hurt = isinstance(before_hp, (int, float)) and isinstance(after_hp, (int, float)) and after_hp < before_hp
            if moved.get("interrupted_by") or hurt:
                receipt["reason"] = "movement_interrupted"
                return status, None, receipt
            if self._mining_in_dimension(status) is not engine or self._workbench_stance(status) != (*stance[:2], *step):
                receipt["reason"] = "movement_not_confirmed"
                return status, None, receipt
            origin = step
        if route:
            site = self._local_workbench_site(status, furnace=furnace)
            if site is not None and site[1] in _AIR:
                return status, site, receipt
            receipt["reason"] = "site_changed"
        elif receipt.get("reason") == "no_recorded_stand_in_range":
            carve_site = self._local_workbench_site(status, furnace=furnace, allow_auto_carve_override=True)
            if carve_site is not None:
                return status, carve_site, receipt
        return status, None, receipt

    def _nearby_remembered_workstation(self, status: dict[str, Any], block: str) -> list[int] | None:
        origin = status.get("pos")
        if self.world_memory is None or not status.get("dimension") or not origin:
            return None
        dim = normalize_dimension(status["dimension"])
        reach = 3.2 if block == "crafting_table" else 3.5
        for candidate in self.world_memory.query_pois([block], origin=origin, dim=dim, limit=3):
            pos = candidate["pos"]
            center = (pos[0] + 0.5, pos[1] + 0.5, pos[2] + 0.5)
            if math.dist(origin[:3], center) > reach:
                continue
            if (_cached_block_name(self.bot, *pos) == block
                    and CombatEnv(self.bot).has_los(origin, center, dst_height=0.0)["clear"]):
                current = self.bot.status()
                if (current.get("dimension") and normalize_dimension(current["dimension"]) == dim
                        and current.get("alive") is not False and current.get("last_death") == status.get("last_death")
                        and current.get("pos") == origin):
                    return pos
                return None
        return None

    def _place_safe_underground_furnace(
        self, status: dict[str, Any], *, site: tuple[list[int], str] | None = None,
    ) -> list[int] | None:
        if site is None:
            site = self._local_workbench_site(status, furnace=True)
        if site is None:
            return None
        pos, before = site
        stance = self._workbench_stance(status)
        if self._workbench_stance(self.bot.status()) != stance:
            return None
        observed = _cached_block_name(self.bot, *pos)
        if observed not in _AIR | {before}:
            return None
        if observed not in _AIR:
            self._equip_if_present(tuple(PICKAXE_TIERS))
            dug = self.bot.call("dig", {"pos": pos, "collect": True, "stop_on": ["hurt", "death"]})
            if dug.get("interrupted_by") or self._workbench_stance(self.bot.status()) != stance:
                return None
        if _cached_block_name(self.bot, *pos) not in _AIR:
            return None
        placed = self.bot.call("place", {"item": "furnace", "pos": pos})
        if placed.get("pos") not in (None, pos) or _cached_block_name(self.bot, *pos) != "furnace":
            raise ApiError("furnace_placement_unconfirmed", "请核对熔炉方块和背包后再试。")
        self._temporary_furnaces.add((normalize_dimension(status.get("dimension")), tuple(pos)))
        return pos

    def _place_surface_furnace(self, status: dict[str, Any], dim: str | None) -> list[int] | None:
        try:
            return self.bot.call("place", {"item": "furnace"}).get("pos")
        except ApiError:
            origin = status.get("pos") or self.bot.status().get("pos") or [0, 64, 0]
            x, y, z = map(math.floor, origin[:3])
            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (1, 1, 0)):
                pos = [x + dx, y + dy, z + dz]
                try:
                    return self.bot.call("place", {"item": "furnace", "pos": pos}).get("pos") or pos
                except ApiError:
                    continue
            pocket = self._carve_and_place_table(x, y, z, item="furnace", dimension=dim)
            if pocket:
                return pocket.get("pos") or pocket.get("carved_pocket")
            raise

    def _place_local_workbench(
        self, stance: tuple[Any, ...], site: tuple[list[int], str], temporary_tables: list[list[int]] | None,
    ) -> dict[str, Any]:
        pos, block = site
        observed = _cached_block_name(self.bot, *pos)
        if self._workbench_stance(self.bot.status()) != stance or observed not in _AIR | {block}:
            return self._no_safe_utility_position()
        if observed not in _AIR:
            self._equip_if_present(tuple(PICKAXE_TIERS))
            dug = self.bot.call("dig", {"pos": pos, "collect": True, "stop_on": ["death"]})
            if dug.get("interrupted_by") or _cached_block_name(self.bot, *pos) not in _AIR:
                return self._no_safe_utility_position()
        records = self._workbench_placements(create=True)
        attempt = records[stance] = _WorkbenchPlacement(tuple(pos), _inventory_counts(self.bot).get("crafting_table", 0))
        placement = _SkillBudgetSession(self.bot, 15.0, single_attempt=True)
        try:
            response = placement.call("place", {"item": "crafting_table", "pos": pos})
            attempt.reported_pos = response.get("pos")
        except ApiError as err:
            attempt.placement_error = err.code
        except (_SkillDeadline, httpx.TransportError):
            placement.stop_pending()
            attempt.placement_error = "placement_timeout"
            return attempt.retry_required()
        attempt.observed_block = _cached_block_name(self.bot, *pos)
        attempt.after = _inventory_counts(self.bot).get("crafting_table", 0)
        if attempt.reported_pos is None and (attempt.observed_block != "crafting_table" or attempt.before - attempt.after != 1):
            # A null receipt may precede the world/inventory update by a server tick.
            attempt.observed_block = _cached_block_name(self.bot, *pos)
            attempt.after = _inventory_counts(self.bot).get("crafting_table", 0)
        status = self.bot.status()
        if self._workbench_stance(status) != stance:
            return attempt.retry_required()
        if (
            attempt.reported_pos in (None, pos) and attempt.observed_block == "crafting_table"
            and attempt.before - attempt.after == 1
        ):
            self._remember_crafting_table_placement(pos, temporary_tables, status)
            if temporary_tables is not None and pos in temporary_tables and getattr(self.bot, "_mining_deadline", None) is not None:
                if life := self._mining_workbench_life(status):
                    cell = tuple(pos)
                    self._pending_mining_workbenches[cell] = life
                    if self._dfs_workbench_reports is not None:
                        self._dfs_workbench_reports[cell] = {
                            "pos": pos, "removed": False, "recovered": 0, "error": "cleanup_deferred",
                        }
            return {"ok": True, "reused": False, "pos": pos, "verified_temporary": True}
        if attempt.reported_pos in (None, pos) and attempt.observed_block in _AIR and attempt.after == attempt.before:
            del records[stance]
            if attempt.placement_error == "blocked_by_self":
                tried = {tuple(pos)}
                alt_site = self._local_workbench_site(status, exclude=tried)
                if alt_site is not None and tuple(alt_site[0]) not in tried:
                    return self._place_local_workbench(stance, alt_site, temporary_tables)
        return attempt.retry_required()

    @staticmethod
    def _mining_workbench_life(status: dict[str, Any]) -> tuple[str, str] | None:
        if not status.get("dimension") or status.get("alive") is False:
            return None
        # The API omits last_death in the first life.
        return normalize_dimension(status["dimension"]), str(status.get("last_death"))

    def _retry_mining_workbench_cleanup(self, budget: float, geofence: Any) -> dict[str, Any]:
        session = _SkillBudgetSession(self.bot, budget, single_attempt=True)
        scoped = copy(self)
        scoped.bot = session
        if geofence is not None:
            scoped.geofence = geofence
        cell = next(iter(self._pending_mining_workbenches))
        try:
            status = session.status()
            if status.get("pos"):
                cell = min(self._pending_mining_workbenches, key=lambda pos: math.dist(status["pos"][:3], pos))
            return scoped._recover_mining_workbench(cell, status=status)
        except (ApiError, _SkillDeadline, httpx.HTTPError) as error:
            session.stop_pending()
            return {"pos": list(cell), "removed": False, "recovered": 0, "error": getattr(error, "code", "cleanup_deferred")}

    def _recover_mining_workbench(
        self, cell: tuple[int, int, int], *, status: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pending = self._pending_mining_workbenches
        life = pending[cell]
        pos = list(cell)
        row = {"pos": pos, "removed": False, "recovered": 0}
        if status is None:
            status = self.bot.status()
        observed_life = self._mining_workbench_life(status)
        if status.get("alive") is False or (observed_life is not None and observed_life != life):
            pending.pop(cell, None)
            return {**row, "error": "life_or_dimension_changed"}
        stance = self._workbench_stance(status)
        if observed_life is None or stance is None or status.get("ready") is False or status.get("busy"):
            return {**row, "error": "cleanup_unsafe_stance"}
        x, y, z = cell
        origin = status["pos"]
        center = [x + 0.5, y, z + 0.5]
        if math.dist(origin[:3], center) > 4.0:
            return {**row, "error": "cleanup_out_of_reach"}
        if cell in self.protected_positions or (self.geofence and self.geofence.check_point(x + 0.5, z + 0.5, action="mc_dig")):
            return {**row, "error": "cleanup_protected"}
        if not CombatEnv(self.bot).has_los(origin, center, dst_height=0.85)["clear"]:
            return {**row, "error": "cleanup_not_visible"}
        before = _inventory_counts(self.bot).get("crafting_table", 0)
        live = self.bot.status()
        if live.get("busy") or live.get("ready") is False or self._workbench_stance(live) != stance:
            return {**row, "error": "cleanup_stance_changed"}
        if y == stance[3] - 1 and (x, z) in _hitbox_columns(live["pos"][0], live["pos"][2]):
            return {**row, "error": "cleanup_workbench_is_footing"}
        block = self.bot.call("get_block", {"pos": pos})
        name = _clean_block(block.get("name") or block.get("block"))
        if name != "crafting_table":
            if name and name != "unknown":
                pending.pop(cell, None)
            return {**row, "observed_block": name}
        dug = self.bot.call("dig", {"pos": pos, "collect": True, "stop_on": ["hurt", "death"]})
        row["removed"] = _clean_block(dug.get("dug")) == "crafting_table"
        if row["removed"]:
            pending.pop(cell, None)
            if self._dfs_workbench_reports is not None and cell in self._dfs_workbench_reports:
                self._dfs_workbench_reports[cell] = {**row, "error": "recovery_unconfirmed"}
            records = self._workbench_placements()
            if stance in records and records[stance].pos == cell:
                records.pop(stance, None)
        if cause := dug.get("interrupted_by"):
            return {**row, "error": cause}
        if row["removed"]:
            try:
                after = _inventory_counts(self.bot).get("crafting_table", 0)
                if self._mining_workbench_life(self.bot.status()) == life:
                    row["recovered"] = min(1, max(0, after - before))
                else:
                    row["error"] = "life_or_dimension_changed"
            except (ApiError, _SkillDeadline, httpx.HTTPError) as error:
                row["error"] = getattr(error, "code", "recovery_unconfirmed")
        return row

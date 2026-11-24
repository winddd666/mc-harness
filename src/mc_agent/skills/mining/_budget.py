"""Time and interruption handling for a single DFS slice."""

from __future__ import annotations

import copy
import math
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from ...errors import ApiError
from ...kb import normalize_dimension
from ._base import DIG_RECOVERY_RESERVE_S, TRACKED_ORES, _floor_pos, _inventory_counts_from_raw
from ._dimension_ledger import _known_dimension


class _MiningDeadline(Exception):
    """Unwind nested mining work without being swallowed as a recoverable ApiError."""


class _CollarResupplyDeadline(_MiningDeadline):
    """A mining slice expired while following the route back for a replacement pickaxe."""


class _MiningLifeChanged(Exception):
    """End a slice when a status read confirms death, respawn or a dimension change."""


class _MiningMovementInterrupted(Exception):
    """Unwind the slice before movement recovery can issue another action."""

    def __init__(self, cause: str, pos: Any) -> None:
        super().__init__(cause)
        self.stop_reason = {
            "hurt": "hurt", "dead": "life_changed", "death": "life_changed",
            "not_ready": "not_ready", "not_grounded": "unsafe_stance",
        }.get(cause, "interrupted")
        self.position = None
        if isinstance(pos, (list, tuple)) and len(pos) == 3 and all(
            type(coord) in (int, float) and math.isfinite(coord) for coord in pos
        ):
            self.position = list(pos)


class _MiningStepDamage(Exception):
    """An excavated step observed health loss while checking for a landing."""


@dataclass
class _RecraftWorkbenchPlacements:
    awaiting_inventory: tuple[tuple[int, int, int], int, Any, float] | None = None
    confirmed: dict[tuple[int, int, int], tuple[Any, float]] = field(default_factory=dict)
    last_placement_inventory: dict[str, Any] | None = None

    def begin_placement(self, inventory: dict[str, Any] | None) -> int:
        self.awaiting_inventory = None
        if inventory is self.last_placement_inventory:
            return 0
        self.last_placement_inventory = inventory
        return _inventory_counts_from_raw(inventory or {}).get("crafting_table", 0)

    def discard(self, cell: tuple[int, int, int]) -> None:
        if self.awaiting_inventory is not None and self.awaiting_inventory[0] == cell:
            self.awaiting_inventory = None
        self.confirmed.pop(cell, None)


class _BudgetSession:
    """Private session copy: nested skills share a budget without changing the live bot.

    Binding session methods to the copy bounds observations as well as actions.
    No worker thread survives a timeout and continues issuing actions.
    """

    _RETRYABLE_PROBES = frozenset({"status", "inventory", "get_block", "get_entities", "find_blocks"})

    def __init__(
        self, bot: Any, deadline: float, *,
        dig_timeout_s: float = 8.0, normalize_stance: bool = False, batch_recorded_walks: bool = False,
    ) -> None:
        self.deadline = deadline
        self.dig_timeout_s = float(dig_timeout_s)
        self.high_lateral_steps_remaining: int | None = None
        self.pickup_budget_remaining = 6.0
        self.pickup_stop_deadline: float | None = None
        self.pickaxe_handoff_deadline: float | None = None
        self.original_offhand: str | None = None
        self.pickaxe_handoff: dict[str, Any] | None = None
        self.confirmed_ascent_levels: set[int] = set()
        self.first_pos: list[float] | None = None
        self.first_health: float = 0.0
        self.last_status: dict[str, Any] = {}
        self.rejoined_tip: tuple[int, int, int] | None = None
        self.last_move_target: tuple[int, int, int] | None = None
        self.normalize_stance = normalize_stance
        self.batch_recorded_walks = batch_recorded_walks
        self.require_dimension = False
        self._observed_dimension: str | None = None
        self._observed_death_time: Any = None
        self.first_inventory: dict[str, Any] | None = None
        self.last_inventory: dict[str, Any] | None = None
        self.inventory_after_dig_timeout = False
        self.timeout_path: str | None = None
        self.timeout_dig_pos: tuple[int, int, int] | None = None
        self.timeout_dig_read_s = 0.0
        self.dug_count = 0
        self.confirmed_stone_pickaxe_crafts = 0
        self.recraft_workbenches: _RecraftWorkbenchPlacements | None = None
        self.ore_breaks: list[dict[str, Any]] = []
        self.torch_confirmations: list[dict[str, Any]] = []
        self.positions: list[tuple[int, int, int]] = []
        self.recorded_walk_routes: list[tuple[int, list[tuple[int, int, int]]]] = []
        self.session = copy.copy(bot)
        self._call = self.session.call
        self.session.call = self.call
        self.session._mining_deadline = deadline
        # A recovery reconnect owns a separate, much longer lifecycle budget. Leave that
        # to the caller, rather than letting BotSession.call start it inside mining.
        self.session._recovering_quarantine = True

    def reserve_pickaxe_handoff(self, original_offhand: str | None) -> bool:
        if self.pickaxe_handoff_deadline is None:
            if self.deadline - time.monotonic() <= 3.0:
                return False
            self.pickaxe_handoff_deadline = self.deadline
            self.original_offhand = original_offhand
            self.deadline -= 2.0
            self.session._mining_deadline = self.deadline
        return True

    def confirm_life_for_stop(self, *, timeout_s: float) -> bool:
        if not self.last_status:
            return False
        previous_timeout, normalize_stance = self.timeout_path, self.normalize_stance
        self.normalize_stance = False
        try:
            status = self.call("status", method="GET", timeout_s=timeout_s)
        except (_MiningDeadline, ApiError, httpx.HTTPError):
            return False
        finally:
            self.timeout_path, self.normalize_stance = previous_timeout, normalize_stance
        return status.get("alive") is True and status.get("ready") is True

    def release_timed_out_action(self) -> bool:
        if not self.confirm_life_for_stop(timeout_s=0.5):
            return False
        try:
            stopped = self._call("stop", {}, timeout_s=1.0, allow_reauth=False)
        except (ApiError, httpx.HTTPError):
            return False
        return stopped.get("released") is True or (
            stopped.get("stopped") is True and "action" in stopped and stopped["action"] is None
        )

    def refresh_inventory_after_dig_timeout(self) -> None:
        now = time.monotonic()
        if (
            self.timeout_path != "dig" or self.first_inventory is None or not self.last_status
            or self.deadline - now < 0.75
        ):
            return
        work_deadline, previous_inventory = self.deadline, self.last_inventory
        self.deadline = min(work_deadline, now + 2.0)
        try:
            inventory = self.call("inventory", method="GET", timeout_s=0.5)
            if not isinstance(inventory.get("items"), list):
                return
            # Confirm that the snapshot still belongs to the same life and dimension.
            status = self.call("status", method="GET", timeout_s=0.5)
            self.inventory_after_dig_timeout = status.get("ready") is not False
        except (_MiningDeadline, ApiError, httpx.HTTPError):
            pass
        finally:
            self.deadline, self.timeout_path = work_deadline, "dig"
            if not self.inventory_after_dig_timeout:
                self.last_inventory = previous_inventory

    def _align_soul_sand(self, status: dict[str, Any]) -> dict[str, Any]:
        pos = status.get("pos")
        if (not pos or self._observed_dimension != "the_nether" or status.get("on_ground") is not True
                or status.get("in_water") or status.get("in_lava") or status.get("alive") is False):
            return status
        x, y, z = _floor_pos(pos)
        # Soul sand's collision top is 7/8 of a block; status can round it to .9.
        if not 0.83 <= float(pos[1]) - y <= 0.93:
            return status
        try:
            support = self.call("get_block", {"pos": [x, y, z]})
        except ApiError:
            return status
        if (support.get("name") or support.get("block")) in {"soul_sand", "minecraft:soul_sand"}:
            # Geometry uses the cell above the support; receipts use the measured position.
            return dict(status, raw_pos=pos, soul_sand_support=(x, y, z), pos=[pos[0], float(y + 1), pos[2]])
        return status

    def align_starting_stance(self, status: dict[str, Any]) -> dict[str, Any]:
        self.normalize_stance = True
        aligned = self._align_soul_sand(status)
        if aligned is not status and self.positions:
            self.positions[-1] = _floor_pos(aligned["pos"])
        self.last_status = aligned
        return aligned

    def _observe_status(self, status: dict[str, Any]) -> dict[str, Any]:
        had_status = bool(self.last_status)
        self.last_status = status
        raw_dimension = status.get("dimension")
        if self.require_dimension:
            dimension = _known_dimension(status)
        else:
            dimension = normalize_dimension(raw_dimension) if raw_dimension else None
        death = status.get("last_death")
        death_time = death.get("t") if isinstance(death, dict) else None
        if had_status and (
            status.get("alive") is False
            or (death_time is not None and death_time != self._observed_death_time)
            or (self.require_dimension and dimension is None)
            or (dimension is not None and self._observed_dimension is not None and dimension != self._observed_dimension)
        ):
            raise _MiningLifeChanged
        if dimension is not None:
            self._observed_dimension = dimension
        if death_time is not None:
            self._observed_death_time = death_time
        pos = status.get("pos")
        if self.first_pos is None and pos:
            self.first_pos = list(pos)
            health = status.get("health")
            if isinstance(health, (int, float)):
                self.first_health = float(health)
        if self.normalize_stance:
            status = self.last_status = self._align_soul_sand(status)
            pos = status.get("pos")
        if (pos and status.get("on_ground", True) and status.get("ready") is not False and status.get("alive") is not False
                and not (status.get("in_water") or status.get("in_lava") or status.get("submerged"))):
            cell = _floor_pos(pos)
            if not self.positions or cell != self.positions[-1]:
                self.positions.append(cell)
        return status

    def call(self, path: str, body: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        endpoint = path.lstrip("/")
        movement = endpoint in {"move_to", "control"}
        placements = self.recraft_workbenches
        carried_before = 0
        default_limit = self.dig_timeout_s if endpoint == "dig" else 45.0
        timeout_limit = float(kwargs.get("timeout_s") or default_limit)
        first_step_probe = endpoint in self._RETRYABLE_PROBES and not self.dug_count and len(self.positions) < 2
        kwargs["allow_reauth"] = False
        for attempt in range(2):
            remaining = self.deadline - time.monotonic()
            if remaining <= 0.2:
                raise _MiningDeadline
            # BotSession itself can retry a closed keepalive after a 150ms pause.
            attempt_budget = (remaining - 0.15) / 2
            limit = min(timeout_limit, 5.0) if first_step_probe and attempt == 0 else timeout_limit
            phase_timeout = min(0.5, limit, attempt_budget / 4)
            read_timeout = min(limit, attempt_budget - 3 * phase_timeout)
            payload = dict(body) if body is not None else None
            if payload is not None and movement:
                # Let the server return its own deadline before the client times out.
                action_limit_ms = int((read_timeout - 0.25) * 1000)
                if endpoint == "control":
                    if action_limit_ms < 50:
                        raise _MiningDeadline
                    duration = payload.get("ms")
                    payload["ms"] = min(300 if duration is None else int(duration), action_limit_ms)
                else:
                    if action_limit_ms < 1:
                        raise _MiningDeadline
                    duration = payload.get("timeout")
                    payload["timeout"] = min(action_limit_ms if duration is None else int(duration), action_limit_ms)
            kwargs["timeout_s"] = httpx.Timeout(read_timeout, pool=phase_timeout, connect=phase_timeout, write=phase_timeout)
            try:
                if endpoint == "move_to" and payload is not None:
                    coordinates = [payload.get(axis) for axis in ("x", "y", "z")]
                    self.last_move_target = _floor_pos(coordinates) if all(
                        type(value) in (int, float) and math.isfinite(value) for value in coordinates
                    ) else None
                if placements is not None and endpoint == "dig":
                    cell = (payload or {}).get("pos")
                    if isinstance(cell, (list, tuple)) and len(cell) == 3 and all(type(axis) is int for axis in cell):
                        # Once normal cleanup sends a dig, its outcome may be uncertain.
                        placements.discard(tuple(cell))
                if placements is not None and endpoint == "place" and (payload or {}).get("item") in (
                    "crafting_table", "minecraft:crafting_table",
                ):
                    carried_before = placements.begin_placement(self.last_inventory)
                result = self._call(path, payload, **kwargs)
                break
            except ApiError as exc:
                if movement and exc.code in {"interrupted", "hurt", "dead", "death"}:
                    cause = exc.context.get("cause") if exc.code == "interrupted" else exc.code
                    raise _MiningMovementInterrupted(str(cause), exc.context.get("pos")) from exc
                raise
            except (httpx.TimeoutException, httpx.RemoteProtocolError) as exc:
                timed_out = isinstance(exc, httpx.TimeoutException)
                if timed_out and first_step_probe and attempt == 0 and self.deadline - time.monotonic() > 1.0:
                    continue
                dig_pos = (payload or {}).get("pos")
                if (
                    timed_out and endpoint == "dig"
                    and self.dug_count > 0
                    and self.deadline - time.monotonic() > DIG_RECOVERY_RESERVE_S
                    and isinstance(dig_pos, (list, tuple))
                    and len(dig_pos) >= 3
                    and self.release_timed_out_action()
                ):
                    raise ApiError(
                        "dig_timeout", f"dig stalled at {_floor_pos(dig_pos)}", http_status=408,
                    ) from exc
                self.timeout_path = endpoint
                if endpoint == "dig" and isinstance(dig_pos, (list, tuple)) and len(dig_pos) >= 3:
                    self.timeout_dig_pos = _floor_pos(dig_pos)
                    self.timeout_dig_read_s = read_timeout if isinstance(exc, httpx.ReadTimeout) else 0.0
                # The server may have accepted a mutation even when no reply arrived.
                raise _MiningDeadline from exc
        if movement and result.get("interrupted_by"):
            raise _MiningMovementInterrupted(str(result["interrupted_by"]), result.get("pos"))
        if endpoint == "dig":
            dug = result.get("dug")
            if dug:
                self.dug_count += 1
            if isinstance(dug, str):
                block = dug.removeprefix("minecraft:")
                pos = (payload or {}).get("pos")
                if block in TRACKED_ORES and isinstance(pos, (list, tuple)) and len(pos) == 3:
                    self.ore_breaks.append({"pos": list(pos), "block": block})
        if endpoint == "craft" and result.get("crafted") in {"stone_pickaxe", "minecraft:stone_pickaxe"}:
            quantity = result.get("gained")
            if type(quantity) is int and quantity > 0:
                self.confirmed_stone_pickaxe_crafts += quantity
        if endpoint == "place" and placements is not None and carried_before > 0:
            cell = result.get("pos")
            if (
                result.get("placed") in ("crafting_table", "minecraft:crafting_table")
                and not result.get("interrupted_by") and _known_dimension(self.last_status) is not None
                and isinstance(cell, (list, tuple)) and len(cell) == 3
                and all(type(axis) is int for axis in cell) and cell[1] < 55
            ):
                placements.awaiting_inventory = (
                    tuple(cell), carried_before, self.last_status.get("last_death"), time.monotonic(),
                )
        if endpoint == "inventory" and isinstance(result.get("items"), list):
            if placements is not None and placements.awaiting_inventory is not None:
                cell, carried_before, death, placed_at = placements.awaiting_inventory
                if carried_before - _inventory_counts_from_raw(result).get("crafting_table", 0) == 1:
                    placements.confirmed[cell] = (death, placed_at)
                placements.awaiting_inventory = None
            if self.first_inventory is None:
                self.first_inventory = result
            self.last_inventory = result
        if endpoint == "status":
            result = self._observe_status(result)
        return result

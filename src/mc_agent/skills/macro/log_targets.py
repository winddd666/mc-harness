"""Live log support checks and short-lived reachability failures for harvesting."""

from __future__ import annotations

import math
import time
from typing import Any

from ._base import (
    ApiError,
    LOG_TYPES,
    NETHER_STEM_TYPES,
    _SkillBudgetSession,
    _SkillDeadline,
    _TRANSIENT_BLOCK_ERRORS,
    _clean_block,
    normalize_dimension,
)


_TRUNK_SUPPORT = {
    "grass_block", "dirt", "coarse_dirt", "rooted_dirt", "podzol", "mycelium", "moss_block",
    "mud", "muddy_mangrove_roots", *LOG_TYPES, *NETHER_STEM_TYPES,
}
_UNSUPPORTED = {"air", "cave_air", "void_air", "water", "flowing_water", "vine"}


class _HarvestLogTargets:
    def __init__(
        self, session: _SkillBudgetSession,
        failures: dict[tuple[str, Any, int, int], tuple[float, tuple[float, ...]]],
    ) -> None:
        self.session = session
        self.failures = failures
        self.cooldown_columns: set[tuple[int, int]] = set()
        self.isolated_logs: set[tuple[int, int, int]] = set()
        self._probe: _SkillBudgetSession | None = None
        self._probes_left = 6
        self._supports: dict[tuple[int, int, int], str] = {}

    @staticmethod
    def _scope(status: dict[str, Any]) -> tuple[str, Any]:
        return normalize_dimension(status.get("dimension")), (status.get("last_death") or {}).get("t")

    def remember_failure(self, status: dict[str, Any], log: list[int] | tuple[int, ...]) -> None:
        if status.get("pos"):
            self.failures[(*self._scope(status), log[0], log[2])] = (time.monotonic() + 60.0, tuple(status["pos"]))

    def _support(self, pos: tuple[int, int, int]) -> str:
        x, y, z = pos
        below = (x, y - 1, z)
        if below not in self._supports:
            remaining = self.session.deadline - time.monotonic()
            if not self._probes_left or remaining <= 2.5:
                return ""
            if self._probe is None:
                self._probe = _SkillBudgetSession(self.session, min(2.0, remaining - 2.0), single_attempt=True)
            self._probes_left -= 1
            try:
                result = self._probe.call("get_block", {"pos": list(below)}, timeout_s=0.4)
                self._supports[below] = _clean_block(result.get("name") or result.get("block"))
            except ApiError:
                self._supports[below] = ""
            except _SkillDeadline:
                self._probes_left = 0
                return ""
        return self._supports[below]

    def select(
        self, candidates: list[dict[str, Any]], status: dict[str, Any], above_tol: float,
    ) -> list[dict[str, Any]]:
        standing = status["pos"]
        scope = self._scope(status)
        now = time.monotonic()
        for key, (until, _) in list(self.failures.items()):
            if until <= now:
                del self.failures[key]

        available: list[dict[str, Any]] = []
        bases: dict[tuple[int, int], tuple[int, int, int]] = {}
        for row in candidates:
            x, y, z = row["pos"]
            column = (x, z)
            blocked = self.failures.get((*scope, x, z))
            if blocked:
                origin = blocked[1]
                if abs(standing[1] - origin[1]) < 1 and math.dist(standing, origin) < 4:
                    self.cooldown_columns.add(column)
                    continue
            available.append(row)
            if column not in bases or y < bases[column][1]:
                bases[column] = (x, y, z)

        if scope[0] != "overworld" or status.get("on_ground") is not True:
            return available
        confirmed: set[tuple[int, int, int]] = set()
        isolated: set[tuple[int, int]] = set()
        for column, base in bases.items():
            height = base[1] - standing[1]
            high_and_far = height > above_tol and math.dist(standing, base) > 4.0
            if not high_and_far and (len(bases) == 1 or abs(height) > 3):
                continue
            support = self._support(base)
            if high_and_far and (support in _UNSUPPORTED or support.endswith("_leaves")):
                isolated.add(column)
                self.isolated_logs.add(base)
            elif abs(height) <= 3 and support in _TRUNK_SUPPORT:
                confirmed.add(base)
        available = [row for row in available if tuple(row["pos"][::2]) not in isolated]
        available.sort(key=lambda row: tuple(row["pos"]) not in confirmed)
        return available

    def skipped(self) -> dict[str, int]:
        if self.cooldown_columns or self.isolated_logs:
            return {"cooldown_columns": len(self.cooldown_columns), "isolated_high_logs": len(self.isolated_logs)}
        return {}


def _reachable_log_column(
    bot: _SkillBudgetSession,
    geofence: Any,
    target: dict[str, Any],
    candidates: list[dict[str, Any]],
    standing: list[float],
    count: int,
    deadline: float,
) -> list[dict[str, Any]]:
    x, y, z = target["pos"]
    by_pos = {tuple(row["pos"]): row for row in candidates if row.get("name") == target.get("name")}
    column = [target]
    for dy in range(1, min(count, 4)):
        next_log = by_pos.get((x, y + dy, z))
        if next_log is None:
            break
        column.append(next_log)
    if len(column) == 1:
        return column

    def reachable(pos: list[float]) -> bool:
        # The dig endpoint skips pathfinding when the block is already within four blocks.
        return (math.floor(pos[0]), math.floor(pos[2])) != (x, z) and all(
            math.dist(pos, row["pos"]) <= 4.0 for row in column
        )

    if reachable(standing):
        return column
    tx, tz = x + 0.5, z + 0.5
    if geofence and geofence.check_point(tx, tz, action="mc_skill_harvest_logs"):
        return [target]
    remaining = min(8.0, deadline - time.monotonic())
    if remaining <= 2.0:
        return [target]
    try:
        moved = bot.call(
            "move_to",
            {"x": tx, "z": tz, "range": 1.5, "timeout": int((remaining - 0.5) * 1000), "stop_on": ["hurt", "death"]},
            timeout_s=remaining,
        )
    except ApiError as exc:
        if exc.code in _TRANSIENT_BLOCK_ERRORS:
            return [target]
        raise
    if moved.get("interrupted_by"):
        raise ApiError(code="interrupted", message="接近树干时移动被中断。")
    pos = moved.get("pos") or bot.status().get("pos")
    return column if isinstance(pos, list) and len(pos) == 3 and reachable(pos) else [target]

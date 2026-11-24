"""Probe and confirm bounded dry moves to nearby cells for unstick."""

from __future__ import annotations

import math
import time
from typing import Any

from ._base import BotSession, _SkillBudgetSession, _SkillDeadline, _yaw_toward, normalize_dimension


def _same_usable_stance(before: dict[str, Any], current: dict[str, Any]) -> bool:
    if (
        not current.get("pos") or current.get("on_ground") is not True or current.get("busy")
        or current.get("alive") is False or current.get("ready") is False
        or current.get("in_water") or current.get("in_lava")
        or current.get("dimension") != before.get("dimension")
        or current.get("last_death") != before.get("last_death")
    ):
        return False
    before_hp, hp = before.get("health"), current.get("health")
    return not (isinstance(before_hp, (int, float)) and isinstance(hp, (int, float)) and hp < before_hp)


def _short_unstick_target(
    bot: BotSession, geofence: Any, before: dict[str, Any], stance: dict[str, Any], deadline: float,
) -> list[float] | None:
    from ..combat_env import CombatEnv, _TerrainProbeExpired

    dimension = stance.get("dimension")
    seconds = min(3.0, deadline - time.monotonic() - 1.5)
    if (
        seconds <= 0.25 or not dimension or normalize_dimension(dimension) != "overworld"
        or not _same_usable_stance(before, stance)
    ):
        return None
    scoped = _SkillBudgetSession(bot, seconds, single_attempt=True)
    probe = CombatEnv(scoped, geofence=geofence)
    pos = stance["pos"]
    try:
        if not probe.has_safe_footing(pos, deadline=scoped.deadline):
            return None
    except (_TerrainProbeExpired, _SkillDeadline):
        return None
    bx, bz = math.floor(pos[0]), math.floor(pos[2])
    for dx, dz in ((1, 0), (0, -1), (-1, 0), (0, 1), (1, -1), (-1, -1), (-1, 1), (1, 1)):
        x, z = bx + dx + 0.5, bz + dz + 0.5
        yaw = _yaw_toward(pos[0], pos[2], x, z)
        length = math.hypot(x - pos[0], z - pos[2])
        try:
            route = probe.probe_retreat(pos, yaw, length, allow_step_down=True, deadline=scoped.deadline)
            if route and route[1] and probe.probe_retreat(
                pos, yaw, length, short_climb=True, deadline=scoped.deadline,
            ) != route:
                continue
        except (_TerrainProbeExpired, _SkillDeadline):
            if time.monotonic() >= scoped.deadline or scoped.timed_out:
                break
            continue
        if route is not None:
            return [x, route[0], z]
    return None


def _confirm_short_unstick_exit(
    bot: BotSession, geofence: Any, before: dict[str, Any], after: dict[str, Any],
    target: list[float], deadline: float,
) -> bool:
    from ..combat_env import CombatEnv, _TerrainProbeExpired

    if not _same_usable_stance(before, after) or math.dist(after["pos"], target) > 0.3:
        return False
    scoped = _SkillBudgetSession(bot, min(1.0, deadline - time.monotonic()), single_attempt=True)
    try:
        return CombatEnv(scoped, geofence=geofence).has_safe_footing(after["pos"], deadline=scoped.deadline)
    except (_TerrainProbeExpired, _SkillDeadline):
        return False

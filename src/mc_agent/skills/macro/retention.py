"""Find a dry route away from a mining inventory drop."""

from __future__ import annotations

import math
import time
from typing import Any

from ..combat_env import CombatEnv
from ..combat_env._base import _TerrainProbeExpired
from ._base import _SkillBudgetSession, _yaw_toward


def _retention_departure(
    bot: _SkillBudgetSession, origin: list[float], geofence: Any,
) -> list[float] | None:
    deadline = min(bot.deadline - 2.5, time.monotonic() + 1.8)
    terrain = CombatEnv(bot, geofence=geofence)
    x, y, z = origin[:3]
    feet = math.floor(y + 0.05)
    for dx, dz in ((0, -1), (0, 1), (1, 0), (-1, 0)):
        # Use the center of the neighboring lane where enough clearance is known.
        tx = math.floor(x) + 0.5 + dx * 4
        tz = math.floor(z) + 0.5 + dz * 4
        yaw = _yaw_toward(x, z, tx, tz)
        try:
            route = terrain.probe_retreat(origin, yaw, math.hypot(tx - x, tz - z), deadline=deadline)
        except _TerrainProbeExpired:
            break
        if route == (feet, False):
            return [tx, feet, tz]
    return None

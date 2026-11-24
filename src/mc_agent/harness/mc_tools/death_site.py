"""Bounded avoidance of recently fatal coordinates."""
import math
import time
from typing import Any

def recent_dangerous_death_site(status: dict[str, Any], target: dict[str, Any]) -> list[float] | None:
    death = status.get("last_death")
    if not isinstance(death, dict) or not all(k in target for k in ("x", "z")):
        return None
    point, origin = death.get("pos"), status.get("pos")
    stamp = death.get("t")
    if not point or not origin or not isinstance(stamp, (int, float)) or len(point) < 3 or len(origin) < 3:
        return None
    age = time.time() - (stamp / 1000 if stamp > 1e11 else stamp)
    if not 0 <= age <= 60 or death.get("dimension", status.get("dimension")) != status.get("dimension"):
        return None
    if status.get("is_day") is not False and not status.get("nearest_hostile"):
        return None
    goal_dist = math.hypot(target["x"] - point[0], target["z"] - point[2])
    origin_dist = math.hypot(origin[0] - point[0], origin[2] - point[2])
    return list(point[:3]) if goal_dist <= 6 and goal_dist < origin_dist else None

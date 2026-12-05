"""Safe dry-platform approach helper for cast_obsidian."""
from __future__ import annotations

import math
from typing import Any, Callable


def try_approach_cast_platform(
    session: Any,
    target: tuple[int, int, int],
    origin: list[float] | tuple[float, ...],
    *,
    rocks: set[str],
    air: set[str],
    read_fn: Callable[[tuple[int, int, int]], tuple[str, Any]],
    permitted_fn: Callable[[tuple[int, int, int]], bool],
) -> dict[str, Any] | None:
    """Move onto a verified dry stone platform (y=lava_y+1) within 4m of lava source."""
    x, y, z = target
    ox, oy, oz = float(origin[0]), float(origin[1]), float(origin[2])
    horiz = math.hypot(ox - (x + 0.5), oz - (z + 0.5))
    if horiz > 24.0 or (math.floor(oy) - y) < -2 or (math.floor(oy) - y) > 10:
        return None
    candidates: list[tuple[float, tuple[int, int, int]]] = []
    for stand_y in (y + 1, y, y + 2):
        for dx in range(-3, 4):
            for dz in range(-3, 4):
                if dx == 0 and dz == 0:
                    continue
                sx, sz = x + dx, z + dz
                if math.hypot(dx, dz) > 3.2:
                    continue
                eye = [sx + 0.5, stand_y + 1.62, sz + 0.5]
                if math.dist(eye, [x + 0.5, y + 1.0, z + 0.5]) > 3.9:
                    continue
                if not permitted_fn((sx, stand_y, sz)):
                    continue
                candidates.append((math.hypot(sx + 0.5 - ox, sz + 0.5 - oz), (sx, stand_y, sz)))
    candidates.sort(key=lambda row: row[0])
    from mc_agent.skills.section_cache import get_section_cache
    sec = get_section_cache(session)

    def _name(pos: tuple[int, int, int]) -> str:
        cached = sec.get_block_name(pos[0], pos[1], pos[2], occluded_as="stone")
        return cached if cached is not None else read_fn(pos)[0]

    for _, (sx, sy, sz) in candidates[:8]:
        if _name((sx, sy - 1, sz)) not in rocks:
            continue
        if _name((sx, sy, sz)) not in air or _name((sx, sy + 1, sz)) not in air:
            continue
        try:
            session.call(
                "move_to",
                {"x": sx + 0.5, "y": sy, "z": sz + 0.5, "range": 0.4, "timeout": 6000, "stop_on": ["hurt", "death"]},
                timeout_s=7.0,
            )
            return session.status()
        except Exception:
            continue
    return None

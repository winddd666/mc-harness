"""Harsh-terrain escape helpers for surface scouting (e.g. treetop canopy descent)."""

from __future__ import annotations

import math
from typing import Any, Sequence

_CANOPY_SUFFIXES: tuple[str, ...] = ("_leaves", "_log", "_wood")
_CANOPY_EXACT: frozenset[str] = frozenset({"vine", "bamboo", "mangrove_roots", "azalea", "flowering_azalea"})
_HAZARD_BELOW: frozenset[str] = frozenset({"lava", "flowing_lava", "fire", "soul_fire", "magma_block", "cactus", "sweet_berry_bush"})


def _block_name(session: Any, x: int, y: int, z: int) -> str:
    try:
        res = session.call("get_block", {"x": x, "y": y, "z": z}, timeout_s=1.5, allow_reauth=False)
        if isinstance(res, dict):
            name = res.get("name") or (res.get("block") if isinstance(res.get("block"), str) else "")
            return str(name or "").removeprefix("minecraft:").lower()
    except Exception:
        pass
    return ""


def _is_canopy(name: str) -> bool:
    return bool(name) and (name in _CANOPY_EXACT or name.endswith(_CANOPY_SUFFIXES))


def try_descend_from_treetop(session: Any, pos: Sequence[float]) -> bool:
    """If stranded atop a tree canopy (leaves/logs underfoot), safely dig 1-2 canopy blocks to descend."""
    if not pos or len(pos) < 3:
        return False
    fx, fy, fz = math.floor(float(pos[0])), math.floor(float(pos[1])), math.floor(float(pos[2]))
    under = _block_name(session, fx, fy - 1, fz)
    if not _is_canopy(under):
        return False
    # Ensure no lava/hazard immediately underneath before breaking canopy
    for dy in (2, 3, 4):
        below = _block_name(session, fx, fy - dy, fz)
        if below in _HAZARD_BELOW:
            return False
    dug_any = False
    for dy in (1, 2):
        blk = _block_name(session, fx, fy - dy, fz)
        if not _is_canopy(blk):
            break
        try:
            session.call("dig", {"pos": [fx, fy - dy, fz], "collect": False, "stop_on": ["hurt", "death"]}, timeout_s=3.0, allow_reauth=False)
            dug_any = True
        except Exception:
            break
    return dug_any

"""Guard recovery for verified powder-snow contact."""

from __future__ import annotations

import math
import time
from typing import Any

from mc_agent.harness.guardian._base import RANGED_MOBS, _TerrainProbeExpired


class _FreezingMixin:
    def _recover_freezing_contact(self, status: dict[str, Any], fresh: list[dict[str, Any]]) -> dict[str, Any] | None:
        if any(e.get("type") in {"death", "death_loop", "disconnected", "spawn"} for e in fresh):
            return None
        hits = [e for e in fresh if e.get("type") == "hurt"]
        if {str(e.get("source") or "").strip().lower().removeprefix("minecraft:") for e in hits} != {"freeze"}:
            return None
        now_ms = time.time() * 1000
        if not any(
            not isinstance(t, (int, float)) or now_ms - 5000 <= t <= now_ms + 5000
            for t in (e.get("t") for e in hits)
        ):
            return None

        pos = status.get("pos")
        if not (
            status.get("ready") is True and status.get("alive") is True and status.get("on_ground") is True
            and not any(status.get(k) for k in ("in_water", "submerged", "in_lava", "on_fire", "busy"))
            and isinstance(pos, (list, tuple)) and len(pos) >= 3
            and all(isinstance(v, (int, float)) and math.isfinite(v) for v in pos[:3])
        ):
            return None

        def has_close_threat(snapshot: dict[str, Any]) -> bool:
            name, distance, _, _ = self._extract_hostile_info(snapshot)
            return distance <= (15.0 if name in RANGED_MOBS else 5.5)

        if has_close_threat(status):
            return None
        deadline = time.monotonic() + 2.8
        self.combat_env.invalidate_block_cache()
        try:
            contacts = self.combat_env.powder_snow_contacts(status, deadline=deadline - 1.6)
        except _TerrainProbeExpired:
            return None
        if not contacts:
            return None

        self._in_reflex = True
        try:
            action = self._action("escape_powder_snow", lambda: self.combat_env.escape_powder_snow(
                status, contacts, deadline=deadline, has_close_threat=has_close_threat,
            ))
            result = action.get("result", {})
            current = result.get("status_after") or {}
            reasons = ["freeze"]
            if current and not self._same_life(status, current):
                reasons.append("death_or_connection_changed")
            elif not result.get("attempted"):
                return None
            return self._incident(current, reasons, [action], fresh)
        finally:
            self._in_reflex = False

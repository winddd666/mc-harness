"""Retreat along recorded mining routes."""

from __future__ import annotations

import time
from typing import Any

from ._base import ApiError, PASSABLE_BLOCKS, UTILITY_BLOCKS, _floor_pos
from ._budget import _MiningMovementInterrupted


class _RetreatMixin:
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

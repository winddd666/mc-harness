"""Avoid sending a coordinate move straight back through its recent lava contact."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
import time
from typing import Any


class _UnsafeLavaMove(BaseException):
    """Reject a repeated lava route before the backend acquires the movement lock."""


@dataclass
class _MoveAttempt:
    target: tuple[float, float | None, float]
    reach: float | None
    life: tuple[str, Any]
    origin: tuple[float, ...]
    health: float | None
    finished_at: float | None = None


class _LavaMoveRetry:
    def __init__(self, events: Any) -> None:
        self._events = events
        self._attempt: _MoveAttempt | None = None
        self._blocked: tuple[_MoveAttempt, tuple[float, ...], float] | None = None

    def clear_attempt(self) -> None:
        self._attempt = None

    def clear(self) -> None:
        self.clear_attempt()
        self._blocked = None

    @staticmethod
    def _position(status: dict[str, Any]) -> tuple[float, ...] | None:
        pos = status.get("pos")
        if (
            status.get("ready") is True and status.get("alive") is True and status.get("dimension")
            and isinstance(pos, (tuple, list)) and len(pos) >= 3
            and all(type(coord) in (int, float) and math.isfinite(coord) for coord in pos[:3])
        ):
            return tuple(pos[:3])
        return None

    def begin(self, body: dict[str, Any] | None, observed: tuple[float, dict[str, Any]] | None) -> None:
        self.clear_attempt()
        now = time.monotonic()
        if not isinstance(body, dict) or observed is None or now - observed[0] > 1.0:
            return
        status = observed[1]
        pos = self._position(status)
        if pos is None or status.get("on_ground") is not True or status.get("in_lava") or status.get("in_water"):
            return
        x, y, z, reach = (body.get(key) for key in ("x", "y", "z", "range"))
        if x is None or z is None or any(
            value is not None and (type(value) not in (int, float) or not math.isfinite(value))
            for value in (x, y, z, reach)
        ):
            return
        target = (x, y, z)
        life = (status["dimension"], deepcopy(status.get("last_death")))
        if self._blocked is not None:
            failed, contact, expires = self._blocked
            if now >= expires or life != failed.life:
                self._blocked = None
            elif (
                target == failed.target and math.dist(pos, contact) <= 8.0
                and (reach == failed.reach or (reach is not None and failed.reach is not None and reach <= failed.reach))
            ):
                context = {"target": list(target), "lava_contact": list(contact)}
                self._events.emit("guardian.lava_move_retry_blocked", **context)
                raise _UnsafeLavaMove({
                    "ok": False, "requires_replan": True,
                    "error": {
                        "code": "lava_route_reentry",
                        "message": "刚才前往这个航点时已确认接触岩浆，请从当前位置换一条有支撑的干燥路线。",
                        **context,
                    },
                })
        self._attempt = _MoveAttempt(target, reach, life, pos, status.get("health"))

    def finish(self) -> None:
        if self._attempt is not None:
            self._attempt.finished_at = time.monotonic()

    def observe(self, status: dict[str, Any], *, lava_hurt: bool) -> None:
        attempt = self._attempt
        self.clear_attempt()
        now = time.monotonic()
        if attempt is None or attempt.finished_at is None or now - attempt.finished_at > 1.5:
            return
        if attempt.life != (status.get("dimension"), status.get("last_death")):
            return
        pos = self._position(status)
        health = status.get("health")
        lost_health = isinstance(health, (float, int)) and isinstance(attempt.health, (float, int)) and 0 < health < attempt.health
        if pos is not None and math.dist(attempt.origin, pos) > 0.25 and (status.get("in_lava") is True or (lava_hurt and lost_health)):
            self._blocked = (attempt, pos, now + 30.0)

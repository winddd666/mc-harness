"""Carry confirmed combat hits across the respawn loading boundary."""

from __future__ import annotations

from typing import Any

from mc_agent.harness.guardian._base import MELEE_HURT_SOURCES, RANGED_HURT_SOURCES

_LIFE_TRANSITIONS = {"death", "death_loop", "disconnected", "spawn"}
_COMBAT_HURT_SOURCES = MELEE_HURT_SOURCES | RANGED_HURT_SOURCES


class _SpawnHandoffMixin:
    def _remember_spawn_hurts(self, status: dict[str, Any], fresh: list[dict[str, Any]], now: float) -> None:
        transition = next((event for event in reversed(fresh) if event.get("type") in _LIFE_TRANSITIONS), None)
        life = (status.get("dimension"), status.get("last_death"))
        if status.get("alive") is False or (transition is not None and transition["type"] != "spawn"):
            self._pending_spawn_hurts = None
            return
        if transition is not None:
            spawn_seq = int(transition["seq"])
            fresh = [event for event in fresh if int(event["seq"]) > spawn_seq]
            deadline, pending = now + self.SPAWN_HURT_RESUME_S, []
        elif self._pending_spawn_hurts is None:
            return
        else:
            observed_life, deadline, pending = self._pending_spawn_hurts
            if life != observed_life or now >= deadline:
                self._pending_spawn_hurts = None
                return

        hits = {int(event["seq"]): event for event in pending}
        for event in fresh:
            if event.get("type") == "hurt" and str(event.get("source") or "").strip().lower() in _COMBAT_HURT_SOURCES:
                hits[int(event["seq"])] = event
        self._pending_spawn_hurts = (life, deadline, list(hits.values()))

    def _resume_spawn_hurts(
        self, status: dict[str, Any], hurts: list[dict[str, Any]], now: float,
    ) -> tuple[list[dict[str, Any]], bool]:
        if self._pending_spawn_hurts is None:
            return hurts, False
        self._remember_spawn_hurts(status, hurts, now)
        if self._pending_spawn_hurts is None or not status.get("ready", status.get("alive", True)):
            return hurts, False
        _, _, pending = self._pending_spawn_hurts
        self._pending_spawn_hurts = None
        health = status.get("health")
        if not pending or not isinstance(health, (int, float)) or not 0 < health < 20.0:
            return hurts, False
        current = {int(hit["seq"]) for hit in hurts}
        buffered = [hit for hit in pending if int(hit["seq"]) not in current]
        self.events.emit("guardian.spawn_hurt_resumed", event_seqs=[hit["seq"] for hit in pending])
        return [*buffered, *hurts], True

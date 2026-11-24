"""Keep control during recovery until the next actor request can safely start."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
import math
import time
from typing import Any

import httpx

from mc_agent.errors import ApiError
from mc_agent.harness.guardian._base import (
    MELEE_WEAPON_ORDER,
    RANGED_MOBS,
    SAFE_FOOD_PRIORITY,
    SUBCORTICAL_COMBAT_BUDGET_S,
    _RecoveryBudgetExceeded,
    _TerrainProbeExpired,
    _inventory_counts_from_raw,
)
from mc_agent.skills.combat_env import _is_full_cover_block
from mc_agent.skills.macro._base import cardinal_bearing, ray_wall_blocker


class _SurvivalPhase(StrEnum):
    NORMAL = "NORMAL"
    ENGAGE = "ENGAGE"
    DISENGAGE = "DISENGAGE"
    STABILIZE = "STABILIZE"


@dataclass
class _SurvivalEpisode:
    life: tuple[Any, Any]
    phase: _SurvivalPhase
    deadline: float
    last_hurt: float
    health: float
    next_action: float
    watch_ranged: bool
    last_exposed: list[dict[str, Any]] = field(default_factory=list)


_ACTIVE_HAZARDS = ("in_water", "submerged", "in_lava", "on_fire")
_EVADE_MODES = {
    "cover_or_flee", "flee", "creeper_evade", "natural_cover", "sealed_shaft", "hold_in_shaft",
    "cover_pocket", "bunker_sealed", "water_surface", "water_surface_abort", "lava_escape",
    "move_to_shore", "falling",
}
_ENGAGE_MODES = {"counter_kill", "counter_killed", "shield_rush_ranged"}
_SURVIVAL_REASONS = {"fresh_hurt", "pre_hurt_creeper", "pre_hurt_ranged", "in_lava", "water_float", "water_avoid_cooldown"}
_PROJECTILE_HOSTILES = RANGED_MOBS | {"drowned", "ghast", "wither"}
_LIFE_BREAKS = {"death", "disconnected", "death_loop", "spawn"}


def _point(value: Any) -> bool:
    return isinstance(value, (list, tuple)) and len(value) >= 3 and all(
        isinstance(v, (int, float)) and math.isfinite(v) for v in value[:3]
    )


def _has_melee_weapon(status: dict[str, Any]) -> bool:
    held = status.get("held")
    name = str(held.get("name") or "").removeprefix("minecraft:") if isinstance(held, dict) else ""
    return name in MELEE_WEAPON_ORDER


def _hostile_summary(threats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: threat.get(key) for key in ("id", "name", "dist", "bearing")} for threat in threats]


class _SurvivalHandoffMixin:
    SURVIVAL_HOLD_S = 20.0
    SURVIVAL_QUIET_S = 4.0
    SURVIVAL_CLEARANCE = 8
    SURVIVAL_RANGED_CLEARANCE = 16

    def _track_survival_handoff(self, status: dict[str, Any], *, mode: str | None = None, watch_ranged: bool = False) -> None:
        if not self._survival_handoff_enabled:
            return
        hp = status.get("health")
        if (
            status.get("ready") is not True or status.get("alive") is not True or not status.get("dimension")
            or not isinstance(hp, (float, int)) or not math.isfinite(hp) or hp <= 0 or not _point(status.get("pos"))
        ):
            return
        now = time.monotonic()
        life = (status["dimension"], status.get("last_death"))
        watch_ranged = watch_ranged or now - self._last_ranged_hurt_at <= self.SURVIVAL_QUIET_S
        episode = self._survival_episode
        if episode is not None:
            if episode.life == life:
                episode.watch_ranged |= watch_ranged
            return
        phase = _SurvivalPhase.ENGAGE if mode in _ENGAGE_MODES else _SurvivalPhase.DISENGAGE
        self._survival_episode = _SurvivalEpisode(
            deepcopy(life), phase, now + self.SURVIVAL_HOLD_S, now, float(hp), now, watch_ranged,
        )
        self.events.emit("guardian.survival_phase", phase=phase)

    def _track_survival_incident(self, status: dict[str, Any], reasons: list[str], actions: list[dict[str, Any]]) -> None:
        if not self._survival_handoff_enabled:
            return
        modes = [action["result"].get("mode") for action in actions if isinstance(action.get("result"), dict)]
        mode = next((mode for mode in modes if isinstance(mode, str) and mode in _EVADE_MODES | _ENGAGE_MODES), None)
        if mode is not None or _SURVIVAL_REASONS.intersection(reasons):
            self._track_survival_handoff(status, mode=mode, watch_ranged="pre_hurt_ranged" in reasons)

    def _track_survival_tool(self, status: dict[str, Any], mode: str | None) -> None:
        if isinstance(mode, str) and (mode in _EVADE_MODES or mode in _ENGAGE_MODES):
            self._track_survival_handoff(status, mode=mode)

    def _survival_phase(self, episode: _SurvivalEpisode, phase: _SurvivalPhase) -> None:
        if episode.phase != phase:
            episode.phase = phase
            self.events.emit("guardian.survival_phase", phase=phase)

    def _survival_threats(self, status: dict[str, Any], *, watch_ranged: bool) -> list[dict[str, Any]] | None:
        radius = self.SURVIVAL_RANGED_CLEARANCE if watch_ranged else self.SURVIVAL_CLEARANCE
        scan = self.bot.call("get_entities", {"radius": radius, "types": ["hostile"]}, timeout_s=0.35)
        if not isinstance(scan, dict) or scan.get("partial") or scan.get("truncated") or scan.get("complete") is False:
            return None
        rows = scan.get("entities")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            return None
        origin = status["pos"]
        nearest = status.get("nearest_hostile")
        if isinstance(nearest, dict) and nearest.get("name") and nearest.get("alive") is not False:
            nearest_id = nearest.get("id")
            if nearest_id is None or not any(row.get("id") == nearest_id for row in rows):
                rows = [*rows, nearest]
        threats = []
        for row in rows:
            if row.get("alive") is False:
                continue
            pos = row.get("pos")
            name = str(row.get("name") or "").removeprefix("minecraft:")
            clearance = radius if name in _PROJECTILE_HOSTILES else self.SURVIVAL_CLEARANCE
            if not name:
                return None
            if not _point(pos):
                distance = row.get("dist")
                if isinstance(distance, (int, float)) and math.isfinite(distance) and distance > clearance:
                    continue
                return None
            distance = math.dist(origin[:3], pos[:3])
            if distance <= clearance:
                threats.append({
                    **row, "name": name,
                    "dist": distance, "bearing": cardinal_bearing(pos[0] - origin[0], pos[2] - origin[2]),
                })
        return sorted(threats, key=lambda threat: threat["dist"])

    def _survival_shelter(self, status: dict[str, Any]) -> str:
        self.combat_env.invalidate_block_cache()
        bx, by, bz = map(math.floor, status["pos"][:3])
        shell = [(bx, by - 1, bz), (bx, by + 2, bz)]
        shell.extend((bx + dx, by + dy, bz + dz) for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)) for dy in (0, 1))
        x, y, z = status["pos"][:3]
        centered = bx + 0.3 <= x <= bx + 0.7 and bz + 0.3 <= z <= bz + 0.7 and abs(y - by) <= 0.2
        if centered and all(_is_full_cover_block(self.combat_env._get_block_name(*cell, strict=True)) for cell in shell):
            return "sealed_bunker"
        return "carved_shaft" if self._inside_own_shaft() else "open"

    def _survival_recover(
        self, episode: _SurvivalEpisode, status: dict[str, Any], threat: dict[str, Any] | None,
        *, hot_floor: bool, interrupt_pending: Callable[[], bool],
    ) -> None:
        now = time.monotonic()
        if now < episode.next_action or interrupt_pending() or status.get("busy"):
            return
        slice_budget = SUBCORTICAL_COMBAT_BUDGET_S if episode.phase == _SurvivalPhase.ENGAGE else 3.5
        action_deadline = min(now + slice_budget, episode.deadline - 0.75)
        if now + 0.25 >= action_deadline:
            return
        episode.next_action = now + 1.0
        threat_pos = (threat or {}).get("pos")
        target_id = (threat or {}).get("id")
        action = "retreat"
        try:
            with self.bot.limit_until(action_deadline):
                current = self.bot.call("status", method="GET", timeout_s=0.3)
                if (
                    not self._same_life(status, current) or interrupt_pending() or current.get("busy")
                    or not _point(current.get("pos"))
                ):
                    return
                if current.get("in_lava"):
                    action = "escape_lava"
                    result = self.combat_env.escape_lava()
                elif current.get("in_water") or current.get("submerged"):
                    action = "escape_to_shore"
                    result = self.combat_env.escape_deep_water_to_shore(
                        threat_pos, keep_shield=bool(current.get("blocking")),
                        shield_target_id=target_id if isinstance(target_id, int) else None,
                        expected_life=episode.life,
                    )
                elif current.get("on_ground") is not True:
                    return
                elif math.dist(current["pos"][:3], status["pos"][:3]) > 0.35:
                    return
                elif hot_floor and self.combat_env.is_on_hot_floor(current["pos"]):
                    action = "leave_hot_floor"
                    result = self.combat_env.step_off_hot_floor(current)
                elif current.get("on_fire") and threat_pos is None:
                    action = "extinguish_fire"
                    result = self.combat_env.extinguish_contact_fire(current["pos"], sneaking=bool(current.get("sneaking")))
                    if not result.get("ok") and time.monotonic() - self._last_lava_contact_at < 15:
                        result = self.combat_env.douse_in_adjacent_water(current)
                elif episode.phase == _SurvivalPhase.STABILIZE:
                    action = "eat"
                    hp = current.get("health")
                    food = current.get("food")
                    if (
                        not isinstance(hp, (int, float)) or hp > 14 or not isinstance(food, (int, float))
                        or food >= 20 or not self._can_auto_eat_safely(current, min_dist=self.SURVIVAL_CLEARANCE)
                    ):
                        return
                    counts = _inventory_counts_from_raw(self.bot.inventory())
                    selected = next((food_name for food_name in SAFE_FOOD_PRIORITY if counts.get(food_name, 0) > 0), None)
                    result = self._try_eat_food(selected, current) if selected else None
                elif threat_pos is None:
                    return
                elif episode.phase == _SurvivalPhase.ENGAGE and isinstance(target_id, int):
                    action = "engage"
                    result = self._run_subcortical_combat({
                        "source": "boundary_threat", "primary_type": threat["name"], "primary_entity_id": target_id,
                        "primary_pos": threat_pos, "distance": threat["dist"], "observed_life": episode.life,
                    })
                    if result.get("mode") not in _ENGAGE_MODES:
                        self._survival_phase(episode, _SurvivalPhase.DISENGAGE)
                else:
                    result = self.combat_env.flee(
                        threat_pos, distance=10, urgent=True, wait_for_ground=True, allow_shaft_seal=False,
                        use_nearest_hostile=False, expected_life=episode.life, terrain_deadline=action_deadline - 0.4,
                    )
            if result is not None:
                self.events.emit("guardian.survival_action", action=action, result=result)
        except (ApiError, httpx.HTTPError, _RecoveryBudgetExceeded, _TerrainProbeExpired) as error:
            self.events.emit("guardian.survival_action", action=action, error=type(error).__name__)
            try:
                with self.bot.limit_until(episode.deadline):
                    current = self.bot.call("status", method="GET", timeout_s=0.18)
                    if self._same_life(status, current) and current.get("busy"):
                        self.bot.call("stop", {}, timeout_s=0.22)
            except (ApiError, httpx.HTTPError, _RecoveryBudgetExceeded):
                pass

    def wait_for_survival_handoff(
        self, *, interrupt_pending: Callable[[], bool],
    ) -> dict[str, Any] | None:
        """Call from the actor before constructing or sending its next model request."""
        self._survival_handoff_enabled = True
        episode = self._survival_episode
        if episode is None:
            return None
        try:
            return self._run_survival_episode(episode, interrupt_pending)
        finally:
            self._survival_episode = None

    def _run_survival_episode(
        self, episode: _SurvivalEpisode, interrupt_pending: Callable[[], bool],
    ) -> dict[str, Any]:
        status: dict[str, Any] = {}
        threats: list[dict[str, Any]] | None = None
        shelter = "unknown"
        reason = "time_budget"
        while time.monotonic() < episode.deadline:
            self.bot.checkpoint()
            if interrupt_pending():
                reason = "urgent_input"
                break
            threats = None
            shelter = "unknown"
            exposed = []
            clear = False
            hot_floor = False
            try:
                with self.bot.limit_until(min(time.monotonic() + 1.4, episode.deadline)):
                    status = self.bot.call("status", method="GET", timeout_s=0.35)
                    fresh = self._drain_events_pages()
                    if (
                        status.get("alive") is False or any(event.get("type") in _LIFE_BREAKS for event in fresh)
                        or (status.get("dimension"), status.get("last_death")) != episode.life
                    ):
                        reason = "life_changed"
                        break
                    episode.watch_ranged |= time.monotonic() - self._last_ranged_hurt_at <= self.SURVIVAL_QUIET_S
                    hp = status.get("health")
                    if any(event.get("type") == "hurt" for event in fresh) or (
                        isinstance(hp, (int, float)) and hp < episode.health
                    ):
                        episode.last_hurt = time.monotonic()
                    if isinstance(hp, (int, float)) and math.isfinite(hp):
                        episode.health = hp
                    available = (
                        status.get("ready") is True and status.get("alive") is True and not status.get("busy")
                        and _point(status.get("pos")) and isinstance(hp, (float, int)) and 0 < hp <= 20
                    )
                    dry_ground = (
                        available and status.get("on_ground") is True
                        and not any(status.get(k) for k in _ACTIVE_HAZARDS)
                    )
                    if dry_ground:
                        self.combat_env.invalidate_block_cache()
                        hot_floor = self.combat_env.is_on_hot_floor(status["pos"])
                    if dry_ground and not hot_floor:
                        threats = self._survival_threats(status, watch_ranged=episode.watch_ranged)
                        shelter = self._survival_shelter(status)
                        if threats is not None:
                            exposed = [
                                threat for threat in threats if threat.get("name") == "warden"
                                or not (
                                    self.combat_env._blocks_shot_across_hitbox(status["pos"], threat["pos"])
                                    if threat["name"] in _PROJECTILE_HOSTILES
                                    else ray_wall_blocker(self.bot, status["pos"], threat["pos"]) is not None
                                )
                            ]
                            if exposed:
                                episode.last_exposed = _hostile_summary(exposed)
                            if not exposed:
                                clear = True
                                self._survival_phase(episode, _SurvivalPhase.STABILIZE)
                                if time.monotonic() - episode.last_hurt >= self.SURVIVAL_QUIET_S:
                                    confirmed = self.bot.call("status", method="GET", timeout_s=0.3)
                                    late = self._drain_events_pages()
                                    if (
                                        not interrupt_pending() and _point(confirmed.get("pos"))
                                        and confirmed.get("nearest_hostile") == status.get("nearest_hostile")
                                        and self._same_life(status, confirmed) and confirmed.get("health") == hp
                                        and not (confirmed.get("busy") or any(confirmed.get(k) for k in _ACTIVE_HAZARDS))
                                        and self.combat_env._on_same_footing(status, confirmed)
                                        and not any(event.get("type") in _LIFE_BREAKS | {"hurt"} for event in late)
                                    ):
                                        status = confirmed
                                        reason = "safe"
                                        break
                                    if (
                                        confirmed.get("alive") is False
                                        or (confirmed.get("dimension"), confirmed.get("last_death")) != episode.life
                                        or any(event.get("type") in _LIFE_BREAKS for event in late)
                                    ):
                                        status = confirmed
                                        reason = "life_changed"
                                        break
                                    episode.last_hurt = time.monotonic()
                                    clear = False
                            elif (
                                episode.phase != _SurvivalPhase.ENGAGE or len(exposed) != 1
                                or exposed[0]["name"] == "creeper" or hp < 12 or not _has_melee_weapon(status)
                            ):
                                self._survival_phase(episode, _SurvivalPhase.DISENGAGE)
                    elif available:
                        self._survival_phase(episode, _SurvivalPhase.DISENGAGE)
                if available and (clear or hot_floor or exposed or any(status.get(k) for k in _ACTIVE_HAZARDS)):
                    target = exposed[0] if exposed else None
                    self._survival_recover(episode, status, target, hot_floor=hot_floor, interrupt_pending=interrupt_pending)
            except (ApiError, httpx.HTTPError, _RecoveryBudgetExceeded, _TerrainProbeExpired):
                threats = None
                shelter = "unknown"
                episode.last_hurt = time.monotonic()
            delay = min(0.25, episode.deadline - time.monotonic())
            if delay > 0:
                time.sleep(delay)
        self.bot.checkpoint()
        handoff = {
            "reason": reason, "safe": reason == "safe", "from_phase": episode.phase,
            "pos": status.get("pos"), "health": status.get("health"), "shelter": shelter,
            "nearby_hostile_count": len(threats) if threats is not None else None,
            "nearby_hostiles": _hostile_summary(threats or []), "last_exposed_hostiles": episode.last_exposed,
            "night_unarmed": status.get("is_day") is False and not _has_melee_weapon(status),
        }
        self.events.emit("guardian.survival_handoff", **handoff)
        self.events.emit("guardian.survival_phase", phase=_SurvivalPhase.NORMAL)
        return handoff

"""Combat environment & subcortical instinct controller package facade."""

from __future__ import annotations

from mc_agent.skills.combat_env._base import (
    math,
    time,
    Any,
    Callable,
    Collection,
    Literal,
    Protocol,
    Sequence,
    TypedDict,
    httpx,
    ApiError,
    SAFE_FOOD_PRIORITY,
    auto_equip_survival_gear,
    water_oxygen_below,
    AIR_LIKE_BLOCKS,
    BREATHABLE_AIR_BLOCKS,
    WATER_BLOCKS,
    PASSABLE_TRANSPARENT_BLOCKS,
    HAZARD_BLOCK_TYPES,
    SURFACE_SHORE_PRIORITY_BLOCKS,
    SHORE_LAND_BLOCKS,
    NETHER_SHORE_BLOCKS,
    LAVA_SHORE_BLOCKS,
    TRAP_BLOCKS,
    SAFE_TACTICAL_FILLERS,
    MELEE_WEAPON_ORDER,
    LONE_COUNTERKILL_MOBS,
    CORNERED_PIGLIN_MAX_HEALTH,
    CORNERED_PIGLIN_REACH,
    PRE_HURT_MELEE_MOBS,
    RANGED_MOBS,
    WARDEN_EVADE_DISTANCE,
    CARDINAL_VECTORS,
    attack_feedback_hits,
    shot_release_confirmed,
    _clean_block_name,
    _is_passable,
    _is_los_transparent,
    _is_full_cover_block,
    _is_lava_block,
    _water_requires_surface,
    _combat_status_unavailable,
    _respawned_since,
    _hitbox_columns,
    footing_blocks,
    _is_control_signal,
    retreat_made_progress,
    ranged_retreat_positions,
    melee_clear_for_projectile_cover,
    _is_solid_ground,
    aim_yaw_pitch,
    yaw_to_unit_xz,
    ThreatTrigger,
    CombatOutcome,
    CombatController,
    _TerrainProbeExpired,
    _CombatFortificationInterrupted,
)

from mc_agent.skills.combat_env.terrain_tactics import _TerrainTacticsMixin
from mc_agent.skills.combat_env.lava_cover_flee import _LavaCoverFleeMixin
from mc_agent.skills.combat_env.water_shore import _WaterShoreMixin
from mc_agent.skills.combat_env.instinct import *  # noqa: F401,F403
from mc_agent.skills.combat_env.instinct import CombatControllerSlot, SubcorticalInstinctController

class CombatEnv(
    _TerrainTacticsMixin,
    _LavaCoverFleeMixin,
    _WaterShoreMixin,
):
    """Two-tier spatial combat environment (`CombatEnv` spec v1)."""

    CORNERED_ZOMBIE_REACH = 1.8

    def __init__(
        self,
        bot: Any,
        *,
        skills: Any | None = None,
        geofence: Any | None = None,
        water_escape: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        run_lava_escape: Callable[[Callable[[], dict[str, Any]]], dict[str, Any]] | None = None,
        run_fortification: Callable[[dict[str, Any], Callable[[], dict[str, Any]]], dict[str, Any]] | None = None,
        post_combat_food: bool = True,
        block_cache_ttl: float = 3.0,
        hazard_cache_ttl: float = 3.0,
    ) -> None:
        self.bot = bot
        self.skills = skills
        self.geofence = geofence
        self._water_escape = water_escape
        self._run_lava_escape = run_lava_escape
        self._run_fortification = run_fortification
        self.post_combat_food = post_combat_food
        self.block_cache_ttl = max(0.2, float(block_cache_ttl))
        self.hazard_cache_ttl = max(0.2, float(hazard_cache_ttl))
        self._block_cache: dict[tuple[int, int, int], tuple[str | None, float]] = {}
        self._hazard_cache: tuple[tuple[int, int, int], int, float, list[dict[str, Any]]] | None = None
        self._stalled_lava_shores: dict[tuple[float, ...], tuple[tuple[float, ...], float]] = {}
        self._stalled_lava_swim: tuple[tuple[float, ...], float, str, float] | None = None
        self._stalled_water_shores: dict[tuple[float, ...], tuple[tuple[float, ...], tuple[Any, Any], float]] = {}
        self._nearby_water_bank: tuple[tuple[float, ...], tuple[Any, Any], float] | None = None
        self._last_dry_bank: tuple[tuple[float, ...], tuple[Any, Any], float] | None = None
        self._stalled_lava_notch: dict[tuple[str, tuple[int, int, int], str, str | None], float] = {}


    def fortify(self, status: dict[str, Any], operation: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        if self._run_fortification is None:
            return operation()
        return self._run_fortification(status, operation)

    @staticmethod
    def _require_fortification_life(status: dict[str, Any], life: tuple[Any, Any]) -> None:
        if not status.get("pos") or _combat_status_unavailable(status) or (
            status.get("dimension"), status.get("last_death"),
        ) != life:
            raise _CombatFortificationInterrupted(status, life_unavailable=True)

    def _recover_cover_placement_timeout(self, before: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        observed = self._safe_status(timeout_s=0.25)
        if (
            not observed.get("pos") or not before.get("dimension")
            or observed.get("ready") is not True or observed.get("alive") is not True
            or observed.get("busy") not in (None, "place")
            or any(observed.get(key) != before.get(key) for key in ("dimension", "last_death"))
            or _combat_status_unavailable(observed) or _respawned_since(before, observed)
        ):
            return observed, False
        self._best_effort_stop(stop_control=False, timeout_s=0.2)
        return observed, True

    def _lava_combat_outcome(self, actions: Sequence[dict[str, Any]]) -> CombatOutcome:
        escape = self.escape_lava()
        return {
            "handled": bool(escape.get("ok")),
            "mode": "lava_escape",
            "summary": f"处于岩浆中，优先执行脱困（ok={escape.get('ok')} in_lava={escape.get('in_lava')}）",
            "actions": [*actions, {"action": "escape_lava", **escape}],
            "status_after": self.bot.status(),
            "requires_replan": True,
            "latched_guard": False,
        }


    @staticmethod
    def _on_same_footing(before: dict[str, Any], status: dict[str, Any], *, max_shift: float = 0.2) -> bool:
        return bool(
            before.get("pos") and status.get("pos") and math.dist(status["pos"][:3], before["pos"][:3]) <= max_shift
            and status.get("ready") is True and status.get("alive") is True and status.get("on_ground") is True
            and not any(status.get(key) for key in ("busy", "in_water", "in_lava", "on_fire"))
            and all(status.get(key) == before.get(key) for key in ("last_death", "dimension"))
        )

    def confirm_cover_pocket(self, before: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        """Recheck the entry and footing when a cover-pocket receipt is incomplete."""
        if result.get("ok") or result.get("respawned"):
            return result
        deadline = time.monotonic() + 1.0
        after = self._safe_status(timeout_s=0.6)
        if _respawned_since(before, after):
            return {**result, "ok": False, "respawned": True, "requires_replan": True}
        phase, reason = result.get("phase"), result.get("reason")
        footing_unconfirmed = (
            result.get("sealed") == [True, True] and result.get("footing_confirmed") is False
            and (phase == "verify_footing" or reason == "pocket_status_unconfirmed")
        )
        seal_unconfirmed = (
            (reason == "seal_unconfirmed" and result.get("footing_confirmed") is True)
            or (phase == "verify_seal" and reason == "time_budget" and result.get("sealed") == [True, False])
        )
        if result.get("mode") != "cover_pocket" or not (footing_unconfirmed or seal_unconfirmed):
            return result
        pocket, entry = result.get("pocket"), result.get("entry")
        filler = _clean_block_name(result.get("filler"))
        if not (_is_full_cover_block(filler) or filler.endswith("_stem")) or not all(
            isinstance(pair, (list, tuple)) and len(pair) == 2
            and all(isinstance(cell, (list, tuple)) and len(cell) == 3 and all(type(v) is int for v in cell) for cell in pair)
            for pair in (pocket, entry)
        ):
            return result
        foot_x, foot_y, foot_z = pocket[0]
        entry_x, entry_y, entry_z = entry[0]
        if (
            tuple(pocket[1]) != (foot_x, foot_y + 1, foot_z) or tuple(entry[1]) != (entry_x, entry_y + 1, entry_z)
            or entry_y != foot_y or abs(entry_x - foot_x) + abs(entry_z - foot_z) != 1
        ):
            return result

        def in_pocket(status: dict[str, Any]) -> bool:
            pos, health = status.get("pos"), status.get("health")
            return bool(
                before.get("dimension") and isinstance(pos, (list, tuple)) and len(pos) >= 3
                and all(type(v) in (int, float) and math.isfinite(v) for v in pos[:3])
                and isinstance(health, (float, int)) and health > 0 and not status.get("submerged")
                and self._on_same_footing({**before, "pos": pos}, status)
                and (math.floor(pos[0]), math.floor(pos[1] + 0.05), math.floor(pos[2])) == (foot_x, foot_y, foot_z)
            )

        if not in_pocket(after):
            return result
        self.invalidate_block_cache()
        try:
            seal_complete = all(self._get_block_name(*cell, strict=True, deadline=deadline - 0.25) == filler for cell in entry)
        except _TerrainProbeExpired:
            seal_complete = False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return result
        confirmed = self._safe_status(timeout_s=min(0.25, remaining))
        if _respawned_since(before, confirmed):
            return {**result, "ok": False, "respawned": True, "requires_replan": True}
        if not seal_complete or time.monotonic() >= deadline or not in_pocket(confirmed) or not self._on_same_footing(after, confirmed):
            return result
        receipt = {key: value for key, value in result.items() if key not in {"reason", "phase", "error"}}
        return {
            **receipt, "ok": True, "requires_replan": False, "partial": False, "pos_after": confirmed["pos"],
            "sealed": [True, True], "footing_confirmed": True,
            ("seal_confirmed_after_recheck" if seal_unconfirmed else "footing_confirmed_after_timeout"): True,
        }


    def _fallback_short_retreat(
        self, before: dict[str, Any], threat: Sequence[float] | None, yaw: float, *,
        distance: float, allowed: bool, deadline: float | None, seal: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Use a bounded downhill-capable route when normal retreat probes fail."""
        origin = before["pos"]
        failed = {"ok": False, "mode": "flee", "reason": "no_safe_retreat",
                  "moved_dist": 0.0, "pos_after": origin, **({"seal": seal} if seal else {})}
        if (not allowed or distance <= 8 or threat is None or before.get("on_ground") is not True
                or any(before.get(k) for k in ("in_water", "in_lava", "submerged"))):
            return failed
        end = min(deadline, time.monotonic() + 1.5) if deadline is not None else time.monotonic() + 1.5
        for length in (6.0, 4.0):
            for angle in (0, 35, -35, 70, -70):
                heading = yaw + math.radians(angle)
                try:
                    route = self.probe_retreat(origin, heading, length, allow_step_down=True, deadline=end)
                except _TerrainProbeExpired:
                    return failed
                if route is None:
                    continue
                ux, uz = yaw_to_unit_xz(heading)
                goal = [origin[0] + ux * length, route[0], origin[2] + uz * length]
                if math.dist(goal, threat[:3]) <= math.dist(origin[:3], threat[:3]):
                    continue
                current = self._safe_status(timeout_s=0.25)
                if not self._on_same_footing(before, current) or current.get("busy"):
                    return {**failed, "reason": "retreat_position_changed", "pos_after": current.get("pos")}
                try:
                    self.bot.call("move_to", {"x": goal[0], "y": goal[1], "z": goal[2], "range": 1.0,
                                              "timeout": 2200, "stop_on": ["death"]}, timeout_s=2.7)
                except (ApiError, httpx.HTTPError):
                    self._best_effort_stop(timeout_s=0.2)
                after = self._safe_status({"ready": False})
                changed = _respawned_since(before, after)
                point = after.get("pos")
                moved = math.hypot(point[0] - origin[0], point[2] - origin[2]) if point and not changed else 0.0
                self.invalidate_block_cache()
                safe = bool(not changed and after.get("ready") is True and after.get("on_ground") is True
                            and not any(after.get(k) for k in ("in_water", "in_lava", "submerged"))
                            and point and self.has_safe_footing(point))
                ok = bool(safe and moved >= 1.5 and math.dist(point[:3], threat[:3]) > math.dist(origin[:3], threat[:3]))
                return {**failed, "ok": ok, "mode": "respawned" if changed else "flee",
                        "reason": None if ok else "unsafe_landing" if not safe else "short_retreat_unconfirmed",
                        "pos_after": point, "moved_dist": round(moved, 2), "respawned": changed,
                        "short_retreat": length, **{k: after.get(k) for k in ("on_ground", "in_water", "in_lava")}}
        if str(before.get("dimension") or "").removeprefix("minecraft:") == "overworld" and float(origin[1]) >= 55.0:
            for angle in (0, 45, -45):
                heading = yaw + math.radians(angle)
                ux, uz = yaw_to_unit_xz(heading)
                gx, gz = origin[0] + ux * 6.0, origin[2] + uz * 6.0
                if not self._point_allowed(gx, gz, action="flee"):
                    continue
                if math.hypot(gx - threat[0], gz - threat[2]) <= math.hypot(origin[0] - threat[0], origin[2] - threat[2]):
                    continue
                foot_y = math.floor(float(origin[1]) + 0.05)
                ox, oz = math.floor(origin[0]), math.floor(origin[2])
                step_ok = True
                for step in (1.0, 2.0):
                    sx, sz = math.floor(origin[0] + ux * step), math.floor(origin[2] + uz * step)
                    body0 = self._get_block_name(sx, foot_y, sz)
                    head0 = self._get_block_name(sx, foot_y + 1, sz)
                    f_same = self._get_block_name(sx, foot_y - 1, sz)
                    f_down = self._get_block_name(sx, foot_y - 2, sz)
                    if body0 in HAZARD_BLOCK_TYPES or head0 in HAZARD_BLOCK_TYPES or not _is_passable(head0):
                        step_ok = False
                        break
                    if not _is_passable(body0):
                        head_up = self._get_block_name(sx, foot_y + 2, sz)
                        orig_up = self._get_block_name(ox, foot_y + 2, oz)
                        if not (_is_solid_ground(body0) and _is_passable(head_up) and head_up not in HAZARD_BLOCK_TYPES and _is_passable(orig_up)):
                            step_ok = False
                            break
                    elif not any(_is_solid_ground(blk) and blk not in HAZARD_BLOCK_TYPES for blk in (f_same, f_down)):
                        step_ok = False
                        break
                if not step_ok:
                    continue
                current = self._safe_status(timeout_s=0.25)
                if not self._on_same_footing(before, current) or current.get("busy"):
                    return {**failed, "reason": "retreat_position_changed", "pos_after": current.get("pos")}
                try:
                    self.bot.call("move_to", {"x": gx, "z": gz, "range": 1.5, "timeout": 1800,
                                              "allow_partial": True, "stop_on": ["death"]}, timeout_s=2.3)
                except (ApiError, httpx.HTTPError):
                    self._best_effort_stop(timeout_s=0.2)
                after = self._safe_status({"ready": False})
                changed = _respawned_since(before, after)
                point = after.get("pos")
                moved = math.hypot(point[0] - origin[0], point[2] - origin[2]) if point and not changed else 0.0
                self.invalidate_block_cache()
                safe = bool(not changed and after.get("ready") is True and after.get("on_ground") is True
                            and not any(after.get(k) for k in ("in_water", "in_lava", "submerged"))
                            and point and self.has_safe_footing(point))
                ok = bool(safe and moved >= 1.5 and math.dist(point[:3], threat[:3]) > math.dist(origin[:3], threat[:3]))
                return {**failed, "ok": ok, "mode": "respawned" if changed else "flee",
                        "reason": None if ok else "unsafe_landing" if not safe else "short_retreat_unconfirmed",
                        "pos_after": point, "moved_dist": round(moved, 2), "respawned": changed,
                        "short_retreat": 6.0, "astar_surface_retreat": True,
                        **{k: after.get(k) for k in ("on_ground", "in_water", "in_lava")}}
        return failed

    def flee_with_knockback_recheck(
        self, threat_pos: Sequence[float] | None, *, knockback_origin: dict[str, Any] | None,
        deadline: float, expected_target_id: int | None = None, **options: Any,
    ) -> dict[str, Any]:
        """Replan once when knockback settles after the first route was rejected before moving."""
        if knockback_origin and not any(knockback_origin.get(key) for key in ("in_water", "in_lava", "submerged")):
            options.setdefault("expected_life", (knockback_origin["dimension"], knockback_origin.get("last_death")))
        else:
            return self.flee(threat_pos, **options)
        retreat = self.flee(threat_pos, **options)
        point = retreat.get("pos_after")
        late_landing = (
            retreat.get("reason") == "unsafe_landing"
            and retreat.get("on_ground") is False and not (retreat.get("in_water") or retreat.get("in_lava"))
        )
        shifted_landing = knockback_origin.get("on_ground") is False and retreat.get("reason") == "retreat_position_changed"
        if (
            not (late_landing or shifted_landing) or retreat.get("before_movement") is not True
            or not knockback_origin.get("pos") or not point
            or retreat.get("moved_dist") != 0.0 or retreat.get("respawned")
            or math.dist(knockback_origin["pos"][:3], point[:3]) > 2.0
            or deadline - time.monotonic() < (1.25 if late_landing else 1.2)
        ):
            return retreat
        if late_landing:
            time.sleep(0.05)
        landing = self._safe_status(timeout_s=0.25)
        if _respawned_since(knockback_origin, landing):
            return {**retreat, "respawned": True, "requires_replan": True}
        health = landing.get("health")
        nearest = landing.get("nearest_hostile")
        if (
            not (isinstance(health, (int, float)) and health > 0) or landing.get("submerged")
            or not self._on_same_footing({**knockback_origin, "pos": point}, landing, max_shift=0.3 if late_landing else 0.2)
            or (expected_target_id is not None and (
                not isinstance(nearest, dict) or nearest.get("id") != expected_target_id or nearest.get("blocked_by_wall")
            ))
        ):
            return retreat

        options = {**options, "distance": min(8.0, float(options.get("distance", 14.0)))}
        retried = self.flee(
            threat_pos, **options, allow_shaft_seal=False, allow_second_leg=False,
            terrain_deadline=min(deadline - 0.65, time.monotonic() + 0.6),
        )
        return {**retried, "replanned_after_knockback": True, "retreat_replan_reason": retreat["reason"]}


    def powder_snow_contacts(self, status: dict[str, Any], *, deadline: float) -> set[tuple[int, int, int]]:
        x, y, z = map(float, status["pos"][:3])
        height = 1.5 if status.get("sneaking") else 1.8
        return {
            (bx, by, bz)
            for bx, bz in _hitbox_columns(x, z)
            for by in range(math.floor(y), math.ceil(y + height))
            if self._get_block_name(bx, by, bz, strict=True, deadline=deadline) == "powder_snow"
        }

    def escape_powder_snow(
        self, before: dict[str, Any], contact: set[tuple[int, int, int]], *, deadline: float,
        has_close_threat: Callable[[dict[str, Any]], bool],
    ) -> dict[str, Any]:
        origin = before["pos"]
        ox, oy, oz = origin[:3]
        probe_until = deadline - 1.6
        for dx, dz in CARDINAL_VECTORS.values():
            x, z = math.floor(ox) + dx + 0.5, math.floor(oz) + dz + 0.5
            yaw, _ = aim_yaw_pitch(origin, [x, oy, z])
            try:
                route = self.probe_retreat(
                    origin, yaw, math.hypot(x - ox, z - oz), deadline=probe_until,
                    short_climb=True, powder_snow_contact=contact,
                )
            except _TerrainProbeExpired:
                return {"ok": False, "reason": "snow_exit_terrain_unconfirmed"}
            if route is None:
                continue
            current = self._safe_status(timeout_s=0.2)
            if not self._on_same_footing(before, current) or current.get("submerged") or has_close_threat(current):
                return {"ok": False, "reason": "position_or_hazard_changed", "status_after": current}
            if time.monotonic() >= deadline - 1.4:
                return {"ok": False, "reason": "snow_exit_budget"}
            y, _ = route
            transport_uncertain = False
            try:
                self.bot.call(
                    "move_to", {"x": x, "y": y, "z": z, "range": 0.15, "timeout": 900, "stop_on": ["death"]},
                    timeout_s=1.0, allow_reauth=False,
                )
            except httpx.HTTPError:
                transport_uncertain = True
            except ApiError:
                pass
            landed = self._safe_status(timeout_s=0.2)
            if transport_uncertain and landed.get("busy") and landed.get("ready") is True and landed.get("alive") is True and all(
                landed.get(key) == before.get(key) for key in ("last_death", "dimension")
            ):
                self._best_effort_stop(stop_control=False, timeout_s=0.1)
                landed = self._safe_status(timeout_s=0.1)
            self.invalidate_block_cache()
            try:
                safe = (
                    self._on_same_footing({**before, "pos": [x, y, z]}, landed)
                    and not landed.get("submerged") and self.has_safe_footing(landed["pos"], deadline=deadline)
                    and not self.powder_snow_contacts(landed, deadline=deadline)
                )
            except _TerrainProbeExpired:
                safe = False
            return {
                "ok": bool(safe), "reason": "stepped_off" if safe else "snow_exit_unconfirmed",
                "attempted": True, "status_after": landed, "pos_after": landed.get("pos"),
            }
        return {"ok": False, "reason": "no_safe_snow_exit"}


    def _attack_once_in_place(
        self, target_id: int, weapon: str | None, *, action: str = "cornered_melee_strike",
        stop_on_hurt: bool = False, timeout_ms: int = 300,
    ) -> dict[str, Any]:
        try:
            result = self.bot.call(
                "attack",
                {
                    "entity_id": target_id, "max_hits": 1, "timeout": timeout_ms, "interval_ms": 100,
                    "stop_on": ["hurt", "death"] if stop_on_hurt else ["death"], "chase": False, "feedback": True,
                },
                timeout_s=max(0.9, timeout_ms / 1000 + 0.35),
                allow_reauth=False,
            )
        except ApiError as err:
            return {"action": action, "ok": False, "code": err.code}
        return {
            "action": action, "entity_id": target_id, "weapon": weapon,
            "ok": bool(result.get("killed") or attack_feedback_hits(result)), "killed": bool(result.get("killed")),
            **({"hit_log": result["hit_log"]} if isinstance(result.get("hit_log"), list) else {}),
        }

    def _follow_up_after_melee_kill(
        self, before: dict[str, Any], after: dict[str, Any], actions: list[dict[str, Any]], *, deadline: float,
    ) -> dict[str, Any]:
        """Use the remaining combat budget for one melee hit against a confirmed survivor."""
        if not actions or actions[-1].get("action") != "melee_attack" or actions[-1].get("killed") is not True:
            return after
        nearest, held, health = after.get("nearest_hostile"), after.get("held"), after.get("health")
        if (
            time.monotonic() + 2.0 >= deadline
            or not isinstance(nearest, dict) or not isinstance(held, dict)
            or not isinstance(health, (int, float)) or health < 14.0
            or after.get("blocking") or after.get("submerged")
            or not self._on_same_footing({**before, "pos": after.get("pos")}, after)
        ):
            return after
        target_id, distance = nearest.get("id"), nearest.get("dist")
        name, weapon = _clean_block_name(nearest.get("name")), _clean_block_name(held.get("name"))
        reach = 1.8
        if (
            type(target_id) is not int or target_id == actions[-1].get("entity_id")
            or name not in LONE_COUNTERKILL_MOBS or weapon not in MELEE_WEAPON_ORDER
            or not isinstance(distance, (int, float)) or not 0 <= distance <= reach
        ):
            return after
        try:
            scan = self.bot.call("get_entities", {"radius": 8, "types": ["hostile"]}, timeout_s=0.35, allow_reauth=False)
        except (ApiError, httpx.HTTPError):
            return after
        if not isinstance(scan, dict) or scan.get("partial") or scan.get("truncated") or scan.get("complete") is False:
            return after
        entities = scan.get("entities")
        if not isinstance(entities, list) or any(not isinstance(entity, dict) for entity in entities):
            return after
        live = [entity for entity in entities if entity.get("alive") is not False]
        if len(live) != 1 or live[0].get("id") != target_id or live[0].get("blocked_by_wall") is not False:
            return after
        point = live[0].get("pos")
        if (
            _clean_block_name(live[0].get("name")) != name or not isinstance(point, (list, tuple)) or len(point) < 3
            or not all(type(coord) in (int, float) and math.isfinite(coord) for coord in point[:3])
        ):
            return after
        current = self._safe_status({**after, "ready": False}, timeout_s=0.25)
        nearest = current.get("nearest_hostile")
        distance = nearest.get("dist") if isinstance(nearest, dict) else None
        # Allow the held weapon to recover from the swing that just killed the first mob.
        strike_timeout_ms = 850 if weapon.endswith("_sword") else 1350
        if (
            time.monotonic() + strike_timeout_ms / 1000 + 0.75 >= deadline or not self._on_same_footing(after, current)
            or current.get("health") != health or current.get("held") != held
            or current.get("blocking") or current.get("submerged")
            or not isinstance(nearest, dict) or nearest.get("id") != target_id or nearest.get("blocked_by_wall") is True
            or not isinstance(distance, (int, float)) or not 0 <= distance <= reach
            or math.dist(current["pos"][:3], point[:3]) > reach
        ):
            return current
        actions.append(self._attack_once_in_place(
            target_id, weapon, action="followup_melee_attack", stop_on_hurt=True, timeout_ms=strike_timeout_ms,
        ))
        return self._safe_status({**current, "ready": False}, timeout_s=0.25)

    def _cornered_zombie_weapon(self, status: dict[str, Any], target_id: int) -> str | None:
        held = status.get("held")
        distance = status["nearest_hostile"].get("dist")
        weapon = _clean_block_name(held.get("name")) if isinstance(held, dict) else ""
        if (
            weapon not in MELEE_WEAPON_ORDER or str(status.get("dimension") or "").removeprefix("minecraft:") != "overworld"
            or not self._on_same_footing(status, status) or status.get("blocking") or status.get("submerged")
            or not isinstance(distance, (int, float)) or not 0 <= distance <= self.CORNERED_ZOMBIE_REACH
        ):
            return None
        try:
            entities = self.bot.call("get_entities", {"radius": 6, "types": ["hostile"]}, timeout_s=0.3, allow_reauth=False).get("entities")
        except (ApiError, httpx.HTTPError):
            return None
        if not isinstance(entities, list) or len(entities) != 1 or not isinstance(entities[0], dict):
            return None
        enemy = entities[0]
        point = enemy.get("pos")
        if (
            enemy.get("id") != target_id or _clean_block_name(enemy.get("name")) != "zombie" or enemy.get("alive") is False
            or enemy.get("blocked_by_wall") is not False or not isinstance(point, (list, tuple)) or len(point) < 3
            or not all(type(coord) in (int, float) and math.isfinite(coord) for coord in point[:3])
        ):
            return None
        current = self._safe_status(timeout_s=0.25)
        nearest = current.get("nearest_hostile")
        health = current.get("health")
        if (
            self._on_same_footing(status, current) and not current.get("blocking") and not current.get("submerged")
            and isinstance(health, (int, float)) and 0 < health <= 6.0
            and current.get("held") == held and isinstance(nearest, dict) and nearest.get("id") == target_id
            and nearest.get("blocked_by_wall") is not True and isinstance(nearest.get("dist"), (int, float))
            and 0 <= nearest["dist"] <= self.CORNERED_ZOMBIE_REACH
            and math.dist(current["pos"][:3], point[:3]) <= self.CORNERED_ZOMBIE_REACH
        ):
            return weapon
        return None


    def surface_from_water(self, status: dict[str, Any]) -> dict[str, Any]:
        if self._water_escape is not None:
            return self._water_escape(status)
        if self.skills is not None and hasattr(self.skills, "escape_water"):
            return self.skills.escape_water()
        try:
            self.bot.call("control", {"jump": True, "forward": True, "ms": 950, "stop_on": ["death"]})
        except ApiError as err:
            return {"ok": False, "code": err.code}
        return {"ok": True}


    def invalidate_block_cache(self) -> None:
        self._block_cache.clear()
        self._hazard_cache = None


"""Desperate subcortical counterattack & danger-clearance loop when retreat fails or fails to shake pursuit."""

from __future__ import annotations

import math
import time
from typing import Any

_SEAL_BLOCKS: tuple[str, ...] = (
    "cobblestone", "cobbled_deepslate", "dirt", "netherrack", "stone", "oak_planks", "spruce_planks",
)

DESPERATE_RETREAT_FAIL_REASONS: frozenset[str] = frozenset(
    {"no_safe_retreat", "unsafe_landing", "retreat_position_changed", "interrupted", "stalled", "time_budget"}
)
DESPERATE_EXCLUDED_MOBS: frozenset[str] = frozenset(
    {"", "creeper", "enderman", "zombified_piglin"}
)
DESPERATE_RANGED_MOBS: frozenset[str] = frozenset({"skeleton", "stray", "bogged"})
DESPERATE_MAX_DIST: float = 6.0
DESPERATE_NO_SHIELD_RANGED_MAX_DIST: float = 10.0
DESPERATE_STALLED_FLEE_DIST: float = 1.5
CLEARANCE_DANGER_DIST: float = 6.0
CREEPER_CLEARANCE_DANGER_DIST: float = 8.0
CLEARANCE_SAFE_DIST: float = 10.0
CLEARANCE_MAX_ROUNDS: int = 3
CREEPER_FLEE_MAX_ROUNDS: int = 3
CLEARANCE_BUDGET_S: float = 10.0
CLEARANCE_LOW_HP_BUNKER: float = 8.0


def should_trigger_desperate_counterattack(
    *,
    cf_result: dict[str, Any] | None,
    threat_name: str,
    threat_id: int | None,
    threat_dist: float | None,
    has_melee_weapon: bool,
    has_shield: bool,
    hp_val: float | int | None,
    controller_available: bool = True,
    in_water: bool = False,
    in_lava: bool = False,
    on_ground: bool = True,
    post_flee_still_close: bool = False,
) -> bool:
    """Return True when fleeing failed, barely moved (<1.5m), or failed to shake a close melee pursuer."""
    if not controller_available or not isinstance(cf_result, dict):
        return False
    if cf_result.get("respawned"):
        return False
    moved = cf_result.get("moved_dist")
    stalled_flee = (
        cf_result.get("mode") == "flee"
        and isinstance(moved, (int, float))
        and float(moved) < DESPERATE_STALLED_FLEE_DIST
    )
    if cf_result.get("ok"):
        if not stalled_flee and not post_flee_still_close:
            return False
    else:
        if cf_result.get("reason") not in DESPERATE_RETREAT_FAIL_REASONS and not post_flee_still_close:
            return False
        if isinstance(moved, (int, float)) and float(moved) >= DESPERATE_STALLED_FLEE_DIST and not post_flee_still_close:
            return False
    if in_water or in_lava:
        return False
    norm_name = str(threat_name or "").removeprefix("minecraft:").strip().lower()
    if norm_name in DESPERATE_EXCLUDED_MOBS or not isinstance(threat_id, int):
        return False
    if norm_name in DESPERATE_RANGED_MOBS:
        # Without a shield and with retreat blocked, rushing a close skeleton with a sword beats standing as a pincushion!
        if has_shield or not has_melee_weapon:
            return False
        if not isinstance(threat_dist, (int, float)) or not (0.0 <= float(threat_dist) <= DESPERATE_NO_SHIELD_RANGED_MAX_DIST):
            return False
    else:
        max_dist = CLEARANCE_DANGER_DIST if post_flee_still_close else DESPERATE_MAX_DIST
        if not isinstance(threat_dist, (int, float)) or not (0.0 <= float(threat_dist) <= max_dist):
            return False
    if not (has_melee_weapon or has_shield):
        return False
    if not isinstance(hp_val, (int, float)) or float(hp_val) <= 0.0:
        return False
    return True


def _extract_unblocked_melee_threat(status: dict[str, Any] | None, *, has_shield: bool = True) -> tuple[str, int, float, Any] | None:
    """Return (name, entity_id, dist, pos) if status has an unblocked close hostile (or <=10m skeleton when shieldless)."""
    if not isinstance(status, dict):
        return None
    if status.get("alive") is False or status.get("ready") is False:
        return None
    if status.get("in_water") or status.get("in_lava"):
        return None
    nh = status.get("nearest_hostile")
    if not isinstance(nh, dict) or nh.get("blocked_by_wall"):
        return None
    name = str(nh.get("name") or nh.get("type") or "").removeprefix("minecraft:").strip().lower()
    eid = nh.get("id")
    dist = nh.get("distance")
    if name in DESPERATE_EXCLUDED_MOBS or not isinstance(eid, int):
        return None
    max_d = DESPERATE_NO_SHIELD_RANGED_MAX_DIST if (not has_shield and name in DESPERATE_RANGED_MOBS) else CLEARANCE_DANGER_DIST
    if not isinstance(dist, (int, float)) or not (0.0 <= float(dist) <= max_d):
        return None
    return name, eid, float(dist), nh.get("pos")


def _safe_live_status(guardian: Any) -> dict[str, Any] | None:
    env = getattr(guardian, "combat_env", None)
    fn = getattr(env, "_safe_status", None)
    if callable(fn):
        try:
            st = fn(timeout_s=0.6)
            return st if isinstance(st, dict) else None
        except Exception:
            return None
    return None


def build_desperate_combat_trigger(
    *,
    status: dict[str, Any],
    threat_name: str,
    threat_id: int,
    threat_dist: float,
    threat_pos: Any = None,
) -> dict[str, Any]:
    """Build a ThreatTrigger dict for `_run_subcortical_combat`."""
    trigger: dict[str, Any] = {
        "source": "desperate_flee_fallback",
        "primary_type": str(threat_name or "").removeprefix("minecraft:"),
        "primary_entity_id": int(threat_id),
        "distance": float(threat_dist),
        "observed_life": (status.get("dimension"), status.get("last_death")),
    }
    if threat_pos is not None:
        trigger["primary_pos"] = threat_pos
    return trigger


def _extract_unblocked_creeper(status: dict[str, Any] | None) -> tuple[int, float, Any] | None:
    """Return (entity_id, dist, pos) if status has an unblocked creeper within danger distance."""
    if not isinstance(status, dict):
        return None
    if status.get("alive") is False or status.get("ready") is False:
        return None
    if status.get("in_lava"):
        return None
    nh = status.get("nearest_hostile")
    if not isinstance(nh, dict) or nh.get("blocked_by_wall"):
        return None
    name = str(nh.get("name") or nh.get("type") or "").removeprefix("minecraft:").strip().lower()
    eid = nh.get("id")
    dist = nh.get("distance")
    if name != "creeper" or not isinstance(eid, int):
        return None
    if not isinstance(dist, (int, float)) or not (0.0 <= float(dist) <= CREEPER_CLEARANCE_DANGER_DIST):
        return None
    return eid, float(dist), nh.get("pos")


def _maybe_run_creeper_flee_clearance(
    guardian: Any,
    *,
    status: dict[str, Any],
    cf_result: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Keep fleeing in 0-LLM subcortex if a creeper approaches again within <=8m after a flee."""
    if not isinstance(cf_result, dict) or cf_result.get("respawned"):
        return None
    if cf_result.get("mode") != "flee":
        return None
    live = _safe_live_status(guardian)
    creeper = _extract_unblocked_creeper(live)
    if live is None or creeper is None:
        return None
    env = getattr(guardian, "combat_env", None)
    step_fn = getattr(env, "step_away_from_melee", None)
    if not callable(step_fn):
        return None

    def _run_creeper_flee_loop() -> dict[str, Any]:
        deadline = time.monotonic() + 8.0
        cur_st = live
        c_id, c_dist, c_pos = creeper
        last_res: dict[str, Any] = {"ok": False, "mode": "creeper_flee_clearance"}
        rounds = 0
        for _ in range(CREEPER_FLEE_MAX_ROUNDS):
            rounds += 1
            if c_pos is None:
                find_fn = getattr(guardian, "_find_hostile_position", None)
                if callable(find_fn):
                    c_pos = find_fn(c_id, "creeper", timeout_s=0.6)
            if not c_pos:
                break
            step_deadline = min(deadline, time.monotonic() + 2.2)
            res = step_fn(cur_st, c_pos, deadline=step_deadline, target_id=c_id)
            last_res = res if isinstance(res, dict) else {"ok": bool(res)}
            if time.monotonic() >= deadline - 1.0:
                break
            nxt = _safe_live_status(guardian)
            if nxt is None or nxt.get("last_death") != status.get("last_death") or nxt.get("dimension") != status.get("dimension"):
                break
            nxt_creeper = _extract_unblocked_creeper(nxt)
            if nxt_creeper is None:
                break
            cur_st = nxt
            c_id, c_dist, c_pos = nxt_creeper
        return {**last_res, "mode": "creeper_flee_clearance", "clearance_rounds": rounds, "last_creeper_dist": round(c_dist, 2)}

    return guardian._action("creeper_flee_clearance", _run_creeper_flee_loop)


def should_cancel_generation_for_incident(
    incident: dict[str, Any],
    *,
    consecutive_cancelled: int = 0,
) -> bool:
    """Tiered subcortex-vs-brain tradeoff: only abort in-flight LLM thinking on plan-invalidating incidents."""
    inc_reasons = set(incident.get("reasons") or ())
    critical_reasons = {"death_or_connection_changed", "in_lava", "water_float", "water_avoid_cooldown"}
    if not inc_reasons or inc_reasons <= {"needs_food", "hot_floor"}:
        return False
    if inc_reasons == {"pre_hurt_melee"}:
        acts = incident.get("actions") or []
        st_after = incident.get("status_after") or incident.get("status") or {}
        hp_after = st_after.get("health")
        if (
            acts
            and all(a.get("ok") for a in acts)
            and any(a.get("action") == "subcortical_combat" for a in acts)
            and isinstance(hp_after, (int, float))
            and float(hp_after) >= 14.0
        ):
            return False
    if consecutive_cancelled >= 2 and not (inc_reasons & critical_reasons):
        return False
    return True


def _maybe_seal_tunnel_pinch(
    guardian: Any, status: dict[str, Any], *, has_shield: bool = False, hp_val: float | int | None = None
) -> dict[str, Any] | None:
    """When pinched from opposite sides, full-seal rear threat in tunnels or pillar up 2 blocks vs melee swarm."""
    bot = getattr(guardian, "bot", None)
    env = getattr(guardian, "combat_env", None)
    pos = status.get("pos")
    if bot is None or env is None or not hasattr(env, "fortify_position") or not isinstance(pos, (list, tuple)) or len(pos) < 3:
        return None
    try:
        ents = bot.call("get_entities", {"radius": 10, "hostile_only": True}, timeout_s=0.6)
        rows = (ents.get("entities") if isinstance(ents, dict) else ents) or []
    except Exception:
        return None
    vecs: list[tuple[str, float, float, float, list[float]]] = []
    px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
    for e in rows:
        if not isinstance(e, dict):
            continue
        ep = e.get("pos")
        if not isinstance(ep, (list, tuple)) or len(ep) < 3 or abs(float(ep[1]) - py) > 2.5:
            continue
        dx, dz = float(ep[0]) - px, float(ep[2]) - pz
        d = math.hypot(dx, dz)
        if 0.6 <= d <= 10.0:
            nm = str(e.get("name") or e.get("type") or "").removeprefix("minecraft:").lower()
            vecs.append((nm, d, dx / d, dz / d, [float(ep[0]), float(ep[1]), float(ep[2])]))
    if len(vecs) < 2:
        return None
    all_ground_melee = all(
        v[0] not in DESPERATE_RANGED_MOBS and v[0] not in {"creeper", "spider", "cave_spider", "ghast", "blaze", "witch"}
        for v in vecs
    )
    low_or_unshielded = (not has_shield) or (isinstance(hp_val, (int, float)) and float(hp_val) <= 10.0)
    if all_ground_melee and low_or_unshielded:
        try:
            pres = env.fortify_position(mode="pillar", height=2)
            if isinstance(pres, dict) and pres.get("ok") and int(pres.get("placed") or 0) >= 2:
                return {"sealed": True, "mode": "pillar", "placed": pres.get("placed")}
        except Exception:
            pass
    pinched = any(
        vecs[i][2] * vecs[j][2] + vecs[i][3] * vecs[j][3] <= -0.5
        for i in range(len(vecs)) for j in range(i + 1, len(vecs))
    )
    if not pinched:
        return None
    # Tunnel pinch: full-seal the ranged/creeper or farther flanker side.
    target = max(vecs, key=lambda v: (1 if (v[0] in DESPERATE_RANGED_MOBS or v[0] == "creeper") else 0, v[1]))
    try:
        sres = env.fortify_position(mode="full_seal", threat_pos=target[4])
        if isinstance(sres, dict) and sres.get("ok"):
            return {"sealed": True, "mode": "full_seal", "placed": sres.get("placed"), "sealed_threat": target[0]}
    except Exception:
        pass
    return None


def maybe_run_desperate_counterattack(
    guardian: Any,
    *,
    status: dict[str, Any],
    cf_result: dict[str, Any] | None,
    threat_name: str,
    threat_id: int | None,
    threat_dist: float | None,
    threat_pos: Any,
    has_melee_weapon: bool,
    has_shield: bool,
    hp_val: float | int | None,
) -> dict[str, Any] | None:
    """Run a bounded subcortical counterattack/clearance loop until threat is cleared or safe."""
    creeper_flee = _maybe_run_creeper_flee_clearance(guardian, status=status, cf_result=cf_result)
    if creeper_flee is not None:
        return creeper_flee
    slot = getattr(guardian, "combat_slot", None)
    controller_available = getattr(slot, "controller", None) is not None
    cur_status = status
    cur_name, cur_id, cur_dist, cur_pos = threat_name, threat_id, threat_dist, threat_pos
    post_flee_still_close = False

    # Re-check live status after any failed combat_or_flee or any flee: if pursuer is still <= 6m unblocked, take over on beat 1!
    if isinstance(cf_result, dict) and (not cf_result.get("ok") or cf_result.get("mode") == "flee") and not cf_result.get("respawned"):
        live = _safe_live_status(guardian)
        if live is not None:
            if (
                live.get("alive") is False
                or live.get("ready") is False
                or live.get("last_death") != status.get("last_death")
                or live.get("dimension") != status.get("dimension")
                or live.get("in_water")
                or live.get("in_lava")
            ):
                return None
            cur_status = live
            hp_val = live.get("health", hp_val)
            live_threat = _extract_unblocked_melee_threat(live, has_shield=has_shield)
            if live_threat is not None:
                cur_name, cur_id, cur_dist, cur_pos = live_threat
                post_flee_still_close = True
    cur_nh = cur_status.get("nearest_hostile")
    if isinstance(cur_nh, dict) and cur_nh.get("blocked_by_wall"):
        return None

    if not should_trigger_desperate_counterattack(
        cf_result=cf_result,
        threat_name=cur_name,
        threat_id=cur_id,
        threat_dist=cur_dist,
        has_melee_weapon=has_melee_weapon,
        has_shield=has_shield,
        hp_val=hp_val,
        controller_available=controller_available,
        in_water=bool(cur_status.get("in_water")),
        in_lava=bool(cur_status.get("in_lava")),
        on_ground=cur_status.get("on_ground") is not False,
        post_flee_still_close=post_flee_still_close,
    ):
        return None
    assert cur_id is not None and cur_dist is not None

    def _run_clearance_loop() -> dict[str, Any]:
        deadline = time.monotonic() + CLEARANCE_BUDGET_S
        t_status, t_name, t_id, t_dist, t_pos = cur_status, cur_name, int(cur_id), float(cur_dist), cur_pos
        last_res: dict[str, Any] = {}
        seal_info = _maybe_seal_tunnel_pinch(guardian, t_status, has_shield=has_shield, hp_val=hp_val)
        if seal_info and seal_info.get("mode") == "pillar":
            # Safely 2 blocks above ground melee swarm: eat if hurt and do NOT jump back down!
            eat_fn = getattr(guardian, "_try_eat_food", None)
            inv_fn = getattr(getattr(guardian, "bot", None), "inventory", None)
            live_top = _safe_live_status(guardian) or t_status
            top_hp = live_top.get("health")
            if callable(eat_fn) and callable(inv_fn) and isinstance(top_hp, (int, float)) and float(top_hp) < 18.0:
                try:
                    from mc_agent.harness.guardian._base import SAFE_FOOD_PRIORITY
                    inv_raw = inv_fn()
                    bag = {str(r.get("name") or "").removeprefix("minecraft:"): int(r.get("count") or 0) for r in (inv_raw.get("items") or []) if isinstance(r, dict)}
                    food_item = next((f for f in SAFE_FOOD_PRIORITY if bag.get(f, 0) > 0), None)
                    if food_item:
                        eat_fn(food_item, live_top)
                except Exception:
                    pass
            return {"ok": True, "mode": "pillar_escape", "tunnel_seal": seal_info, "clearance_rounds": 0}
        rounds = 0
        for _ in range(CLEARANCE_MAX_ROUNDS):
            rounds += 1
            trigger = build_desperate_combat_trigger(
                status=t_status,
                threat_name=t_name,
                threat_id=t_id,
                threat_dist=t_dist,
                threat_pos=t_pos,
            )
            res = guardian._run_subcortical_combat(trigger)
            last_res = res if isinstance(res, dict) else {"ok": bool(res)}
            if time.monotonic() >= deadline - 1.5:
                break
            nxt = _safe_live_status(guardian)
            if nxt is None or nxt.get("last_death") != status.get("last_death") or nxt.get("dimension") != status.get("dimension"):
                break
            nxt_threat = _extract_unblocked_melee_threat(nxt)
            if nxt_threat is None:
                break
            nxt_hp = nxt.get("health")
            if isinstance(nxt_hp, (int, float)) and float(nxt_hp) <= CLEARANCE_LOW_HP_BUNKER:
                bunker_fn = getattr(guardian, "_try_emergency_bunker", None)
                b_res = bunker_fn(nxt, budget_s=2.5) if callable(bunker_fn) else None
                if isinstance(b_res, dict) and b_res.get("ok"):
                    eat_fn = getattr(guardian, "_try_eat_food", None)
                    inv_fn = getattr(getattr(guardian, "bot", None), "inventory", None)
                    if callable(eat_fn) and callable(inv_fn):
                        try:
                            from mc_agent.harness.guardian._base import SAFE_FOOD_PRIORITY
                            inv_raw = inv_fn()
                            bag = {str(r.get("name") or "").removeprefix("minecraft:"): int(r.get("count") or 0) for r in (inv_raw.get("items") or []) if isinstance(r, dict)}
                            food_item = next((f for f in SAFE_FOOD_PRIORITY if bag.get(f, 0) > 0), None)
                            if food_item:
                                eat_fn(food_item, _safe_live_status(guardian) or nxt)
                        except Exception:
                            pass
                break
            t_status = nxt
            t_name, t_id, t_dist, t_pos = nxt_threat
        out = {**last_res, "clearance_rounds": rounds}
        if seal_info:
            out["tunnel_seal"] = seal_info
        return out

    return guardian._action("desperate_subcortical_combat", _run_clearance_loop)

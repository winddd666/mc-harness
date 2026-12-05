"""Wait for the death-loop window only inside a currently verified shelter."""

from __future__ import annotations

from copy import copy
import math
import time
from typing import TYPE_CHECKING, Any, Callable

import httpx

from mc_agent.errors import ApiError
from ._base import _SkillBudgetSession, _SkillDeadline, _cached_block_name, assess_hostile_occlusion, inspect_local_enclosure

if TYPE_CHECKING:
    from ..library import MacroSkills


def _checked_status(session: _SkillBudgetSession, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    status = session.call("status", method="GET", timeout_s=0.5)
    if status.get("alive") is False or (previous is not None and any(
        status.get(key) != previous.get(key) for key in ("last_death", "dimension")
    )):
        raise ApiError("shelter_life_changed", "掩体所在的生命状态或维度已变化。")
    pos, health = status.get("pos"), status.get("health")
    if (status.get("alive") is not True or status.get("ready") is not True
            or not isinstance(health, (int, float)) or not math.isfinite(health) or health <= 0
            or not isinstance(pos, (list, tuple)) or len(pos) < 3
            or not all(isinstance(n, (int, float)) and math.isfinite(n) for n in pos[:3])):
        raise ApiError("shelter_status_unconfirmed", "未能确认存活、位置和血量。")
    return status


def _grounded_in_cell(status: dict[str, Any], cell: tuple[int, ...]) -> bool:
    x, y, z = status["pos"][:3]
    bx, by, bz = cell
    return (
        status.get("on_ground") is True and not (status.get("in_water") or status.get("in_lava"))
        and bx + 0.3 <= x <= bx + 0.7 and bz + 0.3 <= z <= bz + 0.7 and by - 0.2 <= y <= by + 0.2
    )


def _survey_shelter(session: _SkillBudgetSession, status: dict[str, Any]) -> tuple[str, str | None]:
    from ..combat_env import _is_full_cover_block

    cell = tuple(map(math.floor, status["pos"][:3]))
    if not _grounded_in_cell(status, cell):
        return "unknown", "shelter_footing_unconfirmed"
    cache: dict[tuple[int, int, int], str] = {}
    enclosure = inspect_local_enclosure(session, status["pos"], block_cache=cache)
    structure = enclosure["structure"]
    if not enclosure["complete"]:
        return structure, "shelter_geometry_unconfirmed"
    if structure != "sealed_bunker" or enclosure["ceiling_dy"] != 2:
        return structure, "shelter_not_sealed"

    bx, by, bz = cell
    shell = [(bx, by - 1, bz), (bx, by + 2, bz)]
    shell.extend((bx + dx, by + dy, bz + dz) for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)) for dy in (0, 1))
    if not all(_is_full_cover_block(_cached_block_name(session, x, y, z, cache)) for x, y, z in shell):
        return structure, "shelter_not_sealed"

    nearest = status.get("nearest_hostile")
    distance = nearest.get("dist") if isinstance(nearest, dict) else None
    if isinstance(distance, (int, float)) and distance > 10:
        nearest = None
    threat = assess_hostile_occlusion(session, status["pos"], radius=10, fallback_nearest=nearest, block_cache=cache)
    if threat["unoccluded"]:
        return structure, "shelter_hostile_exposed"
    if not threat["complete"]:
        return structure, "shelter_threat_unconfirmed"
    return structure, None


def _verify_still_sheltered(session: _SkillBudgetSession, previous: dict[str, Any], cell: tuple[int, ...]) -> dict[str, Any]:
    status = _checked_status(session, previous)
    if status["health"] < previous["health"]:
        raise ApiError("hurt_during_shelter_wait", "掩体等待中血量下降。")
    if not _grounded_in_cell(status, cell):
        raise ApiError("left_shelter", "已离开上次确认的掩体站位。")
    return status


def _check_bunker_life(bunker: dict[str, Any]) -> None:
    if bunker.get("life_unavailable") or bunker.get("respawned") or bunker.get("error") == "dead":
        raise ApiError("shelter_life_changed", "掩体施工时生命状态已变化。")


def emergency_death_loop_shelter(
    skills: MacroSkills, *, hold_until_mono: float, stop_check: Callable[[], bool] | None,
) -> dict[str, Any]:
    prep_budget = min(12.0, max(0.0, hold_until_mono - time.monotonic()))
    prep = _SkillBudgetSession(skills.bot, prep_budget, single_attempt=True)
    scoped = copy(skills)
    scoped.bot = prep
    bunker = {}
    flee = None
    held_at = None
    reason = None
    try:
        status = _checked_status(prep)
        structure, reason = _survey_shelter(prep, status)
        bunker = {"ok": reason is None, "already_sheltered": reason is None, "structure": structure}
        if reason in {"shelter_not_sealed", "shelter_footing_unconfirmed"}:
            scoped.descend_canopy()
            status = _checked_status(prep, status)
            nearest = status.get("nearest_hostile")
            hostile_close = isinstance(nearest, dict) and isinstance(nearest.get("dist"), (int, float)) and float(nearest["dist"]) <= 8.0
            if hostile_close:
                flee = scoped.flee_hostiles(distance=20.0, urgent=True)
                status = _checked_status(prep, status)
            bunker = scoped.dig_safety_bunker(urgent=True)
            _check_bunker_life(bunker)
            status = _checked_status(prep, status)
            if not bunker.get("ok"):
                if not hostile_close:
                    flee = scoped.flee_hostiles(distance=20.0, urgent=True)
                    status = _checked_status(prep, status)
                bunker = scoped.dig_safety_bunker(urgent=True)
                _check_bunker_life(bunker)
                status = _checked_status(prep, status)
            if bunker.get("ok"):
                _, reason = _survey_shelter(prep, status)

        if reason is None:
            cell = tuple(map(math.floor, status["pos"][:3]))
            status = _verify_still_sheltered(prep, status, cell)
            held_at = time.monotonic()
            deadline = min(hold_until_mono, held_at + 55.0)
            next_survey = held_at + 2.0
            while time.monotonic() < deadline:
                if stop_check is not None and stop_check():
                    raise KeyboardInterrupt("防死亡循环掩体驻留期间收到停止信号")
                time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
                check = _SkillBudgetSession(skills.bot, 2.0, single_attempt=True)
                status = _verify_still_sheltered(check, status, cell)
                now = time.monotonic()
                if now >= next_survey or now >= deadline:
                    _, reason = _survey_shelter(check, status)
                    if reason is not None:
                        break
                    status = _verify_still_sheltered(check, status, cell)
                    next_survey = now + 2.0
    except ApiError as exc:
        reason = exc.code
    except (_SkillDeadline, httpx.HTTPError):
        prep.stop_pending()
        reason = "shelter_unconfirmed"

    sheltered = reason is None
    held_s = round(time.monotonic() - held_at, 2) if held_at is not None else 0.0
    return {
        "ok": sheltered, "sheltered": sheltered, "held_s": held_s, "bunker": bunker, "flee": flee,
        **({"requires_replan": True, "reason": reason} if reason is not None else {}),
    }

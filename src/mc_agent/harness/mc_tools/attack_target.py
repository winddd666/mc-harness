"""Revalidate obstructed melee targets before dispatching an attack."""

from __future__ import annotations

import json
import math
import time
from typing import Any

import httpx

from mc_agent.errors import ApiError
from mc_agent.skills.macro._base import _SkillBudgetSession, _SkillDeadline, ray_wall_blocker


def _position(raw: Any) -> tuple[float, float, float] | None:
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        x, y, z = raw[:3]
        if all(type(value) in (int, float) and math.isfinite(value) for value in (x, y, z)):
            return x, y, z
    return None


def _blocked_target_error(entity_id: int, blocker: dict[str, Any], **details: Any) -> dict[str, Any]:
    return {
        "code": "target_blocked_by_wall", "entity_id": entity_id, "blocking_block": blocker,
        "message": "攻击前复查发现目标隔着实心方块。请从安全的通道接近，或选择附近可达的目标。",
        **details,
    }


def _check_attack_target(tools: Any, entity_id: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    with tools._state_lock:
        seen = tools._entity_observations.get(entity_id) or {}
        seen_at = tools._entity_observed_mono
        observed_context = seen_at is not None or tools._status_hostile_id == entity_id
        current_dimension = tools._entity_observed_dimension == tools._last_dimension
    if str(seen.get("name") or "").removeprefix("minecraft:").lower() == "zombified_piglin":
        return {
            "code": "unsafe_zombified_piglin_attack",
            "entity_id": entity_id,
            "message": "严禁主动攻击中立的僵尸猪灵(zombified_piglin)，打一只会拉全图仇恨致死！请立即忽略它并继续原路径。",
        }, None
    distance = seen.get("dist")
    if str(seen.get("name") or "").removeprefix("minecraft:").lower() == "zombified_piglin":
        return {
            "code": "unsafe_zombified_piglin_attack",
            "entity_id": entity_id,
            "message": "严禁主动攻击中立的僵尸猪灵(zombified_piglin)，打一只会拉全图仇恨致死！请立即忽略它并继续原路径。",
        }, None
    wall_hint = seen.get("blocked_by_wall") is True or (
        seen.get("type") == "hostile" and isinstance(distance, (int, float)) and distance > 4.5
    )
    fresh = (seen_at is not None and time.monotonic() - seen_at <= 3.0 and current_dimension
             and isinstance(distance, (int, float)) and distance <= 32.0)
    if fresh and not wall_hint:
        return None, None
    if not observed_context:
        try:
            near = tools.bot.call("get_entities", {"radius": 16}, timeout_s=1.5).get("entities") or []
            t0 = next((ent for ent in near if isinstance(ent, dict) and ent.get("id") == entity_id), None)
            if t0 and str(t0.get("name") or "").removeprefix("minecraft:").lower() == "zombified_piglin":
                return {
                    "code": "unsafe_zombified_piglin_attack",
                    "entity_id": entity_id,
                    "message": "严禁主动攻击中立的僵尸猪灵(zombified_piglin)，打一只会拉全图仇恨致死！请立即忽略它并继续原路径。",
                }, None
        except Exception:
            pass
        return None, None
    session = _SkillBudgetSession(tools.bot, 2.5, single_attempt=True)
    try:
        live = session.call("get_entities", {"radius": 64}, timeout_s=2.0).get("entities") or []
        target = next((ent for ent in live if isinstance(ent, dict) and ent.get("id") == entity_id), None)
        if target is None or (isinstance(target.get("dist"), (int, float)) and target["dist"] > 32.0):
            return {
                "code": "target_out_of_reach" if target else "target_not_visible", "entity_id": entity_id,
                "dist": target.get("dist") if target else None,
                "message": "目标仍超出近战追击范围。请确认安全路线并靠近，或换附近目标。" if target else
                f"实体 {entity_id} 已不可见。请重新调 mc_get_entities 获取最新 id 和位置。",
            }, None
        if str(target.get("name") or "").removeprefix("minecraft:").lower() == "zombified_piglin":
            return {
                "code": "unsafe_zombified_piglin_attack",
                "entity_id": entity_id,
                "message": "严禁主动攻击中立的僵尸猪灵(zombified_piglin)，打一只会拉全图仇恨致死！请立即忽略它并继续原路径。",
            }, None
        destination = _position(target.get("pos"))
        if destination is None or not (wall_hint or target.get("type") == "hostile" or target.get("blocked_by_wall") is True):
            return None, None
        status = session.status()
        origin = _position(status.get("pos"))
        if origin is None or not status.get("dimension") or status.get("alive") is False or status.get("ready") is False:
            return None, None
        blocker = ray_wall_blocker(session, origin, destination)
        if blocker is None:
            return None, None
        after = session.status()
    except (ApiError, _SkillDeadline, httpx.HTTPError):
        return None, None
    if (after.get("alive") is False or after.get("ready") is False
            or any(after.get(key) != status.get(key) for key in ("dimension", "last_death"))):
        return {"code": "target_context_changed", "entity_id": entity_id,
                "message": "检查目标期间生命或维度发生变化。请重新观察附近实体。"}, None
    confirmed_origin = _position(after.get("pos"))
    if confirmed_origin is None or math.dist(origin, confirmed_origin) > 0.35:
        return None, None
    vertical_gap = abs(origin[1] - destination[1])
    if vertical_gap > 3.0:
        return _blocked_target_error(entity_id, blocker, vertical_gap=round(vertical_gap, 2)), None
    return None, blocker


def _attack_with_wall_budget(tools: Any, payload: dict[str, Any], blocker: dict[str, Any] | None) -> str:
    if blocker is None:
        return tools._call_json("attack", payload)
    payload = {**payload, "timeout": min(3000, payload["timeout"])}
    session = _SkillBudgetSession(tools.bot, payload["timeout"] / 1000 + 2.0, single_attempt=True)
    try:
        return tools._call_json("attack", payload, session=session)
    except (_SkillDeadline, httpx.TimeoutException):
        stopped = session.stop_pending()
        return json.dumps({
            "ok": False, "requires_replan": True, "stop_confirmed": stopped,
            "error": _blocked_target_error(payload["entity_id"], blocker, attack_deadline_hit=True),
        }, ensure_ascii=False)

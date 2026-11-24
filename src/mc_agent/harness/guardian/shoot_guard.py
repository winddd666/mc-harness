"""Verify entity shooting lanes without replacing the server's trajectory solver."""

from __future__ import annotations

import json
import math
import time
from typing import Any, Callable

import httpx

from mc_agent.errors import ApiError
from mc_agent.harness.guardian._base import _GuardSession, _RecoveryBudgetExceeded
from mc_agent.skills.combat_env import CombatEnv, _TerrainProbeExpired, _is_full_cover_block, shot_release_confirmed

_BLOCKED_SHOT = "shoot_target_occluded"
_CHANGED_SHOT_LIFE = "shoot_life_changed"


def _finite_point(value: Any) -> bool:
    return isinstance(value, (list, tuple)) and len(value) >= 3 and all(
        type(coord) in (int, float) and math.isfinite(coord) for coord in value[:3]
    )


def _solid_lane_block(blocker: dict[str, Any] | None) -> bool:
    if not blocker:
        return False
    name = blocker["name"]
    return name in {"grass_block", "bedrock"} or _is_full_cover_block(name)


def _same_solid_column(first: dict[str, Any] | None, second: dict[str, Any] | None) -> bool:
    if not _solid_lane_block(first) or not _solid_lane_block(second):
        return False
    x, y, z = first["pos"]
    other_x, other_y, other_z = second["pos"]
    return x == other_x and z == other_z and abs(y - other_y) <= 1


class _ShootGuardMixin:
    def _run_guarded_shoot(self, invoke_fn: Callable[[], str]) -> str:
        try:
            with self._intercept_bot_calls(enable_creeper_watcher=False, check_shoot_lane=True):
                raw = invoke_fn()
        except ApiError as error:
            if error.code not in {_BLOCKED_SHOT, _CHANGED_SHOT_LIFE}:
                raise
            raw = json.dumps({
                "ok": False, "error": {"code": error.code, "message": error.message, **error.context},
            }, ensure_ascii=False)
        return self._confirm_shoot_feedback(raw)

    def _guarded_shoot_call(
        self, call: Callable[..., dict[str, Any]], path: str, body: dict[str, Any] | None, **kwargs: Any,
    ) -> dict[str, Any]:
        entity_id = body.get("entity_id") if isinstance(body, dict) else None
        if type(entity_id) is not int:
            return call(path, body, **kwargs)

        sight = self._observe_shoot_lane(call, entity_id)
        if sight.get("blocker"):
            raise ApiError(
                _BLOCKED_SHOT, "目标的射线被实心方块挡住，请换到有支撑且能看见目标的射位。",
                context={"entity_id": entity_id, **sight},
            )
        try:
            return call(path, body, **kwargs)
        except ApiError as error:
            if error.code == "out_of_range":
                for key, value in sight.items():
                    error.context.setdefault(key, value)
                error.context.setdefault(
                    "recovery_hint", "服务端未找到可用弹道。先复查目标，再调整射位距离或高度。",
                )
            raise

    def _observe_shoot_lane(self, call: Callable[..., dict[str, Any]], entity_id: int) -> dict[str, Any]:
        deadline = time.monotonic() + 0.9
        session = _GuardSession(self.raw_bot, self.bot.checkpoint, deadline=deadline, call_override=call)

        def read_target() -> dict[str, Any] | None:
            entities = session.call("get_entities", {"radius": 64}, timeout_s=0.28).get("entities")
            if not isinstance(entities, list):
                return None
            return next((
                entity for entity in entities if isinstance(entity, dict) and entity.get("id") == entity_id
                and entity.get("alive") is not False and _finite_point(entity.get("pos"))
            ), None)

        try:
            before = session.call("status", method="GET", timeout_s=0.26)
            start = before.get("pos")
            if not (
                _finite_point(start) and before.get("dimension") and before.get("ready") is True
                and before.get("alive") is not False
            ):
                return {}
            target = read_target()
            if target is None:
                return {}
            end = target["pos"]
            height = target.get("height")
            if type(height) not in (float, int) or not math.isfinite(height) or height <= 0:
                height = 1.8
            env = CombatEnv(session, geofence=self.geofence)
            lower = env.has_los(start, end, src_eye=1.52, dst_height=height * 0.3, deadline=deadline)
            upper = env.has_los(start, end, src_eye=1.52, dst_height=height * 0.82, deadline=deadline)
            low_block, high_block = lower.get("blocker"), upper.get("blocker")
            blocked = _same_solid_column(low_block, high_block)
            stable_target = True
            if blocked:  # A moving target can clear the wall while the lane is being sampled.
                live_target = read_target()
                stable_target = live_target is not None and math.dist(end[:3], live_target["pos"][:3]) <= 0.35
                if stable_target:
                    for block_pos in {tuple(low_block["pos"]), tuple(high_block["pos"])}:
                        current = session.call("get_block", {"pos": list(block_pos)}, timeout_s=0.22)
                        name = str(current.get("name") or current.get("block") or "").removeprefix("minecraft:")
                        if not _solid_lane_block({"name": name}):
                            blocked = False
                            break
            after = session.call("status", method="GET", timeout_s=0.22)
        except (ApiError, httpx.HTTPError, _RecoveryBudgetExceeded, _TerrainProbeExpired):
            return {}

        if (
            after.get("alive") is False
            or (after.get("last_death") is not None and after["last_death"] != before.get("last_death"))
            or (after.get("dimension") and after["dimension"] != before["dimension"])
        ):
            raise ApiError(
                _CHANGED_SHOT_LIFE, "核验射线期间角色状态已变化，请重新观察后选择目标。",
                context={"entity_id": entity_id},
            )
        if (
            not stable_target or not self._same_life(before, after) or not _finite_point(after.get("pos"))
            or math.dist(start[:3], after["pos"][:3]) > 0.35
        ):
            return {}
        sight = "partial"
        if blocked:
            sight = "blocked"
        elif lower.get("clear") and upper.get("clear"):
            sight = "clear"
        return {
            "shot_target_distance": round(math.dist(start[:3], end[:3]), 2),
            "shot_line_of_sight": sight,
            **({"blocker": {"name": low_block["name"], "pos": low_block["pos"]}} if blocked else {}),
        }

    def _confirm_shoot_feedback(self, raw: str) -> str:
        try:
            receipt = json.loads(raw)
        except (TypeError, ValueError):
            return raw
        if not isinstance(receipt, dict):
            return raw
        if receipt.get("ok") is not True:
            error = receipt.get("error")
            if isinstance(error, dict) and error.get("code") in {_BLOCKED_SHOT, _CHANGED_SHOT_LIFE, "out_of_range"}:
                receipt["requires_replan"] = True
                return json.dumps(receipt, ensure_ascii=False)
            return raw
        shot = receipt.get("result")
        if not isinstance(shot, dict) or "fired" not in shot or shot_release_confirmed(shot):
            return raw
        message = "未确认射出投射物或耗用弹药，请复查武器、弹药和当前射位。"
        try:
            status = self.bot.call("status", method="GET", timeout_s=0.35, allow_reauth=False)
        except (ApiError, httpx.HTTPError):
            status = {}
        if isinstance(status, dict) and status.get("blocking") is True:
            message += "当前仍在举盾，先确认实体掩护，在掩护内解除举盾后再试。"
        receipt.update(ok=False, requires_replan=True, error={"code": "shoot_unconfirmed", "message": message})
        return json.dumps(receipt, ensure_ascii=False)

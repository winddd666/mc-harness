"""Verify entity shooting lanes without replacing the server's trajectory solver."""

from __future__ import annotations

import json
import math
import time
from typing import Any, Callable

import httpx

from mc_agent.errors import ApiError
from mc_agent.harness.guardian._base import _GuardSession, _RecoveryBudgetExceeded
from mc_agent.skills.combat_env import CombatEnv, _TerrainProbeExpired, _is_full_cover_block, shot_release_confirmed, aim_yaw_pitch, yaw_to_unit_xz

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
        observed_life = sight.pop("_observed_life", None)
        if sight.get("blocker"):
            error = ApiError(
                _BLOCKED_SHOT, "目标的射线被实心方块挡住，请换到有支撑且能看见目标的射位。",
                context={"entity_id": entity_id, **sight},
            )
        else:
            try:
                return call(path, body, **kwargs)
            except ApiError as exc:
                if exc.code != "out_of_range":
                    raise
                error = exc
                for key, value in sight.items():
                    error.context.setdefault(key, value)
                error.context.setdefault(
                    "recovery_hint", "服务端未找到可用弹道。先复查目标，再调整射位距离或高度。",
                )
        # Only retry explicit pre-release failures. Never fire again on ambiguous
        # transport errors or shoot_unconfirmed (the first arrow may exist).
        if self._reposition_for_shot(call, entity_id, sight, blocked=error.code == _BLOCKED_SHOT, observed_life=observed_life):
            return call(path, body, **kwargs)
        raise error

    def _reposition_for_shot(
        self, call: Callable[..., dict[str, Any]], entity_id: int, sight: dict[str, Any], *, blocked: bool, observed_life: Any = None,
    ) -> bool:
        """Choose one verified dry, supported shooting position, then recheck the live target."""
        if not sight or not isinstance(sight.get("shot_target_distance"), (int, float)):
            return False
        deadline = time.monotonic() + 4.0
        session = _GuardSession(self.raw_bot, self.bot.checkpoint, deadline=deadline, call_override=call)
        env = CombatEnv(session, geofence=self.geofence)

        def target_position() -> list[float] | None:
            entities = session.call("get_entities", {"radius": 64}, timeout_s=0.35).get("entities") or []
            return next((e["pos"] for e in entities if isinstance(e, dict) and e.get("id") == entity_id
                         and e.get("alive") is not False and _finite_point(e.get("pos"))), None)

        def grounded(status: dict[str, Any]) -> bool:
            return bool(status.get("ready") is True and status.get("alive") is not False
                        and status.get("on_ground") is True and _finite_point(status.get("pos"))
                        and not any(status.get(k) for k in ("busy", "in_water", "in_lava", "submerged")))

        try:
            before = session.status()
            target = target_position()
            if not grounded(before) or target is None or (observed_life is not None and observed_life != (before.get("dimension"), before.get("last_death"))):
                return False
            pos = before["pos"]
            # Do not chase a target off a cliff or into melee range.
            if abs(pos[1] - target[1]) > 5 or not env.has_safe_footing(pos, deadline=deadline):
                return False
            yaw, _ = aim_yaw_pitch(pos, target)
            horizontal = math.hypot(target[0] - pos[0], target[2] - pos[2])
            approaches = [(yaw + angle, min(8.0, horizontal - 5.0))
                          for angle in (0.0, math.pi / 4, -math.pi / 4)] if horizontal > 7.0 else []
            sides = [(yaw + angle, length) for length in (3.0, 5.0)
                     for angle in (math.pi / 2, -math.pi / 2)]
            for heading, length in (sides + approaches if blocked else approaches + sides):
                if deadline - time.monotonic() < 1.5:
                    return False
                route = env.probe_retreat(pos, heading, length, deadline=min(deadline - 1.4, time.monotonic() + 0.65))
                if route is None:
                    continue
                ux, uz = yaw_to_unit_xz(heading)
                goal = [pos[0] + ux * length, route[0], pos[2] + uz * length]
                if math.dist(goal, target) < 4.5:
                    continue
                if not env.has_los(goal, target, deadline=deadline - 1.3).get("clear"):
                    continue
                current = session.status()
                if not grounded(current) or not self._same_life(before, current) or math.dist(pos, current["pos"]) > 0.35:
                    return False
                session.call("move_to", {
                    "x": goal[0], "y": goal[1], "z": goal[2], "range": 0.5,
                    "timeout": 2200, "stop_on": ["hurt", "death"],
                }, timeout_s=2.7)
                after = session.status()
                if not grounded(after) or not self._same_life(before, after) or math.dist(pos, after["pos"]) < 0.75:
                    return False
                env.invalidate_block_cache()
                live = target_position()
                if live is None or math.dist(after["pos"], live) < 4.0:
                    return False
                return bool(env.has_safe_footing(after["pos"], deadline=deadline)
                            and env.has_los(after["pos"], live, deadline=deadline).get("clear"))
        except (ApiError, httpx.HTTPError, _RecoveryBudgetExceeded, _TerrainProbeExpired):
            return False
        return False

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
            "_observed_life": (after.get("dimension"), after.get("last_death")),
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

import json
import threading
import time
from types import SimpleNamespace

import pytest

from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.skills.library import MacroSkills


@pytest.mark.parametrize(("scene", "allowed", "expected_risk"), [
    ("same_bank", True, None),
    ("seven_bubbles", True, None),
    ("legacy_air", True, None),
    ("six_bubbles", False, "low_oxygen"),
    ("unknown_air", False, "sustained_submersion"),
    ("fresh_hurt", False, "hurt"),
    ("fast_sink", False, "sustained_sinking"),
    ("other_bank", False, "sustained_submersion"),
    ("other_life", False, "sustained_submersion"),
    ("expired", False, "sustained_submersion"),
    ("first_attempt", False, "sustained_submersion"),
    ("mining", False, "sustained_submersion"),
])
def test_bug205_failed_shore_allows_local_unstick_until_real_water_danger(monkeypatch, scene, allowed, expected_risk):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    wet = [12816.7, 56.2, 12810.5]
    dry = [12817.5, 57, 12810.5]
    opening = [12816, 58, 12810]
    blocks = {tuple(opening): "stone", (12817, 56, 12810): "stone"}
    status = {
        "pos": wet, "health": 20, "oxygen": 19, "ready": True, "alive": True,
        "in_water": True, "submerged": True, "on_ground": False, "last_death": {"t": 1}, "dimension": "overworld",
    }
    shore_calls, writes, stops = [], [], []
    watch_samples = 0

    class TwoSampleEvent(threading.Event):
        def __init__(self):
            super().__init__()
            self.waits = 0

        def wait(self, timeout=None):
            self.waits += 1
            clock[0] += 1.0 + (timeout or 0)
            return self.is_set() or self.waits > 2

    class InlineWatcher:
        active = False

        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            InlineWatcher.active = True
            try:
                self.target()
            finally:
                InlineWatcher.active = False

        def join(self, **_kwargs):
            pass

    monkeypatch.setattr("mc_agent.harness.guardian.intercept.threading", SimpleNamespace(
        Event=TwoSampleEvent, Thread=InlineWatcher, Lock=threading.Lock, get_ident=threading.get_ident,
    ))

    class BasinBot:
        def status(self):
            return self.call("status", method="GET")

        def inventory(self):
            return self.call("inventory", method="GET")

        def call(self, action, body=None, **_kwargs):
            nonlocal watch_samples
            if action == "status":
                if InlineWatcher.active:
                    watch_samples += 1
                    if scene == "fresh_hurt" and watch_samples == 2:
                        status["health"] = 18
                    if scene == "six_bubbles" and watch_samples == 2:
                        status["oxygen"] = 6
                return dict(status)
            if action == "inventory":
                return {"items": [{"name": "iron_pickaxe", "count": 1}]}
            if action == "events":
                return {"events": []}
            if action == "get_block":
                name = blocks.get(tuple(body["pos"]), "air")
                return {"name": name, "diggable": name == "stone"}
            if action == "stop":
                stops.append(action)
                return {"released": True}
            if action == "dig":
                writes.append(body["pos"])
                assert blocks.pop(tuple(body["pos"])) == "stone"
                return {"dug": "stone"}
            if action == "control" and body.get("forward"):
                assert tuple(opening) not in blocks
                status.update(pos=dry, in_water=False, submerged=False, on_ground=True)
            return {"ok": True}

    bot = BasinBot()
    skills = MacroSkills(bot)
    guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None, skills=skills)
    guard.TOOL_WATER_SUBMERSION_GRACE_S = 1.2

    def stalled_shore(*_args, **_kwargs):
        shore_calls.append(status["pos"])
        return {"ok": False, "in_water": True, "pos_after": status["pos"], "actions": ["shore_lip_stalled"]}

    monkeypatch.setattr(guard.combat_env, "escape_deep_water_to_shore", stalled_shore)
    if scene != "first_attempt":
        first = guard.handle_preemption({
            "source": "tool_water_threat", "primary_type": "", "primary_entity_id": None, "distance": 999,
        }, interrupted_name="mc_skill_unstick")
        assert first["reflex_mode"] == "water_surface"
        assert shore_calls == [wet]
        shore_calls.clear()
    stops.clear()
    status.update(oxygen={"seven_bubbles": 7, "six_bubbles": 7, "legacy_air": 105, "unknown_air": None}.get(scene, 19))
    if scene == "same_bank":
        status["pos"] = [12816.3, 56.2, 12810.5]
    if scene == "legacy_air":
        status.pop("submerged")
    if scene == "other_bank":
        status["pos"] = [12822.7, 56.2, 12810.5]
    if scene == "other_life":
        status["last_death"] = {"t": 2}
    if scene == "expired":
        clock[0] += 31
    if scene == "fast_sink":
        status["velocity"] = [0, -1.3, 0]

    def invoke():
        if scene == "mining":
            return json.dumps(bot.call("dig", {"pos": opening, "collect": True}))
        return json.dumps(skills.unstick())

    tool = "mc_skill_mine_dfs" if scene == "mining" else "mc_skill_unstick"
    result = json.loads(guard.run_tool_with_reflex(tool, invoke))
    if allowed:
        assert writes == [opening] and not stops and not shore_calls
        assert result["ok"] is True and result["escaped_water"] is True and result["pos_after"] == dry
        assert result["dug"] == [{"pos": opening, "block": "stone"}]
    else:
        assert not writes and stops == ["stop"] and len(shore_calls) == 1
        assert result["stop_reason"] == "tool_water_threat" and result["water_risk"] == expected_risk

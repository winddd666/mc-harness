import math
import time

import pytest

from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard


class SurvivalBot:
    def __init__(self):
        self.status = {
            "pos": [0.5, 64, 0.5], "dimension": "overworld", "last_death": {"t": 1},
            "ready": True, "alive": True, "on_ground": True, "health": 9, "food": 20, "is_day": False,
            "in_water": False, "in_lava": False, "on_fire": False,
        }
        self.target = {"id": 47, "name": "zombie", "pos": [-1.5, 64, 0.5]}
        self.has_hostile = True
        self.scan_known = True
        self.shelter = "open"
        self.events = []
        self.scan_radii = []
        self.before_status = lambda: None

    def call(self, endpoint, body=None, **kwargs):
        if endpoint == "status":
            self.before_status()
            return dict(self.status)
        if endpoint == "events":
            return {"events": [row for row in self.events if row["seq"] > kwargs["params"]["since"]]}
        if endpoint == "get_entities":
            assert body["radius"] in (8, 16) and body["types"] == ["hostile"]
            self.scan_radii.append(body["radius"])
            if not self.scan_known:
                return {"entities": [], "partial": True}
            visible = self.has_hostile and math.dist(self.status["pos"], self.target["pos"]) <= body["radius"]
            return {"entities": [self.target] if visible else []}
        if endpoint == "get_block":
            x, y, z = body["pos"]
            wall = (x, z) in {(-1, 0), (1, 0), (0, 1), (0, -1)} and y in {64, 65}
            closed = self.shelter != "open" and (wall or (x, y, z) == (0, 66, 0))
            open_head = self.shelter == "open_head" and (x, y, z) == (-1, 65, 0)
            return {"name": "stone" if y < 64 or (closed and not open_head) else "air"}
        if endpoint == "inventory":
            return {"items": []}
        raise AssertionError(endpoint)


@pytest.fixture
def scene(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    bot = SurvivalBot()
    emitted = []
    guard = GenerationGuard(bot, EventSink(emitted.append), checkpoint=lambda: None)
    assert guard.wait_for_survival_handoff(interrupt_pending=lambda: False) is None
    return guard, bot, clock, emitted


def test_unarmed_guard_retreats_again_and_waits_for_new_damage_to_settle(monkeypatch, scene):
    guard, bot, clock, emitted = scene
    moves = []
    guard._incident(bot.status, ["fresh_hurt"], [{"result": {"mode": "flee"}}], [])

    def flee(threat_pos, **options):
        assert threat_pos == bot.target["pos"]
        assert options["expected_life"] == ("overworld", {"t": 1})
        assert clock[0] < 1004
        moves.append(clock[0])
        x = 9.5 if len(moves) == 2 else 3.5
        bot.status["pos"] = [x, 64, 0.5]
        return {"ok": True, "mode": "flee", "moved_dist": 3}

    def late_hit():
        if clock[0] >= 1003.5 and not bot.events:
            bot.status["health"] = 8
            bot.events.append({"seq": 1, "type": "hurt", "source": "arrow"})

    monkeypatch.setattr(guard.combat_env, "flee", flee)
    bot.before_status = late_hit
    handoff = guard.wait_for_survival_handoff(interrupt_pending=lambda: False)

    assert len(moves) == 2
    assert clock[0] == pytest.approx(1007.5)
    phases = [event["phase"] for event in emitted if event["type"] == "guardian.survival_phase"]
    assert phases == ["DISENGAGE", "STABILIZE", "NORMAL"]
    assert handoff["safe"] and handoff["reason"] == "safe"
    assert handoff["pos"] == [9.5, 64, 0.5] and handoff["health"] == 8
    assert handoff["nearby_hostile_count"] == 0 and handoff["night_unarmed"]
    assert handoff["last_exposed_hostiles"][0]["id"] == 47
    assert guard.wait_for_survival_handoff(interrupt_pending=lambda: False) is None


def test_engagement_reuses_combat_controller_then_settles(monkeypatch, scene):
    guard, bot, clock, emitted = scene
    bot.status.update(health=17, held={"name": "iron_axe"})
    guard._incident(bot.status, ["fresh_hurt"], [{"result": {"mode": "counter_kill"}}], [])
    calls = []

    def fight(trigger):
        calls.append(trigger["primary_entity_id"])
        bot.has_hostile = False
        return {"ok": True, "mode": "counter_killed"}

    monkeypatch.setattr(guard, "_run_subcortical_combat", fight)
    handoff = guard.wait_for_survival_handoff(interrupt_pending=lambda: False)

    assert calls == [47]
    assert clock[0] == pytest.approx(1004.0)
    assert handoff["safe"] and not handoff["night_unarmed"]
    phases = [event["phase"] for event in emitted if event["type"] == "guardian.survival_phase"]
    assert phases == ["ENGAGE", "STABILIZE", "NORMAL"]


@pytest.mark.parametrize("source", ["warning", "late_arrow", "sealed", "unlocated"])
def test_survival_handoff_checks_projectile_lanes_beyond_melee_clearance(monkeypatch, scene, source):
    guard, bot, clock, _ = scene
    bot.target = {"id": 42, "name": "pillager", "pos": [-7.9, 64, 0.5]}
    bot.shelter = "sealed" if source == "sealed" else "open"
    if source == "unlocated":
        bot.has_hostile = False
        bot.status["nearest_hostile"] = {"id": 42, "name": "pillager", "dist": 8.4}

    def late_arrow():
        if source == "late_arrow" and clock[0] >= 1002 and not bot.events:
            bot.events.append({"seq": 1, "type": "hurt", "source": "arrow"})

    moves = []

    def flee(threat_pos, **_options):
        assert threat_pos == bot.target["pos"]
        moves.append(clock[0])
        bot.status["pos"] = [9.5, 64, 0.5]
        return {"ok": True, "mode": "flee"}

    bot.before_status = late_arrow
    monkeypatch.setattr(guard.combat_env, "flee", flee)
    reason = "fresh_hurt" if source == "late_arrow" else "pre_hurt_ranged"
    guard._incident(bot.status, [reason], [], [])
    handoff = guard.wait_for_survival_handoff(interrupt_pending=lambda: False)

    assert bot.scan_radii[0] == (8 if source == "late_arrow" else 16)
    assert bot.scan_radii[-1] == 16
    assert handoff["safe"] is (source != "unlocated")
    if source == "unlocated":
        assert not moves and handoff["reason"] == "time_budget"
    elif source == "sealed":
        assert not moves and handoff["shelter"] == "sealed_bunker"
    else:
        assert moves == [pytest.approx(1002 if source == "late_arrow" else 1000)]
        assert handoff["last_exposed_hostiles"][0]["dist"] == pytest.approx(8.4)
    assert clock[0] == pytest.approx({"late_arrow": 1006, "unlocated": 1020}.get(source, 1004))


@pytest.mark.parametrize("new_life", [False, True])
def test_late_ranged_warning_updates_pending_survival_handoff(monkeypatch, scene, new_life):
    guard, bot, clock, _ = scene
    bot.target = {"id": 42, "name": "pillager", "pos": [-7.9, 64, 0.5]}
    guard._incident(bot.status, ["fresh_hurt"], [], [])
    clock[0] += 1
    if new_life:
        bot.status["last_death"] = {"t": 2}
    guard._incident(bot.status, ["pre_hurt_ranged"], [], [])
    moves = []

    def flee(threat_pos, **options):
        moves.append(threat_pos)
        assert options["expected_life"] == ("overworld", {"t": 1})
        return {"ok": False, "mode": "flee", "reason": "no_safe_retreat"}

    monkeypatch.setattr(guard.combat_env, "flee", flee)
    handoff = guard.wait_for_survival_handoff(interrupt_pending=lambda: False)

    assert handoff["safe"] is False
    if new_life:
        assert handoff["reason"] == "life_changed" and not bot.scan_radii and not moves
    else:
        assert handoff["reason"] == "time_budget"
        assert bot.scan_radii and set(bot.scan_radii) == {16}
        assert moves and all(pos == bot.target["pos"] for pos in moves)
    assert clock[0] == pytest.approx(1001 if new_life else 1020)


def test_survival_handoff_waits_for_confirmed_dry_shore(monkeypatch, scene):
    guard, bot, clock, _ = scene
    bot.status.update(in_water=True, submerged=True, on_ground=False)
    guard._incident(bot.status, ["water_float"], [], [])
    calls = []

    def escape(*_args, **options):
        assert options["expected_life"] == ("overworld", {"t": 1})
        calls.append("shore")
        bot.status.update(in_water=False, submerged=False, on_ground=True, pos=[9.5, 64, 0.5])
        return {"ok": True, "in_water": False}

    monkeypatch.setattr(guard.combat_env, "escape_deep_water_to_shore", escape)
    handoff = guard.wait_for_survival_handoff(interrupt_pending=lambda: False)
    assert calls == ["shore"]
    assert clock[0] == pytest.approx(1004.0)
    assert handoff["safe"] and handoff["pos"] == [9.5, 64, 0.5]


@pytest.mark.parametrize("shelter", ["sealed", "open_head"])
def test_survival_handoff_distinguishes_sealed_cover_from_open_attack_lane(monkeypatch, scene, shelter):
    guard, bot, clock, _ = scene
    bot.shelter = shelter
    guard._incident(bot.status, ["fresh_hurt"], [{"result": {"mode": "sealed_shaft"}}], [])
    calls = []

    def flee(*_args, **_options):
        calls.append("flee")
        return {"ok": False, "reason": "no_safe_retreat"}

    monkeypatch.setattr(guard.combat_env, "flee", flee)
    handoff = guard.wait_for_survival_handoff(interrupt_pending=lambda: False)
    assert bool(calls) is (shelter == "open_head")
    assert clock[0] == pytest.approx(1004.0 if shelter == "sealed" else 1020.0)
    assert handoff["safe"] is (shelter == "sealed")
    assert handoff["shelter"] == ("sealed_bunker" if shelter == "sealed" else "open")


@pytest.mark.parametrize(("change", "reason"), [
    ("unsafe_scan", "time_budget"), ("urgent", "urgent_input"), ("life", "life_changed"),
    ("still_wet", "time_budget"),
])
def test_survival_handoff_ends_at_hard_limit_or_new_input_without_claiming_safety(monkeypatch, scene, change, reason):
    guard, bot, clock, _ = scene
    guard._incident(bot.status, ["fresh_hurt"], [{"result": {"mode": "flee"}}], [])
    bot.has_hostile = False
    bot.scan_known = change != "unsafe_scan"
    calls = []
    if change == "life":
        bot.status["last_death"] = {"t": 2}
    if change == "still_wet":
        bot.status.update(in_water=True, submerged=True, on_ground=False)

    def water(*_args, **kwargs):
        assert kwargs["expected_life"] == ("overworld", {"t": 1})
        calls.append(clock[0])
        return {"ok": False, "in_water": True}

    monkeypatch.setattr(guard.combat_env, "escape_deep_water_to_shore", water)
    handoff = guard.wait_for_survival_handoff(interrupt_pending=lambda: change == "urgent" and clock[0] >= 1000.5)

    assert handoff["reason"] == reason and handoff["safe"] is False
    assert clock[0] == pytest.approx(1020 if reason == "time_budget" else 1000.5 if change == "urgent" else 1000)
    assert bool(calls) is (change == "still_wet")
    assert guard.wait_for_survival_handoff(interrupt_pending=lambda: False) is None

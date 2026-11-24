import json
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard
from mc_agent.harness.mc_tools import McToolset
from mc_agent.skills.combat_env import CombatControllerSlot, CombatEnv
from mc_agent.skills.mining_dfs import ShaftEdge, ShaftNode


@pytest.mark.parametrize("scene", ["no_threat", "stalled_fallback", "unknown_fallback", "not_ready", "unknown_position"])
def test_bug195_unsafe_second_leg_reports_the_last_observed_footing(monkeypatch, scene):
    origin = [-40969.5, 64, 18990.5]
    after_step = [-40969.5, 64, 18989.4]
    status = {
        "pos": origin, "dimension": "overworld", "last_death": {"t": 1},
        "ready": True, "alive": True, "health": 13.3, "on_ground": True,
        "in_water": False, "in_lava": False,
    }
    controls, fallbacks, events = [], [], []

    class FleeBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "control":
                controls.append(body)
                status["pos"] = after_step
                if scene == "not_ready":
                    status["ready"] = False
                if scene == "unknown_position":
                    status.pop("pos")
                if scene in {"stalled_fallback", "unknown_fallback"}:
                    status["nearest_hostile"] = {
                        "id": 42, "name": "zombie", "dist": 2.0, "pos": [-40969.5, 64, 18991.4],
                    }
                return {"ok": True}
            pytest.fail(f"Unexpected action while retreating: {action}")

    def probe(_env, start, _yaw, distance, **_options):
        return (64, False) if start == origin and distance == 1.65 else None

    def fallback(*_args, **_options):
        fallbacks.append(True)
        result = {"ok": False, "mode": "flee", "reason": "no_safe_retreat"}
        if scene == "stalled_fallback":
            result.update(pos_after=after_step, moved_dist=0.0, on_ground=True)
        return result

    monkeypatch.setattr(CombatEnv, "probe_retreat", probe)
    monkeypatch.setattr(CombatEnv, "has_safe_footing", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(CombatEnv, "flee", fallback)
    bot = FleeBot()
    guard = GenerationGuard(bot, EventSink(events.append), checkpoint=lambda: None)

    def retreat():
        pulse = {"forward": True, "sprint": True, "yaw": 0.0, "ms": 450, "stop_on": ["death"]}
        bot.call("control", pulse)
        return json.dumps(bot.call("control", pulse))

    result = json.loads(guard.run_tool_with_reflex("mc_skill_flee", retreat))
    assert result["ok"] is False and result["error"]["code"] == "unsafe_landing"
    control, = controls
    assert control["ms"] == 220 and control["sprint"] is False
    assert [e["type"] for e in events if e["type"].startswith("guardian.flee_")] == [
        "guardian.flee_exit_shortened", "guardian.flee_exit_blocked",
    ]
    assert fallbacks == ([True] if scene in {"stalled_fallback", "unknown_fallback"} else [])
    if scene in {"no_threat", "stalled_fallback"}:
        assert result["pos_after"] == after_step and result["on_ground"] is True
    else:
        assert "pos_after" not in result


class RetreatBot:
    def __init__(self):
        self.state = {
            "pos": [4.5, 72, 3619.5], "dimension": "overworld", "last_death": None,
            "ready": True, "alive": True, "on_ground": True, "health": 17.0,
        }
        self.writes = []

    def call(self, endpoint, body=None, **kwargs):
        if endpoint == "status":
            return self.status()
        self.writes.append(endpoint)
        if endpoint == "control":
            self.state["pos"] = [2.5, self.state["pos"][1], 3619.5]
        if endpoint == "move_to":
            self.state["pos"] = [body["x"], body["y"], body["z"]]
        return {"ok": True}

    def status(self):
        return dict(self.state)


@pytest.mark.parametrize("change", [{}, {"last_death": 8}, {"in_water": True}, {"in_lava": True}, {"on_ground": False}])
def test_second_retreat_leg_rechecks_the_actual_landing_after_probing(monkeypatch, change):
    bot = RetreatBot()
    env = CombatEnv(bot)

    def probe(origin, _yaw, _distance, **_options):
        if origin[0] == 2.5:
            bot.state.update(change)
        return 72, False

    monkeypatch.setattr(env, "probe_retreat", probe)
    result = env.flee([5.5, 72, 3619.5], expected_life=("overworld", None), allow_shaft_seal=False)

    assert bot.writes == (["look", "control"] if change else ["look", "control", "move_to"])
    if "last_death" in change:
        assert result["respawned"] and result["moved_dist"] == 0.0
    elif change:
        assert not result["ok"] and result["reason"] == "unsafe_landing"
        assert result["moved_dist"] == 2.0
    else:
        assert result["ok"] and result["moved_dist"] == 8.0


@pytest.mark.parametrize("landing", ["ground", "water", "new_life", "drifted", "still_airborne"])
def test_guarded_retreat_can_resume_after_a_bounded_landing_recheck(monkeypatch, landing):
    bot = RetreatBot()
    env = CombatEnv(bot)
    probed = False
    rechecks = 0
    snapshots = {
        "ground": {"pos": [4.5, 72, 3619.5], "on_ground": True},
        "water": {"in_water": True},
        "new_life": {"last_death": 9, "on_ground": True},
        "drifted": {"pos": [4.1, 72, 3619.5], "on_ground": True},
        "still_airborne": {},
    }

    def status():
        nonlocal rechecks
        if probed:
            rechecks += 1
            if rechecks == 2:
                bot.state.update(snapshots[landing])
        return dict(bot.state)

    def probe(_origin, _yaw, _distance, **_options):
        nonlocal probed
        probed = True
        bot.state.update(pos=[4.5, 72.2, 3619.5], on_ground=False)
        return 72, False

    monkeypatch.setattr(bot, "status", status)
    monkeypatch.setattr(env, "probe_retreat", probe)
    result = env.flee(
        [5.5, 72, 3619.5], expected_life=("overworld", None), allow_shaft_seal=False,
        wait_for_ground=True, allow_second_leg=False,
    )

    assert rechecks >= 2
    assert bot.writes == (["look", "control"] if landing == "ground" else [])
    if landing == "ground":
        assert result["ok"] and result["moved_dist"] == 2.0
    elif landing == "new_life":
        assert result["respawned"] and result["moved_dist"] == 0.0
    elif landing == "drifted":
        assert result["reason"] == "retreat_position_changed"
    else:
        assert result["reason"] == "unsafe_landing"
        assert result.get("in_water") is (True if landing == "water" else None)


@pytest.mark.parametrize("landing", ["dry", "shielded", "water", "new_life", "busy", "drifts_again", "blocked_route"])
def test_bug152_reprobes_the_first_retreat_from_the_confirmed_knockback_landing(monkeypatch, landing):
    bot = RetreatBot()
    airborne = {
        **bot.state, "on_ground": False, "health": 3.17, "blocking": landing == "shielded",
    }
    initial_ground = [4.5, 72, 3619.5]
    shifted_ground = [4.1, 71, 3619.5]
    bot.state.update(airborne, on_ground=True)
    probes = []

    def probe(origin, yaw, distance, **options):
        probes.append(origin)
        if origin == initial_ground:
            bot.state.update(pos=shifted_ground)
            if landing == "water":
                bot.state["in_water"] = True
            elif landing == "new_life":
                bot.state["last_death"] = {"t": 2}
            elif landing == "busy":
                bot.state["busy"] = "attack"
        elif landing == "drifts_again":
            bot.state["pos"] = [3.7, 71, 3619.5]
        elif landing == "blocked_route":
            return None
        return int(origin[1]), False

    guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
    guard._last_melee_hurt_at = time.monotonic()
    monkeypatch.setattr(guard.combat_env, "arena_snapshot", lambda *_args: {"enclosure": "surface"})
    monkeypatch.setattr(guard.combat_env, "probe_retreat", probe)

    result = guard._defend_or_flee(airborne, {"pos": [5.5, 72, 3619.5]}, {})

    if landing in {"dry", "shielded"}:
        assert probes == [initial_ground, shifted_ground]
        assert bot.writes == ["look", "control"]
        assert result["ok"] and result["replanned_after_knockback"]
        assert result["pos_after"][1] == shifted_ground[1]
    else:
        if landing == "blocked_route":
            assert probes[0] == initial_ground and probes[1:] and all(p == shifted_ground for p in probes[1:])
            assert result.get("reason") == "no_safe_retreat"
        else:
            assert probes == ([initial_ground, shifted_ground] if landing == "drifts_again" else [initial_ground])
        assert bot.writes == []
        assert not result["ok"]
        assert bool(result.get("respawned")) is (landing == "new_life")


@pytest.mark.parametrize("scene", [
    "late_ground", "knocked_after_probe", "water", "new_life", "still_airborne", "drop", "busy", "no_budget", "after_control",
])
def test_bug152_rechecks_ground_after_zero_progress_airborne_refusal(monkeypatch, scene):
    bot = RetreatBot()
    origin = [4.5, 72, 3619.5]
    airborne = [4.5, 72.2, 3619.5]
    settled = [4.6, 72, 3619.5]
    bot.state.update(health=7.1, in_water=False, in_lava=False, last_death={"t": 1})
    if scene not in {"knocked_after_probe", "after_control"}:
        bot.state.update(pos=airborne, on_ground=False)

    airborne_reads = 0
    probes = []
    landing = {
        "pos": settled, "on_ground": True,
        **{
            "water": {"in_water": True}, "new_life": {"last_death": {"t": 2}},
            "still_airborne": {"pos": airborne, "on_ground": False}, "drop": {"pos": [4.6, 71, 3619.5]},
            "busy": {"busy": "attack"},
        }.get(scene, {}),
    }

    def status():
        nonlocal airborne_reads
        if bot.state["on_ground"] is False:
            airborne_reads += 1
            if airborne_reads > (3 if scene == "knocked_after_probe" else 4):
                bot.state.update(landing)
        return dict(bot.state)

    def probe(origin, _yaw, _distance, **_options):
        probes.append(origin)
        if len(probes) == 1 and scene == "knocked_after_probe":
            bot.state.update(pos=airborne, on_ground=False)
        return 72, False

    call = bot.call

    def control_without_progress(endpoint, body=None, **kwargs):
        if endpoint == "control" and scene == "after_control":
            bot.writes.append(endpoint)
            bot.state.update(pos=airborne, on_ground=False)
            return {"ok": True}
        return call(endpoint, body, **kwargs)

    guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
    guard._last_melee_hurt_at = time.monotonic()
    before = dict(bot.state)
    monkeypatch.setattr(bot, "status", status)
    monkeypatch.setattr(bot, "call", control_without_progress)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.setattr(guard.combat_env, "arena_snapshot", lambda *_args: {"enclosure": "surface"})
    monkeypatch.setattr(guard.combat_env, "probe_retreat", probe)
    if scene == "no_budget":
        monkeypatch.setattr(guard, "COMBAT_RECOVERY_BUDGET_S", 1.0)

    result = guard._defend_or_flee(before, {"pos": [5.5, 72, 3619.5]}, {"stone_sword": 1})

    if scene in {"late_ground", "knocked_after_probe"}:
        assert result["ok"] and result["replanned_after_knockback"]
        assert result["moved_dist"] > 1.5
        assert probes == ([origin, settled] if scene == "knocked_after_probe" else [settled])
        assert bot.writes == ["look", "control"]
    else:
        assert result["reason"] == "unsafe_landing" and result["moved_dist"] == 0.0
        assert result.get("respawned", False) is (scene == "new_life")
        assert bot.writes == (["look", "control"] if scene == "after_control" else [])


@pytest.mark.parametrize("scene", [
    "ranged_landing", "melee_landing", "still_airborne", "new_life", "water", "changed_target", "distant_shooter",
])
def test_bug152_pre_hurt_retreat_reprobes_a_confirmed_late_landing(monkeypatch, scene):
    airborne, grounded = [4.5, 72.2, 3619.5], [4.6, 72, 3619.5]
    melee = scene == "melee_landing"
    distance = 6.5 if scene == "distant_shooter" else 1.4 if melee else 0.9
    primary = {
        "id": 82, "name": "zombie" if melee else "skeleton", "dist": distance,
        "pos": [airborne[0] + distance, 72, 3619.5], "blocked_by_wall": False,
    }
    bot = RetreatBot()
    bot.state.update(
        pos=airborne, on_ground=False, health=12 if melee else 17, in_water=False, in_lava=False,
        nearest_hostile=primary, held={"name": "wooden_sword"}, last_death={"t": 1},
    )
    original_call = bot.call
    landing_reads, probes = [], []

    def call(endpoint, body=None, **kwargs):
        if endpoint == "inventory":
            return {"items": [{"name": "wooden_sword", "count": 1}]}
        if endpoint == "get_entities":
            extra = [{"id": i, "name": "zombie", "dist": 4, "pos": [8, 72, 3619.5]} for i in (83, 84)] if melee else []
            return {"entities": [primary, *extra]}
        if endpoint == "control" and not (body or {}).get("forward"):
            return {"ok": True}
        if endpoint == "status" and kwargs.get("allow_reauth") is False and bot.state["on_ground"] is False:
            landing_reads.append(endpoint)
            if len(landing_reads) == 4 and scene != "still_airborne":
                bot.state.update(pos=grounded, on_ground=True)
                if scene == "new_life":
                    bot.state["last_death"] = {"t": 2}
                if scene == "water":
                    bot.state["in_water"] = True
                if scene == "changed_target":
                    bot.state["nearest_hostile"] = {**primary, "id": 83}
        return original_call(endpoint, body, **kwargs)

    def probe(origin, _yaw, _distance, **_options):
        probes.append(origin)
        return 72, False

    env = CombatEnv(bot)
    monkeypatch.setattr(bot, "call", call)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.setattr(env, "arena_snapshot", lambda *_args: {"enclosure": "surface"})
    monkeypatch.setattr(env, "probe_retreat", probe)

    outcome = CombatControllerSlot().handle(env, {
        "source": "pre_hurt_melee" if melee else "pre_hurt_ranged",
        "primary_type": primary["name"], "primary_entity_id": primary["id"],
        "primary_pos": primary["pos"], "distance": distance,
    })

    retreat, = [action for action in outcome["actions"] if action["action"] == "flee"]
    movements = [action for action in bot.writes if action in {"look", "control"}]
    if scene in {"ranged_landing", "melee_landing"}:
        assert retreat["ok"] and retreat["replanned_after_knockback"]
        assert retreat["retreat_replan_reason"] == "unsafe_landing"
        assert probes == [grounded] and movements == ["look", "control"]
    else:
        assert not retreat["ok"] and not probes and not movements
        assert bool(retreat.get("respawned")) is (scene == "new_life")
    assert len(landing_reads) == (3 if scene == "distant_shooter" else 4)


@pytest.mark.parametrize("during_probe", ["dry", "lava", "new_life"])
def test_bug026_default_nether_retreat_rechecks_footing_before_movement(monkeypatch, during_probe):
    brute = {"id": 44, "name": "piglin_brute", "dist": 2.5, "pos": [247.2, 35.5, 195.5]}
    start = [249.4, 35, 195.5]
    state = {
        "pos": start, "dimension": "the_nether", "last_death": None, "health": 18, "food": 20,
        "ready": True, "alive": True, "on_ground": True, "in_lava": False, "nearest_hostile": brute,
    }
    moves = []
    escapes = []
    writes_after_death = []

    class BastionBot:
        def call(self, endpoint, body=None, **_options):
            if endpoint == "status":
                return dict(state)
            if endpoint == "inventory":
                return {"items": []}
            if endpoint == "events":
                return {"events": []}
            if endpoint == "get_entities":
                return {"entities": [brute]}
            if state.get("last_death") and endpoint in {"control", "look", "posture", "move_to", "place", "dig", "attack"}:
                writes_after_death.append(endpoint)
            if endpoint == "control" and body.get("forward"):
                moves.append(endpoint)
                state["pos"] = [257.7, 35, 195.5]
            elif endpoint == "move_to":
                moves.append(endpoint)
            return {"ok": True}

    def probe(_origin, _yaw, _distance, **_options):
        if during_probe == "lava":
            state.update(pos=[249.5, 34.9, 195.5], in_lava=True, on_ground=False)
        if during_probe == "new_life":
            state.update(pos=[224.5, 64, 208.5], last_death={"t": 2})
        return 35, False

    def escape():
        escapes.append(state["pos"])
        state.update(pos=[249.5, 35, 195.5], in_lava=False, on_ground=True)
        return {"ok": True, "in_lava": False}

    guard = GenerationGuard(BastionBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    env = guard.combat_env
    monkeypatch.setattr(env, "has_los", lambda *_args: {"clear": True})
    monkeypatch.setattr(env, "arena_snapshot", lambda *_args: {"enclosure": "surface"})
    monkeypatch.setattr(env, "probe_retreat", probe)
    monkeypatch.setattr(env, "escape_lava", escape)

    incident = guard.poll()

    assert moves == (["control"] if during_probe == "dry" else [])
    assert escapes == ([[249.5, 34.9, 195.5]] if during_probe == "lava" else [])
    assert writes_after_death == []
    combat = incident["actions"][0]["result"]
    assert (combat["mode"] == "life_unavailable") is (during_probe == "new_life")


def test_w37_shaft_move_hurt_returns_replan_without_replaying_retreat():
    origin = [2.5, 30, 0.5]
    interrupted = [2.1, 30, 0.5]
    status = {
        "pos": origin, "dimension": "the_nether", "alive": True, "ready": True,
        "on_ground": True, "health": 19, "food": 20,
    }
    writes = []

    def handler(request):
        action = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if action == "status":
            result = status
        elif action == "get_block":
            result = {"name": "netherrack" if body["pos"][1] < 30 else "air"}
        elif action == "get_entities":
            result = {"entities": []}
        elif action == "events":
            result = {"events": [{"seq": 1, "type": "hurt", "source": "on_fire"}] if writes else []}
        elif action == "inventory":
            result = {"items": []}
        else:
            assert action == "move_to" and not writes
            assert body["range"] == 0.35 and body["stop_on"] == ["hurt", "death"]
            writes.append(action)
            status.update(pos=interrupted, health=18.33, on_fire=True)
            result = {"interrupted_by": "hurt", "pos": interrupted}
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        tools = McToolset(bot)
        engine = tools.skills.mining_dfs
        assert engine.run(action="status")["ok"]
        collar, lower = (1, 30, 0), (2, 30, 0)
        engine.nodes = {
            1: ShaftNode(1, "collar", collar, None, None, []),
            2: ShaftNode(2, "spine", lower, 1, ShaftEdge("spine_forward", "east", [collar, lower]), []),
        }
        engine.collar_node_id, engine.active_node_id = 1, 2
        guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)

        reply = guard.run_tool_with_reflex("mc_skill_flee", tools.mc_skill_flee)
        receipt = json.loads(reply)
        guard.stabilize_after_tools([reply])

        assert receipt["active_node_id"] == engine.active_node_id == 2

    assert receipt["ok"] is False and receipt["requires_replan"] is True
    assert receipt["mode"] == "retreat_shaft" and receipt["interrupted_by"] == receipt["stop_reason"] == "hurt"
    assert receipt["pos_before"] == origin and receipt["pos_after"] == interrupted
    assert receipt["hops"] == 0 and writes == ["move_to"]

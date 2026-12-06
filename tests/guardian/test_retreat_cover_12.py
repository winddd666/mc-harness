from tests.guardian._common import *  # noqa: F401,F403


@pytest.mark.parametrize("scene", ["cliff", "level", "missing_position", "known_zombie"])
def test_w28_armed_retreat_from_skeleton_verifies_the_terrain(scene):
    from mc_agent.skills.combat_env import yaw_to_unit_xz

    origin = [587816.8, 86.0, 660646.0]
    shooter = {"id": 3038402, "name": "skeleton", "dist": 2.2, "pos": [587814.6, 86, 660646.0], "blocked_by_wall": False}
    zombie = {**shooter, "id": 3038403, "name": "zombie"}
    attacker = zombie if scene == "known_zombie" else shooter
    nearest = {key: value for key, value in shooter.items() if key != "pos" or scene != "missing_position"}
    status = {
        "pos": origin, "health": 13.4, "food": 20, "dimension": "overworld", "yaw": 0.0,
        "on_ground": True, "ready": True, "alive": True, "is_day": True, "nearest_hostile": nearest,
    }
    commands = []

    class RidgeBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                record = {"seq": 1, "type": "hurt", "source": "mob_attack", "source_entity": attacker if scene != "missing_position" else nearest}
                return {"events": [] if kwargs["params"]["since"] else [record]}
            if action == "inventory":
                return {"items": [{"name": "stone_sword", "count": 1}], "offhand": None}
            if action == "get_entities":
                return {"entities": [attacker]}
            if action == "get_block":
                x, y, z = body["pos"]
                start_floor = x in (587816, 587817) and z in (660645, 660646)
                return {"name": "stone" if y == 85 and (scene != "cliff" or start_floor) else "air"}
            if action == "look" and "yaw" in body:
                status["yaw"] = body["yaw"]
            if action == "control" and body.get("forward"):
                commands.append((action, body))
                if body.get("ms") == 1200:
                    status.update(pos=[587823.1, 82.7, 660643.5], on_ground=False, nearest_hostile={**shooter, "dist": 9})
                else:
                    dx, dz = yaw_to_unit_xz(status["yaw"])
                    status["pos"] = [origin[0] + 2.5 * dx, 86.0, origin[2] + 2.5 * dz]
            if action == "move_to":
                commands.append((action, body))
                status["pos"] = [body["x"], body.get("y", 86.0), body["z"]]
            if action == "attack":
                commands.append((action, body))
                status["nearest_hostile"] = None
                return {"killed": True, "hits": 1}
            return {"ok": True}

    guard = GenerationGuard(RidgeBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    incident = guard.poll()
    result = next(action["result"] for action in incident["actions"] if action["action"] == "combat_or_flee")

    if scene == "cliff":
        assert not result["ok"] and result["reason"] == "no_safe_retreat"
        assert [path for path, _ in commands] == ["attack"]
        assert commands[0][1]["entity_id"] == shooter["id"]
        assert any(a["action"] == "desperate_subcortical_combat" for a in incident["actions"])
    elif scene == "known_zombie":
        assert [path for path, _ in commands] == ["attack"]
        assert commands[0][1]["entity_id"] == zombie["id"]
        assert result["mode"] == "counter_attack" and result["killed"]
    else:
        assert commands[0][0] == "control" and commands[0][1]["ms"] <= 450 and not commands[0][1]["jump"]
        assert result["ok"] and result["pos_after"][0] > origin[0] and result["pos_after"][1] == origin[1]


@pytest.mark.parametrize("scene", ["overlap", "centered", "unsupported", "still_overlapping", "respawned", "respawned_after_place"])
def test_w28_shaft_seal_verifies_own_hitbox_against_a_skeleton(monkeypatch, scene):
    from mc_agent.skills.combat_env import CombatControllerSlot, CombatEnv, yaw_to_unit_xz

    wall = [[583750, 75, 651250], [583750, 76, 651250]]
    shooter = {"id": 3038385, "name": "skeleton", "dist": 7.5, "pos": [583750.5, 75, 651243.5]}
    status = {
        "pos": [583750.5, 75, 651251.5 if scene == "centered" else 651251.05],
        "dimension": "overworld", "last_death": {"t": 1}, "health": 18, "food": 20,
        "ready": True, "alive": True, "on_ground": True, "nearest_hostile": shooter,
    }
    commands = []
    placed = set()

    class TunnelBot:
        def status(self):
            return dict(status)

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return self.status()
            if action == "inventory":
                return {"items": [{"name": "cobblestone", "count": 24}]}
            if action == "get_entities":
                return {"entities": [shooter]}
            if action == "get_block":
                cell = tuple(body["pos"])
                return {"name": "cobblestone" if cell in placed else "stone" if cell[1] == 74 and scene != "unsupported" else "air"}
            if action == "control" and body.get("forward"):
                commands.append("step")
                assert yaw_to_unit_xz(body["yaw"]) == pytest.approx((0, 1))
                if scene != "still_overlapping":
                    status["pos"] = [583750.5, 75, 651251.5]
                if scene == "respawned":
                    status["last_death"] = {"t": 2}
            if action == "place":
                cell = body["pos"]
                commands.append(cell)
                if status["pos"][2] - 0.3 < cell[2] + 1:
                    raise ApiError("blocked_by_self", "the bot overlaps the placement")
                placed.add(tuple(cell))
                if scene == "respawned_after_place":
                    status["last_death"] = {"t": 2}
            return {"ok": True}

    env = CombatEnv(TunnelBot())
    monkeypatch.setattr(env, "arena_snapshot", lambda _: {"enclosure": "carved_shaft"})

    def retreat(*_args, **_kwargs):
        commands.append("retreat")
        return {"ok": False, "mode": "flee", "moved_dist": 0.0, "reason": "no_safe_retreat"}

    monkeypatch.setattr(env, "flee", retreat)
    outcome = CombatControllerSlot().handle(env, {
        "source": "pre_hurt_ranged", "primary_type": "skeleton", "primary_entity_id": shooter["id"],
        "primary_pos": shooter["pos"], "distance": shooter["dist"],
    })

    expected = {
        "overlap": ["step", *wall], "centered": wall, "unsupported": ["retreat"],
        "still_overlapping": ["step", "retreat"], "respawned": ["step"], "respawned_after_place": ["step", wall[0]],
    }
    assert commands == expected[scene]
    if scene.startswith("respawned"):
        assert outcome["mode"] == "life_unavailable"
    elif scene in {"overlap", "centered"}:
        assert outcome["mode"] == "sealed_shaft"
        assert outcome["actions"][0]["placed"] == 2
    else:
        assert outcome["actions"][0]["reason"] == "seal_hitbox_overlap"


@pytest.mark.parametrize("landing", [
    "same_melee", "new_shooter", "airborne", "busy", "respawned", "occluded", "incomplete", "status_failed", "status_timeout",
])
def test_tool_combat_attack_timeout_restores_shield_only_after_fresh_safe_readback(monkeypatch, landing):
    retreat_pos = [540841.6, 67, 562980.6]
    zombie = {"id": 2957466, "name": "zombie", "dist": 1.8}
    skeleton = {"id": 2958592, "name": "skeleton", "dist": 7.1}
    status = {
        "pos": retreat_pos, "health": 12.0, "food": 17, "dimension": "overworld", "last_death": {"t": 1},
        "ready": True, "alive": True, "on_ground": True, "blocking": False,
        "offhand": {"name": "shield", "count": 1}, "nearest_hostile": zombie,
    }
    calls = []
    events = []
    released = False

    class ArenaBot:
        def call(self, action, body=None, **kwargs):
            nonlocal released
            if action == "status":
                if released and landing == "status_failed":
                    raise httpx.ReadTimeout("status unavailable after stop")
                return dict(status)
            if action == "events":
                return {"events": []}
            calls.append((action, body))
            if action == "stop":
                if landing == "respawned":
                    status["last_death"] = {"t": 2}
                if landing == "new_shooter":
                    status["nearest_hostile"] = skeleton
                if landing == "occluded":
                    status["nearest_hostile"] = {**skeleton, "blocked_by_wall": True}
                if landing == "incomplete":
                    status["nearest_hostile"] = "unavailable"
                if landing == "busy":
                    status["busy"] = "attack"
                if landing == "airborne":
                    status["on_ground"] = False
            if action == "posture":
                released = True
                status["blocking"] = body.get("shield") is True
                return {"blocking": status["blocking"]}
            return {"ok": True}

    guard = GenerationGuard(ArenaBot(), EventSink(events.append), checkpoint=lambda: None)

    def failed_combat(_trigger):
        endpoint = "status" if landing == "status_timeout" else "attack"
        request = httpx.Request("POST", f"https://example.invalid/{endpoint}", json={"entity_id": zombie["id"]})
        raise httpx.ReadTimeout("combat reply timed out", request=request)

    monkeypatch.setattr(guard, "_run_subcortical_combat", failed_combat)
    receipt = guard.handle_preemption({
        "source": "tool_interrupted_hurt", "primary_type": "zombie", "primary_entity_id": zombie["id"],
    }, interrupted_name="pre_ensure")

    shield_recovered = landing in {"same_melee", "new_shooter"}
    expected = [("stop", {}), ("control", {"wait": False}), ("posture", {})]
    if shield_recovered:
        expected.extend([
            ("look", {"entity_id": status["nearest_hostile"]["id"]}),
            ("posture", {"shield": True, "jump": False, "sneak": False}),
        ])
    assert calls == expected
    assert receipt["ok"] is False and receipt["requires_replan"] is True
    assert receipt["reflex_mode"] == ("life_unavailable" if landing == "respawned" else "network_timeout")
    if shield_recovered:
        assert receipt["status_after"]["blocking"] is True
    completed = next(e for e in events if e["type"] == "guardian.action.completed")
    assert completed["error"]["message"] == "ReadTimeout"
    assert completed["endpoint"] == ("status" if landing == "status_timeout" else "attack")


@pytest.mark.parametrize("landing", ["clear", "second_shooter", "unsupported", "airborne", "new_life", "one_block"])
def test_w27_critical_arrow_knockback_places_verified_cover_before_digging(monkeypatch, landing):
    origin = [516975.1, 80, 516715.3]
    shooter = {"id": 41, "name": "skeleton", "dist": 8, "pos": [516983.1, 80, 516715.3]}
    status = {
        "pos": [origin[0], 80.3, origin[2]], "dimension": "overworld", "health": 3.0, "food": 16,
        "ready": True, "alive": True, "on_ground": False, "nearest_hostile": shooter, "last_death": {"t": 1},
    }
    cells = {}
    writes = []

    class ShoreBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                event = {"seq": 1, "type": "hurt", "source": "arrow", "source_entity": shooter}
                return {"events": [] if kwargs["params"]["since"] else [event]}
            if action == "inventory":
                return {"items": [{"name": "cobblestone", "count": 1 if landing == "one_block" else 60}], "offhand": None}
            if action == "get_entities":
                other = {"id": 42, "name": "skeleton", "dist": 7, "pos": [516975.1, 80, 516722.3]}
                return {"entities": [shooter, other] if landing == "second_shooter" else [shooter]}
            if action == "get_block":
                cell = tuple(body["pos"])
                return {"name": cells.get(cell, "stone" if cell[1] == 79 and landing != "unsupported" else "air")}
            if action == "place":
                cell = tuple(body["pos"])
                writes.append(cell)
                cells[cell] = body["item"]
                return {"ok": True}
            raise AssertionError(action)

    guard = GenerationGuard(ShoreBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    from time import monotonic

    guard._last_ranged_hurt_at = monotonic() - 3

    def stalled(*_args, **kwargs):
        assert not kwargs.get("cover_only")
        if landing != "airborne":
            status.update(pos=origin, on_ground=True)
        if landing == "new_life":
            status["last_death"] = {"t": 2}
        return {"ok": False, "mode": "flee", "reason": "no_safe_retreat", "moved_dist": 0, "pos_after": status["pos"]}

    monkeypatch.setattr(guard, "_defend_or_flee", stalled)
    monkeypatch.setattr(guard.combat_env, "dig_cover_pocket", lambda _: {"ok": True, "mode": "cover_pocket"})
    actions = guard.poll()["actions"]
    names = [action["action"] for action in actions]

    if landing == "clear":
        assert names == ["combat_or_flee", "place_arrow_cover"] and actions[-1]["ok"]
        assert writes == [(516976, 80, 516715), (516976, 81, 516715)]
    else:
        assert writes == []
        expected = ["combat_or_flee"]
        if landing in {"second_shooter", "unsupported"}:
            expected.append("place_arrow_cover")
            assert not actions[1]["ok"]
        if landing not in {"airborne", "new_life"}:
            expected.append("dig_cover")
        assert names == expected
from tests.guardian._common import _goal_bot

@pytest.mark.parametrize("melee", ["far", "near", "unknown_distance", "scan_failed"])
def test_critical_arrow_reaction_checks_live_melee_clearance_before_cover(monkeypatch, melee):
    from mc_agent.skills.combat_env import CombatEnv

    monkeypatch.setattr("mc_agent.harness.guardian.time.monotonic", lambda: 1000.0)
    skeleton = {"id": 42, "name": "skeleton", "dist": 4.5, "pos": [5, 106, 0.5]}
    zombie = {"id": 43, "name": "zombie"}
    if melee != "unknown_distance":
        zombie["dist"] = 8.0 if melee == "far" else 4.8
    status = {"pos": [0.5, 106, 0.5], "dimension": "overworld", "health": 4.048, "food": 17,
              "ready": True, "alive": True, "on_ground": True, "blocking": True, "nearest_hostile": skeleton}
    moves = []

    class HillBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                hurt = {"seq": 1, "type": "hurt", "source": "arrow", "source_entity": skeleton}
                return {"events": [] if kwargs["params"]["since"] else [hurt]}
            if action == "inventory":
                return {"items": [], "offhand": {"name": "shield"}}
            if action == "get_entities":
                if melee == "scan_failed":
                    raise httpx.ReadTimeout("hostile scan unavailable")
                assert kwargs["timeout_s"] == 0.6
                return {"entities": [skeleton, zombie]}
            return {"ok": True}

    def cover(_env, shooter, *, other_shooters, allow_stationary):
        assert not other_shooters and shooter == skeleton["pos"] and not allow_stationary
        moves.append("natural_cover")
        return {"ok": True, "mode": "natural_cover"}

    def flee(_pos, **_kwargs):
        moves.append("flee")
        return {"ok": True, "mode": "flee", "moved_dist": 0.95}

    guard = GenerationGuard(HillBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    guard._last_melee_hurt_at = 999.0
    guard._last_dig_cover_at = 990.0
    guard._last_dig_cover_block = (0, 106, 0)
    monkeypatch.setattr(CombatEnv, "seek_natural_cover", cover)
    monkeypatch.setattr(guard.combat_env, "flee", flee)
    assert guard.poll()["requires_replan"]

    assert moves == (["natural_cover"] if melee == "far" else ["flee"])


@pytest.mark.parametrize("hits, cover_found", [(1, False), (2, True), (2, False)])
def test_repeated_arrow_hits_through_a_shield_prompt_cover_before_critical_health(monkeypatch, hits, cover_found):
    import time

    from mc_agent.skills.combat_env import CombatEnv

    near = {"name": "pillager", "id": 41, "dist": 5.8, "pos": [6.3, 63, 0.5]}
    far = {"name": "pillager", "id": 42, "dist": 7.3, "pos": [0.5, 63, -6.8]}
    status = {
        "pos": [0.5, 63, 0.5], "dimension": "overworld", "health": 12.0, "food": 20,
        "alive": True, "ready": True, "on_ground": True, "blocking": True, "nearest_hostile": near,
    }
    cover_checks = []

    class BankBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                since = kwargs["params"]["since"]
                return {"events": [
                    {"seq": seq, "type": "hurt", "source": "arrow", "source_entity": near if seq == 1 else far}
                    for seq in range(1, hits + 1) if seq > since
                ]}
            if action == "inventory":
                return {"items": [], "offhand": {"name": "shield"}}
            if action == "get_entities":
                return {"entities": [near, far]}
            raise AssertionError(action)

    def cover(_env, pos, *, other_shooters, allow_stationary):
        cover_checks.append((pos, other_shooters, allow_stationary))
        if not cover_found:
            return None
        status["pos"] = [-1.7, 63, 0.5]
        return {"ok": True, "mode": "natural_cover", "pos_after": status["pos"]}

    monkeypatch.setattr(CombatEnv, "dig_cover_pocket", lambda *_args: {"ok": False, "reason": "no_solid_wall"})
    monkeypatch.setattr(CombatEnv, "seek_natural_cover", cover)
    guard = GenerationGuard(BankBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard.combat_env, "flee", lambda *_args, **_kwargs: {"ok": False, "mode": "flee", "moved_dist": 0.0})
    if hits == 2:
        guard.last_reaction = time.monotonic()
    incident = guard.poll()

    assert cover_checks == ([(far["pos"], [near["pos"]], False)] if hits == 2 else [])
    assert incident["requires_replan"] is cover_found


@pytest.mark.parametrize("scene", ["clear", "wall", "unknown", "far", "shielded", "no_safe_exit"])
def test_arrow_interrupt_with_close_melee_checks_retreat_before_digging(monkeypatch, scene):
    from mc_agent.skills.combat_env._base import yaw_to_unit_xz

    origin = [325148.5, 21, 346960.5]
    skeleton = {"id": 42, "name": "skeleton", "dist": 8.1, "pos": [origin[0] + 8.1, 21, origin[2]]}
    distance = 5.0 if scene == "far" else 2.1
    zombie = {"id": 43, "name": "zombie", "dist": distance, "pos": [origin[0], 21, origin[2] - distance]}
    status = {
        "pos": origin, "health": 13.83, "food": 20, "dimension": "overworld", "is_day": True,
        "ready": True, "alive": True, "on_ground": True, "nearest_hostile": zombie,
    }
    writes = []

    class CaveBot:
        yaw = 0.0

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "inventory":
                pick = {"name": "stone_pickaxe", "count": 1}
                return {"items": [pick], "held": pick, "offhand": {"name": "shield"} if scene == "shielded" else None}
            if action == "get_entities":
                return {"entities": [zombie, skeleton]}
            if action == "get_block":
                x, y, z = body["pos"]
                if z == 346959 and y == 22:
                    if scene == "unknown":
                        raise httpx.ReadTimeout("block was not observed")
                    if scene == "wall":
                        return {"name": "stone"}
                supported = y == 20 and (scene != "no_safe_exit" or (x, z) == (325148, 346960))
                return {"name": "stone" if supported else "air"}
            if action == "look" and "yaw" in body:
                self.yaw = body["yaw"]
            if action == "control" and body.get("forward"):
                writes.append("retreat")
                dx, dz = yaw_to_unit_xz(self.yaw)
                pos = [origin[0] + 2.25 * dx, origin[1], origin[2] + 2.25 * dz]
                status.update(pos=pos, nearest_hostile={**zombie, "dist": math.dist(pos, zombie["pos"])})
            if action == "move_to":
                pytest.fail("expected one bounded retreat pulse")
            return {"ok": True}

    def cover(tactic):
        assert tactic == "cover_pocket"
        writes.append(tactic)
        return {"ok": True}

    guard = GenerationGuard(CaveBot(), EventSink(lambda _: None), checkpoint=lambda: None, skills=object())
    monkeypatch.setattr(guard.combat_env, "arena_snapshot", lambda _pos: {"enclosure": "open_cave"})
    monkeypatch.setattr(guard.combat_env, "build_tactical", cover)
    outcome = guard._run_subcortical_combat({
        "source": "tool_interrupted_hurt", "hurt_source": "arrow", "primary_type": "skeleton",
        "primary_entity_id": skeleton["id"], "primary_pos": skeleton["pos"], "distance": 8.1,
    })

    action, *_ = outcome["actions"]
    if scene == "clear":
        assert writes == ["retreat"]
        assert action["action"] == "flee" and action["entity_id"] == zombie["id"] and action["ok"]
        assert action["target_distance_after"] > 3.5
        assert math.dist(status["pos"], skeleton["pos"]) >= skeleton["dist"]
    elif scene == "no_safe_exit":
        assert writes == []
        assert action["action"] == "flee" and not action["ok"] and action["reason"] == "no_safe_retreat"
        assert status["pos"] == origin
    else:
        assert writes == ["cover_pocket"]
        assert action["action"] == "cover_pocket" and action["ok"]


@pytest.mark.parametrize("scene", [
    "pursuit", "cleared_by_short_step", "respawned", "different_enemy", "no_safe_route", "small_gain", "switched_before_step",
    "short_route_missing", "short_route_missing_all", "short_route_missing_new_enemy",
])
def test_night_retreat_continues_when_the_short_step_leaves_a_pursuer_in_reach(monkeypatch, scene):
    from mc_agent.skills.combat_env._base import yaw_to_unit_xz

    origin = [403831.2, 80, 356971.4]
    landing = [403826.6, 80, 356971.4]
    missing_short_route = scene.startswith("short_route_missing")
    small_gain = scene in {"small_gain", "switched_before_step"}
    distance = 2.5 if small_gain else 3.0
    zombie = {"id": 2758782, "name": "zombie", "dist": distance, "pos": [origin[0] + distance, *origin[1:]]}
    attacker = {**zombie, "id": 2969048} if scene == "switched_before_step" else zombie
    status = {
        "pos": origin, "dimension": "overworld", "last_death": {"t": 1}, "health": 11.1667, "food": 20,
        "ready": True, "alive": True, "on_ground": True, "is_day": False, "nearest_hostile": attacker,
    }
    controls = []
    yaw = 0.0
    short_status_read = False

    class FieldBot:
        def call(self, action, body=None, **kwargs):
            nonlocal yaw, short_status_read
            if action == "status":
                snapshot = dict(status)
                if len(controls) == 1 and not short_status_read:
                    short_status_read = True
                    if scene == "respawned":
                        status.update(last_death={"t": 2}, pos=[403836.5, 83, 356993.5])
                    if scene == "different_enemy":
                        status["nearest_hostile"] = {**status["nearest_hostile"], "id": 2}
                return snapshot
            if action == "events":
                event = {"seq": 1, "type": "hurt", "source": "mob_attack", "source_entity": attacker}
                return {"events": [] if kwargs["params"]["since"] else [event]}
            if action == "inventory":
                return {"items": []}
            if action == "get_entities":
                return {"entities": [status["nearest_hostile"]]}
            if action == "get_block":
                x, y, z = body["pos"]
                supported = scene != "no_safe_route" or not controls or (x, z) == (403826, 356971)
                return {"name": "stone" if y == 79 and supported else "air"}
            if action == "look":
                yaw = body["yaw"]
            if action == "control" and body.get("forward"):
                controls.append(body)
                dx, dz = yaw_to_unit_xz(yaw)
                travel = 2.3 if body.get("sprint") else 0.6
                x, y, z = status["pos"]
                point = [x + travel * dx, y, z + travel * dz]
                target = status["nearest_hostile"]["pos"]
                if len(controls) == 1 and scene != "cleared_by_short_step" and not missing_short_route:
                    target = [point[0] + (2.7 if small_gain else 3.0), *point[1:]]
                status.update(pos=point, nearest_hostile={**zombie, "pos": target, "dist": math.dist(point, target)})
            assert action not in {"move_to", "dig", "place", "attack"}
            return {"ok": True}

    guard = GenerationGuard(FieldBot(), EventSink(lambda _: None), checkpoint=lambda: None)

    def flee(*_args, **_kwargs):
        status.update(pos=landing, health=8.6667 if small_gain or missing_short_route else 6.1667,
                      nearest_hostile={**zombie, "pos": [landing[0] + distance, *landing[1:]]})
        return {"ok": True, "mode": "flee", "moved_dist": 4.6, "pos_after": landing}

    monkeypatch.setattr(guard, "_defend_or_flee", flee)
    original_probe = guard.combat_env.probe_retreat
    short_probes = []

    def probe(pos, heading, length, **kwargs):
        dx, _ = yaw_to_unit_xz(heading)
        if scene == "short_route_missing_all" or (missing_short_route and dx < -0.67):
            short_probes.append(heading)
            if scene == "short_route_missing_new_enemy" and len(short_probes) == 3:
                status["nearest_hostile"] = {**status["nearest_hostile"], "id": 2}
            return None
        return original_probe(pos, heading, length, **kwargs)

    monkeypatch.setattr(guard.combat_env, "probe_retreat", probe)
    incident = guard.poll()

    followups = [action["result"] for action in incident["actions"] if action["action"] == "followup_melee_retreat"]
    if missing_short_route:
        assert followups[0]["reason"] == "no_safe_retreat" and followups[0]["moved_dist"] == 0.0
        assert len(followups) == (1 if scene.endswith("new_enemy") else 2)
        if scene == "short_route_missing":
            assert len(controls) == 1 and controls[0]["sprint"]
            assert followups[1]["ok"] and followups[1]["target_distance_after"] > 3.5
        else:
            assert not controls
            if scene.endswith("all"):
                assert followups[1]["reason"] == "no_safe_retreat"
        return
    assert followups[0]["moved_dist"] == 0.6
    continued = scene == "pursuit" or small_gain
    if continued or scene == "no_safe_route":
        short, ranked = followups
        assert short["target_in_melee_range"] is True
        if small_gain:
            assert short["ok"] is True
            assert short["target_distance_after"] == pytest.approx(2.7)
        else:
            assert short["reason"] == "melee_clearance_unconfirmed"
        assert ranked["ok"] is continued
        if continued:
            assert controls[1]["sprint"] is True
            assert ranked["entity_id"] == zombie["id"]
            assert ranked["target_distance_after"] > 3.5
        else:
            assert ranked["reason"] == "no_safe_retreat"
    else:
        assert len(followups) == 1
    assert len(controls) == (2 if continued else 1)


@pytest.mark.parametrize("scene", [
    "steady", "airborne", "new_enemy", "new_life", "unsupported", "drifts_twice", "far_drift", "new_level", "no_budget",
])
def test_w27_hy3_reprobes_a_critical_retreat_from_a_new_grounded_position(monkeypatch, scene):
    from mc_agent.skills.combat_env._base import yaw_to_unit_xz

    original_landing = [545395.3, 75, 545576.2]
    new_landing = [545394.5, 75, 545574.9]
    if scene == "far_drift":
        new_landing[2] -= 1.0
    elif scene == "new_level":
        new_landing[1] -= 1
    clock = [1000.0]
    if scene == "no_budget":
        monkeypatch.setattr("mc_agent.harness.guardian.time.monotonic", lambda: clock[0])
    zombie = {"id": 2964722, "name": "zombie", "dist": 2.7, "pos": [545398, 75, 545576.2]}
    status = {
        "pos": [545397, 75, 545577.5], "dimension": "overworld", "last_death": {"t": 1},
        "health": 14.0, "food": 20, "ready": True, "alive": True, "is_day": False, "on_ground": True,
        "nearest_hostile": zombie,
    }
    scans, steps = [], []
    probes_started = set()
    yaw = 0.0

    class RidgeBot:
        def call(self, action, body=None, **kwargs):
            nonlocal yaw
            if action == "status":
                return dict(status)
            if action == "events":
                hit = {"seq": 1, "type": "hurt", "source": "mob_attack", "source_entity": zombie}
                return {"events": [] if kwargs["params"]["since"] else [hit]}
            if action == "inventory":
                return {"items": []}
            if action == "get_entities":
                scans.append(status["pos"])
                return {"entities": [status["nearest_hostile"]]}
            if action == "get_block":
                if len(scans) == 1 and 1 not in probes_started:
                    probes_started.add(1)
                    if scene == "no_budget":
                        clock[0] += 1.4
                    status.update(pos=new_landing, on_ground=scene != "airborne")
                    status["nearest_hostile"] = {
                        **zombie, "id": 2 if scene == "new_enemy" else zombie["id"],
                        "pos": [new_landing[0], 75, new_landing[2] - 2.7],
                    }
                    if scene == "new_life":
                        status["last_death"] = {"t": 2}
                if scene == "drifts_twice" and len(scans) == 2:
                    status["pos"] = [new_landing[0], 75, new_landing[2] + 0.6]
                support = body["pos"][1] == 74 and not (scene == "unsupported" and len(scans) == 2)
                return {"name": "stone" if support else "air"}
            if action == "look":
                yaw = body["yaw"]
            if action == "control" and body.get("forward"):
                dx, dz = yaw_to_unit_xz(yaw)
                point = [new_landing[0] + 2.3 * dx, 75, new_landing[2] + 2.3 * dz]
                steps.append(point)
                status.update(pos=point, nearest_hostile={**status["nearest_hostile"], "dist": 5.0})
            assert action not in {"attack", "move_to", "dig", "place"}
            return {"ok": True}

    def first_retreat(*_args, **_kwargs):
        status.update(health=3.1667, pos=original_landing)
        return {"ok": True, "mode": "flee", "moved_dist": 2.5, "pos_after": original_landing}

    guard = GenerationGuard(RidgeBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard, "_defend_or_flee", first_retreat)
    outcome = guard.poll()

    action, = [item["result"] for item in outcome["actions"] if item["action"] == "followup_melee_retreat"]
    if scene in {"steady", "unsupported", "drifts_twice"}:
        assert scans == [original_landing, new_landing]
    else:
        assert scans == [original_landing]
    assert action["ok"] is (scene == "steady")
    if scene == "steady":
        end, = steps
        assert end[2] > new_landing[2] + 2.0 and abs(end[0] - new_landing[0]) < 0.1
    else:
        assert steps == []


@pytest.mark.parametrize("scene", ["pursuit", "distant", "airborne", "new_life", "other_damage", "unattributed_mob", "no_hurt", "face_failed"])
def test_nether_boundary_refaces_a_zombified_piglin_after_melee_and_retreat(monkeypatch, scene):
    first = {"id": 2888836, "name": "zombified_piglin", "dist": 1.2, "pos": [61739.4, 66, 62646.5]}
    landing = [61745.3, 66, 62646.5]
    shield = {"name": "shield", "count": 1}
    status = {
        "pos": [61738.2, 66, 62646.5], "dimension": "the_nether", "last_death": {"t": 1},
        "on_ground": True, "ready": True, "alive": True, "health": 4.7, "food": 20,
        "is_day": True, "blocking": True, "offhand": shield, "nearest_hostile": first,
    }
    target = {"id": 2888837, "name": "zombified_piglin", "dist": 6.1 if scene == "distant" else 4.7}
    post_retreat_looks = []
    post_retreat_postures = []

    class NetherBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                if kwargs["params"]["since"] or scene == "no_hurt":
                    return {"events": []}
                hurt = {"seq": 1, "type": "hurt", "source": "arrow" if scene == "other_damage" else "mob_attack"}
                if scene == "unattributed_mob":
                    hurt["source_entity"] = {"id": 2, "name": "piglin"}
                return {"events": [hurt]}
            if action == "inventory":
                return {"items": [], "offhand": shield}
            if action == "get_entities":
                return {"entities": [first]}
            if action == "look" and status["pos"] == landing:
                post_retreat_looks.append(body["entity_id"])
                if scene == "face_failed":
                    raise ApiError("no_such_entity", "target left")
            if action == "posture":
                if status["pos"] == landing:
                    post_retreat_postures.append(body)
                status["blocking"] = bool(body.get("shield"))
                return {"blocking": status["blocking"]}
            assert action not in {"attack", "move_to", "dig", "place"}
            return {"ok": True}

    def flee(*_args, **_kwargs):
        status.update(pos=landing, nearest_hostile=target, on_ground=scene != "airborne")
        if scene == "new_life":
            status["last_death"] = {"t": 2}
        return {"ok": True, "mode": "flee", "pos_after": landing, "moved_dist": 7.11}

    events = []
    guard = GenerationGuard(NetherBot(), EventSink(events.append), checkpoint=lambda: None)
    monkeypatch.setattr(guard.combat_env, "arena_snapshot", lambda _pos: {"enclosure": "surface"})
    monkeypatch.setattr(guard.combat_env, "flee", flee)
    guard.stabilize_after_tools()

    reactions = [event["result"] for event in events if event["type"] == "guardian.action.completed"
                 and event["action"] == "boundary_subcortical_combat"]
    if scene == "no_hurt":
        assert reactions == []
        return
    result, = reactions
    followups = [action for action in result["actions"] if action["action"] == "guard_zombified_piglin_pursuit"]
    attempted = scene in {"pursuit", "face_failed"}
    assert post_retreat_looks == ([target["id"]] if attempted else [])
    assert bool(followups) is attempted
    if attempted:
        assert followups[0]["ok"] is (scene == "pursuit")
    assert result["latched_guard"] is (scene == "pursuit")
    if scene == "pursuit":
        assert post_retreat_postures == [{"shield": True, "sneak": False, "jump": False}]


@pytest.mark.parametrize("entry", ["short_step", "stalled"])
@pytest.mark.parametrize("terrain", ["supported", "unsupported", "second_enemy"])
def test_guardian_uses_logs_for_cover_when_melee_retreat_cannot_clear_pursuer(monkeypatch, entry, terrain):
    import time

    landing = [545499.5, 69, 545577.5]
    target = {"id": 2958105, "name": "zombie", "dist": 2.2, "pos": [545501.7, 69, 545577.5]}
    status = {
        "pos": landing, "dimension": "overworld", "last_death": {"t": 1}, "health": 11.1667, "food": 20,
        "on_ground": True, "ready": True, "alive": True, "is_day": False, "nearest_hostile": target,
    }
    blocks = {}
    placements = []
    seq = 1

    class RidgeBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "inventory":
                return {"items": [{"name": "acacia_log", "count": 4}]}
            if action == "events":
                hit = {"seq": seq, "type": "hurt", "source": "mob_attack", "source_entity": target}
                return {"events": [hit] if kwargs["params"]["since"] < seq else []}
            if action == "get_entities":
                second = {"id": 2958027, "name": "skeleton", "dist": 4.0, "pos": [545499.5, 69, 545581.5]}
                return {"entities": [target, second] if terrain == "second_enemy" else [target]}
            if action == "get_block":
                x, y, z = body["pos"]
                supported = terrain != "unsupported" or (x, z) == (545499, 545577)
                return {"name": blocks.get((x, y, z), "stone" if y == 68 and supported else "air")}
            if action == "place":
                cell = tuple(body["pos"])
                placements.append(cell)
                blocks[cell] = body["item"]
            assert action not in {"attack", "dig", "move_to"} and not (action == "control" and body.get("forward"))
            return {"ok": True}

    def flee(*_args, **_kwargs):
        if entry == "stalled":
            return {"ok": False, "mode": "flee", "reason": "no_safe_retreat", "moved_dist": 0.0, "pos_after": landing}
        status.update(health=8.1667, pos=[545500.2, 69, 545577.5])
        status["nearest_hostile"] = {**target, "pos": [545502.5, 69, 545577.5], "dist": 2.3}
        return {"ok": True, "mode": "flee", "moved_dist": 2.84, "pos_after": status["pos"]}

    def step(*_args, **_kwargs):
        status.update(pos=landing, nearest_hostile=target)
        return {"ok": False, "reason": "melee_clearance_unconfirmed", "target_in_melee_range": True, "pos_after": landing}

    guard = GenerationGuard(RidgeBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard, "_defend_or_flee", flee)
    monkeypatch.setattr(guard.combat_env, "step_away_from_melee", step)
    first = guard.poll()
    cover, = [action for action in first["actions"] if action["action"] == "place_melee_cover"]
    assert cover["ok"] is (terrain == "supported")
    expected = [(545500, 69, 545577), (545500, 70, 545577)] if terrain == "supported" else []
    assert placements == expected
    assert all(name == "acacia_log" for name in blocks.values())

    seq = 2
    guard.last_poll = float("-inf")
    guard.last_reaction = time.monotonic() - 3.1
    status["health"] -= 1.0
    second = guard.poll()
    assert any(action["action"] == "combat_or_flee" for action in second["actions"])
    assert all(action["action"] != "place_melee_cover" for action in second["actions"])
    assert placements == expected


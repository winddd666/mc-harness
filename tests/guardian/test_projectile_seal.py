from tests.guardian._common import *  # noqa: F401,F403


@pytest.mark.parametrize("observation", [
    "unreadable", "partial", "dead_health", "other_action", "new_life_at_budget", "same_place", "same_place_at_budget",
])
def test_arrow_cover_timeout_only_stops_a_confirmed_current_placement(monkeypatch, observation):
    clock = [1000.0]
    monkeypatch.setattr("mc_agent.harness.guardian.time.monotonic", lambda: clock[0])
    shooter = {"id": 76, "name": "skeleton", "pos": [-5228.7, 35, 7996.5], "dist": 7.8}
    start = [-5236.5, 35, 7996.5]
    state = {
        "pos": start, "dimension": "overworld", "last_death": {"t": 1}, "health": 1.2,
        "ready": True, "alive": True, "on_ground": True,
    }
    writes = []
    late_block_reads = []
    exceeded_budget = observation.endswith("_at_budget")

    class CoverBot:
        def call(self, action, body=None, **_kwargs):
            if action == "status":
                if writes and observation == "unreadable":
                    raise httpx.ReadTimeout("cover landing status unavailable")
                if writes and observation == "partial":
                    return {key: state[key] for key in ("pos", "ready", "alive", "on_ground")}
                return dict(state)
            if action == "get_block":
                if writes:
                    late_block_reads.append(tuple(body["pos"]))
                return {"name": "stone" if body["pos"][1] == 34 else "air"}
            if action == "get_entities":
                return {"entities": [shooter]}
            writes.append(action)
            if action == "place":
                if exceeded_budget:
                    clock[0] += 2.2
                if observation == "dead_health":
                    state["health"] = 0
                elif observation == "other_action":
                    state["busy"] = "dig"
                elif observation == "new_life_at_budget":
                    state.update(last_death={"t": 2}, pos=[-5212.5, 71.1, 7974.5], health=20)
                elif observation in {"same_place", "same_place_at_budget"}:
                    state["busy"] = "place"
                raise httpx.ReadTimeout("placement response lost")
            if action == "stop":
                state["busy"] = None
                return {"ok": True, "released": True}
            pytest.fail(f"unexpected action: {action}")

    guard = GenerationGuard(CoverBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    outcome = guard._action("place_arrow_cover", lambda: guard._place_arrow_cover(dict(state), {"cobblestone": 2}, shooter["id"]))

    stops_placement = observation in {"same_place", "same_place_at_budget"}
    assert writes == (["place", "stop"] if stops_placement else ["place"])
    assert bool(late_block_reads) is (observation == "same_place")
    assert outcome["ok"] is False
    assert outcome["result"]["reason"] == ("time_budget" if exceeded_budget else "placement_unconfirmed")
    assert outcome["result"].get("placed", 0) == 0


@pytest.mark.parametrize("after_place", [
    "respawned", "ready_respawn", "unready", "busy", "water", "airborne", "unknown", "partial_status",
    "stop_failed", "stop_unreleased", "unknown_ack", "recovered", "recovered_after_shift",
])
def test_poll_hands_off_interrupted_direct_shaft_seal(monkeypatch, after_place):
    from mc_agent.skills.combat_env import CombatEnv

    clock = [1000.0]
    monkeypatch.setattr("mc_agent.harness.guardian.time.monotonic", lambda: clock[0])
    start = [401597.6, 77, 401604.6]
    new_pos = [401597.5, 77, 401613.0]
    shooter = {"id": 3388306, "name": "skeleton", "dist": 2.0, "pos": [401597.6, 77, 401602.6]}
    status = {
        "pos": start, "dimension": "overworld", "last_death": {"t": 1}, "health": 3.1, "food": 20,
        "on_ground": True, "alive": True, "ready": True, "nearest_hostile": shooter,
    }
    writes = []
    events = []

    class TunnelBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                if "place" in writes and after_place == "unknown":
                    raise httpx.ReadTimeout("status after placement was unavailable")
                if "place" in writes and after_place == "partial_status":
                    return {key: status[key] for key in ("pos", "dimension", "last_death")}
                return dict(status)
            if action == "events":
                hit = {"seq": 1, "type": "hurt", "health": 3.1, "source": "arrow"}
                return {"events": [hit] if kwargs["params"]["since"] < 1 else []}
            if action == "inventory":
                return {"items": [{"name": "cobblestone", "count": 8}]}
            if action == "get_entities":
                return {"entities": [shooter]}
            if action == "get_block":
                return {"name": "stone" if body["pos"][1] < start[1] else "air"}
            writes.append(action)
            if action == "place":
                timeout = kwargs["timeout_s"]
                assert 0.0 < timeout <= 3.0
                clock[0] += timeout + 0.001
                if after_place in {"respawned", "ready_respawn"}:
                    ready = after_place == "ready_respawn"
                    status.update(pos=new_pos, last_death={"t": 2}, health=17.83, ready=ready, busy=None if ready else "place")
                elif after_place == "unready":
                    status["ready"] = False
                elif after_place == "busy":
                    status["busy"] = "place"
                elif after_place == "water":
                    status["in_water"] = True
                elif after_place == "airborne":
                    status["on_ground"] = False
                elif after_place == "recovered_after_shift":
                    status["pos"] = [start[0] + 0.5, *status["pos"][1:]]
                raise httpx.ReadTimeout("shaft placement exceeded budget")
            if action == "control":
                status["pos"] = [start[0], start[1], status["pos"][2] + 9.0]
            if action == "stop":
                if after_place == "unknown_ack":
                    return {"ok": True}
                return {"ok": after_place != "stop_failed", "released": after_place != "stop_unreleased"}
            return {"ok": True}

    guard = GenerationGuard(TunnelBot(), EventSink(events.append), checkpoint=lambda: None)

    def build(mode, **_kwargs):
        assert mode == "full_seal"
        return guard.bot.call("place", {"pos": [401597, 77, 401603]})

    monkeypatch.setattr(guard.combat_env, "arena_snapshot", lambda _pos: {"enclosure": "carved_shaft"})
    monkeypatch.setattr(guard.combat_env, "build_tactical", build)
    monkeypatch.setattr(guard.combat_env, "dig_cover_pocket", lambda: {"ok": False, "reason": "no_filler_block"})
    monkeypatch.setattr(CombatEnv, "seek_natural_cover", lambda *_args, **_kwargs: {"ok": False})
    def probe(_env, origin, *_args, **_kwargs):
        if "place" in writes:
            assert origin == status["pos"]
        return (77, False)

    monkeypatch.setattr(CombatEnv, "probe_retreat", probe)

    incident = guard.poll()

    retreat, = [a for a in incident["actions"] if a["action"] == "combat_or_flee"]
    result = retreat["result"]
    assert incident["requires_replan"]
    assert any(event["type"] == "guardian.fortification_budget_exceeded" and event["endpoint"] == "place" for event in events)
    after_timeout = writes[writes.index("place") + 1:]
    if after_place in {"recovered", "recovered_after_shift"}:
        assert after_timeout == ["stop", "look", "control"]
        assert result["ok"] and result["mode"] == "flee"
        return
    assert after_timeout == ["stop"]
    assert result["ok"] is False and result["reason"] == "fortification_interrupted"
    respawned = after_place in {"respawned", "ready_respawn"}
    life_unavailable = respawned or after_place == "unready"
    assert result["mode"] == ("life_unavailable" if life_unavailable else "combat_timeout")
    assert ("death_or_connection_changed" in incident["reasons"]) is life_unavailable
    assert bool(result.get("respawned")) is respawned
    assert incident["status"]["pos"] == (None if after_place == "unknown" else status["pos"])


@pytest.mark.parametrize("change", ["none", "before_first", "after_first", "after_second", "drift"])
def test_direct_shaft_seal_checks_the_life_before_each_placement_and_confirmation(monkeypatch, change):
    start = [20834.5, 69, 33976.5]
    status = {
        "pos": start, "dimension": "overworld", "last_death": {"t": 1}, "health": 3.2,
        "ready": True, "alive": True, "on_ground": True,
    }
    shooter = {"name": "skeleton", "id": 73, "dist": 4.5, "pos": [20834.5, 69, 33972.0]}
    seal_cells = [(20834, 69, 33975), (20834, 70, 33975)]
    writes = []

    def respawn():
        status.update(pos=[20834.5, 69, 33984.5], last_death={"t": 2}, health=20)

    class TunnelBot:
        def call(self, endpoint, body=None, **_kwargs):
            if endpoint == "status":
                return dict(status)
            if endpoint == "inventory":
                return {"items": [{"name": "cobblestone", "count": 8}]}
            if endpoint == "get_entities":
                return {"entities": [shooter]}
            if endpoint == "get_block":
                cell = tuple(body["pos"])
                if cell == seal_cells[0] and change == "before_first":
                    respawn()
                return {"name": "cobblestone" if cell in writes else "air"}
            if endpoint == "place":
                writes.append(tuple(body["pos"]))
                if (len(writes), change) in {(1, "after_first"), (2, "after_second")}:
                    respawn()
                elif len(writes) == 1 and change == "drift":
                    status["pos"] = [20834.5, 69, 33977.1]
                return {"ok": True}
            pytest.fail(f"unexpected write: {endpoint}")

    guard = GenerationGuard(TunnelBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard.combat_env, "arena_snapshot", lambda _pos: {"enclosure": "carved_shaft"})
    monkeypatch.setattr(guard.combat_env, "probe_retreat", lambda *_args, **_kwargs: None)

    result = guard._defend_or_flee(dict(status), shooter, {"cobblestone": 8}, ranged=True)

    expected_placements = {"none": 2, "before_first": 0, "after_first": 1, "after_second": 2, "drift": 1}
    assert writes == seal_cells[:expected_placements[change]]
    if change == "none":
        assert result["ok"] and result["mode"] == "sealed"
    elif change == "drift":
        assert not result["ok"] and not result.get("respawned")
    else:
        assert result["mode"] == "life_unavailable" and result["respawned"]
        assert result["reason"] == "fortification_interrupted" and result["pos_after"] == status["pos"]


@pytest.mark.parametrize("wall", ["placed", "existing"])
@pytest.mark.parametrize("shooting_lane", ["covered", "flanking", "flanking_with_exit", "missing_position", "scan_timeout", "drifted"])
def test_arrow_retreat_confirms_shaft_seal_against_live_shooters(monkeypatch, wall, shooting_lane):
    pos = [583751.5, 75, 651257.5]
    shooter = {"id": 3052154, "name": "skeleton", "pos": [pos[0], 75, pos[2] - 8.8], "dist": 8.8}
    flank = {"id": 3056134, "name": "skeleton", "pos": [pos[0] + 9, 75, pos[2]], "dist": 9.0}
    status = {
        "pos": pos, "health": 13.5, "on_ground": True, "ready": True, "alive": True,
        "dimension": "overworld", "in_water": False, "nearest_hostile": shooter,
    }
    wall_cells = {(583751, 75, 651256), (583751, 76, 651256)}
    blocks = {cell: "cobblestone" for cell in wall_cells} if wall == "existing" else {}
    placed = []
    moves = []
    flank_exposed = shooting_lane in {"flanking", "flanking_with_exit"}

    class ShaftBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "inventory":
                return {"items": [{"name": "cobblestone", "count": 8}]}
            if action == "get_block":
                return {"name": blocks.get(tuple(body["pos"]), "air")}
            if action == "get_entities":
                if body["radius"] < 9:
                    return {"entities": []}
                if shooting_lane == "scan_timeout":
                    raise httpx.ReadTimeout("live projectile scan timed out")
                if shooting_lane == "drifted":
                    status["pos"] = [pos[0] + 0.5, pos[1], pos[2]]
                if shooting_lane == "missing_position":
                    return {"entities": [shooter, {**flank, "pos": None}]}
                return {"entities": [shooter, flank] if flank_exposed else [shooter]}
            if action == "place":
                cell = tuple(body["pos"])
                placed.append(cell)
                blocks[cell] = "cobblestone"
                return {"ok": True}
            if action in {"look", "control", "move_to"}:
                moves.append(action)
                if action == "control":
                    status["pos"] = [pos[0], pos[1], pos[2] + 2]
                return {"ok": True}
            pytest.fail(f"unexpected action {action}")

    guard = GenerationGuard(ShaftBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard.combat_env, "arena_snapshot", lambda _pos: {"enclosure": "carved_shaft"})
    route = (75, False) if shooting_lane in {"flanking_with_exit", "drifted"} else None
    monkeypatch.setattr(guard.combat_env, "probe_retreat", lambda *_args, **_kwargs: route)

    result = guard._defend_or_flee(status.copy(), shooter, {"cobblestone": 8}, ranged=True, verify_live_shooters=True)

    assert result["ok"] is (shooting_lane in {"covered", "flanking_with_exit"})
    assert result["mode"] == ("sealed" if shooting_lane == "covered" else "flee")
    assert set(placed) == (wall_cells if wall == "placed" else set())
    assert moves == (["look", "control"] if shooting_lane == "flanking_with_exit" else [])
    if shooting_lane in {"flanking", "missing_position", "scan_timeout"}:
        assert result["reason"] == "no_safe_retreat" and result["seal"]["reason"] == "projectile_seal_unconfirmed"
    if shooting_lane == "drifted":
        assert result["reason"] == "retreat_position_changed"


@pytest.mark.parametrize("landing", ["supported", "missing_support", "airborne", "new_life"])
def test_failed_projectile_seal_rechecks_retreat_from_the_actual_landing(monkeypatch, landing):
    from mc_agent.skills.combat_env import CombatEnv

    origin = [401607.3, 71, 401615.5]
    landed = [401607.7, 71, 401615.7]
    shooter = [401607.3, 71, 401612.5]
    status = {"pos": origin, "alive": True, "ready": True, "on_ground": True, "dimension": "overworld", "last_death": {"t": 1}}
    placements = set()
    probes = []
    moves = []

    class ShaftBot:
        def status(self):
            return dict(status)

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return self.status()
            if action == "inventory":
                return {"items": [{"name": "cobblestone", "count": 8}]}
            if action == "get_block":
                cell = tuple(body["pos"])
                support = cell[1] == 70 and landing != "missing_support"
                return {"name": "stone" if support or cell in placements else "air"}
            if action == "place":
                placements.add(tuple(body["pos"]))
                if len(placements) == 2:
                    status.update(pos=landed, on_ground=landing != "airborne")
                    if landing == "new_life":
                        status["last_death"] = {"t": 2}
                return {"ok": True}
            if action in {"look", "control"}:
                moves.append(action)
                if action == "control":
                    status["pos"] = [landed[0], landed[1], landed[2] + 2.0]
                return {"ok": True}
            pytest.fail(f"Unexpected action {action}")

    def route(pos, *_args, **_kwargs):
        probes.append(pos)
        return (71, False) if pos == landed else None

    env = CombatEnv(ShaftBot())
    monkeypatch.setattr(env, "arena_snapshot", lambda _pos: {"enclosure": "carved_shaft"})
    monkeypatch.setattr(env, "probe_retreat", route)
    result = env.flee(shooter, allow_second_leg=False, verify_live_shooters=True, expected_life=("overworld", {"t": 1}))

    supported = landing == "supported"
    assert result["ok"] is supported and result["mode"] == ("respawned" if landing == "new_life" else "flee")
    assert len(placements) == 2
    assert probes == ([landed] if supported else [])
    assert moves == (["look", "control"] if supported else [])


@pytest.mark.parametrize("other_lane", ["covered", "open", "opens_after_placement", "unconfirmed", "unknown_shooter_pos"])
@pytest.mark.parametrize("attacker", ["exposed", "already_covered"])
def test_arrow_cover_closes_one_exposed_lane_with_a_second_shooter_nearby(other_lane, attacker):
    pos = [394023.5, 71, 381000.5]
    primary = {"id": 3120333, "name": "skeleton", "pos": [pos[0] + 8, 71, pos[2]], "dist": 8}
    other = {"id": 3120382, "name": "skeleton", "pos": [pos[0], 71, pos[2] - 8], "dist": 8}
    wall = (394024, 71, 381000)
    other_wall = {(394023, 71, 380999), (394023, 72, 380999)}
    blocks = {(wall[0], wall[1] + 1, wall[2]): "stone"}
    if other_lane != "open":
        blocks.update(dict.fromkeys(other_wall, "stone"))
    status = {"pos": pos, "health": 3.33, "dimension": "overworld", "last_death": {"t": 1},
              "ready": True, "alive": True, "on_ground": True, "in_water": False}
    writes = []

    class CoverBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "get_entities":
                return {"entities": [primary, {**other, "pos": None} if other_lane == "unknown_shooter_pos" else other]}
            if action == "get_block":
                cell = tuple(body["pos"])
                if other_lane == "unconfirmed" and cell in other_wall:
                    return {"name": None}
                return {"name": blocks.get(cell, "stone" if cell[1] == 70 else "air")}
            if action == "place":
                writes.append(tuple(body["pos"]))
                blocks[writes[-1]] = body["item"]
                if other_lane == "opens_after_placement":
                    for cell in other_wall:
                        del blocks[cell]
                return {"ok": True}
            pytest.fail(f"unexpected action {action}")

    guard = GenerationGuard(CoverBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    attacker_id = primary["id"] if attacker == "exposed" else other["id"]
    result = guard._place_arrow_cover(status.copy(), {"spruce_log": 1}, attacker_id)

    assert result["ok"] is (other_lane == "covered")
    assert writes == ([wall] if other_lane in {"covered", "opens_after_placement"} else [])
    if other_lane != "covered":
        assert result["reason"] == "projectile_lane_unconfirmed"


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("terrain", ["rear_wall", "rear_drop", "missing_footing", "overshot"])
def test_overlapping_shaft_seal_uses_clearance_inside_the_current_cell(side, terrain):
    from mc_agent.skills.combat_env import CombatEnv, yaw_to_unit_xz

    x, y, z = 444403, 72, 371953
    status = {
        "pos": [x + 0.5, y, z + (0.29 if side == 1 else 0.71)], "dimension": "overworld", "last_death": {"t": 1},
        "health": 18, "ready": True, "alive": True, "on_ground": True, "in_water": False,
    }
    seal_cells = [(x, y, z - side), (x, y + 1, z - side)]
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
            if action == "get_block":
                cell = tuple(body["pos"])
                if cell in placed:
                    return {"name": "cobblestone"}
                _, cy, cz = cell
                if cy == y - 1 and (cz != z + side or terrain != "rear_drop"):
                    return {"name": None if terrain == "missing_footing" and cz == z else "stone"}
                return {"name": "stone" if cz == z + side and terrain == "rear_wall" else "air"}
            if action == "control":
                commands.append("step")
                assert body["sneak"] is True and yaw_to_unit_xz(body["yaw"]) == pytest.approx((0, side))
                assert 0 < body["ms"] <= 160
                landing = 0.5 + 0.25 * side if terrain == "overshot" else 0.5
                status["pos"] = [x + 0.5, y, z + landing]
            if action == "place":
                cell = tuple(body["pos"])
                commands.append(cell)
                placed.add(cell)
            return {"ok": True}

    env = CombatEnv(TunnelBot())
    result = env.build_tactical(
        "full_seal", threat_pos=[x + 0.5, y, z + 0.5 - 3 * side],
        seal_life=("overworld", {"t": 1}),
    )

    supported = terrain in {"rear_wall", "rear_drop"}
    assert result["ok"] is supported
    assert commands == (["step", *seal_cells] if supported else ["step"] if terrain == "overshot" else [])
    if not supported:
        assert result["reason"] == "seal_hitbox_overlap"


@pytest.mark.parametrize("handoff", ["reached", "drifted", "same_position", "respawned", "dead_health", "water", "already_closed"])
def test_arrow_pocket_without_a_seal_rechecks_cover_from_the_actual_landing(monkeypatch, handoff):
    start = [424754.7, 91, 365202.3]
    pocket = [424754.5, 91, 365203.4]
    shooter = {"id": 3154042, "name": "skeleton", "dist": 8, "pos": [424754.7, 91, 365194.3]}
    status = {
        "pos": start, "health": 6.16, "food": 20, "dimension": "overworld", "last_death": {"t": 1},
        "ready": True, "alive": True, "on_ground": False, "in_water": False, "nearest_hostile": shooter,
    }
    searched_from = []

    class HillsideBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                hit = {"seq": 1, "type": "hurt", "source": "arrow", "source_entity": shooter}
                return {"events": [] if kwargs["params"]["since"] else [hit]}
            if action == "inventory":
                return {"items": [{"name": "dirt", "count": 3}], "offhand": None}
            pytest.fail(f"unexpected action {action}")

    def retreat_or_cover(landing, attacker, _counts, *, cover_only=False, **options):
        if cover_only:
            searched_from.append(landing["pos"])
            assert options["allow_stationary_cover"] and options["verify_live_shooters"] and options["require_same_life"]
            assert landing["health"] == 2.16 and attacker["id"] == shooter["id"]
            return {"ok": True, "mode": "natural_cover", "pos_after": landing["pos"]}
        status["on_ground"] = True
        return {"ok": False, "mode": "flee", "reason": "no_safe_retreat", "pos_after": start, "moved_dist": 0.0}

    def dig(_skills):
        claimed = start if handoff == "same_position" else pocket
        status.update(pos=claimed, health=0 if handoff == "dead_health" else 2.16, in_water=handoff == "water")
        if handoff == "drifted":
            status["pos"] = [pocket[0] + 0.8, pocket[1], pocket[2]]
        if handoff == "respawned":
            status["last_death"] = {"t": 2}
        closed = handoff == "already_closed"
        return {"ok": closed, "mode": "cover_pocket", "sealed": [closed, closed], "pos_after": claimed}

    guard = GenerationGuard(HillsideBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard, "_defend_or_flee", retreat_or_cover)
    monkeypatch.setattr(guard.combat_env, "dig_cover_pocket", dig)
    result = guard.poll()

    assert [item["action"] for item in result["actions"]][:2] == ["combat_or_flee", "dig_cover"]
    assert searched_from == ([pocket] if handoff == "reached" else [])


def test_cover_search_stops_if_the_pocket_landing_life_ends_during_the_shooter_scan():
    shooter = {"id": 42, "name": "skeleton", "pos": [0.5, 91, 8.5], "dist": 8}
    landing = {
        "pos": [0.5, 91, 0.5], "dimension": "overworld", "last_death": {"t": 1},
        "health": 2.16, "ready": True, "alive": True, "on_ground": True,
    }

    class RespawnedBot:
        def call(self, action, body=None, **kwargs):
            if action == "get_entities":
                return {"entities": [shooter]}
            if action == "status":
                return {**landing, "last_death": {"t": 2}}
            pytest.fail(f"unexpected action on the new life: {action}")

    guard = GenerationGuard(RespawnedBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    result = guard._defend_or_flee(
        landing, shooter, {}, ranged=True, prefer_cover=True, cover_only=True,
        verify_live_shooters=True, require_same_life=True,
    )

    assert result == {"ok": False, "mode": "natural_cover", "reason": "life_changed", "respawned": True}


@pytest.mark.parametrize("second_lane", ["covered", "open", "missing", "invalid", "already_dead", "outside_range"])
def test_stationary_natural_cover_requires_positions_of_living_ranged_threats(second_lane):
    from mc_agent.skills.combat_env import CombatEnv

    pos = [361986.5, 102, 411193.5]
    shooter = {"id": 1, "name": "skeleton", "pos": [pos[0] + 8, pos[1], pos[2]]}
    second_pos = {
        "covered": [pos[0] + 9, pos[1], pos[2]],
        "open": [pos[0], pos[1], pos[2] + 8],
        "missing": None,
        "invalid": [pos[0], None, pos[2]],
        "already_dead": None,
        "outside_range": [pos[0], pos[1], pos[2] + 20],
    }[second_lane]
    second = {"id": 2, "name": "skeleton", "pos": second_pos, "alive": second_lane != "already_dead"}
    wall = {(361987, 102, 411193), (361987, 103, 411193)}

    class RidgeBot:
        def status(self):
            return {"pos": pos, "dimension": "overworld", "ready": True, "alive": True, "on_ground": True}

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return self.status()
            if action == "get_entities":
                return {"entities": [shooter, second]}
            if action == "get_block":
                return {"name": "stone" if tuple(body["pos"]) in wall else "air"}
            pytest.fail(f"unexpected action {action}")

    result = CombatEnv(RidgeBot()).seek_natural_cover(shooter["pos"], verify_live_shooters=True)

    assert result["ok"] is (second_lane in {"covered", "already_dead", "outside_range"})
    assert result["moved_dist"] == 0.0
    if not result["ok"]:
        assert result["reason"] == "shooter_lanes_unconfirmed"

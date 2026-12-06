from tests.guardian._common import *  # noqa: F401,F403
from tests.guardian._common import _goal_bot


@pytest.mark.parametrize("scene", [
    "arrow", "unattributed_arrow", "pre_hurt_arrow", "other_shooter", "player_arrow",
    "changed_life", "melee_hurt", "higher_health",
])
def test_bug152_boundary_carries_fresh_arrow_damage_into_stalled_retreat_cover(monkeypatch, scene):
    pos = [-3108.3, 13, 10080.7]
    shooter = {"id": 1969705, "name": "skeleton", "dist": 0.7, "pos": [-3107.6, 13, 10080.7]}
    status = {
        "pos": pos, "health": 8.0 if scene == "higher_health" else 1.666667,
        "ready": True, "alive": True, "on_ground": True, "in_water": False, "in_lava": False,
        "dimension": "overworld", "food": 20, "nearest_hostile": shooter, "last_death": {"t": 1},
    }
    last_hit = {"seq": 1, "type": "hurt", "source": "mob_attack" if scene == "melee_hurt" else "arrow"}
    if scene != "unattributed_arrow":
        last_hit["source_entity"] = {
            **shooter, "id": 42 if scene in {"other_shooter", "player_arrow"} else shooter["id"],
            "name": "player" if scene == "player_arrow" else shooter["name"],
        }
    hits = [last_hit]
    if scene == "changed_life":
        hits.append({"seq": 2, "type": "spawn"})
    cover_checks = []
    events = []

    class CaveBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                return {"events": [hit for hit in hits if hit["seq"] > kwargs["params"]["since"]]}
            if action == "inventory":
                return {"items": [{"name": "cobblestone", "count": 62}], "offhand": {"name": "iron_pickaxe"}}
            if action == "get_entities":
                return {"entities": [shooter]}
            assert action not in {"dig", "attack", "place", "move_to"}
            return {"ok": True}

    def check_cover(threat_pos, **options):
        cover_checks.append((threat_pos, options["verify_live_shooters"]))
        return {"ok": False, "mode": "natural_cover", "reason": "no_safe_natural_cover"}

    guard = GenerationGuard(CaveBot(), EventSink(events.append), checkpoint=lambda: None)
    warning = {
        "source": "pre_hurt_ranged", "primary_entity_id": shooter["id"], "primary_type": shooter["name"],
        "primary_pos": shooter["pos"], "distance": shooter["dist"],
    } if scene == "pre_hurt_arrow" else None
    monkeypatch.setattr(guard, "_detect_pre_hurt_trigger", lambda _status: warning)
    monkeypatch.setattr(guard.combat_env, "arena_snapshot", lambda _pos: {"enclosure": "open_cave"})
    monkeypatch.setattr(guard.combat_env, "flee", lambda *_args, **_kwargs: {
        "ok": False, "mode": "flee", "reason": "no_safe_retreat", "moved_dist": 0.0,
    })
    monkeypatch.setattr(guard.combat_env, "seek_natural_cover", check_cover)
    guard.stabilize_after_tools()

    result, = [e["result"] for e in events if e["type"] == "guardian.action.completed"
               and e["action"] == "boundary_subcortical_combat"]
    expect_cover = scene in {"arrow", "unattributed_arrow", "pre_hurt_arrow"}
    assert cover_checks == ([(shooter["pos"], True)] if expect_cover else [])
    assert [a["action"] for a in result["actions"]] == (["flee", "natural_cover"] if expect_cover else ["flee"])


@pytest.mark.parametrize("scene", [
    "iron", "diamond", "axe_available", "no_shield", "low_health", "airborne",
    "other_hostile", "out_of_reach", "stale_scan", "shield_breaks", "target_retreats", "equip_refused",
])
def test_bug204_shielded_miner_can_counter_one_close_zombie_with_pickaxe(monkeypatch, scene):
    from mc_agent.skills.combat_env import CombatControllerSlot, CombatEnv

    pos = [17650.3, -11, 30193.5]
    held = "diamond_pickaxe" if scene == "diamond" else "iron_pickaxe"
    shield = {"name": "shield", "count": 1} if scene != "no_shield" else None
    distance = 3.6 if scene == "out_of_reach" else 2.4
    zombie = {"id": 1993036, "name": "zombie", "dist": distance, "pos": [pos[0] - distance, pos[1], pos[2]]}
    status = {
        "pos": pos, "health": 10.0 if scene == "low_health" else 18.936,
        "ready": True, "alive": True, "on_ground": scene != "airborne", "in_water": False, "in_lava": False,
        "dimension": "overworld", "blocking": shield is not None, "offhand": shield,
        "held": {"name": held}, "nearest_hostile": zombie,
    }
    inventory = [{"name": held, "count": 1}]
    if scene == "axe_available":
        inventory.append({"name": "wooden_axe", "count": 1})
    if scene == "equip_refused":
        status["held"] = {"name": "cobblestone"}
    attacks, equips, retreats = [], [], []
    zombie_hp = 20

    class Miner:
        def status(self):
            return dict(status)

        def call(self, action, body=None, **kwargs):
            nonlocal zombie_hp
            if action == "inventory":
                return {"items": inventory, "held": status["held"], "offhand": status["offhand"]}
            if action == "get_entities":
                if scene == "stale_scan":
                    raise httpx.ReadTimeout("no current hostile scan")
                entities = [zombie] if zombie_hp > 0 else []
                if scene == "other_hostile":
                    entities.append({"id": 42, "name": "zombie", "dist": 4.0})
                return {"entities": entities}
            if action == "get_block":
                return {"name": "stone" if body["pos"][1] == -12 else "air"}
            if action == "status":
                return self.status()
            if action == "equip":
                equips.append(body)
                if scene == "equip_refused":
                    raise ApiError("no_item", "hand selection lost")
                status["held"] = {"name": body["item"]}
            if action == "attack":
                attacks.append(dict(body))
                zombie_hp -= 10 if status["held"]["name"] != "iron_pickaxe" else 8
                if scene == "shield_breaks":
                    status.update(offhand=None, blocking=False)
                if scene == "target_retreats":
                    zombie.update(dist=4.0, pos=[pos[0] - 4.0, pos[1], pos[2]])
                if zombie_hp <= 0:
                    status["nearest_hostile"] = None
                return {"hits": 2, "connected_hits": 2, "killed": zombie_hp <= 0}
            return {"ok": True}

    def cannot_retreat(*args, **kwargs):
        retreats.append(True)
        return {"ok": False, "reason": "unsafe_landing", "moved_dist": 0.0}

    monkeypatch.setattr(CombatEnv, "flee", cannot_retreat)
    result = CombatControllerSlot().handle(CombatEnv(Miner()), {
        "source": "pre_hurt_melee", "primary_entity_id": zombie["id"],
        "primary_type": "zombie", "primary_pos": zombie["pos"], "distance": distance,
    })

    if scene in {"iron", "diamond", "axe_available"}:
        assert result["mode"] == "counter_killed" and not retreats
        assert len(attacks) == (3 if scene == "iron" else 2)
        assert all(a["entity_id"] == zombie["id"] and not a["chase"] and a["max_hits"] == 2 and a["feedback"] for a in attacks)
        assert {a["weapon"] for a in result["actions"] if a["action"] == "melee_attack"} == {
            "wooden_axe" if scene == "axe_available" else held,
        }
    elif scene in {"shield_breaks", "target_retreats"}:
        assert len(attacks) == 1
    else:
        assert not attacks
    expected_equip = {"axe_available": "wooden_axe", "equip_refused": held}.get(scene)
    assert equips == ([{"item": expected_equip, "slot": "hand"}] if expected_equip else [])


@pytest.mark.parametrize("scene", ["alternate", "boxed", "shaft", "unknown_attacker_position", "clear", "second_leg"])
def test_melee_retreat_keeps_clear_of_a_creeper_along_the_route(monkeypatch, scene):
    from mc_agent.skills.combat_env import CombatEnv, SubcorticalInstinctController, yaw_to_unit_xz

    origin = [0.5, 112, 0.5]
    zombie = {"id": 1, "name": "zombie", "dist": 1.2}
    if scene != "unknown_attacker_position":
        zombie["pos"] = [0.5, 112, -0.7]
    creeper_distance = 16.0 if scene == "second_leg" else 6.2
    creeper = {"id": 2, "name": "creeper", "pos": [0.5, 112, 0.5 + creeper_distance], "dist": creeper_distance}
    status = {
        "pos": origin, "dimension": "overworld", "on_ground": True, "ready": True, "alive": True,
        "health": 20, "food": 20, "is_day": True, "nearest_hostile": zombie,
    }
    path = []

    class TunnelBot:
        yaw = 0.0

        def status(self):
            return dict(status)

        def call(self, endpoint, body=None, **kwargs):
            if endpoint == "status":
                return self.status()
            if endpoint == "inventory":
                return {"items": [{"name": "cobblestone", "count": 24}]}
            if endpoint == "get_entities":
                return {"entities": [zombie] if scene == "clear" else [zombie, creeper]}
            if endpoint == "look" and "yaw" in body:
                self.yaw = body["yaw"]
            if endpoint == "control" and body.get("forward"):
                dx, dz = yaw_to_unit_xz(self.yaw)
                travel = 5.0 if scene == "second_leg" else 4.0
                status["pos"] = [origin[0] + travel * dx, origin[1], origin[2] + travel * dz]
                path.append(status["pos"])
            if endpoint == "move_to":
                status["pos"] = [body["x"], body["y"], body["z"]]
                path.append(status["pos"])
            return {"ok": True}

    def probe(_pos, yaw, _distance, **_kwargs):
        dx, dz = yaw_to_unit_xz(yaw)
        return (112, False) if dz > 0.99 or (scene == "alternate" and abs(dx) > 0.99) else None

    env = CombatEnv(TunnelBot())
    monkeypatch.setattr(env, "probe_retreat", probe)
    monkeypatch.setattr(env, "arena_snapshot", lambda _pos: {"enclosure": "carved_shaft" if scene == "shaft" else "open_cave"})
    monkeypatch.setattr(env, "build_tactical", lambda *_args, **_kwargs: {"ok": False, "reason": "place_failed"})
    result = SubcorticalInstinctController().on_encounter(env, {
        "source": "pre_hurt_melee", "primary_entity_id": zombie["id"], "primary_type": zombie["name"],
    })

    retreat = next(action for action in result["actions"] if action["action"] == "flee")
    if scene in {"boxed", "shaft", "unknown_attacker_position"}:
        assert not path and retreat["reason"] == "no_safe_retreat"
    else:
        assert path and retreat["ok"]
        if scene == "clear":
            assert path[0][2] == pytest.approx(4.5)
        else:
            assert all(math.dist(creeper["pos"], point) >= 6 for point in path)
        if scene == "second_leg":
            assert len(path) == 2 and path[-1][2] == pytest.approx(9.0)

@pytest.mark.parametrize("mob, distance", [("creeper", 4.1), ("zombie", 2.5)])
@pytest.mark.parametrize("visibility", [
    "occluded", "exposed", "another_exposed", "unknown", "occluded_then_hurt",
    "rock_wall", "wall_removed", "ray_timeout",
])
def test_mining_watcher_waits_only_for_confirmed_occluded_hostiles(monkeypatch, mob, distance, visibility):
    import threading

    inspected = threading.Event()
    stopped = threading.Event()
    ray_checked = threading.Event()
    wall_present = [True]
    hostile = {"id": 42, "name": mob, "dist": distance, "pos": [0.5, 58, 0.5 + distance]}
    status = {
        "pos": [0.5, 58, 0.5], "health": 20, "on_ground": True,
        "ready": True, "alive": True, "blocking": True, "nearest_hostile": hostile,
    }

    class ShaftBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "get_entities":
                inspected.set()
                if visibility == "unknown":
                    raise httpx.ReadTimeout("entity visibility unavailable")
                entities = [{**hostile, "blocked_by_wall": visibility in {
                    "occluded", "another_exposed", "occluded_then_hurt",
                }}]
                if visibility == "another_exposed":
                    entities.append({**hostile, "id": 43, "dist": distance + 0.3, "blocked_by_wall": False})
                return {"entities": entities}
            if action == "get_block":
                if visibility == "ray_timeout":
                    raise httpx.ReadTimeout("block lookup timed out")
                name = "tuff" if visibility in {"rock_wall", "wall_removed"} and wall_present[0] else "air"
                ray_checked.set()
                return {"name": name}
            if action == "dig":
                assert inspected.wait(1.5)
                if visibility == "occluded_then_hurt":
                    status["health"] = 16
                if visibility in {"rock_wall", "wall_removed"}:
                    assert ray_checked.wait(1.5)
                if visibility == "wall_removed":
                    wall_present[0] = False
                if visibility not in {"occluded", "rock_wall"}:
                    assert stopped.wait(1.5)
                return {"ok": True}
            if action == "stop":
                stopped.set()
            if action == "events":
                return {"events": []}
            return {"ok": True}

    bot = ShaftBot()
    guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
    expected_mode = "creeper_evade" if mob == "creeper" else "cover_or_flee"
    seen_sources = []

    def react(_env, trigger):
        seen_sources.append(trigger["source"])
        return {"mode": expected_mode, "handled": True, "status_after": status}

    monkeypatch.setattr(guard.combat_slot, "handle", react)
    result = json.loads(guard.run_tool_with_reflex("mc_skill_mine_dfs", lambda: json.dumps(
        bot.call("dig", {"pos": [1, 58, 0]}),
    )))

    if visibility in {"occluded", "rock_wall"}:
        assert result == {"ok": True} and not stopped.is_set()
        assert seen_sources == []
    else:
        assert result["reflex_mode"] == expected_mode and stopped.is_set()
        if visibility == "occluded_then_hurt" and mob == "zombie":
            assert seen_sources == ["tool_interrupted_hurt"]


@pytest.mark.parametrize("site", [
    "exposed", "walled", "new_life", "moved_away", "other_block", "expired", "other_mob", "probe_timeout", "not_released",
])
def test_mine_blocks_rechecks_active_melee_at_a_recently_interrupted_dig(monkeypatch, site):
    clock = [100.0]
    monkeypatch.setattr("mc_agent.harness.guardian.time.monotonic", lambda: clock[0])
    target = [144444, 71, 82436]
    threat_id = 1980720
    contact = [144447.7, 70, 82436.5]
    status = {
        "pos": contact, "health": 18, "food": 20, "on_ground": True,
        "ready": True, "alive": True, "dimension": "overworld", "last_death": {"t": 1},
    }
    digs = []

    class MineBot:
        def status(self):
            return dict(status)

        def inventory(self):
            return self.call("inventory", method="GET")

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return self.status()
            if action == "inventory":
                items = [{"name": "wooden_pickaxe", "count": 1, "slot": 42}]
                if digs:
                    items.append({"name": "cobblestone", "count": 1, "slot": 9})
                return {"items": items}
            if action == "find_blocks":
                return {"blocks": [{"name": "stone", "pos": target, "dist": 11.8}]}
            if action == "get_entities":
                if site == "probe_timeout":
                    raise httpx.ReadTimeout("sighting unavailable")
                enemy_pos = [144449.5, 70, 82436.5] if site != "moved_away" else [144451.5, 70, 82447.5]
                enemy_id = threat_id + 1 if site == "other_mob" else threat_id
                return {"entities": [{"id": enemy_id, "name": "spider", "pos": enemy_pos}]}
            if action == "get_block":
                return {"name": "stone" if site == "walled" else "air"}
            if action == "dig":
                digs.append(body["pos"])
                return {"dug": "stone", "gained": {"cobblestone": 1}}
            return {"ok": True}

    def retreat(_trigger):
        status.update(pos=[144449.6, 71, 82433.5])
        return {"handled": True, "mode": "cover_or_flee", "status_after": dict(status)}

    bot = MineBot()
    skills = MacroSkills(bot)
    events = EventSink(lambda _: None)
    guard = GenerationGuard(bot, events, checkpoint=lambda: None, skills=skills)
    monkeypatch.setattr(guard, "_run_subcortical_combat", retreat)
    guard.handle_preemption(
        {"source": "pre_hurt_melee", "primary_type": "spider", "primary_entity_id": threat_id,
         "distance": 2.4, "action_released": site != "not_released"},
        interrupted_name="mc_skill_mine_blocks", last_work_action={"endpoint": "dig", "target": list(target)},
    )
    status["pos"] = [144455.5, 71, 82433.5]
    clock[0] += 61 if site == "expired" else 52.75
    if site == "new_life":
        status["last_death"] = {"t": 2}
    if site == "other_block":
        target[0] += 1

    result = json.loads(guard.run_tool_with_reflex(
        "mc_skill_mine_blocks", lambda: json.dumps(skills.mine_blocks(["stone", "cobblestone"], count=1, radius=16)),
    ))

    denials = [event for event in events.events if event["type"] == "guardian.mining_melee_reentry_blocked"]
    if site == "exposed":
        assert digs == []
        assert result["requires_replan"] and result["partial_error"]["code"] == "mining_melee_reentry"
        assert len(denials) == 1 and denials[0]["entity_id"] == threat_id and denials[0]["target"] == target
    else:
        assert digs == [target] and result["gained"] == {"cobblestone": 1}
        assert denials == []


@pytest.mark.parametrize(("request_mode", "details", "timed_out_without_contact"), [
    ("auto", {"end_reason": "timeout", "hits": 0, "swings": 0, "hits_connected": 0, "killed": False}, True),
    ("rush", {"end_reason": "timeout", "hits": 2, "swings": 2, "hits_connected": 0, "killed": False}, True),
    ("melee", {"end_reason": "timeout", "hits": 0, "killed": False}, True),
    ("rush", {"end_reason": "timeout", "hits": 2, "swings": 2, "hits_connected": 1, "killed": False}, False),
    ("melee", {"end_reason": "target_dead", "hits": 1, "killed": True}, False),
])
def test_combat_timeout_without_contact_reaches_repeat_guard(monkeypatch, request_mode, details, timed_out_without_contact):
    from mc_agent.harness.agent import _RepeatFailureGuard
    from mc_agent.harness.mc_tools import McToolset
    from mc_agent.harness.scheduler import _is_action_failure
    from mc_agent.harness.tool_registry import Tool
    from mc_agent.skills import combat_v1

    dispatched = []
    cleanup = []

    def run_tactics(_adapter, *, target_name, max_time_s):
        dispatched.append((target_name, max_time_s))
        return {**details, "target_id": 1133882, "path_retries": 33}

    monkeypatch.setattr(combat_v1, "action_rush", run_tactics)
    monkeypatch.setattr(combat_v1, "action_melee", run_tactics)

    def handle(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "get_entities":
            data = {"entities": [{"id": 1133882, "name": "blaze", "pos": [20.6, 64, 0.5], "dist": 20.1}]}
        elif endpoint == "status":
            data = {"dimension": "overworld"}
        elif endpoint == "inventory":
            data = {"items": [{"name": "shield", "count": 1}]}
        elif endpoint in {"stop", "posture"}:
            cleanup.append(endpoint)
            data = {}
        else:
            pytest.fail(f"Unexpected combat endpoint: {endpoint}")
        return httpx.Response(200, json={"ok": True, "result": data})

    with BotSession("cached", bot_username="Bot", transport=httpx.MockTransport(handle)) as bot:
        toolset = McToolset(bot)
        toolset.update_block_pos([0.5, 64, 0.5])
        tool = Tool(
            name="mc_skill_combat", description="", parameters={}, concurrency="exclusive", handler=toolset.mc_skill_combat,
        )
        guarded = _RepeatFailureGuard(toolset).wrap_tool(tool)
        replies = [guarded.handler(mode=request_mode, target_name="blaze", max_time_s=20) for _ in range(3)]

    first, *repeats = map(json.loads, replies)
    assert _is_action_failure(replies[0]) is timed_out_without_contact
    assert first["ok"] is not timed_out_without_contact
    expected_result = {**details, "target_id": 1133882, "path_retries": 33}
    if timed_out_without_contact:
        expected_result["hits"] = 0
        assert first["requires_replan"] is True and first["error"]["code"] == "time_budget"
        assert [reply["error"]["code"] for reply in repeats] == ["repeated_identical_failure_blocked"] * 2
        assert dispatched == [("blaze", 10.0)]
    else:
        assert all(reply["ok"] for reply in repeats)
        assert dispatched == [("blaze", 10.0)] * 3
    assert first["result"] == expected_result
    assert cleanup == ["stop", "posture"] * len(dispatched)


@pytest.mark.parametrize("stall", ["entry_stop", "entry_control", "pulse", "exit_control", "exit_posture"])
def test_short_combat_requests_do_not_spend_the_recovery_budget(monkeypatch, stall):
    from mc_agent.skills.combat_env import CombatEnv

    clock = [1000.0]
    calls = []
    stalled = []
    events = []
    pos = [0.5, 64, 0.5]
    monkeypatch.setattr("mc_agent.harness.guardian.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(CombatEnv, "probe_retreat", lambda *_args, **_kwargs: (64, False))

    def respond(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if endpoint == "status":
            payload = {"pos": pos, "health": 20, "on_ground": True, "alive": True, "ready": True}
        else:
            if endpoint == "control":
                if body.get("forward"):
                    endpoint = "pulse"
                    pos[2] += 2.2
                else:
                    endpoint = "exit_control" if "pulse" in calls else "entry_control"
            elif endpoint == "stop" and "pulse" not in calls:
                endpoint = "entry_stop"
            elif endpoint == "posture":
                endpoint = "exit_posture"
            calls.append(endpoint)
            if endpoint == stall and not stalled:
                stalled.append(endpoint)
                clock[0] += sum(request.extensions["timeout"].values())
                raise httpx.ReadTimeout(f"stalled {endpoint}", request=request)
            payload = {}
        return httpx.Response(200, json={"ok": True, "result": payload})

    class Retreat:
        def on_encounter(self, env, _trigger):
            retreat = env.flee(
                [0.5, 64, -2.0], distance=4.0, allow_shaft_seal=False, allow_second_leg=False,
            )
            return {**retreat, "handled": True, "status_after": env.bot.status()}

    with BotSession("cached", transport=httpx.MockTransport(respond)) as bot:
        guard = GenerationGuard(bot, EventSink(events.append), checkpoint=lambda: None)
        guard.combat_slot.register(Retreat())
        outcome = guard._run_subcortical_combat({"source": "pre_hurt_melee"})

    assert stalled == [stall] and clock[0] - 1000.0 < 1.5
    assert outcome["handled"] and calls.count("pulse") == 1 and calls[-1] == "exit_posture"
    assert not any(event["type"] == "guardian.combat_budget_exceeded" for event in events)
    if stall == "pulse":
        assert calls[calls.index("pulse") + 1] == "stop"
        assert outcome["reason"] == "retreat_control_unconfirmed" and outcome["moved_dist"] == 2.2
        assert outcome["ok"] is False
    else:
        assert outcome["ok"] is True


def test_combat_status_keeps_retry_and_http_phases_inside_remaining_budget(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("mc_agent.harness.guardian.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("mc_agent.bot.time.sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    status_attempts = []
    events = []

    def respond(request):
        if request.url.path.endswith("/status") and clock[0] >= 1006.6 and len(status_attempts) < 2:
            timeout = request.extensions["timeout"]
            status_attempts.append(timeout)
            clock[0] += sum(timeout.values())
            if len(status_attempts) == 1:
                raise httpx.RemoteProtocolError("closed connection")
            raise httpx.ReadTimeout("slow retry")
        return httpx.Response(200, json={"ok": True, "result": {}})

    class LateStatus:
        def on_encounter(self, env, _trigger):
            clock[0] += 6.6
            env.bot.status()

    with BotSession("cached", transport=httpx.MockTransport(respond)) as bot:
        guard = GenerationGuard(bot, EventSink(events.append), checkpoint=lambda: None)
        guard.combat_slot.register(LateStatus())
        outcome = guard._run_subcortical_combat({"source": "pre_hurt_melee"})

    assert outcome["reason"] == "time_budget"
    event, = [event for event in events if event["type"] == "guardian.combat_budget_exceeded"]
    assert event["endpoint"] == "status"
    assert len(status_attempts) == 2
    assert clock[0] <= 1007.500001


@pytest.mark.parametrize("cause", ["wall_error", "wall_result", "wall_watch", "arrow", "respawned"])
def test_staircase_preempts_for_fresh_suffocation_without_a_nearby_mob(monkeypatch, cause):
    import threading

    actor = threading.current_thread()
    watcher_read = threading.Event()
    stopped = threading.Event()
    status = {
        "pos": [6073.5, 52, -218.5], "dimension": "overworld", "last_death": {"t": 1},
        "alive": True, "ready": True, "on_ground": True, "health": 12, "nearest_hostile": None,
    }
    damage = []
    continued = []
    unstuck = []

    class StairBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                observed = dict(status)
                if threading.current_thread() is not actor:
                    watcher_read.set()
                return observed
            if action == "events":
                since = kwargs["params"]["since"]
                rows = [row for row in damage if row["seq"] > since]
                if cause == "respawned" and rows:
                    status.update(last_death={"t": 2}, health=20)
                return {"events": rows, "last_seq": len(damage)}
            if action == "get_block":
                return {"name": "stone" if body["pos"][1] < 52 else "air"}
            if action == "stop":
                stopped.set()
                return {"ok": True}
            if action == "dig":
                if cause == "wall_watch":
                    assert watcher_read.wait(2.0)
                damage.append({"seq": 1, "type": "hurt", "source": "arrow" if cause == "arrow" else "in_wall"})
                status["health"] = 11
                if cause == "wall_watch":
                    assert stopped.wait(1.5)
                if cause in {"wall_watch", "wall_result"}:
                    return {"interrupted_by": "hurt"}
                raise ApiError("interrupted", "stopped because of hurt")
            continued.append(action)
            return {"ok": True}

    bot = StairBot()
    guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard, "_unstick_in_wall", lambda before: unstuck.append(before["last_death"]) or {"ok": True})

    def staircase():
        dig = {"pos": [6073, 53, -220]}
        if cause == "wall_watch":
            dig["stop_on"] = ["death"]
        try:
            bot.call("dig", dig)
        except ApiError:
            continued.append("ignored")
        return json.dumps({"ok": True})

    result = json.loads(guard.run_tool_with_reflex("mc_skill_staircase", staircase))

    if cause == "arrow":
        assert result == {"ok": True}
        assert continued == ["ignored"] and unstuck == []
    else:
        assert result["preempted_by_reflex"]
        assert continued == []
        assert result["reflex_mode"] == ("life_unavailable" if cause == "respawned" else "unstick_in_wall")
        assert unstuck == ([] if cause == "respawned" else [{"t": 1}])


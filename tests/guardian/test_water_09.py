from tests.guardian._common import *  # noqa: F401,F403
from tests.guardian._common import _goal_bot

@pytest.mark.parametrize("entry, floor", [
    ("direct", "magma_block"), ("tool", "magma_block"), ("direct", "stone"), ("direct", None), ("new_life", "magma_block"),
])
def test_surface_first_reads_wet_magma_and_holds_sneak_during_the_swim(entry, floor):
    from mc_agent.skills.combat_env import CombatEnv

    status = {
        "pos": [386857.5, 60, 374030.5], "in_water": True, "submerged": True, "oxygen": 16, "health": 5, "food": 17,
        "on_ground": True, "alive": True, "ready": True, "dimension": "overworld", "last_death": {"t": 1},
    }
    posture = []
    pulses = []
    floor_reads = []

    class WaterBot:
        def status(self):
            return dict(status)

        def call(self, endpoint, body=None, **kwargs):
            if endpoint == "status":
                return self.status()
            if endpoint == "events":
                return {"events": []}
            if endpoint == "inventory":
                return {"items": [], "offhand": {"name": "shield"}}
            if endpoint == "get_block":
                floor_reads.append((body["pos"], kwargs))
                if floor is None:
                    raise httpx.ReadTimeout("support is not available")
                return {"name": floor}
            if endpoint == "posture":
                posture.append(body)
            elif endpoint == "control":
                pulses.append(body)
                status.update(pos=[386858.5, 63, 374032.5], in_water=False, submerged=False, on_ground=True)
            return {"ok": True}

    bot = WaterBot()
    if entry == "tool":
        guard = GenerationGuard(bot, EventSink(lambda _: None), checkpoint=lambda: None)
        result = guard.handle_preemption(
            {"source": "tool_water_threat", "action_released": True}, interrupted_name="mc_skill_mine_blocks",
        )
        assert result["reflex_mode"] == "water_surface" and result["status_after"]["in_water"] is False
    else:
        previous_life = ("overworld", {"t": 0}) if entry == "new_life" else None
        result = CombatEnv(bot).escape_deep_water_to_shore(surface_first=True, keep_shield=True, expected_life=previous_life)
        if entry == "new_life":
            assert result["mode"] == "respawned" and not (posture or pulses or floor_reads)
            return
        assert result["ok"] and result["mode"] == "surfaced"

    magma = floor == "magma_block"
    assert posture[0] == {"shield": True, "sneak": magma, "jump": True}
    assert len(pulses) == 1 and pulses[0].get("sneak", False) is magma
    if magma:
        assert posture[-1] == {"shield": True, "sneak": False, "jump": False}
    (point, budget), = floor_reads
    assert point == [386857, 59, 374030]
    assert budget["timeout_s"] <= 0.25 and budget["allow_reauth"] is False


@pytest.mark.parametrize("reentry", ["stalled", "confirmed_landing", "new_life"])
def test_water_escape_changes_bank_after_dry_airborne_lip_attempt(monkeypatch, reentry):
    from mc_agent.skills.combat_env import CombatEnv

    bank = [-5211.5, 24, -7783.5]
    alternate = [-5209.5, 23, -7784.5]
    below_bank = [-5211.5, 23.5, -7784.3]
    status = {
        "pos": [-5211.5, 23, -7784.3], "dimension": "overworld", "last_death": {"t": 1},
        "in_water": True, "on_ground": False, "alive": True, "ready": True,
    }
    attempts = []

    class CavePoolBot:
        def status(self):
            return dict(status)

        def call(self, endpoint, body=None, **kwargs):
            if endpoint == "status":
                return self.status()
            if endpoint == "move_to":
                target = [body[key] for key in ("x", "y", "z")]
                attempts.append(target)
                if len(attempts) > 2:
                    status.update(pos=target, in_water=False, on_ground=True)
            if endpoint == "control" and body.get("forward") and len(attempts) == 1:
                status.update(pos=below_bank, in_water=False, on_ground=False)
            return {"ok": True}

    env = CombatEnv(CavePoolBot())
    monkeypatch.setattr(env, "_find_walkable_shore_target", lambda _pos, *, excluded_shores, **_: (
        alternate if tuple(bank) in excluded_shores else bank
    ))

    first = env.escape_deep_water_to_shore()
    assert first["reason"] == "shore_landing_unconfirmed" and first["in_water"] is False
    assert attempts == [bank, bank]
    if reentry == "confirmed_landing":
        env.remember_dry_bank({**status, "pos": bank, "on_ground": True})
    if reentry == "new_life":
        status["last_death"] = {"t": 2}
    status.update(pos=[-5211.5, 23, -7784.3], in_water=True)

    second = env.escape_deep_water_to_shore()
    assert second["ok"] is True
    assert attempts[-1] == (alternate if reentry == "stalled" else bank)
    assert ("shore_lip_stalled" in second["actions"]) is (reentry == "stalled")


@pytest.mark.parametrize("approach", ["below_bank", "beside_bank"])
def test_w21_water_escape_distinguishes_reaching_the_bank_column_from_landing(approach):
    from mc_agent.skills.combat_env import CombatEnv

    bank = [261034.5, 63.0, 253597.5]
    alternative = [261037.5, 63.0, 253597.5]
    floors = {(int(x), 62, int(z)) for x, _, z in (bank, alternative)}
    status = {
        "pos": [261034.5, 62.0, 253589.5], "in_water": True, "on_ground": False, "submerged": False,
        "last_death": {"t": 1}, "dimension": "overworld", "alive": True, "ready": True,
    }
    moves = []
    hops = []

    class BankBot:
        def status(self):
            return dict(status)

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return self.status()
            if action == "find_blocks":
                return {"blocks": [{"name": "grass_block", "pos": floor} for floor in sorted(floors)]}
            if action == "get_block":
                return {"name": "grass_block" if tuple(body["pos"]) in floors else "air"}
            if action == "move_to":
                target = [body[key] for key in ("x", "y", "z")]
                moves.append(target)
                if target == alternative:
                    status.update(pos=alternative, in_water=False, on_ground=True)
                else:
                    x = bank[0] if approach == "below_bank" else bank[0] + 0.8
                    status.update(pos=[x, 62.0, bank[2]])
            if action == "control" and body.get("forward"):
                hops.append(body["ms"])
                if approach == "beside_bank":
                    status.update(pos=bank, in_water=False, on_ground=True)
            return {"ok": True}

    env = CombatEnv(BankBot())
    first = env.escape_deep_water_to_shore()
    assert first["shore_target"] == bank
    if approach == "beside_bank":
        assert hops == [450]
        assert first["ok"] is True and first["pos_after"] == bank
    else:
        assert hops == []
        assert first["ok"] is False and first["in_water"] is True
        assert "shore_lip_directly_below" in first["actions"]
        second = env.escape_deep_water_to_shore()
        assert second["ok"] is True and second["pos_after"] == alternative
        assert moves == [bank, alternative]


@pytest.mark.parametrize("landing", ["grounded", "water", "respawned", "airborne"])
@pytest.mark.parametrize("early_exit", [False, True])
def test_directed_shore_rechecks_an_airborne_bot_over_the_bank(monkeypatch, landing, early_exit):
    from mc_agent.skills.combat_env import CombatEnv

    clock = [1000.0]
    monkeypatch.setattr("mc_agent.skills.combat_env.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("mc_agent.skills.combat_env.time.sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    bank = [0.5, 63.0, 14.5] if early_exit else [0.5, 63.0, 4.5]
    actual_landing = [0.5, 63.0, 4.5]
    status = {
        "pos": [0.5, 62.2, 0.5], "dimension": "overworld", "last_death": {"t": 1},
        "in_water": True, "on_ground": False, "alive": True, "ready": True,
    }
    moves = []
    jump = []

    class BankBot:
        def status(self):
            if clock[0] >= 1000.15:
                if landing == "grounded":
                    status.update(in_water=False, on_ground=True, pos=actual_landing)
                elif landing == "water":
                    status.update(in_water=True, on_ground=False)
                elif landing == "respawned":
                    status.update(pos=[2.5, 70, 2.5], last_death={"t": 2})
            return dict(status)

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return self.status()
            if action == "move_to":
                moves.append(body)
                status.update(pos=[0.5, 63.5, 4.5], in_water=False, on_ground=False)
                if early_exit:
                    raise ApiError("timeout", "movement ended before reaching the requested bank")
            if action == "posture":
                jump.append(body.get("jump"))
            return {"ok": True}

    env = CombatEnv(BankBot())
    monkeypatch.setattr(env, "_find_walkable_shore_target", lambda *_args, **_kwargs: bank)
    outcome = env.escape_deep_water_to_shore()

    assert len(moves) == (1 if early_exit else 2)
    assert 1000.15 <= clock[0] <= 1000.31
    assert outcome["ok"] is (landing == "grounded")
    if landing == "water":
        assert outcome["in_water"] is True and jump[-1] is True
    elif landing == "respawned":
        assert outcome["mode"] == "respawned"
    elif landing == "airborne":
        assert outcome["reason"] == "shore_landing_unconfirmed"


@pytest.mark.parametrize("landing", ["grounded", "water", "respawned", "still_airborne"])
def test_shore_recovery_confirms_landing_when_the_generic_escape_already_left_water(monkeypatch, landing):
    from mc_agent.skills.combat_env import CombatEnv

    clock = [1000.0]
    monkeypatch.setattr("mc_agent.skills.combat_env.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("mc_agent.skills.combat_env.time.sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    bank = [0.5, 63, 0.5]
    status = {
        "pos": [0.5, 63.5, 0.5], "dimension": "overworld", "ready": True, "alive": True,
        "in_water": False, "on_ground": False, "last_death": {"t": 1},
    }
    moves = []

    class ShoreBot:
        def status(self):
            if clock[0] >= 1000.15 and not moves:
                if landing == "grounded":
                    status.update(pos=bank, on_ground=True)
                elif landing == "water":
                    status.update(pos=[0.5, 62, -1.0], in_water=True)
                elif landing == "respawned":
                    status.update(pos=[1.5, 65, 0.5], last_death={"t": 2}, on_ground=True)
            return dict(status)

        def call(self, action, body=None, **kwargs):
            if action == "status":
                return self.status()
            if action == "move_to":
                moves.append([body[key] for key in ("x", "y", "z")])
                status.update(pos=bank, in_water=False, on_ground=True)
            return {"ok": True}

    env = CombatEnv(ShoreBot())
    monkeypatch.setattr(env, "_find_walkable_shore_target", lambda *_args, **_kwargs: bank)

    outcome = env.escape_deep_water_to_shore()

    assert 1000.15 <= clock[0] <= 1000.31
    assert outcome["ok"] is (landing in {"grounded", "water"})
    assert moves == ([bank] if landing == "water" else [])
    if landing == "respawned":
        assert outcome["mode"] == "respawned"
    elif landing == "still_airborne":
        assert outcome["mode"] == "shore_landing_unconfirmed"

@pytest.mark.parametrize("contact", ["grounded", "airborne", "back_in_water"])
def test_w28_mining_shore_retry_excludes_only_a_bank_confirmed_at_handoff(monkeypatch, contact):
    wet = [528589.5, 62.0, 588669.4]
    bank = [528588.5, 63.0, 588670.6]
    status = {
        "pos": wet, "in_water": True, "submerged": False, "on_ground": True, "health": 20, "oxygen": 20,
        "dimension": "overworld", "last_death": {"t": 1}, "ready": True, "alive": True,
        "nearest_hostile": {"id": 3070143, "name": "drowned", "dist": 4.4},
    }
    exclusions = []

    class CoastBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                return {"events": []}
            return {"ok": True, "items": []}

    def shore(_threat_pos, **options):
        exclusions.append(options.get("recently_used_banks", ()))
        if len(exclusions) == 1:
            if contact == "grounded":
                status.update(pos=bank, in_water=False, on_ground=True)
            elif contact == "airborne":
                status.update(pos=[bank[0], 63.4, bank[2]], in_water=False, on_ground=False)
            return {"ok": True, "in_water": False, "pos_after": bank, "actions": ["move_to_shore"]}
        return {"ok": False, "in_water": True}

    guard = GenerationGuard(CoastBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard.combat_env, "escape_deep_water_to_shore", shore)
    trigger = {
        "source": "tool_water_threat", "primary_type": "drowned", "primary_entity_id": 3070143,
        "observed_life": ("overworld", {"t": 1}), "action_released": True,
        "water_observation": {**status, "reason": "drowned"},
    }
    first = guard.handle_preemption(trigger, interrupted_name="mc_skill_mine_blocks")
    status.update(pos=[528591.5, 62.9, 588672.4], in_water=True, on_ground=False)
    second = guard.handle_preemption(trigger, interrupted_name="mc_skill_mine_blocks")

    assert exclusions == [(), ((528588.5, 63.0, 588670.5),) if contact == "grounded" else ()]
    assert ("已脱离水域" in first["message"]) is (contact == "grounded")
    assert ("尚未确认安全登岸" in first["message"]) is (contact == "airborne")
    assert "海岸重复进水" in second["message"]


@pytest.mark.parametrize("entry", ["poll", "boundary"])
@pytest.mark.parametrize("source", ["nearby", "far", "occluded", "missing_position", "likely_only"])
def test_water_melee_uses_the_confirmed_attacker_when_a_different_mob_is_nearest(monkeypatch, entry, source):
    pos = [359189.5, 62.7, 421636.2]
    attacker_pos = [pos[0], pos[1], pos[2] + (7.0 if source == "far" else 3.1)]
    attacker = {
        "id": 3128624, "name": "zombie", "pos": None if source == "missing_position" else attacker_pos,
        "blocked_by_wall": source == "occluded",
    }
    hits = [{
        "seq": 1, "type": "hurt", "source": "mob_attack", "health": 14.3,
        "likely_attacker" if source == "likely_only" else "source_entity": attacker,
    }]
    wet = {
        "pos": pos, "dimension": "overworld", "last_death": {"t": 1}, "health": 14.3, "food": 20,
        "ready": True, "alive": True, "in_water": True, "on_ground": False, "submerged": False, "oxygen": 20,
        "nearest_hostile": {"id": 3128623, "name": "skeleton", "pos": [pos[0] - 2, pos[1], pos[2]], "dist": 2},
    }
    status = dict(wet)
    actions = []

    class RiverBot:
        def call(self, action, body=None, **kwargs):
            if action == "status":
                return dict(status)
            if action == "events":
                return {"events": hits if kwargs["params"]["since"] == 0 else []}
            if action == "inventory":
                return {"items": [], "offhand": None}
            pytest.fail(f"unexpected action {action}")

    def observe_dry_bank():
        status.update(pos=[pos[0] + 2, 63, pos[2]], in_water=False, on_ground=True)
        return {"ok": True, "in_water": False, "pos_after": status["pos"]}

    def generic_escape(_status, **_options):
        actions.append("generic")
        return observe_dry_bank()

    def directed_escape(threat_pos, **options):
        actions.append("shore")
        assert threat_pos == attacker_pos and options["shield_target_id"] == attacker["id"]
        assert options["under_attack"] and options["avoid_close_threat"]
        return observe_dry_bank()

    guard = GenerationGuard(RiverBot(), EventSink(lambda _: None), checkpoint=lambda: None)
    monkeypatch.setattr(guard, "_escape_water", generic_escape)
    monkeypatch.setattr(guard.combat_env, "escape_deep_water_to_shore", directed_escape)

    if entry == "poll":
        guard.poll()
    else:
        guard.stabilize_after_tools()

    assert actions == (["shore"] if source == "nearby" else ["generic"])

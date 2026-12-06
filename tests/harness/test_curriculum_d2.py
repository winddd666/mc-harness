"""W52 Slice D2 dispatch and shelter regression tests, with live API-shaped observations."""
import json
from collections.abc import Iterable

import pytest

from mc_agent.harness import curriculum as cur
from mc_agent.harness.world_memory import WorldMemory


MILESTONES = {"minecraft:story/iron_tools", "minecraft:story/shiny_gear"}
GLOW = "minecraft:husbandry/make_a_sign_glow"
SILK = "minecraft:husbandry/silk_touch_nest"
GOAT = "minecraft:husbandry/ride_a_boat_with_a_goat"
BREED = "minecraft:husbandry/breed_an_animal"
SMELT = "minecraft:story/smelt_iron"


def item(name, count=1, **kw):
    return {"name": name, "count": count, **kw}


def entity(name, entity_id):
    return {"name": name, "id": entity_id, "pos": [2, 64, 0], "dist": 2}


class LiveBot:
    def __init__(self):
        self.st = {"pos": [0, 64, 0], "dimension": "overworld", "ready": True, "alive": True,
                   "on_ground": True, "is_day": True, "time_of_day": 2000}
        self.items = [item("iron_pickaxe")]
        self.entities = []
        self.nest = False
        self.geometry = "surface"
        self.failed = set()
        self.calls = []

    def status(self):
        return self.st.copy()

    def inventory(self):
        return {"items": self.items}

    def call(self, endpoint, body):
        self.calls.append((endpoint, body))
        if endpoint in self.failed:
            raise RuntimeError("observation unavailable")
        if endpoint == "get_entities":
            return {"entities": [e for e in self.entities if e["name"] in body["types"] or e.get("type") in body["types"]]}
        if endpoint == "find_blocks":
            blocks = []
            if self.geometry == "surface":
                blocks.append({"name": "grass_block", "pos": [0, self.st["pos"][1]-1, 0]})
            if self.nest:
                blocks.append({"name": "bee_nest", "pos": [2, 65, 0]})
            return {"blocks": [b for b in blocks if b["name"] in body["types"]]}
        if endpoint == "get_block":
            if self.geometry == "unknown":
                return {}
            x, y, z = body["pos"]
            by = self.st["pos"][1]
            solid = y < by or (self.geometry in {"sealed", "shaft", "cave"} and y >= by + 2)
            if self.geometry == "sealed" and (x or z):
                solid = True
            if self.geometry == "shaft" and x:
                solid = True
            return {"name": "stone" if solid else "air"}
        raise AssertionError(endpoint)


def configure(monkeypatch, target_ids: Iterable[str], completed=MILESTONES, *, generic=False):
    """Keep actual selection logic, isolate unrelated advancement scores."""
    targets = set(target_ids)
    monkeypatch.setattr(cur, "compute_advancement_frontier", lambda bot, limit: {
        "completed_ids": list(completed), "frontier": [{"id": adv} for adv in targets],
    })
    # Bootstrap playbooks remain available; both actual explicit and generic dispatch routes are exercised.
    monkeypatch.setattr(cur, "CURRICULUM_PLAYBOOKS", {
        k: v for k, v in cur.CURRICULUM_PLAYBOOKS.items()
        if k.startswith("bootstrap_") or (k in targets and not generic)
    })


def pick(bot, **kwargs):
    return cur.select_next_target(bot, now=100, **kwargs)[0].key


@pytest.mark.parametrize("completed", [set(), {"minecraft:story/iron_tools"}, {"minecraft:story/shiny_gear"}])
@pytest.mark.parametrize("generic", [False, True])
def test_bug222_236_bare_cooldown_cannot_dispatch_husbandry_or_recon(monkeypatch, completed, generic):
    targets = {k for k in cur.RULES_ADVANCEMENT_POINTS if k.startswith("minecraft:husbandry/")}
    configure(monkeypatch, targets, completed, generic=generic)
    bot = LiveBot()
    bot.items = [item("stone_pickaxe"), item("glow_ink_sac"), item("wheat", 2),
                 item("iron_axe", enchantments=[{"name": "silk_touch", "level": 1}])]
    bot.entities = [entity("cow", 1), entity("cow", 2), entity("goat", 3)]
    bot.nest = True
    key = pick(bot, cooldowns={"bootstrap_iron_age": 1000, "minecraft:story/shiny_gear": 1000},
               enable_island_recon=True, world_memory=WorldMemory())
    assert not key.startswith("minecraft:husbandry/")
    assert key not in {"island_recon_sweep", "day2_village_search"}


@pytest.mark.parametrize("pos,geometry", [([0, 54, 0], "surface"), ([0, 63, 0], "cave"),
                                           ([0, 64, 0], "unknown"), (None, "unknown")])
def test_bug222_surface_not_confirmed_even_after_gear(monkeypatch, pos, geometry):
    configure(monkeypatch, [GOAT, BREED, "minecraft:husbandry/tame_an_animal"])
    bot = LiveBot()
    bot.st["pos"] = pos
    bot.geometry = geometry
    bot.items += [item("wheat", 2), item("bone", 2)]
    bot.entities = [entity("goat", 1), entity("goat", 2)]
    key = pick(bot, enable_island_recon=True, world_memory=WorldMemory())
    assert key not in {GOAT, BREED, "minecraft:husbandry/tame_an_animal", "island_recon_sweep", "day2_village_search"}


def test_bug222_recon_positive_confirmed_surface(monkeypatch):
    configure(monkeypatch, [])
    wm = WorldMemory()
    # In 8888bf9, after shiny_gear without a stashed diamond_pickaxe, Stage 1 hard-gates on stage1_diamond_pickaxe first.
    assert pick(LiveBot(), enable_island_recon=True, world_memory=wm) == "stage1_diamond_pickaxe"
    # Once a surface barrel stashes diamond_pickaxe, confirmed surface dispatches Stage 2 village search.
    wm.update_container([2, 64, 0], {"diamond_pickaxe": 1}, block_name="barrel", dim="overworld")
    assert pick(LiveBot(), enable_island_recon=True, world_memory=wm) == "day2_village_search"


@pytest.mark.parametrize("generic", [False, True])
def test_bug227_glow_requires_bag_or_live_squid_not_memory(monkeypatch, generic):
    configure(monkeypatch, [GLOW], generic=generic)
    bot = LiveBot()
    wm = WorldMemory()
    wm.containers[("overworld", 1, 64, 1)] = {"items": {"glow_ink_sac": 1}}
    # In 8888bf9, make_a_sign_glow is blocked in BLOCKED_STAGE3_ADVANCEMENTS so select_next_target never dispatches it.
    assert pick(bot, world_memory=wm) != GLOW
    assert not cur._dispatch_allowed(bot, GLOW, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)
    bot.failed.add("get_entities")
    assert pick(bot, world_memory=wm) != GLOW
    assert not cur._dispatch_allowed(bot, GLOW, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)
    bot.items += [item("glow_ink_sac")]
    assert pick(bot, world_memory=wm) != GLOW
    assert cur._dispatch_allowed(bot, GLOW, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)
    bot.items.pop()
    bot.failed.clear()
    bot.entities = [entity("squid", 1)]
    assert not cur._dispatch_allowed(bot, GLOW, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)
    bot.entities = [entity("glow_squid", 1)]
    assert pick(bot, world_memory=wm) != GLOW
    assert cur._dispatch_allowed(bot, GLOW, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)


@pytest.mark.parametrize("generic", [False, True])
def test_bug227_silk_requires_tool_and_live_nest(monkeypatch, generic):
    configure(monkeypatch, [SILK], generic=generic)
    bot = LiveBot()
    bot.nest = True
    assert pick(bot) != SILK
    assert not cur._dispatch_allowed(bot, SILK, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)
    bot.items += [item("enchanted_book", enchantments=[{"name": "silk_touch", "level": 1}])]
    assert not cur._dispatch_allowed(bot, SILK, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)
    bot.items += [item("iron_axe", enchantments=[{"name": "minecraft:silk_touch", "level": 1}])]
    bot.nest = False
    assert not cur._dispatch_allowed(bot, SILK, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)
    bot.nest = True
    # In 8888bf9, stage3_catalog.has_evidence_for_entry blocks blind silk_touch_nest dispatch; _dispatch_allowed still enforces tool + live nest.
    assert pick(bot) != SILK
    assert cur._dispatch_allowed(bot, SILK, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)
    bot.failed.add("find_blocks")
    assert not cur._dispatch_allowed(bot, SILK, MILESTONES, bot.inventory(), cur.total_owned_counts(bot.inventory()), lambda: True)


@pytest.mark.parametrize("generic", [False, True])
def test_bug227_goat_needs_surface_and_live_goat(monkeypatch, generic):
    import time

    configure(monkeypatch, [GOAT], generic=generic)
    bot = LiveBot()
    wm = WorldMemory()
    wm.habitats[("overworld", "goat")] = [{"pos": [2, 64, 0], "count": 1, "seen_at": time.monotonic()}]
    assert pick(bot, world_memory=wm) != GOAT
    bot.entities = [entity("goat", 1)]
    bot.st["pos"][1] = 54
    assert pick(bot, world_memory=wm) != GOAT
    bot.st["pos"][1] = 64
    assert pick(bot, world_memory=wm) == GOAT
    bot.failed.add("get_entities")
    assert pick(bot, world_memory=wm) != GOAT


@pytest.mark.parametrize("generic", [False, True])
def test_bug229_breeding_matching_bag_food_and_distinct_same_species(monkeypatch, generic):
    configure(monkeypatch, [BREED], generic=generic)
    bot = LiveBot()
    wm = WorldMemory()
    wm.observe_entities([{"type": "passive", "name": "cow", "pos": [2.0, 64.0, 0.0]}], dim="overworld")
    bot.entities = [entity("cow", 1), entity("cow", 2)]
    assert pick(bot, world_memory=wm) != BREED
    bot.items += [item("carrot", 2)]
    assert pick(bot, world_memory=wm) != BREED
    bot.items += [item("wheat", 1)]
    assert pick(bot, world_memory=wm) != BREED
    bot.items[-1]["count"] = 2
    bot.entities = [entity("cow", 1), entity("sheep", 2)]
    assert pick(bot, world_memory=wm) != BREED
    bot.entities = [entity("cow", 1), entity("cow", 1)]
    assert pick(bot, world_memory=wm) != BREED
    bot.entities = [entity("cow", 1), entity("cow", 2)]
    assert pick(bot, world_memory=wm) == BREED
    bot.st["pos"][1] = 54
    assert pick(bot, world_memory=wm) != BREED


@pytest.mark.parametrize("already_done", [False, True])
def test_bug224_smelt_iron_skip_carried_or_completed(monkeypatch, already_done):
    configure(monkeypatch, [SMELT], MILESTONES | ({SMELT} if already_done else set()))
    bot = LiveBot()
    if not already_done:
        assert pick(bot) == SMELT
        bot.items += [item("minecraft:iron_ingot")]
    assert pick(bot) != SMELT
    # A reserved ingot is still a carried ingot and must not trigger the redundant advancement episode.
    assert pick(bot, reserved_counts={"iron_ingot": 1}) != SMELT


@pytest.mark.parametrize("geometry,y,hostile,expected", [
    ("sealed", 64, False, True), ("shaft", 50, False, True),
    ("shaft", 51, False, False), ("cave", 45, False, False),
    ("shaft", 45, True, False), ("unknown", 45, False, False),
])
def test_bug232_shelter_objective_is_live_geometry_and_safety(geometry, y, hostile, expected):
    bot = LiveBot()
    bot.st["pos"][1] = y
    bot.geometry = geometry
    if hostile:
        bot.entities = [{**entity("zombie", 1), "type": "hostile"}]
    assert cur._shelter_satisfied(bot) is expected
    bot.failed.add("get_entities")
    assert not cur._shelter_satisfied(bot)


def mock_transport(live, completed=()):
    import httpx

    def handler(req):
        endpoint = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        if endpoint == "status":
            result = {**live.status(), "health": 20, "food": 20}
        elif endpoint == "inventory":
            result = live.inventory()
        elif endpoint == "advancements":
            result = {"advancements": [{"id": adv, "status": "completed"} for adv in completed]}
        elif endpoint == "events":
            result = {"events": [], "last_seq": 0}
        elif endpoint in {"get_block", "find_blocks", "get_entities"}:
            result = live.call(endpoint, body)
        else:
            result = {}
        return httpx.Response(200, json={"ok": True, "result": result})

    return httpx.MockTransport(handler)


@pytest.mark.parametrize("initially_safe", [False, True])
def test_bug232_supervisor_finishes_shelter_and_waits_without_second_episode(monkeypatch, tmp_path, initially_safe):
    from mc_agent.bot import BotSession
    from mc_agent.harness import agent

    live = LiveBot()
    live.items = []
    live.st.update(is_day=False, time_of_day=13000)
    if initially_safe:
        live.geometry = "sealed"
    dispatched = []

    def run_agent(task, bot, **kwargs):
        dispatched.append(task)
        if "早期夜间严禁地表砍树" in task:
            live.geometry = "shaft"
            live.st["pos"][1] = 50
            directive = kwargs["episode_gate"]({})
            assert directive == {"action": "complete", "reason": "safe_night_shelter"}
            return {"status": "goal_satisfied", "gate_reason": directive["reason"], "actor_requests": 1}
        return {"status": "answered", "actor_requests": 1}

    sleeps = []

    def dawn(seconds):
        sleeps.append(seconds)
        live.st.update(is_day=True, time_of_day=1000)

    monkeypatch.setattr(agent, "run_mc_agent", run_agent)
    monkeypatch.setattr(cur.time, "sleep", dawn)
    with BotSession("test", bot_username="D2Shelter", transport=mock_transport(live)) as bot:
        supervisor = cur.CurriculumSupervisor(bot, chat_fn=lambda *a, **kw: None, runs_dir=tmp_path, duration_s=60,
                                              enable_pre_ensure=False, enable_island_recon=False, enable_night_shelter=True)
        result = supervisor.run(max_episodes=2)
    first, second = result["episodes"]
    assert first["target"] == "night_shelter_no_surface_logs"
    assert first["status"] == "goal_satisfied"
    assert first["objective_verified"]
    report = json.loads(open(first["report_file"]).read())
    assert report["actor_requests"] == (0 if initially_safe else 1)
    assert second["target"] != first["target"]
    assert sleeps == [5.0]
    assert len(dispatched) == (1 if initially_safe else 2)


def test_bug232_sealed_bunker_allows_occluded_hostile_but_not_inside():
    live = LiveBot()
    live.geometry = "sealed"
    live.entities = [{"name": "zombie", "type": "hostile", "id": 1, "pos": [3, 64, 0]}]
    live.st["nearest_hostile"] = {"name": "zombie", "id": 1}
    assert cur._shelter_satisfied(live)
    live.entities[0]["pos"] = [0, 64, 0]
    assert not cur._shelter_satisfied(live)


@pytest.mark.parametrize("stale_key", [SMELT, BREED, "island_recon_sweep"])
def test_d2_suspended_episode_cannot_bypass_hard_gates(monkeypatch, tmp_path, stale_key):
    from mc_agent.bot import BotSession
    from mc_agent.harness import agent

    live = LiveBot()
    live.items += [item("iron_ingot"), item("wheat", 2)]
    live.entities = [entity("cow", 1), entity("cow", 2)]
    stale = cur.CurriculumTarget(key=stale_key, title="stale", points=0, tier=0, task="stale")
    monkeypatch.setattr(agent, "run_mc_agent", lambda *a, **kw: {"status": "answered", "actor_requests": 1})
    with BotSession("test", bot_username="D2Resume", transport=mock_transport(live)) as bot:
        supervisor = cur.CurriculumSupervisor(bot, chat_fn=lambda *a, **kw: None, runs_dir=tmp_path, duration_s=60)
        supervisor.suspended_episode = cur.SuspendedEpisode(
            target=stale, remaining_calls=5, remaining_timeout_s=60, anchor_pos=[0, 64, 0],
            reason="preempted", progress_digest="",
        )
        result = supervisor.run(max_episodes=1)
    assert result["episodes"][0]["target"] != stale_key
    assert supervisor.suspended_episode is None

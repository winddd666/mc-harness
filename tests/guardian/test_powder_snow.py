import time

import httpx
import pytest

from mc_agent.harness.events import EventSink
from mc_agent.harness.guardian import GenerationGuard


class PowderSnowBot:
    def __init__(self, *, snow_y=83):
        self.state = {
            "pos": [384782.5, 83, 322366.4], "dimension": "overworld", "last_death": None,
            "health": 19.0, "food": 17, "ready": True, "alive": True, "on_ground": True,
            "in_water": False, "in_lava": False, "is_day": True,
        }
        self.blocks = {(384782, snow_y, 322366): "powder_snow"}
        self.hits = [{"seq": 9476, "type": "hurt", "source": "freeze", "t": time.time() * 1000}]
        self.mutations = []
        self.status_updates = {}
        self.status_reads = 0
        self.move_lands = True
        self.move_timeout = False

    def call(self, endpoint, body=None, **kwargs):
        if endpoint == "status":
            self.status_reads += 1
            self.state.update(self.status_updates.get(self.status_reads, {}))
            return dict(self.state)
        if endpoint == "events":
            since = kwargs["params"]["since"]
            return {"events": [h for h in self.hits if h["seq"] > since]}
        if endpoint == "inventory":
            return {"items": []}
        if endpoint == "get_block":
            pos = tuple(body["pos"])
            name = self.blocks.get(pos, "stone" if pos[1] == 82 else "air")
            return {"name": name} if name is not None else {}
        if endpoint == "get_entities":
            return {"entities": []}
        self.mutations.append((endpoint, body))
        if endpoint == "move_to":
            if self.move_lands:
                self.state["pos"] = [body["x"], body["y"], body["z"]]
            if self.move_timeout:
                raise httpx.ReadTimeout("move response lost")
        return {"ok": True}


def run_guard(bot, entry):
    events = []
    guard = GenerationGuard(bot, EventSink(events.append), checkpoint=lambda: None)
    return getattr(guard, entry)(), events


@pytest.mark.parametrize("entry", ["poll", "stabilize_after_tools"])
@pytest.mark.parametrize("snow_y", [83, 84])
def test_bug177_early_freeze_leaves_confirmed_foot_or_head_contact(entry, snow_y):
    bot = PowderSnowBot(snow_y=snow_y)
    outcome, events = run_guard(bot, entry)

    assert [endpoint for endpoint, _ in bot.mutations] == ["move_to"]
    assert bot.mutations[0][1]["stop_on"] == ["death"]
    assert bot.state["health"] == 19.0
    incident = next(e for e in events if e["type"] == "guardian.incident")
    assert incident["reasons"] == ["freeze"]
    assert incident["actions"][0]["result"]["reason"] == "stepped_off"
    assert incident["status"]["pos"] == bot.state["pos"]
    assert outcome


@pytest.mark.parametrize("snow_y", [83, 84])
def test_bug177_chooses_supported_exit_before_leaving_snow(snow_y):
    bot = PowderSnowBot(snow_y=snow_y)
    # Three directions lead to water, a drop, or additional powder snow.
    bot.blocks.update({
        (384782, 83, 322367): "water", (384781, 82, 322366): "air",
        (384782, 83, 322365): "powder_snow",
    })
    run_guard(bot, "poll")
    assert bot.state["pos"] == [384783.5, 83, 322366.5]


@pytest.mark.parametrize("entry", ["poll", "stabilize_after_tools"])
@pytest.mark.parametrize("case", ["stale", "dry_ground", "unknown", "no_route", "water", "lava", "enemy", "mixed_hurts"])
def test_bug177_no_powder_snow_write_without_qualified_contact_and_exit(entry, case):
    bot = PowderSnowBot()
    if case == "stale":
        bot.hits[0]["t"] -= 30_000
    if case == "dry_ground":
        bot.blocks.clear()
    if case in {"unknown", "no_route"}:
        for x, z in ((384781, 322366), (384783, 322366), (384782, 322365), (384782, 322367)):
            bot.blocks[x, 83, z] = None if case == "unknown" else "powder_snow"
    if case in {"water", "lava"}:
        bot.state[f"in_{case}"] = True
    if case == "enemy":
        bot.state["nearest_hostile"] = {"name": "zombie", "dist": 3.0, "id": 4}
    if case == "mixed_hurts":
        bot.hits.append({"seq": 9477, "type": "hurt", "source": "mob_attack"})

    _, events = run_guard(bot, entry)
    if case not in {"unknown", "no_route"}:
        assert not any(e.get("action") == "escape_powder_snow" for e in events)
    if case not in {"water", "lava", "enemy", "mixed_hurts"}:
        assert bot.mutations == []


@pytest.mark.parametrize("timeout", [False, True])
def test_bug177_no_writes_to_replacement_life(timeout):
    bot = PowderSnowBot()
    bot.move_timeout = timeout
    bot.status_updates[3 if timeout else 2] = {"last_death": 123, "pos": [7, 64, 7], "busy": "move_to"}
    incident, _ = run_guard(bot, "poll")

    assert [endpoint for endpoint, _ in bot.mutations] == (["move_to"] if timeout else [])
    assert "death_or_connection_changed" in incident["reasons"]
    assert incident["status"]["pos"] == [7, 64, 7]


def test_bug177_move_success_receipt_requires_actual_landing():
    bot = PowderSnowBot()
    bot.move_lands = False
    incident, _ = run_guard(bot, "poll")

    assert incident["actions"][0]["result"]["reason"] == "snow_exit_unconfirmed"
    assert incident["actions"][0]["ok"] is False

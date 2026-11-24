import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills


@pytest.mark.parametrize(
    "terrain, iron, outcome, expected",
    [
        ("stone", 15, None, ("stone_pickaxe",) * 12),
        ("stone", 15, "broken_stone", ("stone_pickaxe",) * 12),
        ("stone", 15, "only_iron", ("iron_pickaxe",) * 12),
        ("diamond_ore", 15, None, ("iron_pickaxe", "stone_pickaxe", "stone_pickaxe")),
        ("diamond_ore", 0, None, ()),
        ("crying_obsidian", 15, "hard_block", ()),
        ("stone", 15, "hurt", ("stone_pickaxe",)),
        ("stone", 15, "pillar_hurt", ("stone_pickaxe",)),
        ("stone", 15, "equip_unconfirmed", ()),
        ("stone", 15, "legacy_unverified", ()),
        ("stone", 15, "lava", ()),
    ],
)
def test_staircase_ascent_uses_confirmed_main_hand_pickaxe(terrain, iron, outcome, expected):
    pos = [0.5, 24.0, 0.5]
    shield = {"name": "shield", "slot": 45, "durability": [320, 336]}
    tools = {
        slot: {"name": name, "slot": slot, "durability": [remaining, maximum]}
        for slot, name, remaining, maximum in (
            (36, "iron_pickaxe", iron, 250),
            (37, "stone_pickaxe", 88, 131),
            (38, "stone_pickaxe", 1 if outcome == "broken_stone" else 11, 131),
        )
        if remaining and (outcome != "only_iron" or name == "iron_pickaxe")
    }
    held = 36 if iron else 37
    digs = []
    equip_attempts = []
    cleared = set()
    blocks = {}
    steps = 4 if terrain == "stone" else 1
    for step in range(steps):
        y, z = 24 + step, -step
        blocks.update({(0, y + 2, z): terrain if step == 0 else "stone",
                       (0, y + 2, z - 1): "stone", (0, y + 1, z - 1): "stone", (0, y, z - 1): "stone"})
    if outcome == "pillar_hurt":
        blocks[(0, 23, 0)] = "stone"
        blocks[(0, 25, 0)] = "stone"
    elif outcome == "lava":
        blocks[(1, 26, 0)] = "lava"

    def handle(request):
        nonlocal held
        endpoint = request.url.path.rsplit("/", 1)[-1]
        data = json.loads(request.content) if request.content else {}
        if endpoint == "status":
            result = {"pos": pos, "on_ground": True, "health": 20, "alive": True, "ready": True}
        elif endpoint == "inventory":
            result = {"items": [*tools.values(), shield], "held": tools.get(held), "offhand": shield}
            if outcome == "legacy_unverified":
                result.pop("held")
        elif endpoint == "equip":
            assert data["slot"] == "hand"
            equip_attempts.append(data["item"])
            if outcome != "equip_unconfirmed":
                held = min(
                    (slot for slot, row in tools.items() if row["name"] == data["item"]),
                    key=lambda slot: tools[slot]["durability"][0],
                )
            result = {"held": tools.get(held)}
            if outcome == "legacy_unverified":
                result = {}
        elif endpoint == "get_block":
            cell = tuple(data["pos"])
            result = {"name": blocks.get(cell, "air") if cell not in cleared else "air"}
        elif endpoint == "dig":
            cell = tuple(data["pos"])
            name = blocks[cell]
            digs.append(tools[held]["name"])
            if outcome in {"hurt", "pillar_hurt"}:
                assert data["stop_on"] == ["hurt", "death"]
                return httpx.Response(200, json={"ok": True, "result": {"interrupted_by": "hurt"}})
            tools[held]["durability"][0] -= 1
            if not tools[held]["durability"][0]:
                del tools[held]
            cleared.add(cell)
            result = {"dug": name}
        elif endpoint == "move_to":
            assert (math.floor(data["x"]), data["y"] - 1, math.floor(data["z"])) not in cleared
            pos[:] = [data["x"], data["y"], data["z"]]
            result = {"pos": pos}
        elif endpoint == "find_blocks":
            result = {"blocks": []}
        else:
            raise AssertionError((endpoint, data))
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        vertical = "pillar" if outcome == "pillar_hurt" else "up"
        result = MacroSkills(bot).dig_staircase("north", steps, vertical, stop_on_ore=False)
        final_bag = bot.inventory()

    assert tuple(digs) == expected
    assert final_bag["offhand"] == shield
    if outcome in {"hurt", "pillar_hurt", "lava", "equip_unconfirmed", "legacy_unverified", "hard_block"} or not iron:
        reason = {
            "hurt": "hurt", "pillar_hurt": "hurt", "lava": "fluid_or_bedrock",
            "equip_unconfirmed": "pickaxe_equip_unconfirmed", "legacy_unverified": "pickaxe_equip_unconfirmed",
        }.get(outcome, "insufficient_pickaxe_tier")
        assert not result["ok"] and result["stop_reason"] == reason
        assert result["dug_count"] == result["steps_done"] == 0 and pos[1] == 24
        if outcome == "lava":
            assert equip_attempts == []
    else:
        assert result["ok"] and result["steps_done"] == steps and result["dug_count"] == len(expected)
        assert pos[1] == 24 + steps
    if iron:
        spent = expected.count("iron_pickaxe")
        assert next(row for row in final_bag["items"] if row["slot"] == 36)["durability"][0] == iron - spent
    if outcome == "broken_stone":
        assert not any(row["slot"] == 38 for row in final_bag["items"])
        assert next(row for row in final_bag["items"] if row["slot"] == 37)["durability"][0] == 77

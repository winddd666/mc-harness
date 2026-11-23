from collections import Counter
import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize(
    "scene, expected_error, fallback_writes",
    [
        ("restore", None, 2),
        ("shield_rejected", "inventory_full", 1),
        ("shield_unconfirmed", "equip_unconfirmed", 1),
        ("wrong_pickaxe_after_swap", "equip_unconfirmed", 1),
        ("shield_reply_lost", "equip_unconfirmed", 1),
        ("hand_rejected", "missing_item", 2),
        ("hand_unconfirmed", "equip_unconfirmed", 2),
        ("dies_between_writes", "life_changed", 1),
        ("dies_during_hand_equip", "life_changed", 2),
        ("no_shield", None, 2),
        ("no_shield_swap_unconfirmed", "equip_unconfirmed", 1),
        ("no_shield_stack_mismatch", "equip_unconfirmed", 1),
        ("no_shield_life_changed", "life_changed", 1),
        ("no_suitable_swap", "missing_item", 0),
        ("ordinary_equip", None, 0),
        ("already_offhand", None, 0),
    ],
)
def test_equip_restores_offhand_pickaxe_via_carried_item(scene, expected_error, fallback_writes) -> None:
    iron = {"name": "iron_pickaxe", "count": 1, "durability_used": 5}
    shield = {"name": "shield", "count": 1, "durability_used": 3}
    slots = {
        9: {"name": "stick", "count": 4},
        41: {"name": "stone_pickaxe", "count": 1, "durability_used": 57},
        44: shield,
        45: iron,
    }
    swap = shield
    if scene.startswith("no_shield"):
        slots[40] = {"name": "cobblestone", "count": 50}
        swap = slots[44] = {"name": "cobblestone", "count": 64}
    if scene == "restore":
        slots[40] = {"name": "cobblestone", "count": 50}
    if scene == "no_suitable_swap":
        slots.pop(44)
    if scene == "ordinary_equip":
        slots[44], slots[45] = slots[45], slots[44]
    held_slot = 41
    life = {"pos": [390436, 20, 390355], "t": 10, "cause": "fall"}
    writes = []
    readbacks = []

    def row(slot):
        return {**slots[slot], "slot": slot} if slot in slots else None

    def items():
        counts = Counter()
        for item in slots.values():
            counts[item["name"], item.get("durability_used")] += item["count"]
        return counts

    def ok(result):
        return httpx.Response(200, json={"ok": True, "result": result})

    def error(code):
        return httpx.Response(200, json={"ok": False, "error": {"code": code, "message": code}})

    def handler(request):
        nonlocal held_slot, life
        route = request.url.path.rsplit("/", 1)[-1]
        if route == "inventory":
            readbacks.append((row(held_slot), row(45)))
            carried = [row(slot) for slot in slots if slot != 45]
            if scene == "wrong_pickaxe_after_swap" and len(writes) == 2:
                next(item for item in carried if item["slot"] == 44)["durability_used"] = 6
            offhand = row(45)
            if scene == "no_shield_stack_mismatch" and len(writes) == 2:
                offhand["count"] = 63
            return ok({"items": carried, "held": row(held_slot), "offhand": offhand})
        if route == "status":
            return ok({"alive": True, "ready": True, "dimension": "overworld", "last_death": life})
        if route == "stop" and scene == "shield_reply_lost":
            return ok({"released": True})
        assert route == "equip"
        body = json.loads(request.content)
        writes.append((body["item"], body["slot"]))
        if body["item"] == swap["name"]:
            assert body["slot"] == "off-hand" and len(writes) == 2
            if scene == "shield_rejected":
                return error("inventory_full")
            if scene not in {"shield_unconfirmed", "no_shield_swap_unconfirmed"}:
                slots[44], slots[45] = slots[45], slots[44]
            if scene == "shield_reply_lost":
                raise httpx.RemoteProtocolError("mock lost response")
            if scene in {"dies_between_writes", "no_shield_life_changed"}:
                life = {**life, "t": 11}
            return ok({"equipped": swap})
        if slots.get(44) != iron or scene == "hand_rejected":
            return error("missing_item")
        if scene != "hand_unconfirmed":
            held_slot = 44
        if scene == "dies_during_hand_equip":
            life = {**life, "t": 11}
        return ok({"held": iron})

    before = items()
    requested_slot = "off-hand" if scene == "already_offhand" else "hand"
    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = json.loads(McToolset(bot).registry().execute({
            "function": {"name": "mc_equip", "arguments": json.dumps({"item": "iron_pickaxe", "slot": requested_slot})},
        }))
    fallback = [(swap["name"], "off-hand"), ("iron_pickaxe", "hand")]
    assert writes == [("iron_pickaxe", requested_slot)] + fallback[:fallback_writes]
    assert items() == before
    assert result["ok"] is (expected_error is None)
    if expected_error:
        assert result["error"]["code"] == expected_error
    if scene in {"restore", "no_shield"}:
        assert result["result"]["held"] == row(44) and result["result"]["offhand"] == row(45)
        assert len(readbacks) >= 2 and readbacks[-1] == (row(44), row(45))
        assert slots[44] == iron and slots[45] == swap
    if scene == "hand_rejected":
        assert row(44)["name"] == "iron_pickaxe" and row(45)["name"] == "shield"
    if scene == "already_offhand":
        assert result["already_equipped"] is True
    if scene == "ordinary_equip":
        assert not readbacks

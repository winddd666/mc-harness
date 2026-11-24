import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.mc_tools import McToolset


@pytest.mark.parametrize("item,slot,server_slot,mode", [
    ("iron_helmet", "head", "head", "carried"),
    ("iron_chestplate", "chest", "torso", "carried"),
    ("iron_leggings", "legs", "legs", "carried"),
    ("iron_boots", "feet", "feet", "carried"),
    ("diamond_boots", "feet", "feet", "carried"),
    *(
        ("iron_helmet", "head", "head", mode)
        for mode in ("equipped", "unconfirmed", "no_slot", "short_count", "wrong_slot")
    ),
])
def test_craft_gear_equips_owned_armor_when_materials_are_short(item, slot, server_slot, mode):
    piece = {"name": item, "count": 1, "durability_used": 10}
    inventory_slot = "chest" if server_slot == "torso" else server_slot
    armor = {inventory_slot: piece if mode == "equipped" else None}
    bag = [] if mode == "equipped" else [piece.copy()]
    equip_requests = []

    def handle(request):
        route = request.url.path.rsplit("/", 1)[-1]
        if route == "inventory":
            result = {"items": bag, "armor": armor}
        elif route == "equip":
            body = json.loads(request.content)
            assert body == {"item": item, "slot": server_slot}
            equip_requests.append(body)
            if mode != "unconfirmed":
                armor[inventory_slot] = bag.pop()
            result = {"equipped": item}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    requested_slot = {"no_slot": None, "wrong_slot": "off-hand"}.get(mode, slot)
    count = 2 if mode == "short_count" else 1
    with BotSession("offline", transport=httpx.MockTransport(handle)) as bot:
        tools = McToolset(bot)
        result = json.loads(tools.mc_skill_craft_gear(item, count=count, equip_slot=requested_slot))

    if mode in {"no_slot", "short_count", "wrong_slot"}:
        assert not result["ok"] and result["error"] == "missing_ingredients" and not equip_requests
        return
    assert result["already_owned"] and result["gained"] == 0 and result["owned_count"] == 1
    assert len(equip_requests) == int(mode != "equipped")
    if mode == "unconfirmed":
        assert not result["ok"] and result["equip_error"]["code"] == "equip_unconfirmed"
    else:
        assert result["ok"] and result["equipped_slot"] == server_slot
        assert result["equipped_item"] == armor[inventory_slot] == piece

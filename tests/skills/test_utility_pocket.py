import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.harness.world_memory import WorldMemory
from mc_agent.skills import MacroSkills


@pytest.mark.parametrize(
    "block, job_dimension, writes",
    [
        ("furnace", "overworld", []),
        ("furnace", None, []),
        ("blast_furnace", None, []),
        ("smoker", None, []),
        ("crafting_table", None, []),
        ("barrel", None, []),
        ("blue_shulker_box", None, []),
        ("unknown", None, []),
        ("stone", "overworld", []),
        ("stone", "the_nether", ["dig", "place"]),
        ("stone", None, ["dig", "place"]),
        ("air", None, ["place"]),
    ],
)
def test_carving_utility_pocket_does_not_replace_existing_workstations(block, job_dimension, writes):
    pocket = [384654, 40, 337602]
    supporting_floor = [pocket[0], pocket[1] - 1, pocket[2]]
    memory = WorldMemory()
    if job_dimension:
        memory.register_conversion_job(
            pos=pocket, dim=job_dimension, input_item="raw_iron", output_item="iron_ingot", count=3,
            kind="sync_furnace", auto_save=False,
        )
    current_wall = block
    operations = []

    def handler(request):
        nonlocal current_wall
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "get_block":
            name = "stone" if body["pos"] == supporting_floor else "air"
            if body["pos"] == pocket:
                name = current_wall
            result = {"name": name}
        elif route == "inventory":
            result = {"items": []}
        elif route == "dig":
            assert body["pos"] == pocket
            operations.append(route)
            result = {"dug": current_wall}
            current_wall = "air"
        elif route == "place":
            assert body == {"item": "crafting_table", "pos": pocket} and current_wall == "air"
            operations.append(route)
            current_wall = body["item"]
            result = {"placed": current_wall, "pos": pocket}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        skills.world_memory = memory
        result = skills._carve_and_place_table(384653, 40, 337602)

    assert operations == writes
    assert current_wall == ("crafting_table" if writes else block)
    if writes:
        assert result["ok"] and result["carved_pocket"] == pocket
    else:
        assert result is None
    if job_dimension:
        assert memory.get_in_conversion_counts(dim=job_dimension) == {"iron_ingot": 3}

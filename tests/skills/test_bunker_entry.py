import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills import MacroSkills
from mc_agent.skills.macro import escape_unstick


@pytest.mark.parametrize(
    "scene, dug_count, roof, inside",
    [
        ("settled", 3, True, True),
        ("wall_boundary", 3, True, True),
        ("outside_after_roof", 3, True, False),
        ("airborne_before_dig", 0, False, False),
        ("airborne_after_dig", 1, False, False),
        ("interrupted_by_hurt", 1, False, False),
        ("interrupted_by_death", 1, False, False),
        ("new_life_before_roof", 3, False, False),
        ("new_life_after_roof", 3, True, False),
    ],
)
def test_urgent_bunker_requires_current_grounded_entry_through_sealing(monkeypatch, scene, dug_count, roof, inside):
    monkeypatch.setattr(escape_unstick.time, "sleep", lambda _: None)
    x, y, z = 425173, 63, 342995
    pos = [x + 0.5, y, z + 0.5]
    shaft = [[x, cy, z] for cy in range(y - 1, y - 4, -1)]
    roof_pos = shaft[0]
    origin = {"t": 17}
    last_death = origin
    grounded = True
    dug = []
    placed = []
    inventory_reads = 0
    status_reads = 0

    def handler(request):
        nonlocal grounded, last_death, inventory_reads, status_reads
        route = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content else {}
        if route == "inventory":
            inventory_reads += 1
            if scene == "new_life_before_roof" and inventory_reads == 2:
                last_death = {"t": 18}
            result = {"items": [{"name": "dirt", "count": 28 - len(placed)}]}
        elif route == "status":
            status_reads += 1
            if scene == "airborne_before_dig" and status_reads == 2:
                grounded = False
            result = {"pos": pos, "alive": True, "ready": True, "on_ground": grounded,
                      "last_death": last_death, "dimension": "overworld"}
        elif route == "get_block":
            cell = body["pos"]
            result = {"name": "dirt" if cell in placed else ("air" if cell in dug else "sand")}
        elif route == "dig":
            cell = body["pos"]
            assert cell == shaft[len(dug)] and body["stop_on"] == ["hurt", "death"]
            dug.append(cell)
            pos[1] = cell[1]
            if scene == "airborne_after_dig":
                grounded = False
            result = {"dug": "sand"}
            if scene.startswith("interrupted_by_") and len(dug) == 1:
                result["interrupted_by"] = scene.removeprefix("interrupted_by_")
        elif route == "place":
            assert body == {"item": "dirt", "pos": roof_pos}
            placed.append(body["pos"])
            if scene in {"wall_boundary", "outside_after_roof"}:
                pos[0] = x + (0.7 if scene == "wall_boundary" else 0.71)
                pos[2] = z + 0.7
            if scene == "new_life_after_roof":
                last_death = {"t": 18}
            result = {"placed": "dirt"}
        else:
            raise AssertionError(route)
        return httpx.Response(200, json={"ok": True, "result": result})

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        result = MacroSkills(bot).dig_safety_bunker(urgent=True)

    assert dug == shaft[:dug_count] and placed == ([roof_pos] if roof else [])
    assert result.get("roof_placed", False) is roof
    assert result.get("inside_shaft", False) is inside and result["ok"] is inside
    assert len(result.get("dug", [])) == dug_count
    if scene.startswith("new_life_") or scene == "interrupted_by_death":
        assert result["life_unavailable"] is True and result["requires_replan"] is True

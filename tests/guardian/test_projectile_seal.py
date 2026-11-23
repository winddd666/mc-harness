from tests.guardian._common import *  # noqa: F401,F403


@pytest.mark.parametrize("wall", ["placed", "existing"])
@pytest.mark.parametrize("shooting_lane", ["covered", "flanking", "flanking_with_exit", "scan_timeout", "drifted"])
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
    if shooting_lane in {"flanking", "scan_timeout"}:
        assert result["reason"] == "no_safe_retreat" and result["seal"]["reason"] == "projectile_seal_unconfirmed"
    if shooting_lane == "drifted":
        assert result["reason"] == "retreat_position_changed"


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

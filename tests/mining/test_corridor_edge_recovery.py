"""W52 ARCH-002 / BUG-226: recover a dry stair edge within the same slice."""

import json
import math

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import ShaftEdge
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize("case", ["departure", "batch", "pulse", "grounded", "cross_cell", "corner", "wet", "busy", "hurt", "unrecorded", "no_support"])
def test_return_collar_recovers_only_a_verified_dry_stair_edge(monkeypatch, case):
    monkeypatch.setattr("mc_agent.skills.mining_dfs.time.sleep", lambda _: None)
    route = [(0, 35 + i, 10116 + i) for i in range(7)]
    if case == "corner":
        route = [route[0], route[1], (1, 37, 10117), (2, 38, 10117)]
    start, end = route[0], route[-1]
    # After a failed ascent the feet are near the edge of a higher step.
    edge_pos = [0.5, 35.7, 10117.05 if case == "cross_cell" else 10116.9]
    world = _MockMineWorld(start_pos=(0.5, 35, 10116.5), surface_y=80, dimension="overworld")
    for x, y, z in route:
        for dy in (0, 1, 2):
            world.blocks[x, y + dy, z] = "air"
    if case == "no_support":
        world.blocks[(0, 34, 10116)] = "air"
        world.blocks[(0, 35, 10117)] = "air"
    stuck = case != "batch"
    if case == "grounded":
        edge_pos[1] = 35.0
    if stuck:
        world.pos[:] = edge_pos
    recovery_moves = []
    pulses = []
    moves = []
    status_reads = 0

    def handler(request):
        nonlocal stuck, status_reads
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "move_to":
            args = json.loads(request.content)
            target = tuple(math.floor(args[axis]) for axis in "xyz")
            moves.append(target)
            if case == "batch" and len(moves) == 1:
                stuck = True
                world.pos[:] = edge_pos
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
            if args.get("range") == 0:
                recovery_moves.append(target)
                assert args["stop_on"] == ["hurt", "death"]
                assert args["timeout"] <= 1000
                if case == "pulse":
                    return httpx.Response(200, json={"ok": True, "result": {"pos": world.pos}})
                stuck = False
                world.pos[:] = [args["x"], float(args["y"]), args["z"]]
                return httpx.Response(200, json={"ok": True, "result": {"pos": world.pos}})
            if stuck:
                return httpx.Response(200, json={"ok": False, "error": {"code": "path_not_found"}})
        if endpoint == "control" and case == "pulse" and stuck:
            args = json.loads(request.content)
            assert args["stop_on"] == ["hurt", "death"] and args["ms"] <= 160
            pulses.append(args)
            x, y, z = recovery_moves[-1]
            world.pos[:] = [x + 0.5, float(y), z + 0.5]
            stuck = False
            return httpx.Response(200, json={"ok": True, "result": {"pos": world.pos}})
        response = world.handler(request)
        if endpoint == "status":
            status_reads += 1
        if endpoint == "status" and stuck:
            body = response.json()
            body["result"].update(
                on_ground=case == "grounded", in_water=case == "wet" and status_reads >= 3, busy=case == "busy",
            )
            if case == "hurt" and status_reads >= 3:
                body["result"]["health"] = 18
            return httpx.Response(200, json=body)
        return response

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(kind="collar", anchor=end, parent_id=None, edge_from_parent=None, branches=[])
        engine.collar_node_id = collar.node_id
        engine._create_node(
            kind="spine", anchor=start, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "north", route[::-1]), branches=[],
        )
        if case != "unrecorded":
            for cell in route:
                engine._record_corridor(cell)
        if case == "unrecorded":
            engine.known_corridor_positions.clear()
        result = engine.run(action="return_collar", max_duration_s=20)

    if case in {"departure", "batch", "pulse", "grounded", "cross_cell", "corner"}:
        assert result["stop_reason"] == "returned_to_collar", result
        assert result["collar_reached"] is True
        assert len(recovery_moves) == 1
        assert recovery_moves[0] in route[:2]
        assert result["pos_after"] == [end[0] + 0.5, float(end[1]), end[2] + 0.5]
    else:
        assert not result["collar_reached"]
        assert not recovery_moves
    assert bool(pulses) is (case == "pulse")
    assert not world.dig_log and not world.place_log


@pytest.mark.parametrize("ingots,raw,ore,expected", [
    (1, 0, 0, True), (2, 0, 0, True), (3, 0, 0, False),
    (1, 1, 0, False), (1, 0, 1, True), (2, 0, 1, True),
])
def test_iron_supply_receipt_does_not_request_empty_smelt(ingots, raw, ore, expected):
    from mc_agent.skills.mining.layer_replan import _LayerReplanMixin

    report = {"ok": False, "stop_reason": "movement_not_confirmed"}
    items = [{"name": name, "count": count} for name, count in
             (("iron_ingot", ingots), ("raw_iron", raw), ("iron_ore", ore)) if count]
    _LayerReplanMixin._report_target_inventory(
        report, {"items": items}, ("raw_iron", "iron_ore"), 3, target="iron",
    )
    assert ("iron_supply_hint" in report) is expected
    if expected:
        hint = report["iron_supply_hint"]
        assert hint["missing_iron"] == max(0, 3 - ingots - ore)
        if hint["missing_iron"]:
            assert hint["retry_with"] == {
                "action": "explore", "target": "iron", "target_y": 16, "goal_count": hint["missing_iron"],
            }
        else:
            assert "retry_with" not in hint
        if ore:
            assert hint["smeltable_items"] == {"iron_ore": ore}
        assert "不要空烧" in hint["message"]
    assert report["stop_reason"] == "movement_not_confirmed"

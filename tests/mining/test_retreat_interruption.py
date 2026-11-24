from __future__ import annotations

import json

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import MiningDFSEngine, ShaftEdge
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize(
    ("movement", "cause", "completed_hops", "reported_pos"),
    [
        ("control", "hurt", 0, [1.9, 26.4, 0.5]),
        ("control", "hurt", 1, None),
        ("move_to", "hurt", 0, [1.9, 26.0, 0.5]),
        ("move_to", "death", 0, None),
    ],
)
def test_flee_stops_on_interruption_during_shaft_retreat(
    tmp_path, monkeypatch, movement, cause, completed_hops, reported_pos,
) -> None:
    """W36 HY3 interrupted a stair jump and W37 GLM HY6 interrupted a level step."""
    start = (2.5, 26.0, 0.5)
    middle = (1.5, 27.0, 0.5)
    jumping = movement == "control"
    world = _MockMineWorld(start_pos=start, surface_y=64, dimension="overworld" if jumping else "the_nether")
    anchors = [(0, 28, 0), (1, 27, 0), (2, 26, 0)] if jumping else [(0, 26, 0), (1, 26, 0), (2, 26, 0)]
    for x, y, z in anchors:
        world.blocks[x, y, z] = world.blocks[x, y + 1, z] = "air"

    moves = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal moves
        assert moves <= completed_hops, "retreat called the API after the interrupted movement"
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"control", "move_to"}:
            assert endpoint == movement
            payload = json.loads(request.content)
            assert payload["stop_on"] == ["hurt", "death"]
            if jumping:
                assert payload["jump"] is True
            else:
                assert payload["range"] == 0.35
            moves += 1
            if moves > completed_hops:
                result = {"interrupted_by": cause}
                if reported_pos is not None:
                    result["pos"] = reported_pos
                return httpx.Response(200, json={"ok": True, "result": result})
            world.pos = list(middle)
        return world.handler(request)

    sealed = []

    def seal_choke(choke, cache, *, allow_corridor):
        assert moves <= completed_hops, "retreat sealed after the interrupted movement"
        sealed.extend(choke)
        return choke

    with BotSession("tok", bot_username="RetreatBot", transport=httpx.MockTransport(handler)) as bot:
        skills = MacroSkills(bot)
        engine = MiningDFSEngine(skills, ledger_path=tmp_path / "ledger.json")
        skills._mining_dfs = engine
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(
            kind="collar", anchor=anchors[0], parent_id=None, edge_from_parent=None, branches=[],
        )
        engine.collar_node_id = collar.node_id
        parent = collar
        for anchor in anchors[1:]:
            parent = engine._create_node(
                kind="spine", anchor=anchor, parent_id=parent.node_id,
                edge_from_parent=ShaftEdge(
                    "stair_down" if jumping else "spine_forward", "east", [parent.anchor, anchor],
                ),
                branches=[],
            )
        confirmed_node = parent.node_id - completed_hops
        monkeypatch.setattr(engine, "_seal_breach", seal_choke)
        receipt = skills.flee_hostiles(urgent=True, max_duration_s=30)

    assert moves == completed_hops + 1
    assert receipt["mode"] == "retreat_shaft"
    assert receipt["ok"] is False
    assert receipt["requires_replan"] is True
    stop_reason = "life_changed" if cause == "death" else "hurt"
    assert receipt["reason"] == receipt["stop_reason"] == receipt["interrupted_by"] == stop_reason
    assert receipt["pos_before"] == list(start)
    assert receipt["pos_after"] == reported_pos
    if reported_pos is None:
        assert receipt["last_confirmed_pos"] == list(middle if completed_hops else start)
    assert receipt["hops"] == completed_hops
    assert receipt["active_node_id"] == engine.active_node_id == confirmed_node
    assert sealed == ([(2, y, 0) for y in (26, 27, 28)] if completed_hops else [])
    assert receipt["sealed"] == len(sealed)

from __future__ import annotations

import json
import time

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining._budget import _BudgetSession
from mc_agent.skills.mining_dfs import MiningDFSEngine, ShaftEdge
from tests.mining._common import _MockMineWorld


@pytest.mark.parametrize(
    ("completed_hops", "reported_pos"),
    [(0, [1.9, 26.4, 0.5]), (1, None)],
)
def test_retreat_stops_on_hurt_during_recorded_jump(
    tmp_path, monkeypatch, completed_hops, reported_pos,
) -> None:
    """The W36 HY3 flee jump returned interrupted_by=hurt while climbing a recorded stair."""
    start = (2.5, 26.0, 0.5)
    middle = (1.5, 27.0, 0.5)
    world = _MockMineWorld(start_pos=start, surface_y=64)
    anchors = [(0, 28, 0), (1, 27, 0), (2, 26, 0)]
    for x, y, z in anchors:
        world.blocks[x, y, z] = world.blocks[x, y + 1, z] = "air"

    jumps = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal jumps
        assert jumps <= completed_hops, "retreat called the API after the interrupted jump"
        if request.url.path.endswith("/control"):
            payload = json.loads(request.content)
            assert payload["jump"] is True
            assert payload["stop_on"] == ["hurt", "death"]
            jumps += 1
            if jumps > completed_hops:
                return httpx.Response(
                    200, json={"ok": True, "result": {"interrupted_by": "hurt", "pos": reported_pos}},
                )
            world.pos = list(middle)
        return world.handler(request)

    sealed = []

    def seal_choke(choke, cache, *, allow_corridor):
        assert jumps <= completed_hops, "retreat sealed after the interrupted jump"
        sealed.extend(choke)
        return choke

    with BotSession("tok", bot_username="RetreatBot", transport=httpx.MockTransport(handler)) as bot:
        budget = _BudgetSession(bot, time.monotonic() + 30)
        engine = MiningDFSEngine(MacroSkills(budget.session), ledger_path=tmp_path / "ledger.json")
        engine._budget_session = budget
        engine._deadline = budget.deadline
        collar = engine._create_node(
            kind="collar", anchor=anchors[0], parent_id=None, edge_from_parent=None, branches=[],
        )
        engine.collar_node_id = collar.node_id
        parent = collar
        for anchor in anchors[1:]:
            parent = engine._create_node(
                kind="spine", anchor=anchor, parent_id=parent.node_id,
                edge_from_parent=ShaftEdge("stair_down", "east", [parent.anchor, anchor]), branches=[],
            )
        confirmed_node = parent.node_id - completed_hops
        monkeypatch.setattr(engine, "_seal_breach", seal_choke)
        receipt = engine.retreat_into_shaft()

    assert jumps == completed_hops + 1
    assert receipt["mode"] == "retreat_shaft"
    assert receipt["ok"] is False
    assert receipt["requires_replan"] is True
    assert receipt["reason"] == receipt["stop_reason"] == receipt["interrupted_by"] == "hurt"
    assert receipt["pos_before"] == list(start)
    assert receipt["pos_after"] == (reported_pos if reported_pos is not None else list(middle))
    assert receipt["hops"] == completed_hops
    assert receipt["active_node_id"] == engine.active_node_id == confirmed_node
    assert sealed == ([(2, y, 0) for y in (26, 27, 28)] if completed_hops else [])
    assert receipt["sealed"] == len(sealed)

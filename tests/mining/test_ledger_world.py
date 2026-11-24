import json
import pathlib
from unittest.mock import Mock

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import MiningDFSEngine, ShaftEdge, WorldLedger
from tests.mining._common import _MockMineWorld


OLD_COLLAR = (431188, 72, 384424)
NEW_COLLAR = (-11032, 68, -10810)


def test_legacy_ore_records_use_current_mining_tier(tmp_path):
    ore, gold, custom = (1, 15, 0), (2, 15, 0), (3, 15, 0)
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({"discovered_ores": [
        {"pos": ore, "block": "ancient_debris", "required_tier": 2},
        {"pos": gold, "block": "nether_gold_ore", "required_tier": 2},
        {"pos": custom, "block": "example:custom_ore", "required_tier": 5},
    ]}), encoding="utf-8")

    ledger = WorldLedger(path)
    assert {pos: data["required_tier"] for pos, data in ledger.discovered_ores.items()} == {
        ore: 4, gold: 1, custom: 5,
    }
    assert all(data.get("from_disk") for data in ledger.discovered_ores.values())


def test_same_engine_return_and_retreat_do_not_use_another_dimensions_shaft(tmp_path):
    world = _MockMineWorld(
        start_pos=(0.5, 26.0, 0.5), surface_y=64, dimension="overworld",
    )
    collar_cell, lower_cell = (1, 27, 0), (0, 26, 0)

    def status_only(request):
        assert request.url.path.rsplit("/", 1)[-1] in {"status", "get_block"}, "foreign shaft dispatched movement"
        return world.handler(request)

    with BotSession("offline", transport=httpx.MockTransport(status_only)) as bot:
        skills = MacroSkills(bot)
        engine = MiningDFSEngine(skills, ledger_path=tmp_path / "ledger.json")
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(
            kind="collar", anchor=collar_cell, parent_id=None, edge_from_parent=None, branches=[],
        )
        engine.collar_node_id = collar.node_id
        engine.collar_ceiling_y = collar.anchor[1] + 30
        lower = engine._create_node(
            kind="spine", anchor=lower_cell, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("stair_down", "west", [collar_cell, lower_cell]), branches=[],
        )
        engine.exhausted_collars.append(OLD_COLLAR)
        assert engine.is_inside_shaft()

        world.dimension = "minecraft:the_nether"
        assert not engine.is_inside_shaft()
        assert engine.retreat_into_shaft(seal_behind=False)["reason"] == "shaft_dimension_changed"
        assert engine._navigate_to_node(collar.node_id, min_hp_ref=[20.0]) == (False, "shaft_dimension_changed")
        result = engine.run(action="climb_out")
        assert result["climb"]["recorded_collar_y"] is None
        assert result["climb"]["target_y"] == lower_cell[1]
        result = engine.run(action="return_collar")
        assert result["stop_reason"] == "no_collar_recorded"
        assert result["tree"]["exhausted_collars"] == []
        assert not engine._is_self_cavity([lower_cell])
        assert engine.run(action="status")["tree"]["node_count"] == 0
        engine.exhausted_collars.append(NEW_COLLAR)

        world.dimension = None
        assert not engine.is_inside_shaft()
        receipt = engine.run(action="status")
        assert receipt["stop_reason"] == "dimension_unconfirmed"
        assert "tree" not in receipt

        world.dimension = "world"
        result = engine.run(action="status")
        assert result["tree"]["active_node_id"] == lower.node_id
        assert result["tree"]["exhausted_collars"] == [list(OLD_COLLAR)]
        assert engine._is_self_cavity([lower_cell])
        assert engine.is_inside_shaft()

        world.dimension = "the_nether"
        assert engine.run(action="status")["tree"]["exhausted_collars"] == [list(NEW_COLLAR)]


def test_dimension_loss_during_return_stops_recovery_without_exposing_old_tree(tmp_path):
    world = _MockMineWorld(start_pos=(0.5, 26.0, 0.5), surface_y=64, dimension="overworld")
    collar_cell, lower_cell = (1, 26, 0), (0, 26, 0)

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in {"control", "move_to", "dig", "place"}:
            assert endpoint == "move_to" and world.dimension == "overworld"
            world.dimension = None
            return httpx.Response(200, json={"ok": True, "result": {}})
        return world.handler(request)

    with BotSession("offline", transport=httpx.MockTransport(handler)) as bot:
        engine = MiningDFSEngine(MacroSkills(bot), ledger_path=tmp_path / "ledger.json")
        assert engine.run(action="status")["ok"]
        collar = engine._create_node(
            kind="collar", anchor=collar_cell, parent_id=None, edge_from_parent=None, branches=[],
        )
        engine.collar_node_id = collar.node_id
        lower = engine._create_node(
            kind="spine", anchor=lower_cell, parent_id=collar.node_id,
            edge_from_parent=ShaftEdge("spine_forward", "west", [collar_cell, lower_cell]), branches=[],
        )
        result = engine.run(action="return_collar")

    assert world.dimension is None
    assert result["stop_reason"] == "life_changed"
    assert result["tree"] == {}
    assert engine.active_node_id == lower.node_id


def test_first_confirmed_dimension_drops_unconfirmed_in_memory_coordinates():
    world = _MockMineWorld()
    with BotSession("offline", transport=httpx.MockTransport(world.handler)) as bot:
        engine = MacroSkills(bot).mining_dfs
        assert engine.run(action="status")["ok"]
        engine._record_corridor(OLD_COLLAR)
        assert engine._is_self_cavity([OLD_COLLAR])

        world.dimension = "minecraft:overworld"
        assert engine.run(action="status")["ok"]
        assert not engine._is_self_cavity([OLD_COLLAR])
        assert engine.matches_dimension({"dimension": "world"})
        assert not engine.matches_dimension({"dimension": None})


class _StatusTransport(httpx.BaseTransport):
    def __init__(self, dimension):
        self.dimension = dimension

    def handle_request(self, request):
        assert request.url.path.endswith("/status")
        return httpx.Response(200, json={"ok": True, "result": {"dimension": self.dimension}})


def _open_engine(endpoint, username="OB4", dimension="overworld"):
    with BotSession("offline", bot_username=username, base_url=endpoint, transport=_StatusTransport(dimension)) as bot:
        engine = MiningDFSEngine(MacroSkills(bot))
        engine.run(action="status")
        return engine


@pytest.mark.parametrize("endpoint, world_id", [
    ("https://world-b.invalid/api/v1", None),
    ("https://world-a.invalid/world-b/api/v1", None),
    ("https://world-a.invalid/api/v1", "replacement-map"),
])
def test_world_change_keeps_old_corridor_and_collar_out_of_relocation(monkeypatch, tmp_path, endpoint, world_id):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MC_WORLD_ID", raising=False)
    if world_id is not None:
        monkeypatch.setenv("MC_WORLD_ID", "original-map")
    old = _open_engine("https://world-a.invalid/api/v1")
    old.ledger.record_corridor(OLD_COLLAR)
    old.ledger.record_exhausted_collar(OLD_COLLAR)
    assert old.ledger.save()

    if world_id is not None:
        monkeypatch.setenv("MC_WORLD_ID", world_id)
    new = _open_engine(endpoint)
    tunnel = Mock(return_value={"end_anchor": NEW_COLLAR, "waypoints": [NEW_COLLAR], "steps_done": 4})
    monkeypatch.setattr(new, "_find_solid_collar_candidates", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(new, "_dig_level_edge", tunnel)

    assert new._relocate_to_fresh_collar_site(NEW_COLLAR) == NEW_COLLAR
    assert tunnel.call_args.kwargs["direction"] == "north"
    assert not new._is_self_cavity([OLD_COLLAR])
    assert not new.exhausted_collars
    assert old.ledger.path != new.ledger.path


def test_same_world_restart_restores_ledger_for_the_same_bot(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MC_WORLD_ID", "persistent-map")
    old = _open_engine("https://world-a.invalid/api/v1/")
    old.ledger.record_corridor(OLD_COLLAR)
    old.ledger.upsert_shaft({"collar_anchor": OLD_COLLAR})
    old.ledger.record_exhausted_collar(OLD_COLLAR)
    assert old.ledger.save()

    restarted = _open_engine("https://world-a.invalid:443/api/v1")
    assert restarted.ledger.path == old.ledger.path
    assert restarted._is_self_cavity([OLD_COLLAR])
    assert restarted.exhausted_collars == [OLD_COLLAR]
    assert restarted.ledger.saved_shafts == [
        {"collar_anchor": list(OLD_COLLAR), "from_disk": True, "retired": True},
    ]
    other_bot = _open_engine("https://world-a.invalid/api/v1", username="OB5")
    assert other_bot.ledger.path != old.ledger.path
    assert not other_bot._is_self_cavity([OLD_COLLAR])


def test_unscoped_legacy_ledger_is_preserved_but_not_adopted(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MC_WORLD_ID", raising=False)
    legacy_path = pathlib.Path(".state/world_ledger_OB4.json")
    legacy = WorldLedger(legacy_path)
    legacy.record_corridor(OLD_COLLAR)
    assert legacy.save()
    original = legacy_path.read_bytes()

    engine = _open_engine("https://world-a.invalid/api/v1")
    unpartitioned = WorldLedger(engine._ledger_base_path)
    unpartitioned.record_corridor(OLD_COLLAR)
    unpartitioned.record_exhausted_collar(OLD_COLLAR)
    assert unpartitioned.save()
    unpartitioned_contents = unpartitioned.path.read_bytes()

    engine = _open_engine("https://world-a.invalid/api/v1")
    assert not engine._is_self_cavity([OLD_COLLAR])
    assert engine.exhausted_collars == []
    engine.ledger.record_corridor(NEW_COLLAR)
    assert engine.ledger.save()
    assert legacy_path.read_bytes() == original
    assert unpartitioned.path.read_bytes() == unpartitioned_contents


def test_same_endpoint_and_map_restart_only_loads_current_dimension(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MC_WORLD_ID", "persistent-map")
    endpoint = "https://world-a.invalid/api/v1"
    overworld = _open_engine(endpoint)
    overworld.ledger.record_corridor(OLD_COLLAR)
    overworld.ledger.record_exhausted_collar(OLD_COLLAR)
    assert overworld.ledger.save()

    nether = _open_engine(endpoint, dimension="minecraft:the_nether")
    assert nether.ledger.path != overworld.ledger.path
    assert nether.exhausted_collars == []
    assert not nether._is_self_cavity([OLD_COLLAR])
    nether.ledger.record_corridor(NEW_COLLAR)
    nether.ledger.record_exhausted_collar(NEW_COLLAR)
    assert nether.ledger.save()

    restarted = _open_engine(endpoint, dimension="world_nether")
    assert restarted.ledger.path == nether.ledger.path
    assert restarted.exhausted_collars == [NEW_COLLAR]
    assert restarted._is_self_cavity([NEW_COLLAR])
    assert not restarted._is_self_cavity([OLD_COLLAR])
    assert _open_engine(endpoint, dimension="minecraft:overworld").exhausted_collars == [OLD_COLLAR]
    for dimension in (None, "unknown"):
        unconfirmed = _open_engine(endpoint, dimension=dimension)
        assert unconfirmed.ledger.path is None
        assert unconfirmed.exhausted_collars == []
        assert not unconfirmed.ledger.save()


def test_mock_transport_never_uses_persistent_ledger(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    transport = httpx.MockTransport(lambda _request: pytest.fail("unexpected HTTP request"))
    with BotSession("offline", bot_username="OB4", transport=transport) as bot:
        assert MiningDFSEngine(MacroSkills(bot)).ledger.path is None

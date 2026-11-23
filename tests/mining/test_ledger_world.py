import pathlib
from unittest.mock import Mock

import httpx
import pytest

from mc_agent.bot import BotSession
from mc_agent.skills.library import MacroSkills
from mc_agent.skills.mining_dfs import MiningDFSEngine, WorldLedger


OLD_COLLAR = (431188, 72, 384424)
NEW_COLLAR = (-11032, 68, -10810)


def _open_engine(endpoint, username="OB4"):
    with BotSession("offline", bot_username=username, base_url=endpoint) as bot:
        return MiningDFSEngine(MacroSkills(bot))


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
    assert not engine._is_self_cavity([OLD_COLLAR])
    engine.ledger.record_corridor(NEW_COLLAR)
    assert engine.ledger.save()
    assert legacy_path.read_bytes() == original


def test_mock_transport_never_uses_persistent_ledger(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    transport = httpx.MockTransport(lambda _request: pytest.fail("unexpected HTTP request"))
    with BotSession("offline", bot_username="OB4", transport=transport) as bot:
        assert MiningDFSEngine(MacroSkills(bot)).ledger.path is None

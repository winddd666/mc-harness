"""Unit tests for mc_skill_barter_piglin safety guards and bartering loop."""

from __future__ import annotations

from typing import Any

from mc_agent.skills.macro.piglin_barter import barter_with_piglin


class _FakeBot:
    def __init__(self, *, gold_armor: bool = True, brute: bool = False, gold: int = 4) -> None:
        self.gold_armor = gold_armor
        self.brute = brute
        self.gold = gold
        self.crying = 0
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def status(self) -> dict[str, Any]:
        return {
            "alive": True,
            "health": 20.0,
            "in_lava": False,
            "equipment": {"feet": {"name": "golden_boots"}} if self.gold_armor else {},
        }

    def inventory(self) -> dict[str, Any]:
        items = [{"name": "gold_ingot", "count": self.gold}]
        if self.crying:
            items.append({"name": "crying_obsidian", "count": self.crying})
        return {"items": items}

    def call(self, endpoint: str, body: dict[str, Any], **_: Any) -> dict[str, Any]:
        self.calls.append((endpoint, body))
        if endpoint == "get_entities":
            ents = [{"id": 77, "name": "piglin", "dist": 4.0, "pos": [10, 64, 10]}]
            if self.brute:
                ents.append({"id": 88, "name": "piglin_brute", "dist": 6.0, "pos": [12, 64, 10]})
            return {"entities": ents}
        if endpoint == "drop" and body.get("item") == "gold_ingot":
            self.gold -= 1
            self.crying += 1
            return {"ok": True}
        return {"ok": True}


def test_barter_refuses_without_gold_armor() -> None:
    bot = _FakeBot(gold_armor=False)
    res = barter_with_piglin(bot, None, gold_count=2)
    assert res["ok"] is False
    assert res["error"] == "missing_gold_armor"


def test_barter_refuses_when_piglin_brute_nearby() -> None:
    bot = _FakeBot(gold_armor=True, brute=True)
    res = barter_with_piglin(bot, None, gold_count=2)
    assert res["ok"] is False
    assert res["error"] == "piglin_brute_nearby"


def test_barter_trades_gold_and_reports_gained_loot(monkeypatch: Any) -> None:
    clock = [100.0]
    def _fake_sleep(dt: float) -> None:
        clock[0] += float(dt)
    monkeypatch.setattr("mc_agent.skills.macro.piglin_barter.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("mc_agent.skills.macro.piglin_barter.time.sleep", _fake_sleep)
    bot = _FakeBot(gold_armor=True, brute=False, gold=2)
    res = barter_with_piglin(bot, None, gold_count=2)
    assert res["ok"] is True
    assert res["bartered_gold"] == 2
    assert res["gained"].get("crying_obsidian") == 2

"""Tests for desperate subcortical counterattack fallback when retreat is blocked."""

from __future__ import annotations

from types import SimpleNamespace

from mc_agent.harness.guardian.desperate_combat import (
    maybe_run_desperate_counterattack,
    should_trigger_desperate_counterattack,
)


def test_triggers_on_no_safe_retreat_and_unsafe_landing() -> None:
    for reason in ("no_safe_retreat", "unsafe_landing"):
        assert should_trigger_desperate_counterattack(
            cf_result={"ok": False, "mode": "flee", "reason": reason},
            threat_name="piglin_brute",
            threat_id=42,
            threat_dist=3.2,
            has_melee_weapon=True,
            has_shield=True,
            hp_val=14.0,
            controller_available=True,
        )


def test_skips_creeper_or_ok_or_far_or_unarmed() -> None:
    base = dict(
        cf_result={"ok": False, "mode": "flee", "reason": "no_safe_retreat"},
        threat_name="zombie",
        threat_id=10,
        threat_dist=2.5,
        has_melee_weapon=True,
        has_shield=False,
        hp_val=12.0,
        controller_available=True,
    )
    assert should_trigger_desperate_counterattack(**{**base, "threat_name": "creeper"}) is False
    assert should_trigger_desperate_counterattack(**{**base, "threat_name": "zombified_piglin"}) is False
    assert should_trigger_desperate_counterattack(**{**base, "cf_result": {"ok": True, "mode": "flee", "moved_dist": 4.2}}) is False
    assert should_trigger_desperate_counterattack(**{**base, "cf_result": {"ok": True, "mode": "flee", "moved_dist": 0.61}}) is True
    assert should_trigger_desperate_counterattack(**{**base, "threat_dist": 9.0}) is False
    assert should_trigger_desperate_counterattack(**{**base, "has_melee_weapon": False, "has_shield": False}) is False
    assert should_trigger_desperate_counterattack(**{**base, "hp_val": 0.0}) is False


def test_maybe_run_dispatches_subcortical_action() -> None:
    captured: list[dict] = []

    class _FakeGuardian:
        combat_slot = SimpleNamespace(controller=object())

        def _action(self, name: str, fn):
            return {"action": name, "ok": True, "result": fn()}

        def _run_subcortical_combat(self, trigger: dict):
            captured.append(trigger)
            return {"ok": True, "mode": "melee"}

    res = maybe_run_desperate_counterattack(
        _FakeGuardian(),
        status={"dimension": "the_nether", "last_death": None},
        cf_result={"ok": False, "reason": "unsafe_landing"},
        threat_name="minecraft:wither_skeleton",
        threat_id=99,
        threat_dist=2.8,
        threat_pos=[10, 64, -20],
        has_melee_weapon=True,
        has_shield=True,
        hp_val=16.0,
    )
    assert res is not None
    assert res["action"] == "desperate_subcortical_combat"
    assert len(captured) == 1
    assert captured[0]["source"] == "desperate_flee_fallback"
    assert captured[0]["primary_type"] == "wither_skeleton"
    assert captured[0]["primary_entity_id"] == 99


def test_tiered_subcortex_wakeup_suppresses_non_invalidating_cancels() -> None:
    from mc_agent.harness.guardian.desperate_combat import should_cancel_generation_for_incident

    # Silent non-invalidating reflexes MUST NOT abort in-flight LLM thinking
    assert should_cancel_generation_for_incident({"reasons": ["needs_food"]}) is False
    assert should_cancel_generation_for_incident({"reasons": ["hot_floor"]}) is False
    assert should_cancel_generation_for_incident({"reasons": []}) is False
    assert should_cancel_generation_for_incident({
        "reasons": ["pre_hurt_melee"],
        "actions": [{"action": "subcortical_combat", "ok": True}],
        "status_after": {"health": 16.0},
    }) is False
    # Lethal / plan-invalidating incidents MUST still abort LLM thinking
    assert should_cancel_generation_for_incident({"reasons": ["in_lava"]}) is True
    assert should_cancel_generation_for_incident({"reasons": ["pre_hurt_creeper"]}) is True
    assert should_cancel_generation_for_incident({"reasons": ["fresh_hurt"]}) is True
    assert should_cancel_generation_for_incident({
        "reasons": ["pre_hurt_melee"],
        "actions": [{"action": "subcortical_combat", "ok": True}],
        "status_after": {"health": 8.0},
    }) is True

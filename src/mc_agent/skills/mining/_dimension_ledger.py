"""Bind the mining ledger and spatial state to the bot's observed dimension."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from mc_agent.kb import normalize_dimension

from ._base import WorldLedger, _default_ledger_path_for_bot


def _known_dimension(status: dict[str, Any]) -> str | None:
    raw = status.get("dimension")
    if not isinstance(raw, str) or not raw.strip().lower().removeprefix("minecraft:"):
        return None
    dimension = normalize_dimension(raw)
    return dimension if dimension in {"overworld", "the_nether", "the_end"} else None


def _new_spatial_state(ledger: WorldLedger) -> dict[str, Any]:
    # The active graph, its recovery hints, and all remembered cells share
    # one coordinate system. Per-call budgets and counters live on the engine.
    return {
        "ledger": ledger,
        "nodes": {},
        "next_node_id": 1,
        "collar_node_id": None,
        "active_node_id": None,
        "target_y": 16,
        "deferred_ores": {},
        "mined_ore_positions": set(),
        "unreachable_ores": {},
        "excavated_positions": set(ledger.excavated_positions),
        "known_corridor_positions": set(ledger.known_corridor_positions),
        "exhausted_collars": list(ledger.exhausted_collars),
        "radar_targets": [],
        "ever_seen_radar_ores": set(),
        "fluid_aborts": 0,
        "fluid_abandoned_deep": False,
        "collar_ceiling_y": None,
        "idle_calls": 0,
        "dry_calls": 0,
        "_last_stalled_approach": None,
        "_last_stalled_move": None,
        "_target_dry_streak": None,
        "_ancient_debris_streak": None,
        "_pending_recraft_workbenches": {},
        "locked_cluster": None,
        "_last_locked_rep": None,
        "_locked_rep_dry_calls": 0,
        "_locked_rep_best_distance": math.inf,
        "_last_radar_anchor": None,
        "sealed_positions": set(),
        "catch_blocks_placed": [],
        "bridge_blocks_placed": [],
        "_explore_backtrack_stop": None,
        "_water_interrupted_shaft": None,
        "_climb_failures": {},
        "_climb_dir": None,
    }


class _DimensionLedgerMixin:
    def _init_dimension_ledger(self, ledger_path: Path | str | None) -> None:
        self._ledger_base_path = Path(ledger_path) if ledger_path is not None else _default_ledger_path_for_bot(self.bot)
        self._ledger_dimension: str | None = None
        self._used_unconfirmed_memory = False
        self._dimension_states: dict[str, dict[str, Any]] = {}
        state = _new_spatial_state(WorldLedger())
        self._spatial_fields = tuple(state)
        self.__dict__.update(state)

    def matches_dimension(self, status: dict[str, Any]) -> bool:
        """Whether remembered coordinates can be used with this observation."""
        return self._ledger_dimension is not None and self._ledger_dimension == _known_dimension(status)

    def _can_use_spatial_state(self, status: dict[str, Any]) -> bool:
        return self.matches_dimension(status) or (
            status.get("dimension") is None and self._ledger_dimension is None and self._ledger_base_path is None
        )

    def _select_ledger_dimension(self, status: dict[str, Any]) -> bool:
        dimension = _known_dimension(status)
        if dimension is None:
            if not self._can_use_spatial_state(status):
                return False
            self._used_unconfirmed_memory = True
            return True
        if dimension == self._ledger_dimension:
            return True
        if self._ledger_dimension is None and self._ledger_base_path is None and not self._used_unconfirmed_memory:
            # An in-memory engine can be initialized with a graph before its
            # first action. Never adopt memory used with an unknown dimension.
            self._ledger_dimension = dimension
            return True

        if self._ledger_dimension is not None:
            self.ledger.save()
            self._dimension_states[self._ledger_dimension] = {
                field: self.__dict__[field] for field in self._spatial_fields
            }

        state = self._dimension_states.pop(dimension, None)
        if state is None:
            base = self._ledger_base_path
            # Unsuffixed ledgers have no dimension provenance.
            path = base.with_name(f"{base.stem}.{dimension}{base.suffix}") if base is not None else None
            state = _new_spatial_state(WorldLedger(path))
        self.__dict__.update(state)
        self._ledger_dimension = dimension
        return True

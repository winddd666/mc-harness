#!/usr/bin/env python3
"""Fast multi-run trajectory triage tool for V2 concurrent endurance tests.

Usage:
    python scripts/v2_triage.py runs/v2_r2_*
"""

from __future__ import annotations

import collections
import dataclasses
import json
import pathlib
import re
import sys
from typing import Any

if __package__:
    from .combat_drill_scenes import COMBAT_DRILL_FOCUS
    from .fleet_lifecycle import LifecycleCounter
else:
    from combat_drill_scenes import COMBAT_DRILL_FOCUS
    from fleet_lifecycle import LifecycleCounter

_HTTP_FAILURE = re.compile(r"\b(?:HTTP(?:\s+(?:status|error))?[\s:]+|failed:\s*\[)([1-5]\d{2})\b", re.I)


def is_http_429_failure(event: dict[str, Any]) -> bool:
    """Read the HTTP status from current or historical model.failed events."""
    status = event.get("status_code")
    if status is not None:
        return status in (429, "429")
    match = _HTTP_FAILURE.search(str(event.get("error") or ""))
    return match is not None and match[1] == "429"


def normalize_tool_error_code(tool_name: str, code: str) -> str:
    """Use the same key for mining backtracks logged with or without coordinates."""
    if tool_name == "mc_skill_mine_dfs" and code.startswith("backtrack_blocked@"):
        return "backtrack_blocked"
    return code


@dataclasses.dataclass
class BowDrillEvidence:
    verified_rounds: int = 0
    actor_shots: int = 0
    bow_releases: int = 0
    bow_hits: int = 0
    bow_kill_rounds: int = 0
    melee_kill_rounds: int = 0
    guardian_kill_rounds: int = 0
    unattributed_rounds: int = 0


def _receipt_dict(raw: object) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw, _ = json.JSONDecoder().raw_decode(raw.lstrip())
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _confirmed_kill(receipt: object) -> bool:
    if isinstance(receipt, dict):
        return receipt.get("killed") is True or any(_confirmed_kill(value) for value in receipt.values())
    return isinstance(receipt, list) and any(_confirmed_kill(value) for value in receipt)


def _record_bow_shot(evidence: BowDrillEvidence, result: dict[str, Any]) -> bool:
    """Count only explicit shots, hits and kills from the weapon receipt."""
    killed = result.get("killed") is True
    before, after = result.get("target_health_before"), result.get("target_health_after")
    damaged = type(before) in (int, float) and type(after) in (int, float) and after < before
    connected = result.get("connected_hits")
    hit = (
        killed or damaged or result.get("hit") is True or result.get("hit_confirmed") is True
        or (type(connected) is int and connected > 0)
    )
    projectiles, used = result.get("projectiles"), result.get("used")
    projectile_seen = isinstance(projectiles, list) and any(
        isinstance(projectile, dict) and type(projectile.get("id")) is int for projectile in projectiles
    )
    arrow_used = isinstance(used, dict) and any(
        type(count) is int and count > 0 and item.removeprefix("minecraft:").endswith("arrow")
        for item, count in used.items() if isinstance(item, str)
    )
    evidence.bow_releases += int(hit or (result.get("fired") is True and (projectile_seen or arrow_used)))
    evidence.bow_hits += int(hit)
    return killed


def bow_drill_evidence(episodes: list[dict[str, Any]], event_files: list[pathlib.Path]) -> BowDrillEvidence:
    """Attribute bow drill results using only receipts from the same current-attempt episode."""
    spec = COMBAT_DRILL_FOCUS["combat_surface_bow"]
    evidence = BowDrillEvidence()
    verified_names: set[str] = set()
    focused_names: set[str] = set()
    for episode in episodes:
        if episode.get("target_title") != spec["title"]:
            continue
        path = pathlib.Path(str(episode.get("report_file") or ""))
        filename = path.with_suffix(".events.jsonl").name if path.name else ""
        focused_names.add(filename)
        if episode.get("objective_verified") is True:
            evidence.verified_rounds += 1
            verified_names.add(filename)

    attributed_names: set[str] = set()
    for path in event_files:
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        focused = path.name in focused_names
        calls: dict[str, tuple[str, str]] = {}
        bow_kill = melee_kill = guardian_kill = False
        for raw in lines:
            event = _receipt_dict(raw)
            kind = event.get("type")
            if kind == "run.started" and spec["task"] in str(event.get("task") or ""):
                focused = True
            if not focused:
                continue
            if kind in {"guardian.action.completed", "guardian.incident"}:
                guardian_kill |= _confirmed_kill(event.get("result") if kind == "guardian.action.completed" else event.get("actions"))
            if event.get("scope", "actor") != "actor":
                continue
            call_id = event.get("call_id")
            if not isinstance(call_id, str) or not call_id:
                continue
            if kind == "tool.started":
                function = _receipt_dict(event.get("function"))
                tool = function.get("name") or event.get("tool")
                if tool not in {"mc_shoot", "mc_attack"} or call_id in calls:
                    continue
                arguments = _receipt_dict(function.get("arguments"))
                calls[call_id] = (tool, str(arguments.get("weapon") or "bow"))
                evidence.actor_shots += int(tool == "mc_shoot")
            elif kind == "tool.completed" and call_id in calls:
                tool, weapon = calls.pop(call_id)
                payload = _receipt_dict(event.get("result", event.get("output")))
                result = _receipt_dict(payload.get("result", payload))
                if tool == "mc_shoot" and str(result.get("weapon") or weapon).removeprefix("minecraft:") == "bow":
                    bow_kill |= _record_bow_shot(evidence, result)
                elif tool == "mc_attack":
                    melee_kill |= result.get("killed") is True
        evidence.bow_kill_rounds += int(bow_kill)
        evidence.melee_kill_rounds += int(melee_kill)
        evidence.guardian_kill_rounds += int(guardian_kill)
        if bow_kill or melee_kill or guardian_kill:
            attributed_names.add(path.name)
    evidence.unattributed_rounds = evidence.verified_rounds - len(verified_names & attributed_names)
    return evidence


def _extract_error_code(output: object) -> str:
    obj = output
    if isinstance(output, str):
        try:
            obj = json.loads(output)
        except ValueError:
            return "non_json"
    if not isinstance(obj, dict):
        return "non_dict"
    if obj.get("preempted_by_reflex") is True:
        return "reflex_preempted"
    err = obj.get("error")
    if isinstance(err, dict):
        return str(err.get("code") or err.get("reason") or "err_dict")
    if isinstance(err, str) and err:
        return err
    if obj.get("stop_reason"):
        return str(obj["stop_reason"])
    pe = obj.get("partial_error")
    if isinstance(pe, dict) and pe.get("code"):
        return str(pe["code"])
    return "unknown_fail"


def triage_run_dir(run_dir: pathlib.Path) -> dict[str, Any]:
    cur_files = sorted(run_dir.glob("curriculum-*.json"))
    summary = json.loads(cur_files[-1].read_text(encoding="utf-8")) if cur_files else {}

    tool_calls = collections.Counter()
    tool_fails = collections.Counter()
    error_codes = collections.Counter()
    slow_calls: list[tuple[float, str, str]] = []
    call_start: dict[str, tuple[float, str]] = {}
    rate_waits: list[float] = []
    http_429 = 0
    http_429_retries = 0
    lifecycle = LifecycleCounter(run_dir.name)
    guardian_incidents = 0
    tool_preemptions = 0
    llm_requests = 0

    for ef in sorted(run_dir.glob("*.events.jsonl")):
        call_start.clear()
        guardian_preemptions = 0
        preemption_receipts = 0
        for raw in ef.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            try:
                r = json.loads(raw)
            except Exception:
                continue
            lifecycle.observe(r)
            t = str(r.get("type") or "")
            el = float(r.get("elapsed") or 0.0)
            if t == "model.request":
                llm_requests += 1
            elif t == "model.rate_wait":
                w = float(r.get("wait_s") or 0.0)
                if w > 0:
                    rate_waits.append(w)
            elif t == "model.http_retry" and r.get("status_code") in (429, "429"):
                http_429_retries += 1
            elif t == "model.failed" and is_http_429_failure(r):
                http_429 += 1
            elif t in ("tool.started", "tool.ready"):
                cid = str(r.get("call_id") or "")
                tname = str(r.get("tool") or r.get("name") or (r.get("function") or {}).get("name") or "unknown")
                if cid and tname != "unknown":
                    call_start[cid] = (el, tname)
            elif t == "tool.completed":
                cid = str(r.get("call_id") or "")
                st_info = call_start.pop(cid, None)
                tname = str(r.get("tool") or r.get("name") or (st_info[1] if st_info else "unknown"))
                dur = float(r.get("duration") or (max(0.0, el - st_info[0]) if st_info else 0.0))
                out = r.get("output") or r.get("result") or ""
                tool_calls[tname] += 1
                if isinstance(out, dict):
                    is_fail = r.get("ok") is False or out.get("ok") is False
                else:
                    out = str(out)
                    is_fail = r.get("ok") is False or '"ok": false' in out or '"ok":false' in out
                if is_fail:
                    code = normalize_tool_error_code(tname, _extract_error_code(out))
                    if code == "reflex_preempted":
                        preemption_receipts += 1
                    else:
                        tool_fails[tname] += 1
                        error_codes[f"{tname}:{code}"] += 1
                if dur >= 35.0:
                    slow_calls.append((dur, tname, ef.name))
            elif t == "guardian.incident":
                guardian_incidents += 1
            elif t == "guardian.preempted_tool":
                guardian_preemptions += 1
        tool_preemptions += max(guardian_preemptions, preemption_receipts)

    slow_calls.sort(reverse=True)
    score = summary.get("final_score", summary.get("current_score", 0))
    elapsed_s = float(summary.get("elapsed_s") or 0.0)
    eps = summary.get("episodes") or []
    return {
        "dir": run_dir.name,
        "status": summary.get("status", "running"),
        "elapsed_s": elapsed_s,
        "score": score,
        "pts_per_10m": round(score / (elapsed_s / 600.0), 1) if elapsed_s > 60 else 0.0,
        "episodes_done": len(eps),
        "llm_requests": llm_requests,
        "deaths": lifecycle.deaths,
        "death_receipts": lifecycle.death_receipts,
        "http_429": http_429,
        "http_429_retries": http_429_retries,
        "rate_waits": len(rate_waits),
        "max_rate_wait_s": round(max(rate_waits, default=0.0), 2),
        "guardian_incidents": guardian_incidents,
        "tool_preemptions": tool_preemptions,
        "top_tools": [(k, tool_calls[k], tool_fails[k]) for k, _ in tool_calls.most_common(6)],
        "top_errors": error_codes.most_common(5),
        "slow_calls": slow_calls[:4],
        "episodes": [
            (e.get("episode"), e.get("target"), e.get("status"), e.get("actor_requests"), e.get("score_after"), e.get("gained_advancements"))
            for e in eps
        ],
    }


def main(argv: list[str]) -> int:
    if not argv:
        print("Usage: python scripts/v2_triage.py <run_dir> [<run_dir> ...]")
        return 2
    for arg in argv:
        p = pathlib.Path(arg)
        if not p.is_dir():
            print(f"[skip] not a directory: {p}")
            continue
        rep = triage_run_dir(p)
        print("=" * 72)
        print(
            f"[{rep['dir']}] status={rep['status']} elapsed={rep['elapsed_s']:.0f}s "
            f"score={rep['score']} ({rep['pts_per_10m']} pts/10m) eps={rep['episodes_done']} "
            f"llm_reqs={rep['llm_requests']} deaths={rep['deaths']} "
            f"(idless={rep['death_receipts']}) 429_failed={rep['http_429']} 429_retries={rep['http_429_retries']} "
            f"rate_waits={rep['rate_waits']}(max={rep['max_rate_wait_s']}s) "
            f"guardian={rep['guardian_incidents']}/{rep['tool_preemptions']}preempt"
        )
        for ep_no, tgt, st, calls, sc, gained in rep["episodes"]:
            print(f"  EP{int(ep_no or 0):02d} {str(tgt or '-'):<36} {str(st or '-'):<15} calls={str(calls):<3} score={sc} gained={gained}")
        if rep["top_tools"]:
            t_str = ", ".join(f"{k}:{c}({f}F)" for k, c, f in rep["top_tools"])
            print(f"  Tools: {t_str}")
        if rep["top_errors"]:
            e_str = ", ".join(f"{k}×{v}" for k, v in rep["top_errors"])
            print(f"  TopErr: {e_str}")
        if rep["slow_calls"]:
            s_str = ", ".join(f"{tn}({d:.0f}s)" for d, tn, _ in rep["slow_calls"])
            print(f"  Slow>=35s: {s_str}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

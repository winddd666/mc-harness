#!/usr/bin/env python3
"""Deep trajectory analyzer for endurance/short-burst waves.

Extracts 5 high-signal diagnostic views from `runs/<wave>/`:
1. Bare progression milestone funnel (time-to-first wooden/stone/iron/diamond/nether)
2. Wall-clock time budget breakdown (ok tools vs failed tools vs LLM vs idle/overhead)
3. Per-death crime-scene reconstruction (pos, Y, cause, last 3 tools, guardian acts)
4. Stalled episodes (>90s with 0 score gain) with exact event-file pointers
5. Per-provider transport health (requests, 429s, cancels, avg latency)
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
import pathlib
import sys
from typing import Any


MILESTONES: list[tuple[str, tuple[str, ...]]] = [
    ("wood_pick", ("wooden_pickaxe",)),
    ("stone_pick", ("stone_pickaxe",)),
    ("raw_iron", ("raw_iron",)),
    ("iron_ingot", ("iron_ingot",)),
    ("iron_pick", ("iron_pickaxe",)),
    ("shield/armor", ("shield", "iron_chestplate", "iron_leggings", "iron_helmet", "iron_boots")),
    ("diamond", ("diamond",)),
    ("diamond_gear", ("diamond_pickaxe", "diamond_boots", "diamond_chestplate")),
]


def _parse_ts(val: Any) -> float | None:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str) and val:
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
        except Exception:
            return None
    return None


def _tool_name(raw: Any) -> str:
    if isinstance(raw, dict):
        return str(raw.get("name") or "?")
    return str(raw or "?")


def _parse_result(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
    return None


def _item_names_from_result(res: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for key in ("gained", "inventory", "inventory_after", "target_gained"):
        val = res.get(key)
        if isinstance(val, dict):
            for k, v in val.items():
                if isinstance(v, (int, float)) and v > 0:
                    found.add(str(k).removeprefix("minecraft:"))
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, dict) and item.get("name"):
                    found.add(str(item["name"]).removeprefix("minecraft:"))
    for key in ("crafted", "collected", "item"):
        v = res.get(key)
        if isinstance(v, str) and v:
            found.add(v.removeprefix("minecraft:"))
    inner = res.get("result")
    if isinstance(inner, dict):
        found.update(_item_names_from_result(inner))
    return found


def _provider_of(slot_name: str) -> str:
    n = slot_name.lower()
    if n.startswith("glm_"):
        return "glm"
    if n.startswith("nju_"):
        return "nju"
    if n.startswith("hy_"):
        return "hy4"
    return "other"


def analyze_slot(slot_dir: pathlib.Path) -> dict[str, Any]:
    summaries = sorted(slot_dir.glob("wild-endurance-*.json"))
    summary_data: dict[str, Any] = {}
    if summaries:
        try:
            summary_data = json.loads(summaries[-1].read_text(encoding="utf-8"))
        except Exception:
            summary_data = {}

    cs = summary_data.get("curriculum_summary") or {}
    final_score = cs.get("final_score")
    stage = summary_data.get("stage") or ("bare" if "bare" in slot_dir.name else "other")

    ev_files = sorted(slot_dir.glob("*.events.jsonl"))
    milestones_s: dict[str, float] = {}
    t_start: float | None = None

    tool_ok_s = 0.0
    tool_fail_s = 0.0
    tool_ok_n = 0
    tool_fail_n = 0
    err_counter: Counter[str] = Counter()
    deaths: list[dict[str, Any]] = []
    stalled_eps: list[dict[str, Any]] = []

    req_n = 0
    req_429 = 0
    req_cancel = 0
    llm_total_s = 0.0
    llm_completed = 0
    guardian_preempts = 0

    for ef in ev_files:
        ep_t0: float | None = None
        ep_t1: float | None = None
        ep_errs: Counter[str] = Counter()
        ep_tools_ok = 0
        ep_tools_fail = 0
        recent_tools: list[str] = []
        last_pos: Any = None
        last_guardian_acts: list[str] = []
        ep_score_gained = False
        pending_tools: dict[str, tuple[str, float]] = {}

        for lineno, line in enumerate(ef.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            ts = _parse_ts(ev.get("time")) or _parse_ts(ev.get("ts"))
            el = ev.get("elapsed")
            if ts is not None:
                if t_start is None:
                    t_start = ts
                if ep_t0 is None:
                    ep_t0 = ts
                ep_t1 = ts

            etype = ev.get("type") or ev.get("event") or ""
            if etype == "model.request":
                req_n += 1
            elif etype == "model.completed":
                llm_completed += 1
                if isinstance(ev.get("duration"), (int, float)):
                    llm_total_s += float(ev["duration"])
            elif etype == "model.http_retry":
                if ev.get("status_code") == 429 or ev.get("concurrency_limit"):
                    req_429 += 1
            elif etype == "model.failed":
                err_s = str(ev.get("error") or "")
                if "429" in err_s or "concurrency" in err_s.lower() or "rate" in err_s.lower():
                    req_429 += 1
                if "cancel" in err_s.lower():
                    req_cancel += 1
            elif etype == "guardian.incident":
                guardian_preempts += 1
                if ev.get("pos"):
                    last_pos = ev.get("pos")
                reasons = ev.get("reasons") or []
                if any("death" in str(r).lower() for r in reasons):
                    deaths.append({
                        "file": ef.name,
                        "line": lineno,
                        "pos": ev.get("pos") or last_pos,
                        "cause": ",".join(str(r) for r in reasons),
                        "last_tools": list(recent_tools[-3:]),
                        "guardian_acts": list(last_guardian_acts),
                    })
            elif etype == "guardian.action.completed":
                act = str(ev.get("action") or "?")
                last_guardian_acts.append(f"{act}:{'ok' if ev.get('ok') else 'fail'}")
                if len(last_guardian_acts) > 4:
                    last_guardian_acts.pop(0)
            elif etype == "tool.started":
                cid = str(ev.get("call_id") or "")
                fn = _tool_name(ev.get("function") or ev.get("tool") or ev.get("name"))
                if cid:
                    pending_tools[cid] = (fn, float(el) if isinstance(el, (int, float)) else 0.0)
            elif etype == "tool.completed":
                cid = str(ev.get("call_id") or "")
                started_fn, started_el = pending_tools.pop(cid, (None, None))
                tname = started_fn or _tool_name(ev.get("function") or ev.get("tool") or ev.get("name"))
                dur = 0.0
                if started_el is not None and isinstance(el, (int, float)):
                    dur = max(0.0, float(el) - started_el)
                res = _parse_result(ev.get("result"))
                ok = True if not isinstance(res, dict) else (res.get("ok") is not False)
                if ok:
                    tool_ok_n += 1
                    tool_ok_s += dur
                    ep_tools_ok += 1
                    recent_tools.append(f"{tname}:ok({dur:.1f}s)")
                else:
                    tool_fail_n += 1
                    tool_fail_s += dur
                    ep_tools_fail += 1
                    e = res.get("error") if isinstance(res, dict) else None
                    code = e.get("code") if isinstance(e, dict) else str(e)
                    sig = f"{tname}:{code}"
                    err_counter[sig] += 1
                    ep_errs[sig] += 1
                    recent_tools.append(f"{tname}:ERR({code})")
                if len(recent_tools) > 5:
                    recent_tools.pop(0)

                if isinstance(res, dict):
                    inner = res.get("result") if isinstance(res.get("result"), dict) else {}
                    pos_cand = res.get("pos_after") or res.get("pos") or inner.get("pos")
                    if pos_cand:
                        last_pos = pos_cand
                    names = _item_names_from_result(res)
                    if t_start is not None and isinstance(ts, (int, float)):
                        rel_s = round(float(ts) - t_start, 1)
                        for m_label, m_items in MILESTONES:
                            if m_label not in milestones_s and any(it in names for it in m_items):
                                milestones_s[m_label] = rel_s
                        if res.get("entered_nether") or "nether" in str(res.get("dimension") or "").lower():
                            milestones_s.setdefault("nether", rel_s)
            elif etype == "mc.notable_events":
                for ne in ev.get("events") or []:
                    if not isinstance(ne, dict):
                        continue
                    nt = ne.get("type")
                    if nt == "advancement":
                        ep_score_gained = True
                    elif nt == "death":
                        deaths.append({
                            "file": ef.name,
                            "line": lineno,
                            "pos": ne.get("pos") or last_pos,
                            "cause": ne.get("cause") or ne.get("source") or ne.get("message") or "unknown",
                            "last_tools": list(recent_tools[-3:]),
                            "guardian_acts": list(last_guardian_acts),
                        })

        if ep_t0 is not None and ep_t1 is not None:
            ep_dur = ep_t1 - ep_t0
            if ep_dur >= 90.0 and not ep_score_gained:
                stalled_eps.append({
                    "file": ef.name,
                    "dur_s": round(ep_dur, 1),
                    "ok": ep_tools_ok,
                    "fail": ep_tools_fail,
                    "top_errs": ep_errs.most_common(3),
                })

    return {
        "slot": slot_dir.name,
        "provider": _provider_of(slot_dir.name),
        "stage": stage,
        "final_score": final_score,
        "episodes": len(ev_files),
        "milestones_s": milestones_s,
        "tool_ok_n": tool_ok_n,
        "tool_fail_n": tool_fail_n,
        "tool_ok_s": round(tool_ok_s, 1),
        "tool_fail_s": round(tool_fail_s, 1),
        "llm_req": req_n,
        "llm_avg_s": round(llm_total_s / llm_completed, 2) if llm_completed else 0.0,
        "req_429": req_429,
        "req_cancel": req_cancel,
        "guardian_preempts": guardian_preempts,
        "deaths": deaths,
        "stalled_eps": stalled_eps,
        "top_errs": err_counter.most_common(5),
    }


def render_report(wave_dir: pathlib.Path, rows: list[dict[str, Any]]) -> str:
    out: list[str] = [f"# Deep Wave Trajectory Analysis: `{wave_dir.name}`\n"]

    # 1. Overview & Time Budget
    out.append("## 1. 全队总览与时间账")
    out.append("| Slot | Prov | Stage | Score | Eps | Deaths | 429 | Cancel | Guard | Tool OK/Fail (s) | Top Errors |")
    out.append("|---|---|---|---:|---:|---:|---:|---:|---:|---|---|")
    for r in rows:
        top_e = ", ".join(f"`{k}`×{v}" for k, v in r["top_errs"][:3]) or "—"
        sc = str(r["final_score"]) if r["final_score"] is not None else "RUN"
        out.append(
            f"| `{r['slot']}` | {r['provider']} | {r['stage']} | **{sc}** | {r['episodes']} | "
            f"{len(r['deaths'])} | {r['req_429']} | {r['req_cancel']} | {r['guardian_preempts']} | "
            f"{r['tool_ok_n']}/{r['tool_fail_n']} ({r['tool_ok_s']}s/{r['tool_fail_s']}s) | {top_e} |"
        )

    # 2. Bare Milestone Funnel
    bare_rows = [r for r in rows if r["stage"] == "bare"]
    if bare_rows:
        out.append("\n## 2. `bare` 里程碑漏斗（首次达成相对秒数）")
        m_keys = [m[0] for m in MILESTONES] + ["nether"]
        out.append("| Slot | Score | " + " | ".join(m_keys) + " |")
        out.append("|---|---:|" + "---:|" * len(m_keys))
        for r in bare_rows:
            vals = [f"{r['milestones_s'][k]:.0f}s" if k in r["milestones_s"] else "—" for k in m_keys]
            sc = str(r["final_score"]) if r["final_score"] is not None else "RUN"
            out.append(f"| `{r['slot']}` | {sc} | " + " | ".join(vals) + " |")

    # 3. Death Crime Scenes
    all_deaths = [(r["slot"], d) for r in rows for d in r["deaths"]]
    out.append(f"\n## 3. 死亡案发现场还原（共 {len(all_deaths)} 起）")
    if not all_deaths:
        out.append("_本波 0 死亡。_")
    else:
        for slot, d in all_deaths[:20]:
            out.append(
                f"- **`{slot}`** (`{d['file']}#L{d['line']}`): cause=`{d['cause']}`, pos=`{d['pos']}`, "
                f"last_tools=`{d['last_tools']}`, guardian_acts=`{d['guardian_acts']}`"
            )

    # 4. Stalled Episodes
    all_stalled = [(r["slot"], s) for r in rows for s in r["stalled_eps"]]
    all_stalled.sort(key=lambda x: x[1]["dur_s"], reverse=True)
    out.append(f"\n## 4. 耗时 ≥ 90s 且 0 成就进展的滞留集（Top {min(15, len(all_stalled))} / 共 {len(all_stalled)} 集）")
    if not all_stalled:
        out.append("_无 ≥90s 零进展集。_")
    else:
        for slot, s in all_stalled[:15]:
            te = ", ".join(f"`{k}`×{v}" for k, v in s["top_errs"]) or "无报错(慢/空转)"
            out.append(f"- **`{slot}`** `{s['file']}`: **{s['dur_s']}s** (ok={s['ok']}, fail={s['fail']}) — {te}")

    # 5. Provider Transport Health
    by_prov: dict[str, dict[str, Any]] = defaultdict(lambda: {"slots": 0, "reqs": 0, "r429": 0, "cancel": 0, "deaths": 0})
    for r in rows:
        p = by_prov[r["provider"]]
        p["slots"] += 1
        p["reqs"] += r["llm_req"]
        p["r429"] += r["req_429"]
        p["cancel"] += r["req_cancel"]
        p["deaths"] += len(r["deaths"])
    out.append("\n## 5. 分通道健康账")
    out.append("| Provider | Slots | Requests | 429 | Cancel | Deaths |")
    out.append("|---|---:|---:|---:|---:|---:|")
    for prov, st in sorted(by_prov.items()):
        out.append(f"| `{prov}` | {st['slots']} | {st['reqs']} | {st['r429']} | {st['cancel']} | {st['deaths']} |")

    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Deep trajectory analysis for a wave directory.")
    parser.add_argument("wave_dir", help="Path to runs/<wave_name>")
    parser.add_argument("--out", help="Optional markdown report output path")
    args = parser.parse_args()

    wave_dir = pathlib.Path(args.wave_dir).resolve()
    if not wave_dir.is_dir():
        print(f"Not a directory: {wave_dir}", file=sys.stderr)
        return 2
    slot_dirs = sorted(p for p in wave_dir.iterdir() if p.is_dir())
    rows = [analyze_slot(d) for d in slot_dirs]
    md = render_report(wave_dir, rows)
    if args.out:
        out_p = pathlib.Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md, encoding="utf-8")
        print(f"Wrote deep analysis report to {out_p}")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

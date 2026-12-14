#!/usr/bin/env python3
"""Compare pipeline outputs (out/) against tests/golden.json (reference).

Compares total_gb (1e-6 rel tol), PRB averages, duplicates, missing,
restarts, down intervals, incident list (site,start,end,planned,cells),
and sleeping-cell set. Prints a zero-difference report; exits nonzero
on any mismatch or missing/unreadable input. Defensive about formats:
 - out/summary.json: {"totals": {...}, "sleeping_cells": {"cells": [...]}}
 - out/incidents.json: {"incidents": [{"site_id", "cells": [str | {cell_id,...}], ...}]}
 - out/sleeping.json: list, or dict with cells/sleeping_cells keys.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def get_nested(d, *keys):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def first_present(d, keys):
    if not isinstance(d, dict):
        return None
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def norm_cells(raw):
    cells = []
    if raw is None:
        return cells
    for c in raw:
        if isinstance(c, str):
            cells.append(c)
        elif isinstance(c, dict):
            cid = first_present(c, ["cell_id", "cell", "id"])
            if cid:
                cells.append(str(cid))
    return sorted(cells)


def norm_incident(inc):
    cells_raw = first_present(inc, ["cells", "cell_ids", "affected_cells"])
    cells = norm_cells(cells_raw)
    start = first_present(inc, ["start_utc", "start", "start_ts"])
    end = first_present(inc, ["end_utc", "end", "end_ts"])
    # derive start/end from per-cell objects if top-level missing
    if (start is None or end is None) and isinstance(cells_raw, list):
        starts, ends = [], []
        for c in cells_raw:
            if isinstance(c, dict):
                s = first_present(c, ["start_utc", "start"])
                e = first_present(c, ["end_utc", "end"])
                if s:
                    starts.append(str(s))
                if e:
                    ends.append(str(e))
        if start is None and starts:
            start = min(starts)
        if end is None and ends:
            end = max(ends)
    planned_raw = first_present(inc, ["planned", "is_planned"])
    if planned_raw is None:
        # fall back to categorical fields
        cat = first_present(inc, ["category", "type", "classification", "status"])
        if isinstance(cat, str):
            planned_raw = cat.strip().lower() in ("planned", "maintenance", "planned_maintenance")
    if isinstance(planned_raw, str):
        planned = planned_raw.strip().lower() in ("planned", "true", "yes", "1")
    else:
        planned = bool(planned_raw)
    return {
        "site_id": str(first_present(inc, ["site_id", "site"]) or ""),
        "start_utc": str(start) if start is not None else None,
        "end_utc": str(end) if end is not None else None,
        "planned": planned,
        "cells": cells,
    }


def norm_sleeping(data):
    if data is None:
        return None
    if isinstance(data, list):
        return sorted(norm_cells(data))
    if isinstance(data, dict):
        for key in ("cells", "sleeping_cells", "sleeping", "suspects"):
            if key in data:
                v = data[key]
                if isinstance(v, list):
                    # suspects may be dicts with cell_id
                    out = []
                    for item in v:
                        if isinstance(item, dict):
                            cid = first_present(item, ["cell_id", "cell", "id"])
                            if cid:
                                out.append(str(cid))
                        elif isinstance(item, str):
                            out.append(item)
                    return sorted(set(out))
                if isinstance(v, dict):
                    return norm_sleeping(v)
        # maybe dict mapping cell_id -> details
        return sorted(data.keys())
    return None


def close_rel(a, b, tol=1e-6):
    if a is None or b is None:
        return a == b
    denom = max(abs(a), abs(b), 1e-12)
    return abs(a - b) / denom <= tol


def main(argv=None):
    mismatches = []
    golden_path = os.path.join(ROOT, "tests", "golden.json")
    summary_path = os.path.join(ROOT, "out", "summary.json")
    incidents_path = os.path.join(ROOT, "out", "incidents.json")
    sleeping_path = os.path.join(ROOT, "out", "sleeping.json")

    for p in (golden_path, summary_path, incidents_path, sleeping_path):
        if not os.path.exists(p):
            print(f"MISMATCH missing file: {p}")
            return 1
    try:
        golden = load_json(golden_path)
        summary = load_json(summary_path)
        incidents_data = load_json(incidents_path)
        sleeping_data = load_json(sleeping_path)
    except Exception as exc:  # noqa: BLE001
        print(f"MISMATCH unreadable JSON: {exc}")
        return 1

    totals = summary.get("totals", summary) if isinstance(summary, dict) else {}
    if not isinstance(totals, dict):
        totals = {}

    def cmp_num(name, golden_val, out_val, rel=False):
        if rel:
            ok = close_rel(out_val, golden_val, 1e-6) if (golden_val is not None and out_val is not None) else golden_val == out_val
        else:
            ok = out_val == golden_val
        status = "OK " if ok else "MISMATCH"
        diff = None
        if isinstance(golden_val, (int, float)) and isinstance(out_val, (int, float)):
            diff = out_val - golden_val
        print(f"{status} {name}: golden={golden_val!r} out={out_val!r}" + (f" diff={diff!r}" if diff is not None else ""))
        if not ok:
            mismatches.append(name)

    cmp_num("total_gb", golden.get("total_gb"), first_present(totals, ["total_gb"]), rel=True)
    # PRB averages: small abs tol as well as rel via close_rel fallback handled by rel flag
    cmp_num("prb_average_pct", golden.get("prb_average_pct"), first_present(totals, ["prb_average_pct", "prb_avg_pct", "prb_average"]), rel=True)
    cmp_num("prb_average_raw_pct", golden.get("prb_average_raw_pct"), first_present(totals, ["prb_average_raw_pct", "prb_avg_raw_pct", "prb_raw_average_pct"]), rel=True)
    cmp_num("duplicates_dropped", golden.get("duplicates_dropped"), first_present(totals, ["duplicates_dropped", "duplicates"]))
    cmp_num("missing_slots", golden.get("missing_slots"), first_present(totals, ["missing_slots", "missing"]))
    cmp_num("restarts", golden.get("restarts"), first_present(totals, ["restarts"]))
    cmp_num("down_intervals", golden.get("down_intervals"), first_present(totals, ["down_intervals", "down"]))
    cmp_num("rows_read", golden.get("rows_read"), first_present(totals, ["rows_read"]))
    cmp_num("unique_readings", golden.get("unique_readings"), first_present(totals, ["unique_readings"]))

    # Incidents
    golden_inc = [norm_incident(i) for i in golden.get("incidents", [])]
    out_inc_raw = incidents_data if isinstance(incidents_data, list) else incidents_data.get("incidents", [])
    out_inc = [norm_incident(i) for i in (out_inc_raw or [])]
    key = lambda x: (x["site_id"], x["start_utc"] or "", x["end_utc"] or "")
    golden_inc_s = sorted(golden_inc, key=key)
    out_inc_s = sorted(out_inc, key=key)
    if golden_inc_s == out_inc_s:
        print(f"OK  incidents: {len(golden_inc_s)} incidents identical (site,start,end,planned,cells)")
    else:
        print(f"MISMATCH incidents: golden={len(golden_inc_s)} out={len(out_inc_s)}")
        gset = {(i["site_id"], i["start_utc"], i["end_utc"], i["planned"], tuple(i["cells"])) for i in golden_inc_s}
        oset = {(i["site_id"], i["start_utc"], i["end_utc"], i["planned"], tuple(i["cells"])) for i in out_inc_s}
        for item in sorted(gset - oset):
            print(f"  only in golden: {item}")
        for item in sorted(oset - gset):
            print(f"  only in out:    {item}")
        mismatches.append("incidents")

    # Sleeping cells: prefer out/sleeping.json, fall back to summary.json
    out_sleeping = norm_sleeping(sleeping_data)
    if out_sleeping is None and isinstance(summary, dict):
        out_sleeping = norm_sleeping(summary.get("sleeping_cells"))
    golden_sleeping = sorted(golden.get("sleeping_cells", []))
    if out_sleeping is not None and sorted(out_sleeping) == golden_sleeping:
        print(f"OK  sleeping_cells: {golden_sleeping}")
    else:
        print(f"MISMATCH sleeping_cells: golden={golden_sleeping!r} out={out_sleeping!r}")
        mismatches.append("sleeping_cells")

    if mismatches:
        print(f"FAILED: {len(mismatches)} mismatch(es): {', '.join(mismatches)}")
        return 1
    print("ZERO DIFFERENCES: pipeline output matches golden reference exactly (within tolerances).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

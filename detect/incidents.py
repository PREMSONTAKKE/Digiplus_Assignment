"""Incident detection per R4-R6 plus the overnight summary.

A 'record' here is a present reading: (ts_epoch, avail_sec, volume_bytes).
Per-cell logic runs on one cell's records at a time (<=576), never on the
whole dataset.
"""
import config
from pipeline.reader import epoch_to_iso, epoch_to_ist_iso


def cell_down_runs(records):
    """Runs of consecutive down intervals for one cell.

    Returns (runs, blips): runs are dicts with start/end epoch ([start, end)),
    n_down and down_ts list; blips are runs shorter than
    config.INCIDENT_MIN_DOWN_INTERVALS (1-2 intervals after the change
    request; not incidents). A missing interval (gap > 5 min between present
    readings) breaks a run.
    """
    runs, blips = [], []
    cur = []
    for ts, avail, _vol in records:
        if avail == 0:
            if cur and ts == cur[-1] + config.INTERVAL_MINUTES:
                cur.append(ts)
            else:
                _flush(cur, runs, blips)
                cur = [ts]
        else:
            _flush(cur, runs, blips)
            cur = []
    _flush(cur, runs, blips)
    return runs, blips


def _flush(cur, runs, blips):
    if not cur:
        return
    item = {"start_epoch": cur[0], "end_epoch": cur[-1] + config.INTERVAL_MINUTES,
            "n_down": len(cur), "down_ts": list(cur)}
    if len(cur) >= config.INCIDENT_MIN_DOWN_INTERVALS:
        runs.append(item)
    else:
        blips.append(item)


def build_site_incidents(cell_runs, cell_meta, windows_by_site):
    """Merge per-cell runs into site incidents.

    cell_runs: list of dicts {cell_id, start_epoch, end_epoch, n_down, down_ts,
    traffic_lost_bytes}. Only strictly overlapping runs merge; touching runs
    (next.start == current.end) stay separate (see DECISIONS.md).
    """
    by_site = {}
    for run in cell_runs:
        by_site.setdefault(cell_meta[run["cell_id"]]["site_id"], []).append(run)
    incidents = []
    for site_id, runs in by_site.items():
        runs.sort(key=lambda r: (r["start_epoch"], r["cell_id"]))
        merged = None
        for run in runs:
            if merged is not None and run["start_epoch"] < merged["end_epoch"]:
                merged["end_epoch"] = max(merged["end_epoch"], run["end_epoch"])
                merged["cells"].append(run)
                merged["traffic_lost_bytes"] += run["traffic_lost_bytes"]
            else:
                if merged is not None:
                    incidents.append(merged)
                merged = {"site_id": site_id, "start_epoch": run["start_epoch"],
                          "end_epoch": run["end_epoch"], "cells": [run],
                          "traffic_lost_bytes": run["traffic_lost_bytes"]}
        if merged is not None:
            incidents.append(merged)
    incidents.sort(key=lambda i: (i["start_epoch"], i["site_id"]))
    out = []
    for n, inc in enumerate(incidents, start=1):
        cells = sorted({r["cell_id"] for r in inc["cells"]})
        vendors = sorted({cell_meta[c]["vendor"] for c in cells})
        ticket, partial = _classify(inc["site_id"], inc["start_epoch"],
                                    inc["end_epoch"], windows_by_site)
        cell_details = []
        for c in cells:
            cruns = [r for r in inc["cells"] if r["cell_id"] == c]
            cell_details.append({
                "cell_id": c,
                "down_intervals": sum(r["n_down"] for r in cruns),
                "start_utc": epoch_to_iso(min(r["start_epoch"] for r in cruns)),
                "end_utc": epoch_to_iso(max(r["end_epoch"] for r in cruns)),
            })
        out.append({
            "incident_id": "INC-%03d" % n,
            "site_id": inc["site_id"],
            "vendors": vendors,
            "cells": cell_details,
            "cell_ids": cells,
            "start_epoch": inc["start_epoch"],
            "end_epoch": inc["end_epoch"],
            "start_utc": epoch_to_iso(inc["start_epoch"]),
            "end_utc": epoch_to_iso(inc["end_epoch"]),
            "start_ist": epoch_to_ist_iso(inc["start_epoch"]),
            "end_ist": epoch_to_ist_iso(inc["end_epoch"]),
            "duration_minutes": inc["end_epoch"] - inc["start_epoch"],
            "planned": ticket is not None,
            "maintenance_ticket": ticket,
            "partial_overlap_ticket": partial,
            "partial_overlap_note": (
                "Partially overlaps maintenance window %s; unplanned per R6 "
                "(planned requires fully inside one window)." % partial if partial else None),
            "cluster": cell_meta[cells[0]]["cluster"],
            "traffic_lost_bytes": inc["traffic_lost_bytes"],
            "traffic_lost_gb": inc["traffic_lost_bytes"] / config.GB,
        })
    return out


def _classify(site_id, start, end, windows_by_site):
    """Return (containing_ticket, partial_ticket) for this site."""
    containing = None
    partial = None
    for w in windows_by_site.get(site_id, []):
        if w["start_epoch"] <= start and end <= w["end_epoch"]:
            containing = w["ticket"]
        elif w["start_epoch"] < end and start < w["end_epoch"]:
            partial = w["ticket"]
    return containing, partial


def overnight_summary(incidents, cell_meta):
    """What broke last night: unplanned incidents overlapping the overnight window."""
    start = int(_iso(config.OVERNIGHT_START_UTC))
    end = int(_iso(config.OVERNIGHT_END_UTC))
    hits = [i for i in incidents
            if not i["planned"] and i["start_epoch"] < end and start < i["end_epoch"]]
    by_vendor = {}
    by_site = []
    for i in hits:
        for v in i["vendors"]:
            by_vendor[v] = by_vendor.get(v, 0) + 1
        by_site.append(i["site_id"])
    dominant = None
    if by_vendor:
        top = max(by_vendor.values())
        dominant = sorted(v for v, c in by_vendor.items() if c == top)
    if hits:
        names = ", ".join(sorted(set(by_site)))
        dom = ("vendor(s) %s account(s) for the most incidents (%d%% of the "
               "overnight unplanned incidents); no single vendor dominates"
               % (", ".join(dominant), round(100 * max(by_vendor.values()) / len(hits)))
               if dominant and len(dominant) == 1 and max(by_vendor.values()) > len(hits) / 2
               else "no single site or vendor dominates the overnight incidents")
        summary = ("%d unplanned incident(s) hit %d site(s) (%s) overnight; %s."
                   % (len(hits), len(set(by_site)), names, dom))
    else:
        summary = "No unplanned incidents overnight."
    return {
        "window_ist": "2026-12-08 18:00 to 2026-12-09 06:00 IST "
                      "(data covers through 05:25 IST)",
        "window_start_utc": config.OVERNIGHT_START_UTC,
        "window_end_utc": config.OVERNIGHT_END_UTC,
        "unplanned_incident_count": len(hits),
        "incident_ids": [i["incident_id"] for i in hits],
        "sites": sorted(set(by_site)),
        "by_vendor": by_vendor,
        "dominant_vendor": dominant,
        "summary": summary,
    }


def _iso(s):
    from pipeline.reader import parse_ts
    return parse_ts(s)

#!/usr/bin/env python3
"""Whole-file pandas reference implementation. Tests only.

Rules (see task):
 R1 dedup per (cell_id, ts): highest ingest_seq wins.
 R3 volume per cell sorted by ts: first=0, delta else current on counter decrease.
 R4 down iff avail_sec == 0.
 R5 per-cell down runs >= min_down_intervals (default 3 after the change
     request; was 2) consecutive present intervals exactly 5 min apart.
     Optional late file: rows concatenated before R1 dedup.
    (missing breaks); merge per site ONLY strictly overlapping runs.
 R6 planned iff merged incident fully inside ONE maintenance window (IST->UTC).
 R7 PRB percent; CHARLIE fraction x100.
 Sleeping: day2 2026-12-08 silent stretches, see compute().
"""
import argparse
import json
import os
import sys

import pandas as pd

FIVE = pd.Timedelta(minutes=5)
DAY = pd.Timedelta(hours=24)
IST_OFFSET = pd.Timedelta(hours=5, minutes=30)
DAY1 = pd.Timestamp("2026-12-07", tz="UTC")
DAY2 = pd.Timestamp("2026-12-08", tz="UTC")


def _parse_ts(series):
    return pd.to_datetime(series, utc=True, format="mixed", errors="coerce")


def _fmt(ts):
    if ts is None or pd.isna(ts):
        return None
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def compute(kpi_path, cells_path, maint_path, late_path=None,
            min_down_intervals=3):
    cells = pd.read_csv(cells_path, dtype=str, keep_default_na=False)
    # re-read decommissioned_at properly (keep strings); empty = none
    cell_info = {}
    for _, r in cells.iterrows():
        decomm_raw = str(r.get("decommissioned_at", "")).strip()
        decomm = pd.NaT
        if decomm_raw:
            decomm = pd.to_datetime(decomm_raw, utc=True, format="mixed", errors="coerce")
        cell_info[str(r["cell_id"])] = {
            "site_id": str(r.get("site_id", "")).strip() or str(r["cell_id"]).split("-")[0],
            "vendor": str(r.get("vendor", "")).strip().upper(),
            "status": str(r.get("status", "")).strip().lower(),
            "decommissioned_at": decomm,
        }

    maint_windows = {}  # site_id -> list of (start_utc, end_utc, ticket)
    try:
        maint = pd.read_csv(maint_path, dtype=str, keep_default_na=False)
    except Exception:
        maint = pd.DataFrame(columns=["ticket", "site_id", "activity", "start_ist", "end_ist"])
    if len(maint) and "start_ist" in maint.columns:
        starts = _parse_ts(maint["start_ist"]) - IST_OFFSET
        ends = _parse_ts(maint["end_ist"]) - IST_OFFSET
        for i, (_, r) in enumerate(maint.iterrows()):
            if pd.isna(starts.iloc[i]) or pd.isna(ends.iloc[i]):
                continue
            site = str(r.get("site_id", "")).strip()
            maint_windows.setdefault(site, []).append(
                (starts.iloc[i], ends.iloc[i], str(r.get("ticket", "")).strip())
            )
        for site in maint_windows:
            maint_windows[site].sort()

    kpi = pd.read_csv(kpi_path)
    if late_path:
        late = pd.read_csv(late_path)
        kpi = pd.concat([kpi, late], ignore_index=True)
    rows_read = int(len(kpi))
    if rows_read == 0:
        return {
            "rows_read": 0, "duplicates_dropped": 0, "unique_readings": 0,
            "missing_slots": 0, "expected_slots": 0, "active_missing_slots": 0,
            "restarts": 0, "total_bytes": 0, "total_gb": 0.0,
            "prb_average_pct": None, "prb_average_raw_pct": None, "prb_nonblank": 0,
            "down_intervals": 0, "incidents": [], "sleeping_cells": [], "suspects": [],
        }

    kpi["ts"] = _parse_ts(kpi["ts"])
    kpi = kpi.dropna(subset=["ts"])
    kpi["ingest_seq"] = pd.to_numeric(kpi["ingest_seq"], errors="coerce").fillna(0)
    kpi["dl_bytes_total"] = pd.to_numeric(kpi["dl_bytes_total"], errors="coerce").fillna(0)
    kpi["avail_sec"] = pd.to_numeric(kpi["avail_sec"], errors="coerce")
    kpi["prb_util"] = pd.to_numeric(kpi["prb_util"], errors="coerce")

    # R1 dedup: highest ingest_seq wins (stable sort, keep last)
    kpi = kpi.sort_values("ingest_seq", kind="mergesort")
    df = kpi.drop_duplicates(subset=["cell_id", "ts"], keep="last").copy()
    unique_readings = int(len(df))
    duplicates_dropped = int(rows_read - unique_readings)

    # Expected full grid: all cells in cells.csv x 5-min slots in [min_ts, max_ts]
    min_ts, max_ts = df["ts"].min(), df["ts"].max()
    n_slots = int((max_ts - min_ts) / FIVE) + 1 if pd.notna(min_ts) else 0
    n_cells_grid = len(cell_info) if cell_info else int(df["cell_id"].nunique())
    expected_slots = int(n_slots * n_cells_grid)
    missing_slots = int(expected_slots - unique_readings)

    # Active expected: slots before decommissioned_at (if any) per cell
    active_expected = 0
    active_unique = 0
    grid_start = min_ts
    for cid, info in cell_info.items():
        if pd.notna(info["decommissioned_at"]):
            # slots t in [min,max] with t < decommissioned_at
            if info["decommissioned_at"] <= grid_start:
                cnt = 0
            else:
                cnt = int(min(n_slots, ((info["decommissioned_at"] - grid_start) / FIVE).ceil() if (info["decommissioned_at"] - grid_start) % FIVE != pd.Timedelta(0) else (info["decommissioned_at"] - grid_start) / FIVE))
                # number of t = grid_start + k*5m, k<n_slots, t < decomm
                # = ceil((decomm-grid)/5m) when decomm not on grid? t<decomm <=> k < (decomm-grid)/5m
                import math
                ratio = (info["decommissioned_at"] - grid_start) / FIVE
                cnt = int(math.ceil(ratio - 1e-9)) if ratio > 0 else 0
                cnt = max(0, min(n_slots, cnt))
            active_expected += cnt
        else:
            active_expected += n_slots
    # active unique readings: ts < decommissioned_at (or cell not decommissioned)
    def _is_active(row):
        info = cell_info.get(str(row["cell_id"]))
        if info is None or pd.isna(info["decommissioned_at"]):
            return True
        return row["ts"] < info["decommissioned_at"]
    if len(df):
        active_unique = int(df.apply(_is_active, axis=1).sum())
    active_missing_slots = int(active_expected - active_unique)

    # R3 volume per cell sorted by ts
    df = df.sort_values(["cell_id", "ts"], kind="mergesort").reset_index(drop=True)
    prev_counter = df.groupby("cell_id")["dl_bytes_total"].shift(1)
    curr = df["dl_bytes_total"]
    is_first = prev_counter.isna()
    is_restart = (~is_first) & (curr < prev_counter)
    restarts = int(is_restart.sum())
    df["volume"] = 0.0
    mask_delta = (~is_first) & (~is_restart)
    df.loc[mask_delta, "volume"] = (curr - prev_counter)[mask_delta]
    df.loc[is_restart, "volume"] = curr[is_restart]
    df["volume"] = df["volume"].astype("int64")

    total_bytes = int(df["volume"].sum())
    total_gb = total_bytes / 1e9

    # R7 PRB
    prb = df["prb_util"]
    prb_nonblank = int(prb.notna().sum())
    vendors = df["cell_id"].map(lambda c: cell_info.get(str(c), {}).get("vendor", "") if str(c) in cell_info else "")
    corrected = prb.where(vendors != "CHARLIE", prb * 100.0)
    prb_average_raw_pct = float(prb.mean()) if prb_nonblank else None
    prb_average_pct = float(corrected.mean()) if prb_nonblank else None

    down_intervals = int((df["avail_sec"] == 0).sum())

    vol_dict = {}
    for _, r in df.iterrows():
        vol_dict[(str(r["cell_id"]), r["ts"])] = int(r["volume"])

    # R5 per-cell down runs >=2, exactly 5 min apart (missing breaks via gap)
    runs = []  # dict site, cell, start, end, down_ts[]
    for cid, grp in df.groupby("cell_id", sort=True):
        cid = str(cid)
        site = cell_info.get(cid, {}).get("site_id") or cid.split("-")[0]
        down_ts = list(grp.loc[grp["avail_sec"] == 0, "ts"])
        if len(down_ts) < 1:
            continue
        groups = [[down_ts[0]]]
        for t in down_ts[1:]:
            if t - groups[-1][-1] == FIVE:
                groups[-1].append(t)
            else:
                groups.append([t])
        for g in groups:
            if len(g) >= min_down_intervals:
                runs.append({
                    "site_id": site, "cell_id": cid,
                    "start": g[0], "end": g[-1] + FIVE, "down_ts": list(g),
                })

    # Merge per site ONLY strictly overlapping runs (touching does NOT merge)
    incidents = []
    by_site = {}
    for run in runs:
        by_site.setdefault(run["site_id"], []).append(run)
    for site in sorted(by_site):
        site_runs = sorted(by_site[site], key=lambda x: (x["start"], x["end"], x["cell_id"]))
        merged = []
        for run in site_runs:
            if merged and run["start"] < merged[-1]["end"] and run["start"] != merged[-1]["end"]:
                # strict overlap: run.start < cur.end (touching == excluded above)
                # also need overlap duration >0 which start<end ensures given sorted
                m = merged[-1]
                if run["end"] > m["end"]:
                    m["end"] = run["end"]
                m["cells_set"].add(run["cell_id"])
                m["down"].extend([(run["cell_id"], t) for t in run["down_ts"]])
            else:
                merged.append({
                    "site_id": site, "start": run["start"], "end": run["end"],
                    "cells_set": {run["cell_id"]},
                    "down": [(run["cell_id"], t) for t in run["down_ts"]],
                })
        for m in merged:
            # R6 planned iff fully inside ONE maintenance window for site
            planned = False
            ticket = None
            for (ws, we, tk) in maint_windows.get(site, []):
                if ws <= m["start"] and m["end"] <= we:
                    planned = True
                    ticket = tk
                    break
            traffic_lost = 0
            for (cid, t) in m["down"]:
                baseline = vol_dict.get((cid, t - DAY), 0)
                actual = vol_dict.get((cid, t), 0)
                traffic_lost += int(baseline - actual)
            incidents.append({
                "site_id": site,
                "cells": sorted(m["cells_set"]),
                "start_utc": _fmt(m["start"]),
                "end_utc": _fmt(m["end"]),
                "duration_minutes": int((m["end"] - m["start"]) / pd.Timedelta(minutes=1)),
                "planned": bool(planned),
                "maintenance_ticket": ticket,
                "traffic_lost_bytes": int(traffic_lost),
                "traffic_lost_gb": traffic_lost / 1e9,
            })
    incidents.sort(key=lambda x: (x["start_utc"] or "", x["site_id"]))

    # ---- Sleeping cells (day2 = 2026-12-08 UTC) ----
    decommissioned_cells = {
        cid for cid, info in cell_info.items()
        if pd.notna(info["decommissioned_at"]) or info.get("status") == "decommissioned"
    }
    suspects = []
    day2_df = df[df["ts"].dt.normalize() == DAY2]
    for cid, grp in day2_df.groupby("cell_id", sort=True):
        cid = str(cid)
        if cid in decommissioned_cells:
            continue
        grp = grp.sort_values("ts", kind="mergesort")
        site = cell_info.get(cid, {}).get("site_id") or cid.split("-")[0]

        groups = []
        cur = []
        for _, r in grp.iterrows():
            silent = (r["avail_sec"] > 0) and (int(r["volume"]) == 0)
            if silent:
                if cur and (r["ts"] - cur[-1]) <= pd.Timedelta(minutes=10):
                    cur.append(r["ts"])
                else:
                    if cur:
                        groups.append(cur)
                    cur = [r["ts"]]
            else:
                if cur:
                    groups.append(cur)
                    cur = []
        if cur:
            groups.append(cur)

        # per-cell row lookup for avail check / volumes
        avail_by_ts = {r["ts"]: r["avail_sec"] for _, r in grp.iterrows()}
        for g in groups:
            if len(g) < 30:
                continue
            start, end = g[0], g[-1] + FIVE
            if (end - start) < pd.Timedelta(minutes=180):
                continue
            # all avail>0 in stretch (present rows)
            in_stretch = [t for t in avail_by_ts if start <= t < end]
            if not in_stretch or any(not (avail_by_ts[t] > 0) for t in in_stretch):
                continue
            # baseline: day1 same clock times in [start,end)
            baseline = 0
            t = start - DAY
            end1 = end - DAY
            while t < end1:
                baseline += vol_dict.get((cid, t), 0)
                t += FIVE
            if baseline < int(1e9):
                continue
            # exclude stretches overlapping planned maintenance for site
            overlapped = False
            for (ws, we, tk) in maint_windows.get(site, []):
                if start < we and ws < end:
                    overlapped = True
                    break
            if overlapped:
                continue
            actual = sum(vol_dict.get((cid, t), 0) for t in in_stretch)
            lost = int(baseline - actual)
            suspects.append({
                "cell_id": cid,
                "start_utc": _fmt(start),
                "end_utc": _fmt(end),
                "baseline_gb": baseline / 1e9,
                "traffic_lost_gb": lost / 1e9,
                "silent_intervals": int(len(g)),
            })
    suspects.sort(key=lambda x: (x["cell_id"], x["start_utc"] or ""))
    sleeping_cells = sorted({s["cell_id"] for s in suspects})

    return {
        "rows_read": rows_read,
        "duplicates_dropped": duplicates_dropped,
        "unique_readings": unique_readings,
        "missing_slots": missing_slots,
        "expected_slots": expected_slots,
        "active_missing_slots": active_missing_slots,
        "restarts": restarts,
        "total_bytes": total_bytes,
        "total_gb": total_gb,
        "prb_average_pct": prb_average_pct,
        "prb_average_raw_pct": prb_average_raw_pct,
        "prb_nonblank": prb_nonblank,
        "down_intervals": down_intervals,
        "incidents": incidents,
        "sleeping_cells": sleeping_cells,
        "suspects": suspects,
    }


def _repo_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv=None):
    p = argparse.ArgumentParser(description="Reference recomputation (writes tests/golden.json)")
    p.add_argument("--write-golden", action="store_true", help="write tests/golden.json (also default)")
    p.add_argument("--late", default=None, help="optional late-rows CSV concatenated before dedup")
    p.add_argument("--min-down", type=int, default=3, help="incident min down intervals (change request: 3)")
    args = p.parse_args(argv)
    root = _repo_root()
    result = compute(
        os.path.join(root, "data", "kpi_5min.csv"),
        os.path.join(root, "data", "cells.csv"),
        os.path.join(root, "data", "maintenance.csv"),
        late_path=args.late,
        min_down_intervals=args.min_down,
    )
    golden_path = os.path.join(root, "tests", "golden.json")
    with open(golden_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
    planned = sum(1 for i in result["incidents"] if i["planned"])
    print(f"rows_read={result['rows_read']} duplicates_dropped={result['duplicates_dropped']} "
          f"unique_readings={result['unique_readings']} missing_slots={result['missing_slots']} "
          f"expected_slots={result['expected_slots']} active_missing_slots={result['active_missing_slots']}")
    print(f"restarts={result['restarts']} total_bytes={result['total_bytes']} total_gb={result['total_gb']}")
    print(f"prb_average_pct={result['prb_average_pct']} prb_average_raw_pct={result['prb_average_raw_pct']} "
          f"prb_nonblank={result['prb_nonblank']} down_intervals={result['down_intervals']}")
    print(f"incidents={len(result['incidents'])} planned={planned} unplanned={len(result['incidents'])-planned}")
    print(f"sleeping_cells={result['sleeping_cells']}")
    print(f"wrote {golden_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Merge step: stream each worker shard cell-by-cell.

Shard files are per-cell CSVs written in timestamp order by the owning
worker, so merge processes one cell at a time (<=576 readings) and never
holds the full dataset. It produces totals, the state grid, per-cell down
runs (with previous-day traffic-lost estimates), blips, hourly traffic and
sleeping-cell verdicts.
"""
import collections
import csv
import glob
import os

import config
from detect import incidents as incidents_mod
from detect import sleeping as sleeping_mod
from pipeline.reader import epoch_to_iso


def _find_shard(shards_root, cell_id):
    hits = glob.glob(os.path.join(shards_root, "worker_*", cell_id + ".csv"))
    return hits[0] if hits else None


def _read_cell_shard(path):
    records = []
    if path is None:
        return records
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            prb = row["prb_util"]
            records.append({
                "ts_epoch": int(row["ts_epoch"]),
                "avail_sec": int(row["avail_sec"]),
                "prb": float(prb) if prb != "" else None,
                "volume_bytes": int(row["volume_bytes"]),
                "rrc_conn": int(row["rrc_conn"]),
                "counter": int(row["dl_bytes_total"]),
            })
    records.sort(key=lambda r: r["ts_epoch"])
    return records


def merge_shards(shards_root, cells, cell_meta, windows_by_site, intervals,
                 worker_stats):
    """cells: ordered meta list. intervals: ordered global epoch list."""
    interval_set = set(intervals)
    totals = {
        "duplicates_dropped": sum(s["duplicates_dropped"] for s in worker_stats),
        "late_rows_after_close": sum(s["late_rows_after_close"] for s in worker_stats),
        "restarts": sum(s["restarts"] for s in worker_stats),
        "rows_received_by_workers": sum(s["rows_received"] for s in worker_stats),
        "total_bytes": 0,
        "down_intervals": 0,
        "prb_sum": 0.0,
        "prb_count": 0,
        "unique_readings": 0,
        "missing_slots": 0,
        "active_missing_slots": 0,
    }
    cell_runs = []
    blips = []
    down_events_by_site = collections.defaultdict(list)
    hourly_bytes = collections.defaultdict(int)
    grid_states = {}
    per_cell = {}
    suspects = []
    rejected = collections.Counter()

    for meta in cells:
        cell_id = meta["cell_id"]
        path = _find_shard(shards_root, cell_id)
        records = _read_cell_shard(path)
        present = {r["ts_epoch"] for r in records}
        vol_by_ts = {r["ts_epoch"]: r["volume_bytes"] for r in records}
        avail_by_ts = {r["ts_epoch"]: r["avail_sec"] for r in records}

        # Totals
        cell_bytes = 0
        cell_down = 0
        for r in records:
            cell_bytes += r["volume_bytes"]
            if r["avail_sec"] == 0:
                cell_down += 1
                down_events_by_site[meta["site_id"]].append(r["ts_epoch"])
            if r["prb"] is not None:
                totals["prb_sum"] += r["prb"]
                totals["prb_count"] += 1
            hourly_bytes[r["ts_epoch"] // 60] += r["volume_bytes"]
        totals["total_bytes"] += cell_bytes
        totals["down_intervals"] += cell_down
        totals["unique_readings"] += len(records)

        # Grid state string
        decom = meta["decommissioned_epoch"]
        chars = []
        active_missing = 0
        for t in intervals:
            if decom is not None and t >= decom:
                chars.append("X")
            elif t in present:
                chars.append("D" if avail_by_ts.get(t) == 0 else "U")
            else:
                chars.append("M")
                if decom is None or t < decom:
                    active_missing += 1
        grid_states[cell_id] = "".join(chars)
        totals["missing_slots"] += len(intervals) - len(present & interval_set)
        totals["active_missing_slots"] += active_missing

        # Down runs + blips for this cell
        run_list, blip_list = incidents_mod.cell_down_runs(
            [(r["ts_epoch"], r["avail_sec"], r["volume_bytes"]) for r in records])
        for run in run_list:
            lost = 0
            for t in run["down_ts"]:
                lost += vol_by_ts.get(t - 1440, 0) - vol_by_ts.get(t, 0)
            cell_runs.append({
                "cell_id": cell_id,
                "start_epoch": run["start_epoch"],
                "end_epoch": run["end_epoch"],
                "n_down": run["n_down"],
                "down_ts": run["down_ts"],
                "traffic_lost_bytes": lost,
            })
        for b in blip_list:
            blips.append({
                "cell_id": cell_id,
                "site_id": meta["site_id"],
                "ts_epoch": b["start_epoch"],
                "ts_utc": epoch_to_iso(b["start_epoch"]),
            })

        # Sleeping verdict for this cell
        suspect, reason = sleeping_mod.evaluate_cell(
            meta, records, windows_by_site.get(meta["site_id"], []))
        if suspect is not None:
            suspects.append(suspect)
        elif reason is not None:
            rejected[reason] += 1

        per_cell[cell_id] = {
            "total_bytes": cell_bytes,
            "total_gb": cell_bytes / config.GB,
            "down_intervals": cell_down,
            "present": len(records),
        }

    suspects, peer_rejected = sleeping_mod.peer_wide_filter(suspects)
    if peer_rejected:
        rejected["peer_wide"] += len(peer_rejected)
    suspects.sort(key=lambda s: (-s["traffic_lost_bytes"], s["cell_id"]))

    return {
        "totals": totals,
        "per_cell": per_cell,
        "grid_states": grid_states,
        "cell_runs": cell_runs,
        "blips": blips,
        "down_events_by_site": dict(down_events_by_site),
        "hourly_bytes": dict(hourly_bytes),
        "suspects": suspects,
        "rejected": dict(rejected),
    }


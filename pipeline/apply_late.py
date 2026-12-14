#!/usr/bin/env python3
"""Apply the late-collector file (kpi_late.csv) to the existing shards.

Change request: a collector was offline and has now sent what it held.
These rows are more than 2 hours late. Some fill gaps in the original feed,
some replace readings already processed (R1 still applies: highest
ingest_seq wins; every late row's ingest_seq is newer than the original
feed's maximum, so a late row always wins its (cell, interval)).

To avoid re-reading the whole original feed, this step streams only the
small late file (grouped per cell) and rewrites only the affected cells'
shard files under out/shards/, recomputing their counter volumes (R3) in
timestamp order. Unaffected shards are untouched. Afterwards run:

    python run.py --no-serve --reuse-shards

which re-runs merge/detect/export from the updated shards.

Idempotent: if out/late_stats.json already records this exact late file
(sha256 match), the step is a no-op.
"""
import argparse
import csv
import glob
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from pipeline.reader import iter_kpi_rows, load_cells
from pipeline.worker import SHARD_HEADER


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_shard(shards_root, cell_id):
    hits = glob.glob(os.path.join(shards_root, "worker_*", cell_id + ".csv"))
    return hits[0] if hits else None


def _read_shard(path):
    records = {}
    if path is None:
        return records
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            records[int(row["ts_epoch"])] = {
                "ts_epoch": int(row["ts_epoch"]),
                "avail_sec": int(row["avail_sec"]),
                "prb_scaled": row["prb_util"],
                "rrc_conn": int(row["rrc_conn"]),
                "counter": int(row["dl_bytes_total"]),
                "drop_calls": int(row["drop_calls"]),
                "call_attempts": int(row["call_attempts"]),
            }
    return records


def _count_restarts(records_sorted):
    n = 0
    prev = None
    for r in records_sorted:
        if prev is not None and r["counter"] < prev:
            n += 1
        prev = r["counter"]
    return n


def _prb_sums(records_sorted, scale):
    corr_sum = corr_n = raw_sum = 0.0
    raw_n = 0
    for r in records_sorted:
        p = r["prb_scaled"]
        if p != "":
            x = float(p)
            corr_sum += x
            corr_n += 1
            raw_sum += x / scale if scale else x
            raw_n += 1
    return corr_sum, corr_n, raw_sum, raw_n


def apply_late(late_path, out_dir):
    shards_root = os.path.join(out_dir, "shards")
    stats_path = os.path.join(out_dir, "late_stats.json")
    digest = _sha256(late_path)
    if os.path.exists(stats_path):
        with open(stats_path, encoding="utf-8") as f:
            prev = json.load(f)
        if prev.get("late_file_sha256") == digest:
            print("late file already applied (sha256 match); no-op")
            return prev

    cells, cell_meta = load_cells(config.CELLS_PATH)

    # Stream the late file once; dedup within it by highest ingest_seq (R1).
    rows_read = 0
    late_by_cell = {}  # cell_id -> {ts_epoch: row tuple}
    for (seq, ts, cell_id, counter, prb, rrc, drops, attempts, avail) in \
            iter_kpi_rows(late_path):
        rows_read += 1
        per_cell = late_by_cell.setdefault(cell_id, {})
        old = per_cell.get(ts)
        if old is None or seq > old[0]:
            per_cell[ts] = (seq, counter, prb, rrc, drops, attempts, avail)
    unique_late = sum(len(v) for v in late_by_cell.values())

    prev_summary = {}
    summary_path = os.path.join(out_dir, "summary.json")
    if os.path.exists(summary_path):
        with open(summary_path, encoding="utf-8") as f:
            prev_summary = json.load(f)
    prev_totals = prev_summary.get("totals", {})

    inserted = replaced = 0
    affected = []
    delta_restarts = 0
    d_corr_sum = d_corr_n = d_raw_sum = d_raw_n = 0.0
    d_corr_n_i = d_raw_n_i = 0

    for cell_id, late_rows in sorted(late_by_cell.items()):
        meta = cell_meta.get(cell_id)
        if meta is None:
            continue
        scale = config.PRB_SCALE_BY_VENDOR.get(meta["vendor"], 1.0)
        shard_path = _find_shard(shards_root, cell_id)
        records = _read_shard(shard_path)
        old_sorted = [records[t] for t in sorted(records)]
        old_restarts = _count_restarts(old_sorted)
        o_corr_sum, o_corr_n, o_raw_sum, o_raw_n = _prb_sums(old_sorted, scale)

        for ts, (seq, counter, prb, rrc, drops, attempts, avail) in \
                sorted(late_rows.items()):
            if ts in records:
                replaced += 1
            else:
                inserted += 1
            records[ts] = {
                "ts_epoch": ts,
                "avail_sec": avail,
                "prb_scaled": "" if prb == "" else repr(round(float(prb) * scale, 6)),
                "rrc_conn": rrc,
                "counter": counter,
                "drop_calls": drops,
                "call_attempts": attempts,
            }
        new_sorted = [records[t] for t in sorted(records)]
        delta_restarts += _count_restarts(new_sorted) - old_restarts
        n_corr_sum, n_corr_n, n_raw_sum, n_raw_n = _prb_sums(new_sorted, scale)
        d_corr_sum += n_corr_sum - o_corr_sum
        d_raw_sum += n_raw_sum - o_raw_sum
        d_corr_n_i += n_corr_n - o_corr_n
        d_raw_n_i += n_raw_n - o_raw_n

        # Rewrite this cell's shard with volumes recomputed in time order (R3).
        os.makedirs(os.path.dirname(shard_path), exist_ok=True)
        prev_counter = None
        with open(shard_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(SHARD_HEADER)
            for r in new_sorted:
                if prev_counter is None:
                    volume = 0
                elif r["counter"] < prev_counter:
                    volume = r["counter"]
                else:
                    volume = r["counter"] - prev_counter
                prev_counter = r["counter"]
                w.writerow([cell_id, r["ts_epoch"], r["avail_sec"], r["prb_scaled"],
                            volume, 1 if r["avail_sec"] == 0 else 0, r["rrc_conn"],
                            r["counter"], r["drop_calls"], r["call_attempts"]])
        affected.append(cell_id)

    stats = {
        "late_file": os.path.relpath(late_path, config.BASE_DIR),
        "late_file_sha256": digest,
        "rows_read_late": rows_read,
        "unique_late_readings": unique_late,
        "duplicates_within_late_dropped": rows_read - unique_late,
        "inserted_gap_rows": inserted,
        "replacement_rows": replaced,
        "affected_cells": affected,
        "delta_restarts": delta_restarts,
        "prb_corrected_sum_delta": d_corr_sum,
        "prb_count_delta": d_corr_n_i,
        "prb_raw_sum_delta": d_raw_sum,
        "prb_raw_count_delta": d_raw_n_i,
        "prev_totals": {
            "rows_read": prev_totals.get("rows_read"),
            "total_gb": prev_totals.get("total_gb"),
            "restarts": prev_totals.get("restarts"),
            "prb_average_pct": prev_totals.get("prb_average_pct"),
            "prb_average_raw_pct": prev_totals.get("prb_average_raw_pct"),
            "prb_nonblank": prev_totals.get("prb_nonblank"),
        },
        "prev_incidents": prev_summary.get("incidents"),
    }
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    print("late rows=%d unique=%d inserted=%d replaced=%d affected_cells=%d"
          % (rows_read, unique_late, inserted, replaced, len(affected)))
    print("wrote %s" % stats_path)
    return stats


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Apply kpi_late.csv to existing shards (no full re-read).")
    p.add_argument("--late", default=os.path.join(config.DATA_DIR, "kpi_late.csv"))
    p.add_argument("--outdir", default=config.OUT_DIR)
    args = p.parse_args(argv)
    apply_late(args.late, args.outdir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

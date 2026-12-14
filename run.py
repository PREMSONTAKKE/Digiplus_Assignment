#!/usr/bin/env python3
"""Single entry point: audit -> streaming pipeline -> detect -> export -> serve.

Usage:
  python run.py                 full run, then serve the console on :8000
  python run.py --no-serve      full run without serving (tests/CI)
  python run.py --help          show options
"""
import argparse
import json
import multiprocessing as mp
import os
import shutil
import sys
import time
import tracemalloc

import config
from pipeline import audit as audit_mod
from pipeline import merge as merge_mod
from pipeline.reader import (iter_kpi_rows, load_cells, load_maintenance,
                             shard_for)
from pipeline.worker import worker_main


def run_pipeline(kpi_path, out_dir, n_workers):
    """Reader (this process) -> bounded queues -> N shard workers -> stats."""
    cells, cell_meta = load_cells(config.CELLS_PATH)
    shards_root = os.path.join(out_dir, "shards")
    if os.path.exists(shards_root):
        shutil.rmtree(shards_root)
    os.makedirs(shards_root, exist_ok=True)

    queue_by_worker = {i: None for i in range(n_workers)}
    procs = []
    ctx = mp.get_context("spawn")
    for wid in range(n_workers):
        meta_subset = {
            cid: (m["vendor"], config.PRB_SCALE_BY_VENDOR.get(m["vendor"], 1.0))
            for cid, m in cell_meta.items() if shard_for(cid, n_workers) == wid
        }
        q = ctx.Queue(maxsize=config.QUEUE_MAXSIZE)
        queue_by_worker[wid] = q
        proc = ctx.Process(target=worker_main,
                           args=(wid, q, shards_root, meta_subset),
                           name="kpi-worker-%d" % wid)
        proc.start()
        procs.append(proc)

    rows_read = 0
    min_ts, max_ts = None, None
    batch = 0
    try:
        for (seq, ts, cell_id, counter, prb, rrc, drops, attempts, avail) \
                in iter_kpi_rows(kpi_path):
            rows_read += 1
            min_ts = ts if min_ts is None else min(min_ts, ts)
            max_ts = ts if max_ts is None else max(max_ts, ts)
            queue_by_worker[shard_for(cell_id, n_workers)].put(
                ("row", seq, ts, cell_id, counter, prb, rrc, drops, attempts, avail))
            batch += 1
            if batch >= config.BATCH_SIZE:
                batch = 0
                wm = max_ts - config.LATE_BOUND_MINUTES
                for q in queue_by_worker.values():
                    q.put(("watermark", wm))
        for q in queue_by_worker.values():
            q.put(("eof", None))
    finally:
        for proc in procs:
            proc.join(timeout=180)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=10)
    for proc in procs:
        if proc.exitcode not in (0, None):
            raise RuntimeError("worker %s exited with code %s"
                               % (proc.name, proc.exitcode))

    worker_stats = []
    for wid in range(n_workers):
        with open(os.path.join(shards_root, "worker_%d_stats.json" % wid),
                  encoding="utf-8") as f:
            worker_stats.append(json.load(f))
    return {
        "rows_read": rows_read,
        "min_ts": min_ts,
        "max_ts": max_ts,
        "worker_stats": worker_stats,
        "shards_root": shards_root,
        "cells": cells,
        "cell_meta": cell_meta,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Mobile KPI pipeline: audit -> streaming pipeline "
                    "(multi-worker) -> incident/sleeping detection -> "
                    "JSON export -> static console server.")
    parser.add_argument("--input", default=config.KPI_PATH,
                        help="path to kpi_5min.csv (default: data/kpi_5min.csv)")
    parser.add_argument("--outdir", default=config.OUT_DIR,
                        help="output directory (default: out/)")
    parser.add_argument("--workers", type=int, default=config.WORKER_COUNT,
                        help="number of shard workers (default: 4)")
    parser.add_argument("--port", type=int, default=8000,
                        help="console server port (default: 8000)")
    parser.add_argument("--no-serve", action="store_true",
                        help="run pipeline/detect/export but do not serve")
    parser.add_argument("--skip-audit", action="store_true",
                        help="skip the Phase 1 audit pass")
    parser.add_argument("--reuse-shards", action="store_true",
                        help="skip audit+workers; merge existing out/shards "
                             "(use after python -m pipeline.apply_late)")
    args = parser.parse_args(argv)

    t0 = time.time()
    os.makedirs(args.outdir, exist_ok=True)

    print("[phase 1] data audit (streaming)...")
    audit = None
    if not args.skip_audit and not args.reuse_shards:
        audit = audit_mod.run_audit(args.input, config.CELLS_PATH,
                                    config.MAINTENANCE_PATH, args.outdir)
        print("  audit: reconciliation holds=%s, dictionary error=%s"
              % (audit["reconciliation"]["holds"],
                 bool(audit.get("dictionary_error"))))

    # Peak-memory measurement covers the shipped streaming pipeline (reader +
    # merge in this process); the one-off audit pass above is excluded.
    tracemalloc.start()
    late_stats = None
    late_stats_path = os.path.join(args.outdir, "late_stats.json")
    if args.reuse_shards:
        print("[change] reusing existing shards "
              "(audit + worker pass skipped)...")
        cells, cell_meta = load_cells(config.CELLS_PATH)
        shards_root = os.path.join(args.outdir, "shards")
        worker_stats = []
        for wid in range(args.workers):
            with open(os.path.join(shards_root,
                                   "worker_%d_stats.json" % wid),
                      encoding="utf-8") as f:
                worker_stats.append(json.load(f))
        prev_summary = {}
        prev_path = os.path.join(args.outdir, "summary.json")
        if os.path.exists(prev_path):
            with open(prev_path, encoding="utf-8") as f:
                prev_summary = json.load(f)
        if os.path.exists(late_stats_path):
            with open(late_stats_path, encoding="utf-8") as f:
                late_stats = json.load(f)
        prev_rows = (prev_summary.get("totals") or {}).get("rows_read", 0)
        pipe = {
            "rows_read": prev_rows + (late_stats["rows_read_late"]
                                      if late_stats else 0),
            "min_ts": min(s["min_ts"] for s in worker_stats),
            "max_ts": max(s["max_ts"] for s in worker_stats),
            "worker_stats": worker_stats,
            "shards_root": shards_root,
            "cells": cells,
            "cell_meta": cell_meta,
        }
    else:
        print("[phase 3] streaming pipeline (%d workers, batch=%d)..."
              % (args.workers, config.BATCH_SIZE))
        pipe = run_pipeline(args.input, args.outdir, args.workers)
    cells, cell_meta = pipe["cells"], pipe["cell_meta"]
    windows = load_maintenance(config.MAINTENANCE_PATH)
    windows_by_site = {}
    for w in windows:
        windows_by_site.setdefault(w["site_id"], []).append(w)

    intervals = list(range(pipe["min_ts"], pipe["max_ts"] + 1, 5))
    merged = merge_mod.merge_shards(pipe["shards_root"], cells, cell_meta,
                                    windows_by_site, intervals,
                                    pipe["worker_stats"])
    if args.reuse_shards:
        # Totals now span original feed + late file: recompute the dropped
        # count so the reconciliation equation still holds exactly.
        merged["totals"]["duplicates_dropped"] = (
            pipe["rows_read"] - merged["totals"]["unique_readings"])
        if late_stats:
            prev_restarts = (late_stats.get("prev_totals") or {}).get("restarts")
            if prev_restarts is not None:
                merged["totals"]["restarts"] = (
                    prev_restarts + late_stats.get("delta_restarts", 0))

    print("[phase 4] incident detection...")
    from detect.incidents import build_site_incidents, overnight_summary
    incidents = build_site_incidents(merged["cell_runs"], cell_meta,
                                     windows_by_site)
    blips_out = [{
        "cell_id": b["cell_id"], "site_id": b["site_id"],
        "ts_utc": b["ts_utc"],
        "ts_ist": __import__("pipeline.reader", fromlist=["epoch_to_ist_iso"])
        .epoch_to_ist_iso(b["ts_epoch"]),
    } for b in merged["blips"]]
    overnight = overnight_summary(incidents, cell_meta)
    peaceful = []
    for w in windows:
        site_down = merged["down_events_by_site"].get(w["site_id"], [])
        if not any(w["start_epoch"] <= t < w["end_epoch"] for t in site_down):
            peaceful.append({"ticket": w["ticket"], "site_id": w["site_id"],
                             "activity": w["activity"],
                             "start_ist": w["start_ist"], "end_ist": w["end_ist"]})

    print("[phase 7] export...")
    _, peak_main = tracemalloc.get_traced_memory()
    pipeline_info = {
        "workers": args.workers,
        "batch_size": config.BATCH_SIZE,
        "queue_maxsize": config.QUEUE_MAXSIZE,
        "elapsed_seconds": round(time.time() - t0, 2),
        "peak_memory_mb_main_process": round(peak_main / (1024 * 1024), 2),
        "peak_memory_mb_workers": [s["peak_memory_mb"] for s in pipe["worker_stats"]],
        "rows_per_worker": [s["rows_received"] for s in pipe["worker_stats"]],
    }
    if late_stats and args.reuse_shards:
        pt = late_stats.get("prev_totals") or {}
        base_corr_sum = (pt.get("prb_average_pct") or 0.0) * (pt.get("prb_nonblank") or 0)
        base_raw_sum = (pt.get("prb_average_raw_pct") or 0.0) * (pt.get("prb_nonblank") or 0)
        new_corr_n = (pt.get("prb_nonblank") or 0) + late_stats.get("prb_count_delta", 0)
        new_raw_avg = ((base_raw_sum + late_stats.get("prb_raw_sum_delta", 0.0))
                       / new_corr_n if new_corr_n else None)
    else:
        new_raw_avg = (audit["dictionary_error"]["effect_on_headline"]
                       ["prb_average_raw_pct"] if audit and audit.get("dictionary_error") else None)
    totals_extra = {
        "rows_read": pipe["rows_read"],
        "prb_average_raw_pct": new_raw_avg,
        "late_rows_read": late_stats["rows_read_late"] if late_stats else 0,
        "late_inserted_gap_rows": late_stats["inserted_gap_rows"] if late_stats else 0,
        "late_replacement_rows": late_stats["replacement_rows"] if late_stats else 0,
    }
    from export.build_export import build_export
    summary = build_export(args.outdir, cells, cell_meta, windows, merged,
                           incidents, blips_out, overnight, peaceful,
                           intervals, totals_extra,
                           audit.get("dictionary_error") if audit else None,
                           pipeline_info)
    if late_stats and args.reuse_shards:
        import hashlib as _hl
        t_now = summary["totals"]
        seed = "%s|%s|%s" % (t_now["total_bytes"],
                             summary["incidents"]["unplanned"],
                             late_stats.get("late_file_sha256", ""))
        receipt = {
            "receipt_id": "RCPT-" + _hl.sha256(seed.encode()).hexdigest()[:12].upper(),
            "change_request": {
                "late_file": late_stats.get("late_file"),
                "late_rows_read": late_stats.get("rows_read_late"),
                "inserted_gap_rows": late_stats.get("inserted_gap_rows"),
                "replacement_rows": late_stats.get("replacement_rows"),
                "affected_cells": late_stats.get("affected_cells"),
                "incident_rule": ">=3 consecutive down intervals (was >=2)",
            },
            "A6": {
                "question": "Total traffic after the change, GBt",
                "answer_gb": t_now["total_gb"],
                "total_bytes": t_now["total_bytes"],
                "before_change_gb": (late_stats.get("prev_totals") or {}).get("total_gb"),
            },
            "A7": {
                "question": "Unplanned incidents after the change",
                "answer": summary["incidents"]["unplanned"],
                "planned": summary["incidents"]["planned"],
                "total_incidents": summary["incidents"]["total"],
                "blips": summary["incidents"]["blips"],
                "before_change": late_stats.get("prev_incidents"),
            },
            "verification": summary["verification"],
            "totals_after_change": t_now,
            "sleeping_cells_after_change": summary["sleeping_cells"],
        }
        for dest in (os.path.join(args.outdir, "receipt.json"),
                     os.path.join(config.BASE_DIR, "RECEIPT.json")):
            with open(dest, "w", encoding="utf-8") as f:
                json.dump(receipt, f, indent=1)
        print("  receipt: %s (A6=%.3f GB, A7=%d unplanned)"
              % (receipt["receipt_id"], t_now["total_gb"],
                 summary["incidents"]["unplanned"]))
    tracemalloc.stop()

    t = summary["totals"]
    v = summary["verification"]
    print("=" * 60)
    print("VERIFICATION")
    print("  rows read            : %d" % t["rows_read"])
    print("  duplicates dropped   : %d" % t["duplicates_dropped"])
    print("  missing slots        : %d (active %d)"
          % (t["missing_slots"], t["active_missing_slots"]))
    print("  restarts             : %d" % t["restarts"])
    print("  late rows after close: %d" % t["late_rows_after_close"])
    print("  reconciliation       : %d - %d + %d = %d (expected %d, holds=%s)"
          % (t["rows_read"], t["duplicates_dropped"], t["missing_slots"],
             v["reconciled_slots"], t["expected_slots"], v["holds"]))
    print("  total traffic        : %.3f GB" % t["total_gb"])
    print("  PRB average          : %.6f%% corrected (raw %.6f%%)"
          % (t["prb_average_pct"] or 0, t["prb_average_raw_pct"] or 0))
    print("  incidents            : %d total (%d planned, %d unplanned), %d blips"
          % (summary["incidents"]["total"], summary["incidents"]["planned"],
             summary["incidents"]["unplanned"], summary["incidents"]["blips"]))
    print("  sleeping cells       : %d %s"
          % (summary["sleeping_cells"]["count"], summary["sleeping_cells"]["cells"]))
    print("  elapsed %.1fs; peak main %.1f MB; workers %s MB"
          % (pipeline_info["elapsed_seconds"],
             pipeline_info["peak_memory_mb_main_process"],
             pipeline_info["peak_memory_mb_workers"]))
    print("=" * 60)

    if args.no_serve:
        print("Done (--no-serve). Outputs in %s" % args.outdir)
        return 0

    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=config.BASE_DIR, **kw)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("Console: http://127.0.0.1:%d/console/  (Ctrl+C to stop)" % args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

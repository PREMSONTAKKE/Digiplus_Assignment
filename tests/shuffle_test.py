#!/usr/bin/env python3
"""Shuffle KPI rows within the 2-hour lateness bound, write
out/shuffled_kpi.csv, then invoke the pipeline via subprocess.

Method: every row gets a synthetic arrival time = its interval time plus a
random delay of 0..115 minutes (multiples of 5). Rows are emitted in
arrival-time order (ties by ingest_seq). Any row emitted earlier therefore
has interval <= this row's arrival <= this row's interval + 115 min, so no
row ever arrives more than 115 minutes (23 intervals) after the latest
interval emitted before it — provably inside the R2 bound.

Usage: python tests/shuffle_test.py [--no-pipeline]
Seed 42.
"""
import csv
import datetime
import os
import random
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = 42
MAX_DELAY_MINUTES = 115


def _epoch_minutes(ts):
    dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return int(dt.timestamp() // 60)


def write_shuffled(src, shuffled):
    rng = random.Random(SEED)
    with open(src, newline="", encoding="utf-8") as fin:
        reader = csv.reader(fin)
        header = next(reader, None)
        if header is None:
            return 0
        ts_idx = header.index("ts")
        seq_idx = header.index("ingest_seq")
        decorated = []
        for r in reader:
            delay = 5 * rng.randrange(0, MAX_DELAY_MINUTES // 5 + 1)
            arrival = _epoch_minutes(r[ts_idx]) + delay
            decorated.append((arrival, int(r[seq_idx]), r))
    decorated.sort(key=lambda x: (x[0], x[1]))
    # verify the bound on the emitted sequence
    max_ts, worst = None, 0
    for _arrival, _seq, r in decorated:
        t = _epoch_minutes(r[ts_idx])
        max_ts = t if max_ts is None else max(max_ts, t)
        worst = max(worst, max_ts - t)
    assert worst <= 120, "shuffle violates the 2-hour bound: %d min" % worst
    with open(shuffled, "w", newline="", encoding="utf-8") as fout:
        writer = csv.writer(fout)
        writer.writerow(header)
        for _arrival, _seq, r in decorated:
            writer.writerow(r)
    return len(decorated)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    src = os.path.join(ROOT, "data", "kpi_5min.csv")
    outdir = os.path.join(ROOT, "out")
    os.makedirs(outdir, exist_ok=True)
    shuffled = os.path.join(outdir, "shuffled_kpi.csv")
    out_pipeline = os.path.join(outdir, "shuffle_test_out")

    count = write_shuffled(src, shuffled)
    print("shuffled=%s rows=%d (max delay %d min, seed %d)"
          % (shuffled, count, MAX_DELAY_MINUTES, SEED))
    if "--no-pipeline" in argv:
        return 0

    run_py = os.path.join(ROOT, "run.py")
    cmd = [sys.executable, run_py, "--no-serve", "--input", shuffled,
           "--outdir", out_pipeline]
    print("running:", " ".join(cmd))
    proc = subprocess.run(cmd, text=True, timeout=1200)
    if proc.returncode != 0:
        print("WARNING pipeline exited %d; shuffled file remains at %s"
              % (proc.returncode, shuffled), file=sys.stderr)
        return proc.returncode

    # Compare shuffle output against golden on headline numbers.
    import json
    with open(os.path.join(ROOT, "tests", "golden.json"), encoding="utf-8") as f:
        golden = json.load(f)
    with open(os.path.join(out_pipeline, "summary.json"), encoding="utf-8") as f:
        summary = json.load(f)
    t = summary["totals"]
    checks = [
        ("total_gb", golden["total_gb"], t["total_gb"]),
        ("prb_average_pct", golden["prb_average_pct"], t["prb_average_pct"]),
        ("duplicates_dropped", golden["duplicates_dropped"], t["duplicates_dropped"]),
        ("missing_slots", golden["missing_slots"], t["missing_slots"]),
        ("restarts", golden["restarts"], t["restarts"]),
        ("down_intervals", golden["down_intervals"], t["down_intervals"]),
    ]
    ok = True
    for name, g, o in checks:
        same = abs(g - o) <= 1e-6 * max(1.0, abs(g)) if isinstance(g, float) else g == o
        ok = ok and same
        print("%s %s: golden=%s shuffled=%s" % ("OK " if same else "DIFF", name, g, o))
    cells = sorted(summary["sleeping_cells"]["cells"])
    same = cells == sorted(golden["sleeping_cells"])
    ok = ok and same
    print("%s sleeping_cells: %s" % ("OK " if same else "DIFF", cells))
    print("SHUFFLE TEST %s" % ("PASS: identical output within the 2-hour bound"
                               if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

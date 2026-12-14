#!/usr/bin/env python3
"""Tiny hand-made fixtures calling reference_check.compute() on temp CSVs.
Prints PASS/FAIL per case; exits nonzero on any failure.
"""
import csv
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from reference_check import compute as _compute  # noqa: E402


def compute(*a, **kw):
    # Fixtures pin the original R5 threshold (2) as unit cases; the shipped
    # pipeline/reference golden use the change-request threshold (3).
    kw.setdefault("min_down_intervals", 2)
    return _compute(*a, **kw)

KPI_HEADER = ["ingest_seq", "ts", "cell_id", "dl_bytes_total", "prb_util",
              "rrc_conn", "drop_calls", "call_attempts", "avail_sec"]
CELL_HEADER = ["cell_id", "site_id", "cluster", "vendor", "band_mhz", "status", "decommissioned_at"]
MAINT_HEADER = ["ticket", "site_id", "activity", "start_ist", "end_ist"]


def run_case(cells, kpi_rows, maint_rows=None):
    """cells: list of tuples (cell_id, site_id, vendor[, decommissioned_at])
       kpi_rows: list of dicts or tuples in KPI_HEADER order (partial ok)."""
    with tempfile.TemporaryDirectory() as td:
        cells_path = os.path.join(td, "cells.csv")
        kpi_path = os.path.join(td, "kpi.csv")
        maint_path = os.path.join(td, "maintenance.csv")
        with open(cells_path, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(CELL_HEADER)
            for c in cells:
                cid, site, vendor = c[0], c[1], c[2]
                decomm = c[3] if len(c) > 3 else ""
                status = "decommissioned" if decomm else "active"
                w.writerow([cid, site, "CL-01", vendor, "700", status, decomm])
        with open(kpi_path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=KPI_HEADER)
            w.writeheader()
            for r in kpi_rows:
                if isinstance(r, dict):
                    row = {h: r.get(h, "") for h in KPI_HEADER}
                else:
                    row = dict(zip(KPI_HEADER, r))
                # defaults
                if row.get("prb_util", "") == "":
                    row["prb_util"] = 10
                if row.get("avail_sec", "") == "":
                    row["avail_sec"] = 300
                for h in ("rrc_conn", "drop_calls", "call_attempts"):
                    if row.get(h, "") == "":
                        row[h] = 0
                w.writerow(row)
        with open(maint_path, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(MAINT_HEADER)
            for m in (maint_rows or []):
                w.writerow(m)
        return compute(kpi_path, cells_path, maint_path)


def row(seq, ts, cell, counter, avail=300, prb=10):
    return {"ingest_seq": seq, "ts": ts, "cell_id": cell,
            "dl_bytes_total": counter, "prb_util": prb, "avail_sec": avail}


D = "2026-12-07T"
D2 = "2026-12-08T"


def cases():
    results = []

    def check(name, cond, detail=""):
        results.append((name, bool(cond), detail))

    # 1. Duplicate: higher ingest_seq wins (also lower-seq row appearing later in file)
    r = run_case(
        [("C1-1", "S1", "ALPHA")],
        [row(20, D+"00:00:00Z", "C1-1", 1000),          # winner for 00:00
         row(10, D+"00:00:00Z", "C1-1", 999999),        # lower seq, must lose
         row(30, D+"00:05:00Z", "C1-1", 1100),
         row(5,  D+"00:05:00Z", "C1-1", 5000)],         # lower seq late in file, must lose
    )
    check("duplicate_higher_ingest_wins", r["duplicates_dropped"] == 2 and r["unique_readings"] == 2
          and r["total_bytes"] == 100, f"dup={r['duplicates_dropped']} uniq={r['unique_readings']} bytes={r['total_bytes']}")

    # 2. Late row between readings: volume by ts order, not file/ingest order
    r = run_case(
        [("C1-1", "S1", "ALPHA")],
        [row(1, D+"00:00:00Z", "C1-1", 100),
         row(3, D+"00:10:00Z", "C1-1", 300),   # arrives before the 00:05 row
         row(2, D+"00:05:00Z", "C1-1", 200)],  # late, sits between in ts
    )
    check("late_row_volume_by_ts", r["total_bytes"] == 200 and r["restarts"] == 0,
          f"bytes={r['total_bytes']} restarts={r['restarts']}")

    # 3. Counter restart: volume = current counter on decrease
    r = run_case(
        [("C1-1", "S1", "ALPHA")],
        [row(1, D+"00:00:00Z", "C1-1", 1000),
         row(2, D+"00:05:00Z", "C1-1", 500),   # restart -> volume 500
         row(3, D+"00:10:00Z", "C1-1", 700)],  # -> 200
    )
    check("counter_restart", r["total_bytes"] == 700 and r["restarts"] == 1,
          f"bytes={r['total_bytes']} restarts={r['restarts']}")

    # 4. First reading volume = 0
    r = run_case([("C1-1", "S1", "ALPHA")], [row(1, D+"00:00:00Z", "C1-1", 999999)])
    check("first_reading_zero", r["total_bytes"] == 0, f"bytes={r['total_bytes']}")

    # 5. Missing row inside down run breaks it (down, MISSING, down -> no incident)
    r = run_case(
        [("C1-1", "S1", "ALPHA")],
        [row(1, D+"00:00:00Z", "C1-1", 100, avail=0),
         # 00:05 missing entirely
         row(2, D+"00:10:00Z", "C1-1", 100, avail=0)],
    )
    check("missing_breaks_down_run", r["down_intervals"] == 2 and len(r["incidents"]) == 0
          and r["missing_slots"] == 1, f"down={r['down_intervals']} inc={len(r['incidents'])} miss={r['missing_slots']}")

    # 6. Single down interval is a blip, not an incident
    r = run_case(
        [("C1-1", "S1", "ALPHA")],
        [row(1, D+"00:00:00Z", "C1-1", 100),
         row(2, D+"00:05:00Z", "C1-1", 100, avail=0),
         row(3, D+"00:10:00Z", "C1-1", 200)],
    )
    check("single_down_blip", r["down_intervals"] == 1 and len(r["incidents"]) == 0,
          f"down={r['down_intervals']} inc={len(r['incidents'])}")

    # 7. Incident partly inside maintenance window = unplanned (IST conversion)
    # Incident UTC [2026-12-07 20:00, 20:10). Window IST 2026-12-08 01:00-01:35
    # = UTC 19:30-20:05 -> incident end 20:10 outside -> unplanned.
    r = run_case(
        [("C1-1", "S1", "ALPHA")],
        [row(1, D+"20:00:00Z", "C1-1", 100, avail=0),
         row(2, D+"20:05:00Z", "C1-1", 100, avail=0)],
        maint_rows=[["TIX-1", "S1", "Upgrade", "2026-12-08 01:00", "2026-12-08 01:35"]],
    )
    check("partly_in_maintenance_unplanned", len(r["incidents"]) == 1 and r["incidents"][0]["planned"] is False
          and r["incidents"][0]["maintenance_ticket"] is None, f"inc={r['incidents']}")
    # ... and fully-inside variant (IST 01:00-02:00 = UTC 19:30-20:30) is planned
    r = run_case(
        [("C1-1", "S1", "ALPHA")],
        [row(1, D+"20:00:00Z", "C1-1", 100, avail=0),
         row(2, D+"20:05:00Z", "C1-1", 100, avail=0)],
        maint_rows=[["TIX-1", "S1", "Upgrade", "2026-12-08 01:00", "2026-12-08 02:00"]],
    )
    check("fully_in_maintenance_planned", len(r["incidents"]) == 1 and r["incidents"][0]["planned"] is True
          and r["incidents"][0]["maintenance_ticket"] == "TIX-1", f"inc={r['incidents']}")

    # 8. Two overlapping incidents on one site merge
    r = run_case(
        [("S1-1", "S1", "ALPHA"), ("S1-2", "S1", "ALPHA")],
        [row(1, D+"00:00:00Z", "S1-1", 100, avail=0),
         row(2, D+"00:05:00Z", "S1-1", 100, avail=0),   # run [00:00,00:10)
         row(3, D+"00:05:00Z", "S1-2", 100, avail=0),
         row(4, D+"00:10:00Z", "S1-2", 100, avail=0)],  # run [00:05,00:15) overlaps
    )
    check("overlapping_site_incidents_merge", len(r["incidents"]) == 1
          and r["incidents"][0]["cells"] == ["S1-1", "S1-2"]
          and r["incidents"][0]["start_utc"] == D+"00:00:00Z"
          and r["incidents"][0]["end_utc"] == D+"00:15:00Z"
          and r["incidents"][0]["duration_minutes"] == 15, f"inc={r['incidents']}")

    # 9. Touching incidents (end == start) do NOT merge
    r = run_case(
        [("S1-1", "S1", "ALPHA"), ("S1-2", "S1", "ALPHA")],
        [row(1, D+"00:00:00Z", "S1-1", 100, avail=0),
         row(2, D+"00:05:00Z", "S1-1", 100, avail=0),   # run [00:00,00:10)
         row(3, D+"00:10:00Z", "S1-2", 100, avail=0),
         row(4, D+"00:15:00Z", "S1-2", 100, avail=0)],  # run [00:10,00:20) touches
    )
    check("touching_incidents_no_merge", len(r["incidents"]) == 2,
          f"n={len(r['incidents'])} inc={r['incidents']}")

    # 10. Decommissioned cell: no rows after decommission; excluded from
    # active_missing, but counted in full-grid missing_slots.
    rows = [row(1, D+"00:00:00Z", "A-1", 100), row(2, D+"00:05:00Z", "A-1", 200)]
    for i, mm in enumerate(["00:00", "00:05", "00:10", "00:15", "00:20", "00:25", "00:30"]):
        rows.append(row(10 + i, f"{D}{mm}:00Z", "B-1", 100 * (i + 1)))
    r = run_case(
        [("A-1", "SA", "ALPHA", D+"00:10:00Z"), ("B-1", "SB", "ALPHA")],
        rows,
    )
    check("decommissioned_no_incident_or_sleeping",
          len(r["incidents"]) == 0 and "A-1" not in r["sleeping_cells"], f"inc={r['incidents']} sleep={r['sleeping_cells']}")
    check("decommissioned_missing_definitions",
          r["expected_slots"] == 14 and r["missing_slots"] == 5 and r["active_missing_slots"] == 0,
          f"exp={r['expected_slots']} miss={r['missing_slots']} active_miss={r['active_missing_slots']}")

    # 11. CHARLIE prb fraction x100 correction (bonus coverage of R7)
    r = run_case(
        [("C9-1", "S9", "CHARLIE"), ("A9-1", "S9", "ALPHA")],
        [row(1, D+"00:00:00Z", "C9-1", 100, prb=0.5),
         row(2, D+"00:00:00Z", "A9-1", 100, prb=10)],
    )
    check("charlie_prb_correction", abs(r["prb_average_raw_pct"] - 5.25) < 1e-9
          and abs(r["prb_average_pct"] - 30.0) < 1e-9 and r["prb_nonblank"] == 2,
          f"raw={r['prb_average_raw_pct']} corr={r['prb_average_pct']}")

    return results


def main():
    results = cases()
    failures = 0
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))
        if not ok:
            failures += 1
    print(f"{len(results)-failures}/{len(results)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

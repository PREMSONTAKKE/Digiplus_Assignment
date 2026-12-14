"""Write the JSON files the console reads (all precomputed, small, offline)."""
import bisect
import json
import os

import config
from pipeline.reader import epoch_to_iso, epoch_to_ist_iso


def _dump(out_dir, name, obj):
    with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"))


def build_export(out_dir, cells, cell_meta, windows, merged, incidents, blips,
                 overnight, peaceful_windows, intervals, totals_extra,
                 dictionary_error, pipeline_info):
    os.makedirs(out_dir, exist_ok=True)
    totals = merged["totals"]
    interval_epochs = list(intervals)
    expected_slots = len(cells) * len(interval_epochs)
    total_gb = totals["total_bytes"] / config.GB
    prb_corrected = (totals["prb_sum"] / totals["prb_count"]
                     if totals["prb_count"] else None)

    summary = {
        "generated_by": "run.py (streaming pipeline -> detect -> export)",
        "timezone": {"kpi": "UTC", "maintenance": "IST (UTC+05:30)",
                     "display": "IST (UTC shown in evidence fields)"},
        "units": {"traffic": "GB (1 GB = 1,000,000,000 bytes)",
                  "prb": "percent 0-100 (CHARLIE scaled x100, see AUDIT.md)"},
        "totals": {
            "rows_read": totals_extra["rows_read"],
            "duplicates_dropped": totals["duplicates_dropped"],
            "unique_readings": totals["unique_readings"],
            "missing_slots": totals["missing_slots"],
            "active_missing_slots": totals["active_missing_slots"],
            "expected_slots": expected_slots,
            "restarts": totals["restarts"],
            "late_rows_after_close": totals["late_rows_after_close"],
            "total_bytes": totals["total_bytes"],
            "total_gb": total_gb,
            "prb_average_pct": prb_corrected,
            "prb_average_raw_pct": totals_extra.get("prb_average_raw_pct"),
            "prb_nonblank": totals["prb_count"],
            "prb_blank": totals["unique_readings"] - totals["prb_count"],
            "down_intervals": totals["down_intervals"],
            "late_rows_read": totals_extra.get("late_rows_read", 0),
            "late_inserted_gap_rows": totals_extra.get("late_inserted_gap_rows", 0),
            "late_replacement_rows": totals_extra.get("late_replacement_rows", 0),
        },
        "verification": {
            "equation": "rows_read - duplicates_dropped + missing_slots == expected_slots",
            "reconciled_slots": (totals_extra["rows_read"]
                                 - totals["duplicates_dropped"]
                                 + totals["missing_slots"]),
            "holds": (totals_extra["rows_read"] - totals["duplicates_dropped"]
                      + totals["missing_slots"] == expected_slots),
            "cells": len(cells),
            "sites": len({c["site_id"] for c in cells}),
            "intervals": len(interval_epochs),
        },
        "incidents": {
            "total": len(incidents),
            "planned": sum(1 for i in incidents if i["planned"]),
            "unplanned": sum(1 for i in incidents if not i["planned"]),
            "blips": len(blips),
        },
        "sleeping_cells": {
            "count": len(merged["suspects"]),
            "cells": [s["cell_id"] for s in merged["suspects"]],
        },
        "overnight": overnight,
        "peaceful_maintenance_windows": peaceful_windows,
        "dictionary_error": dictionary_error,
        "pipeline": pipeline_info,
    }
    _dump(out_dir, "summary.json", summary)

    incidents_out = []
    for inc in incidents:
        item = {k: v for k, v in inc.items() if k not in ("start_epoch", "end_epoch")}
        incidents_out.append(item)
    _dump(out_dir, "incidents.json", {"incidents": incidents_out, "blips": blips})

    suspects = []
    for s in merged["suspects"]:
        suspects.append({k: v for k, v in s.items()
                         if k not in ("start_epoch", "end_epoch")})
    _dump(out_dir, "sleeping.json", {
        "method": {
            "definition": "avail_sec > 0 and zero traffic volume for >= 180 minutes "
                          "on day 2, while the same cell carried >= 1 GB at the "
                          "same clock times on day 1 (see DECISIONS.md).",
            "min_duration_minutes": config.SLEEPING_MIN_DURATION_MINUTES,
            "min_silent_intervals": config.SLEEPING_MIN_SILENT_INTERVALS,
            "min_baseline_gb": config.SLEEPING_MIN_BASELINE_BYTES / config.GB,
        },
        "suspects": suspects,
        "rejected": merged["rejected"],
    })

    suspect_ids = {s["cell_id"] for s in merged["suspects"]}
    _dump(out_dir, "cells.json", {"cells": [
        {
            "cell_id": c["cell_id"], "site_id": c["site_id"],
            "vendor": c["vendor"], "cluster": c["cluster"],
            "band_mhz": c["band_mhz"], "status": c["status"],
            "decommissioned_at": c["decommissioned_at"],
            "total_gb": merged["per_cell"][c["cell_id"]]["total_gb"],
            "down_intervals": merged["per_cell"][c["cell_id"]]["down_intervals"],
            "sleeping_suspect": c["cell_id"] in suspect_ids,
        } for c in cells]})

    planned_windows = []
    for w in windows:
        planned_windows.append({
            "site_id": w["site_id"], "ticket": w["ticket"],
            "activity": w["activity"],
            "start_utc": epoch_to_iso(w["start_epoch"]),
            "end_utc": epoch_to_iso(w["end_epoch"]),
            "start_index": bisect.bisect_left(interval_epochs, w["start_epoch"]),
            "end_index": bisect.bisect_left(interval_epochs, w["end_epoch"]),
        })
    _dump(out_dir, "grid.json", {
        "intervals": [epoch_to_iso(t) for t in interval_epochs],
        "cell_ids": [c["cell_id"] for c in cells],
        "states": merged["grid_states"],
        "planned_windows": planned_windows,
    })

    buckets = []
    for hour_epoch in sorted(merged["hourly_bytes"]):
        b = merged["hourly_bytes"][hour_epoch]
        hour_minute = hour_epoch * 60
        buckets.append({
            "start_utc": epoch_to_iso(hour_minute),
            "start_ist": epoch_to_ist_iso(hour_minute),
            "bytes": b,
            "gb": b / config.GB,
        })
    _dump(out_dir, "traffic_hourly.json", {"buckets": buckets})
    return summary

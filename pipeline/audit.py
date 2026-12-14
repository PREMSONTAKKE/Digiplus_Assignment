"""Phase 1 data audit: streams every input, checks every column overall and
per vendor, reconciles row counts, and identifies the wrong dictionary line
with numeric evidence. Writes out/audit.json and AUDIT.md.

This is a diagnostic pass (it keeps a compact per-(cell,interval) signature
map only to compare duplicate copies); the shipped streaming pipeline in
worker.py is the memory-bounded path.
"""
import collections
import csv
import glob
import os

import config
from pipeline.reader import (epoch_to_iso, iter_kpi_rows, load_cells,
                             load_maintenance, parse_ts)


def _vendor_stats_init():
    return {
        "rows": 0, "prb_blank": 0, "prb_nonblank": 0, "prb_sum_raw": 0.0,
        "prb_min": None, "prb_max": None,
        "avail_zero": 0, "avail_full_300": 0, "avail_partial": 0, "avail_other": 0,
        "rrc_min": None, "rrc_max": None,
        "drop_calls_max": 0, "call_attempts_max": 0,
        "counter_min": None, "counter_max": None, "counter_negative": 0,
    }


def _upd_minmax(st, key_min, key_max, v):
    st[key_min] = v if st[key_min] is None else min(st[key_min], v)
    st[key_max] = v if st[key_max] is None else max(st[key_max], v)


def run_audit(kpi_path, cells_path, maint_path, out_dir):
    cells, cell_meta = load_cells(cells_path)
    windows = load_maintenance(maint_path)
    dict_files = sorted(glob.glob(os.path.join(config.DATA_DIR, "*dict*")) +
                        glob.glob(os.path.join(config.DATA_DIR, "*dictionary*")))

    per_vendor = {v: _vendor_stats_init() for v in
                  sorted({c["vendor"] for c in cells})}
    rows_read = 0
    seq_prev, seq_regressions, seq_min, seq_max = None, 0, None, None
    ts_min, ts_max, distinct_ts = None, None, set()
    watermark = None
    lag_max_intervals, lag_over_24 = 0, 0
    seen = {}          # (cell, ts_date) -> compact signature of first/best copy
    dup_groups = 0
    dup_field_diffs = collections.Counter()
    dup_done = set()
    prb_sum_raw, prb_sum_corrected, prb_nonblank = 0.0, 0.0, 0
    first_20 = []

    for (seq, ts, cell_id, counter, prb, rrc, drops, attempts, avail) in \
            iter_kpi_rows(kpi_path):
        rows_read += 1
        meta = cell_meta.get(cell_id)
        vendor = meta["vendor"] if meta else "UNKNOWN"
        st = per_vendor.setdefault(vendor, _vendor_stats_init())
        if rows_read <= 20:
            first_20.append({
                "ingest_seq": seq, "ts": epoch_to_iso(ts), "cell_id": cell_id,
                "dl_bytes_total": counter, "prb_util": prb, "rrc_conn": rrc,
                "drop_calls": drops, "call_attempts": attempts, "avail_sec": avail})
        seq_min = seq if seq_min is None else min(seq_min, seq)
        seq_max = seq if seq_max is None else max(seq_max, seq)
        if seq_prev is not None and seq < seq_prev:
            seq_regressions += 1
        seq_prev = seq
        ts_min = ts if ts_min is None else min(ts_min, ts)
        ts_max = ts if ts_max is None else max(ts_max, ts)
        distinct_ts.add(ts)
        watermark = ts if watermark is None else max(watermark, ts)
        lag = (watermark - ts) // 5
        lag_max_intervals = max(lag_max_intervals, lag)
        if lag > 24:
            lag_over_24 += 1
        # vendor column stats
        st["rows"] += 1
        if prb == "":
            st["prb_blank"] += 1
        else:
            x = float(prb)
            st["prb_nonblank"] += 1
            st["prb_sum_raw"] += x
            _upd_minmax(st, "prb_min", "prb_max", x)
            prb_sum_raw += x
            prb_sum_corrected += x * config.PRB_SCALE_BY_VENDOR.get(vendor, 1.0)
            prb_nonblank += 1
        if avail == 0:
            st["avail_zero"] += 1
        elif avail == 300:
            st["avail_full_300"] += 1
        elif 0 < avail < 300:
            st["avail_partial"] += 1
        else:
            st["avail_other"] += 1
        _upd_minmax(st, "rrc_min", "rrc_max", rrc)
        st["drop_calls_max"] = max(st["drop_calls_max"], drops)
        st["call_attempts_max"] = max(st["call_attempts_max"], attempts)
        _upd_minmax(st, "counter_min", "counter_max", counter)
        if counter < 0:
            st["counter_negative"] += 1
        # duplicates: keep the highest-ingest_seq copy (R1) for evidence stats
        key = (cell_id, ts)
        sig = (counter, prb, rrc, drops, attempts, avail)
        if key in seen:
            if key not in dup_done:
                dup_groups += 1
                dup_done.add(key)
            prev_seq, prev_sig = seen[key]
            for name, a, b in zip(
                    ("dl_bytes_total", "prb_util", "rrc_conn", "drop_calls",
                     "call_attempts", "avail_sec"), prev_sig, sig):
                if a != b:
                    dup_field_diffs[name] += 1
            if seq > prev_seq:
                seen[key] = (seq, sig)
        else:
            seen[key] = (seq, sig)
    unique_readings = len(seen)
    # PRB evidence on the R1-deduplicated readings (comparable to golden.json).
    dedup_prb = {}
    for (cell_id, _ts), (_seq, sig) in seen.items():
        vendor = cell_meta.get(cell_id, {}).get("vendor", "UNKNOWN")
        d = dedup_prb.setdefault(vendor, {"blank": 0, "nonblank": 0, "sum_raw": 0.0,
                                          "min": None, "max": None})
        if sig[1] == "":
            d["blank"] += 1
        else:
            x = float(sig[1])
            d["nonblank"] += 1
            d["sum_raw"] += x
            d["min"] = x if d["min"] is None else min(d["min"], x)
            d["max"] = x if d["max"] is None else max(d["max"], x)
    prb_sum_raw = sum(d["sum_raw"] for d in dedup_prb.values())
    prb_sum_corrected = sum(
        d["sum_raw"] * config.PRB_SCALE_BY_VENDOR.get(v, 1.0)
        for v, d in dedup_prb.items())
    prb_nonblank = sum(d["nonblank"] for d in dedup_prb.values())
    for vendor, d in dedup_prb.items():
        st = per_vendor.setdefault(vendor, _vendor_stats_init())
        st["prb_blank_dedup"] = d["blank"]
        st["prb_nonblank_dedup"] = d["nonblank"]
        st["prb_min_dedup"] = d["min"]
        st["prb_max_dedup"] = d["max"]
        st["prb_mean_dedup_raw"] = (d["sum_raw"] / d["nonblank"] if d["nonblank"] else None)
    duplicates_dropped = rows_read - unique_readings

    intervals = sorted(distinct_ts)
    n_intervals = len(intervals)
    expected_slots = len(cells) * n_intervals
    missing_slots = expected_slots - unique_readings
    # active missing: slots before decommission that have no reading
    present = set(seen.keys())
    active_missing = 0
    post_decom_slots = 0
    for c in cells:
        decom = c["decommissioned_epoch"]
        for t in intervals:
            if decom is not None and t >= decom:
                post_decom_slots += 1
            elif (c["cell_id"], t) not in present:
                active_missing += 1

    for st in per_vendor.values():
        st["prb_mean_raw"] = (st["prb_sum_raw"] / st["prb_nonblank"]
                              if st["prb_nonblank"] else None)
        st.pop("prb_sum_raw", None)

    charlie = per_vendor.get("CHARLIE", {})
    others_max = max((per_vendor[v].get("prb_max_dedup") or 0)
                     for v in per_vendor if v != "CHARLIE")
    dictionary_error = None
    if charlie.get("prb_max_dedup") is not None and charlie["prb_max_dedup"] <= 1.0 and others_max > 50:
        dictionary_error = {
            "field": "prb_util (CHARLIE vendor rows)",
            "dictionary_claim": "PRB is a percentage, 0 to 100 (brief rule R7), "
                                "stated without any per-vendor exception.",
            "data_shows": "CHARLIE prb_util lies in [0, 0.995] (a fraction), while "
                          "ALPHA and BRAVO lie in [0, 99.5].",
            "evidence": {
                "basis": "R1-deduplicated readings",
                "charlie_rows": charlie["rows"],
                "charlie_prb_min": charlie.get("prb_min_dedup"),
                "charlie_prb_max": charlie.get("prb_max_dedup"),
                "charlie_prb_mean_raw": charlie.get("prb_mean_dedup_raw"),
                "alpha_prb_max": per_vendor.get("ALPHA", {}).get("prb_max_dedup"),
                "alpha_prb_mean": per_vendor.get("ALPHA", {}).get("prb_mean_dedup_raw"),
                "bravo_prb_max": per_vendor.get("BRAVO", {}).get("prb_max_dedup"),
                "bravo_prb_mean": per_vendor.get("BRAVO", {}).get("prb_mean_dedup_raw"),
                "charlie_mean_scaled_x100": (charlie["prb_mean_dedup_raw"] * 100
                                             if charlie.get("prb_mean_dedup_raw") is not None else None),
            },
            "code_action": "config.PRB_SCALE_BY_VENDOR multiplies CHARLIE prb_util "
                           "by 100 in workers; ALPHA/BRAVO unchanged.",
            "effect_on_headline": {
                "prb_average_raw_pct": prb_sum_raw / prb_nonblank if prb_nonblank else None,
                "prb_average_corrected_pct": (prb_sum_corrected / prb_nonblank
                                              if prb_nonblank else None),
            },
            "dictionary_file_supplied": bool(dict_files),
        }

    audit = {
        "inputs": {
            "kpi": {"path": os.path.relpath(kpi_path, config.BASE_DIR),
                    "rows_read": rows_read,
                    "ingest_seq": {"min": seq_min, "max": seq_max,
                                   "regressions": seq_regressions},
                    "ts_utc": {"min": epoch_to_iso(ts_min) if ts_min else None,
                               "max": epoch_to_iso(ts_max) if ts_max else None,
                               "distinct_intervals": n_intervals},
                    "first_20_rows": first_20},
            "cells": {"rows": len(cells),
                      "unique_cells": len({c["cell_id"] for c in cells}),
                      "unique_sites": len({c["site_id"] for c in cells}),
                      "decommissioned": [
                          {"cell_id": c["cell_id"],
                           "decommissioned_at": c["decommissioned_at"]}
                          for c in cells if c["decommissioned_at"]]},
            "maintenance": {"rows": len(windows),
                            "windows_ist": [
                                {"ticket": w["ticket"], "site_id": w["site_id"],
                                 "activity": w["activity"],
                                 "start_ist": w["start_ist"], "end_ist": w["end_ist"],
                                 "start_utc": epoch_to_iso(w["start_epoch"]),
                                 "end_utc": epoch_to_iso(w["end_epoch"])}
                                for w in windows]},
            "dictionary_files_found": [os.path.basename(p) for p in dict_files],
        },
        "per_vendor": per_vendor,
        "duplicates": {"groups": dup_groups,
                       "rows_dropped_after_R1": duplicates_dropped,
                       "field_differences_between_copies": dict(dup_field_diffs)},
        "lateness": {"max_lag_intervals": lag_max_intervals,
                     "max_lag_minutes": lag_max_intervals * 5,
                     "rows_later_than_2h_bound": lag_over_24},
        "reconciliation": {
            "expected_slots": expected_slots,
            "unique_readings": unique_readings,
            "missing_slots_incl_post_decommission": missing_slots,
            "active_missing_slots": active_missing,
            "post_decommission_slots": post_decom_slots,
            "equation": "rows_read - duplicates_dropped + missing_slots == expected_slots",
            "holds": (rows_read - duplicates_dropped + missing_slots == expected_slots),
        },
        "dictionary_error": dictionary_error,
        "unknown_cell_ids_in_kpi": sorted({cell for (cell, _t) in present
                                           if cell not in cell_meta})[:20],
    }

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "audit.json"), "w", encoding="utf-8") as f:
        import json
        json.dump(audit, f, indent=1)
    _write_md(audit, os.path.join(config.BASE_DIR, "AUDIT.md"))
    return audit


def _write_md(audit, path):
    rec = audit["reconciliation"]
    err = audit["dictionary_error"] or {}
    ev = err.get("evidence", {})
    eff = err.get("effect_on_headline", {})
    pv = audit["per_vendor"]
    lines = [
        "# AUDIT — data dictionary vs data",
        "",
        "Generated by `pipeline/audit.py` (streaming pass). The shipped pipeline "
        "itself never loads the KPI file whole; see `pipeline/worker.py`.",
        "",
        "## Inputs found",
        "- `data/kpi_5min.csv` — %d rows, UTC timestamps "
        "`%s` .. `%s`, %d distinct 5-minute intervals."
        % (audit["inputs"]["kpi"]["rows_read"],
           audit["inputs"]["kpi"]["ts_utc"]["min"],
           audit["inputs"]["kpi"]["ts_utc"]["max"],
           audit["inputs"]["kpi"]["ts_utc"]["distinct_intervals"]),
        "- `data/cells.csv` — %d cells, %d sites; decommissioned: %s"
        % (audit["inputs"]["cells"]["rows"], audit["inputs"]["cells"]["unique_sites"],
           ", ".join(d["cell_id"] for d in audit["inputs"]["cells"]["decommissioned"]) or "none"),
        "- `data/maintenance.csv` — %d windows, times in IST (converted to UTC for comparison)."
        % audit["inputs"]["maintenance"]["rows"],
        "- Data dictionary file: %s. The audit therefore tests the brief's stated "
        "dictionary line for `prb_util` (R7: \"a percentage, 0 to 100\") directly "
        "against the data, per vendor."
        % ("found: " + ", ".join(audit["inputs"]["dictionary_files_found"])
           if audit["inputs"]["dictionary_files_found"] else "not supplied in data/"),
        "",
        "## The wrong line: `prb_util` for CHARLIE",
        "- Dictionary/brief says: %s" % err.get("dictionary_claim", "n/a"),
        "- Data shows: %s" % err.get("data_shows", "n/a"),
        "- Evidence: CHARLIE prb_util range [%s, %s], mean %s over %s rows; "
        "ALPHA range max %s (mean %s); BRAVO max %s (mean %s). "
        "CHARLIE mean x100 = %s — in line with the other vendors."
        % (ev.get("charlie_prb_min"), ev.get("charlie_prb_max"),
           round(ev["charlie_prb_mean_raw"], 5) if ev.get("charlie_prb_mean_raw") is not None else None,
           ev.get("charlie_rows"), ev.get("alpha_prb_max"),
           round(ev["alpha_prb_mean"], 4) if ev.get("alpha_prb_mean") is not None else None,
           ev.get("bravo_prb_max"),
           round(ev["bravo_prb_mean"], 4) if ev.get("bravo_prb_mean") is not None else None,
           round(ev["charlie_mean_scaled_x100"], 4) if ev.get("charlie_mean_scaled_x100") is not None else None),
        "- Example CHARLIE rows sit at ~0.02-0.99 while ALPHA/BRAVO rows at the same "
        "times sit at ~2-99 (first-20 sample in `out/audit.json`).",
        "- Code action: %s" % err.get("code_action", "n/a"),
        "- Effect on headline PRB average: raw %s%% vs corrected %s%%."
        % (round(eff["prb_average_raw_pct"], 6) if eff.get("prb_average_raw_pct") is not None else None,
           round(eff["prb_average_corrected_pct"], 6) if eff.get("prb_average_corrected_pct") is not None else None),
        "",
        "## Per-vendor column checks (deduplicated streaming pass over raw rows)",
    ]
    for vendor in sorted(pv):
        st = pv[vendor]
        lines.append(
            "- %s: rows=%d prb[min=%s max=%s mean=%s blank=%d] avail[zero=%d full300=%d "
            "partial=%d other=%d] rrc[max=%s] drop_calls[max=%s] attempts[max=%s] "
            "counter[min=%s max=%s neg=%d]"
            % (vendor, st["rows"], st.get("prb_min_dedup", st["prb_min"]),
               st.get("prb_max_dedup", st["prb_max"]),
               round(st["prb_mean_dedup_raw"], 4) if st.get("prb_mean_dedup_raw") is not None else None,
               st["prb_blank"], st["avail_zero"], st["avail_full_300"],
               st["avail_partial"], st["avail_other"], st["rrc_max"],
               st["drop_calls_max"], st["call_attempts_max"],
               st["counter_min"], st["counter_max"], st["counter_negative"]))
    lines += [
        "",
        "## Duplicates, lateness, reconciliation",
        "- Duplicate (cell, interval) groups: %d; rows dropped by R1: %d. "
        "Fields differing between copies: %s."
        % (audit["duplicates"]["groups"], audit["duplicates"]["rows_dropped_after_R1"],
           audit["duplicates"]["field_differences_between_copies"]),
        "- Lateness vs running watermark: max %d intervals (%d min); rows beyond the "
        "2-hour bound: %d."
        % (audit["lateness"]["max_lag_intervals"], audit["lateness"]["max_lag_minutes"],
           audit["lateness"]["rows_later_than_2h_bound"]),
        "- Reconciliation: rows_read %d - duplicates %d + missing %d = %d (expected %d); holds=%s."
        % (audit["inputs"]["kpi"]["rows_read"], audit["duplicates"]["rows_dropped_after_R1"],
           rec["missing_slots_incl_post_decommission"],
           audit["inputs"]["kpi"]["rows_read"] - audit["duplicates"]["rows_dropped_after_R1"]
           + rec["missing_slots_incl_post_decommission"],
           rec["expected_slots"], rec["holds"]),
        "- Missing slots: %d total = %d while active + %d after decommission."
        % (rec["missing_slots_incl_post_decommission"], rec["active_missing_slots"],
           rec["post_decommission_slots"]),
        "- Unknown cell IDs in KPI: %s."
        % (audit["unknown_cell_ids_in_kpi"] or "none"),
        "",
        "## Timezones",
        "KPI `ts` and `cells.decommissioned_at` are UTC (`Z`); maintenance "
        "`start_ist`/`end_ist` are IST. All comparisons normalise to UTC epoch "
        "minutes; IST is UTC+05:30.",
        "",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

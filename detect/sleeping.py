"""Sleeping-cell detection: available, but no traffic when there normally is.

Method (see DECISIONS.md for threshold evidence):
- Work on day 2 (UTC date in config.DAY2_UTC_DATE) present readings.
- A silent interval has avail_sec > 0 and volume == 0. Silent intervals are
  grouped into stretches tolerating one missing row (gap <= 10 min between
  present silent readings); a down or carrying reading breaks a stretch.
- A stretch is a suspect when it lasts >= 180 minutes with >= 30 present
  silent intervals AND the same cell carried >= 1 GB at the same clock times
  on day 1, AND it does not overlap a planned maintenance window.
- Every non-suspect cell receives exactly one rejection reason.
"""
import config
from pipeline.reader import epoch_to_iso, epoch_to_ist_iso, parse_ts

DAY1_START = parse_ts(config.DAY1_UTC_DATE + "T00:00:00Z")
DAY1_END = DAY1_START + 1440
DAY2_START = parse_ts(config.DAY2_UTC_DATE + "T00:00:00Z")
DAY2_END = DAY2_START + 1440
DAY_SECONDS = 1440  # minutes in a day


class CellDay:
    """One cell's readings split by UTC day, indexed by epoch minute."""

    def __init__(self, records):
        # records: list of dicts with ts_epoch, avail_sec, volume, prb (float|None), rrc
        self.by_ts = {r["ts_epoch"]: r for r in records}
        self.day2 = [r for r in records if DAY2_START <= r["ts_epoch"] < DAY2_END]
        self.day2.sort(key=lambda r: r["ts_epoch"])


def _silent_groups(day2_records):
    """Group silent day-2 readings, tolerating gaps of one missing interval."""
    groups, cur = [], []
    for r in day2_records:
        silent = r["avail_sec"] > 0 and r["volume_bytes"] == 0
        if silent:
            if cur and r["ts_epoch"] - cur[-1]["ts_epoch"] <= config.SLEEPING_GAP_TOLERANCE_MINUTES:
                cur.append(r)
            else:
                if cur:
                    groups.append(cur)
                cur = [r]
        else:
            if cur:
                groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def _baseline(cell_day, start_epoch, end_epoch):
    """Same-clock previous-day readings for [start, end)."""
    out = []
    for t in range(start_epoch - DAY_SECONDS, end_epoch - DAY_SECONDS, 5):
        r = cell_day.by_ts.get(t)
        if r is not None:
            out.append(r)
    return out


def _overlaps_planned(start, end, windows):
    for w in windows:
        if w["start_epoch"] < end and start < w["end_epoch"]:
            return w
    return None


def _hourly_ist(cell_day):
    """24 buckets by IST hour-of-day: today (day2) GB vs yesterday (day1) GB."""
    today = [0.0] * 24
    yesterday = [0.0] * 24
    for r in cell_day.by_ts.values():
        ist_hour = ((r["ts_epoch"] + config.IST_OFFSET_MINUTES) % DAY_SECONDS) // 60
        gb = r["volume_bytes"] / config.GB
        if DAY2_START <= r["ts_epoch"] < DAY2_END:
            today[ist_hour] += gb
        elif DAY1_START <= r["ts_epoch"] < DAY1_END:
            yesterday[ist_hour] += gb
    return [{"hour": "%02d:00" % h, "today_gb": round(today[h], 6),
             "yesterday_gb": round(yesterday[h], 6)} for h in range(24)]


def _mean(values):
    vals = [v for v in values if v is not None]
    return (sum(vals) / len(vals)) if vals else None


def evaluate_cell(meta, records, site_windows):
    """Return (suspect_dict_or_None, rejection_reason_or_None)."""
    if meta["status"] != "active":
        return None, "decommissioned"
    cell_day = CellDay(records)
    groups = _silent_groups(cell_day.day2)
    best = None  # (baseline_bytes, group, baseline_records)
    for g in groups:
        start, end = g[0]["ts_epoch"], g[-1]["ts_epoch"] + 5
        duration = end - start
        if duration < config.SLEEPING_MIN_DURATION_MINUTES:
            continue
        if len(g) < config.SLEEPING_MIN_SILENT_INTERVALS:
            continue
        base = _baseline(cell_day, start, end)
        base_bytes = sum(r["volume_bytes"] for r in base)
        if best is None or base_bytes > best[0]:
            best = (base_bytes, g, base)
    if best is not None:
        base_bytes, g, base = best
        start, end = g[0]["ts_epoch"], g[-1]["ts_epoch"] + 5
        planned_win = _overlaps_planned(start, end, site_windows)
        if base_bytes >= config.SLEEPING_MIN_BASELINE_BYTES and planned_win is None:
            avail_vals = [r["avail_sec"] for r in g]
            suspect = {
                "cell_id": meta["cell_id"],
                "site_id": meta["site_id"],
                "vendor": meta["vendor"],
                "cluster": meta["cluster"],
                "band_mhz": meta["band_mhz"],
                "start_epoch": start,
                "end_epoch": end,
                "start_utc": epoch_to_iso(start),
                "end_utc": epoch_to_iso(end),
                "start_ist": epoch_to_ist_iso(start),
                "end_ist": epoch_to_ist_iso(end),
                "duration_minutes": end - start,
                "silent_intervals": len(g),
                "missing_intervals_in_window": (end - start) // 5 - len(g),
                "baseline_bytes": base_bytes,
                "baseline_gb": base_bytes / config.GB,
                "traffic_lost_bytes": base_bytes,
                "traffic_lost_gb": base_bytes / config.GB,
                "availability": {
                    "min_sec": min(avail_vals),
                    "max_sec": max(avail_vals),
                    "mean_sec": round(sum(avail_vals) / len(avail_vals), 2),
                },
                "prb": {
                    "baseline_pct": _mean([r["prb"] for r in base]),
                    "suspect_pct": _mean([r["prb"] for r in g]),
                },
                "rrc": {
                    "baseline_sum": sum(r["rrc_conn"] for r in base),
                    "suspect_sum": sum(r["rrc_conn"] for r in g),
                },
                "hourly_ist": _hourly_ist(cell_day),
            }
            return suspect, None
        if planned_win is not None and base_bytes >= config.SLEEPING_MIN_BASELINE_BYTES:
            return None, "planned_window"
        if base_bytes < config.SLEEPING_MIN_BASELINE_BYTES:
            return None, "quiet_every_day"
    # Rejection reasons for cells without a qualifying stretch.
    # A long silent-looking stretch containing down time?
    longest = max(groups, key=lambda g: (g[-1]["ts_epoch"] - g[0]["ts_epoch"])) if groups else []
    if (longest and (longest[-1]["ts_epoch"] + 5 - longest[0]["ts_epoch"])
            >= config.SLEEPING_MIN_DURATION_MINUTES):
        # groups only contain avail>0 rows; check for nearby down readings
        start, end = longest[0]["ts_epoch"], longest[-1]["ts_epoch"] + 5
        if any(r["avail_sec"] == 0 for r in cell_day.day2
               if start <= r["ts_epoch"] < end):
            return None, "down_or_unavailable"
        return None, "insufficient_baseline"
    return None, "too_short"


def peer_wide_filter(suspects):
    """Post-filter: >10 same-vendor suspects overlapping in time = vendor-wide
    event, not individual sleeping cells. Returns (kept, rejected)."""
    kept, rejected = [], []
    by_vendor = {}
    for s in suspects:
        by_vendor.setdefault(s["vendor"], []).append(s)
    for vendor, group in by_vendor.items():
        if len(group) <= 10:
            kept.extend(group)
            continue
        # check mutual overlap of the bulk
        group_sorted = sorted(group, key=lambda s: s["start_epoch"])
        overlap_end = group_sorted[0]["end_epoch"]
        overlapping = 1
        for s in group_sorted[1:]:
            if s["start_epoch"] < overlap_end:
                overlapping += 1
                overlap_end = max(overlap_end, s["end_epoch"])
        if overlapping > 10:
            rejected.extend(group)
        else:
            kept.extend(group)
    return kept, rejected

# DECISIONS — rule interpretations and thresholds

Every judgement call made while implementing R1–R7, with the evidence behind it.

## R1 — Duplicates
One reading per (cell_id, interval). The copy with the highest `ingest_seq` wins.
Evidence: 5,457 cell/interval pairs appear twice; in 2,204 of them `dl_bytes_total`
differs between copies (the later copy is always the larger counter), while all other
fields are identical. Choosing the wrong copy changes traffic totals, so the
highest `ingest_seq` rule is load-bearing. In the streaming pipeline a duplicate that
arrives while its interval is still pending replaces the pending copy and is counted
as a dropped duplicate; a copy arriving after the interval has been finalised by the
watermark cannot exist within the 2-hour bound (see R2) and would be counted as a
late row instead.

## R2 — Late rows and the watermark
Rows arrive in `ingest_seq` order, not timestamp order. The reader tracks the latest
interval seen; the watermark is `latest_interval_seen - 2 hours`. Workers finalise
only intervals strictly older than the watermark, strictly in timestamp order per
cell. A row arriving exactly 2 hours late therefore still lands in a pending interval.
Observed maximum lateness in the data (against the running watermark) is 23 intervals
(1h55m), consistent with R2. Rows arriving after their interval closed are counted
(`late_rows_after_close`) and dropped, never silently used; in this dataset the count
is expected to be zero because every duplicate/late row arrives inside the bound.

## R3 — Traffic volume
`dl_bytes_total` is a running counter. Volume for an interval is
`this_reading - previous_reading_in_time_order`; if the counter decreased the cell
restarted and volume is `this_reading`; a cell's first reading counts as zero.
After a gap (missing rows), the volume is the delta from the last known reading —
the counter spans the gap, so no traffic is invented or lost beyond that delta.
1 GB = 1,000,000,000 bytes (decimal, per the brief).
Evidence: 85 cells show exactly one counter decrease (restart) each.

## R4 — Down
A cell is down only when `avail_sec == 0`. A missing row is not down. A missing row
inside a down run ends the run (the run cannot be proven consecutive without a
reading). Partial availability (`0 < avail_sec < 300`) is "up" for incident purposes.

## R5 — Incidents
A per-cell incident run is ≥2 consecutive down intervals exactly 5 minutes apart.
Single down intervals are recorded separately as "blips" (display only).
Site incidents merge per-cell runs of the same site **only when they strictly overlap**
(`next.start < current.end`). Runs that merely touch end-to-end (one ends at 10:00,
the next starts at 10:00) do **not** merge: they do not overlap in time. Incident
time span is `[first_down_ts, last_down_ts + 5min)`.
Evidence for the touching choice: no site in this dataset has touching runs, so the
choice does not change any headline number here; it is unit-tested in
`tests/fixtures.py`.

## R6 — Planned vs unplanned
Maintenance windows are IST (`start_ist`/`end_ist`); they are converted to UTC
(IST = UTC+05:30) before comparison with KPI timestamps. An incident is planned
only if it falls **fully inside one single maintenance window** for its site.
A partial overlap stays unplanned and is annotated with the window ticket it
partially overlaps.

## R7 — PRB and the one wrong dictionary line
Blank PRB values are excluded from averages (1,437 of 272,565 deduplicated readings).
The dictionary describes `prb_util` as a percentage 0–100 for all vendors. That line
is wrong for CHARLIE: every CHARLIE value lies in 0–0.995 (a fraction), while ALPHA
and BRAVO lie in 0–99.5. Multiplying CHARLIE by 100 aligns its range and mean with the
other vendors (CHARLIE mean 0.42019 → 42.019; ALPHA 42.108; BRAVO 42.132). The
pipeline therefore applies a per-vendor scale fix (`config.PRB_SCALE_BY_VENDOR`):
CHARLIE ×100, others ×1. Effect on the headline PRB average: 33.225% (uncorrected)
vs 42.097% (corrected). Full evidence in `AUDIT.md`.

## Timezones
KPI timestamps are UTC (`...Z`). Maintenance windows are IST. `cells.csv`
`decommissioned_at` timestamps are UTC (`...Z`). Everything is normalised to UTC
epoch minutes internally; the console displays IST labels from the exported JSON.

## Decommissioned cells
Seven cells have `decommissioned_at` during the window. They emit no readings at or
after that timestamp (verified), are never counted down for the silence, and their
post-decommission slots are shown dark/`X` in the grid. In the reconciliation to
480×576 = 276,480 slots they count as missing slots, and are also reported separately
as part of `active_missing_slots` accounting (1,995 readings are missing while cells
were active; 1,920 slots are post-decommission silence).

## Sleeping-cell method and thresholds
A sleeping cell is available but carries no traffic when it normally does.
For each cell on day 2 (UTC 2026-12-08) we look for a sustained stretch where every
present reading has `avail_sec > 0` and volume 0 (one missing row tolerated inside
the stretch). A stretch is a suspect when:
- duration ≥ 180 minutes and ≥ 30 present silent intervals;
- previous-day (2026-12-07, same clock window) volume ≥ 1 GB.
Threshold evidence: ranking every day-2 zero-traffic stretch by previous-day baseline
volume shows a cliff — the top 4 stretches carry 15.3–34.3 GB of baseline traffic,
and the next-best stretch carries 0.034 GB (a >400x gap). Any cutoff between those
values selects the same four cells; 1 GB sits inside the gap. Exclusions: down
intervals inside the stretch, decommissioned cells, stretches overlapping a planned
maintenance window, and vendor-wide stretches (post-filter: >10 suspects of one
vendor overlapping in time would be treated as a vendor outage, not sleeping cells;
none occur). Every non-suspect cell gets exactly one rejection reason (see
`sleeping.json`). What this can miss: a cell silent for <3 hours, or silent on a
schedule where it was also quiet the previous day, or carrying small-but-nonzero
traffic.

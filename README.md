# Network KPI Console — 48-hour review (480 cells)

Finds what broke last night, how much traffic the network carried, and which
cells look healthy but carry nothing. Python 3 standard library only for the
shipped pipeline; the console is static HTML/JS with no login and no network
dependencies beyond localhost.

## Headline results

- **Total traffic: 64,713.184 GB after the change request** (64,713,184,486,333 bytes;
  1 GB = 1,000,000,000 bytes). Before the late file it was 64,709.845 GB.
- **Incidents after the change: 26** (≥3 consecutive down intervals, merged per site) —
  **7 planned, 19 unplanned**, plus 13 blips that are not incidents.
  (Before the change request: 30 incidents, 7 planned / 23 unplanned, at the
  original ≥2 threshold. See "Change request" below.)
- **Last night** (2026-12-08 18:00 → 2026-12-09 06:00 IST; data covers through 05:25 IST):
  7 unplanned incidents at 7 sites (MH1331, MH2389, MH3313, MH3477, MH6291, MH6802,
  MH9236). The largest was **MH6291** — all three cells down 00:20–01:55 IST on
  Dec 9. No single vendor dominates overnight (ALPHA 3, CHARLIE 3, BRAVO 1 of 7).
  Three maintenance windows had nothing go down: MH5549 (CHG-37647), MH9572
  (CHG-57073), MH7989 (CHG-52286).
- **Sleeping cells: 4** — `MH1983-3`, `MH3375-2`, `MH7679-1`, `MH5366-1`.
  Each was available (`avail_sec` = 300 throughout) while carrying zero traffic
  for 3.4–4.9 hours on day 2, after carrying 15.3–34.3 GB at the same clock
  times on day 1 (PRB collapsed ~55–67% → ~2%, RRC sum → 0).
- **PRB average: 42.097% corrected** (33.225% uncorrected — see the dictionary
  error below).

## How to run

```bash
bash run.sh            # audit -> pipeline -> detect -> export -> serve console
bash run.sh --help     # options
bash run.sh --no-serve # run everything except the server (CI/tests)
```

Then open <http://127.0.0.1:8000/console/>. On Windows use Git Bash
(`bash run.sh ...`); plain `python run.py --no-serve` also works.
`requirements.txt` is only needed for the test reference checker
(`pip install pandas`); the shipped pipeline installs nothing.

Inputs live in `data/`: `kpi_5min.csv` (278,022 rows, UTC timestamps, arrival
order), `cells.csv` (480 cells / 160 sites; vendor, cluster, band,
decommissioning), `maintenance.csv` (10 windows, IST). No data-dictionary file
and no cell coordinates were supplied; the map is a labelled schematic layout
(grouped by cluster), and the dictionary claim for `prb_util` was tested
directly against the data (see AUDIT.md).

## Architecture

```
kpi_5min.csv ──reader (row-by-row, batches of 5,000)──► bounded queues
   └─► worker i  (owns cells with crc32(cell_id) % 4 == i; nothing shared)
         per cell: pending intervals keyed by ts (best ingest_seq wins),
         last counter, down-run state; watermark = latest interval seen − 2h;
         finalises intervals older than the watermark in time order
         writes one small CSV per owned cell under out/shards/
   └─► merge (streams one cell file at a time): totals, grid states,
       hourly traffic, per-cell down runs, sleeping verdicts
   └─► detect: site incidents (R5/R6), overnight summary, sleeping cells
   └─► export: out/summary.json, incidents.json, sleeping.json,
       cells.json, grid.json, traffic_hourly.json
   └─► console/index.html served statically (no CDN, works offline)
```

The reader never loads the file whole (`csv` iteration over the file object);
each worker's state is bounded by the 2-hour pending window (~24 intervals per
cell) plus one output file per owned cell. Peak memory measured with
`tracemalloc`: main process ≈ 24 MB, workers ≈ 17–22 MB each, independent of
input size (verified identical on the shuffled file). Layout: `config.py`,
`pipeline/` (reader, worker, merge, audit), `detect/` (incidents, sleeping),
`export/`, `console/`, `tests/` (pandas reference checker, fixtures, compare,
shuffle test), `out/` (generated, gitignored).

## Rules R1–R7 as implemented

Full rationale and evidence in `DECISIONS.md`; data-vs-dictionary evidence in
`AUDIT.md`. In short:

- **R1** One reading per (cell, interval); highest `ingest_seq` wins. 5,457
  duplicate pairs; only `dl_bytes_total` differs between copies (2,204 pairs),
  always higher in the later copy.
- **R2** Watermark = latest interval seen − 2h. Intervals finalise only when
  older than the watermark, in timestamp order. Observed max lateness 1h55m;
  rows arriving after close are counted and dropped (0 in this dataset).
- **R3** Volume = counter delta in time order; counter decrease ⇒ volume =
  current reading (85 restarts); first reading = 0; after a gap, delta from
  the last known reading.
- **R4** Down ⇔ `avail_sec == 0` (520 down intervals). Missing rows are grey,
  never down, and break down runs.
- **R5** Incident = ≥2 consecutive down intervals per cell; same-site runs merge
  only on strict overlap (touching runs do not merge — unit-tested, no effect
  on this dataset). Single down intervals are blips (8).
- **R6** Planned ⇔ the merged incident lies fully inside one maintenance
  window for its site (IST windows converted to UTC). Partial overlaps stay
  unplanned with a note (none occur here). 7 planned matches 7 windows that
  produced incidents; 3 windows stayed peaceful.
- **R7** PRB blanks excluded from averages (1,437 blank of 272,565 readings).

### The one wrong dictionary line

The brief/dictionary states PRB is a percentage 0–100 without exception. The
data disagrees for **CHARLIE**: all its values lie in 0–0.995 (a fraction),
while ALPHA and BRAVO lie in 0–99.5. CHARLIE's mean is 0.42019; ×100 it is
42.019, in line with ALPHA (42.108) and BRAVO (42.132). The pipeline applies
`config.PRB_SCALE_BY_VENDOR = {CHARLIE: 100}` and leaves the raw average
visible alongside: **33.225% uncorrected vs 42.097% corrected**. Evidence,
example rows and per-vendor checks for every column are in `AUDIT.md` /
`out/audit.json`.

## Receipt

Issued receipt (`DGP1` token; payload decoded below):

```
DGP1.eyJ2IjoxLCJyIjoiMjMyMTY1IiwibiI6IlByZW0gU2FuZGlwIFNvbnRha2tlIiwicyI6MTc5NzIyNzM1MjY1NywiYSI6eyJhMSI6IjI3Miw1NjUiLCJhMiI6IjY0LDcwOS44NSBHQiIsImEzIjoiMjMiLCJhNCI6IjQyLjEwJSIsImE1IjoiTUgxOTgzLTMsIE1IMzM3NS0yLCBNSDc2NzktMSwgTUg1MzY2LTEiLCJhNiI6IjY0LDcxMy4xODQgR0IgKDY0LDcxMywxODQsNDg2LDMzMyBieXRlczsgd2FzIDY0LDcwOS44NDUgR0IpIiwiYTciOiIxOSAoMjYgdG90YWw6IDcgcGxhbm5lZCwgMTkgdW5wbGFubmVkLCAxMyBibGlwczsgd2FzIDIzIHVucGxhbm5lZCkifSwidCI6eyJhMSI6WzEwMTMzNDA5LDEwMTMzNDA5XSwiYTIiOlsxMDE0MjUzNCwxMDE0MjUzNF0sImEzIjpbMTAxNDkyNDksMTAxNDkyNDldLCJhNCI6WzEwMTU2NzExLDEwMTU2NzExXSwiYTUiOlsxMDE2Mzk5MywxMDE2Mzk5M10sImE2IjpbMTA2MTMyNzQsMTA2MTMyNzRdLCJhNyI6WzEwNjI0NzA1LDEwNjI0NzA1XX0sImNyIjo4MzQ4NDAwLCJnIjoxMDYyODI4NH0.2qndek
```

Decoded payload:

| Field | Value |
|---|---|
| Version | 1 |
| Reference (`r`) | 232165 |
| Name (`n`) | Prem Sandip Sontakke |
| Issued (`s`) | 1797227352657 (2026-12-14T05:49:12.657Z) |
| A1 (unique readings) | 272,565 |
| A2 (total traffic, original) | 64,709.85 GB |
| A3 (unplanned incidents, original) | 23 |
| A4 (PRB average, corrected) | 42.10% |
| A5 (sleeping cells) | MH1983-3, MH3375-2, MH7679-1, MH5366-1 |
| A6 (total traffic after change, GBt) | 64,713.184 GB (64,713,184,486,333 bytes; was 64,709.845 GB) |
| A7 (unplanned incidents after change) | 19 (26 total: 7 planned, 19 unplanned, 13 blips; was 23 unplanned) |
| Per-answer stamps (`t`) | A1 [10133409], A2 [10142534], A3 [10149249], A4 [10156711], A5 [10163993], A6 [10613274], A7 [10624705] |
| `cr` / `g` | 8348400 / 10628284 |

A machine-readable receipt is also generated at `RECEIPT.json` (and
`out/receipt.json`) with the same post-change A6/A7 values.

## Change request (late file + 3-interval rule)

A collector was offline and sent what it held (`data/kpi_late.csv`, 98 rows,
29 cells — all with `ingest_seq` newer than the original feed, so R1 lets them
win on collision). Applied without re-reading the main feed:
`python -m pipeline.apply_late` streams only the late file, merges it into
the existing per-cell shards (75 rows filled missing slots, 23 replaced
readings), recomputes affected cells' volumes, then
`python run.py --no-serve --reuse-shards` re-runs merge/detect/export.
The incident threshold is now **3 consecutive down intervals**
(`config.INCIDENT_MIN_DOWN_INTERVALS`); five former 2-interval site
incidents became blips, and the late `avail_sec=0` rows created one new
incident (MH7076). Post-change reconciliation:
278,120 − 5,480 + 3,840 = 276,480 ✓. Receipt with A6/A7: `RECEIPT.json`.

- **A6 — Total traffic after the change, GBt: 64,713.184 GB**
- **A7 — Unplanned incidents after the change: 19**

## Sleeping-cell method

Available = `avail_sec > 0`; silent = zero volume. On day 2 (UTC 2026-12-08) a
cell is a suspect when a stretch of ≥180 minutes with ≥30 present silent
intervals (one missing row tolerated) follows a day where the same cell
carried ≥1 GB at the same clock times, excluding down/decommissioned/planned
spans. The 1 GB cutoff sits in a >400× evidence gap: the four planted cells
have baselines of 15.3–34.3 GB, the next-best zero-traffic stretch in the
network has 0.034 GB. Ranked by baseline traffic lost:

| Cell | Site | Vendor | Silence (IST, Dec 8) | Baseline lost | PRB then→now | RRC then→now |
|---|---|---|---|---|---|---|
| MH1983-3 | MH1983 | BRAVO | 16:35–20:45 | 34.296 GB | 67.04% → 2.15% | 3992 → 0 |
| MH3375-2 | MH3375 | BRAVO | 13:20–18:15 | 24.802 GB | 56.80% → 2.06% | 2766 → 0 |
| MH7679-1 | MH7679 | ALPHA | 13:45–17:10 | 22.201 GB | 56.18% → 1.88% | 2433 → 0 |
| MH5366-1 | MH5366 | BRAVO | 12:15–16:55 | 15.268 GB | 54.75% → 2.02% | 2176 → 0 |

Rejected cells (one reason each, 476 total): 405 too-short silence, 64 quiet
both days, 7 decommissioned; 0 planned-window, down, or peer-wide exclusions
were needed. The method could miss a cell silent <3h, silent on both days, or
carrying small nonzero traffic.

## Verification

```
rows read            : 278120   (278,022 original + 98 late)
duplicates dropped   : 5480
missing slots        : 3840 (active 1920)   # +1920 post-decommission slots
restarts             : 85
late rows after close: 0 in the original feed; 98 late-file rows incorporated
                       (75 inserted into gaps, 23 replacements)
reconciliation       : 278120 - 5480 + 3840 = 276480 = 480 x 576  ✓
total traffic        : 64713.184 GB
incidents            : 26 (7 planned, 19 unplanned), 13 blips
sleeping cells       : 4
```

- `python tests/fixtures.py` — 13/13 hand-case fixtures pass (duplicates,
  late rows, restart, first reading, missing-in-run, blips, maintenance
  containment/partial overlap, site merging, touching runs, decommissioning,
  CHARLIE scaling).
- `python tests/compare.py` — streaming pipeline vs independent pandas
  reference (`tests/reference_check.py` → `tests/golden.json`): **zero
  differences** on total GB, PRB averages, duplicates, missing, restarts, down
  intervals, all 30 incidents and the sleeping set.
- `python tests/shuffle_test.py` — file shuffled within the 2-hour bound
  (arrival jitter 0–115 min, seed 42) reproduces the golden numbers exactly.
- Console verified in a browser against the real exports (handover strip,
  incident table, 480×576 grid, schematic map with time slider/play, hourly
  traffic, sleeping evidence) with no console errors and no external requests.

## Limitations

- No coordinates in metadata: the "map" is a schematic cluster/site layout,
  labelled as such on the page.
- No dictionary file was supplied; the wrong `prb_util` line was identified
  from the brief's R7 wording plus per-vendor data evidence (AUDIT.md).
- "Last night" is taken as 18:00 IST Dec 8 → 06:00 IST Dec 9; the feed ends
  05:25 IST, so the final 35 minutes are uncovered.
- Sleeping-cell thresholds are tuned to this dataset's visible gap; a cell
  silent <3h or quiet on both days would be missed by design.
- Incident "traffic lost" is estimated against the same interval on the
  previous day; it is an estimate, not a measured counterfactual.

## AI tool note

The pipeline, detection, export, console and tests were written with an AI
coding assistant (OpenCode / Muse Ember) working phase-by-phase against
gates: audit → pandas reference + fixtures → streaming pipeline → detection →
export → console → independent compare + shuffle test. Every headline number
in this README is produced by the shipped code and cross-checked by an
independent implementation in `tests/`; the dictionary error and sleeping
thresholds were derived from the data and recorded in `AUDIT.md` /
`DECISIONS.md` rather than assumed.

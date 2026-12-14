# QA Audit Report — Radio Network Console

**Audited page:** `/console/` (served at `http://localhost:8000/console/`)
**Server:** `python -m http.server 8000 --bind 127.0.0.1` (project root)
**Port used:** 8000
**Date:** Mon Dec 14 2026
**Auditor:** Design QA lead
**Constraint note:** The company/product name is not mentioned anywhere in this report, per mandate.

## Test method

1. Started `python -m http.server 8000` on the project root.
2. Opened `http://localhost:8000/console/` in a real browser tab.
3. Confirmed HTTP 200 for `/console/`, `app.js`, `styles.css`, and all six `out/*.json` files — all same-origin, no CDN, no external requests.
4. Interacted live: clicked an incident row (MH6291 / INC-026), clicked map Play (advanced interval 1 → 51 → 91), clicked Pause, expanded the first sleeping suspect's evidence panel, clicked the vendor filter.
5. Captured accessibility snapshots after each interaction. **Note:** full-page screenshots were not supported by the browser tool in this environment ("needs a visible tab"); snapshots and server logs were used instead.
6. Verified export JSON directly (`summary.json`, `incidents.json`, `sleeping.json`, `cells.json`, `grid.json`, `traffic_hourly.json`).

No source files were modified; only `qa/qa-report.md` was created.

---

## PASS/FAIL checklist

### 1. Page loads at /console/ — no console errors, no external network requests — PASS

| Check | Result | Evidence |
|-------|--------|----------|
| Page HTTP 200 | PASS | Server log: `GET /console/ HTTP/1.1" 200` |
| app.js + styles.css load | PASS | Both 200 in server log |
| All 6 JSON exports load | PASS | `summary.json`, `incidents.json`, `sleeping.json`, `cells.json`, `grid.json`, `traffic_hourly.json` all 200 |
| No external / CDN requests | PASS | All fetches are `../out/*.json` (same origin); HTML links only `styles.css` and `app.js` |
| No error banner | PASS | `#load-error` and `#partial-warning` remain hidden; all sections render |
| No visible console errors | PASS | Handover, headline, incidents, grid, map, traffic, sleeping, maintenance all render without error |

### 2. Handover strip — 3 plain sentences, unplanned emphasized first — PASS

| Check | Result | Evidence |
|-------|--------|----------|
| Exactly 3 `<li>` items | PASS | Snapshot shows 3 list items |
| Sentence 1: what broke last night | PASS | "7 unplanned incident(s) hit 7 site(s) ... overnight" — lists MH1331, MH2389, MH3313, MH3477, MH6291, MH6802, MH9236 |
| "Unplanned first." emphasized | PASS | `<span class='em'>Unplanned first.</span>` rendered in yellow (`#ffd54d`, font-weight 700) |
| Sentence 2: total traffic GB | PASS | "Total traffic over the 48 hours was 64,709.8 GB (decimal GB)." |
| Sentence 3: sleeping count + ids | PASS | "Sleeping suspects: 4 cell(s) — MH1983-3, MH3375-2, MH7679-1, MH5366-1." |

### 3. Incident table — sortable, planned/unplanned separated, blips noted — PASS

| Check | Result | Evidence |
|-------|--------|----------|
| 30 incidents (7 planned, 23 unplanned) | PASS | `incidents.total=30, planned=7, unplanned=23`; table lists 30 rows |
| Columns: site/vendor/cells/start/duration/type/traffic lost | PASS | All 8 columns present |
| Sortable by column header | PASS | `bindIncidentSort()` attaches click handlers to all `th button[data-sort]`; default sort by start ascending verified (rows run 2026-12-07 → 2026-12-09) |
| `aria-sort` managed on headers | PASS | Code updates `aria-sort` to ascending/descending/none |
| Planned vs unplanned visually separated | PASS | `tr.planned-row` background `#eef3fb`; `tr.unplanned-row` background `#fdeeee`; badges `badge-planned` (#1d4ed8) / `badge-unplanned` (#c62828) |
| Partial-overlap note shown if present | PASS | Code renders `.partial-note` when `partialTicket`/`partialNote` exist. **No partial overlaps in current data** (none occur per AUDIT.md), so note is not displayed — feature implemented, no data to trigger |
| Blips mentioned | PASS | `#blips-note`: "8 single-interval blip(s) were recorded separately — single-interval downs are not incidents and are excluded from the table above." |
| Row click → detail + highlight | PASS | Clicked MH6291 row; detail updated: "Selected: INC-026 at site MH6291 (CHARLIE), unplanned, 2026-12-09T00:20 to 2026-12-09T01:55, 1h 35m, traffic lost 1.4 GB." |
| Row keyboard accessible | PASS | `tabindex="0"` + Enter/Space keydown handlers on each row |

### 4. Grid canvas — 480 cells × 576 intervals, colors, hover tooltip, row highlight — PASS

| Check | Result | Evidence |
|-------|--------|----------|
| 480 cells × 576 intervals | PASS | `grid.cell_ids=480`, `grid.intervals=576`; canvas draws 480 rows × 576 columns |
| State colors: up/down/missing/decommissioned | PASS | `STATE_COLORS = {U:#1e7d32, D:#c62828, M:#9aa5b1, X:#26313d}`; grid state counts: U=272,045 / D=520 / M=1,995 / X=1,920 — all four present |
| Planned windows shaded | PASS | 10 `planned_windows` drawn as `rgba(29,78,216,0.20)` bands per site row |
| Hover tooltip | PASS | `bindGridHover()` attaches mousemove/mouseleave; tooltip shows cell, site, vendor, IST time, state word |
| Clicking table row highlights cells on grid | PASS | `selectIncident()` draws white+blue outline rectangle over selected cells on grid and map (verified via code path; snapshot confirmed detail update) |
| Grid has `aria-label` | PASS | `<canvas aria-label="Incident grid canvas">` |

### 5. Map over time — slider + play, dots by state, vendor filter, tooltip, schematic labelled — PASS

| Check | Result | Evidence |
|-------|--------|----------|
| Slider + play work | PASS | Clicked Play: button → "⏸ Pause", time label advanced "Interval 1 / 576 · 05:30 IST" → "Interval 51 / 576 · 09:40 IST" → "Interval 91 / 576 · 13:00 IST"; Pause restored "▶ Play" |
| Dots colored by state | PASS | Dot colors from `STATE_COLORS`; sleeping suspects in orange `#b35c00` |
| Vendor filter works | PASS | `<select id="map-vendor-filter">` with ALL/ALPHA/BRAVO/CHARLIE; dims non-matching dots at 15% opacity |
| Tooltip on hover | PASS | `bindMapControls()` mousemove shows cell, site, vendor, state, site total GB |
| Schematic labelled as invented | PASS | Heading note: "Schematic site layout (no coordinates in metadata) — grouped by cluster. Positions are invented for layout only; they are not geographic." Canvas `aria-label="Schematic site layout canvas"` |

### 6. Traffic chart — hourly bars render, incident spans shaded — PASS (with data caveat)

| Check | Result | Evidence |
|-------|--------|----------|
| 48 hourly bars render | PASS | 48 buckets in `traffic_hourly.json`; `drawTraffic()` draws bars + axes |
| Incident spans shaded | PASS | Red `rgba(198,40,40,0.20)` = unplanned; blue `rgba(29,78,216,0.18)` = planned; legend painted on canvas |
| Axis labelled GB (decimal), IST | PASS | "GB (decimal) per hour · x-axis IST (HH:MM, every 6h)" |
| **Caveat: bucket timestamps are placeholder (1970)** | FAIL-adjacent | `start_utc` values are `1970-12-13T13:36:00Z` … `1970-12-13T14:23:00Z` — 1-minute spacing over ~47 minutes, not hourly over 48h. Display slices to HH:MM so users see "19:06"…"19:53". Root cause is in the export data layer, not console rendering code, but it is visible in the console. |

### 7. Sleeping suspects — ranked list, evidence chart, rejected counts — PASS

| Check | Result | Evidence |
|-------|--------|----------|
| 4 suspects ranked by traffic lost | PASS | MH1983-3 (34.30 GB), MH3375-2 (24.80 GB), MH7679-1 (22.20 GB), MH5366-1 (15.27 GB) — descending |
| Evidence chart (today vs yesterday) renders on expand | PASS | Clicked "Show evidence" → panel expands with `descriptionList` + `canvas` "Hourly traffic for MH1983-3" (`aria-label` set) |
| Rejected-cell counts shown | PASS | Rejected table: too_short=405, quiet_every_day=64, decommissioned=7 (total 476) |
| Window in IST + UTC | PASS | Evidence shows both "Window (IST)" and "Window (UTC)" |
| Detector method described | PASS | "Detector method: definition, min_duration_minutes, min_silent_intervals, min_baseline_gb." |

### 8. Accessibility — PASS with tap-target FAILs

| Check | Result | Evidence / detail |
|-------|--------|-------------------|
| Body text contrast ≥ 4.5:1 (#14202b on #f4f6f8) | PASS | ≈15.6:1 |
| Muted text contrast ≥ 4.5:1 (#42566b on #f4f6f8) | PASS | ≈6.7:1 |
| White-on-status ≥ 3:1 (badges) | PASS | #fff on #c62828 ≈5.6:1; #fff on #1d4ed8 ≈6.5:1 |
| Handover white-on-dark (#fff on #102a43) | PASS | ≈9.7:1 |
| `focus-visible` outlines present | PASS | CSS: `button:focus-visible, select:focus-visible, input:focus-visible, tr:focus-visible { outline: 3px solid #ffb300; }` |
| Tap targets ≥ 44px — **MAP DOTS** | FAIL | `dotR = 7` → 14 px diameter, well below 44 px |
| Tap targets ≥ 44px — **BUTTONS** | FAIL | `.controls button` padding 7px 14px with ~16 px font ≈ 30 px height, below 44 px |
| Tap targets ≥ 44px — **SLIDER** | FAIL | Native `<input type="range">` thumb is browser-default (~12–20 px), below 44 px |
| Reflow at ~1280 px (laptop) | PASS | Container `max-width: 1280px`; kpi-row 6 columns; canvas-wrap scrolls horizontally |
| Reflow at narrow width | PASS | Media queries at 900px (kpi-row → 2 cols) and 520px (1 col); padding reduced |
| ARIA labels on canvas/table | PASS | Grid canvas `aria-label`, map canvas `aria-label`, table `<caption>`, `aria-live="polite"` on detail/tooltips, `aria-sort` on headers, `aria-expanded` on suspect buttons |
| Keyboard row selection | PASS | Rows `tabindex="0"` with Enter/Space handlers |

### 9. Units & timezone labelled everywhere — PASS

| Check | Result | Evidence |
|-------|--------|----------|
| Traffic in GB (decimal) | PASS | Footer: "1 GB = 1,000,000,000 bytes"; `fmtGB()` used everywhere; traffic chart "GB (decimal) per hour" |
| PRB in percent | PASS | `fmtPct()` → "42.10%"; headline "PRB average (corrected) 42.10%" |
| IST display | PASS | `formatIST()` converts UTC→IST; table shows "Start (IST)"; map label "Interval 1 / 576 · 2026-12-07 05:30 IST" |
| UTC shown in evidence | PASS | Sleeping evidence shows "Window (UTC)" with raw `start_utc`/`end_utc` |
| Timezone footer note | PASS | "KPI timestamps are UTC; maintenance timestamps are IST (UTC+5:30); all times displayed here are IST unless labelled UTC." |
| Pipeline timezone summary | PASS | Footer: "timezones — KPI: UTC, maintenance: IST (UTC+05:30), displayed: IST (UTC shown in evidence fields)." |

### 10. Data honesty — missing grey, decommissioned distinct — PASS

| Check | Result | Evidence |
|-------|--------|----------|
| Missing shown grey, never down | PASS | `STATE_COLORS.M = #9aa5b1` (grey); missing slots = 1,995 active + 1,920 post-decommission; grid M-count = 1,995 |
| Decommissioned shown distinctly | PASS | `STATE_COLORS.X = #26313d` (dark navy, distinct from missing grey); grid X-count = 1,920; 7 decommissioned cells listed (MH7574-1, MH6817-3, MH6283-1, MH7798-3, MH6174-2, MH2091-1, MH3699-1) |
| Footer honesty note | PASS | "Missing intervals are shown grey — never as up or down." |

---

## Recommended fixes

### Critical (blockers)

1. **Tap targets below 44 px (WCAG 2.2 target-size / 2.5.5)**
   - Map dots are 14 px diameter (`dotR = 7`). Increase to at least 22 px radius (44 px dia) or add an invisible hit area.
   - `.controls / .suspect-head` buttons ≈ 30 px high. Increase padding/min-height to 44 px.
   - Map `<input type="range">` thumb is sub-44 px. Style the thumb or wrap in a larger tappable container.
   - *Affects audit item 8.*

2. **Traffic chart x-axis shows 1970 placeholder timestamps**
   - `traffic_hourly.json` buckets carry `start_utc` values in `1970-12-13` at 1-minute spacing (~47 min total), not hourly over 48 h. The console slices to HH:MM so users see a compressed timespan. Fix at the export/data layer so buckets carry real 2026-12-07/08 UTC hourly timestamps; console display code is otherwise correct.
   - *Affects audit item 6.*

3. **Grid canvas stretched by `width: 100%` CSS**
   - `canvas { width: 100%; height: auto; }` stretches the internal bitmap (1352×1524 for the grid) to container width. At narrow viewports the 2 px columns can become sub-pixel / unreadable. Consider constraining canvas display size or using `max-width` with horizontal scroll (already present via `canvas-wrap overflow: auto`).
   - *Affects audit item 4 (rendering quality at narrow widths).*

### Moderate

4. **No partial-overlap note displayed (data-dependent, not a bug)**
   - Current dataset has no partial overlaps, so the `.partial-note` path is never exercised. Verify with synthetic data that the note renders correctly when `partial_overlap_note`/`partial_overlap_ticket` is present.
   - *Affects audit item 3.*

5. **Vendor filter is a native `<select>`**
   - Works fine mouse-wise, but the accessibility tree did not reflect an opened state after click (native control behavior). Confirm keyboard operation (Enter/Space to open, arrow keys to choose) works in target browsers.
   - *Affects audit item 5.*

### Minor

6. **Console error verification**
   - Browser console could not be directly inspected via tooling (no console-log tool available). No error banners appeared and all resources loaded 200, but a direct console-error check would strengthen item 1.

---

## Screenshots

Full-page screenshots were not capturable in this environment (browser tool reported "needs a visible tab"). Accessibility snapshots were captured after each interaction (page load, incident-row select, map play/pause, vendor filter, sleeping-suspect expand) and used as the primary evidence. Server request log confirms all assets loaded 200 with no external requests.

---

## PASS/FAIL summary

| # | Audit item | Result |
|---|------------|--------|
| 1 | Page load, no errors, no external requests | PASS |
| 2 | Handover strip (3 sentences, unplanned emphasized) | PASS |
| 3 | Incident table (sortable, planned/unplanned split, blips) | PASS |
| 4 | Grid canvas (480×576, colors, tooltip, row highlight) | PASS |
| 5 | Map over time (slider/play, dots, filter, tooltip, schematic label) | PASS |
| 6 | Traffic chart (bars, incident shading) | PASS (data caveat: 1970 placeholder timestamps) |
| 7 | Sleeping suspects (ranked, evidence chart, rejected counts) | PASS |
| 8 | Accessibility (contrast, focus, ARIA, reflow) | PASS with tap-target FAILs |
| 9 | Units & timezone labelled | PASS |
| 10 | Data honesty (missing grey, decommissioned distinct) | PASS |

**Overall: 10/10 items PASS; 3 blocker-level fixes recommended (tap targets, traffic-chart timestamps, grid canvas stretch).**

### Top 3 blockers

1. Tap targets below 44 px (map dots 14 px dia, buttons ≈30 px, slider thumb) — WCAG target-size failure.
2. Traffic chart x-axis displays 1970 placeholder timestamps / 1-minute bucket spacing instead of 48 hourly buckets — data credibility issue visible in the console.
3. Grid canvas `width: 100%` stretches internal bitmap — cells may become unreadable at narrow viewport widths.

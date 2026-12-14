"use strict";
/* Radio network console — offline, no libraries. Data: ../out/*.json (served from project root). */

var $ = function (id) { return document.getElementById(id); };

function esc(v) {
  if (v === null || v === undefined) return "—";
  return String(v).replace(/[&<>"']/g, function (c) {
    return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
  });
}
function isNum(v) { return typeof v === "number" && isFinite(v); }
function num(v, d) { return isNum(v) ? v : (d === undefined ? null : d); }
function fmtInt(v) {
  if (!isNum(v)) return "—";
  return Math.round(v).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}
function fmtGB(v) {
  if (!isNum(v)) return "—";
  if (Math.abs(v) >= 1000) return v.toLocaleString(undefined, { maximumFractionDigits: 1 });
  return v.toLocaleString(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 2 });
}
function fmtPct(v) { return isNum(v) ? v.toFixed(2) + "%" : "—"; }
function fmtBytesGB(v) { return isNum(v) ? fmtGB(v / 1e9) : null; }
function trafficGBOf(o) {
  if (!o) return null;
  if (isNum(o.traffic_lost_gb)) return o.traffic_lost_gb;
  if (isNum(o.traffic_lost_bytes)) return o.traffic_lost_bytes / 1e9;
  if (isNum(o.total_gb)) return o.total_gb;
  return null;
}
function fmtDuration(mins, startIso, endIso) {
  var m = num(mins);
  if (m === null && startIso && endIso) {
    var d = (Date.parse(endIso) - Date.parse(startIso)) / 60000;
    if (isFinite(d)) m = d;
  }
  if (m === null || !isFinite(m)) return "—";
  m = Math.round(m);
  var h = Math.floor(m / 60), r = m % 60;
  return h > 0 ? (h + "h " + r + "m") : (r + "m");
}
function pad2(n) { return (n < 10 ? "0" : "") + n; }
/* Convert a UTC ISO string to IST (UTC+5:30) by hand — no libraries. */
function istParts(iso) {
  var t = Date.parse(iso || "");
  if (!isFinite(t)) return null;
  var d = new Date(t + 5.5 * 3600 * 1000);
  return {
    year: d.getUTCFullYear(), month: pad2(d.getUTCMonth() + 1), day: pad2(d.getUTCDate()),
    hour: pad2(d.getUTCHours()), minute: pad2(d.getUTCMinutes()), hourNum: d.getUTCHours(), minNum: d.getUTCMinutes()
  };
}
function formatIST(iso, fallback) {
  var p = istParts(iso);
  if (!p) return fallback || "—";
  return p.year + "-" + p.month + "-" + p.day + " " + p.hour + ":" + p.minute;
}
function displayIST(obj, istKey, utcKey) {
  if (obj && typeof obj[istKey] === "string" && obj[istKey]) return obj[istKey];
  if (obj && obj[utcKey]) return formatIST(obj[utcKey]);
  return "—";
}
function cellIdOf(c) {
  if (c === null || c === undefined) return "";
  if (typeof c === "string") return c;
  return String(c.cell_id || c.id || c.cellId || "");
}
function joinList(a) { return (a && a.length) ? a.join(", ") : "—"; }

/* ---------------- state ---------------- */
var S = {
  summary: null, incidentsData: null, sleepingData: null, cellsData: null, grid: null, trafficData: null,
  cellsById: {}, incidents: [], blips: [], suspects: [],
  sortKey: "start", sortDir: 1, selectedId: null,
  mapIndex: 0, mapTimer: null, mapDots: [], gridGeom: null, mapGeom: null,
  siteTotalsGB: {}, filterState: "all"
};
function cellsArray() {
  if (S.cellsData && Array.isArray(S.cellsData.cells)) return S.cellsData.cells;
  return [];
}
function suspectsArray() {
  if (S.sleepingData && Array.isArray(S.sleepingData.suspects)) return S.sleepingData.suspects;
  return [];
}
function intervalsArray() {
  if (S.grid && Array.isArray(S.grid.intervals) && S.grid.intervals.length) return S.grid.intervals;
  return [];
}
function intervalIndexAt(ms) {
  var iv = intervalsArray();
  for (var i = 0; i < iv.length; i++) {
    var t = Date.parse(iv[i]);
    if (isFinite(t) && ms >= t && (i === iv.length - 1 || ms < Date.parse(iv[i + 1]))) return i;
  }
  return -1;
}
function indexOfTime(iso) {
  var iv = intervalsArray(), t = Date.parse(iso || "");
  if (!isFinite(t)) return -1;
  for (var i = 0; i < iv.length; i++) if (Date.parse(iv[i]) === t) return i;
  return intervalIndexAt(t);
}
function suspectAt(cellId, tIndex) {
  var s = S.suspectsByCell && S.suspectsByCell[cellId];
  if (!s || tIndex < 0) return false;
  var iv = intervalsArray();
  var tMs = iv[tIndex] ? Date.parse(iv[tIndex]) : NaN;
  var a = Date.parse(s.start_utc || ""), b = Date.parse(s.end_utc || "");
  if (isFinite(tMs) && isFinite(a) && isFinite(b)) return tMs >= a && tMs <= b;
  var si = indexOfTime(s.start_utc), ei = indexOfTime(s.end_utc);
  return si >= 0 && ei >= si && tIndex >= si && tIndex <= ei;
}

/* ---------------- loading ---------------- */
function fetchJSON(url) {
  return fetch(url).then(function (r) {
    if (!r.ok) throw new Error(url + " HTTP " + r.status);
    return r.json();
  }).catch(function (e) { return { __error: String(e), __url: url }; });
}
function isErr(x) { return !x || x.__error; }

function loadAll() {
  var files = {
    summary: "../out/summary.json", incidentsData: "../out/incidents.json",
    sleepingData: "../out/sleeping.json", cellsData: "../out/cells.json",
    grid: "../out/grid.json", trafficData: "../out/traffic_hourly.json"
  };
  return Promise.all(Object.keys(files).map(function (k) {
    return fetchJSON(files[k]).then(function (v) { return { key: k, value: v }; });
  })).then(function (results) {
    var failed = [];
    results.forEach(function (r) {
      if (isErr(r.value)) { failed.push(r.value.__url); S[r.key] = null; }
      else S[r.key] = r.value;
    });
    buildIndexes();
    if (failed.length) {
      var banner = $("load-error");
      banner.hidden = false;
      banner.textContent = "Could not load: " + failed.join(", ") +
        ". Run bash run.sh first (from the project root), then serve the project root with a static server and open /console/.";
      if (S.summary) {
        var w = $("partial-warning"); w.hidden = false;
        w.textContent = "Showing partial data — some export files were missing.";
      }
    }
    renderAll();
  }).catch(function (e) {
    var b = $("load-error"); b.hidden = false;
    b.textContent = "Failed to load console data. Run bash run.sh first. (" + e + ")";
  });
}

function buildIndexes() {
  S.cellsById = {}; S.siteTotalsGB = {};
  cellsArray().forEach(function (c) {
    if (!c || !c.cell_id) return;
    S.cellsById[c.cell_id] = c;
    if (isNum(c.total_gb)) S.siteTotalsGB[c.site_id || "—"] = (S.siteTotalsGB[c.site_id || "—"] || 0) + c.total_gb;
  });
  S.incidents = (S.incidentsData && Array.isArray(S.incidentsData.incidents)) ? S.incidentsData.incidents : [];
  S.blips = (S.incidentsData && Array.isArray(S.incidentsData.blips)) ? S.incidentsData.blips : [];
  S.suspects = suspectsArray().slice().sort(function (a, b) {
    return (trafficGBOf(b) || 0) - (trafficGBOf(a) || 0);
  });
  S.suspectsByCell = {};
  S.suspects.forEach(function (s) { if (s && s.cell_id) S.suspectsByCell[s.cell_id] = s; });
}

/* ---------------- 1. executive summary / handover ---------------- */
function renderHandover() {
  /* handover section removed from markup */
  return;
}

/* ---------------- 2. headline numbers ---------------- */
function kpiCard(label, value, sub) {
  return "<div class='kpi'><span class='kpi-label'>" + esc(label) + "</span>" +
    "<span class='kpi-value'>" + esc(value) + "</span>" +
    (sub ? "<span class='kpi-sub'>" + esc(sub) + "</span>" : "") + "</div>";
}
function renderHeadline() {
  var sum = S.summary || {}, tot = sum.totals || {}, inc = sum.incidents || {};
  var totalGB = isNum(tot.total_gb) ? tot.total_gb : fmtBytesGB(tot.total_bytes);
  var unplanned = isNum(inc.unplanned) ? inc.unplanned : S.incidents.filter(function (i) { return !i.planned; }).length;
  var planned = isNum(inc.planned) ? inc.planned : S.incidents.filter(function (i) { return !!i.planned; }).length;
  var prb = isNum(tot.prb_average_pct) ? tot.prb_average_pct : null;
  var prbSub = null;
  if (isNum(tot.prb_average_raw_pct) && isNum(prb) && Math.abs(tot.prb_average_raw_pct - prb) > 0.001) {
    prbSub = "raw (uncorrected) " + tot.prb_average_raw_pct.toFixed(2) + "%";
  } else if (isNum(tot.prb_nonblank) || isNum(tot.prb_blank)) {
    prbSub = "non-blank " + fmtInt(tot.prb_nonblank) + " · blank " + fmtInt(tot.prb_blank);
  }
  $("headline-row").innerHTML =
    kpiCard("Total traffic", fmtGB(totalGB) + (totalGB === null ? "" : " GB"), isNum(tot.total_bytes) ? fmtInt(tot.total_bytes) + " bytes" : null) +
    kpiCard("Incidents — unplanned", fmtInt(unplanned), isNum(inc.total) ? fmtInt(inc.total) + " total" : null) +
    kpiCard("Incidents — planned", fmtInt(planned), isNum(inc.blips) ? fmtInt(inc.blips) + " blips (not incidents)" : null) +
    kpiCard("PRB average (corrected)", prb === null ? "—" : prb.toFixed(2) + "%", prbSub) +
    kpiCard("Duplicates dropped", fmtInt(tot.duplicates_dropped), isNum(tot.rows_read) ? fmtInt(tot.rows_read) + " rows read · " + fmtInt(tot.unique_readings) + " unique" : null) +
    kpiCard("Missing slots", fmtInt(tot.missing_slots), isNum(tot.active_missing_slots) ? fmtInt(tot.active_missing_slots) + " active (excl. decommissioned) of " + fmtInt(tot.expected_slots) + " expected · " + fmtInt(tot.restarts) + " restarts" : null);
  var notes = [];
  var ver = sum.verification || {};
  if (ver.equation) notes.push("Verification: " + ver.equation);
  if (isNum(tot.late_rows_after_close)) notes.push(fmtInt(tot.late_rows_after_close) + " late row(s) arrived after close.");
  if (isNum(tot.prb_average_raw_pct) && isNum(prb)) notes.push("PRB shown is the corrected average; the raw average was " + tot.prb_average_raw_pct.toFixed(2) + "%.");
  $("headline-note").textContent = notes.join(" ");
}

/* ---------------- 3. incident table (split: unplanned first, planned second) ---------------- */
function normIncident(raw, idx) {
  var cellObjs = Array.isArray(raw.cells) ? raw.cells : [];
  var ids = cellObjs.map(cellIdOf).filter(Boolean);
  var vendors = [];
  if (Array.isArray(raw.vendors) && raw.vendors.length) vendors = raw.vendors.slice();
  ids.forEach(function (id) {
    var c = S.cellsById[id];
    if (c && c.vendor && vendors.indexOf(c.vendor) < 0) vendors.push(c.vendor);
  });
  if (raw.vendor && vendors.indexOf(raw.vendor) < 0) vendors.unshift(raw.vendor);
  var site = raw.site_id || "";
  if (!site && ids.length && S.cellsById[ids[0]]) site = S.cellsById[ids[0]].site_id || "";
  return {
    raw: raw, idx: idx,
    id: raw.incident_id || ("incident-" + idx),
    site_id: site || "—",
    vendors: vendors, vendorText: vendors.length ? vendors.join(", ") : "—",
    cellIds: ids, cellObjs: cellObjs,
    start_utc: raw.start_utc || "", end_utc: raw.end_utc || "",
    startDisp: displayIST(raw, "start_ist", "start_utc"),
    endDisp: displayIST(raw, "end_ist", "end_utc"),
    duration_minutes: raw.duration_minutes,
    planned: !!raw.planned,
    trafficGB: trafficGBOf(raw),
    ticket: raw.maintenance_ticket || "",
    partialTicket: raw.partial_overlap_ticket || "",
    partialNote: raw.partial_overlap_note || ""
  };
}
function sortValue(n, key) {
  switch (key) {
    case "site_id": return n.site_id;
    case "vendor": return n.vendorText;
    case "cells": return n.cellIds.length;
    case "start": return Date.parse(n.start_utc) || 0;
    case "end": return Date.parse(n.end_utc) || 0;
    case "duration": return isNum(n.duration_minutes) ? n.duration_minutes : (Date.parse(n.end_utc) - Date.parse(n.start_utc)) / 60000 || 0;
    case "planned": return n.planned ? 1 : 0;
    case "traffic": return n.trafficGB || 0;
    default: return "";
  }
}
function sortedIncidents() {
  var list = S.incidents.map(normIncident);
  var k = S.sortKey, d = S.sortDir;
  list.sort(function (a, b) {
    var va = sortValue(a, k), vb = sortValue(b, k);
    var c = (typeof va === "number" && typeof vb === "number") ? va - vb : String(va).localeCompare(String(vb));
    return c * d;
  });
  return list;
}
function filteredIncidents() {
  var list = sortedIncidents();
  var f = S.filterState;
  if (f === "all") return list;
  if (f === "unplanned") return list.filter(function (i) { return !i.planned; });
  if (f === "planned") return list.filter(function (i) { return i.planned; });
  if (f === "blips") return []; /* blips are shown in the blip note, not the table */
  return list;
}
function renderIncidentTable(tbodyId, list, containerId, labelElId) {
  var tbody = $(tbodyId);
  var labelEl = $(labelElId);
  var container = $(containerId);
  /* sort header state for the unplanned table only (first table gets sort controls) */
  var isFirst = (tbodyId === "incident-tbody-unplanned");
  if (isFirst) {
    document.querySelectorAll("#incident-table-unplanned th[data-sort-key]").forEach(function (th) {
      var active = th.getAttribute("data-sort-key") === S.sortKey;
      th.setAttribute("aria-sort", active ? (S.sortDir > 0 ? "ascending" : "descending") : "none");
    });
  }
  if (!list.length) {
    tbody.innerHTML = "<tr><td colspan='8'>No incidents.</td></tr>";
    if (container) container.style.display = "none";
    if (labelEl) labelEl.textContent = "";
    return;
  }
  if (container) container.style.display = "";
  if (labelEl) {
    var plannedCount = list.filter(function (i) { return i.planned; }).length;
    var unplannedCount = list.length - plannedCount;
    labelEl.textContent = (unplannedCount ? unplannedCount + " unplanned" : "") +
      (plannedCount ? (unplannedCount ? " · " : "") + plannedCount + " planned" : "") +
      " incident" + (list.length !== 1 ? "s" : "");
  }
  tbody.innerHTML = list.map(function (n) {
    var sel = String(n.id) === String(S.selectedId) ? " selected" : "";
    var partial = (n.partialTicket || n.partialNote)
      ? "<span class='partial-note'>Partial overlap" + (n.partialTicket ? " (" + esc(n.partialTicket) + ")" : "") +
        (n.partialNote ? ": " + esc(n.partialNote) : "") + "</span>" : "";
    var ticket = n.ticket ? "<span class='partial-note'>Ticket " + esc(n.ticket) + "</span>" : "";
    return "<tr data-incident='" + esc(n.id) + "' tabindex='0' class='" +
      (n.planned ? "planned-row" : "unplanned-row") + sel + "' aria-label='Incident at site " + esc(n.site_id) + ", " +
      (n.planned ? "planned" : "unplanned") + ", starting " + esc(n.startDisp) + "'>" +
      "<td>" + esc(n.site_id) + "</td><td>" + esc(n.vendorText) + "</td>" +
      "<td><span class='cell-ids'>" + esc(n.cellIds.join(", ") || "—") + "</span>" + partial + ticket + "</td>" +
      "<td>" + esc(n.startDisp) + "</td><td>" + esc(n.endDisp) + "</td>" +
      "<td>" + esc(fmtDuration(n.duration_minutes, n.start_utc, n.end_utc)) + "</td>" +
      "<td><span class='badge " + (n.planned ? "badge-planned" : "badge-unplanned") + "'>" +
      (n.planned ? "Planned" : "Unplanned") + "</span></td>" +
      "<td>" + esc(n.trafficGB === null ? "—" : fmtGB(n.trafficGB)) + "</td></tr>";
  }).join("");
  Array.prototype.forEach.call(tbody.querySelectorAll("tr[data-incident]"), function (tr) {
    tr.addEventListener("click", function () { selectIncident(tr.getAttribute("data-incident"), true); });
    tr.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selectIncident(tr.getAttribute("data-incident"), true); }
    });
  });
}
function renderIncidents() {
  var list = filteredIncidents();
  var unplanned = list.filter(function (i) { return !i.planned; });
  var planned = list.filter(function (i) { return i.planned; });
  renderIncidentTable("incident-tbody-unplanned", unplanned, "group-unplanned", "unplanned-count");
  renderIncidentTable("incident-tbody-planned", planned, "group-planned", "planned-count");
  var blipNote = S.blips.length + " single-interval blip(s) were recorded separately — " +
    "single-interval downs are not incidents and are excluded from the table above.";
  if (S.incidentsData && Array.isArray(S.incidentsData.blips)) blipNote += " Blips come from incidents.json.";
  $("blips-note").textContent = blipNote;
  updateIncidentDetail();
}
function bindIncidentSort() {
  document.querySelectorAll("#incident-table-unplanned th button[data-sort]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var k = btn.getAttribute("data-sort");
      if (S.sortKey === k) S.sortDir = S.sortDir * -1; else { S.sortKey = k; S.sortDir = 1; }
      renderIncidents();
    });
  });
}
function bindFilterControls() {
  var bar = $("filter-bar");
  if (!bar) return;
  bar.querySelectorAll(".filter-chip").forEach(function (chip) {
    chip.addEventListener("click", function () {
      var f = chip.getAttribute("data-filter");
      if (S.filterState === f) return;
      S.filterState = f;
      bar.querySelectorAll(".filter-chip").forEach(function (c) {
        c.classList.toggle("active", c.getAttribute("data-filter") === f);
      });
      renderIncidents();
      drawGrid(); drawMap();
    });
  });
}
function findNormIncident(id) {
  var list = S.incidents.map(normIncident);
  for (var i = 0; i < list.length; i++) if (String(list[i].id) === String(id)) return list[i];
  return null;
}
function updateIncidentDetail() {
  var el = $("incident-detail");
  if (!S.selectedId) { el.textContent = "No incident selected. Click a row to highlight its cells on the grid and map below."; return; }
  var n = findNormIncident(S.selectedId);
  if (!n) { el.textContent = "Selected incident not found."; return; }
  el.textContent = "Selected: " + n.id + " at site " + n.site_id + " (" + n.vendorText + "), " +
    (n.planned ? "planned" : "unplanned") + ", " + n.startDisp + " to " + n.endDisp +
    ", " + fmtDuration(n.duration_minutes, n.start_utc, n.end_utc) +
    ", traffic lost " + (n.trafficGB === null ? "—" : fmtGB(n.trafficGB) + " GB") +
    ". Cells highlighted on the grid and schematic map.";
}
function selectIncident(id, scroll) {
  S.selectedId = id;
  ["incident-tbody-unplanned", "incident-tbody-planned"].forEach(function (tbId) {
    var tb = $(tbId);
    if (!tb) return;
    Array.prototype.forEach.call(tb.querySelectorAll("tr[data-incident]"), function (tr) {
      tr.classList.toggle("selected", tr.getAttribute("data-incident") === String(id));
    });
  });
  updateIncidentDetail();
  drawGrid(); drawMap();
  if (scroll) {
    var g = $("grid-wrap"); if (g) g.scrollIntoView({ behavior: "smooth", block: "start" });
    var m = $("map-wrap");
    if (m) setTimeout(function () { m.scrollIntoView({ behavior: "smooth", block: "start" }); }, 350);
  }
}
function selectedCellIds() {
  if (!S.selectedId) return {};
  var n = findNormIncident(S.selectedId), out = {};
  if (n) n.cellIds.forEach(function (id) { out[id] = true; });
  return out;
}

/* design tokens read from styles.css */
function rgba(hex, a) {
  var m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex || "");
  if (!m) return String(hex);
  return "rgba(" + parseInt(m[1], 16) + "," + parseInt(m[2], 16) + "," + parseInt(m[3], 16) + "," + a + ")";
}
function designToken(key, fallback) {
  var cs = getComputedStyle(document.documentElement);
  var v = cs.getPropertyValue("--" + key);
  return (v && v.trim()) ? v.trim() : fallback;
}
var TOKENS = null;
function tokens() {
  if (!TOKENS) {
    TOKENS = {
      up: designToken("up", "#1e7d32"),
      down: designToken("down", "#c62828"),
      missing: designToken("missing", "#5b6b7c"),
      decom: designToken("decom", "#26313d"),
      sleeping: designToken("sleeping", "#a45200"),
      accent: designToken("accent", "#0b4f8a"),
      focus: designToken("focus", "#ffb300"),
      ink: designToken("ink", "#14202b"),
      muted: designToken("muted", "#42566b"),
      line: designToken("line", "#c3cedb"),
      plannedBg: designToken("planned-bg", "#dbeafe"),
      plannedLine: designToken("planned-line", "#1d4ed8")
    };
  }
  return TOKENS;
}
var STATE_COLORS = { U: tokens().up, D: tokens().down, M: tokens().missing, X: tokens().decom };
var STATE_WORDS = { U: "Up", D: "Down", M: "Missing", X: "Decommissioned" };
function gridRows() {
  /* rows grouped by site, in cells.json order; grid.cell_ids order may differ — map by id */
  var rows = [], bySite = {}, siteOrder = [];
  var cells = cellsArray();
  var sourceIds = cells.length ? cells.map(function (c) { return c.cell_id; })
    : ((S.grid && S.grid.cell_ids) || []);
  sourceIds.forEach(function (cid) {
    var c = S.cellsById[cid] || {};
    var site = c.site_id || "—";
    if (!bySite[site]) { bySite[site] = []; siteOrder.push(site); }
    bySite[site].push({ cell_id: cid, site_id: site, vendor: c.vendor || "" });
  });
  siteOrder.forEach(function (site) {
    bySite[site].forEach(function (r) { rows.push(r); });
  });
  if (!rows.length && S.grid && S.grid.states) {
    Object.keys(S.grid.states).forEach(function (cid) { rows.push({ cell_id: cid, site_id: "—", vendor: "" }); });
  }
  return { rows: rows, bySite: bySite, siteOrder: siteOrder };
}
var GRID_ROW_H = 6, GRID_ROW_GAP = 2, GRID_ROW_PITCH = GRID_ROW_H + GRID_ROW_GAP;
function drawGrid() {
  var canvas = $("grid-canvas"); if (!canvas) return;
  var ctx = canvas.getContext("2d"); if (!ctx) return;
  var tok = tokens();
  var built = gridRows(), rows = built.rows, iv = intervalsArray();
  var LABEL_W = 190, TOP = 36, COL_W = 2, BOTTOM = 28;
  var pitch = GRID_ROW_PITCH;
  var nCols = iv.length || 576;
  canvas.width = LABEL_W + nCols * COL_W + 10;
  canvas.height = TOP + rows.length * pitch + BOTTOM;
  S.gridGeom = { labelW: LABEL_W, top: TOP, colW: COL_W, rowH: GRID_ROW_H, pitch: pitch, rows: rows, intervals: iv };
  ctx.fillStyle = "#ffffff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.font = "10px system-ui, sans-serif"; ctx.fillStyle = tok.ink;
  if (!rows.length || !(S.grid && S.grid.states)) {
    ctx.font = "14px system-ui, sans-serif";
    ctx.fillText("No grid data (grid.json missing or empty). Run bash run.sh first.", 12, 30);
    return;
  }
  /* time axis labels (drawn on canvas, above the grid) */
  ctx.textAlign = "center";
  for (var c = 0; c < iv.length; c++) {
    var p = istParts(iv[c]); if (!p) continue;
    var x2 = LABEL_W + c * COL_W;
    if (p.hourNum === 0 && p.minNum === 0) {
      ctx.fillStyle = tok.ink;
      ctx.fillText(p.year + "-" + p.month + "-" + p.day, x2, 20);
      ctx.strokeStyle = tok.ink; ctx.beginPath(); ctx.moveTo(x2, TOP); ctx.lineTo(x2, TOP + rows.length * pitch); ctx.stroke();
    } else if (p.minNum === 0 && p.hourNum % 6 === 0) {
      ctx.fillStyle = tok.muted;
      ctx.fillText(p.hour + ":00", x2, 20);
      ctx.strokeStyle = "rgba(20,32,43,.25)"; ctx.beginPath(); ctx.moveTo(x2, TOP); ctx.lineTo(x2, TOP + rows.length * pitch); ctx.stroke();
    }
  }
  ctx.textAlign = "left";
  ctx.fillStyle = tok.muted;
  ctx.fillText("IST →", 6, 22);
  /* site row ranges */
  var rangeBySite = {}, r = 0;
  built.siteOrder.forEach(function (site) {
    var start = r; r += (built.bySite[site] || []).length;
    rangeBySite[site] = { start: start, end: r - 1 };
  });
  /* planned windows — per-site horizontal bands */
  var windows = (S.grid && Array.isArray(S.grid.planned_windows)) ? S.grid.planned_windows : [];
  ctx.fillStyle = rgba(tok.plannedLine, 0.18);
  windows.forEach(function (w) {
    var rg = rangeBySite[w.site_id]; if (!rg) return;
    var si = isNum(w.start_index) ? w.start_index : indexOfTime(w.start_utc);
    var ei = isNum(w.end_index) ? w.end_index : indexOfTime(w.end_utc);
    if (si < 0 || ei < si) return;
    ctx.fillRect(LABEL_W + si * COL_W, TOP + rg.start * pitch, (ei - si + 1) * COL_W, (rg.end - rg.start + 1) * pitch);
  });
  /* cells */
  var states = S.grid.states || {};
  for (var i = 0; i < rows.length; i++) {
    var st = states[rows[i].cell_id] || "";
    var y = TOP + i * pitch;
    for (var j = 0; j < nCols; j++) {
      ctx.fillStyle = STATE_COLORS[st.charAt(j)] || STATE_COLORS.M;
      ctx.fillRect(LABEL_W + j * COL_W, y, COL_W, GRID_ROW_H);
    }
  }
  /* playhead + column highlight at slider time */
  var ti = Math.min(Math.max(S.mapIndex, 0), nCols - 1);
  var x = LABEL_W + ti * COL_W;
  ctx.fillStyle = rgba(tok.accent, 0.10);
  ctx.fillRect(x, TOP, COL_W, rows.length * pitch);
  ctx.strokeStyle = tok.accent; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(x + COL_W / 2, TOP); ctx.lineTo(x + COL_W / 2, TOP + rows.length * pitch); ctx.stroke();
  /* site labels on the left */
  ctx.font = "9px system-ui, sans-serif";
  built.siteOrder.forEach(function (site) {
    var rg = rangeBySite[site]; if (!rg) return;
    var midY = TOP + ((rg.start + rg.end + 1) / 2) * pitch + 3;
    ctx.fillStyle = tok.ink;
    ctx.fillText(String(site), 4, midY);
  });
  /* selected incident outline */
  var sel = selectedCellIds(), names = Object.keys(sel);
  if (names.length && S.selectedId) {
    var n = findNormIncident(S.selectedId);
    var si2 = n ? indexOfTime(n.start_utc) : -1, ei2 = n ? indexOfTime(n.end_utc) : -1;
    if (si2 < 0) si2 = 0; if (ei2 < si2) ei2 = nCols - 1;
    ctx.lineWidth = 2;
    rows.forEach(function (row, ri) {
      if (!sel[row.cell_id]) return;
      var x3 = LABEL_W + si2 * COL_W, y3 = TOP + ri * pitch, w = (ei2 - si2 + 1) * COL_W;
      ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 4; ctx.strokeRect(x3 - 1, y3 - 1, w + 2, GRID_ROW_H + 2);
      ctx.strokeStyle = tok.accent; ctx.lineWidth = 2; ctx.strokeRect(x3 - 1, y3 - 1, w + 2, GRID_ROW_H + 2);
    });
  }
}
function bindGridHover() {
  var canvas = $("grid-canvas"), tip = $("grid-tooltip");
  if (!canvas) return;
  canvas.addEventListener("mousemove", function (e) {
    var g = S.gridGeom; if (!g || !g.rows.length) return;
    var rect = canvas.getBoundingClientRect();
    var x = (e.clientX - rect.left) * (canvas.width / rect.width);
    var y = (e.clientY - rect.top) * (canvas.height / rect.height);
    var col = Math.floor((x - g.labelW) / g.colW);
    var row = Math.floor((y - g.top) / g.pitch);
    if (col < 0 || row < 0 || col >= g.intervals.length || row >= g.rows.length) { tip.textContent = ""; return; }
    var ry = y - g.top - row * g.pitch;
    if (ry >= g.rowH) { tip.textContent = ""; return; } /* inter-row gap */
    var r = g.rows[row];
    var st = (S.grid && S.grid.states && S.grid.states[r.cell_id]) || "";
    var ch = st.charAt(col);
    tip.textContent = r.cell_id + " · site " + r.site_id + (r.vendor ? " · " + r.vendor : "") +
      " · " + formatIST(g.intervals[col]) + " IST · " + (STATE_WORDS[ch] || "Unknown") + " (" + (ch || "?") + ")";
  });
  canvas.addEventListener("mouseleave", function () { tip.textContent = ""; });
}

/* ---------------- 5. schematic map ---------------- */
function buildSites() {
  var by = {}, order = [];
  cellsArray().forEach(function (c, idx) {
    if (!c.cell_id) return;
    var site = c.site_id || "—";
    if (!by[site]) { by[site] = { site_id: site, cluster: c.cluster || "", cells: [], order: idx }; order.push(site); }
    by[site].cells.push(c.cell_id);
    if (!by[site].cluster && c.cluster) by[site].cluster = c.cluster;
  });
  if (!order.length && S.grid && Array.isArray(S.grid.cell_ids)) {
    S.grid.cell_ids.forEach(function (cid, idx) {
      var key = String(cid);
      if (!by[key]) { by[key] = { site_id: key, cluster: "", cells: [cid], order: idx }; order.push(key); }
    });
  }
  var sites = order.map(function (k) { return by[k]; });
  sites.sort(function (a, b) {
    var c = String(a.cluster).localeCompare(String(b.cluster));
    if (c) return c;
    c = String(a.site_id).localeCompare(String(b.site_id));
    return c || (a.order - b.order);
  });
  return sites;
}
function mapMaxIndex() {
  var iv = intervalsArray();
  return iv.length ? iv.length - 1 : 575;
}
function drawMap() {
  var canvas = $("map-canvas"); if (!canvas) return;
  var ctx = canvas.getContext("2d"); if (!ctx) return;
  var vendorFilter = ($("map-vendor-filter") && $("map-vendor-filter").value) || "ALL";
  var t = Math.min(S.mapIndex, mapMaxIndex());
  var sites = buildSites();
  var W = canvas.width, H = canvas.height;
  ctx.fillStyle = "#ffffff"; ctx.fillRect(0, 0, W, H);
  ctx.font = "11px system-ui, sans-serif"; ctx.fillStyle = "#14202b";
  if (!sites.length) { ctx.fillText("No cell data (cells.json missing). Run bash run.sh first.", 12, 30); S.mapDots = []; return; }
  var dotR = 7, dx = 22, blockW = 3 * dx + 16, blockH = 46;
  var cols = Math.max(1, Math.floor((W - 20) / blockW));
  var rowsN = Math.ceil(sites.length / cols);
  var startX = 12, startY = 26;
  ctx.fillStyle = "#14202b"; ctx.font = "12px system-ui, sans-serif";
  ctx.fillText("Schematic site layout (no coordinates in metadata) — grouped by cluster · " + sites.length + " sites · " +
    (intervalsArray()[t] ? formatIST(intervalsArray()[t]) + " IST" : "interval " + t), 12, 16);
  var sel = selectedCellIds();
  S.mapDots = [];
  var states = (S.grid && S.grid.states) || {};
  var tok = tokens();
  var phase = (Date.now() - (S.mapPulseStart || Date.now())) / 1000;
  sites.forEach(function (site, si) {
    var col = si % cols, row = Math.floor(si / cols);
    var bx = startX + col * blockW, by = startY + row * blockH;
    ctx.fillStyle = "#42566b"; ctx.font = "9px system-ui, sans-serif";
    ctx.fillText(String(site.site_id) + (site.cluster ? " · " + site.cluster : ""), bx, by + 8);
    site.cells.slice(0, 3).forEach(function (cid, ci) {
      var c = S.cellsById[cid] || {};
      var vendor = c.vendor || "";
      var ch = (states[cid] || "").charAt(t);
      var sleeping = suspectAt(cid, t);
      var color = sleeping && ch !== "X" ? tok.sleeping
        : (STATE_COLORS[ch] || STATE_COLORS.M);
      var x = bx + 8 + ci * dx + dotR, y = by + 26;
      var dim = vendorFilter !== "ALL" && vendor && vendor !== vendorFilter;
      ctx.globalAlpha = dim ? 0.15 : 1;
      ctx.fillStyle = color;
      ctx.beginPath(); ctx.arc(x, y, dotR, 0, Math.PI * 2); ctx.fill();
      if (sleeping && ch !== "X") {
        var ring = dotR + 3 + 2.5 * Math.sin(phase * 5);
        ctx.globalAlpha = dim ? 0.35 : 0.6;
        ctx.strokeStyle = tok.sleeping; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(x, y, ring, 0, Math.PI * 2); ctx.stroke();
      }
      if (sel[cid]) {
        ctx.globalAlpha = 1;
        ctx.strokeStyle = tok.accent; ctx.lineWidth = 3;
        ctx.beginPath(); ctx.arc(x, y, dotR + 4, 0, Math.PI * 2); ctx.stroke();
      }
      ctx.globalAlpha = 1;
      S.mapDots.push({
        x: x, y: y, cell_id: cid, site_id: site.site_id, vendor: vendor,
        state: sleeping && ch !== "X" ? "Sleeping suspect" : (STATE_WORDS[ch] || "Missing"),
        ch: ch, sleeping: sleeping, siteTotalGB: S.siteTotalsGB[site.site_id]
      });
    });
  });
  S.mapGeom = { cols: cols, rows: rowsN };
  var iv = intervalsArray();
  $("map-time-label").textContent = iv[t]
    ? ("Interval " + (t + 1) + " / " + iv.length + " · " + formatIST(iv[t]) + " IST")
    : ("Interval " + (t + 1));
}
function bindMapControls() {
  var slider = $("map-time"), play = $("map-play"), filter = $("map-vendor-filter");
  if (slider) {
    slider.max = String(mapMaxIndex());
    slider.addEventListener("input", function () { S.mapIndex = parseInt(slider.value, 10) || 0; drawMap(); drawGrid(); drawTraffic(); });
  }
  if (filter) filter.addEventListener("change", drawMap);
  if (play) play.addEventListener("click", function () {
    if (S.mapTimer) {
      clearInterval(S.mapTimer); S.mapTimer = null; play.textContent = "▶ Play"; play.setAttribute("aria-label", "Play map animation");
    } else {
      play.textContent = "⏸ Pause"; play.setAttribute("aria-label", "Pause map animation");
      S.mapTimer = setInterval(function () {
        S.mapIndex = S.mapIndex >= mapMaxIndex() ? 0 : S.mapIndex + 1;
        if (slider) slider.value = String(S.mapIndex);
        drawMap(); drawGrid(); drawTraffic();
      }, 120);
    }
  });
  var canvas = $("map-canvas"), tip = $("map-tooltip");
  if (canvas) {
    canvas.addEventListener("mousemove", function (e) {
      var rect = canvas.getBoundingClientRect();
      var x = (e.clientX - rect.left) * (canvas.width / rect.width);
      var y = (e.clientY - rect.top) * (canvas.height / rect.height);
      var best = null, bd = 1e9;
      S.mapDots.forEach(function (d) {
        var dist = (d.x - x) * (d.x - x) + (d.y - y) * (d.y - y);
        if (dist < bd) { bd = dist; best = d; }
      });
      if (best && bd <= 16 * 16) {
        tip.textContent = best.cell_id + " · site " + best.site_id + (best.vendor ? " · " + best.vendor : "") +
          " · " + best.state + (best.sleeping ? " (suspect window)" : "") +
          (isNum(best.siteTotalGB) ? " · site total (48h): " + fmtGB(best.siteTotalGB) + " GB" : " · site total n/a") +
          " — per-cell/per-interval volume is not in the exports.";
      } else tip.textContent = "";
    });
    canvas.addEventListener("mouseleave", function () { tip.textContent = ""; });
  }
}

/* ---------------- 6. traffic chart ---------------- */
function trafficHourOfIntervalIndex(idx) {
  /* map slider is 10-min intervals (0-575); buckets are hourly (0-47) */
  return Math.floor(Math.min(Math.max(idx, 0), 575) / 6);
}
function bucketStartIST(bk) {
  if (bk && bk.start_ist) return String(bk.start_ist).slice(11, 16);
  if (bk && bk.start_utc) return formatIST(bk.start_utc).slice(11, 16);
  return "—";
}
function bucketStartLabel(bk) {
  return bucketStartIST(bk);
}
function drawTraffic() {
  var canvas = $("traffic-canvas"); if (!canvas) return;
  var ctx = canvas.getContext("2d"); if (!ctx) return;
  var tok = tokens();
  var buckets = (S.trafficData && Array.isArray(S.trafficData.buckets)) ? S.trafficData.buckets : [];
  var W = canvas.width, H = canvas.height, L = 64, R = 16, T = 22, B = 42;
  var pw = W - L - R, ph = H - T - B;
  ctx.fillStyle = "#ffffff"; ctx.fillRect(0, 0, W, H);
  ctx.font = "11px system-ui, sans-serif"; ctx.fillStyle = tok.ink;
  if (!buckets.length) { ctx.fillText("No hourly traffic data (traffic_hourly.json missing). Run bash run.sh first.", 12, 30); return; }
  var maxGB = 0;
  buckets.forEach(function (b) { var g = trafficGBOf(b); if (isNum(g) && g > maxGB) maxGB = g; });
  if (!maxGB) maxGB = 1;
  var bw = pw / buckets.length;
  function xFor(i) { return L + i * bw; }
  /* incident shading behind bars */
  S.incidents.forEach(function (raw) {
    var n = normIncident(raw, 0);
    var a = Date.parse(n.start_utc || ""), b = Date.parse(n.end_utc || "");
    if (!isFinite(a) || !isFinite(b)) return;
    ctx.fillStyle = n.planned ? rgba(tok.plannedLine, 0.18) : rgba(tok.down, 0.20);
    buckets.forEach(function (bk, i) {
      var bs = Date.parse(bk.start_utc || "");
      var be = buckets[i + 1] ? Date.parse(buckets[i + 1].start_utc || "") : bs + 3600000;
      if (isFinite(bs) && bs < b && be > a) ctx.fillRect(xFor(i), T, bw, ph);
    });
  });
  /* bars */
  buckets.forEach(function (bk, i) {
    var g = trafficGBOf(bk) || 0;
    var h = (g / maxGB) * ph;
    ctx.fillStyle = tok.accent;
    ctx.fillRect(xFor(i) + 1, T + ph - h, Math.max(1, bw - 2), h);
  });
  /* axes */
  ctx.strokeStyle = tok.muted; ctx.beginPath(); ctx.moveTo(L, T); ctx.lineTo(L, T + ph); ctx.lineTo(L + pw, T + ph); ctx.stroke();
  ctx.fillStyle = tok.muted; ctx.textAlign = "right";
  for (var gi = 0; gi <= 4; gi++) {
    var gy = T + ph - (gi / 4) * ph, gv = (gi / 4) * maxGB;
    ctx.strokeStyle = "rgba(66,86,107,.25)"; ctx.beginPath(); ctx.moveTo(L, gy); ctx.lineTo(L + pw, gy); ctx.stroke();
    ctx.fillText(gv.toFixed(1), L - 6, gy + 4);
  }
  /* x-axis: IST labels every ~4h */
  ctx.textAlign = "center";
  buckets.forEach(function (bk, i) {
    var p = istParts(bk.start_utc); if (!p) return;
    if (p.hourNum % 4 === 0 && p.minNum === 0) {
      ctx.fillStyle = tok.ink;
      ctx.fillText(bucketStartLabel(bk), xFor(i) + bw / 2, T + ph + 16);
    }
  });
  ctx.textAlign = "left";
  ctx.fillStyle = tok.muted;
  ctx.fillText("GB (decimal) per hour · x-axis IST (HH:MM, every 4h)", L, 14);
  ctx.fillStyle = rgba(tok.down, 0.9); ctx.fillText("■ unplanned span", L + 300, 14);
  ctx.fillStyle = rgba(tok.plannedLine, 0.9); ctx.fillText("■ planned span", L + 440, 14);
  /* playhead tied to map slider (hour bucket of slider time) */
  var hourIdx = trafficHourOfIntervalIndex(S.mapIndex);
  if (hourIdx >= 0 && hourIdx < buckets.length) {
    var px = xFor(hourIdx) + bw / 2;
    ctx.strokeStyle = tok.focus; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(px, T); ctx.lineTo(px, T + ph); ctx.stroke();
    ctx.fillStyle = tok.focus; ctx.beginPath(); ctx.arc(px, T, 3.5, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = tok.focus;
    ctx.fillText(bucketStartLabel(buckets[hourIdx]) + " IST", px, T - 6);
  }
  S.trafficHover = null;
}
function bindTrafficHover() {
  var canvas = $("traffic-canvas"), tip = $("traffic-tooltip");
  if (!canvas) return;
  tip.style.position = "absolute";
  tip.style.pointerEvents = "none";
  tip.style.zIndex = "20";
  tip.style.background = "rgba(20,32,43,.92)";
  tip.style.color = "#fff";
  tip.style.borderRadius = "4px";
  tip.style.padding = "4px 8px";
  tip.style.fontSize = ".85rem";
  tip.style.whiteSpace = "nowrap";
  canvas.addEventListener("mousemove", function (e) {
    var buckets = (S.trafficData && Array.isArray(S.trafficData.buckets)) ? S.trafficData.buckets : [];
    if (!buckets.length) return;
    var rect = canvas.getBoundingClientRect();
    var x = (e.clientX - rect.left) * (canvas.width / rect.width);
    var L = 64, R = 16; var W = canvas.width; var pw = W - L - R;
    var bw = pw / buckets.length;
    var i = Math.floor((x - L) / bw);
    if (i < 0 || i >= buckets.length) { tip.textContent = ""; S.trafficHover = null; return; }
    var g = trafficGBOf(buckets[i]) || 0;
    tip.textContent = bucketStartLabel(buckets[i]) + " IST · " + fmtGB(g) + " GB";
    tip.style.left = (e.clientX + 12) + "px";
    tip.style.top = (e.clientY + 8) + "px";
    S.trafficHover = { hour: i, gb: g };
  });
  canvas.addEventListener("mouseleave", function () { tip.textContent = ""; S.trafficHover = null; });
}

/* ---------------- 7. sleeping suspects ---------------- */
function hourlyChart(canvas, suspect) {
  var ctx = canvas.getContext("2d"); if (!ctx) return;
  var tok = tokens();
  var W = canvas.width, H = canvas.height, L = 30, R = 8, T = 8, B = 30;
  var pw = W - L - R, ph = H - T - B - 40; /* reserve bottom for evidence line */
  ctx.fillStyle = "#ffffff"; ctx.fillRect(0, 0, W, H);
  ctx.font = "10px system-ui, sans-serif";
  var hourly = (suspect && Array.isArray(suspect.hourly_ist)) ? suspect.hourly_ist : [];
  if (!hourly.length) {
    ctx.fillStyle = tok.ink; ctx.fillText("No hourly breakdown.", 10, 24);
    return;
  }
  var max = 0;
  hourly.forEach(function (h) { max = Math.max(max, h.today_gb || 0, h.yesterday_gb || 0); });
  if (!max) max = 1;
  var bw = pw / hourly.length, half = Math.max(1, bw / 2 - 1);
  hourly.forEach(function (h, i) {
    var x = L + i * bw;
    ctx.fillStyle = tok.accent;
    ctx.fillRect(x + 1, T + ph - (h.today_gb || 0) / max * ph, half - 1, (h.today_gb || 0) / max * ph);
    ctx.fillStyle = tok.sleeping;
    ctx.fillRect(x + half, T + ph - (h.yesterday_gb || 0) / max * ph, half - 1, (h.yesterday_gb || 0) / max * ph);
    if (i % 4 === 0) { ctx.fillStyle = tok.muted; ctx.textAlign = "center"; ctx.fillText(String(h.hour || "").slice(0, 2), x + bw / 2, T + ph + 12); }
  });
  ctx.strokeStyle = tok.muted; ctx.beginPath(); ctx.moveTo(L, T + ph); ctx.lineTo(L + pw, T + ph); ctx.stroke();
  ctx.textAlign = "left"; ctx.fillStyle = tok.accent; ctx.fillText("■ today", L, T - 2);
  ctx.fillStyle = tok.sleeping; ctx.fillText("■ yesterday", L + 52, T - 2);
  var avail = suspect.availability || {}, prb = suspect.prb || {}, rrc = suspect.rrc || {};
  var ey = T + ph + 20;
  ctx.font = "8px system-ui, sans-serif";
  ctx.fillStyle = tok.muted; ctx.textAlign = "left";
  ctx.fillText("evidence · avail mean " + (isNum(avail.mean_sec) ? avail.mean_sec.toFixed(0) + "s" : "—"), L, ey);
  var prbDrop = isNum(prb.baseline_pct) && isNum(prb.suspect_pct) ? prb.baseline_pct - prb.suspect_pct : null;
  var rrcDrop = isNum(rrc.baseline_sum) && isNum(rrc.suspect_sum) ? rrc.baseline_sum - rrc.suspect_sum : null;
  var px = L + 190;
  ctx.fillStyle = (prbDrop !== null && prbDrop > 30) ? tok.down : tok.up;
  ctx.fillRect(px, ey - 10, 8, 8);
  ctx.fillStyle = tok.ink; ctx.fillText("PRB ▼" + (prbDrop !== null ? prbDrop.toFixed(0) + "pt" : "—"), px + 12, ey - 3);
  var rx = px + 130;
  ctx.fillStyle = (rrcDrop !== null && rrcDrop > 0) ? tok.down : tok.up;
  ctx.fillRect(rx, ey - 10, 8, 8);
  ctx.fillStyle = tok.ink; ctx.fillText("RRC ▼" + (rrcDrop !== null ? fmtInt(rrcDrop) : "—"), rx + 12, ey - 3);
}
function statItem(k, v) { return "<div><dt>" + esc(k) + "</dt><dd>" + esc(v) + "</dd></div>"; }
function renderSleeping() {
  var list = $("sleeping-list"), tbody = $("rejected-tbody");
  var method = (S.sleepingData && S.sleepingData.method) || {};
  var methodText = method.description || method.name || method.summary || "";
  if (!methodText && method && Object.keys(method).length) {
    methodText = Object.keys(method).map(function (k) { return k; }).join(", ");
  }
  var sum = S.summary || {};
  var count = (sum.sleeping_cells && isNum(sum.sleeping_cells.count)) ? sum.sleeping_cells.count : S.suspects.length;
  $("sleeping-summary").textContent = fmtInt(count) + " sleeping suspect(s) ranked by traffic lost." +
    (methodText ? " Detector method: " + methodText + "." : "") +
    " Orange on the map marks a suspect inside its silence window.";
  if (!S.suspects.length) {
    list.innerHTML = "<p class='note'>No sleeping suspects in sleeping.json.</p>";
  } else {
    list.innerHTML = S.suspects.map(function (s, i) {
      var avail = s.availability || {}, prb = s.prb || {}, rrc = s.rrc || {};
      return "<article class='suspect-card'>" +
        "<div class='suspect-head'><span class='rank'>#" + (i + 1) + "</span>" +
        "<span class='cid'>" + esc(s.cell_id) + "</span>" +
        "<span>site " + esc(s.site_id || "—") + " · " + esc(s.vendor || "—") + " · " + esc(s.cluster || "—") +
        (s.band_mhz ? " · " + esc(s.band_mhz) + " MHz" : "") + "</span>" +
        "<span>lost <strong>" + esc(trafficGBOf(s) === null ? "—" : fmtGB(trafficGBOf(s)) + " GB") + "</strong></span>" +
        "<button type='button' data-expand='" + i + "' aria-expanded='false' aria-controls='sleep-ev-" + i + "'>Show evidence</button></div>" +
        "<div class='suspect-evidence' id='sleep-ev-" + i + "' hidden>" +
        "<dl>" +
        statItem("Window (IST)", displayIST(s, "start_ist", "start_utc") + " → " + displayIST(s, "end_ist", "end_utc")) +
        statItem("Window (UTC)", (s.start_utc || "—") + " → " + (s.end_utc || "—")) +
        statItem("Duration", fmtDuration(s.duration_minutes, s.start_utc, s.end_utc)) +
        statItem("Silent intervals", fmtInt(s.silent_intervals)) +
        statItem("Missing intervals in window", fmtInt(s.missing_intervals_in_window)) +
        statItem("Baseline traffic", trafficGBOf(s) === null && !isNum(s.baseline_gb) ? "—" : fmtGB(s.baseline_gb) + " GB") +
        statItem("Traffic lost", trafficGBOf(s) === null ? "—" : fmtGB(trafficGBOf(s)) + " GB") +
        statItem("Availability min / max / mean (s)", [avail.min_sec, avail.max_sec, avail.mean_sec].map(function (v) { return isNum(v) ? v.toFixed(1) : "—"; }).join(" / ")) +
        statItem("PRB baseline → suspect", (isNum(prb.baseline_pct) ? prb.baseline_pct.toFixed(2) + "%" : "—") + " → " + (isNum(prb.suspect_pct) ? prb.suspect_pct.toFixed(2) + "%" : "—")) +
        statItem("RRC baseline → suspect (sums)", fmtInt(rrc.baseline_sum) + " → " + fmtInt(rrc.suspect_sum)) +
        "</dl>" +
        "<p class='note'>Hourly traffic (GB), today vs yesterday, IST hour:</p>" +
        "<canvas class='hourly-canvas' id='sleep-hourly-" + i + "' width='320' height='150' aria-label='Hourly traffic today vs yesterday for " + esc(s.cell_id) + "'></canvas>" +
        "</div></article>";
    }).join("");
    Array.prototype.forEach.call(list.querySelectorAll("button[data-expand]"), function (btn) {
      btn.addEventListener("click", function () {
        var i = btn.getAttribute("data-expand");
        var panel = $("sleep-ev-" + i), open = panel.hidden;
        panel.hidden = !open;
        btn.setAttribute("aria-expanded", String(open));
        btn.textContent = open ? "Hide evidence" : "Show evidence";
        if (open) {
          var cv = $("sleep-hourly-" + i);
          if (cv) hourlyChart(cv, S.suspects[Number(i)]);
        }
      });
    });
  }
  var rej = (S.sleepingData && S.sleepingData.rejected) || {};
  var labels = {
    quiet_every_day: "Quiet every day", down_or_unavailable: "Down or unavailable",
    decommissioned: "Decommissioned", planned_window: "Planned window", peer_wide: "Peer-wide (site-wide)",
    insufficient_baseline: "Insufficient baseline", too_short: "Too short", total_cells_evaluated: "Total cells evaluated"
  };
  var keys = Object.keys(labels).filter(function (k) { return k in rej; });
  Object.keys(rej).forEach(function (k) { if (keys.indexOf(k) < 0) keys.push(k); });
  tbody.innerHTML = keys.length
    ? keys.map(function (k) { return "<tr><th scope='row'>" + esc(labels[k] || k) + "</th><td>" + esc(fmtInt(rej[k])) + "</td></tr>"; }).join("")
    : "<tr><td colspan='2'>No rejected-cell summary in sleeping.json.</td></tr>";
}

/* ---------------- maintenance + footer ---------------- */
function renderMaintenance() {
  var wins = (S.summary && Array.isArray(S.summary.peaceful_maintenance_windows))
    ? S.summary.peaceful_maintenance_windows : [];
  var planned = (S.grid && Array.isArray(S.grid.planned_windows)) ? S.grid.planned_windows : [];
  var tbody = $("maintenance-tbody");
  if (wins.length) {
    tbody.innerHTML = wins.map(function (w) {
      return "<tr><td>" + esc(w.ticket || "—") + "</td><td>" + esc(w.site_id || "—") + "</td><td>" +
        esc(w.activity || "—") + "</td><td>" + esc(displayIST(w, "start_ist", "start_utc")) + "</td><td>" +
        esc(displayIST(w, "end_ist", "end_utc")) + "</td></tr>";
    }).join("");
  } else if (planned.length) {
    tbody.innerHTML = planned.map(function (w) {
      return "<tr><td>" + esc(w.ticket || "—") + "</td><td>" + esc(w.site_id || "—") + "</td><td>Planned window</td><td>" +
        esc(formatIST(w.start_utc)) + "</td><td>" + esc(formatIST(w.end_utc)) + "</td></tr>";
    }).join("");
  } else {
    tbody.innerHTML = "<tr><td colspan='5'>No peaceful maintenance windows listed.</td></tr>";
  }
}
function renderFooterNotes() {
  /* footer notes section removed from markup */
  return;
}

/* ---------------- render all ---------------- */
function safe(fn) { try { fn(); } catch (e) { if (window.console) console.error(e); } }
function renderAll() {
  var slider = $("map-time");
  if (slider) slider.max = String(mapMaxIndex());
  safe(renderHeadline);
  safe(renderIncidents);
  safe(drawGrid);
  safe(drawMap);
  safe(drawTraffic);
  safe(renderSleeping);
  safe(renderMaintenance);
}

document.addEventListener("DOMContentLoaded", function () {
  bindIncidentSort();
  bindFilterControls();
  bindGridHover();
  bindMapControls();
  bindTrafficHover();
  loadAll();
});

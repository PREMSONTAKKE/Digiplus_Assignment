"""Configuration for the KPI pipeline.

All thresholds and interpretation choices live here and are justified in
DECISIONS.md / AUDIT.md. Standard library only.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
KPI_PATH = os.path.join(DATA_DIR, "kpi_5min.csv")
CELLS_PATH = os.path.join(DATA_DIR, "cells.csv")
MAINTENANCE_PATH = os.path.join(DATA_DIR, "maintenance.csv")
OUT_DIR = os.path.join(BASE_DIR, "out")

# --- Streaming pipeline -------------------------------------------------
WORKER_COUNT = 4            # N >= 2 required; rows sharded by crc32(cell) % N
BATCH_SIZE = 5000           # rows per reader batch between watermark updates
QUEUE_MAXSIZE = 20000       # bounded queues -> backpressure
LATE_BOUND_MINUTES = 120    # R2: a row arrives at most 2 hours after its interval

# --- Per-vendor scale fixes (from the Phase 1 audit) --------------------
# The one wrong dictionary line claims prb_util is a percentage (0-100) for
# every vendor. In the data, ALPHA and BRAVO report 0-99.5 while every
# CHARLIE value lies in 0-0.995 (a fraction). Multiplying CHARLIE by 100
# makes its range/mean match the other vendors exactly. See AUDIT.md.
PRB_SCALE_BY_VENDOR = {
    "ALPHA": 1.0,
    "BRAVO": 1.0,
    "CHARLIE": 100.0,
}

# --- Incident detection -------------------------------------------------
INTERVAL_MINUTES = 5
# Change request: an incident now needs 3 consecutive down intervals (was 2).
# Runs of 1-2 down intervals are blips. Supersedes R5's original threshold.
INCIDENT_MIN_DOWN_INTERVALS = 3

# --- Sleeping-cell detection (see DECISIONS.md for the evidence) -------
SLEEPING_MIN_DURATION_MINUTES = 180      # >= 3 hours of silence
SLEEPING_MIN_SILENT_INTERVALS = 30       # >= 30 present silent intervals
SLEEPING_MIN_BASELINE_BYTES = 1_000_000_000  # >= 1 GB on previous day, same clock window
SLEEPING_GAP_TOLERANCE_MINUTES = 10      # tolerate one missing 5-min row inside a stretch

# --- Overnight window for "what broke last night" -----------------------
# 18:00 IST on day 2 through 06:00 IST on day 3. The KPI feed is UTC;
# IST = UTC + 05:30, so this is 12:30 UTC day2 -> 00:30 UTC day3.
# The available data ends 23:55 UTC day2 = 05:25 IST day3, so the last
# 35 minutes of the window are not covered (documented limitation).
OVERNIGHT_START_UTC = "2026-12-08T12:30:00Z"
OVERNIGHT_END_UTC = "2026-12-09T00:30:00Z"

DAY1_UTC_DATE = "2026-12-07"   # baseline day (UTC date of KPI ts)
DAY2_UTC_DATE = "2026-12-08"   # sleeping cells are planted on day 2

GB = 1_000_000_000
IST_OFFSET_MINUTES = 330

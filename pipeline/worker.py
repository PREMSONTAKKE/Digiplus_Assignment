"""Shard workers.

Each worker owns a fixed set of cells (crc32(cell_id) % N). It receives rows
over a bounded queue, keeps per-cell pending intervals plus the last counter
reading and down-run state, and finalises intervals strictly older than the
watermark (latest interval seen - 2h), strictly in time order per cell.

Finalised records are appended to one small CSV per cell under
<shards_root>/worker_<id>/<cell_id>.csv, so downstream steps stream cell by
cell and no step ever holds the whole dataset. Nothing is shared between
workers.
"""
import csv
import json
import os
import tracemalloc

SHARD_HEADER = ["cell_id", "ts_epoch", "avail_sec", "prb_util", "volume_bytes",
                "down", "rrc_conn", "dl_bytes_total", "drop_calls", "call_attempts"]


class CellState:
    __slots__ = ("pending", "last_counter", "last_finalized_ts",
                 "down_run_len", "down_run_last_ts", "writer", "handle")

    def __init__(self):
        self.pending = {}              # ts_epoch -> record tuple
        self.last_counter = None
        self.last_finalized_ts = None
        self.down_run_len = 0
        self.down_run_last_ts = None
        self.writer = None
        self.handle = None


def _open_cell_file(state, shard_dir, cell_id):
    if state.handle is None:
        state.handle = open(os.path.join(shard_dir, cell_id + ".csv"), "w",
                            newline="", encoding="utf-8")
        state.writer = csv.writer(state.handle)
        state.writer.writerow(SHARD_HEADER)
    return state.writer


def _finalize_cell(cell_id, state, shard_dir, upto_epoch, stats):
    """Finalise pending intervals with ts < upto_epoch (all if None), in order."""
    keys = sorted(t for t in state.pending if upto_epoch is None or t < upto_epoch)
    writer = None
    for ts in keys:
        seq, counter, prb_scaled, rrc, drops, attempts, avail = state.pending.pop(ts)
        # volume per R3
        if state.last_counter is None:
            volume = 0
        elif counter < state.last_counter:
            volume = counter
            stats["restarts"] += 1
        else:
            volume = counter - state.last_counter
        # a gap (missing interval) breaks any down run
        if state.last_finalized_ts is not None and ts > state.last_finalized_ts + 5:
            state.down_run_len = 0
            state.down_run_last_ts = None
        down = 1 if avail == 0 else 0
        if down:
            if state.down_run_last_ts is not None and ts == state.down_run_last_ts + 5:
                state.down_run_len += 1
            else:
                state.down_run_len = 1
            state.down_run_last_ts = ts
        else:
            state.down_run_len = 0
            state.down_run_last_ts = None
        state.last_counter = counter
        state.last_finalized_ts = ts
        if writer is None:
            writer = _open_cell_file(state, shard_dir, cell_id)
        writer.writerow([cell_id, ts, avail, prb_scaled, volume, down,
                         rrc, counter, drops, attempts])
        stats["finalized"] += 1


def worker_main(worker_id, in_queue, shard_root, cell_meta):
    """cell_meta: {cell_id: (vendor, prb_scale)} for cells owned by this worker."""
    tracemalloc.start()
    shard_dir = os.path.join(shard_root, "worker_%d" % worker_id)
    os.makedirs(shard_dir, exist_ok=True)
    states = {cell_id: CellState() for cell_id in cell_meta}
    stats = {"worker_id": worker_id, "rows_received": 0, "duplicates_dropped": 0,
             "late_rows_after_close": 0, "restarts": 0, "finalized": 0,
             "min_ts": None, "max_ts": None}
    try:
        while True:
            msg = in_queue.get()
            kind = msg[0]
            if kind == "eof":
                break
            if kind == "watermark":
                wm = msg[1]
                for cell_id, state in states.items():
                    if state.pending:
                        _finalize_cell(cell_id, state, shard_dir, wm, stats)
                continue
            # ('row', seq, ts_epoch, cell_id, counter, prb, rrc, drops, attempts, avail)
            _, seq, ts, cell_id, counter, prb, rrc, drops, attempts, avail = msg
            stats["rows_received"] += 1
            stats["min_ts"] = ts if stats["min_ts"] is None else min(stats["min_ts"], ts)
            stats["max_ts"] = ts if stats["max_ts"] is None else max(stats["max_ts"], ts)
            state = states.get(cell_id)
            if state is None:      # defensive: shard mismatch should not happen
                continue
            if state.last_finalized_ts is not None and ts <= state.last_finalized_ts:
                stats["late_rows_after_close"] += 1
                continue
            existing = state.pending.get(ts)
            if existing is not None:
                stats["duplicates_dropped"] += 1
                if seq < existing[0]:
                    continue
            scale = cell_meta[cell_id][1]
            prb_scaled = "" if prb == "" else repr(round(float(prb) * scale, 6))
            state.pending[ts] = (seq, counter, prb_scaled, rrc, drops, attempts, avail)
        # EOF: flush everything still pending, in time order.
        for cell_id, state in states.items():
            if state.pending:
                _finalize_cell(cell_id, state, shard_dir, None, stats)
    finally:
        for state in states.values():
            if state.handle is not None:
                state.handle.close()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    stats["peak_memory_mb"] = round(peak / (1024 * 1024), 2)
    with open(os.path.join(shard_root, "worker_%d_stats.json" % worker_id), "w",
              encoding="utf-8") as f:
        json.dump(stats, f, indent=1)

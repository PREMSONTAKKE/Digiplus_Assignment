"""Small-file loaders (cells, maintenance) and the streaming KPI reader.

The KPI reader iterates the CSV line by line via csv.reader over the file
object — the file is never loaded whole into memory.
"""
import csv
import datetime
import zlib

import config

UTC = datetime.timezone.utc
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def parse_ts(s):
    """ISO timestamp ('...Z' or naive) -> epoch minutes (UTC)."""
    dt = datetime.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() // 60)


def parse_naive_ist(s):
    """Naive local timestamp in IST -> epoch minutes (UTC)."""
    dt = datetime.datetime.fromisoformat(s.strip()).replace(tzinfo=IST)
    return int(dt.timestamp() // 60)


def epoch_to_iso(epoch_min):
    return datetime.datetime.fromtimestamp(epoch_min * 60, tz=UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def epoch_to_ist_iso(epoch_min):
    return datetime.datetime.fromtimestamp(
        epoch_min * 60, tz=UTC).astimezone(IST).strftime("%Y-%m-%dT%H:%M")


def load_cells(path):
    """Return (ordered list of meta dicts, {cell_id: meta}). Small file (480 rows)."""
    cells = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            meta = {
                "cell_id": row["cell_id"],
                "site_id": row["site_id"],
                "cluster": row["cluster"],
                "vendor": row["vendor"],
                "band_mhz": row["band_mhz"],
                "status": row["status"],
                "decommissioned_at": row["decommissioned_at"] or None,
                "decommissioned_epoch": (
                    parse_ts(row["decommissioned_at"]) if row["decommissioned_at"] else None),
            }
            cells.append(meta)
    return cells, {c["cell_id"]: c for c in cells}


def load_maintenance(path):
    """Maintenance windows normalised to UTC epoch minutes."""
    windows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            windows.append({
                "ticket": row["ticket"],
                "site_id": row["site_id"],
                "activity": row["activity"],
                "start_ist": row["start_ist"],
                "end_ist": row["end_ist"],
                "start_epoch": parse_naive_ist(row["start_ist"]),
                "end_epoch": parse_naive_ist(row["end_ist"]),
            })
    return windows


def shard_for(cell_id, n_workers):
    """Stable shard assignment (crc32 is process-independent, unlike hash())."""
    return zlib.crc32(cell_id.encode("utf-8")) % n_workers


def iter_kpi_rows(path):
    """Yield parsed KPI rows one at a time, in file (arrival) order.

    Row tuple: (ingest_seq:int, ts_epoch:int, cell_id, dl_bytes_total:int,
                prb_util:str ('' if blank), rrc_conn:int, drop_calls:int,
                call_attempts:int, avail_sec:int)
    """
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader)
        idx = {name: i for i, name in enumerate(header)}
        for row in reader:
            prb = row[idx["prb_util"]].strip()
            yield (
                int(row[idx["ingest_seq"]]),
                parse_ts(row[idx["ts"]]),
                row[idx["cell_id"]],
                int(row[idx["dl_bytes_total"]]),
                prb,
                int(row[idx["rrc_conn"]]),
                int(row[idx["drop_calls"]]),
                int(row[idx["call_attempts"]]),
                int(row[idx["avail_sec"]]),
            )

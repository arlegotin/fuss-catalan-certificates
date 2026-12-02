"""Append and read the study's versioned budget events."""

from datetime import datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path


SCHEMA_VERSION = 1


def append_event(
    path: Path,
    *,
    event: str,
    elapsed_seconds: float = 0,
    decisions: int = 0,
    prefix_terms: int = 0,
    **details,
) -> dict:
    if not math.isfinite(elapsed_seconds) or elapsed_seconds < 0:
        raise ValueError("elapsed_seconds must be finite and nonnegative")
    if min(decisions, prefix_terms) < 0 or any(type(count) is not int for count in (decisions, prefix_terms)):
        raise ValueError("decision and prefix charges must be nonnegative integers")
    record = {
        "utc": datetime.now(timezone.utc).isoformat(),
        **details,
        "schema_version": SCHEMA_VERSION,
        "event": event,
        "elapsed_seconds": elapsed_seconds,
        "decisions": decisions,
        "prefix_terms": prefix_terms,
    }
    encoded = json.dumps(record, sort_keys=True, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        file.write(encoded)
        file.flush()
        os.fsync(file.fileno())
    return record


def read_events(path: Path) -> list[dict]:
    try:
        file = path.open(encoding="utf-8")
    except FileNotFoundError:
        return []
    with file:
        fcntl.flock(file, fcntl.LOCK_SH)
        events = [json.loads(line) for line in file]
    if any(entry.get("schema_version") != SCHEMA_VERSION for entry in events):
        raise ValueError(f"{path}: unsupported ledger schema version")
    return events

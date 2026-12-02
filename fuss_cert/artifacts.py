"""Publish small evidence files atomically."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_text(out: Path, content: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=out.parent, mode="w", encoding="utf-8", delete=False) as temporary:
        path = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.close()
            path.replace(out)
        finally:
            path.unlink(missing_ok=True)


def write_json(out: Path, record: dict) -> None:
    write_text(out, json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n")


def require_distinct_paths(out: Path, ledger: Path) -> None:
    """Reject paths that would replace the append-only ledger."""
    identical = out.resolve() == ledger.resolve()
    if not identical:
        try:
            identical = out.samefile(ledger)
        except FileNotFoundError:
            pass
    if identical:
        raise ValueError(f"{out}: evidence output aliases the ledger {ledger}")

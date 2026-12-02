# Fuss–Catalan shift certificates

The study proves the exact shift criterion for degree three with positive real shapes and smaller shape at most five. It also checks a fixed rational matrix of higher-degree cases using two exact certificate routes. The analytic result and the finite experiment are documented separately. [Derivation](derivation.md) · [Study design](docs/superpowers/specs/2026-12-02-fuss-catalan-certificates-design.md) · [Report](REPORT.md)

## Replay the retained study

Run from the repository root with native Python 3.12. The timing record used Python 3.12.9 on an Apple M3 Max, with pinned SymPy and mpmath versions. The proof and replay use exact integer and rational arithmetic.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
stage_root=$(mktemp -d "$PWD/replay-stage.XXXXXX")
.venv/bin/python -m fuss_cert stage --docs docs --out inputs --provenance "$stage_root/provenance.json"
.venv/bin/python -m fuss_cert verify-all --results results
.venv/bin/python -m fuss_cert report --protocol protocol.lock.json --results results --out REPORT-replayed.md
```

Staging checks both original attachment digests and all 14 extracted files. It reuses identical staged inputs. The separate staging receipt preserves the provenance file bound into the retained protocol. Both the verifier and the report resolve project-relative references in the new checkout. Replay appends accounting and a Gate 7 receipt to the ledger. It writes `results/verification.json` and `results/evidence.sha256`. The latter lists the expected hashes in standard `shasum -c` format. A replay failure appears in the receipt alongside the original attempt record and its charges.

The report command works after any gate. Omit `--protocol` for a study that stopped before freeze. CSVs for the inspected cases, measurements and file checks are written next to the report under its `.tables` directory. [Ledger](results/ledger.jsonl) · [Initial environment](results/environment.json) · [Pre-main environment](results/environment-main.json) · [Frozen protocol](protocol.lock.json)

## Reproduce in fresh output directories

Start with the setup above through dependency installation and use the exact committed configuration. The shell creates a new results tree for all stages, preserving the tracked data and lock. Leave `PYTHONOPTIMIZE` unset or empty for the archived source assertions. Review the proof and environment and confirm the stage commands succeeded before entering the gate receipts.

```bash
set -e
repro_root=$(mktemp -d "$PWD/reproduction.XXXXXX")
repro_results="$repro_root/results"

.venv/bin/python -m fuss_cert stage --docs docs --out "$repro_root/inputs" --provenance "$repro_results/provenance.json"
.venv/bin/python -m fuss_cert inspect --out "$repro_results/environment.json"
.venv/bin/python -m fuss_cert derive --out "$repro_results/derivations" --results "$repro_results"
.venv/bin/python -m fuss_cert source-check --package "$repro_root/inputs/package" --out "$repro_results/source"
.venv/bin/python -m fuss_cert smoke --config config.json --out "$repro_results/smoke"

.venv/bin/python - "$repro_results" <<'PY'
import json
from hashlib import sha256
from pathlib import Path
import sys
from fuss_cert.ledger import append_event, read_events
from fuss_cert.protocol import require_gate2

results = Path(sys.argv[1])
ledger = results / "ledger.jsonl"
paths = [results / name for name in ("environment.json", "provenance.json", "derivations/coefficients.json")]
if not all(path.is_file() for path in paths):
    raise SystemExit("Required Gate 1 evidence is missing")
config = Path("config.json").read_bytes()
checked = require_gate2(json.loads(config), sha256(config).hexdigest(), read_events(ledger))
append_event(ledger, event="gate", gate=1, phase="constructive", status="passed",
             reason="Provenance, environment and continuum derivation reviewed",
             evidence=[str(path) for path in paths])
append_event(ledger, event="gate", gate=2, phase="correctness", status="passed",
             reason="Supervised source comparison and exact smoke controls passed",
             evidence=[reference["path"] for reference in checked.values()])
PY

.venv/bin/python -m fuss_cert calibrate --config config.json --out "$repro_results/calibration"
.venv/bin/python - "$repro_results" <<'PY'
import json
from pathlib import Path
import sys
from fuss_cert.ledger import append_event

results = Path(sys.argv[1])
record_path = results / "calibration/calibration.json"
record = json.loads(record_path.read_text())
selection = record["selection"]
eligible = selection["status"] == "eligible"
append_event(results / "ledger.jsonl", event="gate", gate=3, phase="calibration",
             status="passed" if eligible else "stopped",
             reason=f"Calibration selected {selection['tier']} ({selection['status']})",
             evidence=[str(record_path)])
if not eligible:
    raise SystemExit("Calibration stopped. Replay the retained evidence and report without a lock.")
PY

.venv/bin/python -m fuss_cert inspect --out "$repro_results/environment-main.json"
.venv/bin/python -m fuss_cert freeze --config config.json --calibration "$repro_results/calibration" --out "$repro_root/protocol.lock.json"
.venv/bin/python -m fuss_cert run --protocol "$repro_root/protocol.lock.json" --phase main --out "$repro_results/locked"
.venv/bin/python -m fuss_cert run --protocol "$repro_root/protocol.lock.json" --phase stress --out "$repro_results/stress"
.venv/bin/python -m fuss_cert verify-all --results "$repro_results"
.venv/bin/python -m fuss_cert report --protocol "$repro_root/protocol.lock.json" --results "$repro_results" --out "$repro_root/REPORT.md"
```

If any stage stops, preserve the current ledger and run the two reporting commands against that results tree. Omit the protocol option for an unfrozen study. Resume a frozen phase with its existing lock and output directory. Selective tests use `.venv/bin/python -m unittest discover -s tests -p test_report.py -v` and the same command with `test_evidence.py`. The full suite uses `.venv/bin/python -m unittest discover -s tests -v`.

The source wrapper executes both archived scripts over their complete default ranges and compares their output fields. Its raw outputs include the files produced by these archive entry points, which can also be inspected separately.

```bash
.venv/bin/python "$repro_root/inputs/package/verify_catalan.py" --outdir "$repro_results/source-reference-core"
.venv/bin/python "$repro_root/inputs/package/verify_extensions.py" --outdir "$repro_results/source-reference-extensions"
```

[Source comparison](results/source/comparison.json) · [Smoke controls](results/smoke/controls.json) · [Calibration](results/calibration/calibration.json) · [Main manifest](results/locked/manifest.json) · [Stress manifest](results/stress/manifest.json)

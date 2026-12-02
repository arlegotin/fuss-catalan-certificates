# Fuss–Catalan shift certificates

This repository studies exact shifts for Fuss–Catalan convolution powers. The design specifies the mathematical claims, experiment gates, and resource limits. [Study design](docs/superpowers/specs/2026-12-02-fuss-catalan-certificates-design.md)

## Setup and provenance

Run from the repository root with native Python 3.12. The provenance, inspection, and early-report commands use the standard library.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m fuss_cert stage --docs docs --out inputs --provenance results/provenance.json
.venv/bin/python -m fuss_cert inspect --out results/environment.json
.venv/bin/python -m unittest discover -s tests -v
```

Staging checks both original SHA-256 digests, copies the PDF and ZIP byte-for-byte, and checks all 14 extracted files. It reuses identical staged files. Use the archived scripts with explicit separate output directories during source reproduction.

The target inspection records the native environment, dependency versions, process and disk measurements, and errors for unavailable observations. An inspection obtained with host access can be attached with `inspect --host-record PATH`. The current process still needs its own measurements for timing claims.

The initial commands record their elapsed time and limits in `results/ledger.jsonl`. The parent samples process-group RSS and project disk growth at 100 ms intervals. On macOS, the primary child's `ru_maxrss` is reported in bytes. Short group peaks may occur between samples.

Generate an early report from the ledger at any gate. The early report has a 256 KiB output allowance so it remains available after the experimental disk limit is reached.

```bash
.venv/bin/python -m fuss_cert report --results results --out REPORT.md
```

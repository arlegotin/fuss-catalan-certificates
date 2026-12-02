"""Stage the immutable inputs used by the study."""

import csv
from decimal import Decimal, InvalidOperation
import hashlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from .artifacts import write_json


ARCHIVE = "catalan_research_reproducibility.zip"
ATTACHMENT_HASHES = {
    "catalan_transport_note.pdf": "c9446d405a533fd8880632a2b6601c5275124d7ec68d15a61e2ea196f4ce2f22",
    ARCHIVE: "16274c24f4585e9fdb161aaf04b389e12bcfa9251f4ca03045ca71ce458a7069",
}
PACKAGE_MEMBERS = frozenset({
    "README.txt",
    "catalan_transport_note.tex",
    "fuss_poisson_appendix.tex",
    "verify_catalan.py",
    "verification_results.json",
    "verification_summary.txt",
    "catalan_tail_scan.csv",
    "verify_extensions.py",
    "extension_results.json",
    "make_figures.py",
    "catalan_order.pdf",
    "catalan_order.png",
    "scaling_limit.pdf",
    "scaling_limit.png",
})


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify(path: Path, data: bytes, expected: str) -> None:
    observed = _sha256(data)
    if observed != expected:
        raise ValueError(f"{path}: SHA-256 expected {expected}, observed {observed}")


def _verify_existing(path: Path, expected: str) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path}: staged path must be a regular file")
    _verify(path, path.read_bytes(), expected)


def _publish(path: Path, data: bytes, expected: str) -> None:
    if path.exists() or path.is_symlink():
        _verify_existing(path, expected)
        return
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as temporary:
        temporary.write(data)
        temporary.close()
        try:
            path.hardlink_to(temporary.name)
        except FileExistsError:
            pass
    _verify_existing(path, expected)


def stage_inputs(docs: Path, inputs: Path) -> dict:
    """Verify the originals, stage exact copies and return their provenance."""
    attachments = {}
    for name, expected in ATTACHMENT_HASHES.items():
        path = docs / name
        attachments[name] = path.read_bytes()
        _verify(path, attachments[name], expected)

    with ZipFile(BytesIO(attachments[ARCHIVE])) as archive:
        names = archive.namelist()
        if len(names) != len(PACKAGE_MEMBERS) or set(names) != PACKAGE_MEMBERS:
            raise ValueError(f"{docs / ARCHIVE}: unexpected archive member inventory {names!r}")
        members = {name: archive.read(name) for name in sorted(PACKAGE_MEMBERS)}

    package = inputs / "package"
    for directory in (inputs, package):
        if directory.is_symlink():
            raise ValueError(f"{directory}: staged directory must not be a symbolic link")
        directory.mkdir(parents=True, exist_ok=True)
    for name, data in attachments.items():
        _publish(inputs / name, data, ATTACHMENT_HASHES[name])

    member_records = {}
    for name, data in members.items():
        path = package / name
        expected = _sha256(data)
        _publish(path, data, expected)
        member_records[name] = {"path": str(path), "sha256": expected, "size_bytes": len(data)}

    return {
        "schema_version": 1,
        "package_source_date": "2026-10-31",
        "attachments": {
            name: {
                "original": str(docs / name),
                "path": str(inputs / name),
                "sha256": ATTACHMENT_HASHES[name],
                "size_bytes": len(data),
            }
            for name, data in attachments.items()
        },
        "members": member_records,
    }


SOURCE_COMPARISON = "comparison.json"
_SOURCE_OUTPUTS = {
    "core": ("verify_catalan.py", (
        "verification_results.json", "catalan_tail_scan.csv", "verification_summary.txt",
    )),
    "extensions": ("verify_extensions.py", ("extension_results.json",)),
}
_CORE_BINARY_FLOAT_DISPLAYS = frozenset({
    "upper_bound_divided_by_exact_mass", "sum_to_K_minus_one",
    "analytic_geometric_remainder_bound_evaluated_as_float", "tail_multiplier_float",
    "log10_tail_S1", "log10_tail_S9", "tail_ratio_S9_to_S1", "boundary_shift",
    "largest_observed_tail_ratio",
})
_EXTENSION_BINARY_FLOAT_DISPLAYS = frozenset({
    "real_shift_threshold", "largest_tail_ratio_at_shift_b", "tail_ratio",
    "log10_reference_tail", "uniform_mean_bound", "L1_error_on_indices_0_to_80", "mean",
})
_CSV_BINARY_FLOAT_DISPLAYS = frozenset({
    "log10_tail_S1", "log10_tail_S9", "tail_ratio_S9_to_S1",
    "log10_tail_S10", "tail_ratio_S10_to_S1",
})


def require_source_assertions(optimize: int, environment: str) -> None:
    if optimize or environment:
        raise ValueError("the original scripts require assertions enabled and PYTHONOPTIMIZE unset or empty")


def _source_fields(name: str, data: bytes) -> dict:
    text = data.decode("utf-8")
    fields = {}

    def add(path, value, floating=False, kind="value"):
        fields[path] = (value, floating, kind)

    if name.endswith(".json"):
        displays = (_CORE_BINARY_FLOAT_DISPLAYS if name == "verification_results.json"
                    else _EXTENSION_BINARY_FLOAT_DISPLAYS)

        def visit(value, path):
            if isinstance(value, dict):
                add(path, None, kind="object")
                for key, child in value.items():
                    visit(child, (*path, key))
            elif isinstance(value, list):
                add(path, len(value), kind="array")
                for index, child in enumerate(value):
                    visit(child, (*path, index))
            else:
                add(path, value, type(value) is Decimal and bool(path) and path[-1] in displays)

        def exact_object(pairs):
            result = dict(pairs)
            if len(result) != len(pairs):
                raise ValueError("duplicate key in source JSON")
            return result

        def invalid_number(token):
            raise ValueError(f"nonfinite source JSON number {token}")

        visit(json.loads(text, parse_float=Decimal, parse_constant=invalid_number,
                         object_pairs_hook=exact_object), ())
    elif name.endswith(".csv"):
        rows = csv.reader(StringIO(text, newline=""), strict=True)
        header = next(rows, [])
        add(("header",), header)
        if not header or len(set(header)) != len(header):
            raise ValueError("missing or duplicate CSV columns")
        for number, row in enumerate(rows, start=1):
            if len(row) != len(header):
                raise ValueError(f"CSV row {number} has {len(row)} cells, expected {len(header)}")
            for column, cell in zip(header, row):
                add((number, column), cell, column in _CSV_BINARY_FLOAT_DISPLAYS and _finite_decimal(cell))
    else:
        for number, line in enumerate(text.splitlines(), start=1):
            label, _, value = line.partition(" = ")
            add((number,), line, label == "Tail ratio" and _finite_decimal(value))
    return fields


def _finite_decimal(cell: str) -> bool:
    try:
        return bool(cell) and Decimal(cell).is_finite()
    except InvalidOperation:
        return False


def compare_source_file(archived: Path, observed: Path) -> dict:
    """Compare every field, including schema and row order, and describe byte changes."""
    original, reproduced = archived.read_bytes(), observed.read_bytes()
    record = {
        "archived_sha256": _sha256(original),
        "reproduced_sha256": _sha256(reproduced),
        "archived_size_bytes": len(original),
        "reproduced_size_bytes": len(reproduced),
        "byte_equal": original == reproduced,
        "differences": [],
    }
    try:
        expected = _source_fields(archived.name, original)
        actual = _source_fields(archived.name, reproduced)
    except (ValueError, csv.Error) as error:
        return dict(record, exact_match=False, parse_error=str(error))
    differences = record["differences"]
    for field in dict.fromkeys((*expected, *actual)):
        old, old_float, old_kind = expected.get(field, (None, False, "missing"))
        new, new_float, new_kind = actual.get(field, (None, False, "missing"))
        if old_kind == new_kind and type(old) is type(new) and old == new:
            continue
        floating = old_float and new_float
        if floating and isinstance(old, Decimal):
            floating = old.is_finite() and new.is_finite()
        differences.append({
            "field": list(field),
            "classification": "floating_display" if floating else "exact_field",
            "diagnosis": (
                "binary floating-point output or formatting changed"
                if floating else "archived field is changed, absent, or additional"
            ),
            "archived_present": field in expected,
            "reproduced_present": field in actual,
            "archived_kind": old_kind,
            "reproduced_kind": new_kind,
            "archived": str(old) if isinstance(old, Decimal) else old,
            "reproduced": str(new) if isinstance(new, Decimal) else new,
        })
    return dict(
        record, fields_compared=len(expected.keys() | actual.keys()),
        exact_match=all(item["classification"] == "floating_display" for item in differences),
        byte_diagnosis=(
            "identical" if record["byte_equal"] else
            "different bytes and reconstructed fields" if differences else
            "same fields with different byte representation"
        ),
    )


def source_check(package: Path, out: Path) -> dict:
    """Run the intact scripts with their complete default ranges."""
    require_source_assertions(sys.flags.optimize, os.environ.get("PYTHONOPTIMIZE", ""))
    package = package.resolve()
    out = out.resolve()
    if out.is_relative_to(package):
        raise ValueError("source reproduction output must be outside the original package")
    archive_path = package.parent / ARCHIVE
    archive_bytes = archive_path.read_bytes()
    _verify(archive_path, archive_bytes, ATTACHMENT_HASHES[ARCHIVE])
    with ZipFile(BytesIO(archive_bytes)) as archive:
        for script, filenames in _SOURCE_OUTPUTS.values():
            for name in (script, *filenames):
                _verify_existing(package / name, _sha256(archive.read(name)))
    # Require fresh script output directories so a failed run cannot overwrite the evidence.
    for group in _SOURCE_OUTPUTS:
        target = out / group
        if target.exists() or target.is_symlink():
            raise ValueError(f"{target}: source reproduction requires fresh output directories")

    report = {
        "schema_version": 1, "interpreter": sys.executable,
        "archive_sha256": _sha256(archive_bytes), "scripts": {}, "files": {},
    }
    for group, (script, filenames) in _SOURCE_OUTPUTS.items():
        target = out / group
        target.mkdir(parents=True)
        argv = [sys.executable, str(package / script), "--outdir", str(target)]
        stdout, stderr = target / "stdout.log", target / "stderr.log"
        with stdout.open("wb") as output, stderr.open("wb") as errors:
            result = subprocess.run(argv, stdout=output, stderr=errors, cwd=target, check=False)
        report["scripts"][script] = {
            "argv": argv, "script_sha256": _sha256((package / script).read_bytes()),
            "returncode": result.returncode, "stdout": str(stdout), "stderr": str(stderr),
        }
        for filename in filenames:
            original, reproduced = package / filename, target / filename
            try:
                comparison = compare_source_file(original, reproduced)
            except OSError as error:
                comparison = {"exact_match": False, "error": str(error)}
            report["files"][filename] = dict(
                comparison, archived_path=str(original), reproduced_path=str(reproduced),
            )
    report["exact_match"] = (all(script["returncode"] == 0 for script in report["scripts"].values())
                             and all(file["exact_match"] for file in report["files"].values()))
    write_json(out / SOURCE_COMPARISON, report)
    return report

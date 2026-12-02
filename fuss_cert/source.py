"""Stage the immutable inputs used by the study."""

import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile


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

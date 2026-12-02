import hashlib
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from fuss_cert.source import stage_inputs


DOCS = Path(__file__).resolve().parents[1] / "docs"
PDF = "catalan_transport_note.pdf"
ARCHIVE = "catalan_research_reproducibility.zip"
HASHES = {
    PDF: "c9446d405a533fd8880632a2b6601c5275124d7ec68d15a61e2ea196f4ce2f22",
    ARCHIVE: "16274c24f4585e9fdb161aaf04b389e12bcfa9251f4ca03045ca71ce458a7069",
}


class SourceTests(unittest.TestCase):
    def test_stages_both_originals_and_all_archive_member_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            inputs = Path(directory) / "inputs"
            record = stage_inputs(DOCS, inputs)
            for name, digest in HASHES.items():
                self.assertEqual(hashlib.sha256((inputs / name).read_bytes()).hexdigest(), digest)
                self.assertEqual(record["attachments"][name]["sha256"], digest)

            package = inputs / "package"
            with ZipFile(DOCS / ARCHIVE) as archive:
                self.assertEqual(len(record["members"]), 14)
                self.assertEqual(sorted(path.name for path in package.iterdir()), sorted(archive.namelist()))
                for name in archive.namelist():
                    self.assertEqual((package / name).read_bytes(), archive.read(name))
                    self.assertEqual(
                        record["members"][name]["sha256"],
                        hashlib.sha256(archive.read(name)).hexdigest(),
                    )

    def test_rerun_reuses_identical_staged_files(self):
        with tempfile.TemporaryDirectory() as directory:
            inputs = Path(directory) / "inputs"
            stage_inputs(DOCS, inputs)
            before = {path: path.stat().st_ino for path in inputs.rglob("*")}
            stage_inputs(DOCS, inputs)
            self.assertEqual(before, {path: path.stat().st_ino for path in inputs.rglob("*")})

    def test_changed_authoritative_attachment_reports_expected_and_observed_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            docs = base / "docs"
            docs.mkdir()
            (docs / PDF).write_bytes((DOCS / PDF).read_bytes())
            altered = b"changed ZIP"
            (docs / ARCHIVE).write_bytes(altered)
            inputs = base / "inputs"
            with self.assertRaises(ValueError) as raised:
                stage_inputs(docs, inputs)
            self.assertIn(ARCHIVE, str(raised.exception))
            self.assertIn(HASHES[ARCHIVE], str(raised.exception))
            self.assertIn(hashlib.sha256(altered).hexdigest(), str(raised.exception))
            self.assertFalse(inputs.exists())

    def test_changed_extracted_member_preserves_drift_and_reports_both_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            inputs = Path(directory) / "inputs"
            stage_inputs(DOCS, inputs)
            path = inputs / "package" / "README.txt"
            expected = hashlib.sha256(path.read_bytes()).hexdigest()
            altered = b"changed member"
            path.write_bytes(altered)
            with self.assertRaises(ValueError) as raised:
                stage_inputs(DOCS, inputs)
            self.assertIn(expected, str(raised.exception))
            self.assertIn(hashlib.sha256(altered).hexdigest(), str(raised.exception))
            self.assertEqual(path.read_bytes(), altered)

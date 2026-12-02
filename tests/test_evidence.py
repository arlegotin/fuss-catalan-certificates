from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

from fuss_cert.case import Case
from fuss_cert.ledger import append_event
from fuss_cert.verify import Verification


class ReplayTests(unittest.TestCase):
    def make_attempt(self, root, *, wrong_shift=False):
        case = Case(3, "1/10", "1/7", "1/2")
        route = "descartes_first"
        work = dict(case=case.to_record(), phase="calibration", route=route, execution_id="original")
        binding = dict(work, attempt_id="sample", config_sha256="config", protocol_sha256=None,
                       code_sha256="code")
        starts = {"work_key": work, "reserved_prefix_terms": 99,
                  **{key: binding[key] for key in ("attempt_id", "config_sha256", "protocol_sha256", "code_sha256")}}
        for field in ("phase",):
            starts[field] = work[field]
        bundle_path = root / "sample.json"
        starts["pending_certificate"] = str(bundle_path)
        requests = []
        refs = []
        checks = [Verification("certified_false_tail_limit"), Verification("certified_true_shape")]
        for shift, (check, sign) in enumerate(zip(checks, [1, -1], strict=True)):
            cert = dict(attempt="sample", route=route, status=check.status,
                        proof="tail_limit" if shift == 0 else "descartes", tail={"sign": sign})
            from fuss_cert.certify import _record
            cert["input"] = _record((*case.coordinates(), shift), route, "sample")["input"]
            if wrong_shift and shift == 1:
                cert["input"]["b"] = "0x2"
            request = {"certificate": cert, "shift": shift, "verification": {**asdict(check), "verified": True},
                       "producer_prefix_terms": 0, "verifier_prefix_terms": 0}
            requests.append(request)
            refs.append(self.write_ref(root / f"sample-b{shift}.json", cert, "probability", shift=shift))
        bundle = dict(case=case.to_record(), kind=case.kind, binding=binding, schema_version=1,
                      requests=requests, shifts=[0, 1], status="complete", usage=dict(
                          decisions=2, prefix_terms=0, shift_search_comparisons=2, peak_integer_bits=10,
                          peak_polynomial_coefficient_bits=10))
        bundle_ref = self.write_ref(bundle_path, bundle, "tuple")
        from fuss_cert.runner import Attempt, _request_summaries
        outcome = dict(status="complete", decisions=2, prefix_terms=0, evidence=[bundle_ref, *refs],
                       shifts=[0, 1], requests=_request_summaries(bundle), counterexample=False,
                       adjacent_status=checks[0].status, candidate_status=checks[1].status)
        return Attempt(starts, outcome), checks

    @staticmethod
    def write_ref(path, record, kind, **metadata):
        raw = json.dumps(record).encode()
        path.write_bytes(raw)
        return dict(path=str(path), sha256=sha256(raw).hexdigest(), kind=kind, **metadata)

    def test_replay_checks_exact_expected_input_and_rejects_later_file_change(self):
        from fuss_cert.evidence import Evidence, replay_attempt

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            attempt, checks = self.make_attempt(root)
            with patch("fuss_cert.evidence.verify_certificate", side_effect=checks) as checker:
                item = replay_attempt(Evidence(root, []), attempt, monotonic() + 30, 0)
                self.assertEqual(item["status"], "verified")
                self.assertEqual(item["decision"], {"shifts": [0, 1], "truth": True})
                self.assertEqual([call.args[1][-1] for call in checker.call_args_list], [0, 1])
                self.assertTrue(all(call.kwargs["expected_attempt"] == "sample" for call in checker.call_args_list))
            (root / "sample-b1.json").write_text("{}")
            with patch("fuss_cert.evidence.verify_certificate") as checker:
                item = replay_attempt(Evidence(root, []), attempt, monotonic() + 30, 0)
                self.assertEqual(item["status"], "invalid")
                self.assertIn("digest", item["reason"])
                checker.assert_not_called()

    def test_matching_hashes_do_not_substitute_for_case_binding(self):
        from fuss_cert.evidence import Evidence, replay_attempt

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            attempt, _ = self.make_attempt(root, wrong_shift=True)
            with patch("fuss_cert.evidence.verify_certificate") as checker:
                item = replay_attempt(Evidence(root, []), attempt, monotonic() + 30, 0)
                self.assertEqual(item["status"], "invalid")
                self.assertIn("binding", item["reason"])
                checker.assert_not_called()

    def test_early_gate_replay_is_available_without_a_lock(self):
        from fuss_cert.evidence import verify_all

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            append_event(root / "ledger.jsonl", event="gate", gate=1, status="stopped",
                         reason="review unavailable")
            result = verify_all(root, deadline=monotonic() + 30)
            self.assertEqual(result["status"], "inconclusive")
            self.assertEqual(result["decisions"], 0)
            self.assertEqual(result["prefix_terms"], 0)
            self.assertEqual(json.loads((root / "verification.json").read_text()), result)

    def test_shape_replay_uses_the_predeclared_fixed_shifts_without_probability(self):
        from fuss_cert.evidence import Evidence, replay_attempt
        from fuss_cert.runner import Attempt, _request_summaries
        from fuss_cert.shape import shape_input

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = Case(8, 250, "2/5", shifts=(1, 65536))
            route, identifier = "root_reference", "shape"
            work = dict(case=case.to_record(), phase="stress", route=route, execution_id="original")
            binding = dict(work, attempt_id=identifier, config_sha256="config", protocol_sha256="lock",
                           code_sha256="code")
            path = root / "shape.json"
            start = {"attempt_id": identifier, "work_key": work, "reserved_prefix_terms": 0,
                     "pending_certificate": str(path),
                     **{name: binding[name] for name in ("config_sha256", "protocol_sha256", "code_sha256")}}
            check = {"verified": True, "status": "certified_false_shape", "reason": None}
            requests, standalone = [], []
            for shift in case.shifts:
                cert = {"attempt": identifier, "route": route, "input": shape_input(*case.coordinates(), shift),
                        "status": check["status"], "proof": "root"}
                requests.append({"certificate": cert, "shift": shift, "verification": check,
                                 "producer_prefix_terms": 0, "verifier_prefix_terms": 0})
                standalone.append(self.write_ref(root / f"shape-b{shift}.json", cert, "shape_only", shift=shift))
            bundle = dict(case=case.to_record(), kind=case.kind, binding=binding, schema_version=1,
                          requests=requests, shifts=list(case.shifts), status="complete", usage=dict(
                              decisions=2, prefix_terms=0, shift_search_comparisons=0, peak_integer_bits=10,
                              peak_polynomial_coefficient_bits=10))
            outcome = dict(status="complete", decisions=2, prefix_terms=0,
                           evidence=[self.write_ref(path, bundle, "tuple"), *standalone],
                           shifts=list(case.shifts), requests=_request_summaries(bundle), counterexample=False)
            with patch("fuss_cert.evidence.verify_shape", return_value=check) as shape, patch(
                "fuss_cert.evidence.verify_certificate",
            ) as probability:
                result = replay_attempt(Evidence(root, []), Attempt(start, outcome), monotonic() + 10, 0)
                self.assertEqual(result["status"], "verified", result)
                self.assertEqual(result["decision"], {"shifts": [1, 65536],
                                                       "shape": ["certified_false_shape"] * 2})
                self.assertEqual([call.args[1] for call in shape.call_args_list],
                                 [(*case.coordinates(), b) for b in case.shifts])
                probability.assert_not_called()

# Fuss–Catalan certificate study

Last reached gate: **Gate 7**.
Gate 7 status: passed.
Gate note: Retained proofs independently replayed.

Both routes certified 144 of 144 scheduled original main cases at the tail-admissible candidate shift, with exact rejection at the adjacent lower shift.
The fully replayed original probability cases across calibration, main and stress yielded 0 verified finite counterexamples.

## Claim verdicts

| Claim | Verdict | Basis |
| --- | --- | --- |
| Degree-three real-shape theorem | supported | For d=3, 0<s≤5, t>s, 0<p<1/3 and integer b≥0, the shifted order holds exactly when L₃≤1. The least tail-admissible shift is the exact W∞ distance. |
| Source reproduction and exact controls | supported | Source reproduction replay verified the retained evidence. Smoke control replay verified the retained evidence. |
| Locked finite extension | supported | 120/120 outside-domain cases have matching verified routes. |
| Bounded stress | supported | 12/12 cases have matching verified routes. Group C checks ratio shape at fixed shifts without a probability input. |
| Paired route comparison | supported | The comparison requires observed cold times for matching independently replayed case and execution pairs in the locked main phase. |
| Universality and publication novelty | inconclusive | The finite rational matrix leaves general degrees, all real shapes outside the proved subdomain, and publication priority open. |

## Gate outcomes

| Gate | Status | Phase outcome |
| --- | --- | --- |
| 1 | passed |  |
| 2 | passed |  |
| 3 | passed |  |
| 4 | passed |  |
| 5 | passed | complete |
| 6 | passed | complete |
| 7 | passed |  |

## Retained source reproduction

| Archived output | Fields compared | Floating-display changes | Other differences | Bytes equal |
| --- | ---: | ---: | ---: | --- |
| catalan_tail_scan.csv | 24009 | 1234 | 0 | False |
| extension_results.json | 265 | 44 | 0 | False |
| verification_results.json | 601 | 8 | 0 | False |
| verification_summary.txt | 23 | 0 | 0 | True |

The retained source comparison recorded a pass for exact fields. The source wrapper recorded 1,286 binary floating-point display differences across both scripts.
Source reproduction replay verified the retained evidence.

## Retained smoke controls

Smoke control replay verified the retained evidence.
The retained smoke record reports the first remote-tail reversal at nonnegative-count threshold 616 and a separate short scan through 100.
The retained smoke record reports successful forced-prefix controls.

## Target and workload

- **Initial inspection** at 2026-12-02T21:31:23Z measured Apple M3 Max, arm64 Python 3.12.9, 36 GiB RAM. ProductName: macOS, ProductVersion: 26.7.1, BuildVersion: 25G241. Dependencies mpmath==1.3.0, sympy==1.14.0. Translation flag False. Load averages [23.7890625, 21.24658203125, 21.28076171875]. Now drawing from 'AC Power'. Note: No thermal warning level has been recorded.
  Largest listed CPU observations included mds_stores (140.5%), mds (57.6%), Python (43.8%), xprotectd (41.9%), Google Chrome Helper (Aperitif Renderer) (30.9%). Full process snapshot in `results/environment.json`.
- **Pre-main inspection** at 2026-12-02T21:49:35Z measured Apple M3 Max, arm64 Python 3.12.9, 36 GiB RAM. ProductName: macOS, ProductVersion: 26.7.1, BuildVersion: 25G241. Dependencies mpmath==1.3.0, sympy==1.14.0. Translation flag False. Load averages [27.271484375, 20.27783203125, 19.759765625]. Now drawing from 'AC Power'. Note: No thermal warning level has been recorded.
  Largest listed CPU observations included xprotectd (45.7%), Python (42.3%), mds (38.4%), mdworker_shared (38.1%), mdworker_shared (37.4%). Full process snapshot in `results/environment-main.json`.

The experiment used one fresh native worker at a time with exact Python integer and rational arithmetic and SymPy rational root algebra. Other processes were active on the Mac. These timing comparisons describe the observed loads and execution setup.

The continuum derivation uses the degree-three recurrence sign and mass normalization. Prior-art scope and the finite-instance construction are recorded with the proof.
[Proof](derivation.md) · [Prior-art scope](docs/blueprint.md#24-closest-prior-art-and-contribution-boundary)

The ledger records successful full unit-test discovery before freeze at 2026-12-02T21:24:44.367536+00:00.

## Calibration and scheduling

The selection was **full** (eligible). The scheduling estimate used three times each route's worst pilot cost per planned execution. The 16 ordinary pilots had 120 s ceilings and the separate load-0.99 probe had a 180 s ceiling.
- `descartes_first` used 16|9/1|3/8|99/100 at 1.302 s for projection. The load-0.99 pilot drove this route's maximum.
- `root_reference` used 16|9/1|3/8|99/100 at 2.030 s for projection. The load-0.99 pilot drove this route's maximum.
- The full projection was 1799.638 s. Failing limits were none.
- The reduced projection was 839.831 s. Failing limits were none.

## Locked scope

The full tier was frozen at commit `3393b58ea93dc7a4a264a3a515c65596c2287158`. The measured core stayed at SHA-256 `a5f72db7fe2a110426199c04453f8a667cb7af37952a145ffe534ccaed2d704f`. The two routes started from the same exact cases with fresh independent workers.

## Coverage and outcomes

| Phase | Base cases | Scheduled | Attempted executions | Repeats scheduled | Verified active | Exact disagreements | Decisions | Tuple s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| calibration (passed) | 17 | 34 | 34 | 0 | 34 | 0 | 68 | 18.792 |
| main (complete) | 144 | 360 | 360 | 72 | 360 | 0 | 720 | 202.696 |
| stress (complete) | 12 | 24 | 24 | 0 | 24 | 0 | 48 | 146.231 |

Each base case enters coverage once through its original executions. Repeated executions add timing observations. All attempts and their charges stay in the tables, including replacements and their superseded attempts.
- main outside had 120/120 matched independently verified base cases.
- main analytic_control had 24/24 matched independently verified base cases.
- stress B had 4/4 matched independently verified base cases.
- stress A had 4/4 matched independently verified base cases.
- stress C had 4/4 matched independently verified base cases.
- Recorded phase orchestration in addition to the tuple totals was main 33.745 s, stress 3.051 s.

### Exact-power workloads

- The degree-16 load-0.99 calibration probe used s=9/1, gap=3/8, load=99/100 and reached b=766.
  `descartes_first` took 1.302 s cold, including 0.778 s in shift search and 0.162 s in verification. Peak visible integer size was 1,325,003 bits.
  `root_reference` took 2.030 s cold, including 0.774 s in shift search and 0.488 s in verification. Peak visible integer size was 1,325,003 bits.
- The degree-16 small-gap Group B stress case used s=1/1000, gap=1/1000, load=9/10 and reached b=122.
  `descartes_first` took 48.341 s cold, including 30.813 s in shift search and 8.617 s in verification. Peak visible integer size was 13,898,796 bits.
  `root_reference` took 49.957 s cold, including 30.748 s in shift search and 9.268 s in verification. Peak visible integer size was 13,898,796 bits.
The high-load pilot drove the projection. The later small-gap case had a larger rational exponent denominator and lower load, and exact powering made its observed search materially slower.

Group C replayed 16 true one-trough decisions at the two fixed shifts. 16 had D(0)<0. 8 Descartes proofs had exactly one variation. These are ratio-shape evaluations without a probability.

## Paired timing

| Sample | Pairs | Descartes cold s median [range] | Root cold s median [range] | Root / Descartes median |
| --- | ---: | ---: | ---: | ---: |
| all originals | 144 | 0.3636 [0.3123, 0.4182] | 0.5824 [0.5170, 3.1775] | 1.542 |
| selected repeats | 36 | 0.4057 [0.3817, 0.4562] | 0.6230 [0.3963, 1.8456] | 1.499 |

Cold time includes worker launch, imports, computation, replay and teardown. Raw inner time includes the root child startup and import. Adjusted core subtracts observed root-child launch-to-SymPy-import time and retains subsequent isolation, communication and verification. Component totals and both RSS observations are in the tables. Group RSS was sampled every 100 ms and may miss brief peaks. Native wait4 RSS is the primary worker high-water observation in bytes on macOS.

Timed pairs require matching independently replayed results. Failed, invalidated and unmatched attempts retain their costs. Timings below 10 ms are flagged because the measurement protocol cannot support a precise speedup at that scale.
- All originals had 103 Descartes and 0 root raw inner times below 10 ms. Attempt failures were 0 and 0, with 0 and 0 unattempted.
- Selected repeats had 27 Descartes and 0 root raw inner times below 10 ms. Attempt failures were 0 and 0, with 0 and 0 unattempted.

| Sample | Metric | Pairs with metric | Descartes median s | Root median s |
| --- | --- | ---: | ---: | ---: |
| all originals | startup_seconds | 144 | 0.1217 | 0.1221 |
| all originals | inner_seconds | 144 | 0.0058 | 0.1829 |
| all originals | core_seconds | 144 | 0.0058 | 0.0383 |
| all originals | verification_seconds | 144 | 0.0030 | 0.0055 |
| selected repeats | startup_seconds | 36 | 0.1350 | 0.1353 |
| selected repeats | inner_seconds | 36 | 0.0053 | 0.1812 |
| selected repeats | core_seconds | 36 | 0.0053 | 0.0405 |
| selected repeats | verification_seconds | 36 | 0.0029 | 0.0054 |

## Offline verification

Gate 7 status is **passed**. Independent replay checked all certificates in 418 complete tuple attempts. The replay charged 0 new order decisions and 15 prefix terms. The verification watchdog had a 40-minute reserve.
The file table records 1306 verified digests and 0 file or binding errors.

The measured full-tier and stress coverage fit the observed budgets. The two near-boundary workloads above support exact-power cost as a local bottleneck. The study leaves wider or critical-limit cases open.

The next scientific step is to seek a parameter-uniform sign argument beyond the degree-three subdomain using the recorded one-trough certificates as finite guides.

## Tables

- [Coverage by degree, shape, load and domain](REPORT.tables/coverage.csv)
- [Every attempt and unattempted execution](REPORT.tables/attempts.csv)
- [Phase outcomes and charges](REPORT.tables/phases.csv)
- [Route status counts](REPORT.tables/route-status.csv)
- [Exact decision branches, roots and cutoffs](REPORT.tables/proof-branches.csv)
- [Route time components, bit growth and RSS](REPORT.tables/route-metrics.csv)
- [Paired medians and ranges by repeat stratum](REPORT.tables/paired-timings.csv)
- [Exact matched timing pairs](REPORT.tables/pairs.csv)
- [Claim verdicts](REPORT.tables/claims.csv)
- [File hashes and binding outcomes](REPORT.tables/files.csv)

## Evidence

- Ledger: `results/ledger.jsonl`
- `results/provenance.json`
- `results/derivations/coefficients.json`
- `results/environment.json`
- `derivation.md`
- `results/source/comparison.json`
- `results/smoke/controls.json`
- `results/smoke/controls-config.json`
- `results/calibration/calibration.json`
- `results/calibration/calibration.csv`
- `results/calibration/pilot-plan.json`
- `results/environment-main.json`
- `protocol.lock.json`
- `results/locked/manifest.json`
- `results/stress/manifest.json`
- `results/verification.json`

## Charges

These totals reflect the ledger before the current report render and its outcome.

| Measure | Total |
| --- | ---: |
| Experimental seconds charged | 591.934 |
| Reporting seconds charged | 88.999 |
| Route decisions charged | 1180 / 1200 |
| Prefix terms charged | 32600 / 200000 |

Tuple attempts charged 836 decisions, 0 prefix terms and 367.719 s.
The remaining ledger charges include correctness controls, development, setup and scheduler work.

## Reproduction

Run the documented commands from the repository root with native Python and pinned dependencies. Use the fresh output directories in the README for new measurements.
[Fresh-run commands](README.md#reproduce-in-fresh-output-directories)

To replay the retained study and regenerate the report without timing new cases, run

```bash
.venv/bin/python -m fuss_cert verify-all --results results
.venv/bin/python -m fuss_cert report --protocol protocol.lock.json --results results --out REPORT-replayed.md
```

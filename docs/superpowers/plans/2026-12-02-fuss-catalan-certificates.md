# Fuss–Catalan Certificates Implementation Plan

> **For agentic workers:** Use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to implement this plan task by task. Steps use checkboxes. Keep a single experimental CPU worker on the target Mac.

**Goal:** Determine whether the exact necessary shift suffices on the predeclared rational cases, independently replay the proposed degree-three proof, and publish the evidence for whichever gates the study reaches.

**Architecture:** One Python package produces certificates, a separate entry point verifies their mathematical content, and a local parent process accounts for every attempted job. Both timed routes use the same end-to-end pipeline. The root reference disables one shortcut.

**Tech stack:** Native Python 3.11+ in a local venv, standard library, `sympy==1.14.0`, `mpmath==1.3.0`. Use the installed native Python 3.12.9 on this Mac.

**Spec:** [Certified shifts for Fuss–Catalan convolution powers](../specs/2026-12-02-fuss-catalan-certificates-design.md). The [blueprint](../../blueprint.md) supplies numbered identities, expected coefficients, source citations and the frozen input grids. Read both before executing.

## Global constraints

- Study ID `fuss_real_gap_2026_10_31`. One local CPU worker. Exact rational or integer decisions. Keep floating illustrations, descriptive timings and exact evidence distinguishable.
- Stage allocations in minutes: 15 constructive, 20 correctness, 10 calibration, 15 freeze, 100 main, 20 stress, 20 repairs, 40 diagnosis/report. Total experimental time ≤240 min. Stop launching research jobs after 200 min. Total effort target 6–10 h, hard stop 12 h, final hour for reporting. Include earlier planning effort in that account.
- At least 4 GiB free before starting, ≤2 GiB new project files. Worker RSS ≤min(4 GiB, 20% observed physical RAM). Recheck the device. Main and ordinary pilot tuple/route ≤120 s, calibration stress and final stress ≤180 s, root isolation ≤45 s inside the tuple deadline. Charge search, both shifts, verification, startup and all fallbacks.
- Main degree ≤16. Primitive coefficients ≤65,536 bits. Exact intermediates ≤20,000,000 bits. Shift ≤1,000,000 with ≤64 exact search comparisons. Prefix endpoint `K+b≤10,000`, total generated prefix terms ≤200,000. At most 1,200 route decisions in the actual ledger including controls, repeats and repairs.
- Use only pilot data for at most two representation/tuning changes. At most two bounded repair cycles consuming ≤20 experimental minutes in aggregate, including any install repair. Keep superseded attempts. One affected confirmation rerun at most when capacity permits. Check available time, calls, terms and disk before each launch.
- For each implementation slice, run its focused failing test, implement it, run the focused test again and commit the slice. The execution checkboxes describe future work. Collect experimental evidence once and reuse it wherever the protocol allows.

## Review focus

| Failure likely to change the result | Test that must catch it |
|---|---|
| An equality rounded upward changes the minimal integer shift. | Task 3 compares both probability perturbations and exact equality, including `b=0`. |
| A genuine root at 0, an even root or an omitted far-right root changes a sign chart. | Task 5 checks point roots, parity and half-line completeness against corrupted charts. |
| An inclusive CDF or a missing shifted initialization term hides a remote violation. | Tasks 4 and 6 check `K=1`, both cutoff neighbors and the exact signs at 615/616. |
| A self-consistent certificate is attached to the wrong frozen case. | Task 4 changes the input while keeping a plausible sign and checks external case binding. |
| A killed or restarted worker buys extra budget or makes a failure vanish. | Tasks 7 and 9 interrupt work between reservation and completion, then reconstruct totals and missing coverage from disk. |

## Files and ownership

| Paths to create during execution | Responsibility |
|---|---|
| `README.md`, `requirements.txt`, `inputs/`, `config.json` | Reproduction commands, pins, unchanged source copies and extraction, predeclared parameters and ceilings. Keep original input names as found in `docs/`. |
| `fuss_cert/__init__.py`, `__main__.py`, `source.py`, `derivations.py`, `derivation.md` | Thin CLI, source/hash comparisons and symbolic replay. All short module filenames here are relative to `fuss_cert/`. |
| `law.py`, `polynomial.py`, `certify.py` | Exact law and shifts, polynomial and shape certificates, evidence records and prefix decisions. |
| `verify.py`, `sturm.py` | Independent arithmetic and rational root checking. Neither imports the producer's decision, polynomial expansion or prefix helpers. |
| `run.py`, `report.py` | Target inspection, worker and ledger, case generation and freeze, deterministic evidence aggregation. |
| `tests/test_{source,derivations,law,certify,roots,controls,runner,protocol,report}.py` | Focused tests named below. Use standard-library `unittest` and temporary directories. |
| `protocol.lock.json`, `results/{source,derivations,smoke,calibration,locked,stress}/`, `results/environment.json`, `results/ledger.jsonl`, `REPORT.md` | Generated evidence at reached stages, including per-attempt stderr, raw records, replayable certificates, coverage CSVs and integrity manifest. |

## Task 1 · Establish provenance and open the budget ledger (Gate 1)

**Interfaces.** `inspect_target(out: Path) -> dict` in `run.py`; a versioned append-only `results/ledger.jsonl` with elapsed time, decisions and prefix terms charged per event. `source.py` owns the expected hashes and the exact member inventory. This slice also provides a minimal early-stop mode, `report --results results --out REPORT.md`, that identifies the last gate, evidence paths and blocker even if there is no lock.

- [ ] In `test_source.py` check both SHA-256 values against the spec and compare all 14 extracted member byte streams to the archive. A changed input must be reported with both hashes. In `test_report.py` give the early report a Gate 1 stop and no lock. Assert it names Gate 1 and the supplied reason.
- [ ] Carry forward the planning time and start the experimental ledger before running setup or checks. Record manual invocations until the runner takes over. Run focused tests with `python3.12 -m unittest discover -s tests -p test_source.py -v` and likewise for `test_report.py`. Expect missing behavior on first run. Write `requirements.txt`, create a venv with `python3.12 -m venv .venv`, then run `.venv/bin/python -m pip install -r requirements.txt`. Charge any repair. Leave stdlib-only commands usable if pins are unavailable.
- [ ] Copy the PDF/ZIP byte-for-byte from `docs/` to `inputs/`. Extract into `inputs/package/` and verify bytes; on rerun reuse identical inputs. Record source versions and provenance. Do not execute archive scripts in-place with their default output directories.
- [ ] Implement `inspect` and early `report` in the thin dispatcher. Provide a small parent process for current-stage commands to record elapsed time and enforce the available deadline, RSS and disk limits from the first experiment. Reuse it for Task 7. Capture `sw_vers`, `uname -m`, actual chip/RAM, translation, power, active heavy workload, disk, Python build, clock resolution and `pip freeze`. Record unavailable fields and their errors. Missing target access blocks its timing claims while exact work can continue.
- [ ] Run `.venv/bin/python -m fuss_cert inspect --out results/environment.json` and the focused tests again. Expect valid measurements, recomputed limits, stored original hashes and green tests. Commit the provenance and early-report slice.

## Task 2 · Replay the continuum proof before building the solver (Gate 1)

**Interfaces.** `derivations.py: derive(out: Path) -> dict` produces machine-checkable coefficient tables. `derive --out results/derivations` and `derivation.md` together carry the proof.

- [ ] In `test_derivations.py`, reconstruct the polynomials from the recurrence factors and compare **all coefficients** to (12) and (13). Assert `c4==162`, `c0(5)==0`, and the shifted ratio step is `23/24` at `(3,6,13/2,1)`. Check the top two cancellations and raw (10) across the fixture degrees, including `b=0`. Run the failing focused file.
- [ ] Implement exact polynomial arithmetic for derivative and consecutive-difference numerators. Sparse integer coefficient maps in the two indeterminates suffice without SymPy. Verify the general leading term on paper via the first two corrections of the factor products or the expansion in §3.3; finite identity checks alone establish only their tested degrees.
- [ ] Write the proof from normalization and positive recurrences through shape monotonicity, index monotonicity for `0<s≤5`, tail necessity and the common-quantile step. Show the inequalities bounding `c₁,c₂,c₃`, the endpoint, the adverse example, and the finite-prefix/suffix correctness argument for rational inputs.
- [ ] Run `.venv/bin/python -m fuss_cert derive --out results/derivations` and the focused tests. Expect coefficientwise zero residuals and a derivation a reader can follow without the code. Review the inference separately from the expansion. Commit this independently deliverable result. Record any contradiction before proceeding to dependent work.

## Task 3 · Decide the tail threshold with exact arithmetic (Gate 2)

**Interfaces.** In `law.py`, `coefficient(d,u,k) -> Fraction` implements (3), `recurrence(d,u,k) -> Fraction` returns `P_u(k)/Q_u(k)`, `tail_compare(d,s,t,p,b,budget) -> int` returns −1, 0, +1 for `E−1`, and `find_tail_shift(d,s,t,p,budget) -> ShiftBracket` returns the adjacent shifts plus exact factored endpoint evidence. Inputs inside the package use `Fraction`. A shared budget carries limits, counters and an absolute deadline.

- [ ] In `test_law.py` use the exact degree, shape, index and convolution grids in §6.1(1). Start at coefficient one, multiply by successive recurrence ratios, and match the direct product through 12. Check positivity and convolution element by element.
- [ ] Assert the tail signs at `d=3,s=11664/54797,t=78125/109594,b=1` for `p=1/25 + j/10^12`, `j=−1,0,1`, are exactly `[-1,0,1]`. At equality assert `(H,q)=(36/25,3888/15625)`, bracket `(0,1)` and lower sign +1. Reject floats, noninteger degree, noninteger/negative shift, nonpositive shape and both invalid probability endpoints. Run the failing file.
- [ ] Implement parsing, domain validation, products and (15). Double, clamp to `max_shift` and bisect with exact endpoint caching within the worker. Before raising or multiplying integers, guard the sum of numerator/denominator bit estimates on **each** cross-product side. Exercise a cap hit with small injected limits and the case where the legal maximum is reached between successive powers of two.
- [ ] Rerun `.venv/bin/python -m unittest discover -s tests -p test_law.py -v`. Expect exact comparisons and an explicit resource outcome on a cap hit. Commit the arithmetic slice.

The equality regression can exercise the public comparator directly with a fresh test budget for each call.

~~~python
def test_tail_sign_on_either_side_of_equality(self):
    s = Fraction(11664, 54797)
    t = Fraction(78125, 109594)
    p = Fraction(1, 25)
    step = Fraction(1, 10**12)
    signs = [
        tail_compare(3, s, t, p + j * step, 1, self.fresh_budget())
        for j in (-1, 0, 1)
    ]
    self.assertEqual(signs, [-1, 0, 1])
~~~

## Task 4 · Produce and independently replay sign and prefix certificates (Gate 2)

**Interfaces.** `polynomial.py: ratio_polynomial(d,s,t,b) -> tuple[int,...]`, `variations(coeffs) -> int`, `dyadic_cutoff(coeffs,budget) -> int`. `certify.py: decide(d,s,t,p,b,route,budget) -> Record`. A test-only forced-prefix entry exercises fallback without changing either benchmark route. `verify.py: verify_certificate(record, expected_case=None) -> Verification` recomputes the conclusion; the study passes the external expected case and shift. The public `distance(d,u,v,p,route,budget) -> DistanceResult` wrapper returns zero on valid equal shapes, orders other shapes symmetrically and returns a nonzero distance only with both endpoint proofs. A verified failure at the candidate shift returns the witness and leaves the distance undetermined.

- [ ] In `test_certify.py` compare the three exact primitive vectors in §6.1 and the unnormalized binary quadratic coefficient-by-coefficient. Include initial and interior zeros when testing sign variations. Assert `variations((-244647,-81830,-4891,705,63))==1`. Run the failing focused file.
- [ ] Implement linear-factor convolution in ascending powers. Validate the raw degree and (10) before scaling. Clear denominators by a positive factor and divide by a positive gcd. Add exact tail rejection, Descartes acceptance and the bounded dyadic-cutoff route (16) with streamed (17). Allocate new status values only from the spec's list. Provide exact field serialization, including signed hex integers and deterministic prefix replay.
- [ ] Independently reconstruct the raw polynomial in `verify.py` from the defining scalar products at `2d+1` distinct integers. Recover the polynomial by interpolation, check the raw leading term and primitive coefficients. Recompute the exact tail inequality, suffix proof and prefix with separate arithmetic. For a finite violation recompute its CDF by the tiny product oracle when affordable; otherwise use an independently written recurrence and disclose it.
- [ ] Force prefix checking on `(d,s,t,p,b)=(2,9,10,1/16,1)`, and on the equality fixture if within budget. Check `U(0)=0`, `U(1)=1`, `k=K−1` evaluated, `k=K` covered by suffix, and an empty-prefix case. Compare against direct sums. Exercise limit hits, equal/swapped shapes and invalid probabilities even for equal shapes.
- [ ] Mutate an input, a coefficient, a finite inequality operand and a cutoff in separate test copies. Bind to the expected input, recompute each proof and require invalidation. Include the archived rare-tail sign as a **finite witness checking fixture** with its real tail-test result; it cannot be counted as a conjecture counterexample. Rerun the focused file; expect successful replay only for authentic evidence. Commit this dependency-free certificate slice.

## Task 5 · Qualify the root reference and ablation (Gate 2)

**Interfaces.** `polynomial.py: root_chart(coeffs,budget) -> RootChart` produces rational isolators, multiplicities and signs. `sturm.py: verify_chart(coeffs,chart) -> bool` is implemented with exact rational polynomial division, gcd, square-free factors and Sturm variation counts. Both routes use Task 4's verifier and decision records.

- [ ] Create `test_roots.py`. For `x(x−1)`, expect a recorded origin and one positive simple root. For `(x−2)²`, expect one double root and positive signs on both sides. For `x²+1`, expect no real roots. For `(x−1)(x−2)(x−3)`, expect alternating signs and failed one-trough classification. Exercise an irrational positive root with `x²−2` so interval checking cannot pass using point roots alone. Run the failing file.
- [ ] Use SymPy's exact polynomial domain and `Poly.intervals`. Separate zero, point roots and open intervals; refine to establish ordered, disjoint, strictly positive nonpoint isolators. Check signs using rational samples on the whole half-line. Attach either a valid chart, a resource outcome, or a request for the shared prefix fallback.
- [ ] In the checker, strip the origin explicitly, count positive roots over `(0,+∞)` independently, verify counts and multiplicities for each isolator and check signs in the gaps. Verify rational point multiplicity by exact division. Tamper with the last root, one multiplicity, a sign and an interval endpoint. Expect rejection for each. Check a root-derived cutoff strictly beyond the final root with a positive last ray.
- [ ] Connect `root_reference` to the same tail precheck and fallback as `descartes_first`. Force a root timeout and show that the dyadic fallback uses only the remaining tuple time; an `E>1` decision invokes no root routine. If the root dependency/checker is unavailable, exercise the unaffected pure-Python path and mark the paired experiment blocked.
- [ ] Rerun `.venv/bin/python -m unittest discover -s tests -p test_roots.py -v`. Expect exact chart replay and agreement on the Task 4 fixtures. Commit the verified root route before any matched calibration.

## Task 6 · Reproduce the attachments and adverse controls (Gate 2)

**Interfaces.** `source-check --package inputs/package --out results/source` writes separate outputs and a fieldwise comparison. `smoke --config config.json --out results/smoke` runs only the §6 controls and writes expected, observed and independently verified results.

- [ ] In `test_controls.py` assert the binary controls use `s=3/2,gap=2/5,dp∈{1/10,1/3,2/3,9/10}`; the integer-gap controls use `d∈{3,4,8,16},s=7/3,gap=2,dp=1/2`. For each check both adjacent shifts against the source theorem. Reuse earlier fixture tests and record which branches the smoke run actually reached. Running the new test before wiring the controls should fail.
- [ ] Implement `source-check` with the current venv interpreter, using each original script's `--outdir` into `core/` and `extensions/`. Reject interpreter optimization or any nonempty `PYTHONOPTIMIZE`. Compare both JSONs, the CSV and summary with the archived versions. Record hashes/byte differences, classify exact values versus floating displays, and diagnose every discrepancy. Platform floating displays can be reported separately after checking the exact fields.
- [ ] Rebuild the first violation for `(2,1,9,1/8,8)` using exact CDF differences. Verify all earlier signs, specifically `k=615` negative and `616` positive (centered threshold 615). A separate scan ending at 100 reports only prefix coverage. Guard against the source CLI's minimum `--max-k 616` by implementing that short scan in the new control. The all-threshold solver returns `certified_false_tail_limit`.
- [ ] Add both ratio counterexamples, `9/8 → 13/16` in the binary case and `23/24` in the ternary case. For the source's compound-Poisson example, check `J(2)<15`, `exp(0.014)/2<1` via a rigorous scalar bound, and the strict finite tail comparison via `0.0018>0.001`. Record it as an out-of-family logic control.
- [ ] Run the following separately, charging time and actual calls. Require the exact checks to pass, inspect source differences and record a Gate 2 decision. Commit the controls and reproduction instructions.

~~~sh
.venv/bin/python -m fuss_cert source-check --package inputs/package --out results/source
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m fuss_cert smoke --config config.json --out results/smoke
~~~

## Task 7 · Enforce the worker and ledger contract (before Gate 3)

**Interfaces.** `run.py: run_tuple(case,route,limits,ledger) -> Attempt`. One fresh route execution does its own shift search, both decisions and independent replay. The parent owns deadlines, persistent budget reservations and result publication. Wire the minimal ledger from Task 1 into this runner.

- [ ] In `test_runner.py` use tiny injected limits and a disposable worker. Simulate root timeout with fallback, worker death, parent restart after reservation, exhausted decision/term budget, and a second invocation of an already completed tuple. Assert monotone charges, preserved stderr, one final outcome per attempt and no relaunch of completed work. Run the failing file.
- [ ] Implement a parent watchdog with an absolute tuple deadline and one active arithmetic process. If isolating roots in a killable child, suspend arithmetic in the worker while it waits, monitor the process tree, and reap it before fallback. Poll RSS at 100 ms, document overshoot, and record macOS `ru_maxrss` bytes. Capture inner component and cold parent timings with monotonic clocks, including verification and worker startup/imports.
- [ ] Reserve calls and prefix allowances durably before consumption; periodically checkpoint elapsed time and spent terms. Use atomic publication for individual certificate files and append attempts/outcomes to the durable ledger. Reconcile interrupted reservations conservatively. Save exact parameters, phase, shifts, unique IDs, route, code/config/lock digests, timestamps, cold/inner/components, RSS/units, bit maxima, degree, variations, root/prefix stats, status/reason, verifier outcome, evidence path/hash and cumulative charges. Missing observations have an explicit reason.
- [ ] Check that restarting under a different lock/code digest cannot silently reuse old results. Rehearse a shared-core invalidation with synthetic attempts, preserving history and charging a possible rerun only once. Rerun the focused file, check caps through the ordinary subprocess entry point, then commit the runner.

## Task 8 · Calibrate and select the affordable tier (Gate 3)

**Interfaces.** `run.py: cases(config,tier) -> list[Case]`, `canonical(case) -> str`, `select_repeats(cases) -> list[Case]`, `project(calibration,n) -> seconds`. The tier selector returns full, reduced, or a recorded stop. Config contains all grids, controls, limits and stage allocations from §§6–10.

- [ ] In `test_protocol.py` assert full/reduced unique counts 144/48, embedded counts 24/6, pilot count 16+1, 12 repeat strata, 12 distinct stress cases. Example canonical string: `3|25/1|1/7|1/10`. For each stratum check the selected tuple has minimum (SHA-256, canonical string). Assert 576 original full decisions plus 144 extra repeats and 836 scheduled total before other controls. Run the failing file.
- [ ] With synthetic cold maxima `(5,5)` seconds expect full projection 5,400 s; `(8,8)` yields 8,640 s for full and 4,032 s for reduced. Inject an unresolved 120 s calibration and ensure neither tier fits. Inject invalid verification and ensure the tier selector blocks paired confirmation. Test the final calibration tuple drives the maximum when it is slowest.
- [ ] Implement serial `calibrate`, both routes from each exact input. Save calibration CSV, certificates, peak memory/bits, cost per component and actual branch or estimated cutoff. Apply 120 s to the 16 ordinary pilots. Class the extra 0.99-load tuple as calibration stress with the 180 s stress ceiling and use its applicable ceiling if unresolved. Check this distinction in the projected totals. Collect original pilot agreement without a second calibration pass. Run the focused tests and commit the calibration code before collecting retained measurements.
- [ ] Run `.venv/bin/python -m fuss_cert calibrate --config config.json --out results/calibration`. Inspect the two maxima, projected costs including repeats, available memory/disk/time, and any disagreements. A verified finite violation at a tail-admissible shift goes to Task 10. A missing calibration due to a stopped stage cannot supply an optimistic zero.
- [ ] Save both projections and the tier decision. If neither tier qualifies, proceed to Task 10 with the pilot measurements and the exact allocation that prevented confirmation.

## Task 9 · Freeze the protocol, run the matrix and bounded stress (Gates 4–6)

**Interfaces.** `run --protocol protocol.lock.json --phase main|stress --out DIR` reads an immutable lock and resumes from the ledger. Stress C records shape-only certificates for its two shifts per route.

- [ ] Extend `test_runner.py` with a temporary synthetic lock. Check alternating route order by sorted case index, one original and exactly three additional executions per selected route, no cross-route reuse of search data, both shifts charged, and a stopped manifest that still lists unattempted cases. Run the failing tests before implementing scheduling.
- [ ] Exercise the early-stop paths with synthetic verified/invalid witness records. Only a verified finite reversal with admissible tail discharges the scientific counterexample condition. Invalidate contradictions between independent decisions pending diagnosis. Stress must refuse after decisive falsification, a failed correctness gate, a main phase that has yet to finish or a threatened reserve. A completed schedule may contain unresolved cases. Preserve all attempted and missing work.
- [ ] Implement phase scheduling, matched case IDs, corruption checks, reserve enforcement and safe resume. Repeat timing order deterministically and save cold total, inner total and components per attempt. Finish the focused tests and commit the scheduler **before** timing it. Use the same measured tuple worker and check its digest against calibration. A change to measured code invokes the shared repair/invalidation rules before freeze.
- [ ] Run `.venv/bin/python -m fuss_cert freeze --config config.json --calibration results/calibration --out protocol.lock.json`. Require valid Gates 2–4 and write the lock with exclusive creation. Store expanded active tuples, repeat IDs and order, stress cases, both route definitions, complete ceilings, environment and versions, input/config/code/git hashes, analysis and invalidation rules. Test conflicting-lock rejection on a temporary fixture.
- [ ] Execute `.venv/bin/python -m fuss_cert run --protocol protocol.lock.json --phase main --out results/locked`. The original execution supplies correctness and first timing. On a confirmed witness, retain the smallest observed within budget, independently reproduce it, and proceed to Task 10. On invalidation, preserve failed attempts and spend only the allowed repair/remaining calls.
- [ ] If earned, run `.venv/bin/python -m fuss_cert run --protocol protocol.lock.json --phase stress --out results/stress`. Stress A/B run both adjacent shifts. Stress C has no `p` and asks for shape only at 1 and 65536. Check ≤24 requests per route in final stress. Keep failed or over-budget fixed cases visible.

## Task 10 · Replay retained evidence and publish the reached result

**Interfaces.** `verify-all --results results` reads records from disk, compares case bindings and verifies proof content. `report [--protocol PATH] --results results --out REPORT.md` consumes those results and the ledger, with or without a frozen protocol.

- [ ] In `test_report.py`, aggregate a synthetic partial manifest containing a valid decision, a timeout, an invalidated result with a replacement, a missing route and a repeated success. Assert all statuses and costs are visible, each base case counts once, repeats add no scientific evidence, and matched timing excludes unresolved/invalid pairs. Test report generation after a Gate 1/2 stop, a projection-only stop, a verified witness and a complete tier. Run the failing file.
- [ ] Implement deterministic tables for coverage by degree/smaller shape/load, analytic controls versus outside cases, exact disagreements, route use, resource limits, cold and component times, RSS, all unresolved/invalid and unattempted work. Show paired medians/ranges for the selected repeats and both routes' failures; flag inner times <10 ms. For a projection-only stop name the driver and describe the scheduling decision. Report measured infeasibility only with measurements supporting the affected regime.
- [ ] Rerun the focused tests. Run `.venv/bin/python -m fuss_cert verify-all --results results` under the reporting reserve. Reconstruct proofs from stored inputs, validate the separate SHA-256 manifest, and persist replay failures as invalid. Reconcile used calls/terms/time, scheduled versus attempted counts, replacements and every claim against the retained evidence. Identify anything the reserve prevented replaying.
- [ ] Run `.venv/bin/python -m fuss_cert report --protocol protocol.lock.json --results results --out REPORT.md` if frozen, otherwise omit `--protocol protocol.lock.json`. Write the claim-by-claim verdict and at most one justified next scientific step. Include source-output comparisons, exact reproduction commands, reached gates and blocked commands, proof domain, actual matrix coverage and hardware. Keep unperformed measurements out of tables of observed results.
- [ ] Check the README from a fresh process against the reached commands in §10.3, the mathematical proof, environment record, manifest and report. Run the focused report tests and any affected regression checks within the remaining budgets. Commit the reporting slice and the evidence supported by the reached gates. Exclude the venv and caches from any evidence package.

## Completion check

The acceptance decision is made per claim. Gate 1 can deliver a replayable continuum argument. Gate 2 can deliver independently verified instance decisions. Gates 3–6 can support a bounded, paired performance claim only over the matched valid cases actually run. Every exit, including a stop before a lock exists, ends at Task 10 with its supporting files and explicit reason.

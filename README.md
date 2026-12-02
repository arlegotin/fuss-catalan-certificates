# Fuss–Catalan shift certificates

**How far apart do two random counts have to be?** Suppose you can pair draws from two distributions any way you like. What's the smallest gap you can guarantee between the paired counts, even when one of them takes an enormous value? For the Fuss–Catalan laws, the far right tail gives a candidate answer.

**We proved that prediction for branching degree three whenever the smaller shape is at most five, for every real shape gap.** We also certified the predicted answer in all **144 locked rational cases**, including **120 beyond the domains covered by the proofs here and in the source note**.

## What does a shift of 64 mean?

Take branching degree 4, branching probability 9/40, and shapes 25 and 31½. These define two ways to draw a random count from a branching model. Shape controls how the count distribution grows under addition. For these parameters, you can pair the draws so that the larger-shape draw is always between **0 and 64** above its partner. Any pairing with a gap of at most 63 is impossible.

Subtract 64 from the larger-shape count. At every threshold, this shifted count has a lower or equal chance of reaching it than the smaller-shape count. Try 63 and the inequality reverses far enough out. The smallest guaranteed gap, 64, is what mathematicians call the **W∞ transport distance**. This example sits outside the degree-three theorem. [64 works](results/locked/certificates/3f5461081e6a4d50b93884ec2f81ffe5-b64.json) · [63 fails](results/locked/certificates/3f5461081e6a4d50b93884ec2f81ffe5-b63.json)

The tail can hide a failure astonishingly well. In a separate control from the source note, the first violation occurs at count **616**, where the reference tail probability is about **4 × 10⁻²²⁶**. A scan through 100 misses it. This is why the study asks for a certificate over the entire infinite range. [Remote-tail control](results/smoke/controls.json)

## What we learned

| Question | Answer |
| --- | --- |
| Where does the formula have a proof for arbitrary real shape gaps? | Branching degree 3, smaller shape `0 < s ≤ 5`, larger shape `t > s`, and `0 < p < 1/3`, including equality at the tail threshold. |
| How far did the exact checks go? | **144 of 144** locked cases in degrees 3, 4, 8 and 16. In each, the predicted shift works at every cutoff and one step less fails. **Zero counterexamples and zero route disagreements.** |
| What happened under stress? | All **12 stress cases** completed. With smaller shape 250, the probability-mass ratio initially falls for all four degrees even at a shift of 65,536. The two methods still certify a single trough in each of those shape-only checks. |
| What did the benchmark tell us? | On one M3 Max, median cold time for the original runs was **0.364 s** with the coefficient shortcut and **0.582 s** with the root reference. Both gave the same answers. In the slowest small-gap stress case, exact shift search alone took about **31 s** on either route. These timings describe the recorded setup and workload. |

The proof advances a specific open case in the supplied note. The wider grid gives us a concrete pattern to investigate. The result across all branching degrees and real shapes remains open. [Proof](derivation.md) · [Full report](REPORT.md) · [Case and timing tables](REPORT.tables/coverage.csv)

## How the check reaches infinity

For a proposed shift, compare the probability masses of the two laws at each count. If the shifted law has the larger mass far enough out, the shift is too small. To show that a shift works everywhere, the software studies how the ratio of those masses moves. The sign of a polynomial tells us whether the ratio rises or falls. A ratio with at most one trough and a limiting value at most one gives the tail comparison at every cutoff.

One route applies **Descartes' rule of signs** directly to the polynomial coefficients. The reference route **isolates its real roots**. A separate verifier reconstructs the polynomial and checks the certificates with exact rational arithmetic. A finite-prefix fallback is available when the shape check needs more evidence. It checks early cutoffs individually and proves an eventual sign for all the rest. [Certificate argument](derivation.md#exact-rational-decisions-beyond-the-continuum-proof) · [Verification receipt](results/verification.json)

For degree three the sign polynomial has degree four. The next proof problem is to control its positive roots when the smaller shape exceeds five. Those are exactly the cases where the ratio can dip before rising again.

## Check the evidence yourself

The repository includes the predeclared case list, both exact methods, the baseline source checks, and certificates for the completed runs. The released evidence independently replays **418 worker attempts** and checks **1,304 file digests**. This command sequence checks the retained proofs without timing the cases again. It adds a verification receipt to the local results ledger.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
stage_root=$(mktemp -d "$PWD/replay-stage.XXXXXX")
.venv/bin/python -m fuss_cert stage --docs docs --out inputs --provenance "$stage_root/provenance.json"
.venv/bin/python -m fuss_cert verify-all --results results
shasum -c --quiet results/evidence.sha256
```

[Fresh runs and report generation](REPRODUCE.md) · [Frozen protocol](protocol.lock.json) · [Raw main cases](results/locked/manifest.json) · [Matched timings](REPORT.tables/paired-timings.csv)

## License and citation

By **Artem Legotin**. Original software uses **AGPL-3.0-only**. Original writing and result presentation use **CC BY 4.0**. The supplied note, archive and other upstream material have separate attribution. [Licensing scope](LICENSING.md) · [Upstream credits](THIRD_PARTY_NOTICES.md)

If you use the software or results, cite **Artem Legotin, _Fuss–Catalan shift certificates_, version 0.1.0, 2026** and record the tag or commit you used. Development, experiments and writing used AI assistance under the owner's direction. [Citation metadata](CITATION.cff) · [Version 0.1.0](https://github.com/arlegotin/fuss-catalan-certificates/releases/tag/v0.1.0)

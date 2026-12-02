# Upstream credits and scope

## Supplied research materials

*Exact stochastic comparison and bounded transport for Catalan convolution powers*, dated October 31, 2026, is credited in the attachment to “Research developed in an autonomous mathematical investigation.” The note proves the degree-two result for real shapes and the higher-degree result for integer shape gaps. Appendix A.4 states the question this repository investigates. [Original note](docs/catalan_transport_note.pdf).

The supplied [reproducibility archive](docs/catalan_research_reproducibility.zip) contains the original scripts, recorded results, figures and manuscript source. This repository reproduces the scripts' outputs and records their comparison in `results/source/`. The project license grants exclude the supplied note, archive and archive members, and any upstream content reproduced by those scripts. No separate license was identified in the supplied attachments. [Attachment provenance](docs/blueprint.md#21-files-to-receive) · [Recorded source comparison](results/source/comparison.json).

## Mathematical references

- G. C. Jain and P. C. Consul, “A Generalized Negative Binomial Distribution” (1971), for the underlying distributional family. [Journal record](https://doi.org/10.1137/0121056).
- Achim Klenke and Lutz Mattner, “Stochastic ordering of classical discrete distributions” (2010), for the half-monotone likelihood-ratio comparison framework. [Journal record](https://doi.org/10.1239/aap/1275055235).
- The derivation and study brief give the theorem references and the scope of the prior-art search. [Derivation](derivation.md) · [Research references](docs/blueprint.md#132-references-and-precise-access-status).

## Runtime dependencies

The pinned runtime dependencies are installed separately. SymPy 1.14.0 uses the BSD 3-Clause License and mpmath 1.3.0 uses the BSD 3-Clause License. Their original notices remain with the distributions. [SymPy license](https://github.com/sympy/sympy/blob/sympy-1.14.0/LICENSE) · [mpmath license](https://github.com/mpmath/mpmath/blob/1.3.0/LICENSE).

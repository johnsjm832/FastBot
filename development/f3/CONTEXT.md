# F3 • Prediction-market discovery and settlement

**Authorization:** consult [current state](../STATE.md) before acting.

**Inputs.** Read [safeguards](../../docs/SAFEGUARDS.md), master specification §§15–17 and §91, and “The decision and its label” and “Point-in-time capture” in the [research protocol](../../docs/RESEARCH_PROTOCOL.md). Use [F2 review evidence](../../docs/F0-F2_REVIEW.md) for established limits. Locate records.py through the [runtime index](../../fastbot/_index.md) and test_records.py through the [test index](../../tests/_index.md).

**Process.** Use synthetic or independently authorized examples. Identify venue, market, event and token IDs. Version the rule, benchmark, interval and tie convention. Separate benchmark observations from the venue's actual resolution. Track when the contract, quote and each outcome revision first became available. Join eligible BTC observations at a declared cutoff and enumerate exclusions.

**Outputs.** A documented contract-to-outcome mapping, reproducible examples of matched observations, an exclusion summary, and automated tests for discovery, rule changes and temporal eligibility.

**Acceptance.** Show a trace from contract identity to official outcome. Demonstrate that a delayed or corrected label enters only after its availability time, differing rule regimes stay distinct, and pending, disputed, fractional or unmatched observations stay auditable. Verify that missing official evidence cannot be replaced by spot movement. Run the targeted record tests and full offline suite. Record input rights, validation scope, unresolved gaps and results in the handoff.

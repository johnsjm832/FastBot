# Current project state

**Handoff:** F2 passed its offline implementation gate. The ICM/TIP documentation migration is approved. **Next decision:** authorize an F3 assignment before starting implementation. The planned [F3 contract](f3/CONTEXT.md) defines that work.

| Completed | Evidence |
| --- | --- |
| F0 feasibility | [Findings and decision gates](../docs/FEASIBILITY.md) |
| F1 offline foundation | [Fixture and replay behavior](../docs/FIXTURES.md) |
| F2 trade ingestion | [Implementation and operating limits](../docs/STREAMING.md) |
| Cumulative review | [Astra xhigh verdict, 63 tests, interruption and restore evidence](../docs/F0-F2_REVIEW.md) |

**Open dependencies:** establish source-specific rights before prospective collection and retention. Two-feed validation from the intended region, representative traffic, deployment latency and operational restore remain outstanding. Settlement-rule versions and actual label availability need verification for each eligible market. Synthetic examples support offline work. The next scheduled peer gate is after F5.

**Navigation validation.** Two fresh sessions received the same reconnect and corrected-settlement lookup on the F2 baseline and the migration candidate. Both found the relevant regressions in test_stream.py and test_records.py. The baseline reader encountered the historical F1 assignment and inspected the master specification. The migrated reader identified the approval boundary from the state route and located both tests without opening the specification. Both paths reached the recorded F2 review gate. Token usage was not measured. At migration, all 63 offline tests, relative links, local anchors and immediate-directory index coverage passed.

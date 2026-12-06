# F0–F2 independent peer review

**Reviewer:** Astra, very high (`xhigh`) reasoning, independent of implementation. **Scope:** `a88aac5..eada812`, including feasibility, offline replay, trade adapters, transport health, permissions, storage integrity and operational limits. Review used public specifications, source inspection, local reproductions, synthetic input and a WebSocket loopback server.

**Verdict:** Passed the offline implementation gate at `eada812`. The reviewer independently reran all 63 tests and confirmed the material findings closed.

| Finding | Severity | Disposition and retest |
| --- | --- | --- |
| Calling the public collector directly bypassed the CLI grant check. | High | The public transport now validates per-venue capture and retention references before connector creation. Direct-call tests cover absent, partial and applicable grants. |
| Injected feeds could share live provenance, including lifecycle notices. | Medium | Test sockets write synthetic provenance. Raw frames, normalized trades, cursors and notices distinguish source and venue. Tests compare lifecycle notices and stored trades. |
| The run report could show zero gaps despite a jump in trade IDs. | Medium | The report includes separate per-run counts for Kraken sequence gaps and Binance.US ID discontinuities. Both venues are tested with IDs 1 and 3. A terminal connection status cannot certify historical coverage. |
| Exact raw bytes received at the same time but supplied with different normalization clocks could make replay order-dependent. | Medium | SQLite v2 keys replay deliveries by their supplied normalization clock and audits inverted or invalid clocks independently. Tests permute valid and invalid deliveries and verify the earliest valid availability. Existing v1 files stay readable. |
| Kraken maintenance and other non-online states could appear healthy. | Medium | The store journals all announced states. An unavailable venue must report online and deliver a timely trade before recovery. Stream tests cover reconnects and terminal gaps. |
| A mixed Kraken acknowledgement/status envelope could terminate collection without archiving the rejected frame. | Medium | Ambiguous method/channel envelopes are rejected before dispatch. The regression test checks archived raw bytes and a subsequent accepted trade. |

**Verification.** The offline suite passed 63 tests, including local WebSocket framing, missing permissions, future publication times, stale backlogs, duplicate/rejected frames, cross-feed fault isolation, and SQLite restart behavior. An independent forced-process-interruption test rolled back an in-flight trade and raw frame. A local SQLite backup and restore preserved all four journal tables, passed the integrity check, and replayed idempotently.

**Remaining evidence.** Operator rights for public capture and retention, real venue fixtures, representative traffic, deployed clock skew and latency, storage cost and operational restore on the intended host remain open. The local checks support the software foundation. Live-feed reliability and any forecasting advantage require separate evidence. Consumers must recheck event age when they make a decision. See [streaming diagnostics](STREAMING.md).

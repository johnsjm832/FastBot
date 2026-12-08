# Mandatory safeguards

These boundaries apply on every assignment. The numbered clauses in the [master specification](MASTER_SPECIFICATION.md) are authoritative. Locate a numbered section directly, for example with `rg -n '^## 72\.' docs/MASTER_SPECIFICATION.md`.

| Boundary | Required handling | Specification sections |
| --- | --- | --- |
| Data rights and secrets | Verify permission for the operator, venue, region and intended use. Keep credentials and local grants out of Git, indexes and logs. Review external dependencies before execution. | 72–75 |
| Financial authority | Keep funded accounts and production execution outside the research initiative. Preserve independent risk limits, authorization boundaries and persistent critical suspensions. | 54, 63–71 |
| Integrity | Use official outcomes, point-in-time inputs and explicit missing-data flags. Preserve provenance and historical revisions. | 15–19, 43–49, 77 |
| External strategies | Isolate third-party code from credentials, operational configuration, risk controls and administrative authority. | 28–31, 73–75 |

The [research protocol](RESEARCH_PROTOCOL.md) defines evaluation practice. The [current assignment](../development/STATE.md) determines which actions are authorized.

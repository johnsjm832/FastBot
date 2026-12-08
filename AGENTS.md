# FastBot development

FastBot studies whether short-duration Bitcoin market outcomes can be forecast using information available at decision time.

Start with [project state](development/STATE.md) for the current assignment and [mandatory safeguards](docs/SAFEGUARDS.md) on every task. Follow the [root index](_index.md) to the relevant directory index and phase CONTEXT.md. Read just the named sections and implementation dependencies first. Expand the scope of reading whenever correctness or safeguards require it.

Use the scope and exit criteria for the assigned phase in the master specification and the latest feasibility assessment. Record assumptions, excluded inputs and verification results with the change.

Match model effort to the assignment. Routine fixtures and configuration suit a coding model. Use stronger reasoning for settlement semantics, statistical validity and complex integrity questions.

Count F0 as the first completed phase. After F2, F5, F8, F11 and F14, obtain an independent peer review using Astra at very high (`xhigh`) reasoning before advancing. Provide the reviewer with the phase requirements, commit range and verification results. Record findings, severity, dispositions, and evidence from retesting any fixes. An implementation self-check does not satisfy this review.

At completion, run the contract's acceptance checks, update project state and refresh affected immediate-directory indexes. Keep descriptions human-reviewed. Check tracked-file coverage and relative links against the Git tree. Omit local grants, raw datasets, caches and generated artifacts.

Read AGENTS.md and docs/SPEC.md first. READ-ONLY review: do not modify any file.
Goal: SPEC COMPLIANCE GAP AUDIT. Walk docs/SPEC.md section by section (§1–§8, every screen in §5, every
notification in §6, every data-model field in §3, every calculation in §4, every filter/sort in §5.1/§5.2,
every component listed in §5) and verify against the code (apps/, templates/, frontend/, commands).
For each item that is MISSING, PARTIAL or WRONG give: SPEC reference, what exactly is missing, evidence
(file:line or "no implementation found"), and the concrete change needed. Also flag features that exist in
code but are unreachable from the UI (no link/button/route), and Russian UI strings missing or in English.
Do not list items that are fully compliant. Order by user impact. Final reply <=90 lines.

Read AGENTS.md and docs/SPEC.md first. REVIEW ONLY: do not modify tracked files (scratch only under .codex-out/r5-sec/).
Goal: SECURITY RE-AUDIT of everything changed since commit caf534a (run `git diff caf534a..HEAD`; ~175 files: optimistic
revisions, lock helpers, import revalidation + queued import preview/commit jobs, idempotency form tokens, durable
file deletion, reconcile_storage, export source tables + Exists authorization, REPEATABLE READ export reads, event
journal link table, keyset/signed audit cursor, chat polling changes, calendar agenda, Excel «Обмен» sheet import,
header mapping/header-row selection, DOCX builder, contact mobile consent).
Check specifically: visibility rule (404 outside visible_to) and authorize() on every new/changed view and job; jobs
re-check the actor's current permissions and object visibility at execution time (not only at enqueue); import of
the «Обмен» sheet cannot touch events/reports outside the importer's rights or other plans; spreadsheet formula
injection in the new sheet and in DOCX; signed cursor tampering / info leaks; idempotency tokens cannot be used to
read another user's result (replay returns the original result only to the same actor); reconcile_storage and file
deletion cannot delete outside storage/private (path traversal, symlinks); export source rows cannot leak evidence
of reports later made invisible; contact mobile consent enforced in all places that render or search phone numbers
(contacts page, search, user cards, exports, chat participant lists, admin views for non-admins); new endpoints CSRF,
methods, rate limits; error messages leaking existence of hidden objects; logging of PII.
For each finding: path:line, exploit steps, severity, exact fix. Also list what you verified as safe. Reply <=80 lines.

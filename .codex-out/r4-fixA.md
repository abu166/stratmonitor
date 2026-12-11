Implemented the requested integrity fixes. Stale forms reject writes with the Russian conflict message and return HTTP 409 for non-HTML clients. Report history records the reviewed revision. Import commit revalidates report revisions, period state, and direction membership under ordered locks before applying the batch.

Exports now read a PostgreSQL repeatable-read snapshot and commit terminal job and export states together. Retention queues durable file deletions, and `reconcile_storage` runs in dry-run mode by default. Added idempotent creates, reminder and digest deduplication, protected evidence and history relations, and full `Decimal(18,2)` validation.

**Verified** 306 Django tests ran, with 304 passing and 2 PostgreSQL-only tests skipped. The sandbox blocked PostgreSQL execution. `makemigrations --check`, `npm run build`, and `check --deploy` passed.

**Deliberately left out** SMTP deduplication, staged-file finalization, and changes to decimal storage or Excel percentage inference. The SMTP crash limitation is documented in the [README](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/README.md).
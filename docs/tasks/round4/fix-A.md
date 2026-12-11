Read AGENTS.md and docs/SPEC.md first, then .codex-out/r4-integrity.md (the review you must act on).
Do not git commit/push. Do not launch a browser. All UI text in Russian, code in English.
Implement these integrity fixes (numbers refer to the review):
1+8+9. Optimistic concurrency: add a monotonic `revision` (PositiveIntegerField, default 1) to Report, Event,
   ReportingPeriod, User (admin edits), system settings and personal calendar events. Render it as a hidden field
   in every write form (report draft/submit, DSK accept/return/set status, deadline extension, event edit,
   reassign, observers, archive, admin user/period/department/settings forms, calendar edit). Compare under the
   row lock before writing; bump on every write path (including import, evidence upload/delete, workflow). On
   mismatch do not write and show «Запись изменилась, пока вы её редактировали. Обновите страницу и проверьте
   актуальные данные.» (status 409 for non-HTML). Record the reviewed report revision in status history.
   Save only the columns the operation owns (update_fields).
2+4. Import preview stores report pk + revision (or explicit "absent") per affected row; commit locks and rereads
   period and referenced directions, rejects closed periods and directions moved to another plan, and rejects the
   whole batch on any mismatch with «Данные изменились после предпросмотра. Сформируйте предпросмотр заново.»
3. Lock ordering: define one helper that locks in a fixed order (plan -> direction -> period -> event -> report ->
   attachment; sorted pks within a model) and use it in all write paths; on PostgreSQL use
   select_for_update(no_key=True) for non-key updates. Add a PostgreSQL-only test (skipUnless vendor=='postgresql',
   TransactionTestCase, two threads/connections) that would deadlock before the fix for the report-save vs
   period-deadline-edit case.
5. ReportingPeriod year/half immutable after creation (form disabled fields + model clean/save guard) with
   «Год и полугодие созданного периода изменить нельзя».
6. Export data read: on PostgreSQL run the materialisation inside a transaction that starts with
   SET TRANSACTION ISOLATION LEVEL REPEATABLE READ; close it before rendering.
7. Retention: delete rows and create durable file-deletion records in one transaction, unlink after commit,
   idempotent and retryable (missing file = success). Add a management command / job step that retries them.
10. Department head eligibility rechecked under a lock on the selected user; user role/department change locks
    departments they head. 11. Privileged write transactions reload+lock the actor and verify is_active, role and
    credential version before applying (DSK status/review, admin user ops, import commit).
12 (light). Add `reconcile_storage` management command: lists/optionally removes files under storage/private with
    no DB row older than 24 h, and DB attachments whose file is missing (report only). Dry-run by default.
13. Export terminal state: set export and job terminal states in one transaction; workspace cleanup best-effort
    afterwards; data migration fixes exports stuck in running whose job is terminal.
14+20. Conditional updates: keep reminded_at IS NULL / read_at IS NULL and user_id on the outer UPDATE, use
    Exists for related checks; create reminder notification only when exactly one row was updated.
15. Weekly digest: unique (user, week_start) marker created in the same transaction; retention must keep
    deadline-ladder markers.
17. Idempotency: one-use form token (hidden UUID) for chat send, personal event create and export create; unique
    per (actor, token); a replay returns the original result without a new row.
18 (part). Decimal(18,2) validator must accept 16 integer digits + 2 decimals as the SPEC says.
19. on_delete=PROTECT for report->history, report->attachments, attachment->previous version (migration);
    unique attachment storage path.
16 is out of scope (document it in README "Known limitations": SMTP may deliver twice after a worker crash).
Tests for each item (Russian messages asserted where shown). Finish: .venv/bin/python manage.py test green,
makemigrations --check clean, npm run build OK. Reply <=40 lines: what changed, what was deliberately left out.

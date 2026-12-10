Read AGENTS.md and docs/SPEC.md first. READ-ONLY review: do not modify any file. You may run the test
suite and read-only shell commands against a temporary/test database, but never write files in the repo.
Goal: BUSINESS LOGIC & EDGE CASE REVIEW (a first security review already happened; focus on correctness):
- ProgressCalculator/ExecutionIndex/Timeliness (SPEC §4): division by zero, null targets, percent targets
  > 100, binary targets, multi-department counting, unassessed counting, decimal rounding, period filters.
- DeadlineResolver & timezone: Asia/Almaty day boundaries, deadline_override, late flag, period
  open/closed/submission_opens_on, current period resolution on 30.09/01.10/31.12/01.01 boundaries.
- ReportWorkflow: every transition incl. reopen after accepted, status change requiring reason, history
  rows, concurrent double submit (two tabs), returned→submit again, closed period, deleted event.
- Deadline ladder (30/14/7/3/1/0, overdue-1, overdue-3 escalation), dedupe per day, mandatory vs optional
  mail, weekly digest content; personal reminders idempotency; job queue retries/failures.
- Imports: status text normalisation («+», «-», «исполнено» variants, case/whitespace/ё), numbers with
  spaces/commas/‰/%, Excel dates vs text dates, merged cells, header auto-detect, update vs create of
  existing codes, assignee replacement semantics, 5000-row limit.
- Exports: date-range overlap logic for periods, filters combination, empty result, ZIP name collisions,
  Word/Excel content correctness for multi-department events.
- Data integrity: unique constraints, soft-deleted events in all aggregates/lists/calendar/notifications,
  deactivated users as responsible/assignees, department deletion with references.
Write small throwaway scenarios mentally or via shell to VERIFY each finding. Report only verified bugs:
file:line, failing scenario (inputs → wrong output), fix. Order by severity. Final reply <=90 lines.

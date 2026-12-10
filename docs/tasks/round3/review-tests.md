Read AGENTS.md and docs/SPEC.md first. READ-ONLY review: do not modify any file.
Goal: TEST SUITE QUALITY review. Coverage is in `.codex-out/coverage.txt` and missing lines in
`.codex-out/coverage-missing.txt` (95% overall). High line coverage can hide weak assertions, so:
1. For each SPEC §7 security requirement and each rule in SPEC §2.1–2.3, name the test(s) that prove it
   and judge whether the assertion would actually fail if the rule broke (e.g. asserts status code only
   vs also asserts nothing leaked / nothing changed in DB). List rules with no or weak proof.
2. Find tests that pass for the wrong reason: over-mocking, asserting on the response of a redirect
   instead of the outcome, subTest loops that stop early, tests depending on SQLite-only behaviour
   (string length, case sensitivity, ordering without ORDER BY, transactional quirks), tests that
   close/alter the DB connection, time-dependent tests without a frozen clock, order-dependent tests.
   Note: the suite currently FAILS on PostgreSQL (connection closed by a job-recovery test cascading,
   varchar(4) overflow in the enum-constraint test, seed_demo --reset refusing non-SQLite).
3. Missing negative tests on important uncovered branches from coverage-missing.txt (ignore trivial).
Output a prioritised list: test file:line, problem, concrete test to add/change. Final reply <=80 lines.

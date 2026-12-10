Read AGENTS.md and docs/SPEC.md first. READ-ONLY review: do not modify any file.
Goal: adversarial SECURITY RE-REVIEW. Rounds 2A–2C added a lot of code after the last security review
(commit 723ee4e). Review `git diff 723ee4e..HEAD` first, then the whole app again, as an attacker with
each demo role (staff, dept_head, official, observer, leadership, admin, dsk) and as an anonymous user.
Focus on new surfaces: `from`/back-link and notification redirect params, confirmation pages (GET must
never mutate; POST must re-authorize), export regeneration, import status-only rows via review
transition, system settings screen (who can change what; can a setting weaken security, e.g. upload
limit above hard cap, weight out of range), obligations service visibility, chat cursor paging,
contacts DB search (injection, data exposure of inactive users' phones), error templates (no info leak
when DEBUG=False), CSRF failure view, rate-limit buckets, job queue payload trust and recovery,
DB check constraints vs forms, period-edit notifications (who receives what), audit coverage of new
write actions (settings change, export regeneration, confirmations), timing/enumeration on login and
password reset, session fixation, clickjacking, open redirects, IDOR on every new route.
Report only VERIFIED findings with severity, file:line, the exact failing request/scenario and fix.
If an area is clean, say so in one line. Final reply <=80 lines.

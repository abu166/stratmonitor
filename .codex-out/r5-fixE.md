Fixed M8. Report and DSK review forms now preserve the validated `from` value through redirects and validation errors, including attachment deletion and conflict re-apply.

Regression tests cover submission from «Мои задачи», DSK return from «Проверка», and rejection of absolute URLs and paths outside the allowlist.

Django suite passed with 369 tests and 3 skips. Ruff and the frontend build passed. `check --deploy` passed with a temporary production-style configuration.
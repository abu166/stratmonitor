Login throttling now counts only failures. The limit is five failures per minute per email and IP, with a separate configurable IP ceiling of 100 failures per minute. Regression tests confirm that 30 different users can sign in from one IP within a minute.

nginx now overwrites both client-IP headers. With proxy trust enabled, Django uses `X-Real-IP` first and falls back to the rightmost `X-Forwarded-For` address. With trust disabled, Django uses the connection address. The production example and README enable both proxy trust settings, and `preflight` warns when either is off.

All 276 SQLite tests passed. `npm run build`, `makemigrations --check`, and the production deployment check passed. PostgreSQL verification was blocked by the sandbox’s shared-memory restriction.
**Status**  
Round 2 fix run C is complete. Event cards preserve the selected period and originating filters. Russian decimal inputs, confirmation pages, inline ДСК review errors, localized audit and error pages, evidence version groups, and keyboard-accessible chart links are in place. Admin settings now control the organization name, execution-index weight, optional mail default, and evidence upload limit.

**Files changed**  
Django code and route tests under `apps/`, three migrations, templates under `templates/`, sidebar and chart code under `frontend/`, plus `config/settings.py` and `.env.example`.

**Verification**

- Django suite passed all **179 tests**, including 21 new tests.
- `npm run build` passed. Sidebar focus trapping and Escape behavior passed in Node, and the focus ring measured **11.62:1** against navy.
- `makemigrations --check` was clean. The production-configured deployment check reported no issues.
- Fresh SQLite migration and two `seed_demo --reset` runs passed using isolated storage.

**Limits**  
Browser interaction and live PostgreSQL were outside verification. Older notifications whose period could not be recovered still open the event card. No commits or pushes were made.
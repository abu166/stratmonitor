Wrote the six Phase 0 documents.

- [docs/SPEC.md](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/docs/SPEC.md) defines the Django implementation, including all 13 security requirements and all 21 source tables.
- [AGENTS.md](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/AGENTS.md) defines the project layout, implementation rules, and commands.
- [Phase 1](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/docs/tasks/phase1.md), [Phase 2](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/docs/tasks/phase2.md), [Phase 3](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/docs/tasks/phase3.md), and [Phase 4](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/docs/tasks/phase4.md) preserve the original scope and test lists and use the exact requested prefix.

All requirements were mapped. The spec uses a composite primary key for event observers and adds a plan foreign key to events so SQLite and PostgreSQL can both enforce event-code uniqueness per plan.
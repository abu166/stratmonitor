Read AGENTS.md and docs/SPEC.md first, then .codex-out/r4-fidelity.md and .codex-out/r4-fid/fidelity-matrix.md
(the review you must act on). Do not git commit/push. Do not launch a browser. UI in Russian, code in English.
1. Excel round trip (P0): xlsx export gets a sheet «Обмен» with: plan, code, period key, direction number, target
   type, target value, actual, unit, event deadline, report deadline (separate columns), executor comment, DSK
   comment, status. Import recognises this sheet automatically (exact header match, no manual mapping), keys rows
   by plan+code+period, treats «Не оценено» as no assessment, skips unchanged rows (no history noise, no
   «Статус из файла» note when status unchanged), never overwrites the event deadline with the report deadline,
   and applies changes through the normal workflow rules. Test: export -> edit one actual -> import -> only that
   actual changes; export -> import unchanged -> zero changes.
2. Import of customer layouts: header synonyms «№ п/п», «Наименование мероприятия», «Ответственный»,
   «Ожидаемый результат», «Отметка об исполнении», «Срок исполнения», «Примечание»; never treat «№»/«№ п/п» as
   the event code unless values look like codes (1.2.3); user can choose the header row in the mapping step;
   two-row merged headers are combined; Excel serial dates in General-format cells within 1990–2100 accepted; a
   cell with percent number format and no unit column imports as percent (×100) and conflicting units are rejected;
   «+»/«−» as target means binary target; amounts like «500 млн тг» parse to 500 000 000 with unit «тг»;
   for the reference application form (Форма_заявки) show «Этот файл — форма заявки, а не реестр мероприятий»
   instead of row-level errors. Add test fixtures built in code (not the reference file itself).
3. DOCX official formatting: Times New Roman 14 body / 12 tables, 1.0 spacing in tables, numbered headings,
   period «I/II полугодие YYYY» and unit in the title, landscape section for wide tables, repeated table header,
   page numbers «стр. X из Y» in the footer, signature block (Руководитель ДСК ____ ФИО, дата), list of evidence
   files with links/IDs. ZIP: folder level per period.
4. Deadlines at period boundaries: «Горящие сроки» considers every open reporting window (e.g. on 3 Oct the
   I-period reports due 10 Oct must appear) and links carry the period. Dashboard and Excel export must use the
   same obligation set (apps/reports/obligations.py) so counts match; add a test that dashboard KPIs == export
   summary sheet for the same filters. Show the KPI formula in a tooltip/help text.
5. Contacts: personal mobile shown and searchable only with the user's consent flag (add the flag to the profile
   if missing, default off); backup retention default 30 days; README: quarterly restore drill procedure.
6. Terminology: assignment roles labelled «Главный исполнитель» / «Соисполнитель» as in the PDF (keep role names
   from the super prompt otherwise). Keep the four statuses from the super prompt.
Finish: tests green, makemigrations --check clean, npm run build OK. Reply <=40 lines: changes + what remains
for the customer to decide.

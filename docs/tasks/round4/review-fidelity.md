Read AGENTS.md and docs/SPEC.md first. REVIEW ONLY: do not modify tracked files (scratch only under .codex-out/r4-fid/).
Goal: FIDELITY TO THE CUSTOMER'S REFERENCE DOCUMENTS. Read docs/reference/STRATMONITOR_SUPER_PROMPT.md,
docs/reference/CRM_Stratplan_plan.pdf (extract text with python if needed) and inspect
docs/reference/Форма_заявки_СтратМонитор.xlsx cell by cell with openpyxl (all sheets, headers, merged cells,
dropdown validations, example rows, notes).
Check:
1. Can the ACTUAL reference xlsx (and a copy filled with realistic rows) be imported as-is? Run the import
   preview code against it in a test DB and report every rejected column/value. Column names, order, merged
   header rows, codes like "1.2.3", Russian status names, dates in dd.mm.yyyy and Excel serials, empty rows.
2. Does the xlsx export produce the same structure the customer uses (so export -> edit -> import round-trips)?
   Do the round-trip and list differences.
3. docx report: headings, numbering, tables, fonts (Times New Roman 14 / 12 for tables is the Kazakh/Russian
   official-document norm), landscape tables, page numbers, signature block, period and unit in title.
4. Every requirement, field, role, status, deadline rule, dashboard metric and report in the PDF/super prompt:
   mark implemented / partial / missing with file references. Pay special attention to terminology in the UI
   vs the documents (exact Russian wording of statuses, roles, field labels).
Output a prioritised gap list with the exact change needed. Final reply <=100 lines.

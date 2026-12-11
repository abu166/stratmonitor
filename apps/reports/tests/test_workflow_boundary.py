import ast

from django.conf import settings
from django.test import SimpleTestCase


class WorkflowWriteBoundaryTests(SimpleTestCase):
    def test_application_code_routes_report_state_writes_through_workflow(self):
        apps = settings.BASE_DIR / "apps"
        writes = []
        for path in apps.rglob("*.py"):
            relative = path.relative_to(apps)
            if {"tests", "migrations"}.intersection(relative.parts) or relative.as_posix() == "reports/workflow.py":
                continue
            for node in ast.walk(ast.parse(path.read_text(), filename=str(relative))):
                # Domain models with unrelated lifecycle state do not use a report receiver.
                if (isinstance(node, ast.Attribute) and node.attr == "state" and isinstance(node.ctx, ast.Store)
                        and isinstance(node.value, ast.Name) and "report" in node.value.id.lower()):
                    writes.append((str(relative), node.lineno))
                if not isinstance(node, ast.Call):
                    continue
                name = ast.unparse(node.func)
                keywords = {keyword.arg for keyword in node.keywords}
                if ((name in {"EventReport", "ReportStatusHistory"} and "state" in keywords)
                        or (name.startswith(("EventReport.objects.", "ReportStatusHistory.objects."))
                        and name.rsplit(".", 1)[-1] in {"create", "get_or_create", "update_or_create", "bulk_create"})
                        or ("report" in name.lower() and name.endswith(".update") and "state" in keywords)):
                    writes.append((str(relative), node.lineno))
        self.assertEqual(writes, [])

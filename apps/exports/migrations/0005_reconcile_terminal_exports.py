from django.db import migrations
from django.utils import timezone


def reconcile_terminal_exports(apps, schema_editor):
    jobs = apps.get_model("core", "Job").objects.using(schema_editor.connection.alias)
    exports = apps.get_model("exports", "Export").objects.using(schema_editor.connection.alias)
    active, completed = set(), {}
    for job in jobs.filter(name="generate_export").iterator(chunk_size=200):
        export_id = job.payload.get("export_id") if isinstance(job.payload, dict) else None
        if type(export_id) is not int or export_id <= 0:
            continue
        if job.status in {"queued", "running"}:
            active.add(export_id)
        else:
            completed[export_id] = job.finished_at or job.run_after

    now = timezone.now()
    running = exports.filter(status="running")
    for export_id in running.values_list("pk", flat=True).iterator(chunk_size=200):
        # Successful legacy jobs cleared their payload, so an orphaned running export
        # can also have no remaining job that points to its ID.
        if export_id not in active:
            running.filter(pk=export_id).update(
                status="failed", path="", source_scope={}, finished_at=completed.get(export_id, now),
                error="Не удалось сформировать выгрузку. Запросите её повторно.", updated_at=now,
            )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0005_job_finished_at"),
        ("exports", "0004_alter_export_user"),
    ]

    operations = [migrations.RunPython(reconcile_terminal_exports, migrations.RunPython.noop)]

from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_safe

from apps.audit.services import AuditLogger
from apps.core.authz import authorize, role_required
from apps.core.enums import AuditAction, ExportFormat, JobStatus, Role
from apps.core.jobs import enqueue, run_job
from apps.core.pagination import paginate
from apps.core.ratelimit import rate_limit
from apps.plan.models import Event
from apps.reports.files import MIME, safe_filename

from .forms import ExportRequestForm
from .models import Export
from .permissions import can_export, export_sources_visible


@role_required(Role.DSK, Role.LEADERSHIP)
@require_http_methods(["GET", "HEAD", "POST"])
@rate_limit("exports", 5, 60)
def index(request):
    authorize(request.user, can_export)
    form = ExportRequestForm(request.POST if request.method == "POST" else None,
                             events=Event.objects.visible_to(request.user))
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            export = Export.objects.create(user=request.user, format=form.cleaned_data["format"],
                                           filters=form.export_filters())
            AuditLogger.record(AuditAction.EXPORT, export, request=request,
                               changes={"format": export.format, **export.filters})
            job = enqueue("generate_export", {"export_id": export.pk}, eager=False)
            if settings.JOBS_EAGER:
                transaction.on_commit(lambda: run_job(job.pk), robust=True)
        return redirect("exports")
    page = paginate(request, Export.objects.filter(user=request.user).order_by("-created_at", "-pk"))
    return render(request, "exports/index.html", {"form": form, "page": page})


@role_required(Role.DSK, Role.LEADERSHIP)
@require_safe
def download(request, pk):
    export = get_object_or_404(Export, pk=pk, user=request.user, status=JobStatus.DONE)
    authorize(request.user, can_export, export)
    root = settings.STORAGE_PRIVATE_ROOT.resolve()
    path = (root / export.path).resolve()
    if (path.parent != root / "exports" / str(request.user.pk)
            or path.suffix != f".{export.format}" or not export_sources_visible(request.user, export)):
        raise Http404
    try:
        stream = path.open("rb")
    except (FileNotFoundError, IsADirectoryError) as error:
        raise Http404 from error
    response = FileResponse(
        stream, as_attachment=True, filename=safe_filename(_("Отчёт-%(id)s.%(format)s") % {
            "id": export.pk, "format": export.format,
        }), content_type=MIME[export.format] if export.format != ExportFormat.ZIP else "application/zip",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response

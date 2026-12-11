from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.core.authz import authorize, role_required
from apps.core.enums import ExportFormat, JobStatus, Role
from apps.core.pagination import paginate
from apps.core.ratelimit import rate_limit
from apps.plan.models import Event
from apps.reports.files import MIME, safe_filename

from .forms import ExportRequestForm, RegenerateExportForm
from .models import Export
from .permissions import can_export, exports_with_visible_sources
from .services import available_exports, export_path, request_export


@role_required(Role.DSK, Role.LEADERSHIP)
@require_http_methods(["GET", "HEAD", "POST"])
@rate_limit("exports", 5, 60)
def index(request):
    authorize(request.user, can_export)
    form = ExportRequestForm(request.POST if request.method == "POST" else None,
                             events=Event.objects.visible_to(request.user))
    if request.method == "POST" and form.is_valid():
        request_export(request, form.cleaned_data["format"], form.export_filters(), token=form.cleaned_data["token"])
        return redirect("exports")
    page = paginate(request, Export.objects.filter(user=request.user).order_by("-created_at", "-pk"))
    available = available_exports(request.user, page)
    rows = [(export, RegenerateExportForm(prefix=f"export-{export.pk}")) for export in page]
    return render(request, "exports/index.html", {"form": form, "page": page, "available": available, "rows": rows})


@role_required(Role.DSK, Role.LEADERSHIP)
@require_POST
@rate_limit("exports", 5, 60)
def regenerate(request, pk):
    export = get_object_or_404(Export, pk=pk, user=request.user, status=JobStatus.DONE)
    authorize(request.user, can_export, export)
    form = RegenerateExportForm(request.POST, prefix=f"export-{pk}")
    if form.is_valid():
        request_export(request, export.format, export.filters, previous=export, token=form.cleaned_data["token"])
    return redirect("exports")


@role_required(Role.DSK, Role.LEADERSHIP)
@require_safe
def download(request, pk):
    export = get_object_or_404(Export, pk=pk, user=request.user, status=JobStatus.DONE)
    authorize(request.user, can_export, export)
    path = export_path(export)
    if path is None or export.pk not in exports_with_visible_sources(request.user, [export]):
        raise Http404
    try:
        stream = path.open("rb")
    except OSError as error:
        raise Http404 from error
    response = FileResponse(
        stream, as_attachment=True, filename=safe_filename(_("Отчёт-%(id)s.%(format)s") % {
            "id": export.pk, "format": export.format,
        }), content_type=MIME[export.format] if export.format != ExportFormat.ZIP else "application/zip",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response

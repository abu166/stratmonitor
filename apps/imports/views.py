from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.core.authz import authorize, role_required
from apps.core.enums import ImportStatus, JobStatus, Role
from apps.core.pagination import paginate
from apps.core.ratelimit import rate_limit
from apps.core.revisions import show_conflict

from .commit import ImportPreviewConflict
from .forms import BuildPreviewForm, ImportCommitForm, ImportMappingForm, ImportUploadForm, SelectTableForm
from .jobs import ACTIVE, PREVIEW_JOB, SYNC_ROWS, import_job, request_commit, request_preview
from .mapping import ImportMapper
from .models import ImportBatch
from .permissions import can_import
from .readers import batch_reader
from .services import owned_batch, preview_page, save_mapping, upload_batch


@role_required(Role.DSK)
@require_http_methods(["GET", "HEAD", "POST"])
@rate_limit("imports", 5, 60)
def index(request):
    authorize(request.user, can_import)
    form = ImportUploadForm(request.POST, request.FILES) if request.method == "POST" else ImportUploadForm()
    if request.method == "POST" and form.is_valid():
        try:
            batch = upload_batch(request.user, form.cleaned_data["file"])
        except ValidationError as error:
            form.add_error("file", error)
        else:
            return redirect("import_mapping", pk=batch.pk)
    page = paginate(request, ImportBatch.objects.filter(user=request.user).order_by("-created_at", "-pk"))
    return render(request, "imports/index.html", {"form": form, "page": page})


@role_required(Role.DSK)
@require_http_methods(["GET", "HEAD", "POST"])
@rate_limit("import-mapping-reads", 5, 60, methods=("GET", "HEAD"))
@rate_limit("imports", 5, 60)
def mapping(request, pk):
    batch = owned_batch(request, pk)
    if batch.status == ImportStatus.COMMITTED:
        return redirect("import_preview", pk=pk)
    job = import_job(batch)
    if job and job.status in ACTIVE:
        return redirect("import_wait", pk=pk)
    context = {"batch": batch, "error": batch.summary.get("error")}
    if batch.status == ImportStatus.MAPPED:
        context["preview_form"] = BuildPreviewForm(initial={"mapping_key": batch.summary["mapping_key"]})
    if batch.summary.get("exchange"):
        return render(request, "imports/mapping.html", context)
    queue_preview = None
    try:
        with batch_reader(batch) as (reader, source):
            selection = request.GET or ({"table": batch.summary["table"], "header_row": batch.summary.get("header_row")}
                                        if "table" in batch.summary else None)
            context["select"] = select = SelectTableForm(selection, choices=reader.choices(source))
            if select.is_bound and select.is_valid():
                index = select.cleaned_data["table"]
                header_row = select.cleaned_data.get("header_row")
                options = {"header_row": header_row}
                if request.method == "POST":
                    try:
                        table = reader.table(source, index, stop_after=SYNC_ROWS + 1, **options)
                        queue_preview = len(table.rows) > SYNC_ROWS
                    except ValidationError:
                        table = reader.table(source, index, headers_only=True, **options)
                else:
                    try:
                        table = reader.table(source, index, stop_after=25, **options)
                    except ValidationError:
                        table = reader.table(source, index, headers_only=True, **options)
    except ValidationError as error:
        context["error"] = " ".join(error.messages)
        return render(request, "imports/mapping.html", context)
    if select.is_bound and select.is_valid():
        initial = ImportMapper(table.headers).initial(request.user, table.rows)
        if batch.headers == table.headers and batch.summary.get("table") == index:
            initial = batch.mapping | {"plan": batch.summary.get("plan"), "period": batch.summary.get("period")}
        context["form"] = form = ImportMappingForm(
            request.POST if request.method == "POST" else None, headers=table.headers, initial=initial,
        )
        query = {"table": index}
        if header_row is not None:
            query["header_row"] = header_row
        context["mapping_url"] = reverse("import_mapping", args=[pk], query=query)
        if request.method == "POST" and form.is_valid():
            try:
                save_mapping(request.user, batch, table.headers, index, form.cleaned_data, form.mapping,
                             queue_preview=queue_preview, header_row=table.header_row)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return redirect("import_mapping", pk=pk)
    return render(request, "imports/mapping.html", context)


@role_required(Role.DSK)
@require_POST
@rate_limit("imports", 5, 60)
def generate_preview(request, pk):
    batch = owned_batch(request, pk)
    form = BuildPreviewForm(request.POST)
    if form.is_valid():
        try:
            job = request_preview(request, batch, form.cleaned_data["mapping_key"])
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            return redirect("import_wait" if job else "import_preview", pk=pk)
    else:
        messages.error(request, _("Сопоставление изменилось. Откройте его заново."))
    return redirect("import_mapping", pk=pk)


@role_required(Role.DSK)
@require_http_methods(["GET", "HEAD", "POST"])
@rate_limit("imports", 5, 60)
def preview(request, pk):
    batch = owned_batch(request, pk)
    job = import_job(batch)
    if job and job.status in ACTIVE:
        return redirect("import_wait", pk=pk)
    if batch.status not in {ImportStatus.PREVIEWED, ImportStatus.COMMITTED}:
        return redirect("import_mapping", pk=pk)
    form = None
    if batch.status == ImportStatus.PREVIEWED:
        form = ImportCommitForm(request.POST if request.method == "POST" else None,
                                initial={"preview_key": batch.summary["preview_key"]})
        if request.method == "POST" and form.is_valid():
            try:
                job = request_commit(request, batch, **form.cleaned_data)
            except (IntegrityError, ValidationError) as error:
                if isinstance(error, IntegrityError):
                    error = ImportPreviewConflict()
                response = show_conflict(request, form, error)
                if response is not None:
                    return response
            else:
                if job:
                    return redirect("import_wait", pk=pk)
                messages.success(request, _("Импорт применён."))
                return redirect("import_preview", pk=pk)
    return render(request, "imports/preview.html", {"batch": batch, "form": form, "page": preview_page(request, batch)})


@role_required(Role.DSK)
@require_safe
def waiting(request, pk):
    batch = owned_batch(request, pk)
    job = import_job(batch)
    if job is None or job.status == JobStatus.DONE:
        return redirect("import_preview", pk=pk)
    return render(request, "imports/wait.html", {
        "batch": batch, "job": job, "pending": job.status in ACTIVE, "building": job.name == PREVIEW_JOB,
    })

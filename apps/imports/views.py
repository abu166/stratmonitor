from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.core.authz import authorize, role_required
from apps.core.enums import ImportStatus, JobStatus, Role
from apps.core.pagination import paginate
from apps.core.ratelimit import rate_limit
from apps.core.revisions import show_conflict
from apps.plan.models import StrategicPlan
from apps.reports.models import ReportingPeriod

from .commit import ImportPreviewConflict
from .forms import BuildPreviewForm, ExchangePlanForm, ImportCommitForm, ImportMappingForm, ImportUploadForm
from .jobs import ACTIVE, PREVIEW_JOB, import_job, request_commit, request_preview
from .mapping import ImportMapper
from .models import ImportBatch
from .permissions import can_import
from .services import import_counts, owned_batch, preview_page, reset_preview, sample_mapping_table, save_exchange_plan, save_mapping, upload_batch


@role_required(Role.DSK)
@require_http_methods(["GET", "HEAD", "POST"])
@rate_limit("imports")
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
@rate_limit("import-mapping-reads", methods=("GET", "HEAD"))
@rate_limit("imports")
def mapping(request, pk):
    batch = owned_batch(request, pk)
    if batch.status == ImportStatus.COMMITTED:
        return redirect("import_preview", pk=pk)
    job = import_job(batch)
    if job and job.status in ACTIVE:
        return redirect("import_wait", pk=pk)
    context = {"batch": batch, "error": batch.summary.get("error")}
    if batch.status in {ImportStatus.MAPPED, ImportStatus.PREVIEWED} and batch.summary.get("plan"):
        context["preview_form"] = build_preview_form(batch)
    if batch.summary.get("exchange"):
        return exchange_mapping(request, batch, context)
    try:
        table, queue_preview = sample_mapping_table(
            batch, request.GET, context=context, saving=request.method == "POST",
        )
    except ValidationError as error:
        context["error"] = " ".join(error.messages)
        return render(request, "imports/mapping.html", context)
    if table is not None:
        select = context["select"]
        index = select.cleaned_data["table"]
        header_row = select.cleaned_data.get("header_row")
        initial = ImportMapper(table.headers).initial(request.user, table.rows)
        if batch.headers == table.headers and batch.summary.get("table") == index:
            initial = batch.mapping | {"plan": batch.summary.get("plan"), "period": batch.summary.get("period")}
        initial["mapping_key"] = batch.summary.get("mapping_key")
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
                response = show_conflict(request, form, error)
                if response is not None:
                    return response
            else:
                return redirect("import_mapping", pk=pk)
    return render(request, "imports/mapping.html", context)


def exchange_mapping(request, batch, context):
    form = ExchangePlanForm(
        request.POST if request.method == "POST" else None,
        initial={key: batch.summary.get(key) for key in ("plan", "mapping_key")},
    )
    if request.method == "POST" and form.is_valid():
        try:
            save_exchange_plan(request.user, batch, **form.cleaned_data)
        except ValidationError as error:
            response = show_conflict(request, form, error)
            if response is not None:
                return response
        else:
            return redirect("import_mapping", pk=batch.pk)
    return render(request, "imports/mapping.html", context | {"exchange_form": form})


@role_required(Role.DSK)
@require_POST
@rate_limit("imports")
def generate_preview(request, pk):
    batch = owned_batch(request, pk)
    form = BuildPreviewForm(request.POST)
    if form.is_valid():
        try:
            mapping_key = form.cleaned_data["mapping_key"]
            if preview_key := form.cleaned_data["preview_key"]:
                batch = reset_preview(request.user, batch, mapping_key, preview_key)
                mapping_key = batch.summary["mapping_key"]
            job = request_preview(request, batch, mapping_key)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            return redirect("import_wait" if job else "import_preview", pk=pk)
    else:
        messages.error(request, _("Сопоставление изменилось. Откройте его заново."))
    return redirect("import_mapping", pk=pk)


def build_preview_form(batch):
    return BuildPreviewForm(initial={key: batch.summary.get(key) for key in ("mapping_key", "preview_key")})


@role_required(Role.DSK)
@require_http_methods(["GET", "HEAD", "POST"])
@rate_limit("imports")
def preview(request, pk):
    batch = owned_batch(request, pk)
    job = import_job(batch)
    if job and job.status in ACTIVE:
        return redirect("import_wait", pk=pk)
    if batch.status not in {ImportStatus.PREVIEWED, ImportStatus.COMMITTED}:
        return redirect("import_mapping", pk=pk)
    form = None
    needs_rebuild = batch.summary.get("work_conflict", False)
    selected_plan = (
        StrategicPlan.objects.filter(pk=batch.summary.get("plan")).first() if batch.summary.get("exchange") else None
    )
    if batch.status == ImportStatus.PREVIEWED:
        form = ImportCommitForm(request.POST if request.method == "POST" else None,
                                initial={"preview_key": batch.summary["preview_key"]})
        if request.method == "POST" and form.is_valid():
            try:
                job = request_commit(request, batch, **form.cleaned_data)
            except (IntegrityError, ValidationError) as error:
                if isinstance(error, IntegrityError):
                    error = ImportPreviewConflict()
                needs_rebuild = isinstance(error, ImportPreviewConflict)
                response = show_conflict(request, form, error)
                if response is not None:
                    return response
            else:
                if job:
                    return redirect("import_wait", pk=pk)
                messages.success(request, _("Импорт применён."))
                return redirect("import_preview", pk=pk)
    errors_only = request.GET.get("errors") == "1"
    confirming = form is not None and (request.method == "POST" or request.GET.get("confirm") == "1")
    period_id = batch.summary.get("period")
    reporting_period = ReportingPeriod.objects.filter(pk=period_id).first() if period_id else None
    return render(request, "imports/preview.html", {
        "batch": batch, "form": form, "page": preview_page(request, batch, errors_only=errors_only),
        "selected_plan": selected_plan, "errors_only": errors_only,
        "confirming": confirming,
        "needs_rebuild": needs_rebuild,
        "rebuild_form": build_preview_form(batch) if form and batch.summary.get("mapping_key") else None,
        "apply_counts": import_counts(batch), "reporting_period": reporting_period,
    })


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


@role_required(Role.DSK)
@require_safe
def work_status(request, pk):
    batch = owned_batch(request, pk)
    job = import_job(batch)
    if not job or job.status == JobStatus.DONE:
        status = _("Предпросмотр готов.") if batch.status != ImportStatus.COMMITTED else _("Импорт применён.")
        destination = reverse(
            "import_preview" if batch.status in {ImportStatus.PREVIEWED, ImportStatus.COMMITTED} else "import_mapping",
            args=[pk],
        )
    elif job.status in ACTIVE:
        status, destination = job.get_status_display(), None
    else:
        status = batch.summary.get("work_error") or _("Не удалось обработать импорт. Повторите попытку.")
        destination = reverse("import_mapping" if job.name == PREVIEW_JOB else "import_preview", args=[pk])
    return JsonResponse({"status": status, "destination": destination}, headers={"Cache-Control": "no-store"})

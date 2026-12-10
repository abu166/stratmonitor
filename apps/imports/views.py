from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.authz import authorize, role_required
from apps.core.enums import ImportStatus, Role
from apps.core.pagination import paginate
from apps.core.ratelimit import rate_limit

from .commit import ImportCommitter
from .forms import BuildPreviewForm, ImportCommitForm, ImportMappingForm, ImportUploadForm, SelectTableForm
from .mapping import ImportMapper
from .models import ImportBatch
from .permissions import can_import
from .readers import batch_reader
from .services import build_preview, owned_batch, preview_page, record_failure, save_mapping, upload_batch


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
    context = {"batch": batch, "error": batch.summary.get("error")}
    if batch.status == ImportStatus.MAPPED:
        context["preview_form"] = BuildPreviewForm(initial={"mapping_key": batch.summary["mapping_key"]})
    try:
        with batch_reader(batch) as (reader, source):
            context["select"] = select = SelectTableForm(request.GET or None, choices=reader.choices(source))
            if select.is_bound and select.is_valid():
                index = select.cleaned_data["table"]
                table = reader.table(source, index, headers_only=True)
    except ValidationError as error:
        context["error"] = " ".join(error.messages)
        return render(request, "imports/mapping.html", context)
    if select.is_bound and select.is_valid():
        initial = ImportMapper(table.headers).initial(request.user)
        if batch.headers == table.headers and batch.summary.get("table") == index:
            initial = batch.mapping | {"plan": batch.summary.get("plan"), "period": batch.summary.get("period")}
        context["form"] = form = ImportMappingForm(
            request.POST if request.method == "POST" else None, headers=table.headers, initial=initial,
        )
        context["mapping_url"] = f"{reverse('import_mapping', args=[pk])}?table={index}"
        if request.method == "POST" and form.is_valid():
            try:
                save_mapping(request.user, batch, table.headers, index, form.cleaned_data, form.mapping)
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
            build_preview(request.user, batch, form.cleaned_data["mapping_key"])
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            return redirect("import_preview", pk=pk)
    else:
        messages.error(request, _("Сопоставление изменилось. Откройте его заново."))
    return redirect("import_mapping", pk=pk)


@role_required(Role.DSK)
@require_http_methods(["GET", "HEAD", "POST"])
@rate_limit("imports", 5, 60)
def preview(request, pk):
    batch = owned_batch(request, pk)
    if batch.status not in {ImportStatus.PREVIEWED, ImportStatus.COMMITTED}:
        return redirect("import_mapping", pk=pk)
    form = None
    if batch.status == ImportStatus.PREVIEWED:
        form = ImportCommitForm(request.POST if request.method == "POST" else None,
                                initial={"preview_key": batch.summary["preview_key"]})
        if request.method == "POST" and form.is_valid():
            try:
                ImportCommitter(request).commit(batch, **form.cleaned_data)
            except IntegrityError:
                record_failure(batch, ImportStatus.PREVIEWED, "preview_key", str(form.cleaned_data["preview_key"]),
                               _("Данные изменились. Сформируйте предпросмотр заново."))
                return redirect("import_mapping", pk=pk)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, _("Импорт применён."))
                return redirect("import_preview", pk=pk)
    return render(request, "imports/preview.html", {"batch": batch, "form": form, "page": preview_page(request, batch)})

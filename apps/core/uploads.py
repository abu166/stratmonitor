from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import RequestDataTooBig, TooManyFilesSent
from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from django.http import HttpResponse, QueryDict
from django.template.loader import render_to_string
from django.urls import Resolver404, resolve, reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_safe

from .typography import russian_count


MIB = 1024**2


def upload_limits_hint():
    count = settings.DATA_UPLOAD_MAX_NUMBER_FILES
    return _("На запрос: до %(files)s общим размером до %(size)s МБ.") % {
        "files": russian_count(count, _("файла"), _("файлов"), _("файлов")),
        "size": settings.STRATMONITOR["upload_total_mb"],
    }


class AggregateUploadLimit(FileUploadHandler):
    def __init__(self, request):
        super().__init__(request)
        self.received = 0
        self.limit = settings.STRATMONITOR["upload_total_mb"] * MIB

    def receive_data_chunk(self, raw_data, start):
        self.received += len(raw_data)
        if self.received > self.limit:
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size):
        return None


class UploadLimitsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            budget = settings.STRATMONITOR["upload_total_mb"] * MIB + settings.DATA_UPLOAD_MAX_MEMORY_SIZE
            if length > budget:
                return too_large(request)
            if request.content_type == "multipart/form-data":
                aggregate = AggregateUploadLimit(request)
                request.upload_handlers.insert(0, aggregate)
                try:
                    # Parse before CSRF so an oversized submission produces the same 413 in development.
                    _ = request.POST
                except (RequestDataTooBig, TooManyFilesSent):
                    return too_large(request)
                if aggregate.received > aggregate.limit:
                    return too_large(request)
        return self.get_response(request)


@require_safe
def edge_too_large(request):
    try:
        source = urlsplit(request.headers.get("X-Upload-Source", ""))
    except ValueError:
        return too_large(request)
    if source.scheme or source.netloc or not source.path.startswith("/"):
        return too_large(request)
    return too_large(request, path=source.path, query=QueryDict(source.query))


def too_large(request, *, path=None, query=None):
    from apps.plan.navigation import report_post_back_url

    try:
        match = resolve(path or request.path_info)
    except Resolver404:
        match = None
    # The upload body may have been rejected before its form fields were parsed.
    back_url = report_post_back_url(request, match, query=request.GET if query is None else query)
    if match and match.url_name == "imports":
        back_url = reverse("imports")
    return HttpResponse(render_to_string("413.html", {
        "upload_limits": upload_limits_hint(), "back_url": back_url or reverse("home"),
    }), status=413)

from django.conf import settings
from django.core.exceptions import RequestDataTooBig, TooManyFilesSent
from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.translation import gettext as _


MIB = 1024**2


def upload_limits_hint():
    return _("На запрос: до %(count)s файлов общим размером до %(size)s МБ.") % {
        "count": settings.DATA_UPLOAD_MAX_NUMBER_FILES, "size": settings.STRATMONITOR["upload_total_mb"],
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
                return too_large()
            if request.content_type == "multipart/form-data":
                aggregate = AggregateUploadLimit(request)
                request.upload_handlers.insert(0, aggregate)
                try:
                    # Parse before CSRF so an oversized submission produces the same 413 in development.
                    request.POST
                except (RequestDataTooBig, TooManyFilesSent):
                    return too_large()
                if aggregate.received > aggregate.limit:
                    return too_large()
        return self.get_response(request)


def too_large():
    return HttpResponse(render_to_string("413.html", {"upload_limits": upload_limits_hint()}), status=413)

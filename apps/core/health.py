from concurrent.futures import Future, TimeoutError
from threading import Lock, Thread

from django.db import connections
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_safe

PROBE_PATHS = {"/healthz", "/readyz"}
PROBE_TIMEOUT = 3
probe_lock = Lock()
inflight_probe = None


def probe_database():
    # Isolate short probe timeouts and connections from request and worker transactions.
    database = connections["default"].copy()
    options = database.settings_dict["OPTIONS"]
    if database.vendor == "postgresql":
        options["connect_timeout"] = 2
        options["options"] = f"{options.get('options', '')} -c statement_timeout=1000 -c lock_timeout=1000"
    elif database.vendor == "sqlite":
        options["timeout"] = 1
    try:
        database.ensure_connection()
        return bool(database.introspection.table_names()) if database.vendor == "sqlite" else database.is_usable()
    finally:
        database.close()


def run_probe(result):
    try:
        ready = probe_database()
    except Exception:
        ready = False
    result.set_result(ready)


def database_ready():
    # Concurrent requests share one probe even if its DNS lookup stalls.
    global inflight_probe
    with probe_lock:
        if inflight_probe is None or inflight_probe.done():
            inflight_probe = Future()
            try:
                Thread(target=run_probe, args=(inflight_probe,), daemon=True).start()
            except RuntimeError:
                inflight_probe.set_result(False)
        result = inflight_probe
    try:
        return result.result(timeout=PROBE_TIMEOUT)
    except TimeoutError:
        return False


def probe_response(ok):
    return HttpResponse("ok\n" if ok else "unavailable\n", status=200 if ok else 503,
                        content_type="text/plain", headers={"Cache-Control": "no-store"})


@csrf_exempt
@require_safe
def healthz(request):
    return probe_response(True)


@csrf_exempt
@require_safe
def readyz(request):
    return probe_response(database_ready())

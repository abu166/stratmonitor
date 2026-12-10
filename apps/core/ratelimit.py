from contextlib import contextmanager
from functools import wraps
from hashlib import sha256
from ipaddress import ip_address
from threading import Lock
from time import time

from django.conf import settings
from django.core.cache import cache, caches
from django.core.cache.backends.filebased import FileBasedCache
from django.http import HttpResponse
from django.utils.translation import gettext as _

_LOCKS = tuple(Lock() for _ in range(64))


def client_ip(request):
    address = request.META.get("REMOTE_ADDR", "")
    if settings.TRUST_PROXY_CLIENT_IP:
        address = request.META.get("HTTP_X_REAL_IP", address)
    try:
        return str(ip_address(address))
    except ValueError:
        return None


@contextmanager
def bucket_lock(bucket):
    if isinstance(caches["default"], FileBasedCache):
        import fcntl

        directory = settings.RATE_LIMIT_CACHE_DIR / "locks"
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / str(bucket)).open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
    else:
        with _LOCKS[bucket]:
            yield


def rate_limit(action, limit, seconds, *, identity=None, cost=None,
               methods=("POST", "PUT", "PATCH", "DELETE")):
    def decorator(view):
        @wraps(view)
        def limited(request, *args, **kwargs):
            if request.method not in methods:
                return view(request, *args, **kwargs)
            units = cost(request) if cost else 1
            if not units:
                return view(request, *args, **kwargs)
            actor = identity(request) if identity else request.user.pk or client_ip(request)
            digest = sha256(f"{action}:{actor}".encode()).hexdigest()
            key = f"throttle:{digest}"
            with bucket_lock(int(digest[:2], 16) % len(_LOCKS)):
                now = time()
                recent = [stamp for stamp in cache.get(key, ()) if stamp > now - seconds]
                if len(recent) + units > limit:
                    response = HttpResponse(_("Слишком много запросов. Повторите попытку позже."), status=429)
                    if units <= limit:
                        expires = recent[len(recent) + units - limit - 1] + seconds
                        response["Retry-After"] = str(max(1, int(expires - now) + 1))
                    return response
                cache.set(key, [*recent, *([now] * units)], timeout=seconds)
            return view(request, *args, **kwargs)
        return limited
    return decorator

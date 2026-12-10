from datetime import datetime, UTC
from functools import wraps
from hashlib import sha256
from ipaddress import ip_address
from time import time

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import RateLimitBucket


def client_ip(request):
    remote = request.META.get("REMOTE_ADDR", "")
    addresses = (remote,)
    if settings.TRUST_PROXY_CLIENT_IP:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        # The trusted edge sets X-Real-IP or supplies the rightmost forwarded hop.
        addresses = (request.META.get("HTTP_X_REAL_IP", ""), forwarded.rsplit(",", 1)[-1], remote)
    for address in addresses:
        try:
            return str(ip_address(address.strip()))
        except ValueError:
            continue
    return None


def bucket_key(action, actor):
    return sha256(f"{action}:{actor}".encode()).hexdigest()


def _retry_after(recent, units, limit, seconds, now):
    over = len(recent) + units - limit
    if over > 0:
        expires = recent[over - 1] + seconds
        return max(1, int(expires - now) + 1)
    return None


def retry_after(key, limit, seconds):
    stamps = RateLimitBucket.objects.filter(pk=key).values_list("stamps", flat=True).first()
    now = time()
    recent = [stamp for stamp in stamps or [] if stamp > now - seconds]
    return _retry_after(recent, 1, limit, seconds, now)


@transaction.atomic
def consume(key, units, limit, seconds):
    # PostgreSQL locks the bucket row; SQLite starts an IMMEDIATE transaction.
    bucket, _created = RateLimitBucket.objects.select_for_update().get_or_create(
        pk=key, defaults={"expires_at": timezone.now},
    )
    now = time()
    recent = [stamp for stamp in bucket.stamps if stamp > now - seconds]
    wait = _retry_after(recent, units, limit, seconds, now)
    if wait is not None:
        return wait
    bucket.stamps = [*recent, *([now] * units)]
    bucket.expires_at = datetime.fromtimestamp(now + seconds, UTC)
    bucket.save(update_fields=["stamps", "expires_at"])
    return None


def prune_expired_buckets():
    RateLimitBucket.objects.filter(expires_at__lte=timezone.now()).delete()


def rate_limited_response(wait=None):
    response = HttpResponse(_("Слишком много запросов. Повторите попытку позже."), status=429)
    if wait is not None:
        response["Retry-After"] = str(wait)
    return response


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
            if units > limit:
                return rate_limited_response()
            wait = consume(bucket_key(action, actor), units, limit, seconds)
            if wait is not None:
                return rate_limited_response(wait)
            return view(request, *args, **kwargs)
        return limited
    return decorator

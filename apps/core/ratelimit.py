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
    address = request.META.get("REMOTE_ADDR", "")
    if settings.TRUST_PROXY_CLIENT_IP:
        address = request.META.get("HTTP_X_REAL_IP", address)
    try:
        return str(ip_address(address))
    except ValueError:
        return None


@transaction.atomic
def consume(key, units, limit, seconds):
    # PostgreSQL locks the bucket row; SQLite starts an IMMEDIATE transaction.
    bucket, _created = RateLimitBucket.objects.select_for_update().get_or_create(
        pk=key, defaults={"expires_at": timezone.now},
    )
    now = time()
    recent = [stamp for stamp in bucket.stamps if stamp > now - seconds]
    if len(recent) + units > limit:
        expires = recent[len(recent) + units - limit - 1] + seconds
        return max(1, int(expires - now) + 1)
    bucket.stamps = [*recent, *([now] * units)]
    bucket.expires_at = datetime.fromtimestamp(now + seconds, UTC)
    bucket.save(update_fields=["stamps", "expires_at"])
    return None


def prune_expired_buckets():
    RateLimitBucket.objects.filter(expires_at__lte=timezone.now()).delete()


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
            retry_after = consume(digest, units, limit, seconds) if units <= limit else None
            if units > limit or retry_after is not None:
                response = HttpResponse(_("Слишком много запросов. Повторите попытку позже."), status=429)
                if retry_after is not None:
                    response["Retry-After"] = str(retry_after)
                return response
            return view(request, *args, **kwargs)
        return limited
    return decorator

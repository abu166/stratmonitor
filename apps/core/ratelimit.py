from datetime import datetime, UTC
from functools import wraps
from hashlib import sha256
from ipaddress import ip_address
from time import time

from django.conf import settings
from django.db import transaction
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from .locking import for_update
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
    bucket, _created = for_update(RateLimitBucket.objects.all()).get_or_create(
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


def rate_limited_response(wait=None, *, request, action):
    from apps.plan.navigation import report_post_back_url

    match = request.resolver_match
    retry_url = report_post_back_url(request, match)
    if action.startswith("import") and match:
        if match.url_name == "import_generate_preview":
            retry_url = reverse("import_mapping", args=[match.kwargs["pk"]])
        else:
            retry_url = request.get_full_path()
    elif action == "login":
        retry_url = reverse("accounts:login")
    elif action in {"password-link-request", "set-password"}:
        retry_url = reverse("accounts:password_request")
    elif action == "password-reset" and match:
        retry_url = reverse("adminpanel:users_edit", args=[match.kwargs["pk"]])
    elif action == "exports":
        retry_url = reverse("exports")
    if retry_url is None and request.method in {"GET", "HEAD"}:
        retry_url = request.get_full_path()
    response = render(request, "429.html", {
        "retry_after": wait, "retry_url": retry_url, "choose_file": action in {"imports", "uploads"},
    }, status=429)
    if wait is not None:
        response["Retry-After"] = str(wait)
    return response


def rate_limit(action, *, identity=None, cost=None,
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
            limit, seconds = settings.STRATMONITOR["rate_limits"][action]
            if units > limit:
                return rate_limited_response(request=request, action=action)
            wait = consume(bucket_key(action, actor), units, limit, seconds)
            if wait is not None:
                return rate_limited_response(wait, request=request, action=action)
            return view(request, *args, **kwargs)
        return limited
    return decorator

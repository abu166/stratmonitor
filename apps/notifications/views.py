from django.contrib.auth.decorators import login_required
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.core.authz import authorize

from .forms import MarkAllReadForm, MarkReadForm
from .models import Notification
from .permissions import can_mark_all_read, can_mark_read, visible_notifications


def back(request):
    target = request.POST.get("next")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return redirect("home")


@login_required
@require_POST
def mark_read(request, pk):
    items = visible_notifications(request.user)
    item = get_object_or_404(items, pk=pk)
    authorize(request.user, can_mark_read, item)
    if MarkReadForm(request.POST).is_valid():
        unread_visible(request.user).filter(pk=item.pk).update(read_at=timezone.now())
    return back(request)


@login_required
@require_POST
def mark_all_read(request):
    authorize(request.user, can_mark_all_read)
    if MarkAllReadForm(request.POST).is_valid():
        unread_visible(request.user).update(read_at=timezone.now())
    return back(request)


def unread_visible(user):
    visible = visible_notifications(user, include_digest_entries=False).filter(pk=OuterRef("pk"))
    return Notification.objects.filter(Exists(visible), user_id=user.pk, read_at__isnull=True)

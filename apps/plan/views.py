from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_safe

from apps.chat.permissions import with_chat_access
from apps.core.authz import role_required
from apps.core.enums import Role
from apps.core.pagination import paginate
from apps.reports.deadlines import DeadlineResolver

from .card import card_context
from .forms import EventFilterForm
from .models import Event, EventAssignee
from .permissions import can_assign_responsible, can_manage_event
from .queries import event_list
from .tasks import task_groups
from .visibility import assignment_types


@login_required
@require_safe
def index(request):
    visible = Event.objects.visible_to(request.user)
    period = DeadlineResolver.current_period()
    form = EventFilterForm(request.GET, events=visible, current_period=period)
    form.is_valid()
    assignments = EventAssignee.objects.select_related("responsible_user").prefetch_related("assignable")
    department_id = getattr(form.cleaned_data.get("department"), "pk", None)
    if department_id:
        department_type, _ = assignment_types()
        assignments = assignments.filter(assignable_type=department_type, assignable_id=department_id)
    rows = event_list(visible, form, period).prefetch_related(Prefetch(
        "assignees", queryset=assignments.order_by("-is_lead", "pk"), to_attr="report_assignees",
    ))
    page = paginate(request, rows)
    for event in page:
        event.responsible_rows = [
            (assignment, can_assign_responsible(request.user, assignment, event_is_visible=True))
            for assignment in event.report_assignees
        ]
    return render(request, "events/list.html", {
        "page": page, "form": form,
        "can_manage": can_manage_event(request.user), "period": form.cleaned_data.get("period") or period,
    })


@login_required
@require_safe
def detail(request, pk):
    visible = Event.objects.visible_to(request.user).select_related("direction")
    event = get_object_or_404(with_chat_access(visible, request.user), pk=pk)
    return render_card(request, event, tab=request.GET.get("tab", "report"))


def render_card(request, event, *, tab, period=None, forms=None):
    context = card_context(request, event, tab=tab, period=period, forms=forms)
    return render(request, "events/detail.html", context)


@role_required(Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL)
@require_safe
def tasks(request):
    return render(request, "events/tasks.html", {"groups": task_groups(request)})

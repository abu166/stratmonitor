from urllib.parse import urlsplit
from uuid import uuid4

from django.test import Client
from django.urls import Resolver404, resolve


class FormClient(Client):
    """Supply a fresh form's write metadata in tests focused on other behavior."""

    def post(self, path, data=None, *args, **kwargs):
        try:
            route = resolve(urlsplit(path).path)
        except Resolver404:
            return super().post(path, data, *args, **kwargs)
        fields = dict(data or {})
        if route.view_name in {"plan:chat:post", "exports", "export_regenerate", "personal:create"}:
            name = f"export-{route.kwargs['pk']}-token" if route.view_name == "export_regenerate" else "token"
            fields.setdefault(name, str(uuid4()))
        revision = self.revision_field(route)
        if revision is not None:
            name, queryset = revision
            if name not in fields:
                fields[name] = queryset.values_list("revision", flat=True).first() or 0
        return super().post(path, fields, *args, **kwargs)

    @staticmethod
    def revision_field(route):
        from apps.accounts.models import Department, User
        from apps.calendar_app.models import PersonalEvent
        from apps.core.models import SystemSettings
        from apps.plan.models import Event
        from apps.reports.models import EventReport, ReportingPeriod

        name = route.view_name
        pk = route.kwargs.get("pk")
        if name.startswith("plan:reports:"):
            action = name.rsplit(":", 1)[-1]
            if action == "delete_attachment":
                reports = EventReport.objects.filter(attachments__pk=route.kwargs["attachment_id"])
            else:
                reports = EventReport.objects.filter(event_id=pk, reporting_period_id=route.kwargs.get("period_id"))
            prefix = f"{action}-" if action in {"status", "return"} else ""
            return f"{prefix}revision", reports
        if name in {"plan:edit", "plan:delete", "plan:responsible"}:
            return "revision", Event.objects.filter(pk=pk)
        if name in {"personal:edit", "personal:delete"}:
            return "revision", PersonalEvent.objects.filter(pk=pk)
        if name == "adminpanel:settings":
            return "revision", SystemSettings.objects.filter(pk=1)
        if name.startswith("adminpanel:"):
            action = name.rsplit(":", 1)[-1]
            for prefix, model in (
                ("users_", User), ("departments_", Department), ("periods_", ReportingPeriod),
            ):
                if action in {f"{prefix}edit", f"{prefix}delete"}:
                    return "revision", model.objects.filter(pk=pk)
            if action in {"password_link", "end_sessions"}:
                return "revision", User.objects.filter(pk=pk)
            if action in {"close_period", "reopen_period"}:
                return "revision", ReportingPeriod.objects.filter(pk=pk)
        return None

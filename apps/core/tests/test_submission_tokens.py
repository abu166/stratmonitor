from datetime import timedelta
from uuid import uuid4

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.calendar_app.models import PersonalEvent
from apps.core.enums import Role
from apps.core.jobs import Job
from apps.core.tests.factories import make_event, make_export, make_personal_event, make_user
from apps.exports.models import Export
from apps.core.tests.state import STALE_REVISION


@override_settings(JOBS_EAGER=False)
class SubmissionTokenTests(TestCase):
    def setUp(self):
        self.actor = make_user(role=Role.DSK)
        self.client.force_login(self.actor)

    def test_chat_replay_keeps_original_message_and_notification(self):
        event = make_event()
        card = reverse("plan:detail", args=[event.pk], query={"tab": "chat"})
        token = self.client.get(card).context["chat_form"]["token"].value()
        post = reverse("plan:chat:post", args=[event.pk])
        first = self.client.post(post, {"body": "Первое сообщение", "token": token})
        replay = self.client.post(post, {"body": "Повторная отправка", "token": token})
        self.assertEqual((first.status_code, replay.status_code, replay.url), (302, 302, first.url))
        self.assertEqual(event.messages.get().body, "Первое сообщение")
        self.assertEqual(event.created_by.notifications.filter(kind="NewChatMessage", event=event).count(), 1)

    def test_personal_create_replay_returns_same_event_even_after_deletion(self):
        create = reverse("personal:create")
        token = self.client.get(create).context["form"]["token"].value()
        payload = {"token": token, "title": "Личная встреча", "starts_at": "2026-12-15T16:00"}
        first = self.client.post(create, payload)
        event = PersonalEvent.objects.get()
        self.assertRedirects(first, reverse("personal:detail", args=[event.pk]))
        self.assertRedirects(self.client.post(create, payload | {"title": "Другое название"}), first.url)
        self.assertEqual(PersonalEvent.objects.get().title, "Личная встреча")
        delete = reverse("personal:delete", args=[event.pk])
        self.assertEqual(self.client.post(delete, {"revision": event.revision}).status_code, 302)
        self.assertRedirects(self.client.post(create, payload), first.url, fetch_redirect_response=False)
        self.assertFalse(PersonalEvent.objects.exists())

    def test_calendar_edit_open_before_reminder_does_not_overwrite_it(self):
        now = timezone.now()
        event = make_personal_event(self.actor, starts_at=now, remind_at=now - timedelta(minutes=1))
        edit = reverse("personal:edit", args=[event.pk])
        revision = self.client.get(edit).context["form"]["revision"].value()
        call_command("personal_reminders")
        event.refresh_from_db()
        stamped = event.reminded_at
        self.assertIsNotNone(stamped)
        self.assertGreater(event.revision, revision)
        call_command("personal_reminders")
        response = self.client.post(edit, {"revision": revision, "title": "Перенос", "starts_at": "2026-12-16T11:00"})
        self.assertContains(response, STALE_REVISION)
        event.refresh_from_db()
        self.assertEqual(event.reminded_at, stamped)
        self.assertEqual(self.actor.notifications.filter(personal_event=event).count(), 1)

    def test_export_and_regeneration_replays_do_not_enqueue_again(self):
        url = reverse("exports")
        token = self.client.get(url).context["form"]["token"].value()
        payload = {"format": "xlsx", "start": "2026-01-01", "end": "2026-12-31", "token": token}
        response = self.client.post(url, payload)
        queued = reverse("exports", query={"queued": Export.objects.get().pk})
        self.assertRedirects(response, queued)
        self.assertRedirects(self.client.post(url, payload | {"format": "docx"}), queued)
        self.assertEqual(Export.objects.get().format, "xlsx")
        self.assertEqual(Job.objects.filter(name="generate_export").count(), 1)
        source = make_export(self.actor, status="done", filters={"start": "2026-01-01", "end": "2026-12-31"})
        regenerate = reverse("export_regenerate", args=[source.pk])
        for export, form in self.client.get(url).context["rows"]:
            if export.pk == source.pk:
                data = {form["token"].html_name: form["token"].value()}
                break
        response = self.client.post(regenerate, data)
        queued = reverse("exports", query={"queued": Export.objects.latest("pk").pk})
        self.assertRedirects(response, queued)
        self.assertRedirects(self.client.post(regenerate, data), queued)
        self.assertEqual(Export.objects.count(), 3)
        self.assertEqual(Job.objects.filter(name="generate_export").count(), 2)

    def test_same_token_can_be_used_by_two_different_actors(self):
        create = reverse("personal:create")
        payload = {"token": uuid4(), "title": "Личная встреча", "starts_at": "2026-12-15T16:00"}
        self.assertEqual(self.client.post(create, payload).status_code, 302)
        other = make_user()
        self.client.force_login(other)
        self.assertEqual(self.client.post(create, payload).status_code, 302)
        self.assertCountEqual(PersonalEvent.objects.values_list("user_id", flat=True), [self.actor.pk, other.pk])

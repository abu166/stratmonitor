from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.core.tests.form_client import FormClient
from apps.chat.models import EventMessage
from apps.core.tests.state import persisted_state
from apps.core.enums import Role
from apps.core.tests.factories import make_assignee, make_department, make_event, make_message, make_observer, make_user
from apps.notifications.models import Notification


class EventChatTests(TestCase):
    client_class = FormClient

    @classmethod
    def setUpTestData(cls):
        department = make_department()
        cls.event = make_event()
        cls.responsible = make_user(department=department)
        cls.staff = make_user(department=department)
        cls.head = make_user(role=Role.DEPT_HEAD, department=department)
        cls.official = make_user(role=Role.OFFICIAL)
        cls.admin = make_user(role=Role.ADMIN)
        cls.leader = make_user(role=Role.LEADERSHIP)
        cls.outsider = make_user(department=make_department())
        cls.observer = make_user()
        make_assignee(cls.event, department, responsible_user=cls.responsible)
        make_assignee(cls.event, cls.official)
        make_observer(cls.event, cls.observer)

    def setUp(self):
        self.detail = reverse("plan:detail", args=[self.event.pk], query={"tab": "chat"})
        self.updates = reverse("plan:chat:updates", args=[self.event.pk])
        self.post = reverse("plan:chat:post", args=[self.event.pk])

    def test_read_and_write_participation(self):
        private = make_message(self.event, self.official, body="Закрытое сообщение №1243")
        for user, expected in ((self.staff, 403), (self.outsider, 404), (self.admin, 403)):
            with self.subTest(user=user.email):
                self.client.force_login(user)
                before = persisted_state()
                for url in (self.detail, self.updates):
                    response = self.client.get(url)
                    self.assertNotContains(response, private.body, status_code=expected)
                    self.assertNotContains(response, '"messages"', status_code=expected)
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(self.post, {"body": "Сообщение"})
                self.assertNotContains(response, private.body, status_code=expected)
                self.assertEqual(persisted_state(), before)
        make_observer(self.event, self.admin)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.detail), private.body)
        self.assertEqual(self.client.get(self.updates).status_code, 200)
        before = persisted_state()
        self.assertEqual(self.client.post(self.post, {"body": "Сообщение"}).status_code, 403)
        self.assertEqual(persisted_state(), before)
        for user in (self.responsible, self.head, self.official, self.observer, self.leader, self.event.created_by):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.updates).status_code, 200)
            self.assertEqual(self.client.post(self.post, {"body": "Сообщение"}).status_code, 302)

    def test_escape_chat_and_poll_after_cursor(self):
        first = make_message(self.event, self.head)
        self.client.force_login(self.responsible)
        payload = "<script>alert(1)</script>\nНовая строка"
        self.assertEqual(self.client.post(self.post, {"body": payload}).status_code, 302)
        content = self.client.get(self.detail)
        self.assertNotContains(content, "<script>alert(1)</script>")
        self.assertContains(content, "&lt;script&gt;alert(1)&lt;/script&gt;<br>Новая строка")
        data = self.client.get(self.updates, {"after": first.pk}).json()["messages"]
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["body"], payload)
        self.assertEqual(self.client.get(self.updates, {"after": "-1"}).status_code, 400)

    def test_chat_notifications_are_database_only_and_deduplicated(self):
        self.client.force_login(self.responsible)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.post, {"body": "Новая информация"})
            self.client.post(self.post, {"body": "Дополнение"})
        rows = Notification.objects.filter(event=self.event, kind="NewChatMessage").values_list("user_id", flat=True)
        self.assertCountEqual(rows, [self.head.pk, self.official.pk, self.observer.pk, self.leader.pk, self.event.created_by_id])
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(self.client.get(self.post).status_code, 405)
        self.assertContains(self.client.post(self.post, {"body": " "}), "Обязательное поле.")
        for _ in range(17):
            self.assertEqual(self.client.post(self.post, {"body": "Уточнение"}).status_code, 302)
        before = persisted_state()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertContains(self.client.post(self.post, {"body": "Уточнение"}), "Слишком много запросов", status_code=429)
        self.assertEqual(persisted_state(), before)


    def test_chat_history_is_paged_by_message_cursor_and_only_latest_page_polls(self):
        messages = [make_message(self.event, self.head, body=f"Сообщение №{number}") for number in range(53)]
        self.client.force_login(self.responsible)
        response = self.client.get(self.detail)
        self.assertEqual(response.context["chat_messages"], messages[-50:])
        self.assertContains(response, "Показать ранее")
        self.assertContains(response, "chat-poll-url")
        cursor_url = response.context["chat_older_url"]
        new = make_message(self.event, self.head, body="Ответ после загрузки страницы")
        earlier = self.client.get(cursor_url)
        self.assertEqual(earlier.context["chat_messages"], messages[:3])
        self.assertNotContains(earlier, "Показать ранее")
        self.assertNotContains(earlier, "chat-poll-url")
        self.assertContains(earlier, "К последним сообщениям")
        self.assertEqual([item["id"] for item in self.client.get(self.updates, {"after": messages[-1].pk})
                          .json()["messages"]], [str(new.pk)])

    def test_poll_renders_the_endpoint_payload_as_literal_dom_text(self):
        import shutil
        import subprocess
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from django.conf import settings

        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js unavailable")
        body = '<img src=x onerror="alert(1)">\n<script>alert(2)</script>'
        author = make_user(first_name="<svg onload=alert(3)>")
        message = make_message(self.event, author, body=body)
        self.client.force_login(self.responsible)
        response = self.client.get(self.updates)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["messages"][0]["body"], body)
        self.assertEqual(response.json()["messages"][0]["id"], str(message.pk))
        with TemporaryDirectory() as directory:
            payload = Path(directory) / "poll.json"
            payload.write_bytes(response.content)
            command = subprocess.run(
                [node, str(Path(__file__).with_name("poll_dom.mjs")), str(payload)],
                cwd=settings.BASE_DIR, capture_output=True, text=True, timeout=5,
            )
        self.assertEqual(command.returncode, 0, command.stderr)

    def test_post_uses_authenticated_author_and_scoped_event(self):
        self.client.force_login(self.observer)
        foreign = make_event()
        response = self.client.post(self.post, {
            "body": "Новое сообщение", "user": self.official.pk, "user_id": self.official.pk,
            "event": foreign.pk, "event_id": foreign.pk,
        })
        self.assertEqual(response.status_code, 302)
        message = EventMessage.objects.get()
        self.assertEqual((message.body, message.user_id, message.event_id),
                         ("Новое сообщение", self.observer.pk, self.event.pk))

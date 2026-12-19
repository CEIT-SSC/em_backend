from io import BytesIO
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase
from django.utils import timezone
from openpyxl import load_workbook

from .admin import PresentationAdmin, export_presentation_enrollments, send_presentation_reminder
from .models import Event, Presentation, PresentationEnrollment, SoloCompetition


class PresentationReminderEmailTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user_model = get_user_model()
        self.admin_user = self.user_model.objects.create_superuser(
            email="admin@ceit-ssc.ir",
            password="admin-password",
        )
        self.participant = self.user_model.objects.create_user(
            email="student@aut.ac.ir",
            first_name="علی",
            last_name="رضایی",
            is_active=True,
            sky_username="SSC12345",
            sky_password="PASS9876",
        )
        self.event = Event.objects.create(
            id=202610,
            title="آینده وب",
            description="وبینار آینده وب",
            start_date=timezone.now(),
            end_date=timezone.now() + timedelta(days=1),
            is_active=True,
            landing_url="https://ceit-ssc.ir",
            manager="انجمن علمی کامپیوتر",
        )
        self.online_pres = Presentation.objects.create(
            event=self.event,
            title="وبینار: وب به کجا می‌رود؟",
            description="بررسی معماری‌های مدرن وب",
            is_online=True,
            online_link="https://www.skyroom.online/ch/ceit-ssc/web-future",
            start_time=timezone.now() + timedelta(hours=2),
            end_time=timezone.now() + timedelta(hours=4),
        )
        self.offline_pres = Presentation.objects.create(
            event=self.event,
            title="کارگاه حضوری معماری بک‌اند",
            description="کارگاه عملی",
            is_online=False,
            location="آمفی‌تئاتر مرکزی دانشگاه صنعتی امیرکبیر",
            start_time=timezone.now() + timedelta(days=1),
            end_time=timezone.now() + timedelta(days=1, hours=2),
        )
        self.second_online_pres = Presentation.objects.create(
            event=self.event,
            title="نشست فریم‌ورک‌های نسل جدید",
            description="نشست تخصصی",
            is_online=True,
            online_link="https://www.skyroom.online/ch/ceit-ssc/next-frameworks",
            start_time=timezone.now() + timedelta(days=2),
            end_time=timezone.now() + timedelta(days=2, hours=2),
        )

    def _make_request(self):
        request = self.factory.post("/admin/events/presentation/")
        request.user = self.admin_user
        request.session = "session"
        request._messages = FallbackStorage(request)
        return request

    @patch("events.admin.send_email_async_task")
    def test_single_online_presentation_includes_room_link_and_credentials(self, mock_send):
        PresentationEnrollment.objects.create(
            user=self.participant,
            presentation=self.online_pres,
            status=PresentationEnrollment.STATUS_COMPLETED_OR_FREE,
        )
        qs = Presentation.objects.filter(pk=self.online_pres.pk)
        send_presentation_reminder(PresentationAdmin(Presentation, None), self._make_request(), qs)

        mock_send.assert_called_once()
        subject, recipients = mock_send.call_args[0][:2]
        html = mock_send.call_args[1]["html_content"]
        self.assertEqual(recipients, ["student@aut.ac.ir"])
        self.assertIn(self.online_pres.title, subject)
        self.assertIn("cid:ssc_logo", html)
        self.assertIn(self.online_pres.online_link, html)
        self.assertIn("SSC12345", html)
        self.assertIn("PASS9876", html)
        self.assertNotIn("مشاهده لینک در داشبورد", html)

    @patch("events.admin.send_email_async_task")
    def test_single_offline_presentation_omits_online_link_and_credentials(self, mock_send):
        PresentationEnrollment.objects.create(
            user=self.participant,
            presentation=self.offline_pres,
            status=PresentationEnrollment.STATUS_COMPLETED_OR_FREE,
        )
        qs = Presentation.objects.filter(pk=self.offline_pres.pk)
        send_presentation_reminder(PresentationAdmin(Presentation, None), self._make_request(), qs)

        mock_send.assert_called_once()
        html = mock_send.call_args[1]["html_content"]
        self.assertIn(self.offline_pres.location, html)
        self.assertNotIn("SSC12345", html)
        self.assertNotIn("PASS9876", html)
        self.assertNotIn("ورود به جلسه آنلاین", html)

    @patch("events.admin.send_email_async_task")
    def test_multiple_presentations_uses_dashboard_link_notice_in_persian(self, mock_send):
        PresentationEnrollment.objects.create(
            user=self.participant,
            presentation=self.online_pres,
            status=PresentationEnrollment.STATUS_COMPLETED_OR_FREE,
        )
        PresentationEnrollment.objects.create(
            user=self.participant,
            presentation=self.second_online_pres,
            status=PresentationEnrollment.STATUS_COMPLETED_OR_FREE,
        )
        qs = Presentation.objects.filter(pk__in=[self.online_pres.pk, self.second_online_pres.pk])
        send_presentation_reminder(PresentationAdmin(Presentation, None), self._make_request(), qs)

        mock_send.assert_called_once()
        html = mock_send.call_args[1]["html_content"]
        self.assertIn(self.online_pres.title, html)
        self.assertIn(self.second_online_pres.title, html)
        self.assertIn("لینک ورود به هر ارائه را می‌توانید در داشبورد کاربری خود در وب‌سایت مشاهده کنید.", html)
        self.assertIn("https://ceit-ssc.ir/dashboard", html)
        self.assertIn("SSC12345", html)
        self.assertIn("PASS9876", html)
        self.assertNotIn(self.online_pres.online_link, html)
        self.assertNotIn(self.second_online_pres.online_link, html)

    def test_legacy_competition_context_still_renders(self):
        from django.template.loader import render_to_string

        comp = SoloCompetition.objects.create(
            event=self.event,
            title="مسابقه برنامه‌نویسی",
            description="توضیحات",
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(hours=3),
        )
        html = render_to_string("reminder.html", {
            "object": comp,
            "object_datetime": "2026/12/19 18:00",
        })
        self.assertIn("مسابقه برنامه‌نویسی", html)
        self.assertIn("2026/12/19 18:00", html)

    def test_export_presentation_enrollments_matches_skyroom_template(self):
        self.participant.phone_number = "09120000000"
        self.participant.save()
        PresentationEnrollment.objects.create(
            user=self.participant,
            presentation=self.online_pres,
            status=PresentationEnrollment.STATUS_COMPLETED_OR_FREE,
        )
        qs = Presentation.objects.filter(pk=self.online_pres.pk)
        response = export_presentation_enrollments(
            PresentationAdmin(Presentation, None), self._make_request(), qs
        )
        self.assertEqual(response.status_code, 200)
        wb = load_workbook(BytesIO(response.content))
        self.assertEqual(wb.sheetnames, ["Sheet1"])
        ws = wb["Sheet1"]
        rows = list(ws.iter_rows(values_only=True))
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0],
            (
                "SSC12345",
                "PASS9876",
                "علی رضایی",
                "web-future",
                "normal",
                "student@aut.ac.ir",
                "9120000000",
                "علی",
                "رضایی",
            ),
        )

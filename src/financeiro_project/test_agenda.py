from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Category
from entries.models import Entry


class AgendaViewTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))
        self.category = Category.objects.create(description="Casa")

    def _entry(self, due: date, value: str = "-10.00", **extra) -> Entry:
        return Entry.objects.create(
            description=extra.pop("description", "Conta"),
            category=self.category,
            due_date=due,
            original_value=Decimal(value),
            **extra,
        )

    def test_requires_login(self) -> None:
        self.client.logout()
        self.assertRedirects(
            self.client.get("/"), "/login/?next=/", fetch_redirect_response=False
        )

    def test_metrics_only_count_displayed_month(self) -> None:
        self._entry(date(2026, 3, 10), "-100.00")
        self._entry(
            date(2026, 3, 5),
            "300.00",
            received_value=Decimal("290.00"),
            payment_date=date(2026, 3, 5),
        )
        # Aparece na grade de março, mas pertence a abril.
        self._entry(date(2026, 4, 1), "-999.00", description="Abril")
        response = self.client.get("/", {"year": 2026, "month": 3})
        self.assertContains(response, "Abril")
        self.assertEqual(response.context["month_balance"], Decimal("190.00"))
        self.assertEqual(response.context["paid_count"], 1)
        self.assertEqual(response.context["overdue_count"], 1)

    def test_busy_day_collapses_events(self) -> None:
        for _ in range(5):
            self._entry(date(2026, 3, 10))
        response = self.client.get("/", {"year": 2026, "month": 3})
        self.assertContains(response, "+2 mais")

    def test_invalid_parameters_fall_back_to_today(self) -> None:
        response = self.client.get("/", {"year": "x", "month": "13", "cost_center": "²"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["month"], timezone.localdate().month)

    def test_description_cannot_close_script_tag(self) -> None:
        self._entry(date(2026, 3, 10), description="</script><script>x")
        response = self.client.get("/", {"year": 2026, "month": 3})
        self.assertNotContains(response, "</script><script>x")

    def test_toggle_paid_and_reopen(self) -> None:
        entry = self._entry(timezone.localdate() - timedelta(days=1))
        url = reverse("entries:toggle_paid", args=[entry.pk])
        self.assertRedirects(
            self.client.post(url, {"return_to": "/entries/?status=open"}),
            "/entries/?status=open",
        )
        entry.refresh_from_db()
        self.assertEqual(entry.received_value, entry.original_value)
        self.assertEqual(entry.payment_date, timezone.localdate())
        self.client.post(url)
        entry.refresh_from_db()
        self.assertIsNone(entry.payment_date)
        self.assertIsNone(entry.received_value)

    def test_return_to_ignores_external_urls(self) -> None:
        for target in ("https://exemplo.com/", "//exemplo.com/", "/\\exemplo.com"):
            entry = self._entry(date(2026, 3, 10))
            response = self.client.post(
                reverse("entries:delete", args=[entry.pk]), {"return_to": target}
            )
            self.assertRedirects(response, reverse("entries:list"))

    def test_entry_filters_and_counts(self) -> None:
        today = timezone.localdate()
        self._entry(today - timedelta(days=1), description="Vencida")
        self._entry(today + timedelta(days=1), description="Futura")
        self._entry(
            today,
            "5.00",
            description="Recebida",
            received_value=Decimal("5.00"),
            payment_date=today,
        )
        response = self.client.get(reverse("entries:list"), {"status": "overdue"})
        self.assertEqual([e.description for e in response.context["entries"]], ["Vencida"])
        self.assertEqual(
            response.context["status_counts"],
            {"all": 3, "open": 2, "overdue": 1, "paid": 1},
        )
        response = self.client.get(reverse("entries:list"), {"kind": "receber"})
        self.assertEqual(response.context["total_filtered_count"], 1)

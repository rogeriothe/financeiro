from __future__ import annotations

from datetime import date, timedelta
from unittest import mock

from django.test import SimpleTestCase

from ativos.models import Asset, WarrantyStatus

TODAY = date(2026, 12, 28)


def _asset(purchase: date, months: int = 0, extended: int = 0) -> Asset:
    return Asset(
        name="Geladeira",
        purchase_date=purchase,
        warranty_months=months,
        extended_warranty_months=extended,
    )


@mock.patch("ativos.models.timezone.localdate", return_value=TODAY)
class WarrantyTests(SimpleTestCase):
    def test_without_warranty(self, _now) -> None:
        asset = _asset(date(2026, 1, 10))
        self.assertIsNone(asset.coverage_end)
        self.assertIsNone(asset.days_left)
        self.assertEqual(asset.warranty_status, WarrantyStatus.NONE)

    def test_factory_warranty_end(self, _now) -> None:
        asset = _asset(date(2026, 3, 15), months=12)
        self.assertEqual(asset.warranty_end, date(2027, 3, 15))
        self.assertIsNone(asset.extended_warranty_end)
        self.assertEqual(asset.warranty_status, WarrantyStatus.ACTIVE)

    def test_end_of_month_and_year_rollover(self, _now) -> None:
        asset = _asset(date(2025, 11, 30), months=3)
        self.assertEqual(asset.warranty_end, date(2026, 2, 28))

    def test_extended_counts_after_factory_warranty(self, _now) -> None:
        asset = _asset(date(2025, 6, 1), months=12, extended=12)
        self.assertEqual(asset.warranty_end, date(2026, 6, 1))
        self.assertEqual(asset.extended_warranty_end, date(2027, 6, 1))
        self.assertEqual(asset.coverage_end, date(2027, 6, 1))
        self.assertTrue(asset.in_extended_warranty)

    def test_not_in_extended_while_factory_covers(self, _now) -> None:
        asset = _asset(date(2026, 6, 1), months=12, extended=12)
        self.assertFalse(asset.in_extended_warranty)

    def test_expires_today_is_expiring(self, _now) -> None:
        asset = _asset(TODAY.replace(year=2025), months=12)
        self.assertEqual(asset.days_left, 0)
        self.assertEqual(asset.warranty_status, WarrantyStatus.EXPIRING)

    def test_expiring_boundary(self, _now) -> None:
        asset = _asset(TODAY - timedelta(days=335), months=12)
        self.assertEqual(asset.days_left, 30)
        self.assertEqual(asset.warranty_status, WarrantyStatus.EXPIRING)
        asset = _asset(TODAY - timedelta(days=334), months=12)
        self.assertEqual(asset.days_left, 31)
        self.assertEqual(asset.warranty_status, WarrantyStatus.ACTIVE)

    def test_expired(self, _now) -> None:
        asset = _asset(date(2025, 12, 27), months=12)
        self.assertEqual(asset.days_left, -1)
        self.assertEqual(asset.warranty_status, WarrantyStatus.EXPIRED)

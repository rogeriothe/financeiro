from __future__ import annotations

import shutil
import tempfile
from datetime import date, timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ativos.models import Asset, AssetDocument

MEDIA = tempfile.mkdtemp(prefix="ativos-tests-")


def _pdf(name: str = "nota.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, b"%PDF-1.4 test", content_type="application/pdf")


@override_settings(MEDIA_ROOT=MEDIA)
class AssetViewTests(TestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))
        self.url = reverse("ativos:index")

    def _create(self, **extra: object):
        data = {
            "name": "Geladeira",
            "category": "eletrodomestico",
            "brand": "Brastemp",
            "model": "BRM56",
            "serial_number": "",
            "store": "Loja X",
            "purchase_date": "2026-12-01",
            "purchase_value": "3999.90",
            "warranty_months": "12",
            "extended_warranty_months": "12",
            "notes": "",
            **extra,
        }
        return self.client.post(reverse("ativos:asset_create"), data, follow=True)

    def _asset(self, **fields: object) -> Asset:
        defaults = {"name": "TV", "purchase_date": timezone.localdate()}
        return Asset.objects.create(**{**defaults, **fields})

    def test_requires_login(self) -> None:
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_create_with_documents(self) -> None:
        response = self._create(
            files=[_pdf(), _pdf("garantia.pdf")], documents_kind="garantia"
        )
        asset = Asset.objects.get()
        self.assertRedirects(response, reverse("ativos:detail", args=[asset.pk]))
        self.assertEqual(asset.extended_warranty_end, date(2028, 12, 1))
        documents = list(asset.documents.all())
        self.assertEqual(len(documents), 2)
        self.assertEqual({doc.kind for doc in documents}, {"garantia"})
        self.assertEqual(
            {doc.original_filename for doc in documents}, {"nota.pdf", "garantia.pdf"}
        )
        self.assertContains(response, "garantia.pdf")

    def test_invalid_file_aborts_creation(self) -> None:
        bad = SimpleUploadedFile("virus.exe", b"MZ", content_type="application/x")
        self._create(files=[_pdf(), bad])
        self.assertFalse(Asset.objects.exists())
        self.assertFalse(AssetDocument.objects.exists())

    def test_negative_value_is_rejected(self) -> None:
        self._create(purchase_value="-1")
        self.assertFalse(Asset.objects.exists())

    def test_blank_warranty_means_zero(self) -> None:
        self._create(warranty_months="", extended_warranty_months="", purchase_value="")
        asset = Asset.objects.get()
        self.assertEqual(asset.warranty_months, 0)
        self.assertIsNone(asset.purchase_value)

    def test_edit(self) -> None:
        asset = self._asset()
        self.client.post(
            reverse("ativos:asset_edit", args=[asset.pk]),
            {
                "name": "TV 55",
                "category": "eletronico",
                "purchase_date": "2026-01-05",
                "warranty_months": "24",
                "extended_warranty_months": "0",
            },
        )
        asset.refresh_from_db()
        self.assertEqual(asset.name, "TV 55")
        self.assertEqual(asset.warranty_months, 24)

    def test_upload_and_delete_document_removes_file(self) -> None:
        asset = self._asset()
        self.client.post(
            reverse("ativos:document_create", args=[asset.pk]),
            {"kind": "nota_fiscal", "title": "NF 123", "files": [_pdf()]},
        )
        document = AssetDocument.objects.get()
        self.assertEqual(document.title, "NF 123")
        path = Path(document.file.path)
        self.assertTrue(path.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("ativos:document_delete", args=[asset.pk, document.pk])
            )
        self.assertFalse(AssetDocument.objects.exists())
        self.assertFalse(path.exists())

    def test_upload_rejects_other_extensions(self) -> None:
        asset = self._asset()
        bad = SimpleUploadedFile("planilha.xlsx", b"x", content_type="application/x")
        self.client.post(
            reverse("ativos:document_create", args=[asset.pk]),
            {"kind": "outro", "files": [bad]},
        )
        self.assertFalse(AssetDocument.objects.exists())

    def test_delete_asset_removes_document_files(self) -> None:
        asset = self._asset()
        document = AssetDocument.objects.create(asset=asset, file=_pdf())
        path = Path(document.file.path)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("ativos:asset_delete", args=[asset.pk]))
        self.assertFalse(Asset.objects.exists())
        self.assertFalse(path.exists())

    def test_document_of_another_asset_is_not_deleted(self) -> None:
        asset, other = self._asset(), self._asset(name="Outro")
        document = AssetDocument.objects.create(asset=other, file=_pdf())
        response = self.client.post(
            reverse("ativos:document_delete", args=[asset.pk, document.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_filters(self) -> None:
        today = timezone.localdate()
        self._asset(name="Notebook", category="informatica", warranty_months=12)
        self._asset(
            name="Fogão",
            purchase_date=today - timedelta(days=350),
            warranty_months=12,
        )
        self._asset(name="Sofá", category="movel")

        def names(**params: str) -> list[str]:
            page = self.client.get(self.url, params).context["page_obj"]
            return sorted(asset.name for asset in page)

        self.assertEqual(names(garantia="expiring"), ["Fogão"])
        self.assertEqual(names(garantia="none"), ["Sofá"])
        self.assertEqual(names(categoria="informatica"), ["Notebook"])
        self.assertEqual(names(q="note"), ["Notebook"])
        context = self.client.get(self.url).context
        self.assertEqual(context["expiring_count"], 1)
        self.assertEqual(context["total_assets"], 3)

    def test_detail_page(self) -> None:
        asset = self._asset(warranty_months=12)
        response = self.client.get(reverse("ativos:detail", args=[asset.pk]))
        self.assertContains(response, "Nenhum documento anexado")

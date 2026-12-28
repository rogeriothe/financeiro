from __future__ import annotations

import tempfile
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Category
from entries.forms import EntryForm
from entries.models import CostCenter, Entry


@override_settings(
    STORAGES={
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
)
class DashboardViewTests(TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(
            username="dashboard",
            password="senha-forte-123",
        )
        self.client.force_login(self.user)
        self.category = Category.objects.create(description="Serviços")
        self.center_a = CostCenter.objects.create(description="Operação")
        self.center_b = CostCenter.objects.create(description="Marketing")
        Entry.objects.create(
            description="Recebimento janeiro",
            category=self.category,
            cost_center=self.center_a,
            due_date=date(2026, 1, 10),
            original_value=Decimal("500.00"),
            received_value=Decimal("500.00"),
            payment_date=date(2026, 1, 12),
        )
        Entry.objects.create(
            description="Pagamento janeiro",
            category=self.category,
            cost_center=self.center_a,
            due_date=date(2026, 1, 11),
            original_value=Decimal("-120.00"),
            received_value=Decimal("-120.00"),
            payment_date=date(2026, 1, 14),
        )
        Entry.objects.create(
            description="Pagamento outro centro",
            category=self.category,
            cost_center=self.center_b,
            due_date=date(2026, 1, 15),
            original_value=Decimal("-80.00"),
            received_value=Decimal("-80.00"),
            payment_date=date(2026, 1, 16),
        )

    def test_dashboard_renders_home(self) -> None:
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dashboard financeiro")
        self.assertContains(response, "Recebido x pago mês a mês")

    def test_dashboard_filters_by_cost_center(self) -> None:
        response = self.client.get(
            reverse("dashboard"),
            {"cost_center": self.center_a.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "500.0")
        self.assertContains(response, "120.0")
        self.assertNotContains(response, "80.0")

    def test_dashboard_shows_open_totals(self) -> None:
        today = date(2026, 12, 16)
        for value, due_date, center in (
            ("-10.00", date(2026, 12, 15), self.center_a),
            ("-20.00", today, self.center_a),
            ("-40.00", date(2027, 1, 1), self.center_b),
            ("300.00", date(2026, 12, 31), self.center_a),
        ):
            Entry.objects.create(
                description="Em aberto",
                category=self.category,
                cost_center=center,
                due_date=due_date,
                original_value=Decimal(value),
            )

        with patch("financeiro_project.views.timezone.localdate", return_value=today):
            response = self.client.get(reverse("dashboard"))
            filtered = self.client.get(
                reverse("dashboard"), {"cost_center": self.center_a.pk}
            )

        self.assertContains(response, "A Pagar")
        self.assertContains(response, "A Receber")
        self.assertEqual(
            response.context["a_pagar"],
            {"total": Decimal("70"), "vencido": Decimal("10"), "no_mes": Decimal("20")},
        )
        self.assertEqual(
            response.context["a_receber"],
            {"total": Decimal("300"), "vencido": Decimal("0"), "no_mes": Decimal("300")},
        )
        self.assertEqual(filtered.context["a_pagar"]["total"], Decimal("30"))
        self.assertContains(
            filtered, f"kind=pagar&amp;cost_center={self.center_a.pk}"
        )


class DashboardInsightsTests(TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(
            username="insights",
            password="senha-forte-123",
        )
        self.client.force_login(self.user)
        self.today = date(2026, 12, 16)
        self.mercado = Category.objects.create(description="Mercado")
        self.lazer = Category.objects.create(description="Lazer")
        self.salario = Category.objects.create(description="Salário")
        self.center = CostCenter.objects.create(description="Casa")
        self.other_center = CostCenter.objects.create(description="Empresa")

        def settled(value, category, paid_on, center=None):
            Entry.objects.create(
                description=f"{category.description} {paid_on:%m}",
                category=category,
                cost_center=center or self.center,
                due_date=paid_on,
                original_value=Decimal(value),
                received_value=Decimal(value),
                payment_date=paid_on,
            )

        # Histórico: 6 meses de mercado a 600 (média 600) e lazer a 60.
        for month in range(6, 12):
            settled("1000.00", self.salario, date(2026, month, 5))
            settled("-600.00", self.mercado, date(2026, month, 10))
            settled("-60.00", self.lazer, date(2026, month, 12))
        # Mês atual: recebe 2000, gasta 700 em mercado e 300 em lazer.
        settled("2000.00", self.salario, date(2026, 12, 5))
        settled("-700.00", self.mercado, date(2026, 12, 6))
        settled("-300.00", self.lazer, date(2026, 12, 7))
        settled("-999.00", self.lazer, date(2026, 12, 8), self.other_center)
        Entry.objects.create(
            description="Conta atrasada",
            category=self.mercado,
            cost_center=self.center,
            due_date=date(2026, 12, 1),
            original_value=Decimal("-50.00"),
        )

    def _get(self, **params):
        with patch(
            "financeiro_project.views.timezone.localdate", return_value=self.today
        ):
            return self.client.get(
                reverse("dashboard"),
                {"tab": "insights", "cost_center": self.center.pk, **params},
            )

    def test_default_tab_keeps_overview(self) -> None:
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.context["tab"], "geral")
        self.assertContains(response, "Recebido x pago mês a mês")
        self.assertContains(response, "?tab=insights")
        self.assertNotIn("poupanca", response.context)

    def test_unknown_tab_falls_back_to_overview(self) -> None:
        response = self.client.get(reverse("dashboard"), {"tab": "xpto"})

        self.assertEqual(response.context["tab"], "geral")

    def test_savings_rate(self) -> None:
        response = self._get()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Taxa de poupança")
        poupanca = response.context["poupanca"]
        self.assertEqual(poupanca["atual"]["sobra"], Decimal("1000.00"))
        self.assertEqual(poupanca["atual"]["taxa"], Decimal("50.0"))
        self.assertEqual(poupanca["media_3m"], Decimal("34.0"))

    def test_categories_against_average(self) -> None:
        response = self._get()

        categorias = {c["categoria"]: c for c in response.context["categorias"]}
        self.assertEqual(categorias["Lazer"]["atual"], Decimal("300.00"))
        self.assertEqual(categorias["Lazer"]["media"], Decimal("60.00"))
        self.assertTrue(categorias["Lazer"]["alerta"])
        self.assertFalse(categorias["Mercado"]["alerta"])
        self.assertEqual(
            [c["categoria"] for c in response.context["categorias_alerta"]],
            ["Lazer"],
        )

    def test_attention_lists_overdue_payables(self) -> None:
        response = self._get()

        titulos = {item["titulo"]: item for item in response.context["atencao"]}
        vencidas = titulos["Contas a pagar vencidas"]
        self.assertEqual(vencidas["qtd"], 1)
        self.assertEqual(vencidas["valor"], Decimal("50.00"))

    def test_card_committed_installments(self) -> None:
        from django.utils import timezone

        from cartao.models import Cartao, Gasto

        cartao = Cartao.objects.create(
            nome_apelido="Visa",
            dia_fechamento=25,
            dia_vencimento=5,
            limite_total=Decimal("1000.00"),
        )
        Gasto.objects.create(
            cartao=cartao,
            categoria=self.mercado,
            cost_center=self.center,
            data_compra=timezone.make_aware(timezone.datetime(2026, 12, 10, 12)),
            descricao="TV",
            valor_total=Decimal("900.00"),
            total_parcelas=3,
            conciliado=True,
        )

        response = self._get()

        cartao_ctx = response.context["cartao"]
        self.assertEqual(cartao_ctx["valores"][:4], [300.0, 300.0, 300.0, 0.0])
        self.assertEqual(cartao_ctx["cartoes"][0]["comprometido"], Decimal("900.00"))
        self.assertTrue(cartao_ctx["cartoes"][0]["alerta"])


    def test_cash_projection_90_days(self) -> None:
        from django.utils import timezone

        from cartao.models import Cartao, Gasto

        cartao = Cartao.objects.create(
            nome_apelido="Visa",
            dia_fechamento=25,
            dia_vencimento=5,
            limite_total=Decimal("5000.00"),
        )
        # Faturas 12/2026 (vence 05/12, já passou), 01/2027 e 02/2027.
        Gasto.objects.create(
            cartao=cartao,
            categoria=self.mercado,
            cost_center=self.center,
            data_compra=timezone.make_aware(timezone.datetime(2026, 12, 10, 12)),
            descricao="TV",
            valor_total=Decimal("900.00"),
            total_parcelas=3,
        )
        for value, due_date, center in (
            ("1000.00", date(2026, 12, 20), self.center),
            ("-2000.00", date(2027, 2, 20), self.center),
            ("-500.00", date(2027, 4, 1), self.center),  # depois dos 90 dias
            ("-777.00", date(2026, 12, 20), self.other_center),
        ):
            Entry.objects.create(
                description="Em aberto",
                category=self.mercado,
                cost_center=center,
                due_date=due_date,
                original_value=Decimal(value),
            )

        projecao = self._get().context["projecao"]

        self.assertEqual(projecao["entradas"], Decimal("1000.00"))
        self.assertEqual(projecao["saidas"], Decimal("2050.00"))
        self.assertEqual(projecao["cartao"], Decimal("600.00"))
        self.assertEqual(projecao["saldo_final"], Decimal("-1650.00"))
        self.assertEqual(projecao["primeiro_negativo"], self.today)
        self.assertEqual(
            projecao["menor"], {"valor": Decimal("-1650.00"), "data": date(2027, 2, 20)}
        )
        self.assertEqual(
            [p["acumulado"] for p in projecao["periodos"]],
            [Decimal("650.00"), Decimal("350.00"), Decimal("-1650.00")],
        )
        self.assertEqual(
            [(p["inicio"], p["fim"]) for p in projecao["periodos"]],
            [
                (date(2026, 12, 16), date(2027, 1, 15)),
                (date(2027, 1, 16), date(2027, 2, 14)),
                (date(2027, 2, 15), date(2027, 3, 16)),
            ],
        )
        self.assertEqual(len(projecao["serie"]), 91)


class EntryFormTests(TestCase):
    def setUp(self) -> None:
        self.category = Category.objects.create(description="Serviços")
        self.form_data = {
            "description": "Internet",
            "category": self.category.pk,
            "forma_pagamento": "PIX",
            "due_date": date(2026, 7, 31),
            "tipo_lancamento": EntryForm.PAY,
            "original_value": Decimal("100.00"),
        }

    def test_attachments_are_optional_and_payment_gets_negative_sign(self) -> None:
        form = EntryForm(data=self.form_data)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().original_value, Decimal("-100.00"))

    def test_receive_keeps_values_positive(self) -> None:
        data = {
            **self.form_data,
            "tipo_lancamento": EntryForm.RECEIVE,
            "received_value": Decimal("75.00"),
        }

        form = EntryForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)
        entry = form.save()
        self.assertEqual(entry.original_value, Decimal("100.00"))
        self.assertEqual(entry.received_value, Decimal("75.00"))

    def test_edit_displays_payment_values_without_sign(self) -> None:
        entry = Entry.objects.create(
            description="Internet",
            category=self.category,
            due_date=date(2026, 7, 31),
            original_value=Decimal("-100.00"),
            received_value=Decimal("-75.00"),
        )

        form = EntryForm(instance=entry)

        self.assertEqual(form.initial["tipo_lancamento"], EntryForm.PAY)
        self.assertEqual(form.initial["original_value"], Decimal("100.00"))
        self.assertEqual(form.initial["received_value"], Decimal("75.00"))

    def test_accepts_pdf_and_jpg_attachments(self) -> None:
        files = {
            "fatura": SimpleUploadedFile(
                "fatura.pdf",
                b"%PDF-1.7\n",
                content_type="application/pdf",
            ),
            "comprovante": SimpleUploadedFile(
                "comprovante.jpg",
                b"\xff\xd8\xff\xe0imagem",
                content_type="image/jpeg",
            ),
        }

        form = EntryForm(data=self.form_data, files=files)

        self.assertTrue(form.is_valid(), form.errors)

    def test_rejects_file_with_disguised_extension(self) -> None:
        files = {
            "fatura": SimpleUploadedFile(
                "fatura.pdf",
                b"arquivo de texto",
                content_type="application/pdf",
            )
        }

        form = EntryForm(data=self.form_data, files=files)

        self.assertFalse(form.is_valid())
        self.assertIn("fatura", form.errors)


class EntryAttachmentViewTests(TestCase):
    def setUp(self) -> None:
        self.media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_directory.cleanup)
        media_override = override_settings(MEDIA_ROOT=self.media_directory.name)
        media_override.enable()
        self.addCleanup(media_override.disable)

        user = get_user_model().objects.create_user(
            username="financeiro",
            password="senha-forte-123",
        )
        self.client.force_login(user)
        self.category = Category.objects.create(description="Serviços")

    def test_create_entry_with_attachments(self) -> None:
        response = self.client.post(
            reverse("entries:create"),
            {
                "description": "Internet",
                "category": self.category.pk,
                "forma_pagamento": "PIX",
                "due_date": "2026-07-31",
                "tipo_lancamento": EntryForm.PAY,
                "original_value": "100.00",
                "fatura": SimpleUploadedFile(
                    "fatura.pdf",
                    b"%PDF-1.7\n",
                    content_type="application/pdf",
                ),
                "comprovante": SimpleUploadedFile(
                    "comprovante.png",
                    b"\x89PNG\r\n\x1a\nimagem",
                    content_type="image/png",
                ),
            },
        )

        self.assertRedirects(
            response,
            reverse("entries:list"),
            fetch_redirect_response=False,
        )
        entry = Entry.objects.get()
        self.assertEqual(entry.original_value, Decimal("-100.00"))
        self.assertTrue(entry.fatura.name.startswith("entries/faturas/"))
        self.assertTrue(entry.comprovante.name.startswith("entries/comprovantes/"))

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Category
from entries.models import CostCenter, Entry


class RegisterViewTests(TestCase):
    registers = (("category", Category), ("cost_center", CostCenter))

    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u", password="p"))

    def test_requires_login(self) -> None:
        self.client.logout()
        for prefix, model in self.registers:
            item = model.objects.create(description="Casa")
            for action, args in (("list", []), ("edit", [item.pk])):
                url = reverse(f"entries:{prefix}_{action}", args=args)
                self.assertIn("/login/", self.client.get(url).url)
            self.client.post(reverse(f"entries:{prefix}_delete", args=[item.pk]))
            self.assertTrue(model.objects.filter(pk=item.pk).exists())

    def test_crud(self) -> None:
        for prefix, model in self.registers:
            with self.subTest(prefix):
                list_url = reverse(f"entries:{prefix}_list")
                create_url = reverse(f"entries:{prefix}_create")
                self.assertRedirects(
                    self.client.post(create_url, {"description": "Casa"}), list_url
                )
                item = model.objects.get(description="Casa")
                self.assertContains(self.client.get(list_url), "Casa")

                edit_url = reverse(f"entries:{prefix}_edit", args=[item.pk])
                self.assertContains(self.client.get(edit_url), 'value="Casa"')
                self.client.post(edit_url, {"description": "Lar"})
                item.refresh_from_db()
                self.assertEqual(item.description, "Lar")

                delete_url = reverse(f"entries:{prefix}_delete", args=[item.pk])
                self.assertEqual(self.client.get(delete_url).status_code, 405)
                self.client.post(delete_url)
                self.assertFalse(model.objects.filter(pk=item.pk).exists())

    def test_rejects_blank_and_duplicate(self) -> None:
        for prefix, model in self.registers:
            model.objects.create(description="Casa")
            url = reverse(f"entries:{prefix}_create")
            for description in ("", "Casa"):
                with self.subTest(prefix, description=description):
                    response = self.client.post(url, {"description": description})
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(model.objects.count(), 1)
            self.assertContains(response, "Já existe um cadastro", status_code=400)

    def test_in_use_cannot_be_deleted(self) -> None:
        category = Category.objects.create(description="Casa")
        cost_center = CostCenter.objects.create(description="Lar")
        Entry.objects.create(
            description="Luz",
            category=category,
            cost_center=cost_center,
            due_date=date(2026, 12, 16),
            original_value=Decimal("-10.00"),
        )
        for prefix, item in (("category", category), ("cost_center", cost_center)):
            delete_url = reverse(f"entries:{prefix}_delete", args=[item.pk])
            response = self.client.post(delete_url, follow=True)
            self.assertContains(response, "Não é possível excluir")
            self.assertNotContains(response, f'action="{delete_url}"')
            self.assertTrue(type(item).objects.filter(pk=item.pk).exists())

    def test_menu_marks_only_current_item(self) -> None:
        for name, label in (
            ("list", "Lançamentos"),
            ("account_list", "Contas"),
            ("category_list", "Categorias"),
            ("cost_center_list", "Centros de custo"),
        ):
            with self.subTest(name):
                url = reverse(f"entries:{name}")
                html = self.client.get(url).content.decode()
                self.assertIn("Finanças", html)
                self.assertEqual(html.count("app-dropdown-item active"), 1)
                active = html.split("app-dropdown-item active", 1)[1].split("</a>")[0]
                self.assertIn(f'href="{url}"', active)
                self.assertIn(label, active)

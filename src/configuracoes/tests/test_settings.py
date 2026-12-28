from __future__ import annotations

import shutil
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cartao.models import Cartao
from cartao.services import InvoiceImportResult
from configuracoes.models import AppSettings, BackgroundTask
from configuracoes.services import (
    active_ai,
    build_active_provider,
    check_telegram_connection,
    telegram_access,
)

SECRET = "valor-ficticio-para-teste-1234"
ENV = {
    "AI_PROVIDER": "gemini",
    "AI_MODEL": "",
    "ANTHROPIC_API_KEY": SECRET,
    "TELEGRAM_ALLOWED_USER_IDS": "11111",
}


@override_settings(INBOX_TASKS_EAGER=True)
class SettingsTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))
        env = patch.dict("os.environ", ENV)
        env.start()
        self.addCleanup(env.stop)

    def test_page_never_shows_full_secret(self) -> None:
        response = self.client.get(reverse("configuracoes:index"))
        self.assertContains(response, "1234")
        self.assertNotContains(response, SECRET)

    def test_screen_choice_overrides_environment(self) -> None:
        self.assertEqual(active_ai()["provider"], "gemini")
        self.client.post(
            reverse("configuracoes:ia"),
            {"ai_provider": "anthropic", "ai_model": "inexistente"},
        )
        with patch("anthropic.Anthropic"):
            provider = build_active_provider()
        self.assertEqual(provider.provider_name, "anthropic")
        self.assertEqual(provider.model_name, provider.default_model)

    def test_telegram_access_follows_screen(self) -> None:
        self.assertEqual(telegram_access(), {11111})
        url = reverse("configuracoes:telegram")
        ids = "telegram_allowed_user_ids"
        self.client.post(url, {"telegram_enabled": "on", ids: "22222, 33333"})
        self.assertEqual(telegram_access(), {22222, 33333})
        self.client.post(url, {"telegram_enabled": "on", ids: "44444, abc"})
        self.assertEqual(telegram_access(), {22222, 33333})
        self.client.post(url, {"telegram_enabled": "on", ids: ""})
        self.assertEqual(telegram_access(), set())
        self.client.post(url, {ids: "22222"})
        self.assertEqual(telegram_access(), set())

    def test_telegram_failure_does_not_leak_token(self) -> None:
        token = "123456789:" + "a" * 35
        with patch("urllib.request.urlopen", side_effect=OSError(token)):
            ok, message = check_telegram_connection(token)
        self.assertFalse(ok)
        self.assertNotIn(token, message)

    def _import(self, content: bytes = b"%PDF-1.4"):
        # A importação guarda o PDF: grava numa pasta temporária.
        media = tempfile.mkdtemp(prefix="cfg-import-")
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        settings_override = override_settings(MEDIA_ROOT=media)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        cartao = Cartao.objects.create(
            nome_apelido="Inter", dia_fechamento=1, dia_vencimento=8, limite_total=10
        )
        return self.client.post(
            reverse("cartao:gasto_import"),
            {"cartao": cartao.pk, "pdf_file": SimpleUploadedFile("f.pdf", content)},
            follow=True,
        )

    def test_import_is_recorded_as_task(self) -> None:
        with patch("cartao.views.InvoiceImportService") as service:
            service.return_value.import_pdf.return_value = InvoiceImportResult(2, 1, [])
            response = self._import()
        task = BackgroundTask.objects.get()
        self.assertEqual(task.status, BackgroundTask.Status.SUCCEEDED)
        self.assertEqual(task.result_count, 2)
        self.assertContains(response, "2 parcela(s) lançada(s)")
        detail = self.client.get(reverse("configuracoes:tarefa_detail", args=[task.pk]))
        self.assertEqual(detail.json()["status"], "succeeded")

    def test_import_failure_is_shown(self) -> None:
        with patch("cartao.views.InvoiceImportService", side_effect=ValueError("ops")):
            response = self._import()
        self.assertContains(response, "ops")
        self.assertEqual(BackgroundTask.objects.get().status, "failed")

    def test_import_rejects_fake_pdf(self) -> None:
        self._import(b"MZ nao e pdf")
        self.assertFalse(BackgroundTask.objects.exists())

    def test_lost_task_expires(self) -> None:
        task = BackgroundTask.objects.create(kind="pdf_import", title="x")
        BackgroundTask.objects.update(created_at=timezone.now() - timedelta(hours=1))
        self.client.get(reverse("configuracoes:index"))
        task.refresh_from_db()
        self.assertEqual(task.status, BackgroundTask.Status.FAILED)

    def test_settings_have_single_row(self) -> None:
        url = reverse("configuracoes:tarefas_mode")
        self.client.post(url, {"task_mode": "eager"})
        self.client.post(url, {"task_mode": "async"})
        self.assertEqual(AppSettings.objects.get().task_mode, "async")

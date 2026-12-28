from __future__ import annotations

from django.db import models


class AppSettings(models.Model):
    """Preferências editadas na tela (registro único).

    Credenciais ficam somente no ambiente. Campos vazios seguem o valor do ``.env``.
    """

    class TaskMode(models.TextChoices):
        ASYNC = "async", "Assíncrono (segundo plano)"
        EAGER = "eager", "Imediato (síncrono)"

    SINGLETON_PK = 1

    ai_provider = models.CharField("Provedor de IA", max_length=20, blank=True)
    ai_model = models.CharField("Modelo de IA", max_length=100, blank=True)
    telegram_enabled = models.BooleanField("Telegram ativo", default=True)
    telegram_allowed_user_ids = models.TextField(
        "IDs autorizados no Telegram",
        null=True,
        blank=True,
        help_text="Nulo usa TELEGRAM_ALLOWED_USER_IDS; vazio bloqueia todos.",
    )
    task_mode = models.CharField(
        "Modo das tarefas", max_length=10, choices=TaskMode.choices, blank=True
    )
    telegram_test_ok = models.BooleanField("Último teste passou", null=True)
    telegram_test_message = models.CharField(
        "Resultado do último teste", max_length=255, blank=True
    )
    telegram_tested_at = models.DateTimeField("Testado em", null=True, blank=True)
    updated_at = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        verbose_name = "configurações"
        verbose_name_plural = "configurações"

    @classmethod
    def load(cls) -> AppSettings:
        """Registro salvo, ou um novo em memória se a tela nunca foi usada."""
        return cls.objects.filter(pk=cls.SINGLETON_PK).first() or cls(
            pk=cls.SINGLETON_PK
        )


class BackgroundTask(models.Model):
    class Kind(models.TextChoices):
        PDF_IMPORT = "pdf_import", "Importação de fatura PDF"
        INBOX_AI = "inbox_ai", "Análise de item da Inbox"

    class Status(models.TextChoices):
        QUEUED = "queued", "Na fila"
        RUNNING = "running", "Executando"
        SUCCEEDED = "succeeded", "Concluída"
        FAILED = "failed", "Falhou"

    kind = models.CharField("Tipo", max_length=20, choices=Kind.choices)
    title = models.CharField("Tarefa", max_length=400)
    provider = models.CharField("Provedor", max_length=50, blank=True)
    model = models.CharField("Modelo", max_length=100, blank=True)
    status = models.CharField(
        "Situação", max_length=10, choices=Status.choices, default=Status.QUEUED
    )
    summary = models.CharField("Resultado", max_length=400, blank=True)
    error = models.CharField("Erro", max_length=400, blank=True)
    result_count = models.PositiveIntegerField("Itens criados", default=0)
    created_at = models.DateTimeField("Criada em", auto_now_add=True)
    started_at = models.DateTimeField("Iniciada em", null=True, blank=True)
    finished_at = models.DateTimeField("Finalizada em", null=True, blank=True)

    class Meta:
        ordering = ["-pk"]
        verbose_name = "tarefa em segundo plano"
        verbose_name_plural = "tarefas em segundo plano"

    def __str__(self) -> str:  # pragma: no cover - human readable
        return f"#{self.pk} {self.title}"

    @property
    def kind_label(self) -> str:
        return self.get_kind_display()

    @property
    def duration_label(self) -> str:
        if not self.started_at or not self.finished_at:
            return "—"
        seconds = (self.finished_at - self.started_at).total_seconds()
        return f"{seconds:.1f} s" if seconds >= 1 else f"{seconds * 1000:.0f} ms"


class DadoPessoal(models.Model):
    """Dado do usuário escondido dos PDFs e textos antes de irem para a IA."""

    descricao = models.CharField("Descrição", max_length=100)
    valor = models.CharField("Valor", max_length=255, unique=True)
    created_at = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        ordering = ["descricao", "pk"]
        verbose_name = "dado pessoal"
        verbose_name_plural = "dados pessoais"

    def __str__(self) -> str:  # pragma: no cover - human readable
        return self.descricao

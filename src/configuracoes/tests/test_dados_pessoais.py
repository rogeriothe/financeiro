from __future__ import annotations

import fitz
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse

from cartao.services import InvoiceExtractor
from configuracoes.anonimizacao import (
    anonimizar_pdf,
    anonimizar_texto,
    termos_cadastrados,
    variantes,
)
from configuracoes.models import DadoPessoal
from entries.models import InboxItem
from entries.services import inbox_ai
from entries.services.inbox import create_inbox_item
from entries.tests.utils import TempMediaMixin

NOME = "João da Silva Souza"
CPF = "123.456.789-00"


def _pdf(*linhas: str) -> bytes:
    documento = fitz.open()
    pagina = documento.new_page()
    for indice, linha in enumerate(linhas):
        pagina.insert_text((72, 72 + indice * 20), linha, fontsize=11)
    return documento.tobytes()


def _texto_pdf(pdf_bytes: bytes) -> str:
    return "".join(pagina.get_text() for pagina in fitz.open(stream=pdf_bytes))


class _Provider:
    provider_label = "Fake"
    provider_name = "openai"
    model_name = "fake"

    def __init__(self, payload):
        self.payload = payload
        self.calls: list[dict] = []

    def generate_json(self, **kwargs):
        self.calls.append(kwargs)
        return self.payload


class AnonimizacaoTests(TestCase):
    def setUp(self) -> None:
        DadoPessoal.objects.create(descricao="Nome", valor=NOME)
        DadoPessoal.objects.create(descricao="CPF", valor=CPF)

    def test_variantes_sem_acento_e_so_digitos(self) -> None:
        self.assertEqual(variantes(CPF), [CPF, "12345678900"])
        self.assertEqual(variantes(NOME), [NOME, "Joao da Silva Souza"])

    def test_pdf_apaga_dados_em_qualquer_forma(self) -> None:
        original = _pdf(
            f"Titular: {NOME} CPF {CPF}",
            "JOAO DA SILVA SOUZA cpf 12345678900",
            "Mercado Central 120,00",
        )

        texto = _texto_pdf(anonimizar_pdf(original))

        self.assertNotIn("Silva", texto)
        self.assertNotIn("SILVA", texto)
        self.assertNotIn("789", texto)
        self.assertIn("Titular:", texto)
        self.assertIn("Mercado Central 120,00", texto)
        self.assertIn("Silva", _texto_pdf(original))

    def test_pdf_sem_dados_volta_igual(self) -> None:
        original = _pdf("Mercado Central 120,00")

        self.assertEqual(anonimizar_pdf(original), original)

    def test_texto_apaga_ignorando_maiusculas(self) -> None:
        texto = anonimizar_texto(f"Pix de joão da silva souza, CPF {CPF}.")

        self.assertEqual(texto, "Pix de , CPF .")

    def test_nome_completo_antes_de_parte_cadastrada(self) -> None:
        DadoPessoal.objects.create(descricao="Sobrenome", valor="Souza")

        termos = termos_cadastrados()
        self.assertEqual(set(termos[:2]), {NOME, "Joao da Silva Souza"})
        self.assertEqual(termos[-1], "Souza")
        self.assertEqual(termos, termos_cadastrados())

    def test_fatura_envia_pdf_anonimizado(self) -> None:
        provider = _Provider([])
        original = _pdf(f"Titular: {NOME}", "Mercado 10,00")

        InvoiceExtractor(provider=provider).extract_transactions(
            pdf_bytes=original, categories=[], cost_centers=[], current_year=2026
        )

        enviado = provider.calls[0]["attachments"][0].data
        self.assertNotIn("Silva", _texto_pdf(enviado))
        self.assertIn("Mercado", _texto_pdf(enviado))


class InboxAnonimizacaoTests(TempMediaMixin, TestCase):
    def test_inbox_envia_pdf_e_texto_anonimizados_e_guarda_original(self) -> None:
        DadoPessoal.objects.create(descricao="CPF", valor=CPF)
        original = _pdf(f"Pagador CPF {CPF}", "Valor 50,00")
        item, _ = create_inbox_item(
            source=InboxItem.Source.TELEGRAM,
            attachment=ContentFile(original),
            attachment_name="comprovante.pdf",
            original_filename="comprovante.pdf",
            mime_type="application/pdf",
            original_text=f"Pagamento do CPF {CPF}",
            telegram_chat_id=1,
            telegram_message_id=1,
        )
        provider = _Provider({})

        try:
            inbox_ai.analyze_inbox_item(item, provider=provider)
        except Exception:  # noqa: BLE001 - só interessa o que foi enviado
            pass

        call = provider.calls[0]
        self.assertNotIn("789", _texto_pdf(call["attachments"][0].data))
        self.assertNotIn(CPF, call["prompt"])
        self.assertIn("Pagamento do CPF", call["prompt"])
        item.refresh_from_db()
        item.attachment.open("rb")
        try:
            self.assertIn(CPF, _texto_pdf(item.attachment.read()))
        finally:
            item.attachment.close()


class DadoPessoalViewTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(get_user_model().objects.create_user("u"))

    def test_cadastra_edita_e_remove(self) -> None:
        self.client.post(
            reverse("configuracoes:dado_pessoal_create"),
            {"descricao": "CPF", "valor": f"  {CPF} "},
        )
        dado = DadoPessoal.objects.get()
        self.assertEqual(dado.valor, CPF)

        self.client.post(
            reverse("configuracoes:dado_pessoal_update", args=[dado.pk]),
            {"descricao": "CPF titular", "valor": CPF},
        )
        dado.refresh_from_db()
        self.assertEqual(dado.descricao, "CPF titular")

        response = self.client.get(reverse("configuracoes:index"))
        self.assertContains(response, "CPF titular")

        self.client.post(reverse("configuracoes:dado_pessoal_delete", args=[dado.pk]))
        self.assertFalse(DadoPessoal.objects.exists())

    def test_recusa_valor_curto_e_repetido(self) -> None:
        DadoPessoal.objects.create(descricao="CPF", valor=CPF)
        url = reverse("configuracoes:dado_pessoal_create")

        self.client.post(url, {"descricao": "Curto", "valor": "ab"})
        self.client.post(url, {"descricao": "Repetido", "valor": CPF})

        self.assertEqual(DadoPessoal.objects.count(), 1)

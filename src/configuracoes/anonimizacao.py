"""Esconde os dados pessoais cadastrados antes de enviar PDFs e textos à IA.

O sistema guarda sempre o arquivo original; só a cópia enviada ao provedor é
anonimizada, com os dados encontrados apagados.
"""

from __future__ import annotations

import logging
import re
import unicodedata

import fitz

logger = logging.getLogger(__name__)

# Abaixo disso o valor casaria com trechos comuns do documento.
MIN_LENGTH = 3


def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(char for char in decomposto if not unicodedata.combining(char))


def variantes(valor: str) -> list[str]:
    """Formas em que o valor pode aparecer: como cadastrado, sem acento e,
    para documentos (CPF, RG, conta), só com os dígitos."""
    valor = " ".join(valor.split())
    formas = [valor, _sem_acento(valor)]
    digitos = re.sub(r"\D", "", valor)
    if digitos and re.fullmatch(r"[\d\s./-]+", valor):
        formas.append(digitos)
    unicas: list[str] = []
    for forma in formas:
        if len(forma) >= MIN_LENGTH and forma not in unicas:
            unicas.append(forma)
    return unicas


def termos_cadastrados() -> list[str]:
    from .models import DadoPessoal

    termos = {
        forma
        for valor in DadoPessoal.objects.values_list("valor", flat=True)
        for forma in variantes(valor)
    }
    # Mais longos primeiro: o nome completo antes de um sobrenome cadastrado.
    # O desempate pelo texto deixa a ordem estável (o set não tem ordem).
    return sorted(termos, key=lambda termo: (-len(termo), termo))


def anonimizar_texto(texto: str, termos: list[str] | None = None) -> str:
    if not texto:
        return texto
    termos = termos_cadastrados() if termos is None else termos
    for termo in termos:
        texto = re.sub(re.escape(termo), "", texto, flags=re.IGNORECASE)
    return texto


def anonimizar_pdf(pdf_bytes: bytes, termos: list[str] | None = None) -> bytes:
    """Cópia do PDF com os dados apagados (texto removido, área em branco).

    Só acha o que está na camada de texto: PDF escaneado (imagem) segue igual.
    """
    termos = termos_cadastrados() if termos is None else termos
    if not termos:
        return pdf_bytes
    documento = fitz.open(stream=pdf_bytes, filetype="pdf")
    encontrados = 0
    for pagina in documento:
        marcadas = False
        for termo in termos:
            for area in pagina.search_for(termo):
                pagina.add_redact_annot(area, fill=(1, 1, 1))
                marcadas = True
                encontrados += 1
        if marcadas:
            # Mantém imagens e desenhos; só remove o texto coberto.
            pagina.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_NONE,
                graphics=fitz.PDF_REDACT_LINE_ART_NONE,
            )
    if not encontrados:
        return pdf_bytes
    logger.info("Anonimização: %s ocorrência(s) apagada(s) do PDF.", encontrados)
    return documento.tobytes(garbage=3, deflate=True)

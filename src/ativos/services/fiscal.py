"""Notas fiscais eletrônicas anexadas a ativos: reconhecimento e PDF.

Reconhece NF-e e NFC-e (portal fiscal) e a NFS-e nacional (SPED) pelo XML, e
gera o documento auxiliar com a BrazilFiscalReport: DANFE, DANFCe e DANFSE.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from django.db import models

NFE = "{http://www.portalfiscal.inf.br/nfe}"
NFSE = "{http://www.sped.fazenda.gov.br/nfse}"
DTD = re.compile(rb"<!DOCTYPE|<!ENTITY", re.IGNORECASE)


class InvalidXML(ValueError):
    """O arquivo não é um XML que possamos ler com segurança."""


class FiscalType(models.TextChoices):
    NFE = "nfe", "NF-e"
    NFCE = "nfce", "NFC-e"
    NFSE = "nfse", "NFS-e"


@dataclass(frozen=True)
class FiscalDocument:
    type: str
    key: str
    number: str
    issuer: str

    @property
    def label(self) -> str:
        return FiscalType(self.type).label

    @property
    def title(self) -> str:
        title = f"{self.label} {self.number}".strip()
        return f"{title} · {self.issuer}"[:150] if self.issuer else title


def parse_xml(data: bytes) -> ET.Element:
    """Lê o XML recusando DTD e entidades, que nenhuma nota fiscal usa."""
    if DTD.search(data):
        raise InvalidXML("O XML não pode declarar DTD ou entidades.")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise InvalidXML("O arquivo não é um XML válido.") from exc


def _text(node: ET.Element | None, path: str, ns: str) -> str:
    if node is None:
        return ""
    found = node.find("/".join(f"{ns}{part}" for part in path.split("/")))
    return (found.text or "").strip() if found is not None else ""


def _self_or_child(root: ET.Element, tag: str) -> ET.Element | None:
    return root if root.tag == tag else root.find(f".//{tag}")


def identify(data: bytes) -> FiscalDocument | None:
    """Diz qual nota o XML contém; None se for outro XML.

    Aceita o XML autorizado (``nfeProc``) ou só a nota (``NFe``/``NFSe``).
    """
    root = parse_xml(data)
    if root.tag.startswith(NFSE):
        return _identify_nfse(root)
    if root.tag.startswith(NFE):
        return _identify_nfe(root)
    return None


def _identify_nfe(root: ET.Element) -> FiscalDocument | None:
    nfe = _self_or_child(root, f"{NFE}NFe")
    info = nfe.find(f"{NFE}infNFe") if nfe is not None else None
    if info is None:
        return None
    key = re.sub(r"\D", "", info.get("Id", ""))
    if len(key) != 44:
        return None
    model = _text(info, "ide/mod", NFE)
    return FiscalDocument(
        type=FiscalType.NFCE if model == "65" else FiscalType.NFE,
        key=key,
        number=_text(info, "ide/nNF", NFE),
        issuer=_text(info, "emit/xFant", NFE) or _text(info, "emit/xNome", NFE),
    )


def _identify_nfse(root: ET.Element) -> FiscalDocument | None:
    nfse = _self_or_child(root, f"{NFSE}NFSe")
    info = nfse.find(f"{NFSE}infNFSe") if nfse is not None else None
    if info is None:
        return None
    key = re.sub(r"\D", "", info.get("Id", ""))
    if len(key) != 50:
        return None
    return FiscalDocument(
        type=FiscalType.NFSE,
        key=key,
        number=_text(info, "nNFSe", NFSE),
        issuer=_text(info, "emit/xFant", NFSE) or _text(info, "emit/xNome", NFSE),
    )


def render_pdf(data: bytes, fiscal_type: str) -> bytes:
    """Gera o DANFE, o DANFCe ou o DANFSE do XML.

    O XML passa antes pelo ``parse_xml``, que barra DTD e entidades: a
    biblioteca lê o XML com o ElementTree sem essa proteção.
    """
    parse_xml(data)
    if fiscal_type == FiscalType.NFE:
        from brazilfiscalreport.danfe import Danfe as Report
    elif fiscal_type == FiscalType.NFCE:
        from brazilfiscalreport.danfce import Danfce as Report
    elif fiscal_type == FiscalType.NFSE:
        from brazilfiscalreport.danfse import Danfse as Report
    else:
        raise ValueError(f"Tipo de nota sem PDF: {fiscal_type!r}")
    return bytes(Report(xml=data).output())

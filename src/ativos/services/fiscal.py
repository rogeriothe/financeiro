"""Notas fiscais eletrônicas anexadas a ativos: reconhecimento e PDF.

Reconhece NF-e e NFC-e (portal fiscal) e a NFS-e nacional (SPED) pelo XML, e
gera o documento auxiliar com a BrazilFiscalReport: DANFE, DANFCe e DANFSE.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import models

NFE = "{http://www.portalfiscal.inf.br/nfe}"
NFSE = "{http://www.sped.fazenda.gov.br/nfse}"
DTD = re.compile(rb"<!DOCTYPE|<!ENTITY", re.IGNORECASE)
# Espaço em branco junto às tags: some no XML indentado ("<cDV>\n  0\n</cDV>").
PADDING = re.compile(rb">\s+|\s+<")
WARRANTY = re.compile(r"garantia\D{0,30}?(\d{1,3})\s*(mes(?:es)?|anos?)", re.I)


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
    biblioteca lê o XML com o ElementTree sem essa proteção. O XML indentado
    perde o espaço em volta dos valores: a biblioteca usa o texto cru como
    chave (``indPres``, ``modFrete``) e falharia com ``KeyError``.
    """
    parse_xml(data)
    data = PADDING.sub(lambda m: m.group().strip(), data)
    if fiscal_type == FiscalType.NFE:
        from brazilfiscalreport.danfe import Danfe as Report
    elif fiscal_type == FiscalType.NFCE:
        from brazilfiscalreport.danfce import Danfce as Report
    elif fiscal_type == FiscalType.NFSE:
        from brazilfiscalreport.danfse import Danfse as Report
    else:
        raise ValueError(f"Tipo de nota sem PDF: {fiscal_type!r}")
    return bytes(Report(xml=data).output())


@dataclass(frozen=True)
class Purchase:
    """O que a nota diz da compra, para cadastrar o ativo."""

    document: FiscalDocument
    name: str
    store: str
    purchase_date: date | None
    value: Decimal | None
    warranty_months: int
    notes: str


def _decimal(value: str) -> Decimal | None:
    try:
        return Decimal(value).quantize(Decimal("0.01")) if value else None
    except InvalidOperation:
        return None


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def _warranty_months(text: str) -> int:
    match = WARRANTY.search(text)
    if not match:
        return 0
    amount = int(match.group(1))
    return amount * 12 if match.group(2).lower().startswith("ano") else amount


def read_purchase(data: bytes) -> Purchase | None:
    """Lê da nota o bem comprado; None se o XML não for uma nota fiscal.

    Com vários itens, o ativo é o de maior valor e os demais vão nas
    observações. A garantia vem do texto da nota, quando ela a cita.
    """
    document = identify(data)
    if document is None:
        return None
    root = parse_xml(data)
    if document.type == FiscalType.NFSE:
        info = _self_or_child(root, f"{NFSE}infNFSe")
        dps = info.find(f".//{NFSE}infDPS")
        name = _text(dps, "serv/cServ/xDescServ", NFSE)
        value = _decimal(_text(dps, "valores/vServPrest/vServ", NFSE)) or _decimal(
            _text(info, "valores/vLiq", NFSE)
        )
        emitted = _text(dps, "dhEmi", NFSE) or _text(info, "dhProc", NFSE)
        items: list[tuple[str, Decimal | None]] = []
        extra = ""
    else:
        info = _self_or_child(root, f"{NFE}infNFe")
        items = [
            (
                _text(det, "prod/xProd", NFE),
                _decimal(_text(det, "prod/vProd", NFE)),
            )
            for det in info.findall(f"{NFE}det")
        ]
        name, value = max(items, key=lambda item: item[1] or 0, default=("", None))
        emitted = _text(info, "ide/dhEmi", NFE) or _text(info, "ide/dEmi", NFE)
        extra = _text(info, "infAdic/infCpl", NFE)

    notes = [f"Importado da {document.label} nº {document.number}, chave {document.key}."]
    others = [item for item in items if item[0] != name]
    if others:
        notes.append("Outros itens da nota:")
        notes.extend(
            f"- {item_name}" + (f" (R$ {item_value})" if item_value else "")
            for item_name, item_value in others
        )
    return Purchase(
        document=document,
        name=(name or document.title)[:150],
        store=document.issuer[:150],
        purchase_date=_date(emitted),
        value=value,
        warranty_months=_warranty_months(extra),
        notes="\n".join(notes),
    )

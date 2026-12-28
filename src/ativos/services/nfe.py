"""Leitura do XML da nota fiscal eletrônica (NF-e e NFC-e)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

NS = "http://www.portalfiscal.inf.br/nfe"
_Q = f"{{{NS}}}"
DOCTYPE = re.compile(rb"<!DOCTYPE|<!ENTITY", re.IGNORECASE)

MODELS = {"55": "NF-e", "65": "NFC-e"}
FREIGHT = {
    "0": "Por conta do emitente",
    "1": "Por conta do destinatário",
    "2": "Por conta de terceiros",
    "3": "Próprio, do remetente",
    "4": "Próprio, do destinatário",
    "9": "Sem frete",
}
PAYMENT = {
    "01": "Dinheiro",
    "02": "Cheque",
    "03": "Cartão de crédito",
    "04": "Cartão de débito",
    "05": "Crédito loja",
    "10": "Vale alimentação",
    "11": "Vale refeição",
    "12": "Vale presente",
    "13": "Vale combustível",
    "15": "Boleto",
    "16": "Depósito bancário",
    "17": "PIX",
    "18": "Transferência",
    "19": "Fidelidade",
    "90": "Sem pagamento",
    "99": "Outros",
}


class InvalidXML(ValueError):
    """O arquivo não é um XML que possamos ler com segurança."""


@dataclass
class Party:
    name: str = ""
    trade_name: str = ""
    document: str = ""
    state_registration: str = ""
    address: str = ""
    city: str = ""
    state: str = ""
    zip_code: str = ""
    phone: str = ""
    email: str = ""


@dataclass
class Item:
    code: str
    description: str
    ncm: str
    cfop: str
    unit: str
    quantity: Decimal
    unit_value: Decimal
    total: Decimal
    discount: Decimal


@dataclass
class Payment:
    method: str
    value: Decimal


@dataclass
class Installment:
    number: str
    due_date: str
    value: Decimal


@dataclass
class NFe:
    access_key: str
    model: str
    number: str
    series: str
    issued_at: datetime | None
    operation: str
    is_outgoing: bool
    issuer: Party
    recipient: Party
    items: list[Item] = field(default_factory=list)
    totals: dict[str, Decimal] = field(default_factory=dict)
    freight_mode: str = ""
    carrier: str = ""
    payments: list[Payment] = field(default_factory=list)
    installments: list[Installment] = field(default_factory=list)
    additional_info: str = ""
    protocol: str = ""
    authorized_at: datetime | None = None
    status: str = ""

    @property
    def label(self) -> str:
        return MODELS.get(self.model, "NF-e")

    @property
    def formatted_key(self) -> str:
        return " ".join(
            self.access_key[i : i + 4] for i in range(0, len(self.access_key), 4)
        )


def parse_xml(data: bytes) -> ET.Element:
    """Lê o XML recusando DTD e entidades, que uma NF-e nunca usa."""
    if DOCTYPE.search(data):
        raise InvalidXML("O XML não pode declarar DTD ou entidades.")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise InvalidXML("O arquivo não é um XML válido.") from exc


def _find(node: ET.Element | None, path: str) -> ET.Element | None:
    if node is None:
        return None
    return node.find("/".join(f"{_Q}{part}" for part in path.split("/")))


def _get(node: ET.Element | None, path: str) -> str:
    found = _find(node, path)
    return (found.text or "").strip() if found is not None else ""


def _decimal(node: ET.Element | None, path: str) -> Decimal:
    try:
        return Decimal(_get(node, path) or "0")
    except InvalidOperation:
        return Decimal("0")


def _datetime(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def format_document(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) == 14:
        return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"
    if len(digits) == 11:
        return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
    return value


def _party(node: ET.Element | None, address_tag: str) -> Party:
    address = _find(node, address_tag)
    street = ", ".join(
        part
        for part in (
            _get(address, "xLgr"),
            _get(address, "nro"),
            _get(address, "xCpl"),
            _get(address, "xBairro"),
        )
        if part
    )
    return Party(
        name=_get(node, "xNome"),
        trade_name=_get(node, "xFant"),
        document=format_document(
            _get(node, "CNPJ") or _get(node, "CPF") or _get(node, "idEstrangeiro")
        ),
        state_registration=_get(node, "IE"),
        address=street,
        city=_get(address, "xMun"),
        state=_get(address, "UF"),
        zip_code=_get(address, "CEP"),
        phone=_get(address, "fone"),
        email=_get(node, "email"),
    )


def read_nfe(data: bytes) -> NFe | None:
    """Devolve os dados da nota, ou None se o XML não for uma NF-e.

    Aceita o XML autorizado (``nfeProc``) e o da nota sozinha (``NFe``).
    """
    root = parse_xml(data)
    if root.tag == f"{_Q}nfeProc":
        nfe_node = _find(root, "NFe")
    elif root.tag == f"{_Q}NFe":
        nfe_node = root
    else:
        return None
    info = _find(nfe_node, "infNFe")
    if info is None:
        return None
    key = re.sub(r"\D", "", info.get("Id", ""))
    if len(key) != 44:
        return None

    ide = _find(info, "ide")
    totals_node = _find(info, "total/ICMSTot")
    transp = _find(info, "transp")
    prot = _find(root, "protNFe/infProt")

    items = []
    for det in info.findall(f"{_Q}det"):
        prod = _find(det, "prod")
        items.append(
            Item(
                code=_get(prod, "cProd"),
                description=_get(prod, "xProd"),
                ncm=_get(prod, "NCM"),
                cfop=_get(prod, "CFOP"),
                unit=_get(prod, "uCom"),
                quantity=_decimal(prod, "qCom"),
                unit_value=_decimal(prod, "vUnCom"),
                total=_decimal(prod, "vProd"),
                discount=_decimal(prod, "vDesc"),
            )
        )

    payments = [
        Payment(
            method=PAYMENT.get(_get(pag, "tPag"), _get(pag, "tPag")),
            value=_decimal(pag, "vPag"),
        )
        for pag in info.iter(f"{_Q}detPag")
    ]
    installments = [
        Installment(
            number=_get(dup, "nDup"),
            due_date=_get(dup, "dVenc"),
            value=_decimal(dup, "vDup"),
        )
        for dup in info.iter(f"{_Q}dup")
    ]

    return NFe(
        access_key=key,
        model=_get(ide, "mod"),
        number=_get(ide, "nNF"),
        series=_get(ide, "serie"),
        issued_at=_datetime(_get(ide, "dhEmi") or _get(ide, "dEmi")),
        operation=_get(ide, "natOp"),
        is_outgoing=_get(ide, "tpNF") != "0",
        issuer=_party(_find(info, "emit"), "enderEmit"),
        recipient=_party(_find(info, "dest"), "enderDest"),
        items=items,
        totals={
            tag: _decimal(totals_node, tag)
            for tag in (
                "vBC",
                "vICMS",
                "vBCST",
                "vST",
                "vProd",
                "vFrete",
                "vSeg",
                "vDesc",
                "vIPI",
                "vOutro",
                "vNF",
                "vTotTrib",
            )
        },
        freight_mode=FREIGHT.get(_get(transp, "modFrete"), ""),
        carrier=_get(transp, "transporta/xNome"),
        payments=payments,
        installments=installments,
        additional_info=_get(info, "infAdic/infCpl"),
        protocol=_get(prot, "nProt"),
        authorized_at=_datetime(_get(prot, "dhRecbto")),
        status=_get(prot, "xMotivo"),
    )

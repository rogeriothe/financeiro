"""DANFE simplificado em PDF, gerado a partir do XML da NF-e."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.graphics.barcode.code128 import Code128
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.templatetags.fmt import brl
from entries.services.report import _NumberedCanvas

from .nfe import NFe

WIDTH = 186 * mm  # A4 em pé com margens de 12 mm.
LINE = colors.HexColor("#94a3b8")
GRAY = colors.HexColor("#475569")

LABEL = ParagraphStyle(
    "label", fontName="Helvetica", fontSize=5.5, leading=7, textColor=GRAY
)
VALUE = ParagraphStyle("value", fontName="Helvetica", fontSize=8, leading=10)
VALUE_RIGHT = ParagraphStyle("value-right", parent=VALUE, alignment=TA_RIGHT)
SECTION = ParagraphStyle(
    "section", fontName="Helvetica-Bold", fontSize=7, leading=9, spaceBefore=6
)
ISSUER = ParagraphStyle("issuer", fontName="Helvetica-Bold", fontSize=10, leading=12)
SMALL = ParagraphStyle("small", fontName="Helvetica", fontSize=7, leading=9)
CENTER = ParagraphStyle("center", parent=SMALL, alignment=TA_CENTER)
TITLE = ParagraphStyle(
    "title", fontName="Helvetica-Bold", fontSize=14, leading=16, alignment=TA_CENTER
)
CELL = ParagraphStyle("cell", fontName="Helvetica", fontSize=6.5, leading=8)
CELL_RIGHT = ParagraphStyle("cell-right", parent=CELL, alignment=TA_RIGHT)
HEAD = ParagraphStyle("head", parent=CELL, fontName="Helvetica-Bold", fontSize=6)
HEAD_RIGHT = ParagraphStyle("head-right", parent=HEAD, alignment=TA_RIGHT)

GRID = [
    ("GRID", (0, 0), (-1, -1), 0.5, LINE),
    ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ("LEFTPADDING", (0, 0), (-1, -1), 3),
    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ("TOPPADDING", (0, 0), (-1, -1), 2),
    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
]


def _p(text: object, style: ParagraphStyle = VALUE) -> Paragraph:
    return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)


def _field(label: str, value: object, style: ParagraphStyle = VALUE) -> list:
    return [
        _p(label.upper(), LABEL),
        _p(value if value not in ("", None) else "—", style),
    ]


def _money(value: Decimal) -> str:
    return brl(value)


def _quantity(value: Decimal) -> str:
    text = f"{value:,.4f}".rstrip("0").rstrip(".")
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _row(
    fields: list[tuple[str, object] | tuple[str, object, ParagraphStyle]],
    widths: list[float],
) -> Table:
    total = sum(widths)
    table = Table(
        [[_field(*spec) for spec in fields]],
        colWidths=[WIDTH * w / total for w in widths],
    )
    table.setStyle(TableStyle(GRID))
    return table


def _header(nfe: NFe) -> Table:
    issuer = nfe.issuer
    city = " – ".join(part for part in (issuer.city, issuer.state) if part)
    issuer_lines = [
        _p(issuer.name, ISSUER),
        *([_p(issuer.trade_name, SMALL)] if issuer.trade_name else []),
        _p(issuer.address, SMALL),
        _p(
            " · ".join(
                p
                for p in (city, f"CEP {issuer.zip_code}" if issuer.zip_code else "")
                if p
            ),
            SMALL,
        ),
        *([_p(f"Fone {issuer.phone}", SMALL)] if issuer.phone else []),
    ]
    danfe = [
        _p("DANFE" if nfe.model != "65" else "DANFE NFC-e", TITLE),
        _p("Documento auxiliar da nota fiscal eletrônica", CENTER),
        Spacer(1, 2 * mm),
        _p(f"{'1 – Saída' if nfe.is_outgoing else '0 – Entrada'}", CENTER),
        Paragraph(
            f"<b>Nº {escape(nfe.number)}</b> · Série {escape(nfe.series)}", CENTER
        ),
    ]
    barcode = Code128(
        nfe.access_key, barHeight=11 * mm, barWidth=0.22 * mm, humanReadable=False
    )
    key = [
        barcode,
        Spacer(1, 1.5 * mm),
        _p("CHAVE DE ACESSO", LABEL),
        _p(nfe.formatted_key, ParagraphStyle("key", parent=SMALL, fontSize=7.5)),
        Spacer(1, 1 * mm),
        _p("Consulte em www.nfe.fazenda.gov.br/portal", LABEL),
    ]
    table = Table(
        [[issuer_lines, danfe, key]],
        colWidths=[WIDTH * 0.38, WIDTH * 0.22, WIDTH * 0.40],
    )
    table.setStyle(TableStyle([*GRID, ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    return table


def build_danfe(nfe: NFe) -> bytes:
    issuer, recipient, totals = nfe.issuer, nfe.recipient, nfe.totals
    protocol = " · ".join(
        part
        for part in (
            nfe.protocol,
            f"{nfe.authorized_at:%d/%m/%Y %H:%M}" if nfe.authorized_at else "",
        )
        if part
    )
    story: list[object] = [
        _header(nfe),
        _row(
            [
                ("Natureza da operação", nfe.operation),
                ("Protocolo de autorização", protocol or "Sem protocolo no XML"),
            ],
            [3, 2],
        ),
        _row(
            [
                ("Inscrição estadual", issuer.state_registration),
                ("CNPJ / CPF", issuer.document),
                (
                    "Data de emissão",
                    f"{nfe.issued_at:%d/%m/%Y %H:%M}" if nfe.issued_at else "",
                ),
            ],
            [1, 1, 1],
        ),
        _p("DESTINATÁRIO / REMETENTE", SECTION),
        _row(
            [
                ("Nome / razão social", recipient.name),
                ("CNPJ / CPF", recipient.document),
                ("Inscrição estadual", recipient.state_registration),
            ],
            [3, 1.3, 1.2],
        ),
        _row(
            [
                ("Endereço", recipient.address),
                ("Município", recipient.city),
                ("UF", recipient.state),
                ("CEP", recipient.zip_code),
            ],
            [3, 1.5, 0.4, 0.8],
        ),
    ]

    if nfe.installments or nfe.payments:
        story.append(_p("FATURA / PAGAMENTO", SECTION))
        parts = [
            f"{dup.number or '—'}: {dup.due_date[8:10]}/{dup.due_date[5:7]}/"
            f"{dup.due_date[:4]} · R$ {_money(dup.value)}"
            for dup in nfe.installments
        ] or [f"{pag.method}: R$ {_money(pag.value)}" for pag in nfe.payments]
        story.append(
            _row(
                [
                    (
                        "Duplicatas" if nfe.installments else "Forma de pagamento",
                        "   |   ".join(parts),
                    )
                ],
                [1],
            )
        )

    story.append(_p("CÁLCULO DO IMPOSTO", SECTION))
    money = [
        ("Base de cálculo do ICMS", "vBC"),
        ("Valor do ICMS", "vICMS"),
        ("Base de cálculo ICMS ST", "vBCST"),
        ("Valor do ICMS ST", "vST"),
        ("Valor total dos produtos", "vProd"),
        ("Valor do frete", "vFrete"),
        ("Valor do seguro", "vSeg"),
        ("Desconto", "vDesc"),
        ("Outras despesas", "vOutro"),
        ("Valor do IPI", "vIPI"),
        ("Tributos aproximados", "vTotTrib"),
        ("Valor total da nota", "vNF"),
    ]
    for start in (0, 6):
        story.append(
            _row(
                [
                    (label, _money(totals.get(tag, Decimal("0"))), VALUE_RIGHT)
                    for label, tag in money[start : start + 6]
                ],
                [1] * 6,
            )
        )

    story.append(_p("TRANSPORTADOR / VOLUMES", SECTION))
    story.append(
        _row(
            [
                ("Modalidade do frete", nfe.freight_mode),
                ("Transportadora", nfe.carrier),
            ],
            [1, 2],
        )
    )

    story.append(_p("DADOS DOS PRODUTOS / SERVIÇOS", SECTION))
    headers = [
        "Código",
        "Descrição",
        "NCM",
        "CFOP",
        "Un",
        "Qtd",
        "V. unit.",
        "V. total",
    ]
    widths = [w * mm for w in (20, 76, 15, 10, 9, 16, 20, 20)]
    rows: list[list[object]] = [
        [_p(h.upper(), HEAD_RIGHT if i >= 5 else HEAD) for i, h in enumerate(headers)]
    ]
    for item in nfe.items:
        rows.append(
            [
                _p(item.code, CELL),
                _p(item.description, CELL),
                _p(item.ncm, CELL),
                _p(item.cfop, CELL),
                _p(item.unit, CELL),
                _p(_quantity(item.quantity), CELL_RIGHT),
                _p(_money(item.unit_value), CELL_RIGHT),
                _p(_money(item.total), CELL_RIGHT),
            ]
        )
    items = Table(rows, colWidths=widths, repeatRows=1)
    items.setStyle(
        TableStyle([*GRID, ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9"))])
    )
    story.append(items)

    story.append(_p("DADOS ADICIONAIS", SECTION))
    story.append(_row([("Informações complementares", nfe.additional_info)], [1]))

    buffer = BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=14 * mm,
        title=f"DANFE {nfe.label} {nfe.number}",
        author="Maneki-Neko",
    ).build(story, canvasmaker=_NumberedCanvas)
    return buffer.getvalue()

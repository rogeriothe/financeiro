"""Relatório de lançamentos em PDF."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.templatetags.fmt import brl
from entries.models import Entry

TITLE = "Relatório de lançamentos"
HEADERS = (
    "Vencimento",
    "Descrição",
    "Categoria",
    "Centro de custo",
    "Tipo",
    "Valor original",
    "Realizado",
    "Pagamento",
    "Status",
)
# Somam 273 mm: A4 deitado com margens de 12 mm.
COLUMN_WIDTHS = [w * mm for w in (21, 66, 39, 39, 17, 25, 25, 21, 20)]
VALUE_COLUMNS = (5, 6)

GRAY = colors.HexColor("#64748b")
LINE = colors.HexColor("#e2e8f0")
HEADER_BACKGROUND = colors.HexColor("#f1f5f9")
OVERDUE = colors.HexColor("#b91c1c")

TITLE_STYLE = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=15, leading=19)
INFO_STYLE = ParagraphStyle(
    "info", fontName="Helvetica", fontSize=8.5, leading=12, textColor=GRAY
)
CELL_STYLE = ParagraphStyle("cell", fontName="Helvetica", fontSize=8, leading=10)
HEADER_STYLE = ParagraphStyle("header", parent=CELL_STYLE, fontName="Helvetica-Bold")
HEADER_RIGHT_STYLE = ParagraphStyle(
    "header-right", parent=HEADER_STYLE, alignment=TA_RIGHT
)
TOTAL_STYLE = ParagraphStyle(
    "total", parent=CELL_STYLE, fontSize=9, leading=12, alignment=TA_RIGHT
)


def _money(value: Decimal | None) -> str:
    return "—" if value is None else f"R$ {brl(abs(value))}"


def _signed_money(value: Decimal) -> str:
    return f"{'-' if value < 0 else ''}R$ {brl(abs(value))}"


def _text(value: object, style: ParagraphStyle = CELL_STYLE) -> Paragraph:
    """Texto que quebra linha; o escape impede marcação vinda do usuário."""
    return Paragraph(escape(str(value)), style)


class _NumberedCanvas(Canvas):
    """Adia a gravação das páginas para saber o total no rodapé."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._pages: list[dict] = []

    def showPage(self) -> None:  # noqa: N802 - nome definido pelo reportlab
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        for page in self._pages:
            self.__dict__.update(page)
            self.setFont("Helvetica", 8)
            self.setFillColor(GRAY)
            self.drawString(12 * mm, 7 * mm, "Maneki-Neko")
            self.drawRightString(
                self._pagesize[0] - 12 * mm,
                7 * mm,
                f"Página {self._pageNumber} de {len(self._pages)}",
            )
            super().showPage()
        super().save()


def build_entries_report(
    entries: Iterable[Entry],
    *,
    filters: list[tuple[str, str]],
    totals: dict[str, Decimal],
    generated_at: datetime,
    today: date,
) -> bytes:
    rows: list[list[object]] = [
        [
            _text(name, HEADER_RIGHT_STYLE if index in VALUE_COLUMNS else HEADER_STYLE)
            for index, name in enumerate(HEADERS)
        ]
    ]
    styles: list[tuple] = [
        ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BACKGROUND", (0, 0), (-1, 0), HEADER_BACKGROUND),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
        ("ALIGN", (VALUE_COLUMNS[0], 0), (VALUE_COLUMNS[-1], -1), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    for entry in entries:
        overdue = not entry.payment_date and entry.due_date < today
        if overdue:
            row = len(rows)
            styles.append(("TEXTCOLOR", (0, row), (0, row), OVERDUE))
            styles.append(("TEXTCOLOR", (-1, row), (-1, row), OVERDUE))
        rows.append(
            [
                f"{entry.due_date:%d/%m/%Y}",
                _text(entry.description),
                _text(entry.category.description),
                _text(entry.cost_center.description if entry.cost_center else "—"),
                "Receber" if entry.original_value >= 0 else "Pagar",
                _money(entry.original_value),
                _money(entry.received_value),
                f"{entry.payment_date:%d/%m/%Y}" if entry.payment_date else "—",
                "Vencido" if overdue else entry.status,
            ]
        )

    count = len(rows) - 1
    filter_text = " · ".join(f"{name}: {value}" for name, value in filters)
    story: list[object] = [
        _text(TITLE, TITLE_STYLE),
        _text(filter_text or "Sem filtros: todos os lançamentos", INFO_STYLE),
        _text(
            f"Gerado em {generated_at:%d/%m/%Y às %H:%M} · "
            f"{count} {'registro' if count == 1 else 'registros'}",
            INFO_STYLE,
        ),
        Spacer(1, 4 * mm),
    ]
    if count:
        table = Table(rows, colWidths=COLUMN_WIDTHS, repeatRows=1)
        table.setStyle(TableStyle(styles))
        story.append(table)
    else:
        story.append(_text("Nenhum lançamento encontrado com este filtro."))

    story.append(Spacer(1, 4 * mm))
    for label, prefix in (
        ("Receitas", "receitas"),
        ("Despesas", "despesas"),
        ("Resultado", "resultado"),
    ):
        singular = prefix == "resultado"
        planned = totals[f"{prefix}_{'previsto' if singular else 'previstas'}"]
        settled = totals[f"{prefix}_{'realizado' if singular else 'realizadas'}"]
        story.append(
            Paragraph(
                f"<b>{label}</b> · previsto {_signed_money(planned)}"
                f" · realizado {_signed_money(settled)}",
                TOTAL_STYLE,
            )
        )

    buffer = BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=14 * mm,
        title=TITLE,
        author="Maneki-Neko",
    ).build(story, canvasmaker=_NumberedCanvas)
    return buffer.getvalue()

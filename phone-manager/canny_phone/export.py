"""Saves tables as spreadsheets (CSV) or printable documents (PDF)."""

import csv
import html
import os
import re
from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter, QTextDocument

ROWS_PER_CHUNK = 200  # one huge QTextDocument gets very slow; many small ones do not
_PHONE_OR_NUMBER = re.compile(r"[+-][\d\s().,+-]*")


def _safe_cell(value) -> str:
    """Stops a spreadsheet running text such as '=HYPERLINK(...)' sent in a message."""
    text = str(value)
    if text[:1] in "=@\t\r" and text or text[:1] in "+-" and text and not _PHONE_OR_NUMBER.fullmatch(text):
        return "'" + text
    return text


def write_csv(path: Path, headers: list[str], rows) -> None:
    def write(temp):
        with open(temp, "w", newline="", encoding="utf-8-sig") as handle:  # the BOM makes Excel read accents
            writer = csv.writer(handle)
            writer.writerow(headers)
            writer.writerows([_safe_cell(v) for v in row] for row in rows)
    _replace(path, write)


def _replace(path: Path, write) -> None:
    """Writes beside the target, then swaps it in, so a failure never leaves half a file."""
    path = Path(path)
    temp = path.with_name(path.name + ".part")
    try:
        write(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _cell(value) -> str:
    return html.escape(str(value)).replace("\n", "<br>")


def write_pdf(path: Path, title: str, headers: list[str], rows) -> None:
    rows = list(rows)
    _replace(path, lambda temp: _render_pdf(temp, title, headers, rows))


def _render_pdf(path: Path, title: str, headers: list[str], rows: list) -> None:
    writer = QPdfWriter(str(path))
    writer.setTitle(title)
    writer.setResolution(96)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                                     QMarginsF(14, 14, 14, 14), QPageLayout.Unit.Millimeter))
    painter = QPainter()
    if not painter.begin(writer):
        raise OSError("The PDF could not be saved there.")
    try:
        width, height = writer.width(), writer.height()
        head = "".join(f'<th align="left" bgcolor="#e8ecf3">{_cell(h)}</th>' for h in headers)
        first = True
        for start in range(0, max(len(rows), 1), ROWS_PER_CHUNK):
            body = "".join("<tr>" + "".join(f"<td>{_cell(v)}</td>" for v in row) + "</tr>"
                           for row in rows[start:start + ROWS_PER_CHUNK])
            heading = f"<h2>{_cell(title)}</h2>" if start == 0 else ""
            document = QTextDocument()
            document.documentLayout().setPaintDevice(writer)
            document.setDefaultStyleSheet("body, td, th { font-family: sans-serif; font-size: 9pt; }")
            document.setHtml(f'{heading}<table width="100%" cellspacing="0" cellpadding="4" border="1"'
                             f' style="border-collapse: collapse; border-color: #c5ccd8">'
                             f"<thead><tr>{head}</tr></thead>{body}</table>")
            document.setPageSize(QSizeF(width, height))
            for page in range(document.pageCount()):
                if not first:
                    writer.newPage()
                first = False
                painter.save()
                painter.translate(0, -page * height)
                document.drawContents(painter, QRectF(0, page * height, width, height))
                painter.restore()
    finally:
        painter.end()

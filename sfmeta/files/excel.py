"""
Excel files, in the look the app always had: a dark title, a blue line with details, blue headers.
Rows are written one after the other, so large orgs do not fill the memory.
"""

import json
import os
import zipfile

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .names import saving

MAX_CELL = 32_767  # Excel refuses longer texts
MAX_ROWS = 1_000_000  # Excel allows 1,048,576 rows on a sheet
CUT = "… (cut: Excel allows 32,767 characters)"


def _look(size, bold=False, color=None, fill=None, across="left", down="center", line="medium", wrap=False):
    side = Side(style=line, color="ABABAB")
    return {"font": Font(name="Calibri", size=size, bold=bold, color=color), "fill": PatternFill("solid", start_color=fill, end_color=fill),
            "alignment": Alignment(horizontal=across, vertical=down, wrap_text=wrap or None), "border": Border(left=side, right=side, top=side, bottom=side)}


LOOKS = {
    "title": _look(14, True, "FFFFFF", "032D60"),
    "info": _look(11, False, "FFFFFF", "00A1E0"),
    "header": _look(12, True, "FFFFFF", "00A1E0", across="center"),
    "even": _look(11, fill="FFFFFF", down="top", line="thin", wrap=True),
    "odd": _look(11, fill="F7FBFF", down="top", line="thin", wrap=True),
    "total": _look(11, True, fill="E0E0E0", down="top", line="thin", wrap=True),
}


def safe_value(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float, bool)):
        return value
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    text = ILLEGAL_CHARACTERS_RE.sub("", text)
    return text[:MAX_CELL - len(CUT)] + CUT if len(text) > MAX_CELL else text


def sheet_name(name, used):
    """Excel: at most 31 characters, some characters not allowed, no name twice."""
    base = str(name or "Sheet")
    for c in ":\\/?*[]'":
        base = base.replace(c, "_")
    base = base[:31] or "Sheet"
    safe, n = base, 1
    while safe.lower() in used:
        n += 1
        safe = f"{base[:31 - len(str(n)) - 1]}_{n}"
    used.add(safe.lower())
    return safe


def sheet(name, title, info, headers, rows, total=None):
    """One sheet. total: a last line with the sums."""
    return {"name": name, "title": title, "info": info, "headers": headers, "rows": rows, "total": total}


def write_excel(path, sheets):
    """Returns the real path (another name when the file is open in Excel)."""
    book, used = Workbook(write_only=True), set()
    styles = {}

    def make(ws, look, value):
        cell = WriteOnlyCell(ws, value=None)
        if look not in styles:
            for part, style in LOOKS[look].items():
                setattr(cell, part, style)
            styles[look] = cell._style
        cell._style = styles[look]
        if value is not None:
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"  # a text that starts with "=" is a text, not a formula
        return cell

    for s in sheets:
        rows, headers = s["rows"], s["headers"]
        parts = [rows[i:i + MAX_ROWS] for i in range(0, len(rows), MAX_ROWS)] or [[]]
        for n, part in enumerate(parts, 1):
            ws = book.create_sheet(sheet_name(s["name"] if n == 1 else f"{s['name']} {n}", used))
            last = get_column_letter(max(1, len(headers)))
            for c, header in enumerate(headers, 1):
                longest = max([len(str(header))] + [len(str(r[c - 1])) for r in part[:100] if c <= len(r) and r[c - 1] is not None])
                ws.column_dimensions[get_column_letter(c)].width = min(max(longest + 2, 10), 50)
            ws.freeze_panes = "A4"
            ws.auto_filter.ref = f"A3:{last}{len(part) + 3}"
            for r, height in ((1, 25), (2, 20), (3, 20)):
                ws.row_dimensions[r].height = height
            for r, look, text in ((1, "title", s["title"]), (2, "info", s["info"])):
                ws.append([make(ws, look, safe_value(text))] + [make(ws, look, None) for _ in headers[1:]])
                if len(headers) > 1:
                    ws.merged_cells.add(f"A{r}:{last}{r}")
            ws.append([make(ws, "header", h) for h in headers])
            for r, row in enumerate(part, 4):
                look = "odd" if r % 2 else "even"
                ws.append([make(ws, look, safe_value(v)) for v in row])
            if s.get("total") and n == len(parts):
                ws.append([make(ws, "total", safe_value(v)) for v in s["total"]])
    with saving(path) as out:
        book.save(out.temp)
    return out.path


class ZipFile:
    """Puts finished files into one ZIP. Use it inside `with saving(path) as out`."""

    def __init__(self, path, compress=True):
        self.box = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED)
        self.folder = path + "_files"

    def text(self, name, text):
        self.box.writestr(name, text)

    def excel(self, name, sheets):
        os.makedirs(self.folder, exist_ok=True)
        temp = os.path.join(self.folder, "sheet.xlsx")
        real = write_excel(temp, sheets)
        self.box.write(real, name)
        os.remove(real)

    def __enter__(self):
        return self

    def __exit__(self, *problem):
        self.box.close()
        if os.path.isdir(self.folder):
            for name in os.listdir(self.folder):
                os.remove(os.path.join(self.folder, name))
            os.rmdir(self.folder)

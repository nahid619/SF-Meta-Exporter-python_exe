"""CSV files. Bangla and other scripts open correctly in Excel."""

import csv
import io
import json

from .names import saving


def cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value


def write_csv(path, headers, rows):
    """utf-8-sig puts a mark at the start that tells Excel which letters are used. Data Loader accepts it too."""
    with saving(path) as out:
        with open(out.temp, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            writer.writerows([cell(v) for v in row] for row in rows)
    return out.path


def csv_text(headers, rows, mark=True):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    writer.writerows([cell(v) for v in row] for row in rows)
    return ("\ufeff" if mark else "") + out.getvalue()

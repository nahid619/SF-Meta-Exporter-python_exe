"""File names that work on Windows, Mac and Linux, and safe saving."""

import contextlib
import os
import re
from types import SimpleNamespace


def safe_name(title, ending="", limit=180):
    """
    `ending` (Id, version, ".pdf") always stays complete: only the title is shortened.
    Bangla and other scripts need up to 4 bytes per letter, so bytes are counted, not letters.
    """
    clean = lambda text: re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", str(text or ""))
    size = lambda text: len(text.encode("utf-8", "replace"))
    tail = clean(ending)
    base = re.sub(r"\s+", " ", clean(title)).strip() or "untitled"
    if size(base) + size(tail) > limit:
        base = base.encode("utf-8", "replace")[:max(1, limit - size(tail))].decode("utf-8", "ignore").strip()
    # Windows does not allow a dot or space at the end, or names like "CON"
    name = (base + tail).rstrip(". ") or "untitled"
    return "_" + name if re.match(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name, re.I) else name


def unique(used, path):
    """"Pipeline.xlsx" the second time becomes "Pipeline_2.xlsx". Capital letters do not count."""
    base, ending = os.path.splitext(path)
    found, n = path, 1
    while found.lower() in used:
        n += 1
        found = f"{base}_{n}{ending}"
    used.add(found.lower())
    return found


def long_path(path):
    """Windows stops at 260 characters unless the path starts with \\\\?\\ """
    path = os.path.abspath(path)
    if os.name == "nt" and not path.startswith("\\\\"):
        return "\\\\?\\" + path
    return path


@contextlib.contextmanager
def saving(path):
    """
    Write to a temporary name first, so a stopped or failed export never leaves half a file.
    When the target is open in Excel, the file is saved beside it as "name (2)". The work is never lost.
    Use:  with saving(path) as out: write(out.temp)   …then out.path is the real place.
    """
    out = SimpleNamespace(temp=path + ".part", path=None)
    try:
        yield out
        base, ending = os.path.splitext(path)
        for n in range(1, 100):
            target = path if n == 1 else f"{base} ({n}){ending}"
            try:
                os.replace(out.temp, target)
                out.path = target
                break
            except PermissionError:
                if n == 99 or not os.path.exists(target):
                    raise
    finally:
        if os.path.exists(out.temp):
            os.remove(out.temp)

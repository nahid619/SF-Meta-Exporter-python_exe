"""
SF Meta Exporter: starts the app.

    pip install -r requirements.txt
    python main.py
"""

import os
import sys

# An exe without a console has no place to print to. Without this, the first print would stop it.
for name in ("stdout", "stderr"):
    if getattr(sys, name) is None:
        setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))

try:  # Pillow looks for this only while it runs, so PyInstaller would leave it out (Mac and Linux)
    import PIL._tkinter_finder  # noqa: E402, F401
except ImportError:
    pass

from sfmeta.ui.app import main  # noqa: E402

if __name__ == "__main__":
    main()

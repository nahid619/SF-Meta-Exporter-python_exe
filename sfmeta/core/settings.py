"""
What the app remembers: the Consumer Key, the colors, the last folder and so on.
Never a password or a login. The file is in the person's own settings folder, because the folder of the
exe is often not writable (Program Files). Older versions saved it next to the exe: it is taken over once.
"""

import json
import os
import sys

from .. import APP_NAME

FILE = "settings.json"
OLD_FILE = "sfmetaexporter_settings.json"


def folder():
    if os.environ.get("SFMETA_SETTINGS"):  # for the automatic tests
        return os.environ["SFMETA_SETTINGS"]
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, APP_NAME)


def app_folder():
    """The folder of the exe, or of main.py."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class Settings:
    def __init__(self):
        self.path = os.path.join(folder(), FILE)
        self.data = _read(self.path)
        if not self.data:
            old = _read(os.path.join(app_folder(), OLD_FILE))
            if old.get("oauth_client_id"):
                self.set(consumer_key=old["oauth_client_id"])

    def get(self, name, default=None):
        return self.data.get(name, default)

    def set(self, **values):
        """Returns False when it could not be saved. It still counts until the app closes."""
        self.data.update(values)
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2, ensure_ascii=False)
            os.replace(self.path + ".new", self.path)
            return True
        except OSError:
            return False

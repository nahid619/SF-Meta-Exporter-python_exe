"""
One running task. The work happens in a second thread, so the window never freezes. That thread must
not touch the window: it only puts messages into a queue, and the window reads them.
"""

import queue
import threading
import time
import traceback

from .util import Cancelled, OrgError


class Job:
    """What a tool gets: the org, and ways to say how it is going."""

    def __init__(self, client, org="", messages=None, cancel=None):
        self.messages = messages if messages is not None else queue.Queue()
        self.cancel = cancel or threading.Event()
        self.org = org
        self.client = client.using(self.cancel, lambda text: self.log("warn", text)) if client else None
        self.started = time.time()

    def progress(self, percent, text="", share=None):
        """share: how much of the long part is done (0 to 1), to guess the remaining time."""
        self.messages.put(("progress", (min(100, max(0, percent)), text, share)))

    def log(self, kind, text):
        """kind: info, success, warn or error"""
        self.messages.put(("log", (kind, text)))

    def show(self, view):
        self.messages.put(("show", view))

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()


def result(tone, title, numbers=(), notes=(), files=(), **more):
    """What a tool gives back. tone: good, warn or bad. files: paths the person can open."""
    return {"tone": tone, "title": title, "numbers": list(numbers), "notes": [n for n in notes if n], "files": list(files), **more}


def start(work, client, org=""):
    """
    Run work(job) in the background. The last message is always ("done", answer).
    An answer with "aborted" was made here, because the work was stopped or failed.
    """
    job = Job(client, org)

    def run():
        try:
            answer = work(job)
        except Cancelled:
            answer = result("warn", "Stopped", notes=["You stopped this before the end."], stopped=True, aborted=True)
        except OrgError as err:
            job.log("error", str(err))
            answer = result("bad", "This did not work", notes=[str(err)], error=err, aborted=True)
        except PermissionError as err:
            answer = result("bad", "The file could not be saved", notes=[f"Windows does not allow writing here: {err.filename}. Is the file open in Excel? Close it, or choose another folder."], error=err, aborted=True)
        except OSError as err:
            answer = result("bad", "The file could not be saved", notes=[f"{err.strerror or err}: {err.filename or ''}".strip(": ")], error=err, aborted=True)
        except Exception as err:  # our own mistake: show it, never leave the window waiting
            job.log("error", traceback.format_exc().strip())
            answer = result("bad", "Something went wrong in the app", notes=[f"{type(err).__name__}: {err}", "The details are in the log below."], error=err, aborted=True)
        job.messages.put(("done", answer))

    job.thread = threading.Thread(target=run, daemon=True)
    job.thread.start()
    return job

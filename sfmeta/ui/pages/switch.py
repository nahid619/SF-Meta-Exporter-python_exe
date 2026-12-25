"""SF Switch: choose what goes on or off, check the list, then change it."""

import time

import customtkinter as ctk

from ...core.util import count
from ...tools.switch import TYPES, deploy_changes, load_items
from .. import theme as T
from ..dialogs import Confirm, DetailDialog
from ..widgets import Button, Card, Empty, Note, Search, Select, Tabs, Text, Tree, collapse, switch_picture
from .base import Page


class SwitchPage(Page):
    tool, layout = "switch", "fill"

    def build(self):
        self.items, self.wanted, self.problems, self.words = None, {}, {}, ""  # wanted: Id → on or off; problems: Id → text
        self.start_card = self.add(Card(self.area, "Load your automation", "This only reads. It can take a minute in a large org."))
        button = self.start_card.add(Button(self.start_card.body, "Load rules, flows and triggers", self.load, "primary"))
        button.grid(sticky="w")
        self.work = self.add(self.panel(stop_note="Stopping. The change that is on its way is finished first."), gap=0)
        self.notes = self.add(ctk.CTkFrame(self.area, fg_color="transparent", height=0), gap=0)
        self.notes.columnconfigure(0, weight=1)

        card = self.list_card = self.add(Card(self.area, "1. Choose what to change"), grow=True, gap=0)
        self.reload = card.action(Button(card.actions, "Reload", self.reload_type, small=True, picture="refresh"))
        self.tabs = card.add(Tabs(card.body, [(k, many) for k, (_, many) in TYPES.items()], self._type))
        self.about = card.add(Text(card.body, "", 13, color=T.TONES["warn"][1]), gap=6)
        line = card.add(ctk.CTkFrame(card.body, fg_color="transparent"))
        line.columnconfigure(0, weight=1)
        self.search = Search(line, "Search by name or object", self._search)
        self.search.grid(row=0, column=0, sticky="ew")
        self.object = Select(line, [("", "All objects")], lambda v: self._fill(), width=210)
        self.object.grid(row=0, column=1, padx=(10, 0))
        self.all_off = Button(line, "Turn all off", lambda: self._bulk(False), small=True)
        self.all_off.grid(row=0, column=2, padx=(10, 0))
        self.all_on = Button(line, "Turn all on", lambda: self._bulk(True), small=True)
        self.all_on.grid(row=0, column=3, padx=(8, 0))
        self.tree = card.add(Tree(card.body, columns=("name", "object", "info"), show="tree headings", height=5), grow=True)
        self.tree.near_end = self._more
        self.view, s = self.tree.view, T.scale(self)
        for c, text, width, stretch in (("#0", "On or off", 96, False), ("name", "Name", 280, True), ("object", "Object", 180, True), ("info", "Details", 330, True)):
            self.view.heading(c, text=text, anchor="w")
            self.view.column(c, width=round(width * s), minwidth=round(80 * s), stretch=stretch)
        self.view.bind("<ButtonRelease-1>", self._click)
        self.view.bind("<Double-1>", self._details)
        self.view.bind("<space>", lambda e: (self._toggle(self.view.focus()), "break")[1])
        self.empty = Empty(card.body, "Nothing found")

        self.foot = self.add(ctk.CTkFrame(self.area, fg_color=T.CARD, corner_radius=12, border_width=1, border_color=T.LINK), gap=12)
        self.foot.columnconfigure(0, weight=1)
        self.number = Text(self.foot, "", 15, True, T.TEXT, wrap=False)
        self.number.grid(row=0, column=0, sticky="w", padx=20, pady=(10, 0))
        Text(self.foot, "Nothing has changed in Salesforce yet.", 13, color=T.TEXT_3, wrap=False).grid(row=1, column=0, sticky="w", padx=20, pady=(0, 10))
        Button(self.foot, "Undo my choices", self._reset, picture="undo").grid(row=0, column=1, rowspan=2, padx=(0, 10))
        Button(self.foot, "Check and change", lambda: self._confirm(self.changes()), "primary").grid(row=0, column=2, rowspan=2, padx=(0, 16))
        self.app.bind("<<Theme>>", lambda e: self.winfo_exists() and self.items is not None and self._fill(), add="+")
        self._stage()

    def _stage(self):
        """Show only the parts that make sense now."""
        loaded, busy = self.items is not None, self.work.running
        self.start_card.grid() if not loaded and not busy else self.start_card.grid_remove()
        self.list_card.grid() if loaded else self.list_card.grid_remove()
        self.foot.grid() if self.wanted and not busy else self.foot.grid_remove()
        self.number.configure(text=f"2. {count(len(self.wanted), 'change')} chosen")
        for part in (self.reload, self.all_on, self.all_off, self.tabs, self.object):
            part.enable(loaded and not busy)

    # ── Loading ──────────────────────────────────────────────────────────────

    def load(self, kinds=None):
        def done(answer):
            items, problems = answer
            fresh = {i["id"] for i in items}
            kept = [i for i in self.items or [] if kinds and i["type"] not in kinds and i["id"] not in fresh]
            self.items = kept + items
            known = {i["id"]: i["active"] for i in self.items}
            self.wanted = {i: on for i, on in self.wanted.items() if i in known and known[i] != on}
            self._undo_note(problems)
            for kind, (_, many) in TYPES.items():
                self.tabs.name(kind, f"{many} ({sum(1 for i in self.items if i['type'] == kind):,})")
            self._type(self.tabs.value)
        self.problems = {}
        self.work.run(lambda job: load_items(job, kinds), done=done, failed=lambda a: self._stage(), quiet=True, slim=self.items is not None, title="Loading")
        self._stage()

    def reload_type(self):
        """Only the kind that is open. Your choices of the other kinds stay."""
        kind = self.tabs.value
        mine = {i["id"] for i in self.items if i["type"] == kind}
        lost = [i for i in self.wanted if i in mine]

        def go():
            for i in lost:
                self.wanted.pop(i, None)
            self.load([kind])
        if lost:
            Confirm(self.app, "Reload this list?", [f"You chose {count(len(lost), 'change')} here that {'is' if len(lost) == 1 else 'are'} not made yet. Reloading removes {'it' if len(lost) == 1 else 'them'}."], "Reload", go)
        else:
            go()

    # ── The list ─────────────────────────────────────────────────────────────

    def _type(self, kind):
        self.tabs.choose(kind)
        self.about.configure(text={"WorkflowRule": "Salesforce ended the support for workflow rules in December 2025. They still run. Plan to move them to flows.",
                                   "ApexTrigger": "Triggers are changed with a deployment. In production Salesforce runs all your own tests first. That can take several minutes."}.get(kind, ""))
        self.about.grid() if self.about.cget("text") else self.about.grid_remove()
        self.object.fill([("", "All objects")] + sorted({i["object"] for i in self.items if i["type"] == kind and i["object"]}, key=str.lower))
        self._fill()

    def _search(self, words):
        self.words = words
        if self.items is not None:
            self._fill()

    def _visible(self):
        kind, on_object, w = self.tabs.value, self.object.value, self.words
        return [i for i in self.items if i["type"] == kind and (not on_object or i["object"] == on_object) and (w in i["name"].lower() or w in i["object"].lower())]

    def _fill(self):
        place = self.view.yview()[0]
        self.view.delete(*self.view.get_children())
        for tag, tone in (("bad", "bad"), ("changed", "warn")):
            self.view.tag_configure(tag, foreground=T.now(T.TONES[tone][1]))
        self.view.tag_configure("locked", foreground=T.now(T.TEXT_3))
        found = self._visible()
        self.visible, self.waiting = found, list(found)
        self._more()
        self.view.yview_moveto(place)
        if found:
            self.empty.grid_remove()
            self.tree.grid()
        else:
            self.tree.grid_remove()
            self.empty.title.configure(text="Nothing found" if any(i["type"] == self.tabs.value for i in self.items) else f"There are no {TYPES[self.tabs.value][1].lower()}")
            self.empty.grid(row=20, column=0)
        self.all_on.configure(text=f"Turn all {len(found):,} on")
        self.all_off.configure(text=f"Turn all {len(found):,} off")
        self._stage()

    def _more(self):
        part, self.waiting = getattr(self, "waiting", [])[:300], getattr(self, "waiting", [])[300:]
        for i in part:
            self.view.insert("", "end", iid=i["id"], **self._line(i))

    def _line(self, i):
        on = self.wanted.get(i["id"], i["active"])
        problem, changed = self.problems.get(i["id"]), i["id"] in self.wanted
        info = f"Not changed: {problem}" if problem else f"Cannot be changed here: {i['locked'][0].lower() + i['locked'][1:]}" if i["locked"] else i["info"]
        return {"image": switch_picture(self, on, bool(i["locked"])), "text": " On" if on else " Off", "values": (i["name"] + ("  (will change)" if changed else ""), i["object"], " ".join(info.split())),
                "tags": ("bad",) if problem else ("changed",) if changed else ("locked",) if i["locked"] else ()}

    def _item(self, item_id):
        return next((i for i in self.items if i["id"] == item_id), None)

    def _click(self, event):
        if self.view.identify_region(event.x, event.y) == "tree":
            self._toggle(self.view.identify_row(event.y))

    def _toggle(self, item_id):
        item = self._item(item_id) if item_id and not self.work.running else None
        if item:
            self._want([item], not self.wanted.get(item_id, item["active"]))

    def _bulk(self, on):
        self._want(self.visible, on)

    def _want(self, items, on):
        for i in items:
            if i["locked"]:
                continue
            self.problems.pop(i["id"], None)
            if i["active"] == on:
                self.wanted.pop(i["id"], None)
            else:
                self.wanted[i["id"]] = on
            if self.view.exists(i["id"]):
                self.view.item(i["id"], **self._line(i))
        self._stage()

    def _reset(self):
        self.wanted = {}
        self._fill()

    def _details(self, event):
        item = self._item(self.view.identify_row(event.y))
        if item and self.view.identify_region(event.x, event.y) == "cell":
            DetailDialog(self.app, item["name"], [("Type", TYPES[item["type"]][0]), ("Object", item["object"] or "(no object)"), ("State in Salesforce", "On" if item["active"] else "Off"), ("Details", item["info"]),
                                                  ("Cannot be changed", item["locked"] or "No, it can be changed"), ("Id", item["id"])] + ([("Problem", self.problems[item["id"]])] if item["id"] in self.problems else []))

    # ── Changing ─────────────────────────────────────────────────────────────

    def changes(self):
        return [{**i, "active": self.wanted[i["id"]]} for i in self.items if i["id"] in self.wanted]

    def _confirm(self, changes, is_undo=False):
        lines = ["This changes your org at once, for all users."]
        if any(c["type"] == "ApexTrigger" for c in changes):
            lines.append("Salesforce may run your Apex tests for the triggers. When a test fails, no trigger is changed.")
        Confirm(self.app, "Undo the last change?" if is_undo else f"Make {count(len(changes), 'change')}?", lines, "Undo now" if is_undo else "Change now", lambda: self._change(changes, is_undo), "DEPLOY",
                [("Turn on" if c["active"] else "Turn off", "good" if c["active"] else "warn", f"{c['name']}   {TYPES[c['type']][0]}{', ' + c['object'] if c['object'] else ''}") for c in changes])

    def _change(self, changes, is_undo):
        before, wanted = {i["id"]: dict(i) for i in self.items}, {c["id"]: c["active"] for c in changes}

        def done(answer):
            fine = [i for i, problem in answer["done"].items() if not problem]
            self.problems = {i: problem for i, problem in answer["done"].items() if problem}
            for i in self.items:
                if i["id"] in fine:
                    i["active"] = wanted[i["id"]]
                    self.wanted.pop(i["id"], None)
            if fine and not is_undo:
                self._save_undo([before[i] for i in fine])
            elif is_undo and len(fine) == len(changes):
                self._save_undo(None)
            self._undo_note()
            self._fill()
        self.work.run(lambda job: deploy_changes(job, changes), done=done, failed=lambda a: self._stage(), title="Changing")
        self._stage()

    # ── Undo ─────────────────────────────────────────────────────────────────

    def _save_undo(self, items):
        """How each changed item was before. Remembered for each org, also after the app was closed."""
        every = dict(self.app.settings.get("switch_undo", {}))
        host = self.app.login.host
        if items:
            every[host] = {"when": time.strftime("%Y-%m-%d %H:%M"), "items": items}
        else:
            every.pop(host, None)
        self.app.settings.set(switch_undo=every)

    def _undo_note(self, problems=()):
        for w in self.notes.winfo_children():
            w.destroy()
        for p in problems:
            Note(self.notes, p, "warn").grid(sticky="ew", pady=(0, 10))
        undo = self.app.settings.get("switch_undo", {}).get(self.app.login.host)
        if undo:
            Note(self.notes, f"Made with this app on {undo['when']}.", title="You can undo the last change", button=(f"Undo {count(len(undo['items']), 'item')}", self._undo)).grid(sticky="ew", pady=(0, 12))
        elif not problems:
            collapse(self.notes)

    def _undo(self):
        """Only what is really different now can be undone."""
        now = {i["id"]: i for i in self.items}
        back = [{**now[u["id"]], "active": u["active"], "version": u.get("version", 0)} for u in self.app.settings.get("switch_undo", {})[self.app.login.host]["items"] if u["id"] in now and now[u["id"]]["active"] != u["active"]]
        if back:
            self._confirm(back, True)
        else:
            self._save_undo(None)
            self._undo_note()

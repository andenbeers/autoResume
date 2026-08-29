"""
autoResume — desktop app.

    python app.py

Four views: edit the master profile, paste a job posting and generate a
tailored resume, browse everything generated, and set up the model provider.
"""

import json
import os
import queue
import subprocess
import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

import docx_export
import paths
import preview
import providers
import resume_core as core
import theme as t

ctk.set_appearance_mode("dark")

# key -> (label, placeholder) for each list-style profile section
SECTION_FIELDS = {
    "education": [
        ("school", "School", "Cal Poly Pomona"),
        ("degree", "Degree", "B.S. in Computer Science"),
        ("location", "Location", "Pomona, CA"),
        ("gpa", "GPA (optional)", "3.8"),
    ],
    "experience": [
        ("title", "Title", "Software Engineering Intern"),
        ("organization", "Organization", "Company name"),
        ("location", "Location", "City, State"),
        ("start_date", "Start date", "August 2025"),
        ("end_date", "End date", "Present"),
    ],
    "projects": [
        ("name", "Name", "Court Ledger"),
        ("subtitle", "Subtitle", "court-ledger.com  ·  or 'PyTorch, CUDA'"),
    ],
    "leadership": [
        ("title", "Role", "President"),
        ("organization", "Organization", "Engineering Club"),
        ("location", "Location", "Optional"),
        ("dates", "Dates", "2025 - Present"),
    ],
}

# custom sections use one generic shape so they fit any field
CUSTOM_FIELDS = [
    ("title", "Title", "ICU Rotation  ·  or a license, publication, award"),
    ("subtitle", "Organization", "Loma Linda University Medical Center"),
    ("dates", "Dates / detail", "Spring 2026  ·  or '120 hours'"),
]

NOTES_HINT = ("Plain, messy notes: what you did, tools, outcomes. "
              "The model writes the polished bullets.")

SECTION_SPECS = {
    "experience": ("Experience",
                   "Jobs, internships, clinicals, placements."),
    "education": ("Education", "Schools, degrees, coursework."),
    "projects": ("Projects", "Optional. Portfolio, research, independent work. "
                             "Many fields don't use one; leaving it empty is fine."),
    "skills": ("Skills", "Position only. The text itself is in the Skills card above."),
    "leadership": ("Leadership", "Optional. Clubs, orgs, volunteering, anything you ran."),
}

SUGGESTED_SECTIONS = ["Certifications & Licenses", "Clinical Experience", "Research",
                      "Publications", "Teaching Experience", "Awards & Honors",
                      "Languages", "Volunteer Work"]

LEVEL_COLORS = {1: t.SUCCESS, 2: t.ACCENT, 3: t.ACCENT, 4: t.WARNING, 5: t.DANGER}
LEVEL_WARNING = {
    4: "You will be asked about these in a technical screen.",
    5: "Claims you have never touched. Read the invented list before you send it.",
}


# --------------------------------------------------------------------------- profile


DRAG_HANDLE = "\u2261"  # three bars, the usual "grab me" affordance


def drop_index(widgets, pointer_y):
    """Where a dragged row belongs, given the pointer's screen y."""
    for i, w in enumerate(widgets):
        if pointer_y < w.winfo_rooty() + w.winfo_height() / 2:
            return i
    return len(widgets) - 1


class DragHandle(ctk.CTkLabel):
    """Grab area that reorders its owner's list while dragging."""

    def __init__(self, master, owner, siblings, on_move, on_drop=None):
        super().__init__(master, text=DRAG_HANDLE, font=t.font(14),
                         text_color=t.MUTED, width=18, cursor="fleur")
        self.owner = owner
        self.siblings = siblings      # callable returning the ordered widget list
        self.on_move = on_move        # (widget, new_index) -> None
        self.on_drop = on_drop
        self.dragging = False
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)

    def _press(self, _event):
        self.dragging = True
        self.owner.configure(border_color=t.ACCENT, border_width=2)

    def _motion(self, event):
        if not self.dragging:
            return
        widgets = self.siblings()
        if self.owner not in widgets or len(widgets) < 2:
            return
        target = drop_index(widgets, event.y_root)
        if widgets.index(self.owner) != target:
            self.on_move(self.owner, target)

    def _release(self, _event):
        if not self.dragging:
            return
        self.dragging = False
        self.owner.configure(border_color=t.BORDER, border_width=1)
        if self.on_drop:
            self.on_drop()


class EntryCard(t.Card):
    """One profile entry. Collapses to its title, and drags to reorder."""

    def __init__(self, master, fields, data, on_remove, on_dirty=None,
                 siblings=None, on_move=None):
        super().__init__(master, fg_color=t.SURFACE_2)
        self.fields = {}
        self.on_dirty = on_dirty
        self.expanded = True
        self.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 0))
        head.grid_columnconfigure(2, weight=1)

        if siblings and on_move:
            DragHandle(head, self, siblings, on_move, on_dirty).grid(
                row=0, column=0, sticky="w", padx=(0, 2))
        self.chevron = ctk.CTkButton(
            head, text="\u25be", width=24, height=24, corner_radius=6,
            font=t.font(12), fg_color="transparent", hover_color=t.SURFACE_3,
            text_color=t.MUTED, command=self.toggle)
        self.chevron.grid(row=0, column=1, sticky="w")
        self.title_label = ctk.CTkLabel(head, text="", font=t.font(13, "bold"),
                                        text_color=t.TEXT, anchor="w")
        self.title_label.grid(row=0, column=2, sticky="ew", padx=(4, 0))
        self.title_label.bind("<Button-1>", lambda _e: self.toggle())
        t.ghost_button(head, "Remove", lambda: on_remove(self),
                       width=72, color=t.DANGER).grid(row=0, column=3, sticky="e")

        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.grid(row=1, column=0, sticky="ew")
        self.body.grid_columnconfigure((0, 1), weight=1, uniform="c")

        for i, (key, label, placeholder) in enumerate(fields):
            f = t.Field(self.body, label, placeholder)
            f.set(data.get(key, ""))
            f.grid(row=i // 2, column=i % 2, sticky="ew", padx=12, pady=(10, 0))
            self.fields[key] = f
            f.entry.bind("<KeyRelease>", lambda _e: self._changed())

        self.notes = t.NotesBox(self.body, "Notes", height=100)
        self.notes.set(data.get("notes", ""))
        self.notes.grid(row=(len(fields) + 1) // 2, column=0, columnspan=2,
                        sticky="ew", padx=12, pady=(12, 14))
        self.notes.box.bind("<KeyRelease>", lambda _e: self._changed())

        self._primary_key = fields[0][0]
        self._sync_title()

    def _changed(self):
        self._sync_title()
        if self.on_dirty:
            self.on_dirty()

    def _sync_title(self):
        text = self.fields[self._primary_key].get() or "Untitled entry"
        if "[INCOMPLETE" in self.notes.get().upper():
            text += "   \u26a0 incomplete"
        elif not self.notes.get():
            text += "   \u00b7 no notes yet"
        self.title_label.configure(text=text)

    def toggle(self):
        self.expanded = not self.expanded
        self.chevron.configure(text="\u25be" if self.expanded else "\u25b8")
        if self.expanded:
            self.body.grid()
        else:
            self.body.grid_remove()

    def collect(self):
        data = {k: f.get() for k, f in self.fields.items()}
        data["notes"] = self.notes.get()
        return data


class ListSection(t.Card):
    """A profile section: a draggable heading over a draggable list of entries."""

    def __init__(self, master, key, title, subtitle, fields, on_dirty=None,
                 on_remove_section=None, siblings=None, on_move=None):
        super().__init__(master, fg_color="transparent", border_width=1,
                         border_color=t.BORDER)
        self.key = key                  # fixed-section key, or None for custom
        self.custom = key is None
        self.fields = fields
        self.cards = []
        self.on_dirty = on_dirty
        self.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 0))
        head.grid_columnconfigure(1, weight=1)
        if siblings and on_move:
            DragHandle(head, self, siblings, on_move, on_dirty).grid(
                row=0, column=0, sticky="w", padx=(0, 8))
        self.title_label = t.Heading(head, title, size=15)
        self.title_label.grid(row=0, column=1, sticky="w")
        self.count_label = t.SubText(head, "", size=11)
        self.count_label.grid(row=0, column=2, sticky="e", padx=(0, 10))
        if on_remove_section:
            t.ghost_button(head, "Remove section", lambda: on_remove_section(self),
                           width=120, color=t.DANGER).grid(row=0, column=3,
                                                           sticky="e", padx=(0, 6))
        t.ghost_button(head, "+ Add", self.add_blank, width=70).grid(
            row=0, column=4, sticky="e")
        t.SubText(self, subtitle, size=11).grid(row=1, column=0, sticky="ew",
                                                padx=12, pady=(2, 8))

        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))
        self.body.grid_columnconfigure(0, weight=1)
        self.empty = t.SubText(self.body, "Empty. This section is left off the resume.")

    @property
    def title(self):
        return self.title_label.cget("text")

    @property
    def order_name(self):
        """What this section is called in the saved section order."""
        return self.key or self.title

    def load(self, entries):
        for card in self.cards:
            card.destroy()
        self.cards = []
        for entry in entries or []:
            self.cards.append(self._make(entry))
        self._relayout()

    def _make(self, data):
        return EntryCard(self.body, self.fields, data, self._remove, self.on_dirty,
                         siblings=lambda: self.cards, on_move=self._move)

    def add_blank(self):
        self.cards.append(self._make({}))
        self._relayout()
        if self.on_dirty:
            self.on_dirty()

    def _move(self, card, index):
        self.cards.remove(card)
        self.cards.insert(index, card)
        self._relayout()

    def _remove(self, card):
        self.cards.remove(card)
        card.destroy()
        self._relayout()
        if self.on_dirty:
            self.on_dirty()

    def _relayout(self):
        self.empty.grid_forget()
        for i, card in enumerate(self.cards):
            card.grid(row=i, column=0, sticky="ew", pady=(0, 8))
        if not self.cards:
            self.empty.grid(row=0, column=0, sticky="w", pady=(0, 8))
        n = len(self.cards)
        self.count_label.configure(
            text="" if not n else f"{n} entr{'y' if n == 1 else 'ies'}")

    def collect(self):
        return [c.collect() for c in self.cards]


class ImportDialog(ctk.CTkToplevel):
    """Paste an existing resume; the model turns it into profile notes."""

    def __init__(self, parent, on_done):
        super().__init__(parent)
        self.on_done = on_done
        self.queue = queue.Queue()
        self.title("Import from a resume")
        self.geometry("760x620")
        self.configure(fg_color=t.BG)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.transient(parent)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=22, pady=(20, 10))
        head.grid_columnconfigure(0, weight=1)
        t.Heading(head, "Import from a resume", size=18).grid(row=0, column=0, sticky="w")
        t.SubText(head, "Paste the text of a resume you already have. It gets pulled "
                        "apart into notes you can edit, and nothing is saved until you "
                        "press Save Profile.",
                  size=11, wraplength=700).grid(row=1, column=0, sticky="w", pady=(2, 0))

        card = t.Card(self)
        card.grid(row=1, column=0, sticky="nsew", padx=22, pady=(0, 12))
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(1, weight=1)
        bar = ctk.CTkFrame(card, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        bar.grid_columnconfigure(0, weight=1)
        self.counter = t.SubText(bar, "empty", size=11)
        self.counter.grid(row=0, column=0, sticky="w")
        t.ghost_button(bar, "Paste", self.paste, width=64).grid(row=0, column=1, padx=6)
        t.ghost_button(bar, "Open .txt", self.open_file, width=84).grid(row=0, column=2)

        self.text = ctk.CTkTextbox(
            card, font=t.font(12), wrap="word", fg_color=t.SURFACE_2,
            border_color=t.BORDER, border_width=1, text_color=t.TEXT, corner_radius=8,
            scrollbar_button_color=t.SURFACE_3, scrollbar_button_hover_color=t.BORDER)
        self.text.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 16))
        self.text.bind("<KeyRelease>", lambda _e: self._count())

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="ew", padx=22, pady=(0, 20))
        foot.grid_columnconfigure(1, weight=1)
        self.mode = ctk.StringVar(value="merge")
        modes = ctk.CTkSegmentedButton(
            foot, values=["Add to my profile", "Replace everything"],
            command=lambda v: self.mode.set("merge" if v.startswith("Add") else "replace"),
            font=t.font(12), height=32, fg_color=t.SURFACE,
            selected_color=t.ACCENT, selected_hover_color=t.ACCENT_HOVER,
            unselected_color=t.SURFACE, unselected_hover_color=t.SURFACE_3,
            text_color=t.TEXT)
        modes.set("Add to my profile")
        modes.grid(row=0, column=0, sticky="w")
        self.status = t.SubText(foot, "", size=11, wraplength=380)
        self.status.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.go = t.primary_button(foot, "Import", self.run, width=120)
        self.go.grid(row=0, column=2, sticky="e")

        self.after(200, self.focus_force)
        self._count()

    def _count(self):
        words = len(self.text.get("1.0", "end").split())
        self.counter.configure(text="empty" if not words else f"{words} words")

    def paste(self):
        try:
            self.text.insert("insert", self.clipboard_get())
        except Exception:  # noqa: BLE001 - empty or non-text clipboard
            self.status.configure(text="Clipboard is empty or not text.",
                                  text_color=t.WARNING)
        self._count()

    def open_file(self):
        chosen = filedialog.askopenfilename(
            parent=self, title="Open resume text",
            filetypes=[("Text", "*.txt *.md"), ("All files", "*.*")])
        if not chosen:
            return
        try:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", Path(chosen).read_text(encoding="utf-8",
                                                           errors="replace"))
        except OSError as exc:
            self.status.configure(text=str(exc), text_color=t.DANGER)
        self._count()

    def run(self):
        text = self.text.get("1.0", "end").strip()
        if not text:
            self.status.configure(text="Paste a resume first.", text_color=t.WARNING)
            return
        if not providers.has_key(core.provider()):
            self.status.configure(text="No API key set. Open Settings first.",
                                  text_color=t.DANGER)
            return
        self.go.configure(state="disabled", text="Reading...")
        self.status.configure(text="Pulling the resume apart. Usually 20-40 seconds.",
                              text_color=t.ACCENT)
        threading.Thread(target=self._work, args=(text,), daemon=True).start()
        self.after(150, self._poll)

    def _work(self, text):
        try:
            self.queue.put(("ok", core.import_profile(text)))
        except core.ResumeError as exc:
            self.queue.put(("err", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("err", f"Unexpected error: {exc}"))

    def _poll(self):
        try:
            kind, payload = self.queue.get_nowait()
        except queue.Empty:
            self.after(150, self._poll)
            return
        self.go.configure(state="normal", text="Import")
        if kind == "err":
            self.status.configure(text=payload, text_color=t.DANGER)
            return
        self.on_done(payload, self.mode.get())
        self.destroy()


class OrderOnlySection(t.Card):
    """A section whose content lives elsewhere (Skills) but whose position on
    the page is still dragged into place here."""

    def __init__(self, master, key, title, subtitle, siblings, on_move, on_dirty):
        super().__init__(master, fg_color="transparent", border_width=1,
                         border_color=t.BORDER)
        self.key = key
        self.custom = False
        self.cards = []
        self.grid_columnconfigure(1, weight=1)
        DragHandle(self, self, siblings, on_move, on_dirty).grid(
            row=0, column=0, sticky="w", padx=(12, 8), pady=14)
        self.title_label = t.Heading(self, title, size=15)
        self.title_label.grid(row=0, column=1, sticky="w")
        t.SubText(self, subtitle, size=11).grid(row=0, column=2, sticky="e",
                                                padx=16, pady=14)

    @property
    def title(self):
        return self.title_label.cget("text")

    @property
    def order_name(self):
        return self.key

    def load(self, entries):
        pass

    def collect(self):
        return []


class ProfileView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.sections = []          # every ListSection, in page order
        self.dirty = False
        self.queue = queue.Queue()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=26, pady=(22, 12))
        bar.grid_columnconfigure(0, weight=1)
        t.Heading(bar, "Master Profile", size=22).grid(row=0, column=0, sticky="w")
        t.SubText(bar, "Everything you've done, in any field. Drag sections and "
                       "entries to set the order they print in.").grid(
            row=1, column=0, sticky="w", pady=(2, 0))
        self.status = t.SubText(bar, "", wraplength=280)
        self.status.grid(row=0, column=1, rowspan=2, padx=(0, 12), sticky="e")
        self.full_btn = t.ghost_button(bar, "Full resume", self.generate_full, width=104)
        self.full_btn.grid(row=0, column=2, rowspan=2, sticky="e", padx=(0, 8))
        t.ghost_button(bar, "Import from resume", self.open_import, width=150).grid(
            row=0, column=3, rowspan=2, sticky="e", padx=(0, 8))
        t.primary_button(bar, "Save Profile", self.save).grid(
            row=0, column=4, rowspan=2, sticky="e")

        body = t.scrollable(self)
        body.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 16))
        body.grid_columnconfigure(0, weight=1)
        self.body = body

        # --- contact
        card = t.Card(body)
        card.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        card.grid_columnconfigure((0, 1), weight=1, uniform="h")
        t.Heading(card, "Contact", size=15).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 2))
        self.header_fields = {}
        for i, (key, label) in enumerate([("name", "Name"), ("location", "Location"),
                                          ("email", "Email"), ("phone", "Phone")]):
            f = t.Field(card, label)
            f.grid(row=1 + i // 2, column=i % 2, sticky="ew", padx=16, pady=(10, 0))
            self.header_fields[key] = f
        self.links = t.Field(card, "Links", "github.com/you, linkedin.com/in/you")
        self.links.grid(row=3, column=0, columnspan=2, sticky="ew", padx=16, pady=(10, 0))
        self.field = t.Field(card, "Field / target roles",
                             "Nursing \u00b7 Mechanical Engineering \u00b7 Accounting")
        self.field.grid(row=4, column=0, columnspan=2, sticky="ew", padx=16, pady=(10, 16))

        # --- professional summary
        card = t.Card(body)
        card.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)
        t.Heading(card, "Professional Summary", size=15).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2))
        self.summary = t.NotesBox(
            card, "Summary / mission statement", height=90,
            hint="One to three sentences, printed at the top of the resume. "
                 "Leave empty to print no summary section.")
        self.summary.grid(row=1, column=0, sticky="ew", padx=16, pady=(6, 6))
        self.summary.box.bind("<KeyRelease>", lambda _e: self._mark_dirty())
        self.allow_rewrite = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            card, text="Let the model rewrite this for each job",
            variable=self.allow_rewrite, command=self._mark_dirty,
            font=t.font(12), text_color=t.TEXT, checkbox_width=18, checkbox_height=18,
            corner_radius=5, border_width=2, fg_color=t.ACCENT,
            hover_color=t.ACCENT_HOVER, border_color=t.BORDER).grid(
            row=2, column=0, sticky="w", padx=16, pady=(0, 4))
        t.SubText(card, "Unchecked, it is reproduced word for word. Checked, it gets "
                        "retuned per posting and every claim in it still has to be "
                        "backed by your notes.",
                  size=11, wraplength=680).grid(row=3, column=0, sticky="w",
                                                padx=16, pady=(0, 16))

        # --- eligibility
        card = t.Card(body)
        card.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)
        t.Heading(card, "Citizenship & Clearance", size=15).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2))
        self.eligibility = t.NotesBox(
            card, "Notes", height=70,
            hint="Only used when a posting asks. Never altered by the exaggeration meter.")
        self.eligibility.grid(row=1, column=0, sticky="ew", padx=16, pady=(6, 16))

        # --- skills (its position on the page is set by dragging its section below)
        card = t.Card(body)
        card.grid(row=3, column=0, sticky="ew", pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)
        t.Heading(card, "Skills", size=15).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2))
        self.skills = t.NotesBox(
            card, "Notes", height=110,
            hint="Freeform, in your field's vocabulary. Be honest about depth.")
        self.skills.grid(row=1, column=0, sticky="ew", padx=16, pady=(6, 16))

        t.SubText(body, "SECTION ORDER \u2014 drag by the handle to rearrange the page",
                  size=11).grid(row=4, column=0, sticky="w", pady=(6, 6))
        self.sections_host = ctk.CTkFrame(body, fg_color="transparent")
        self.sections_host.grid(row=5, column=0, sticky="ew")
        self.sections_host.grid_columnconfigure(0, weight=1)

        adder = t.Card(body, fg_color=t.SURFACE_2)
        adder.grid(row=6, column=0, sticky="ew", pady=(10, 24))
        adder.grid_columnconfigure(0, weight=1)
        t.Heading(adder, "Add a section", size=14).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2))
        t.SubText(adder, "For whatever your field expects that isn't above.",
                  size=11).grid(row=1, column=0, sticky="w", padx=16)
        entry_row = ctk.CTkFrame(adder, fg_color="transparent")
        entry_row.grid(row=2, column=0, sticky="ew", padx=16, pady=(10, 6))
        entry_row.grid_columnconfigure(0, weight=1)
        self.new_section = t.Field(entry_row, "Section name", "Certifications & Licenses")
        self.new_section.grid(row=0, column=0, sticky="ew")
        t.primary_button(entry_row, "Add", self._add_custom_from_field, width=90).grid(
            row=0, column=1, sticky="e", padx=(10, 0), pady=(16, 0))
        chips = ctk.CTkFrame(adder, fg_color="transparent")
        chips.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 16))
        for i, name in enumerate(SUGGESTED_SECTIONS):
            t.ghost_button(chips, name, lambda n=name: self._add_custom(n),
                           width=len(name) * 7 + 20).grid(
                row=i // 4, column=i % 4, sticky="w", padx=(0, 6), pady=3)

        self.load()

    # ---- sections

    def _add_section(self, key, title, subtitle, fields, removable=False, entries=None):
        if key == "skills":     # text lives in the Skills card; only order applies
            section = OrderOnlySection(self.sections_host, key, title, subtitle,
                                       lambda: self.sections, self._move_section,
                                       self._mark_dirty)
            self.sections.append(section)
            return section

        section = ListSection(
            self.sections_host, key, title, subtitle, fields, self._mark_dirty,
            self._remove_custom if removable else None,
            siblings=lambda: self.sections, on_move=self._move_section)
        section.load(entries or [])
        self.sections.append(section)
        return section

    def _move_section(self, section, index):
        self.sections.remove(section)
        self.sections.insert(index, section)
        self._relayout_sections()

    def _relayout_sections(self):
        for i, section in enumerate(self.sections):
            section.grid(row=i, column=0, sticky="ew", pady=(0, 12))

    def _add_custom_from_field(self):
        name = self.new_section.get()
        if name:
            self._add_custom(name)
            self.new_section.set("")

    def _add_custom(self, title, entries=None):
        if any(s.title.lower() == title.lower() for s in self.sections):
            self._flash(f"{title} already exists.", t.WARNING)
            return
        self._add_section(None, title,
                          "Custom section. Drag it to move it on the page.",
                          CUSTOM_FIELDS, removable=True, entries=entries)
        self._relayout_sections()
        self._mark_dirty()

    def _remove_custom(self, section):
        if section.cards and not messagebox.askyesno(
                "Remove section", f"Delete '{section.title}' and its "
                                  f"{len(section.cards)} entries?"):
            return
        self.sections.remove(section)
        section.destroy()
        self._relayout_sections()
        self._mark_dirty()

    # ---- state

    def _mark_dirty(self):
        if not self.dirty:
            self.dirty = True
            self.status.configure(text="Unsaved changes", text_color=t.WARNING)

    def _flash(self, text, color):
        self.status.configure(text=text, text_color=color)
        self.after(3000, lambda: self.status.configure(
            text="Unsaved changes" if self.dirty else "",
            text_color=t.WARNING if self.dirty else t.MUTED))

    def open_import(self):
        ImportDialog(self, self.apply_import)

    def apply_import(self, imported, mode):
        """Load an import into the form. Nothing is written until Save Profile."""
        notes = imported.pop("import_notes", [])
        if mode == "replace":
            if any(s.cards for s in self.sections) and not messagebox.askyesno(
                    "Replace profile",
                    "This clears everything currently in the editor and replaces it "
                    "with the imported resume.\n\nYour saved profile on disk is "
                    "untouched until you press Save Profile. Continue?"):
                return
            merged, added = imported, {k: len(v) for k, v in imported.items()
                                       if isinstance(v, list) and v}
        else:
            merged, added = core.merge_profiles(self.collect(), imported)

        self._populate(merged)
        self._mark_dirty()

        if added:
            summary = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in added.items())
            message = f"Imported {summary}. Review it, then Save Profile."
        else:
            message = "Nothing new found; everything in that resume is already here."
        if notes:
            message += "\n\nThe importer flagged:\n" + "\n".join(f"- {n}" for n in notes)
        messagebox.showinfo("Import complete", message)

    def _populate(self, p):
        header = p.get("header", {})
        for key, f in self.header_fields.items():
            f.set(header.get(key, ""))
        self.links.set(", ".join(header.get("links", [])))
        self.field.set(p.get("field", ""))
        self.eligibility.set(p.get("eligibility", {}).get("notes", ""))
        self.skills.set(p.get("skills", {}).get("notes", ""))

        summary = core.profile_summary(p)
        self.summary.set(summary["text"])
        self.allow_rewrite.set(summary["allow_rewrite"])

        for section in self.sections:
            section.destroy()
        self.sections = []
        custom = {s.get("title", ""): s.get("entries", [])
                  for s in p.get("additional_sections") or []}
        for name in core.section_order(p):
            if name in SECTION_SPECS:
                title, subtitle = SECTION_SPECS[name]
                self._add_section(name, title, subtitle, SECTION_FIELDS.get(name),
                                  entries=p.get(name, []))
            elif name in custom:
                self._add_section(None, name,
                                  "Custom section. Drag it to move it on the page.",
                                  CUSTOM_FIELDS, removable=True,
                                  entries=custom[name])
        self._relayout_sections()

    def load(self):
        self._populate(core.load_profile())
        self.dirty = False
        self.status.configure(text="")

    def collect(self):
        header = {k: f.get() for k, f in self.header_fields.items()}
        header["links"] = [s.strip() for s in self.links.get().split(",") if s.strip()]
        profile = {
            "header": header,
            "field": self.field.get(),
            "summary": {"text": self.summary.get(),
                        "allow_rewrite": bool(self.allow_rewrite.get())},
            "eligibility": {"notes": self.eligibility.get()},
            "skills": {"notes": self.skills.get()},
            "section_order": [s.order_name for s in self.sections],
            "additional_sections": [{"title": s.title, "entries": s.collect()}
                                    for s in self.sections if s.custom],
        }
        for section in self.sections:
            if not section.custom and section.key != "skills":
                profile[section.key] = section.collect()
        for key in SECTION_SPECS:      # a section the user deleted still needs a key
            if key != "skills":
                profile.setdefault(key, [])
        return profile

    def save(self):
        core.save_profile(self.collect())
        self.dirty = False
        self.status.configure(text="Saved \u2713", text_color=t.SUCCESS)
        self.after(2500, lambda: self.status.configure(text=""))

    # ---- the everything resume

    def generate_full(self):
        """One resume with every entry, in the order shown here."""
        if not providers.has_key(core.provider()):
            self._flash("No API key set. Open Settings.", t.DANGER)
            self.app.show("settings")
            return
        profile = self.collect()
        core.save_profile(profile)
        self.dirty = False

        self.full_btn.configure(state="disabled", text="Writing...")
        self._flash("Writing a complete resume with everything in your profile. "
                    "It will run past one page, which is expected.", t.ACCENT)
        threading.Thread(target=self._full_work, args=(profile,), daemon=True).start()
        self.after(150, self._poll_full)

    def _full_work(self, profile):
        try:
            resume = core.generate_generic(profile)
            path = core.save_resume(resume)
            report = {}
            core.export_docx(resume, path, report)
            self.queue.put(("ok", (path, report.get("pages"))))
        except core.ResumeError as exc:
            self.queue.put(("err", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("err", f"Unexpected error: {exc}"))

    def _poll_full(self):
        try:
            kind, payload = self.queue.get_nowait()
        except queue.Empty:
            self.after(150, self._poll_full)
            return
        self.full_btn.configure(state="normal", text="Full resume")
        if kind == "err":
            self._flash(payload, t.DANGER)
            return
        path, pages = payload
        page_text = f"{pages} pages" if pages else "saved"
        self._flash(f"Complete resume written ({page_text}).", t.SUCCESS)
        self.app.history.refresh(select=path)
        self.app.show("history")


# -------------------------------------------------------------------------- generate


class ExaggerationMeter(ctk.CTkFrame):
    """Draggable 1-5 meter controlling how far past the profile the model may go."""

    def __init__(self, master, level=core.DEFAULT_LEVEL, on_change=None):
        super().__init__(master, fg_color="transparent")
        self.on_change = on_change
        self.level = level
        self.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew")
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="EXAGGERATION", font=t.font(10, "bold"),
                     text_color=t.MUTED, anchor="w").grid(row=0, column=0, sticky="w")
        self.value_label = ctk.CTkLabel(head, text="", font=t.font(13, "bold"), anchor="e")
        self.value_label.grid(row=0, column=1, sticky="e")

        self.slider = ctk.CTkSlider(
            self, from_=1, to=5, number_of_steps=4, height=18,
            command=self._slide, corner_radius=8, button_corner_radius=8,
            button_length=0, border_width=0,
            fg_color=t.SURFACE_3, progress_color=t.ACCENT,
            button_color=t.TEXT, button_hover_color="#ffffff")
        self.slider.grid(row=1, column=0, sticky="ew", pady=(10, 2))

        ticks = ctk.CTkFrame(self, fg_color="transparent")
        ticks.grid(row=2, column=0, sticky="ew")
        self.ticks = {}
        for i in range(1, 6):
            ticks.grid_columnconfigure(i - 1, weight=1, uniform="tick")
            anchor = "w" if i == 1 else "e" if i == 5 else "center"
            label = ctk.CTkLabel(ticks, text=str(i), font=t.font(11),
                                 text_color=t.MUTED, anchor=anchor)
            label.grid(row=0, column=i - 1, sticky="ew")
            self.ticks[i] = label

        self.description = t.SubText(self, "", size=12, wraplength=268)
        self.description.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.warning = ctk.CTkLabel(self, text="", font=t.font(11, "bold"),
                                    anchor="w", justify="left", wraplength=268)
        self.set(level)

    def _slide(self, value):
        level = int(round(value))
        if level != self.level:
            self.set(level)
            if self.on_change:
                self.on_change(level)

    def set(self, level):
        self.level = level
        self.slider.set(level)
        name, description = core.EXAGGERATION_LEVELS[level]
        color = LEVEL_COLORS[level]
        self.slider.configure(progress_color=color)
        self.value_label.configure(text=f"{level} · {name}", text_color=color)
        self.description.configure(text=description)
        for i, label in self.ticks.items():
            label.configure(text_color=color if i == level else t.MUTED,
                            font=t.font(11, "bold" if i == level else "normal"))
        warning = LEVEL_WARNING.get(level)
        if warning:
            self.warning.configure(text=warning, text_color=color)
            self.warning.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        else:
            self.warning.grid_forget()

    def get(self):
        return self.level


class GenerateView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.queue = queue.Queue()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=26, pady=(22, 14))
        bar.grid_columnconfigure(0, weight=1)
        t.Heading(bar, "Generate", size=22).grid(row=0, column=0, sticky="w")
        t.SubText(bar, "Paste the posting, set how far to push it, and run.").grid(
            row=1, column=0, sticky="w", pady=(2, 0))

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=26, pady=(0, 22))
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)

        posting = t.Card(body)
        posting.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        posting.grid_columnconfigure(0, weight=1)
        posting.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(posting, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 0))
        head.grid_columnconfigure(0, weight=1)
        t.Heading(head, "Job posting", size=15).grid(row=0, column=0, sticky="w")
        self.counter = t.SubText(head, "empty", size=11)
        self.counter.grid(row=0, column=1, sticky="e", padx=(0, 8))
        t.ghost_button(head, "Paste", self.paste, width=64).grid(row=0, column=2, padx=(0, 6))
        t.ghost_button(head, "Clear", self.clear, width=64).grid(row=0, column=3, sticky="e")
        t.SubText(posting, "Requirements, responsibilities, qualifications - paste all of "
                           "it. The more the posting says, the better the match.",
                  size=11).grid(row=1, column=0, sticky="ew", padx=18, pady=(2, 10))

        self.jd = ctk.CTkTextbox(
            posting, font=t.font(13), wrap="word", fg_color=t.SURFACE_2,
            border_color=t.BORDER, border_width=1, text_color=t.TEXT, corner_radius=8,
            scrollbar_button_color=t.SURFACE_3, scrollbar_button_hover_color=t.BORDER)
        self.jd.grid(row=2, column=0, sticky="nsew", padx=18, pady=(0, 18))
        self.jd.bind("<KeyRelease>", lambda _e: self._update_counter())

        side = ctk.CTkFrame(body, fg_color="transparent", width=300)
        side.grid(row=0, column=1, sticky="ns")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)

        meter_card = t.Card(side)
        meter_card.grid(row=0, column=0, sticky="ew")
        meter_card.grid_columnconfigure(0, weight=1)
        self.meter = ExaggerationMeter(
            meter_card, level=core.load_settings().get("level", core.DEFAULT_LEVEL),
            on_change=lambda lvl: core.save_setting("level", lvl))
        self.meter.grid(row=0, column=0, sticky="ew", padx=18, pady=18)

        protected = t.Card(side, fg_color=t.SURFACE_2)
        protected.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        protected.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(protected, text="NEVER CHANGED", font=t.font(10, "bold"),
                     text_color=t.MUTED, anchor="w").grid(
            row=0, column=0, sticky="ew", padx=16, pady=(14, 4))
        t.SubText(protected, "Degree, GPA, employers, job titles, dates, certifications, "
                             "and clearance stay literally true at every level.",
                  size=11, wraplength=250).grid(row=1, column=0, sticky="ew",
                                                padx=16, pady=(0, 14))

        letter_card = t.Card(side, fg_color=t.SURFACE_2)
        letter_card.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        letter_card.grid_columnconfigure(0, weight=1)
        self.want_letter = ctk.BooleanVar(
            value=bool(core.load_settings().get("cover_letter", False)))
        ctk.CTkCheckBox(
            letter_card, text="Also write a cover letter", variable=self.want_letter,
            command=lambda: core.save_setting("cover_letter", self.want_letter.get()),
            font=t.font(12, "bold"), text_color=t.TEXT, checkbox_width=18,
            checkbox_height=18, corner_radius=5, border_width=2,
            fg_color=t.ACCENT, hover_color=t.ACCENT_HOVER,
            border_color=t.BORDER).grid(row=0, column=0, sticky="w",
                                        padx=16, pady=(14, 4))
        t.SubText(letter_card, "Written after the resume and given it, so the two "
                               "agree. Adds about a minute.",
                  size=11, wraplength=250).grid(row=1, column=0, sticky="ew",
                                                padx=16, pady=(0, 14))

        self.run_btn = t.primary_button(side, "Generate Resume", self.run)
        self.run_btn.configure(height=42)
        self.run_btn.grid(row=3, column=0, sticky="ew", pady=(16, 0))
        self.status = t.SubText(side, "", size=11, wraplength=280)
        self.status.grid(row=4, column=0, sticky="ew", pady=(10, 0))

        side.grid_rowconfigure(5, weight=1)
        self.model_note = t.SubText(side, "", size=10, wraplength=280)
        self.model_note.grid(row=6, column=0, sticky="ew")

        self._update_counter()

    def refresh_model_note(self):
        ready = providers.has_key(core.provider())
        self.model_note.configure(
            text=core.model_label() if ready else "No API key set - open Settings",
            text_color=t.MUTED if ready else t.WARNING)

    def paste(self):
        try:
            self.jd.insert("insert", self.clipboard_get())
        except Exception:  # noqa: BLE001 - empty or non-text clipboard
            self._status("Clipboard is empty or not text.", t.WARNING)
        self._update_counter()

    def _update_counter(self):
        words = len(self.jd.get("1.0", "end").split())
        self.counter.configure(text="empty" if not words else f"{words} words")

    def clear(self):
        self.jd.delete("1.0", "end")
        self._update_counter()
        self._status("")

    def _status(self, text, color=t.MUTED):
        self.status.configure(text=text, text_color=color)

    def run(self):
        jd = self.jd.get("1.0", "end").strip()
        if not jd:
            self._status("Paste a job description first.", t.WARNING)
            return
        if not providers.has_key(core.provider()):
            self._status("No API key for the selected provider. Open Settings.", t.DANGER)
            self.app.show("settings")
            return

        profile = self.app.profile.collect()
        core.save_profile(profile)  # generate against exactly what's on screen
        self.app.profile.dirty = False
        level = self.meter.get()

        want_letter = self.want_letter.get()
        self.run_btn.configure(state="disabled", text="Generating...")
        self._status(f"Tailoring at level {level} ({core.EXAGGERATION_LEVELS[level][0]}), "
                     "then fitting to one page."
                     + (" Cover letter after that." if want_letter else ""), t.ACCENT)
        threading.Thread(target=self._work, args=(profile, jd, level, want_letter),
                         daemon=True).start()
        self.after(120, self._poll)

    def _work(self, profile, jd, level, want_letter=False):
        try:
            tailored = core.generate(profile, jd, level)
            tailored["exaggeration_level"] = level
            path = core.save_resume(tailored)
            report = {}
            try:
                core.export_docx(tailored, path, report)
            except Exception as exc:  # noqa: BLE001 - JSON is saved; don't lose it
                self.queue.put(("warn", (path, f"Saved {path.name}, but .docx export "
                                               f"failed: {exc}")))
                return
            warning = core.fit_warning(report)

            if want_letter:
                try:
                    letter = core.generate_cover_letter(profile, jd, tailored, level)
                    core.save_cover_letter(letter, path)
                    core.export_cover_docx(letter, tailored, path)
                except Exception as exc:  # noqa: BLE001 - the resume still stands
                    self.queue.put(("warn", (path, f"Resume saved. Cover letter "
                                                   f"failed: {exc}")))
                    return

            if warning:
                self.queue.put(("warn", (path, f"Saved {path.stem}. {warning}")))
            else:
                self.queue.put(("ok", path))
        except core.ResumeError as exc:
            self.queue.put(("err", str(exc)))
        except Exception as exc:  # noqa: BLE001 - surface anything unexpected
            self.queue.put(("err", f"Unexpected error: {exc}"))

    def _poll(self):
        try:
            kind, payload = self.queue.get_nowait()
        except queue.Empty:
            self.after(120, self._poll)
            return

        self.run_btn.configure(state="normal", text="Generate Resume")
        if kind == "err":
            self._status(payload, t.DANGER)
            return
        if kind == "warn":
            payload, message = payload
            self._status(message, t.WARNING)
        else:
            self._status(f"Saved {payload.stem}", t.SUCCESS)
        self.app.history.refresh(select=payload)
        self.app.show("history")


# --------------------------------------------------------------------------- history


class HistoryView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.selected = None
        self.data = None
        self.showing = "resume"
        self.has_letter = False
        self.preview_queue = queue.Queue()
        self._render_token = 0
        self._page_image = None
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=26, pady=(22, 12))
        bar.grid_columnconfigure(0, weight=1)
        t.Heading(bar, "Resumes", size=22).grid(row=0, column=0, sticky="w")
        t.SubText(bar, f"Saved in {core.OUTPUT_DIR}").grid(
            row=1, column=0, sticky="w", pady=(2, 0))
        t.ghost_button(bar, "Open folder", self.open_folder, width=110).grid(
            row=0, column=1, rowspan=2, padx=6)
        t.ghost_button(bar, "Refresh", self.refresh, width=90).grid(
            row=0, column=2, rowspan=2)

        self.list_frame = t.scrollable(self)
        self.list_frame.configure(width=236)
        self.list_frame.grid(row=1, column=0, sticky="nsw", padx=(20, 8), pady=(0, 20))
        self.list_frame.grid_columnconfigure(0, weight=1)

        self.detail = t.scrollable(self)
        self.detail.grid(row=1, column=1, sticky="nsew", padx=(8, 20), pady=(0, 20))
        self.detail.grid_columnconfigure(0, weight=1)
        self.refresh()

    def open_folder(self):
        core.OUTPUT_DIR.mkdir(exist_ok=True)
        subprocess.Popen(["explorer", str(core.OUTPUT_DIR)])

    def refresh(self, select=None):
        for w in self.list_frame.winfo_children():
            w.destroy()
        paths = core.list_resumes()
        if not paths:
            t.SubText(self.list_frame, "No resumes yet.").grid(
                row=0, column=0, sticky="w", pady=6)
            self._clear_detail("Generate one and it'll show up here.")
            return
        for i, path in enumerate(paths):
            ctk.CTkButton(
                self.list_frame, text=self._label(path), anchor="w", font=t.font(12),
                height=46, corner_radius=8, fg_color=t.SURFACE,
                hover_color=t.SURFACE_3, text_color=t.TEXT,
                command=lambda p=path: self.select(p)).grid(
                row=i, column=0, sticky="ew", pady=(0, 6))
        self.select(select if select and select.exists() else paths[0])

    @staticmethod
    def _label(path):
        parts = path.stem.split("_")
        if len(parts) >= 3:
            return f"{parts[0].replace('-', ' ')}\n{parts[1].replace('-', ' ')} · {parts[2]}"
        return path.stem

    def _clear_detail(self, message):
        for w in self.detail.winfo_children():
            w.destroy()
        t.SubText(self.detail, message).grid(row=0, column=0, sticky="w", pady=10)

    def select(self, path):
        if path != self.selected:
            self.showing = "resume"
        self.selected = path
        self._render_token += 1
        self._page_image = None
        for w in self.detail.winfo_children():
            w.destroy()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self.data = None
            self._clear_detail(f"Could not read {path.name}: {exc}")
            return
        self._render(self.data, path)

    def _render(self, data, path):
        d = self.detail
        row = 0

        def add(widget, pady=(0, 4)):
            nonlocal row
            widget.grid(row=row, column=0, sticky="ew", pady=pady)
            row += 1

        target = data.get("target", {})
        head = ctk.CTkFrame(d, fg_color="transparent")
        head.grid_columnconfigure(0, weight=1)
        t.Heading(head, target.get("role") or path.stem, size=19).grid(
            row=0, column=0, sticky="w")
        level = data.get("exaggeration_level")
        subtitle = target.get("company", "")
        if level:
            subtitle = f"{subtitle}   ·   level {level} ({core.EXAGGERATION_LEVELS[level][0]})"
        badge = t.SubText(head, subtitle)
        if level and level >= 4:
            badge.configure(text_color=LEVEL_COLORS[level])
        badge.grid(row=1, column=0, sticky="w")

        t.ghost_button(head, "Open", self.open_document, width=64).grid(
            row=0, column=1, sticky="e", padx=(6, 0))
        t.ghost_button(head, "Export .docx", lambda: self.export("docx"),
                       width=104).grid(row=0, column=2, sticky="e", padx=6)
        t.ghost_button(head, "Export PDF", lambda: self.export("pdf"),
                       width=96).grid(row=0, column=3, sticky="e", padx=(0, 6))
        t.ghost_button(head, "Delete", self.delete, width=72,
                       color=t.DANGER).grid(row=0, column=4, sticky="e")
        self.export_status = t.SubText(head, "", size=11)
        self.export_status.grid(row=1, column=1, columnspan=4, sticky="e")
        add(head, pady=(0, 14))

        self.has_letter = core.cover_letter_path(path).exists()
        if self.has_letter:
            switch = ctk.CTkSegmentedButton(
                d, values=["Resume", "Cover letter"], command=self._switch_document,
                font=t.font(12), height=30, fg_color=t.SURFACE,
                selected_color=t.ACCENT, selected_hover_color=t.ACCENT_HOVER,
                unselected_color=t.SURFACE, unselected_hover_color=t.SURFACE_3,
                text_color=t.TEXT)
            switch.set("Cover letter" if self.showing == "letter" else "Resume")
            add(switch, pady=(0, 12))
        else:
            self.showing = "resume"

        self.page_holder = t.Card(d, fg_color=t.SURFACE)
        self.page_holder.grid_columnconfigure(0, weight=1)
        self.page_label = t.SubText(self.page_holder, "Rendering document preview...")
        self.page_label.grid(row=0, column=0, padx=18, pady=18)
        add(self.page_holder, pady=(0, 16))
        self._start_preview(path)

        if self.showing == "letter":
            letter = self._load_letter(path)
            if letter and letter.get("notes"):
                add(self._letter_notes_card(d, letter["notes"]), pady=(4, 20))
            return

        if data.get("notes"):
            add(self._notes_card(d, data["notes"]), pady=(4, 20))

    # ---- preview

    def _start_preview(self, path):
        token = self._render_token
        self.update_idletasks()
        width = max(520, self.detail.winfo_width() - 60)
        threading.Thread(target=self._preview_work, args=(path, width, token),
                         daemon=True).start()
        self.after(150, lambda: self._poll_preview(token))

    def _preview_work(self, json_path, width, token):
        try:
            if self.showing == "letter":
                docx_path = core.cover_letter_path(json_path).with_suffix(".docx")
                if not docx_path.exists():
                    core.export_cover_docx(self._load_letter(json_path),
                                           self.data, json_path)
            else:
                docx_path = json_path.with_suffix(".docx")
                if not docx_path.exists():
                    core.export_docx(json.loads(json_path.read_text(encoding="utf-8")),
                                     json_path)
            self.preview_queue.put((token, preview.page_image(docx_path, width), None))
        except Exception as exc:  # noqa: BLE001 - preview is optional, never fatal
            self.preview_queue.put((token, None, str(exc)))

    def _poll_preview(self, token):
        try:
            got_token, image, error = self.preview_queue.get_nowait()
        except queue.Empty:
            self.after(150, lambda: self._poll_preview(token))
            return
        if got_token != self._render_token:  # user moved on to another resume
            return
        if image is None:
            self.page_label.configure(
                text=error or "Couldn't render a preview - export the .docx to view it.")
            self._render_fallback()
            return
        self._page_image = ctk.CTkImage(light_image=image, dark_image=image,
                                        size=image.size)
        self.page_label.configure(text="", image=self._page_image)
        self.page_label.grid_configure(padx=10, pady=10)

    def _render_fallback(self):
        """No rasterizer available - show the structured view instead of nothing."""
        data, d = self.data, self.detail
        if not data:
            return
        row = self.page_holder.grid_info()["row"] + 1
        sections = [("experience", "Experience"), ("projects", "Projects"),
                    ("education", "Education"), ("leadership", "Leadership")]
        for section, title in sections:
            entries = data.get(section) or []
            if not entries:
                continue
            t.Heading(d, title, size=15).grid(row=row, column=0, sticky="ew", pady=(6, 8))
            row += 1
            for entry in entries:
                self._entry_card(d, section, entry).grid(
                    row=row, column=0, sticky="ew", pady=(0, 8))
                row += 1
        for custom in data.get("additional_sections") or []:
            t.Heading(d, custom.get("title", ""), size=15).grid(
                row=row, column=0, sticky="ew", pady=(6, 8))
            row += 1
            for entry in custom.get("entries", []):
                self._entry_card(d, "custom", entry).grid(
                    row=row, column=0, sticky="ew", pady=(0, 8))
                row += 1

    def _entry_card(self, parent, section, entry):
        card = t.Card(parent, fg_color=t.SURFACE_2)
        card.grid_columnconfigure(0, weight=1)

        if section == "projects":
            title, right = entry.get("name", ""), entry.get("subtitle", "")
        elif section == "education":
            title = entry.get("school", "")
            right = f"GPA {entry['gpa']}" if entry.get("gpa") else ""
        elif section == "leadership":
            title = f"{entry.get('title', '')} · {entry.get('organization', '')}"
            right = entry.get("dates", "")
        elif section == "custom":
            title, right = entry.get("title", ""), entry.get("right_text", "")
        else:
            title = f"{entry.get('title', '')} · {entry.get('organization', '')}"
            right = f"{entry.get('start_date', '')} - {entry.get('end_date', '')}"

        ctk.CTkLabel(card, text=title, font=t.font(13, "bold"), text_color=t.TEXT,
                     anchor="w", justify="left", wraplength=520).grid(
            row=0, column=0, sticky="w", padx=16, pady=(12, 0))
        if right:
            ctk.CTkLabel(card, text=right, font=t.font(11), text_color=t.MUTED,
                         anchor="e").grid(row=0, column=1, sticky="e", padx=16, pady=(12, 0))
        second = entry.get("degree") or entry.get("subtitle")
        if second and section in ("education", "custom"):
            t.SubText(card, second).grid(row=1, column=0, sticky="w", padx=16)

        bullets = entry.get("bullets", [])
        for i, bullet in enumerate(bullets):
            ctk.CTkLabel(card, text=f"•  {bullet}", font=t.font(12), text_color=t.TEXT,
                         anchor="w", justify="left", wraplength=620).grid(
                row=2 + i, column=0, columnspan=2, sticky="ew", padx=16, pady=(6, 0))
        ctk.CTkFrame(card, height=1, fg_color="transparent").grid(
            row=2 + len(bullets), column=0, pady=(0, 12))
        return card

    def _notes_card(self, parent, notes):
        card = t.Card(parent, fg_color=t.SURFACE)
        card.grid_columnconfigure(0, weight=1)
        row = 0

        def add(widget, pady=(0, 2)):
            nonlocal row
            widget.grid(row=row, column=0, sticky="ew", padx=18, pady=pady)
            row += 1

        add(t.Heading(card, "Why this resume", size=15), pady=(16, 2))
        add(t.SubText(card, "The model's reasoning - not part of the printed resume.",
                      size=11), pady=(0, 10))

        if notes.get("summary"):
            add(ctk.CTkLabel(card, text=notes["summary"], font=t.font(12),
                             text_color=t.TEXT, anchor="w", justify="left",
                             wraplength=640), pady=(0, 12))

        invented = notes.get("invented")
        if invented:
            add(ctk.CTkLabel(card, text=f"Stretched or invented ({len(invented)}) - "
                                        "be ready to defend these",
                             font=t.font(12, "bold"), text_color=t.DANGER, anchor="w"),
                pady=(10, 4))
            for item in invented:
                add(ctk.CTkLabel(card, text=item.get("claim", ""), font=t.font(12, "bold"),
                                 text_color=t.TEXT, anchor="w", justify="left",
                                 wraplength=620), pady=(6, 0))
                detail = f"in {item.get('where', '?')}  ·  from: {item.get('real_basis', '?')}"
                add(ctk.CTkLabel(card, text=detail, font=t.font(11), text_color=t.MUTED,
                                 anchor="w", justify="left", wraplength=620))
                if item.get("risk"):
                    add(ctk.CTkLabel(card, text=item["risk"], font=t.font(12),
                                     text_color=t.WARNING, anchor="w", justify="left",
                                     wraplength=620), pady=(0, 2))

        def choice_block(title, items, color):
            if not items:
                return
            add(ctk.CTkLabel(card, text=title, font=t.font(12, "bold"), text_color=color,
                             anchor="w"), pady=(12, 4))
            for item in items:
                add(ctk.CTkLabel(card, text=f"{item.get('item', '')}  "
                                            f"({item.get('section', '')})",
                                 font=t.font(12, "bold"), text_color=t.TEXT, anchor="w",
                                 justify="left", wraplength=620), pady=(4, 0))
                add(ctk.CTkLabel(card, text=item.get("reason", ""), font=t.font(12),
                                 text_color=t.MUTED, anchor="w", justify="left",
                                 wraplength=620), pady=(0, 2))

        choice_block("Included", notes.get("included"), t.SUCCESS)
        choice_block("Left out", notes.get("excluded"), t.WARNING)

        if notes.get("keyword_alignment"):
            add(ctk.CTkLabel(card, text="Posting language used", font=t.font(12, "bold"),
                             text_color=t.ACCENT, anchor="w"), pady=(12, 4))
            for k in notes["keyword_alignment"]:
                text = (f"\"{k.get('posting_term', '')}\" -> {k.get('used_in', '')}\n"
                        f"supported by: {k.get('supported_by', '')}")
                add(ctk.CTkLabel(card, text=text, font=t.font(12), text_color=t.MUTED,
                                 anchor="w", justify="left", wraplength=620), pady=(0, 6))

        if notes.get("gaps"):
            add(ctk.CTkLabel(card, text="Gaps - nothing was invented to cover these",
                             font=t.font(12, "bold"), text_color=t.DANGER, anchor="w"),
                pady=(12, 4))
            for g in notes["gaps"]:
                add(ctk.CTkLabel(card, text=g.get("requirement", ""),
                                 font=t.font(12, "bold"), text_color=t.TEXT, anchor="w",
                                 justify="left", wraplength=620), pady=(4, 0))
                add(ctk.CTkLabel(card, text=g.get("status", ""), font=t.font(12),
                                 text_color=t.MUTED, anchor="w", justify="left",
                                 wraplength=620), pady=(0, 2))

        add(ctk.CTkFrame(card, height=1, fg_color="transparent"), pady=(0, 14))
        return card

    # ---- actions

    def _switch_document(self, value):
        self.showing = "letter" if value == "Cover letter" else "resume"
        if self.selected:
            self.select(self.selected)

    @staticmethod
    def _load_letter(json_path):
        path = core.cover_letter_path(json_path)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _letter_notes_card(self, parent, notes):
        card = t.Card(parent, fg_color=t.SURFACE)
        card.grid_columnconfigure(0, weight=1)
        row = 0

        def add(widget, pady=(0, 2)):
            nonlocal row
            widget.grid(row=row, column=0, sticky="ew", padx=18, pady=pady)
            row += 1

        add(t.Heading(card, "How this letter was written", size=15), pady=(16, 2))
        if notes.get("resume_alignment"):
            add(ctk.CTkLabel(card, text=notes["resume_alignment"], font=t.font(12),
                             text_color=t.TEXT, anchor="w", justify="left",
                             wraplength=640), pady=(6, 10))

        def block(title, items, color):
            if not items:
                return
            add(ctk.CTkLabel(card, text=title, font=t.font(12, "bold"),
                             text_color=color, anchor="w"), pady=(10, 4))
            for item in items:
                add(ctk.CTkLabel(card, text=f"\u2022  {item}", font=t.font(12),
                                 text_color=t.MUTED, anchor="w", justify="left",
                                 wraplength=620), pady=(0, 2))

        remaining = notes.get("tells_remaining")
        if remaining:
            add(ctk.CTkLabel(card, text="Machine-writing tells that survived the "
                                        "rewrite pass - worth editing by hand",
                             font=t.font(12, "bold"), text_color=t.WARNING,
                             anchor="w"), pady=(10, 4))
            for item in remaining:
                add(ctk.CTkLabel(card, text=f"•  {item}", font=t.font(12),
                                 text_color=t.WARNING, anchor="w", justify="left",
                                 wraplength=620), pady=(0, 2))

        block("Built from", notes.get("drew_on"), t.SUCCESS)
        block("Deliberately not claimed", notes.get("avoided"), t.ACCENT)
        invented = notes.get("invented")
        if invented:
            add(ctk.CTkLabel(card, text="Stretched in the letter",
                             font=t.font(12, "bold"), text_color=t.DANGER, anchor="w"),
                pady=(10, 4))
            for item in invented:
                add(ctk.CTkLabel(card, text=item.get("claim", ""),
                                 font=t.font(12, "bold"), text_color=t.TEXT, anchor="w",
                                 justify="left", wraplength=620), pady=(4, 0))
                add(ctk.CTkLabel(card, text=f"from: {item.get('real_basis', '?')}",
                                 font=t.font(11), text_color=t.MUTED, anchor="w",
                                 justify="left", wraplength=620))
        add(ctk.CTkFrame(card, height=1, fg_color="transparent"), pady=(0, 14))
        return card

    def open_document(self):
        """Open the .docx at full size; the preview is only fit-to-width."""
        if not self.selected:
            return
        docx_path = (core.cover_letter_path(self.selected).with_suffix(".docx")
                     if self.showing == "letter" else self.selected.with_suffix(".docx"))
        try:
            if not docx_path.exists():
                if self.showing == "letter":
                    core.export_cover_docx(self._load_letter(self.selected),
                                           self.data, self.selected)
                else:
                    core.export_docx(json.loads(self.selected.read_text(encoding="utf-8")),
                                     self.selected)
            os.startfile(docx_path)  # noqa: S606 - the user's own document
        except Exception as exc:  # noqa: BLE001
            self.export_status.configure(text=str(exc), text_color=t.DANGER)

    def export(self, kind):
        if not self.selected:
            return
        chosen = filedialog.asksaveasfilename(
            parent=self, title=f"Export {kind.upper()}",
            initialdir=core.last_export_dir(),
            initialfile=f"{self.selected.stem}"
                        f"{'_cover' if self.showing == 'letter' else ''}.{kind}",
            defaultextension=f".{kind}",
            filetypes=[("Word document", "*.docx")] if kind == "docx"
            else [("PDF document", "*.pdf")])
        if not chosen:
            return

        destination = Path(chosen)
        core.save_setting("export_dir", str(destination.parent))
        self.export_status.configure(text=f"Exporting {kind}...", text_color=t.ACCENT)
        self.update_idletasks()
        try:
            data = json.loads(self.selected.read_text(encoding="utf-8"))
            report = {}
            if self.showing == "letter":
                letter = self._load_letter(self.selected)
                out = (docx_export.write_cover_letter_pdf(letter, data, destination)
                       if kind == "pdf"
                       else docx_export.write_cover_letter(letter, data, destination,
                                                           report))
            else:
                out = (docx_export.write_pdf(data, destination) if kind == "pdf"
                       else docx_export.write_docx(data, destination, report))
        except Exception as exc:  # noqa: BLE001 - Word/LibreOffice failures
            self.export_status.configure(text=str(exc), text_color=t.DANGER)
            return

        warning = core.fit_warning(report)
        if warning:
            self.export_status.configure(text=warning, text_color=t.WARNING)
            return
        self.export_status.configure(text=f"Saved to {out.parent}", text_color=t.SUCCESS)
        self.after(6000, lambda: self.export_status.configure(text=""))

    def delete(self):
        if not self.selected:
            return
        cover = core.cover_letter_path(self.selected)
        companions = [self.selected.with_suffix(s) for s in (".docx", ".pdf")]
        companions += [cover, cover.with_suffix(".docx"), cover.with_suffix(".pdf")]
        also = [c.name for c in companions if c.exists()]
        prompt = f"Permanently delete {self.selected.name}?"
        if also:
            prompt += "\n\nThis also deletes: " + ", ".join(also)
        if not messagebox.askyesno("Delete resume", prompt):
            return
        preview.clear(self.selected)
        preview.clear(core.cover_letter_path(self.selected))
        for c in companions:
            c.unlink(missing_ok=True)
        self.selected.unlink(missing_ok=True)
        self.selected = None
        self.refresh()


# -------------------------------------------------------------------------- settings


class SettingsView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.queue = queue.Queue()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=26, pady=(22, 12))
        bar.grid_columnconfigure(0, weight=1)
        t.Heading(bar, "Settings", size=22).grid(row=0, column=0, sticky="w")
        t.SubText(bar, "Which model writes your resumes, and the key it uses.").grid(
            row=1, column=0, sticky="w", pady=(2, 0))

        body = t.scrollable(self)
        body.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 16))
        body.grid_columnconfigure(0, weight=1)

        card = t.Card(body)
        card.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)
        t.Heading(card, "Provider", size=15).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2))
        t.SubText(card, "Gemini's flash models have a generous free tier and are what "
                        "this app defaults to. Pro and specialty models have much "
                        "smaller free limits, and bill at paid rates if billing is "
                        "enabled on your Google account. Claude is paid.",
                  size=11, wraplength=680).grid(row=1, column=0, sticky="w", padx=16)

        self.provider_var = ctk.StringVar(value=core.provider())
        choices = ctk.CTkSegmentedButton(
            card, values=[providers.PROVIDERS[p]["label"] for p in providers.PROVIDERS],
            command=self._pick_provider, font=t.font(12), height=34,
            fg_color=t.SURFACE_2, selected_color=t.ACCENT,
            selected_hover_color=t.ACCENT_HOVER, unselected_color=t.SURFACE_2,
            unselected_hover_color=t.SURFACE_3, text_color=t.TEXT)
        choices.grid(row=2, column=0, sticky="ew", padx=16, pady=(12, 0))
        choices.set(providers.PROVIDERS[core.provider()]["label"])
        self.choices = choices

        model_row = ctk.CTkFrame(card, fg_color="transparent")
        model_row.grid(row=3, column=0, sticky="ew", padx=16, pady=(10, 4))
        model_row.grid_columnconfigure(0, weight=1)
        self.model_menu = ctk.CTkOptionMenu(
            model_row, values=core.model_choices(), command=self._pick_model,
            font=t.font(12), height=34,
            fg_color=t.SURFACE_2, button_color=t.SURFACE_3,
            button_hover_color=t.BORDER, text_color=t.TEXT,
            dropdown_fg_color=t.SURFACE_2, dropdown_hover_color=t.SURFACE_3,
            dropdown_text_color=t.TEXT)
        self.model_menu.grid(row=0, column=0, sticky="ew")
        self.refresh_btn = t.ghost_button(model_row, "Refresh list",
                                          self.refresh_models, width=110)
        self.refresh_btn.grid(row=0, column=1, sticky="e", padx=(10, 0))
        self.model_status = t.SubText(card, "", size=11, wraplength=680)
        self.model_status.grid(row=4, column=0, sticky="w", padx=16, pady=(0, 16))

        keycard = t.Card(body)
        keycard.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        keycard.grid_columnconfigure(0, weight=1)
        t.Heading(keycard, "API key", size=15).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 2))
        self.key_hint = t.SubText(keycard, "", size=11, wraplength=680)
        self.key_hint.grid(row=1, column=0, sticky="w", padx=16)

        self.key_entry = ctk.CTkEntry(
            keycard, font=t.mono(12), show="•", height=34, corner_radius=7,
            fg_color=t.SURFACE_2, border_color=t.BORDER, border_width=1,
            text_color=t.TEXT, placeholder_text_color=t.MUTED)
        self.key_entry.grid(row=2, column=0, sticky="ew", padx=16, pady=(12, 0))

        row = ctk.CTkFrame(keycard, fg_color="transparent")
        row.grid(row=3, column=0, sticky="ew", padx=16, pady=(10, 16))
        row.grid_columnconfigure(2, weight=1)
        t.primary_button(row, "Save key", self.save_key, width=110).grid(row=0, column=0)
        t.ghost_button(row, "Show", self.toggle_show, width=70).grid(
            row=0, column=1, padx=8)
        self.test_btn = t.ghost_button(row, "Test connection", self.test, width=130)
        self.test_btn.grid(row=0, column=3, sticky="e")
        self.key_status = t.SubText(keycard, "", size=11, wraplength=680)
        self.key_status.grid(row=4, column=0, sticky="w", padx=16, pady=(0, 16))

        files = t.Card(body, fg_color=t.SURFACE_2)
        files.grid(row=2, column=0, sticky="ew", pady=(0, 20))
        files.grid_columnconfigure(0, weight=1)
        t.Heading(files, "Where things live", size=14).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 6))
        listing = "\n".join([
            f"Profile      {core.PROFILE_PATH.name}",
            f"Resumes      {core.OUTPUT_DIR.name}\\",
            f"Preferences  {core.SETTINGS_PATH.name}",
            "Keys         google_key.pem, key.pem  (plain text - don't commit them)",
        ])
        ctk.CTkLabel(files, text=listing, font=t.mono(11), text_color=t.MUTED,
                     anchor="w", justify="left").grid(
            row=1, column=0, sticky="w", padx=16, pady=(0, 16))

        self.refresh()

    @staticmethod
    def _cost_note(provider_name, model_name):
        """Flag models that aren't covered by the generous free tier."""
        if provider_name != "google":
            return "Billed per token."
        lowered = model_name.lower()
        if "flash" in lowered or "lite" in lowered:
            return "Free tier covers this model."
        return ("Limited free quota on this model. It bills if you've enabled "
                "billing on your Google account.")

    def _pick_provider(self, label):
        for name, spec in providers.PROVIDERS.items():
            if spec["label"] == label:
                core.save_setting("provider", name)
                break
        self.refresh()
        self.app.refresh_model_labels()

    def _pick_model(self, model_name):
        models = core.load_settings().get("models", {})
        models[core.provider()] = model_name
        core.save_setting("models", models)
        self.model_menu.set(model_name)  # keep the label right if called in code
        note = self._cost_note(core.provider(), model_name)
        self.model_status.configure(
            text=note,
            text_color=t.SUCCESS if note.startswith("Free") else t.WARNING)
        self.app.refresh_model_labels()

    def toggle_show(self):
        self.key_entry.configure(show="" if self.key_entry.cget("show") else "•")

    def refresh_models(self):
        """Model availability differs per key and changes over time, so ask."""
        if not providers.has_key(core.provider()):
            self.model_status.configure(text="Save a key first, then refresh.",
                                        text_color=t.WARNING)
            return
        self.refresh_btn.configure(state="disabled", text="Loading...")
        self.model_status.configure(text="Asking the API which models your key "
                                         "can use...", text_color=t.ACCENT)
        threading.Thread(target=self._models_work, args=(core.provider(),),
                         daemon=True).start()
        self.after(150, self._poll_models)

    def _models_work(self, provider_name):
        try:
            self.queue.put(("models", provider_name, providers.list_models(provider_name)))
        except Exception as exc:  # noqa: BLE001 - network/auth errors
            self.queue.put(("models_err", provider_name, str(exc)))

    def _apply_models(self, provider_name, names):
        lists = core.load_settings().get("model_lists", {})
        lists[provider_name] = names
        core.save_setting("model_lists", lists)
        if provider_name == core.provider():
            self.model_menu.configure(values=names)
            self.model_menu.set(core.model(provider_name))
        self.app.refresh_model_labels()

    def refresh(self):
        name = core.provider()
        spec = providers.PROVIDERS[name]
        self.choices.set(spec["label"])
        choices = core.model_choices(name)
        self.model_menu.configure(values=choices)
        self.model_menu.set(core.model(name))
        self.key_hint.configure(text=spec["key_hint"])
        cached = core.load_settings().get("model_lists", {}).get(name)
        note = self._cost_note(name, core.model(name))
        if cached:
            self.model_status.configure(
                text=f"{len(choices)} models available to your key. {note}",
                text_color=t.MUTED if note.startswith("Free") else t.WARNING)
        else:
            self.model_status.configure(
                text="Showing built-in defaults. Hit Refresh list to see what your "
                     "key can actually use.", text_color=t.WARNING)

        self.key_entry.delete(0, "end")
        if providers.has_key(name):
            saved = providers.load_key(name)
            self.key_entry.insert(0, saved)
            warning = providers.key_warning(name, saved)
            self.key_status.configure(
                text=warning or f"Key loaded from {spec['key_file']}.",
                text_color=t.WARNING if warning else t.SUCCESS)
        else:
            self.key_status.configure(text="No key saved yet.", text_color=t.WARNING)

    def save_key(self):
        key = self.key_entry.get().strip()
        if not key:
            self.key_status.configure(text="Paste a key first.", text_color=t.WARNING)
            return
        providers.save_key(core.provider(), key)
        warning = providers.key_warning(core.provider(), key)
        if warning:
            self.key_status.configure(text=f"Saved, but: {warning}",
                                      text_color=t.WARNING)
        else:
            self.key_status.configure(
                text=f"Saved to {providers.PROVIDERS[core.provider()]['key_file']}.",
                text_color=t.SUCCESS)
        self.app.refresh_model_labels()

    def test(self):
        key = self.key_entry.get().strip()
        if not key:
            self.key_status.configure(text="Paste a key first.", text_color=t.WARNING)
            return
        providers.save_key(core.provider(), key)
        self.test_btn.configure(state="disabled", text="Testing...")
        self.key_status.configure(text="Calling the API...", text_color=t.ACCENT)
        provider_name, model_name = core.provider(), self.model_menu.get()
        threading.Thread(target=self._test_work, args=(provider_name, model_name),
                         daemon=True).start()
        self.after(150, self._poll_test)

    def _test_work(self, provider_name, model_name):
        try:
            providers.test_key(provider_name, model_name)
            self.queue.put((True, f"Connected. {model_name} is answering."))
        except Exception as exc:  # noqa: BLE001 - show the provider's own message
            self.queue.put((False, str(exc)))

    def _poll_test(self):
        try:
            message = self.queue.get_nowait()
        except queue.Empty:
            self.after(150, self._poll_test)
            return
        if message[0] in ("models", "models_err"):  # not ours; hand it back
            self.queue.put(message)
            self.after(150, self._poll_test)
            return
        ok, text = message
        self.test_btn.configure(state="normal", text="Test connection")
        self.key_status.configure(text=text, text_color=t.SUCCESS if ok else t.DANGER)
        if ok:
            self.refresh_models()  # a working key means we can list its models
        self.app.refresh_model_labels()

    def _poll_models(self):
        try:
            message = self.queue.get_nowait()
        except queue.Empty:
            self.after(150, self._poll_models)
            return
        if message[0] not in ("models", "models_err"):  # not ours; hand it back
            self.queue.put(message)
            self.after(150, self._poll_models)
            return

        kind, provider_name, payload = message
        self.refresh_btn.configure(state="normal", text="Refresh list")
        if kind == "models_err":
            self.model_status.configure(text=payload, text_color=t.DANGER)
            return
        self._apply_models(provider_name, payload)
        note = self._cost_note(provider_name, core.model(provider_name))
        self.model_status.configure(
            text=f"{len(payload)} models available. Using "
                 f"{core.model(provider_name)}. {note}",
            text_color=t.SUCCESS if note.startswith("Free") else t.WARNING)


# ------------------------------------------------------------------------------ app


class App(ctk.CTk):
    NAV = [("profile", "Master Profile"), ("generate", "Generate"),
           ("history", "Resumes"), ("settings", "Settings")]

    def __init__(self):
        super().__init__()
        self.title("autoResume")
        self.geometry("1220x840")
        self.minsize(980, 660)
        self.configure(fg_color=t.BG)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        side = ctk.CTkFrame(self, fg_color=t.SURFACE, corner_radius=0, width=214)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(side, text="autoResume", font=t.font(19, "bold"),
                     text_color=t.TEXT).grid(row=0, column=0, sticky="w",
                                             padx=22, pady=(26, 0))
        t.SubText(side, "tailored, then explained", size=11).grid(
            row=1, column=0, sticky="w", padx=22, pady=(0, 22))

        self.nav_buttons = {}
        for i, (key, label) in enumerate(self.NAV):
            btn = ctk.CTkButton(
                side, text=label, anchor="w", font=t.font(13), height=40,
                corner_radius=8, fg_color="transparent", hover_color=t.SURFACE_3,
                text_color=t.MUTED, command=lambda k=key: self.show(k))
            btn.grid(row=2 + i, column=0, sticky="ew", padx=12, pady=2)
            self.nav_buttons[key] = btn

        side.grid_rowconfigure(2 + len(self.NAV), weight=1)
        self.model_badge = ctk.CTkButton(
            side, text="", anchor="w", font=t.font(10), height=32, corner_radius=8,
            fg_color="transparent", hover_color=t.SURFACE_3, text_color=t.MUTED,
            command=lambda: self.show("settings"))
        self.model_badge.grid(row=3 + len(self.NAV), column=0, sticky="ew",
                              padx=12, pady=(0, 14))

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.grid(row=0, column=1, sticky="nsew")
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(0, weight=1)

        self.profile = ProfileView(container, self)
        self.generate = GenerateView(container, self)
        self.history = HistoryView(container, self)
        self.settings = SettingsView(container, self)
        self.views = {"profile": self.profile, "generate": self.generate,
                      "history": self.history, "settings": self.settings}
        for view in self.views.values():
            view.grid(row=0, column=0, sticky="nsew")

        self.refresh_model_labels()
        self.show("settings" if not providers.available_providers() else "profile")
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def refresh_model_labels(self):
        ready = providers.has_key(core.provider())
        self.model_badge.configure(
            text=core.model_label() if ready else "⚠ No API key — set one up",
            text_color=t.MUTED if ready else t.WARNING)
        self.generate.refresh_model_note()

    def show(self, key):
        self.views[key].tkraise()
        for k, btn in self.nav_buttons.items():
            active = k == key
            btn.configure(fg_color=t.SURFACE_2 if active else "transparent",
                          text_color=t.TEXT if active else t.MUTED,
                          font=t.font(13, "bold" if active else "normal"))

    def on_close(self):
        if self.profile.dirty and messagebox.askyesno(
                "Unsaved changes", "Save your profile before closing?"):
            self.profile.save()
        self.destroy()


def main():
    paths.ensure()
    moved = paths.migrate_legacy()
    if moved:
        print(f"Moved {len(moved)} file(s) into {paths.DATA_DIR}")
    App().mainloop()


if __name__ == "__main__":
    main()

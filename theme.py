"""
Dark palette and small styled widgets shared across the app.
Everything here is presentation only — no app logic.
"""

import customtkinter as ctk

BG = "#15171c"          # window background
SURFACE = "#1d2027"     # panels
SURFACE_2 = "#252932"   # cards / inputs
SURFACE_3 = "#2e3440"   # hover
BORDER = "#333949"
TEXT = "#e7e9ee"
MUTED = "#8b93a5"
ACCENT = "#6d8cff"
ACCENT_HOVER = "#5b7bf2"
DANGER = "#e0574d"
DANGER_HOVER = "#c94a41"
SUCCESS = "#48b96a"
WARNING = "#d9a441"

FONT_FAMILY = "Segoe UI"
MONO_FAMILY = "Consolas"


def font(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def mono(size=12):
    return ctk.CTkFont(family=MONO_FAMILY, size=size)


class Card(ctk.CTkFrame):
    """A bordered panel — the basic building block for entries and sections."""

    def __init__(self, master, **kw):
        kw.setdefault("fg_color", SURFACE)
        kw.setdefault("corner_radius", 10)
        kw.setdefault("border_width", 1)
        kw.setdefault("border_color", BORDER)
        super().__init__(master, **kw)


class Heading(ctk.CTkLabel):
    def __init__(self, master, text, size=17, **kw):
        super().__init__(master, text=text, font=font(size, "bold"),
                         text_color=TEXT, anchor="w", **kw)


class SubText(ctk.CTkLabel):
    def __init__(self, master, text, size=12, **kw):
        kw.setdefault("justify", "left")
        super().__init__(master, text=text, font=font(size),
                         text_color=MUTED, anchor="w", **kw)


class Field(ctk.CTkFrame):
    """A labeled single-line input. `.get()` / `.set()` read and write the value."""

    def __init__(self, master, label, placeholder="", **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(self, text=label.upper(), font=font(10, "bold"),
                     text_color=MUTED, anchor="w").grid(row=0, column=0, sticky="ew", pady=(0, 3))

        self.entry = ctk.CTkEntry(
            self, placeholder_text=placeholder, font=font(13),
            fg_color=SURFACE_2, border_color=BORDER, border_width=1,
            text_color=TEXT, placeholder_text_color=MUTED,
            corner_radius=7, height=32,
        )
        self.entry.grid(row=1, column=0, sticky="ew")

    def get(self):
        return self.entry.get().strip()

    def set(self, value):
        self.entry.delete(0, "end")
        self.entry.insert(0, value or "")


class NotesBox(ctk.CTkFrame):
    """A labeled multi-line box for the freeform notes each profile entry carries."""

    def __init__(self, master, label="Notes", height=110, hint=None, **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(self, text=label.upper(), font=font(10, "bold"),
                     text_color=MUTED, anchor="w").grid(row=0, column=0, sticky="ew", pady=(0, 3))

        row = 1
        if hint:
            SubText(self, hint, size=11, wraplength=760).grid(
                row=1, column=0, sticky="ew", pady=(0, 4))
            row = 2

        self.box = ctk.CTkTextbox(
            self, height=height, font=font(13), wrap="word",
            fg_color=SURFACE_2, border_color=BORDER, border_width=1,
            text_color=TEXT, corner_radius=7,
            scrollbar_button_color=SURFACE_3, scrollbar_button_hover_color=BORDER,
        )
        self.box.grid(row=row, column=0, sticky="nsew")
        self.grid_rowconfigure(row, weight=1)

    def get(self):
        return self.box.get("1.0", "end").strip()

    def set(self, value):
        self.box.delete("1.0", "end")
        self.box.insert("1.0", value or "")


def primary_button(master, text, command, width=140, **kw):
    return ctk.CTkButton(
        master, text=text, command=command, width=width, height=34,
        font=font(13, "bold"), corner_radius=7,
        fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#0f1116", **kw)


def ghost_button(master, text, command, width=110, color=None, **kw):
    return ctk.CTkButton(
        master, text=text, command=command, width=width, height=30,
        font=font(12), corner_radius=7,
        fg_color="transparent", hover_color=SURFACE_3,
        border_width=1, border_color=BORDER,
        text_color=color or TEXT, **kw)


def scrollable(master):
    return ctk.CTkScrollableFrame(
        master, fg_color="transparent",
        scrollbar_button_color=SURFACE_3, scrollbar_button_hover_color=BORDER)

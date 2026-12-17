"""A small flat-design toolkit on top of tkinter. Standard library only."""

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from . import icons

C = {
    "bg": "#F3F5F9", "card": "#FFFFFF", "line": "#E1E5EC", "text": "#1B2330", "muted": "#6B7686",
    "accent": "#2F6BFF", "accent_dark": "#1F55D8", "soft": "#EAF0FF", "soft_dark": "#D9E4FF",
    "danger": "#D92D20", "danger_dark": "#B42318", "danger_soft": "#FDECEA",
    "ok": "#0E9F5B", "ok_soft": "#E6F6EE", "off": "#C5CFE3",
    "warn": "#B54708", "warn_soft": "#FFF4E5",
}


class UI:
    """Scale factor, fonts, icons and ttk styling shared by every widget."""

    def __init__(self, root):
        self.root = root
        try:
            self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        except tk.TclError:
            self.scale = 1.0
        families = set(tkfont.families(root))

        def pick(options, default):
            return next((name for name in options if name in families), default)

        sans = pick(("Segoe UI", "Helvetica Neue", "Noto Sans", "DejaVu Sans", "Liberation Sans", "Arial"), "TkDefaultFont")
        mono = pick(("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Liberation Mono", "Courier New"), "TkFixedFont")

        def make(family, size, weight="normal"):
            return tkfont.Font(root=root, family=family, size=size, weight=weight)

        self.font, self.small, self.bold = make(sans, 10), make(sans, 9), make(sans, 10, "bold")
        self.h1, self.h2 = make(sans, 19, "bold"), make(sans, 12, "bold")
        self.big, self.mono = make(mono, 14, "bold"), make(mono, 10)

        self._variant = "@2" if self.scale >= 1.4 else "@1"
        self._images = {name: tk.PhotoImage(master=root, data="".join(data)) for name, data in icons.PNG.items()}
        self._style()

    def px(self, value):
        return int(round(value * self.scale))

    def image(self, name):
        return self._images.get(name + self._variant) or self._images[name]

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=C["bg"], foreground=C["text"], font=self.font)
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Treeview", background=C["card"], fieldbackground=C["card"], foreground=C["text"],
                        rowheight=self.px(36), borderwidth=0, relief="flat", font=self.font)
        style.map("Treeview", background=[("selected", C["soft"])], foreground=[("selected", C["text"])])
        style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
            "sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        style.configure("Vertical.TScrollbar", background="#C9D2E2", troughcolor=C["card"], bordercolor=C["card"],
                        lightcolor="#C9D2E2", darkcolor="#C9D2E2", gripcount=0, width=self.px(10))
        style.map("Vertical.TScrollbar", background=[("active", "#A9B6CE")], lightcolor=[("active", "#A9B6CE")],
                  darkcolor=[("active", "#A9B6CE")])
        style.configure("Bar.Horizontal.TProgressbar", troughcolor=C["line"], background=C["accent"],
                        bordercolor=C["line"], lightcolor=C["accent"], darkcolor=C["accent"], thickness=self.px(8))
        self.root.configure(bg=C["bg"])


class Button(tk.Button):
    LOOKS = {
        "primary": (C["accent"], "#FFFFFF", C["accent_dark"], C["off"], "#FFFFFF"),
        "secondary": (C["soft"], C["accent"], C["soft_dark"], C["bg"], "#A6B1C6"),
        "ghost": (C["card"], C["muted"], C["bg"], C["card"], "#B5BECD"),
        "link": (C["bg"], C["accent"], C["soft"], C["bg"], "#A6B1C6"),
        "danger": (C["danger"], "#FFFFFF", C["danger_dark"], C["off"], "#FFFFFF"),
    }

    def __init__(self, parent, ui, text, command, kind="primary", pady=6):
        self._look = self.LOOKS[kind]
        bg, fg, hover, _, _ = self._look
        tk.Button.__init__(
            self, parent, text=text, command=command, bg=bg, fg=fg, activebackground=hover, activeforeground=fg,
            relief="flat", bd=0, font=ui.bold, cursor="hand2", padx=ui.px(16), pady=ui.px(pady),
            highlightthickness=ui.px(2), highlightbackground=parent["bg"], highlightcolor=C["accent_dark"], takefocus=1)

    def enable(self, on=True):
        bg, fg, hover, off_bg, off_fg = self._look
        if on:
            self.configure(state="normal", bg=bg, fg=fg, activebackground=hover, activeforeground=fg, cursor="hand2")
        else:
            self.configure(state="disabled", bg=off_bg, fg=off_fg, disabledforeground=off_fg, cursor="arrow")

    def restyle(self, kind):
        """Switch between looks, for example a Download button that becomes Cancel."""
        self._look = self.LOOKS[kind]
        self.enable(str(self.cget("state")) != "disabled")


class Field(tk.Frame):
    """A small caption above a bordered text box."""

    def __init__(self, parent, ui, label, width=18, show=""):
        tk.Frame.__init__(self, parent, bg=parent["bg"])
        tk.Label(self, text=label, bg=parent["bg"], fg=C["muted"], font=ui.small, anchor="w").pack(fill="x", pady=(0, ui.px(3)))
        self.border = tk.Frame(self, bg=C["line"])
        self.border.pack(fill="x")
        self.entry = tk.Entry(
            self.border, width=width, show=show, relief="flat", bd=0, bg="#FFFFFF", fg=C["text"], font=ui.font,
            insertbackground=C["text"], highlightthickness=ui.px(6), highlightbackground="#FFFFFF",
            highlightcolor="#FFFFFF", disabledbackground=C["bg"], disabledforeground=C["muted"])
        self.entry.pack(fill="x", padx=1, pady=1, ipady=ui.px(4))
        self.entry.bind("<FocusIn>", lambda event: self.border.configure(bg=C["accent"]))
        self.entry.bind("<FocusOut>", lambda event: self.border.configure(bg=C["line"]))

    def get(self):
        return self.entry.get()

    def set(self, text):
        self.entry.delete(0, "end")
        self.entry.insert(0, text)

    def enable(self, on=True):
        self.entry.configure(state="normal" if on else "disabled")


class Filter(tk.Frame):
    """A small caption and a slim bordered text box. `on_change(text)` runs after every edit; Escape empties it."""

    def __init__(self, parent, ui, caption, on_change, width=16):
        tk.Frame.__init__(self, parent, bg=parent["bg"])
        tk.Label(self, text=caption, bg=parent["bg"], fg=C["muted"], font=ui.small).pack(side="left", padx=(0, ui.px(6)))
        self.border = tk.Frame(self, bg=C["line"])
        self.border.pack(side="left")
        self.var = tk.StringVar()
        self.entry = tk.Entry(
            self.border, textvariable=self.var, width=width, relief="flat", bd=0, bg="#FFFFFF", fg=C["text"], font=ui.small,
            insertbackground=C["text"], highlightthickness=ui.px(4), highlightbackground="#FFFFFF", highlightcolor="#FFFFFF")
        self.entry.pack(padx=1, pady=1, ipady=ui.px(2))
        self.entry.bind("<FocusIn>", lambda event: self.border.configure(bg=C["accent"]))
        self.entry.bind("<FocusOut>", lambda event: self.border.configure(bg=C["line"]))
        self.entry.bind("<Escape>", lambda event: self.var.set(""))
        self.var.trace_add("write", lambda *args: on_change(self.var.get()))

    def get(self):
        return self.var.get()

    def set(self, text):
        self.var.set(text)


class Combo(Field):
    """A text box with a small arrow that lists earlier values."""

    def __init__(self, parent, ui, label, width=26):
        Field.__init__(self, parent, ui, label, width)
        self._values = []
        self.arrow = tk.Label(self.border, text="\u25BE", bg="#FFFFFF", fg="#C9D0DC", font=ui.bold,
                              padx=ui.px(12), cursor="hand2")
        self.entry.pack_forget()
        self.arrow.pack(side="right", fill="y", padx=(0, 1), pady=1)
        self.entry.pack(side="left", fill="x", expand=True, padx=(1, 0), pady=1, ipady=ui.px(4))
        self.arrow.bind("<Button-1>", self._drop)
        self.menu = tk.Menu(self, tearoff=0, font=ui.font, bg="#FFFFFF", fg=C["text"],
                            activebackground=C["accent"], activeforeground="#FFFFFF", bd=0)

    def choices(self, values):
        self._values = list(values)
        self.arrow.configure(fg=C["muted"] if self._values else "#C9D0DC")

    def _drop(self, event=None):
        if not self._values:
            return
        self.menu.delete(0, "end")
        for value in self._values:
            self.menu.add_command(label=value, command=lambda text=value: self.set(text))
        self.menu.tk_popup(self.entry.winfo_rootx(), self.entry.winfo_rooty() + self.entry.winfo_height())


class Card(tk.Frame):
    """White panel with a hairline border. Put children in `.inner`."""

    def __init__(self, parent, ui, pad=16):
        tk.Frame.__init__(self, parent, bg=C["line"])
        body = tk.Frame(self, bg=C["card"])
        body.pack(fill="both", expand=True, padx=1, pady=1)
        self.inner = tk.Frame(body, bg=C["card"])
        self.inner.pack(fill="both", expand=True, padx=ui.px(pad), pady=ui.px(pad))


class Tabs(tk.Frame):
    """Header tabs with an accent underline on the active one."""

    def __init__(self, parent, ui, items, on_pick):
        tk.Frame.__init__(self, parent, bg=C["card"])
        self._cells = {}
        self._active = None
        for key, label in items:
            cell = tk.Frame(self, bg=C["card"], cursor="hand2")
            text = tk.Label(cell, text=label, font=ui.bold, bg=C["card"], fg=C["muted"],
                            padx=ui.px(20), pady=ui.px(18), cursor="hand2")
            bar = tk.Frame(cell, height=ui.px(3), bg=C["card"])
            text.pack()
            bar.pack(fill="x")
            for widget in (cell, text):
                widget.bind("<Button-1>", lambda event, k=key: on_pick(k))
                widget.bind("<Enter>", lambda event, k=key: self._hover(k, True))
                widget.bind("<Leave>", lambda event, k=key: self._hover(k, False))
            cell.pack(side="left")
            self._cells[key] = (text, bar)

    def _hover(self, key, inside):
        if key != self._active:
            self._cells[key][0].configure(fg=C["text"] if inside else C["muted"])

    def select(self, key):
        self._active = key
        for name, (text, bar) in self._cells.items():
            on = name == key
            text.configure(fg=C["accent"] if on else C["muted"])
            bar.configure(bg=C["accent"] if on else C["card"])


class ItemList(tk.Frame):
    """Scrolling rows of icon + name + note.

    mode "check":  the icon carries a tick box; click toggles, double-click/Enter opens.
    mode "remove": a cross at the right end removes the row.
    """

    def __init__(self, parent, ui, mode, empty_text, height=6, on_toggle=None, on_open=None, on_remove=None):
        tk.Frame.__init__(self, parent, bg=C["card"])
        self.ui, self.mode = ui, mode
        self.on_toggle, self.on_open, self.on_remove = on_toggle, on_open, on_remove
        self.rows = []
        columns = ("note", "act") if mode == "remove" else ("note",)
        self.tree = ttk.Treeview(self, columns=columns, show="tree", selectmode="browse", height=height)
        self.tree.column("#0", stretch=True, minwidth=ui.px(160))
        self.tree.column("note", width=ui.px(110), anchor="e", stretch=False)
        if mode == "remove":
            self.tree.column("act", width=ui.px(46), anchor="center", stretch=False)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=self._scrolled)
        self.tree.pack(side="left", fill="both", expand=True)
        self.empty = tk.Label(self, text=empty_text, bg=C["card"], fg=C["muted"], font=ui.font, justify="center")
        self.tree.bind("<Button-1>", self._click)
        self.tree.bind("<Double-1>", self._double)
        self.tree.bind("<space>", self._space)
        self.tree.bind("<Return>", self._enter)
        self.tree.bind("<Delete>", self._delete)

    def _scrolled(self, first, last):
        """Show the scrollbar only when there is something to scroll."""
        if float(first) <= 0.0 and float(last) >= 1.0:
            self.bar.pack_forget()
        elif not self.bar.winfo_ismapped():
            self.bar.pack(side="right", fill="y")
        self.bar.set(first, last)

    def _image(self, row):
        kind = "folder" if row["dir"] else "file"
        if self.mode == "check":
            return self.ui.image(f"{kind}_{'on' if row.get('checked') else 'off'}")
        return self.ui.image(kind)

    def set_rows(self, rows):
        self.rows = rows
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(rows):
            values = (row.get("note", ""), "✕") if self.mode == "remove" else (row.get("note", ""),)
            self.tree.insert("", "end", iid=str(index), text="  " + row["name"], image=self._image(row), values=values)
        if rows:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
            self.empty.lift()

    def refresh_row(self, index):
        self.tree.item(str(index), image=self._image(self.rows[index]))

    def _index(self, event):
        iid = self.tree.identify_row(event.y)
        return int(iid) if iid else None

    def _click(self, event):
        index = self._index(event)
        if index is None:
            return
        self.tree.selection_set(str(index))
        if self.mode == "remove":
            if self.tree.identify_column(event.x) == "#2" and self.on_remove:
                self.on_remove(index)
        elif self.on_toggle:
            self.on_toggle(index)

    def _double(self, event):
        index = self._index(event)
        if index is not None and self.on_open:
            self.on_open(index)

    def _selected(self):
        chosen = self.tree.selection()
        return int(chosen[0]) if chosen else None

    def _space(self, event):
        index = self._selected()
        if index is not None and self.mode == "check" and self.on_toggle:
            self.on_toggle(index)
        return "break"

    def _enter(self, event):
        index = self._selected()
        if index is not None and self.on_open:
            self.on_open(index)

    def _delete(self, event):
        index = self._selected()
        if index is not None and self.mode == "remove" and self.on_remove:
            self.on_remove(index)


def heading(parent, ui, title, subtitle=""):
    """Page title with a muted, wrapping description under it."""
    frame = tk.Frame(parent, bg=C["bg"])
    tk.Label(frame, text=title, font=ui.h1, bg=C["bg"], fg=C["text"], anchor="w").pack(fill="x")
    if subtitle:
        note = tk.Label(frame, text=subtitle, font=ui.font, bg=C["bg"], fg=C["muted"], anchor="w", justify="left")
        note.pack(fill="x", pady=(ui.px(4), 0))
        frame.bind("<Configure>", lambda event: note.configure(wraplength=max(200, event.width - 8)))
    return frame

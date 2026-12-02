"""BeeDazzle's native desktop workbench."""

import json
import os
import queue
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import save_lab
from .analysis import compare, page
from .evidence import explain
from .library import Library

PAPER, CARD, INK = "#f5f3ec", "#fffef9", "#22231f"
RAIL, MUTED, GOLD, LINE = "#252622", "#65685f", "#ffd739", "#d8d8cb"
SANS = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
MONO = "Consolas" if os.name == "nt" else "DejaVu Sans Mono"


def label(parent, text, size=10, color=INK, bold=False, mono=False, **kwargs):
    return tk.Label(
        parent,
        text=text,
        font=(MONO if mono else SANS, size, "bold" if bold else "normal"),
        bg=parent.cget("bg"),
        fg=color,
        anchor="w",
        **kwargs,
    )


def button(parent, text, command, bg=CARD, fg=INK):
    return tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=GOLD,
        activeforeground=INK,
        font=(SANS, 10),
        relief="flat",
        borderwidth=0,
        padx=12,
        pady=6,
        highlightthickness=1,
        highlightbackground=LINE,
        cursor="hand2",
    )


def size_text(n):
    if n < 1024:
        return f"{n:,} B"
    return f"{n / 1024:,.1f} KiB" if n < 1024**2 else f"{n / 1024**2:,.1f} MiB"


def mcp_config():
    if getattr(sys, "frozen", False):
        command = Path(sys.executable).with_name("beedazzle-mcp.exe" if os.name == "nt" else "beedazzle-mcp")
        config = {"command": str(command)}
    else:
        executable = Path(sys.executable)
        if executable.name.lower() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        config = {"command": str(executable), "args": ["-m", "beedazzle.server"]}
    if "BEEDAZZLE_LIBRARY" in os.environ:
        config["env"] = {"BEEDAZZLE_LIBRARY": str(Path(os.environ["BEEDAZZLE_LIBRARY"]).resolve())}
    return {"mcpServers": {"beedazzle-desktop": config}}


class Desktop:
    def __init__(self, root, library):
        self.root, self.library = root, library
        root.title("BeeDazzle Desktop")
        root.geometry("1080x700")
        root.minsize(800, 550)
        root.configure(bg=PAPER)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(
            "Treeview",
            background=CARD,
            fieldbackground=CARD,
            foreground=INK,
            rowheight=30,
            font=(SANS, 10),
            borderwidth=0,
        )
        style.configure(
            "Treeview.Heading",
            background="#eae9df",
            foreground=MUTED,
            font=(SANS, 9),
            relief="flat",
            padding=(6, 6),
        )
        style.map("Treeview", background=[("selected", "#f6dc74")], foreground=[("selected", INK)])
        self.queue = queue.Queue()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.generation = 0
        self.active = None
        self.tab = "Overview"
        self.rows, self.records = [], []
        self.library_limit = 100
        self.library_page = 0
        self.image = None
        self.status = tk.StringVar(value="Local workspace")
        footer = tk.Frame(root, bg="#eae9df")
        footer.pack(side="bottom", fill="x")
        tk.Label(
            footer,
            textvariable=self.status,
            anchor="w",
            bg="#eae9df",
            fg=MUTED,
            font=(MONO, 9),
            padx=16,
            pady=5,
        ).pack(fill="x")
        self.sidebar = rail = tk.Frame(root, bg=RAIL, width=225)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        brand = tk.Frame(rail, bg=RAIL)
        brand.pack(fill="x", padx=16, pady=(24, 25))
        tk.Label(brand, text="B", bg=GOLD, fg=INK, width=2, font=(SANS, 16, "bold")).pack(side="left")
        label(brand, "BeeDazzle", 16, "#fffef9", bold=True).pack(side="left", padx=8)
        button(rail, "+   Open file…", self.open_file, GOLD).pack(fill="x", padx=16)
        label(rail, "LIBRARY", 9, "#c9c9b8", mono=True).pack(fill="x", padx=16, pady=(30, 9))
        self.files = tk.Listbox(
            rail,
            bg=RAIL,
            fg="#fbfaef",
            selectbackground="#4b4e40",
            selectforeground="#fff",
            activestyle="none",
            highlightthickness=0,
            relief="flat",
            font=(SANS, 10),
            selectborderwidth=5,
            exportselection=False,
        )
        self.files.pack(fill="both", expand=True, padx=12)
        self.files.bind("<<ListboxSelect>>", self._choose)
        self.library_nav = tk.Frame(rail, bg=RAIL)
        self.library_nav.pack(fill="x", padx=16)
        button(rail, "Save behavior lab", self.lab_dialog, GOLD).pack(fill="x", padx=16, pady=(8, 0))
        button(rail, "Connect an agent", self.connection, "#373932", "#f6f5ea").pack(
            fill="x", padx=16, pady=16
        )
        self.main = tk.Frame(root, bg=PAPER)
        self.main.pack(side="left", fill="both", expand=True, padx=24, pady=(20, 12))
        self._refresh()
        if self.records:
            self.select(self.records[0])
        else:
            self.welcome()
        root.bind("<Control-o>", lambda _: self.open_file())
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(75, self._pump)
        root.after(1800, self._poll)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()

    def run(self, task, then, status, *, guarded=False, failed=None):
        generation = self.generation
        self.status.set(status)
        future = self.pool.submit(task)
        future.add_done_callback(
            lambda result: self.queue.put((result, then, generation if guarded else None, failed))
        )

    def _pump(self):
        while not self.queue.empty():
            result, then, generation, failed = self.queue.get()
            if generation is not None and generation != self.generation:
                continue
            try:
                value = result.result()
                self.status.set("Local workspace")
                then(value)
            except Exception as error:  # noqa: BLE001 - present worker failures in the UI
                if failed:
                    failed()
                self.status.set("Operation could not be completed")
                messagebox.showerror("BeeDazzle Desktop", str(error), parent=self.root)
        self.root.after(75, self._pump)

    def _poll(self):
        self._refresh()
        self.root.after(1800, self._poll)

    def _refresh(self):
        result = self.library.list(self.library_page * self.library_limit, self.library_limit)
        records = result["items"]
        if records == self.records:
            return
        self.records = records
        self.files.delete(0, "end")
        for i, record in enumerate(records):
            self.files.insert("end", record["name"])
            if self.active and self.active["id"] == record["id"]:
                self.files.selection_set(i)
        for widget in self.library_nav.winfo_children():
            widget.destroy()
        if self.library_page:
            button(self.library_nav, "Previous", lambda: self.library_move(-1)).pack(side="left")
        if result["next_offset"] is not None:
            button(self.library_nav, "More", lambda: self.library_move(1)).pack(side="right")

    def library_move(self, direction):
        self.library_page += direction
        self._refresh()

    def _choose(self, _=None):
        indices = self.files.curselection()
        if indices:
            self.select(self.records[indices[0]])

    def clear(self):
        for widget in self.main.winfo_children():
            widget.destroy()

    def welcome(self):
        self.clear()
        inner = tk.Frame(self.main, bg=PAPER)
        inner.place(relx=0.06, rely=0.44, anchor="w", relwidth=0.91)
        label(inner, "BINARY WORKBENCH", 10, MUTED, mono=True).pack(anchor="w")
        label(inner, "Open a file to inspect", 25, bold=True).pack(anchor="w", pady=(9, 6))
        label(
            inner,
            "Explore a Windows executable, Linux binary, or translation catalog.\n"
            "Connect an agent to work with the same files.",
            11,
            MUTED,
            justify="left",
        ).pack(anchor="w")
        actions = tk.Frame(inner, bg=PAPER)
        actions.pack(anchor="w", pady=20)
        button(actions, "Open file…", self.open_file, GOLD).pack(side="left")
        button(actions, "Try sample catalog", self.sample).pack(side="left", padx=8)

    def sample(self):
        self.imported(self.library.add_demo())
        self.show_tab("Resources")

    def open_file(self):
        path = filedialog.askopenfilename(title="Import a file into BeeDazzle", parent=self.root)
        if path:
            self.run(lambda: self.library.import_file(path), self.imported, "Importing snapshot…")

    def imported(self, record):
        self.library_page = 0
        self._refresh()
        self.select(record)

    def select(self, record):
        self.active = record
        self.image = None
        self.tab = "Overview"
        self.generation += 1
        self.files.selection_clear(0, "end")
        for i, entry in enumerate(self.records):
            if entry["id"] == record["id"]:
                self.files.selection_set(i)
                break
        self.header()
        self.run(lambda: self.library.artifact(record["id"]), self.loaded, "Reading snapshot…", guarded=True)

    def loaded(self, image):
        self.image = image
        self.show_tab(self.tab)

    def header(self):
        self.clear()
        top = tk.Frame(self.main, bg=PAPER)
        top.pack(fill="x")
        label(top, "ARTIFACT INSPECTOR", 9, MUTED, mono=True).pack(side="left")
        button(top, "Export copy…", self.export).pack(side="right")
        button(top, "Compare…", self.choose_comparison).pack(side="right", padx=6)
        label(self.main, self.active["name"], 21, bold=True).pack(fill="x", pady=(9, 3))
        label(
            self.main,
            f"{self.active['format']}    /    {size_text(self.active['size'])}    /    "
            f"{self.active['id'][:16]}",
            10,
            MUTED,
            mono=True,
        ).pack(fill="x")
        tabs = tk.Frame(self.main, bg=PAPER)
        tabs.pack(fill="x", pady=(18, 0))
        views = ["Overview", "Symbols", "Strings", "Resources"]
        if self.active["format"] == "PE":
            views.append("Shortcuts")
        for name in views:
            button(tabs, name, lambda n=name: self.show_tab(n), GOLD if self.tab == name else PAPER).pack(
                side="left"
            )
        self.body = tk.Frame(
            self.main, bg=CARD, padx=14, pady=12, highlightthickness=1, highlightbackground=LINE
        )
        self.body.pack(fill="both", expand=True)

    def show_tab(self, name):
        self.tab = name
        if self.image is None:
            return
        self.generation += 1
        self.header()
        image = self.image
        if name == "Overview":
            self.run(image.overview, self.overview, "Reading headers…", guarded=True)
        else:
            self.search_view(name)

    def overview(self, data):
        meta = tk.Frame(self.body, bg=CARD)
        meta.pack(fill="x")
        for caption, value in (
            ("FORMAT", data["format"]),
            ("ARCHITECTURE", data["architecture"]),
            ("FILE SIZE", size_text(data["size"])),
        ):
            block = tk.Frame(meta, bg=CARD)
            block.pack(side="left", padx=(0, 26))
            label(block, caption, 8, MUTED, mono=True).pack(anchor="w")
            label(block, value, 14, bold=True).pack(anchor="w")
        if self.image.native:
            image = self.image
            button(
                meta,
                "Behavior evidence…",
                lambda: self.run(
                    lambda: explain(image),
                    lambda report: self.text_dialog("Behavior evidence", json.dumps(report, indent=2)),
                    "Reading imported APIs…",
                ),
            ).pack(side="right")
        if data["details"]:
            info = "   ·   ".join(f"{k.replace('_', ' ')}  {v}" for k, v in data["details"].items())
            label(self.body, info, 9, MUTED).pack(fill="x", pady=(10, 0))
        if data["dependencies"]:
            deps = ", ".join(data["dependencies"])
            label(self.body, "Depends on  " + deps, 10, wraplength=570, justify="left").pack(
                fill="x", pady=(8, 0)
            )
        if data["sections"]:
            label(self.body, "Sections", 13, bold=True).pack(fill="x", pady=(15, 7))
            tree = self.table(self.body, ("Name", "File offset", "On-disk size"))
            for row in data["sections"]:
                tree.insert("", "end", values=(row["name"], f"0x{row['offset']:08x}", size_text(row["size"])))
        elif data["format"] == "GNU MO":
            label(self.body, "Translation catalog", 14, bold=True).pack(fill="x", pady=(28, 6))
            label(self.body, "Browse message IDs and edit their translations in Resources.", 10, MUTED).pack(
                fill="x"
            )
            button(self.body, "View resources", lambda: self.show_tab("Resources")).pack(anchor="w", pady=12)
        else:
            label(self.body, "Browse the Strings tab to inspect embedded text.", 10, MUTED).pack(
                fill="x", pady=20
            )

    def table(self, parent, columns):
        frame = tk.Frame(parent, bg=CARD)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        scroll = ttk.Scrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        for col in columns:
            tree.heading(col, text=col, anchor="w")
            tree.column(col, width=95, minwidth=55)
        return tree

    def search_view(self, tab):
        bar = tk.Frame(self.body, bg=CARD)
        bar.pack(fill="x", pady=(0, 10))
        self.query = tk.StringVar()
        self.encoding = tk.StringVar(value="ascii")
        label(bar, "Filter").pack(side="left", padx=(0, 6))
        entry = ttk.Entry(bar, textvariable=self.query, width=20)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _: self.search(0))
        if tab == "Strings":
            menu = ttk.Combobox(
                bar, textvariable=self.encoding, values=("ascii", "utf-16le"), state="readonly", width=9
            )
            menu.pack(side="left", padx=5)
            menu.bind("<<ComboboxSelected>>", lambda _: self.search(0))
        button(bar, "Search", lambda: self.search(0)).pack(side="left", padx=(5, 0))
        bottom = tk.Frame(self.body, bg=CARD)
        bottom.pack(side="bottom", fill="x", pady=(8, 0))
        self.prev = button(bottom, "‹", lambda: self.search(max(0, self.offset - 100)))
        self.prev.pack(side="left")
        self.next = button(bottom, "›", lambda: self.search(self.offset + 100))
        self.next.pack(side="left", padx=3)
        self.count = label(bottom, "", 9, MUTED)
        self.count.pack(side="left", padx=4)
        if tab in ("Resources", "Shortcuts"):
            button(
                bottom, "Remap shortcut…" if tab == "Shortcuts" else "Edit resource…", self.edit_dialog, GOLD
            ).pack(side="right")
        columns = {
            "Resources": ("Kind", "Resource", "Current value"),
            "Shortcuts": ("Command ID", "Menu / command", "Current shortcut"),
            "Symbols": ("Kind", "Name", "Library / table"),
            "Strings": ("File offset", "Length", "Text"),
        }
        self.tree = self.table(self.body, columns[tab])
        if tab in ("Shortcuts", "Resources"):
            self.tree.bind("<Double-1>", lambda _: self.edit_dialog())
        self.search(0)

    def search(self, offset):
        self.generation += 1
        self.offset = offset
        image, tab, query, encoding = self.image, self.tab, self.query.get(), self.encoding.get()
        self.rows = []
        self.tree.delete(*self.tree.get_children())
        self.prev.configure(state="disabled")
        self.next.configure(state="disabled")

        def work():
            rows = (
                image.bindings()
                if tab == "Shortcuts"
                else image.resources()
                if tab == "Resources"
                else image.symbols()
                if tab == "Symbols"
                else image.strings(encoding)
            )
            return page(rows, query, offset)

        def populate(result):
            self.rows = result["items"]
            for i, row in enumerate(self.rows):
                if tab == "Strings":
                    values = (f"0x{row['offset']:08x}", row["length"], row["text"])
                elif tab == "Shortcuts":
                    values = (row["command_id"], row["label"], row["value"])
                elif tab == "Symbols":
                    values = (row["kind"], row["name"], row["library"])
                else:
                    values = (row["kind"], row["label"], row["value"])
                self.tree.insert("", "end", iid=str(i), values=values)
            self.count.configure(
                text=f"{offset + 1}–{offset + len(self.rows)}" if self.rows else "No matching entries"
            )
            self.prev.configure(state="normal" if offset else "disabled")
            self.next.configure(state="normal" if result["next_offset"] is not None else "disabled")

        self.run(work, populate, "Reading entries…", guarded=True)

    def edit_dialog(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo("Edit resource", "Select a resource in the table.", parent=self.root)
            return
        item = self.rows[int(selection[0])]
        binding = self.tab == "Shortcuts"
        title = "Remap shortcut" if binding else "Edit resource"
        prompt = item["label"] + (" · e.g. Ctrl+Shift+N or F8" if binding else "")
        value = simpledialog.askstring(title, prompt, initialvalue=item["value"], parent=self.root)
        if value is None:
            return
        source = self.active["id"]

        def preview(change):
            detail = (
                f"{change['before']}\n→  {change['after']}\n\nSize change: {change['size_delta']:+,} bytes"
            )
            if "signature_notice" in change:
                detail += "\n\n" + change["signature_notice"]
            if messagebox.askokcancel("Save edited copy?", detail, parent=self.root):
                self.run(
                    lambda: self.library.change(source, item["id"], value, save=True, binding=binding),
                    lambda result: self.imported(result["artifact"]),
                    "Saving copy…",
                )

        self.run(
            lambda: self.library.change(source, item["id"], value, save=False, binding=binding),
            preview,
            "Previewing change…",
        )

    def lab_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Save behavior lab")
        dialog.transient(self.root)
        dialog.configure(bg=PAPER, padx=20, pady=18)
        label(dialog, "Sublime Text save behavior", 16, bold=True).pack(fill="x")
        label(
            dialog,
            "Compare real file saves, then reopen the project in a fresh editor to verify it.",
            10,
            MUTED,
            wraplength=440,
            justify="left",
        ).pack(fill="x", pady=(5, 12))
        trim = tk.BooleanVar(dialog, True)
        newline = tk.BooleanVar(dialog, True)
        for name, value in (("Trim trailing spaces and tabs", trim), ("Ensure a final newline", newline)):
            tk.Checkbutton(
                dialog, text=name, variable=value, bg=PAPER, fg=INK, font=(SANS, 11), anchor="w"
            ).pack(fill="x")
        detail = label(dialog, "", 10, MUTED, wraplength=440, justify="left")
        detail.pack(fill="x", pady=12)
        actions = tk.Frame(dialog, bg=PAPER)
        actions.pack(fill="x")

        def ready(_=None):
            self._refresh()
            if not dialog.winfo_exists():
                return
            available = save_lab.status(self.library)["ready"]
            detail.configure(
                text="Test editor ready · build " + save_lab.BUILD
                if available
                else "Get the portable editor from Sublime HQ to run the experiment. BeeDazzle opens it in a temporary profile."
            )
            fetch.configure(state="disabled" if available else "normal")
            run.configure(state="normal" if available else "disabled")

        def done(result):
            self._refresh()
            if not dialog.winfo_exists():
                return
            dialog.destroy()
            if result.get("project"):
                self.imported(result["project"])
            report = result["report"]
            verdict = (
                "Verified in a fresh editor" if report["verified"] else "Requested output was not reproduced"
            )
            lines = [
                verdict,
                f"{report['saves_observed']} saves observed",
                "Matching default rules: " + ", ".join(report["default_rules_matching_observations"]),
                "",
            ]
            for i, text in enumerate(report["inputs"]):
                lines += [
                    f"Input     {text!r}",
                    f"Default   {report['outputs']['defaults'][i]!r}",
                    f"Project   {report['outputs']['replay'][i]!r}",
                    "",
                ]
            if report["verified"]:
                lines.append(
                    "Export the selected .sublime-project into your project folder and open it in Sublime Text."
                )
            self.text_dialog("Save behavior results", "\n".join(lines))

        def measure():
            t, n = trim.get(), newline.get()
            run.configure(state="disabled")
            detail.configure(text="Running the installed editor and reading the saved files…")
            self.run(
                lambda: save_lab.experiment(self.library, t, n),
                done,
                "Measuring editor behavior…",
                failed=ready,
            )

        def install():
            fetch.configure(state="disabled")
            self.run(
                lambda: save_lab.setup(self.library), ready, "Downloading verified editor…", failed=ready
            )

        fetch = button(actions, "Get test editor", install)
        fetch.pack(side="left")
        run = button(actions, "Run experiment", measure, GOLD)
        run.pack(side="right")
        ready()
        return dialog

    def export(self):
        record = self.active
        path = filedialog.asksaveasfilename(
            title="Export to a new file", initialfile=record["name"], confirmoverwrite=False, parent=self.root
        )
        if path:
            self.run(
                lambda: self.library.export(record["id"], path),
                lambda _: self.status.set(f"Exported  {path}"),
                "Exporting copy…",
            )

    def choose_comparison(self):
        selected = self.active
        dialog = tk.Toplevel(self.root)
        dialog.title("Compare snapshots")
        dialog.configure(bg=PAPER, padx=18, pady=16)
        dialog.transient(self.root)
        label(dialog, "Compare against an earlier file", 14, bold=True).pack(fill="x")
        label(dialog, f"After: {selected['name']}", 10, MUTED).pack(fill="x", pady=6)
        choices = tk.Listbox(dialog, width=60, height=10, font=(SANS, 10), exportselection=False)
        choices.pack(fill="both", expand=True)
        records, offset = [], 0
        while offset is not None:
            result = self.library.list(offset, 250)
            records.extend(r for r in result["items"] if r["id"] != selected["id"])
            offset = result["next_offset"]
        for r in records:
            choices.insert("end", f"{r['name']}    {r['id'][:12]}")
        if records:
            ix = next((i for i, r in enumerate(records) if r["id"] == selected["parent"]), 0)
            choices.selection_set(ix)
        else:
            label(dialog, "Import another file or save an edited copy first.", 10, MUTED).pack(pady=6)

        def go():
            if not choices.curselection():
                return
            before = records[choices.curselection()[0]]["id"]
            dialog.destroy()
            self.run(
                lambda: compare(self.library.artifact(before), self.library.artifact(selected["id"])),
                lambda result: self.text_dialog("Comparison", json.dumps(result, indent=2)),
                "Comparing files…",
            )

        button(dialog, "Compare", go, GOLD).pack(anchor="e", pady=8)

    def text_dialog(self, title, text, copy=False):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.configure(bg=PAPER, padx=16, pady=16)
        label(dialog, title, 16, bold=True).pack(fill="x")
        if copy:
            label(
                dialog,
                "Merge this entry into your MCP client configuration, then restart the client.",
                10,
                MUTED,
            ).pack(fill="x", pady=(6, 3))
        box = tk.Text(
            dialog, bg=CARD, fg=INK, font=(MONO, 10), width=72, height=14, wrap="word", padx=8, pady=8
        )
        box.pack(fill="both", expand=True, pady=8)
        box.insert("1.0", text)
        box.configure(state="disabled")
        if copy:

            def clipboard():
                self.root.clipboard_clear()
                self.root.clipboard_append(text)
                self.status.set("MCP configuration copied")

            button(dialog, "Copy configuration", clipboard, GOLD).pack(anchor="e")
        return dialog

    def connection(self):
        return self.text_dialog("Connect an agent", json.dumps(mcp_config(), indent=2), True)


def main():
    root = tk.Tk()
    Desktop(root, Library())
    root.mainloop()


if __name__ == "__main__":
    main()

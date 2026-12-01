import time
import tkinter as tk

from beedazzle.desktop import Desktop
from beedazzle.library import Library


def wait(root, predicate):
    end = time.monotonic() + 10
    while time.monotonic() < end:
        root.update()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Desktop did not reach expected state")


def test_desktop_edit_and_export(tmp_path, monkeypatch):
    library = Library(tmp_path / "library")
    root = tk.Tk()
    app = Desktop(root, library)
    errors = []
    monkeypatch.setattr("beedazzle.desktop.messagebox.showerror", lambda *a, **kw: errors.append(a))
    try:
        app.sample()
        wait(root, lambda: app.tab == "Resources" and len(app.rows) == 7)
        source = app.active["id"]
        app.tree.selection_set("0")
        monkeypatch.setattr("beedazzle.desktop.simpledialog.askstring", lambda *a, **kw: "Save a sighting")
        monkeypatch.setattr("beedazzle.desktop.messagebox.askokcancel", lambda *a, **kw: True)
        app.edit_dialog()
        wait(root, lambda: app.active["id"] != source and app.image is not None)
        target = tmp_path / "export.mo"
        monkeypatch.setattr("beedazzle.desktop.filedialog.asksaveasfilename", lambda **kw: str(target))
        app.export()
        wait(root, lambda: app.status.get().startswith("Exported"))
        assert target.read_bytes() == library.get(app.active["id"])["data"]
        dialog = app.connection()
        assert dialog.title() == "Connect an agent"
        dialog.destroy()
        assert not errors
    finally:
        app.close()

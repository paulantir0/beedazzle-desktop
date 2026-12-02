import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from beedazzle.analysis import compare
from beedazzle.library import Library
from beedazzle.shortcuts import menu_items

PE = Path(__file__).parent / "fixtures" / "labels.dll"


def test_recover_and_remap_dispatch(tmp_path):
    library = Library(tmp_path)
    source = library.import_file(PE)
    image = library.artifact(source["id"])
    record, archive = image.bindings()
    assert record["menu_paths"] == ["Notebook › Record sighting"]
    assert record["value"] == "F6"
    with pytest.raises(ValueError, match="already assigned"):
        library.change(source["id"], record["id"], archive["value"], save=True, binding=True)
    with pytest.raises(ValueError, match="shortcut"):
        library.change(source["id"], record["id"], "Ctrl+Ctrl+S", save=True, binding=True)
    preview = library.change(source["id"], record["id"], "ctrl + shift + r", save=False, binding=True)
    assert len(library.list()["items"]) == 1
    result = library.change(source["id"], record["id"], "Ctrl+Shift+R", save=True, binding=True)
    assert preview["sha256"] == result["artifact"]["id"]
    assert result["command_id"] == record["command_id"] == 4001
    edited = library.artifact(result["artifact"]["id"])
    changed, preserved = edited.bindings()
    assert changed["value"] == "Ctrl+Shift+R" and preserved == archive
    delta = compare(image, edited)
    assert delta["sections_changed"] == [".rsrc"]
    assert delta["resource_change_count"] == 1
    assert len(image.data) == len(edited.data)


def test_extended_menu_and_truncation():
    header = struct.pack("<HHI", 1, 4, 0)
    item = struct.pack("<IIIH", 0, 0, 42, 128) + "&Save\0".encode("utf-16le")
    assert menu_items(header + item) == [(42, "Save")]
    assert menu_items(header + item[:-1]) == []
    assert menu_items(b"\x00") == []


@pytest.mark.skipif(
    sys.platform != "win32" or not os.environ.get("BEEDAZZLE_7ZIP_PATH"),
    reason="Opt-in integration with an installed 7-Zip file manager on Windows",
)
def test_actual_7zip_keyboard_dispatch(tmp_path):
    import ctypes
    from ctypes import wintypes as w

    ui = ctypes.WinDLL("user32", use_last_error=True)
    cb = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    ui.EnumWindows.argtypes = [cb, w.LPARAM]
    ui.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    ui.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    ui.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    ui.IsWindowVisible.argtypes = [w.HWND]
    ui.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]

    def windows(proc):
        seen = []

        @cb
        def collect(hwnd, _):
            pid = w.DWORD()
            ui.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == proc.pid and ui.IsWindowVisible(hwnd):
                cls, title = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(500)
                ui.GetClassNameW(hwnd, cls, len(cls))
                ui.GetWindowTextW(hwnd, title, len(title))
                seen.append((hwnd, cls.value, title.value))
            return True

        ui.EnumWindows(collect, 0)
        return seen

    stock = Path(os.environ["BEEDAZZLE_7ZIP_PATH"])
    lib = Library(tmp_path / "library")
    original = lib.import_file(stock)
    binding = next(
        b
        for b in lib.artifact(original["id"]).bindings()
        if any("History" in path for path in b["menu_paths"])
    )
    change = lib.change(original["id"], binding["id"], "F20", binding=True, save=True)
    location = tmp_path / "documents"
    location.mkdir()
    for snapshot, should_open in ((original, False), (change["artifact"], True)):
        appdir = tmp_path / snapshot["id"]
        appdir.mkdir()
        for dll in stock.parent.glob("*.dll"):
            shutil.copyfile(dll, appdir / dll.name)
        exe = appdir / "7zFM.exe"
        lib.export(snapshot["id"], exe)
        with subprocess.Popen([str(exe), str(location)], cwd=appdir) as proc:
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    found = [w for w in windows(proc) if w[2] and w[1] != "#32770"]
                    if found:
                        break
                    time.sleep(0.1)
                assert found, windows(proc)
                hwnd = found[0][0]
                assert ui.PostMessageW(hwnd, 0x100, 0x83, 1)  # WM_KEYDOWN, VK_F20
                assert ui.PostMessageW(hwnd, 0x101, 0x83, 0xC0000001)
                end = time.monotonic() + (6 if should_open else 1)
                history = []
                while time.monotonic() < end:
                    history = [w for w in windows(proc) if w[1] == "#32770" and "history" in w[2].lower()]
                    if history:
                        break
                    time.sleep(0.1)
                assert bool(history) == should_open, windows(proc)
                print("F20 on", snapshot["name"], "opened", history[0][2] if history else "no history dialog")
            finally:
                proc.terminate()
                proc.wait(timeout=5)

import ctypes
import gettext
import io
import os
import shutil
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from beedazzle.analysis import Artifact, compare, page
from beedazzle.catalog import Catalog, demo
from beedazzle.library import Library

PE = Path(__file__).parent / "fixtures/labels.dll"


@pytest.mark.parametrize("endian", ["<", ">"])
def test_catalog_copy_preserves_context_plural_and_source(tmp_path, endian):
    cat = Catalog.read(demo())
    cat.endian = endian
    cat.messages.extend([(b"menu\x04Close", b"Close"), (b"mouse\x00mice", b"mouse\x00mice")])
    cat.messages.sort()
    lib = Library(tmp_path / "workspace")
    path = tmp_path / "original.mo"
    path.write_bytes(cat.render())
    original = lib.import_file(path)["id"]
    resource = next(r for r in lib.artifact(original).resources() if r["label"] == "Close")
    proposed = lib.change(original, resource["id"], "Fermer la fenêtre", save=False)
    assert len(lib.list()["items"]) == 1
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda _: lib.change(original, resource["id"], "Fermer la fenêtre", save=True), range(2))
        )
    key = results[0]["artifact"]["id"]
    assert key == results[1]["artifact"]["id"] == proposed["sha256"]
    assert len(lib.list()["items"]) == 2
    dst = tmp_path / "export.mo"
    lib.export(key, dst)
    tr = gettext.GNUTranslations(io.BytesIO(dst.read_bytes()))
    assert tr.pgettext("menu", "Close") == "Fermer la fenêtre"
    assert tr.ngettext("mouse", "mice", 2) == "mice"
    assert path.read_bytes() == cat.render()
    with pytest.raises(FileExistsError):
        lib.export(key, path)


def test_pe_string_block():
    raw = PE.read_bytes()
    source = Artifact(raw)
    assert source.native.arch == "AMD64"
    one, two = list(source.resources())
    updated = Artifact(source.edit(one["id"], "Notes"))
    assert [r["value"] for r in updated.resources()] == ["Notes", two["value"]]
    assert len(raw) == len(updated.data)
    assert compare(source, updated)["sections_changed"] == [".rsrc"]
    with pytest.raises(ValueError, match="fit"):
        source.edit(one["id"], "Text longer than the original Windows resource")
    with pytest.raises(ValueError, match="No editable"):
        source.edit("offset/512", "Notes")


@pytest.mark.skipif(os.name != "nt", reason="Windows resource loader")
def test_windows_reads_edited_resource(tmp_path):
    path = tmp_path / "labels.dll"
    image = Artifact(PE.read_bytes())
    path.write_bytes(image.edit("string/1033/17", "Notebook"))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint]
    kernel.LoadLibraryExW.restype = ctypes.c_void_p
    kernel.FreeLibrary.argtypes = [ctypes.c_void_p]
    user = ctypes.WinDLL("user32")
    user.LoadStringW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_int]
    handle = kernel.LoadLibraryExW(str(path), None, 2)
    assert handle
    try:
        buf = ctypes.create_unicode_buffer(80)
        assert user.LoadStringW(handle, 17, buf, len(buf)) == 8
        assert buf.value == "Notebook"
    finally:
        kernel.FreeLibrary(handle)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux C toolchain")
def test_elf_comment_and_symbols(tmp_path):
    compiler = shutil.which("cc")
    assert compiler, "A C compiler is needed for the native ELF fixture."
    c_file = tmp_path / "notes.c"
    exe = tmp_path / "notes"
    c_file.write_text('#include <stdio.h>\nint main(void){return puts("Field notes") < 0;}\n')
    subprocess.run([compiler, str(c_file), "-o", str(exe)], check=True)
    source = Artifact(exe.read_bytes())
    assert source.format == "ELF"
    assert any("libc" in dep for dep in source.native.dependencies())
    assert any("puts" == symbol["name"] for symbol in source.symbols())
    entries = list(source.resources())
    edited = Artifact(source.edit(entries[0]["id"], "Bee"))
    assert compare(source, edited)["sections_changed"] == [".comment"]
    assert next(iter(edited.resources()))["value"] == "Bee"
    out = tmp_path / "edited"
    out.write_bytes(edited.data)
    assert "Bee" in subprocess.check_output(["readelf", "-p", ".comment", str(out)], text=True)


def test_raw_strings_and_paging():
    data = b"Field notes\0First string\0\0" + "Second entry".encode("utf-16le")
    image = Artifact(data)
    assert image.format == "Raw"
    assert list(image.resources()) == []
    assert page(image.strings("ascii"), limit=1)["next_offset"] == 1
    assert page(image.strings("utf-16le"), "Second")["items"][0]["offset"] == 26
    assert page(image.strings("ascii"), "field")["items"][0]["text"] == "Field notes"
    with pytest.raises(ValueError):
        page([], limit=0)


def test_malformed_gettext_and_unsupported_edits(tmp_path):
    broken = bytearray(demo())
    struct.pack_into("<I", broken, 12, len(broken) + 30)
    lib = Library(tmp_path)
    with pytest.raises(ValueError):
        lib.add("bad.mo", bytes(broken))
    assert lib.list()["items"] == []
    with pytest.raises(ValueError):
        lib.artifact("../sample")
    source = Artifact(demo())
    with pytest.raises(ValueError):
        source.edit("message/1", "%p")

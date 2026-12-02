"""Import evidence for behavioral hypotheses; no claim about which path executed."""

# Exact external APIs distinguish the subsystem from similarly named application strings.
APIS = {
    "Native keyboard dispatch": {
        "LoadAcceleratorsW",
        "LoadAcceleratorsA",
        "TranslateAcceleratorW",
        "TranslateAcceleratorA",
    },
    "File chooser": {
        "GetOpenFileNameW",
        "GetSaveFileNameW",
        "GetOpenFileNameA",
        "GetSaveFileNameA",
        "gtk_file_chooser_dialog_new",
        "gtk_file_dialog_open",
    },
    "SQLite storage": {"sqlite3_open", "sqlite3_open_v2", "sqlite3_prepare_v2", "sqlite3_step"},
    "Text shaping": {"hb_shape", "pango_layout_set_text", "ScriptShape", "DWriteCreateFactory"},
    "Image decoding": {"png_read_image", "jpeg_read_scanlines", "gdk_pixbuf_new_from_file", "WebPDecodeRGBA"},
    "Printing": {"StartDocW", "StartDocPrinterW", "gtk_print_operation_run", "cupsPrintFile"},
    "Sound playback": {"waveOutOpen", "snd_pcm_writei", "SDL_OpenAudioDevice", "PlaySoundW"},
    "Desktop event loop": {
        "GetMessageW",
        "DispatchMessageW",
        "gtk_main",
        "g_application_run",
        "SDL_PollEvent",
    },
}


def explain(image):
    lookup = {name: group for group, names in APIS.items() for name in names}
    evidence = {}
    for symbol in image.symbols():
        if symbol["kind"] != "Import":
            continue
        group = lookup.get(symbol["name"])
        if group:
            evidence.setdefault(group, set()).add((symbol["name"], symbol["library"]))
    shortcuts = list(image.bindings())
    return {
        "format": image.format,
        "import_evidence": [
            {
                "hypothesis": name,
                "basis": "import table",
                "symbols": [{"symbol": sym, "source": lib} for sym, lib in sorted(rows)],
            }
            for name, rows in sorted(evidence.items())
        ],
        "keyboard_bindings_found": len(shortcuts),
        "menu_matched_bindings": sum(bool(b["menu_paths"]) for b in shortcuts),
        "interpretation": "Imports indicate available APIs. Accelerator records describe packaged key dispatch. "
        "Application code can choose a different path at runtime.",
    }

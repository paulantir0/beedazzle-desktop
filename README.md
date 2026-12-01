# BeeDazzle Desktop

Inspect compiled applications and edit their embedded text with a local AI agent. BeeDazzle Desktop is the Windows and Linux companion to [BeeDazzle](https://beedazzle.app). Open a file in the desktop app and your MCP client can work with the same snapshot, even after you close the window.

![BeeDazzle Desktop inspecting the sections and dependencies of a Linux executable](docs/workbench.png)

## Download and try it

Download the x64 archive for your operating system from [Releases](https://github.com/paulantir0/beedazzle-desktop/releases/latest). Extract the whole folder. On Windows, open `BeeDazzle.exe`. On Linux, extract with `tar -xzf BeeDazzle-linux-x64.tar.gz` and run `./BeeDazzle/BeeDazzle`. The Linux bundle targets Ubuntu 22.04 or newer and compatible x86-64 distributions with a graphical session.

1. Select **Try sample catalog** on first launch, or **Open file** to import an executable, library or translation catalog. The library keeps a snapshot of the file.
2. Select **Connect an agent** and copy the generated stdio configuration. Merge it into your MCP client's settings and restart the client. The config contains the absolute path to the bundled server. Clients with a command field can use that path directly.
3. Ask your agent, *“In field-notes.mo, show me the translation for ‘Open notebook’. Preview changing it to ‘Open journal’, then save an edited copy.”*
4. The copy appears alongside the original. Use **Compare** to review it, then **Export copy** to write it to a new file. You can also select a row in **Resources** and edit it directly.

## File support

| File | Inspect | Edit |
| --- | --- | --- |
| Windows PE executables and DLLs | Architecture, file sections, DLL dependencies, imports, exports and strings | Printable text in Win32 `RT_STRING` tables in a conventional `.rsrc` section |
| Linux ELF executables and shared libraries | Architecture, file sections, dynamic dependencies, symbol tables and strings | ASCII build comments in an unmapped `.comment` section |
| Compiled GNU gettext catalogs (`.mo`, revision 0) | Message IDs, translations, encoding and message count | Plain-text translations, including contextual entries and longer replacement text |
| Other binary files | SHA-256, size and printable ASCII or ASCII-range UTF-16LE strings | Inspection only |

Native replacements must fit the original text field. Gettext edits preserve plural entries, format strings and catalog headers. The editor accepts single-line display text. Comparison reports section-content changes, dependency changes, and the first 50 differences in supported text resources with a total count. Section and symbol availability depends on what the application ships. Import size limit is 128 MiB. Editing a signed Windows image invalidates its existing signature.

## MCP tools

| Tool | Result |
| --- | --- |
| `list_artifacts` | Snapshot IDs, filenames, formats, sizes and parent copies |
| `inspect_artifact` | Format, architecture, SHA-256, sections and dependencies |
| `list_symbols` | Searchable PE imports and exports or ELF symbol tables |
| `find_strings` | Printable text with file offsets and lengths |
| `list_resources` | Editable fields with IDs, labels and current values |
| `preview_resource_edit` | Before and after text, predicted SHA-256 and size change |
| `save_resource_copy` | A new library snapshot, deduplicated by SHA-256 |
| `compare_artifacts` | Changes between two snapshots |

The MCP process uses stdio and shares the desktop's per-user SQLite library. It accepts snapshot IDs and resource IDs. The desktop file picker handles importing files and exporting copies. Parsing is static. All data stays in the local library until a connected agent requests it. Your MCP client's own model and privacy settings apply to tool results. Set `BEEDAZZLE_LIBRARY` on both processes to select a different library directory.

## Run from source

Install [uv](https://docs.astral.sh/uv/), clone the repository and run these commands in it.

```sh
uv python install 3.11
uv sync --locked --managed-python --python 3.11
uv run beedazzle
```

The MCP entry point is `uv run beedazzle-mcp`. The desktop requires Python with Tk support. For a native bundle, run `uv run pyinstaller packaging/beedazzle.spec` on the target OS. Both entry points are in `dist/BeeDazzle/`.

## Verify

Run `uv run pytest -q` on Windows or `xvfb-run -a uv run pytest -q` on Linux with a C compiler and binutils installed. CI opens the packaged GUI, exercises all eight tools through a real stdio client, and checks edited resources using the host's native tools. Tests use fresh temporary libraries.

[MIT license](LICENSE) · [BeeDazzle browser extension](https://github.com/paulantir0/beedazzle)

"""Typed edits to Win32 accelerator records. Command IDs and executable sections are immutable."""

import struct
from collections import defaultdict
from urllib.parse import quote

MODS = {"Ctrl": 8, "Alt": 16, "Shift": 4}
KEYS = {c: ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"}
KEYS.update({f"F{i}": 0x6F + i for i in range(1, 25)})
KEYS.update(
    {
        "Enter": 13,
        "Escape": 27,
        "Space": 32,
        "Insert": 45,
        "Delete": 46,
        "Home": 36,
        "End": 35,
        "Left": 37,
        "Up": 38,
        "Right": 39,
        "Down": 40,
        "PageUp": 33,
        "PageDown": 34,
        "Tab": 9,
        "Backspace": 8,
    }
)
NAMES = {v: k for k, v in KEYS.items()}


def chord(flags, key):
    return "+".join([name for name, bit in MODS.items() if flags & bit] + [NAMES.get(key, f"VK_{key:02X}")])


def parse_chord(value):
    parts = [p.strip().casefold() for p in value.split("+")]
    keys = {k.casefold(): v for k, v in KEYS.items()}
    mods = {k.casefold(): v for k, v in MODS.items()}
    if (
        not parts
        or parts[-1] not in keys
        or len(parts[:-1]) != len(set(parts[:-1]))
        or any(part not in mods for part in parts[:-1])
    ):
        raise ValueError("Use a shortcut such as Ctrl+Shift+N or F8.")
    return sum(mods[part] for part in parts[:-1]), keys[parts[-1]]


def menu_items(data):
    """Decode standard and extended compiled menu templates. Skip malformed menus as a whole."""
    try:
        version, header = struct.unpack_from("<HH", data)
        if version not in (0, 1):
            return []
        pos = 4 + header
        found = []

        def level(path, depth):
            nonlocal pos
            if depth > 32:
                raise ValueError
            while True:
                if version:
                    pos = (pos + 3) & ~3
                    _, _, cmd, flags = struct.unpack_from("<IIIH", data, pos)
                    pos += 14
                    popup = flags & 1
                else:
                    (flags,) = struct.unpack_from("<H", data, pos)
                    pos += 2
                    popup = flags & 16
                    cmd = 0
                    if not popup:
                        (cmd,) = struct.unpack_from("<H", data, pos)
                        pos += 2
                start = pos
                while pos + 2 <= len(data) and data[pos : pos + 2] != b"\0\0":
                    pos += 2
                if pos + 2 > len(data):
                    raise ValueError
                label = data[start:pos].decode("utf-16le").partition("\t")[0]
                label = label.replace("&&", "\0").replace("&", "").replace("\0", "&")
                pos += 2
                if popup:
                    if version:
                        pos = ((pos + 3) & ~3) + 4
                    level(path + [label], depth + 1)
                elif cmd and label:
                    found.append((cmd, " › ".join(path + [label])))
                if flags & 0x80:
                    return

        level([], 0)
        return found
    except (ValueError, struct.error):
        return []


def identity(node):
    return str(node.id) if node.id is not None else "name-" + quote(str(node.name), safe="")


def leaves(image):
    """Index only disjoint resources with an unambiguous, read-only on-disk mapping."""
    pe = image.pe
    root = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
    if not root:
        return
    ranges = []
    for typ in root.entries:
        for table in getattr(getattr(typ, "directory", None), "entries", ()):
            for lang in getattr(getattr(table, "directory", None), "entries", ()):
                leaf = getattr(lang, "data", None)
                if not leaf or not leaf.struct.Size:
                    continue
                rva, length = leaf.struct.OffsetToData, leaf.struct.Size
                s = pe.get_section_by_rva(rva)
                if s is None:
                    continue
                start = pe.get_offset_from_rva(rva)
                valid = (
                    s.Name.rstrip(b"\0") == b".rsrc"
                    and not s.Characteristics & 0xA0000020
                    and 0 < length <= 256 * 1024
                    and start >= max(pe.OPTIONAL_HEADER.SizeOfHeaders, s.PointerToRawData)
                    and start + length <= min(len(image.data), s.PointerToRawData + s.SizeOfRawData)
                    and not any(
                        t is not s
                        and t.SizeOfRawData
                        and start < t.PointerToRawData + t.SizeOfRawData
                        and t.PointerToRawData < start + length
                        for t in pe.sections
                    )
                )
                ranges.append((start, start + length, typ.id, identity(table), identity(lang), valid))
    ranges.sort(key=lambda item: item[0])
    previous_end = 0
    for i, (start, end, kind, table, lang, valid) in enumerate(ranges):
        next_start = ranges[i + 1][0] if i + 1 < len(ranges) else len(image.data)
        if valid and kind in (4, 9) and previous_end <= start and end <= next_start:
            yield kind, table, lang, start, image.data[start:end]
        previous_end = max(previous_end, end)


def tables(image):
    labels = defaultdict(set)
    accelerators = []
    for kind, table, lang, start, data in leaves(image):
        if kind == 4:
            for cmd, path in menu_items(data):
                labels[lang, cmd].add(path)
        elif len(data) % 8 == 0:
            entries = list(struct.iter_unpack("<4H", data))
            if all(
                bool(flags & 128) == (i == len(entries) - 1) and not flags & ~0x9F and not padding
                for i, (flags, _, _, padding) in enumerate(entries)
            ):
                accelerators.append((table, lang, start, entries))
    return labels, accelerators


def bindings(image):
    labels, groups = tables(image)
    for table, lang, _, entries in groups:
        for index, (flags, key, command, _) in enumerate(entries):
            if not flags & 1:
                continue
            paths = sorted(labels.get((lang, command), ()))
            yield {
                "id": f"accelerator/{table}/{lang}/{index}",
                "kind": "Keyboard shortcut",
                "label": " / ".join(paths) or f"Command {command}",
                "value": chord(flags, key),
                "command_id": command,
                "table": table,
                "language": lang,
                "menu_paths": paths,
                "evidence": "RT_ACCELERATOR + RT_MENU" if paths else "RT_ACCELERATOR",
            }


def remap(image, binding_id, value):
    mods, key = parse_chord(value)
    _, groups = tables(image)
    for table, lang, start, entries in groups:
        for i, (flags, old_key, _, _) in enumerate(entries):
            if binding_id != f"accelerator/{table}/{lang}/{i}" or not flags & 1:
                continue
            if (flags & 28, old_key) == (mods, key):
                raise ValueError("This command already uses that shortcut.")
            if any(j != i and f & 1 and (f & 28, k) == (mods, key) for j, (f, k, _, _) in enumerate(entries)):
                raise ValueError("That shortcut is already assigned in this table.")
            offset = start + i * 8
            fields = struct.pack("<HH", flags & ~28 | mods, key)
            return image.data[:offset] + fields + image.data[offset + 4 :]
    raise ValueError("No such virtual-key accelerator in this snapshot.")

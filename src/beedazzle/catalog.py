"""GNU gettext revision-0 catalogs. Preserve raw messages, contexts and plurals."""

import codecs
import re
import struct
from dataclasses import dataclass
from email.parser import HeaderParser

MAGICS = {b"\xde\x12\x04\x95": "<", b"\x95\x04\x12\xde": ">"}
MAX_MESSAGES = 100_000


@dataclass
class Catalog:
    endian: str
    messages: list[tuple[bytes, bytes]]
    encoding: str

    @classmethod
    def read(cls, data: bytes):
        order = MAGICS[data[:4]]
        if len(data) < 28:
            raise ValueError("Truncated message catalog header.")
        revision, count, ids, values = struct.unpack_from(order + "4I", data, 4)
        if revision != 0:
            raise ValueError("Only revision-0 gettext catalogs are supported.")
        if count > MAX_MESSAGES or max(ids, values) + count * 8 > len(data):
            raise ValueError("Invalid or oversized catalog index.")

        def entry(table, index):
            size, start = struct.unpack_from(order + "2I", data, table + index * 8)
            if start + size >= len(data) or data[start + size] != 0:
                raise ValueError("Invalid gettext string range.")
            return start, size

        rows = []
        payload = 0
        for i in range(count):
            a, n = entry(ids, i)
            b, m = entry(values, i)
            payload += n + m
            if payload > 2 * len(data):
                raise ValueError("Overlapping catalog strings exceed the input budget.")
            key = data[a : a + n]
            if rows and rows[-1][0] >= key:
                raise ValueError("Catalog keys must be unique and sorted.")
            rows.append((key, data[b : b + m]))
        header = rows[0][1].decode("latin-1") if rows and not rows[0][0] else ""
        encoding = HeaderParser().parsestr(header).get_content_charset() or "ascii"
        try:
            codecs.lookup(encoding)
            b"".decode(encoding)
        except (ValueError, LookupError) as exc:
            raise ValueError("Unsupported catalog text encoding.") from exc
        return cls(order, rows, encoding)

    def resources(self):
        for i, (key, value) in enumerate(self.messages):
            if not key or b"\0" in key or b"\0" in value:
                continue
            label = key.rsplit(b"\x04", 1)[-1].decode(self.encoding, "replace")
            text = value.decode(self.encoding, "replace")
            if display_text(label) and (not text or display_text(text)):
                yield {"id": f"message/{i}", "label": label, "value": text, "kind": "Translation"}

    def render(self):
        count = len(self.messages)
        offset = 28 + 16 * count
        tables, strings = bytearray(), bytearray()
        pair = struct.Struct(self.endian + "2I")
        for column in (0, 1):
            for row in self.messages:
                raw = row[column]
                tables.extend(pair.pack(len(raw), offset + len(strings)))
                strings.extend(raw + b"\0")
        header = struct.pack(self.endian + "7I", 0x950412DE, 0, count, 28, 28 + 8 * count, 0, 0)
        return header + tables + strings


def display_text(value):
    return 0 < len(value) <= 2048 and value.isprintable() and not re.search(r"[%{}<>]", value)


def demo():
    entries = {
        "": "Project-Id-Version: Field Notes 1.0\nContent-Type: text/plain; charset=UTF-8\nLanguage: en\n",
        "Add a field note": "Add a field note",
        "Archive": "Archive",
        "Field notes": "Field notes",
        "New observation": "New observation",
        "No sightings recorded": "No sightings recorded",
        "Open notebook": "Open notebook",
        "Save observation": "Save observation",
    }
    return Catalog("<", sorted((k.encode(), v.encode()) for k, v in entries.items()), "utf-8").render()

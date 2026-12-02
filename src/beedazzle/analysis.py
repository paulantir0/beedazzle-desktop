import hashlib
import re
from itertools import chain, islice

from . import shortcuts
from .catalog import MAGICS, Catalog, display_text
from .native import LinuxImage, WindowsImage

ASCII = re.compile(rb"[\x20-\x7e]{4,}")
UTF16 = re.compile(rb"(?:[\x20-\x7e]\x00){4,}")


class Artifact:
    def __init__(self, data):
        self.data = data
        self.native = None
        self.catalog = None
        if data.startswith(b"\x7fELF"):
            self.native = LinuxImage(data)
        elif data.startswith(b"MZ"):
            self.native = WindowsImage(data)
        elif data[:4] in MAGICS:
            self.catalog = Catalog.read(data)

    @property
    def format(self):
        return self.native.kind if self.native else "GNU MO" if self.catalog else "Raw"

    def overview(self):
        return {
            "format": self.format,
            "architecture": self.native.arch if self.native else "—",
            "size": len(self.data),
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "sections": list(self.native.sections()) if self.native else [],
            "dependencies": self.native.dependencies() if self.native else [],
            "details": self.native.detail
            if self.native
            else {"encoding": self.catalog.encoding, "messages": len(self.catalog.messages)}
            if self.catalog
            else {},
        }

    def resources(self):
        if self.native:
            yield from self.native.resources()
        elif self.catalog:
            yield from self.catalog.resources()

    def edit(self, resource_id, value):
        if not display_text(value):
            raise ValueError("Use 1–2048 printable characters. Format tokens and markup are reserved.")
        current = next((r for r in self.resources() if r["id"] == resource_id), None)
        if current is None:
            raise ValueError("No editable resource with that ID in this snapshot.")
        if value == current["value"]:
            raise ValueError("The replacement is identical to the current text.")
        if self.native:
            return self.native.replace(resource_id, value)
        # Each edit starts from the immutable snapshot, including repeated previews.
        cat = Catalog(self.catalog.endian, self.catalog.messages.copy(), self.catalog.encoding)
        index = int(resource_id.split("/")[1])
        key, _ = cat.messages[index]
        cat.messages[index] = (key, value.encode(cat.encoding))
        return cat.render()

    def bindings(self):
        if isinstance(self.native, WindowsImage):
            yield from shortcuts.bindings(self.native)

    def strings(self, encoding):
        if encoding not in ("ascii", "utf-16le"):
            raise ValueError("Choose ascii or utf-16le.")
        pattern = ASCII if encoding == "ascii" else UTF16
        unit = 1 if encoding == "ascii" else 2
        # The UTF-16 pattern permits either alignment. Match lengths refer to the complete run.
        for match in pattern.finditer(self.data):
            start, end = match.span()
            yield {
                "offset": start,
                "length": (end - start) // unit,
                "text": self.data[start : min(end, start + 2048 * unit)].decode(encoding),
            }

    def symbols(self):
        if self.native:
            yield from self.native.symbols()


def page(rows, query="", offset=0, limit=100):
    if offset < 0 or not 1 <= limit <= 250 or len(query) > 2048:
        raise ValueError("Use a nonnegative offset, a limit of 1–250 and a query up to 2048 characters.")
    needle = query.casefold()
    matches = (row for row in rows if not needle or any(needle in str(v).casefold() for v in row.values()))
    result = list(islice(matches, offset, offset + limit + 1))
    return {"items": result[:limit], "next_offset": offset + limit if len(result) > limit else None}


def compare(left, right):
    a, b = left.overview(), right.overview()

    def section_map(report, data):
        result = {}
        for section in report["sections"]:
            name = section["name"]
            start = section["offset"]
            chunk = memoryview(data)[start : start + section["size"]]
            result.setdefault(name, []).append(hashlib.sha256(chunk).hexdigest())
        return result

    old, new = section_map(a, left.data), section_map(b, right.data)
    deps_a, deps_b = set(a["dependencies"]), set(b["dependencies"])

    def text_map(image):
        result = {}
        for item in chain(image.resources(), image.bindings()):
            identity = item["id"]
            if image.catalog:
                index = int(identity.split("/")[1])
                identity = image.catalog.messages[index][0]
            result[identity] = (item["label"], item["value"])
        return result

    changed_text, change_count = [], 0
    if a["format"] == b["format"]:
        old_text, new_text = text_map(left), text_map(right)
        for key in sorted(old_text.keys() | new_text.keys()):
            prev, curr = old_text.get(key), new_text.get(key)
            if prev == curr:
                continue
            change_count += 1
            if len(changed_text) < 50:
                changed_text.append(
                    {
                        "label": (curr or prev)[0],
                        "before": prev[1] if prev else None,
                        "after": curr[1] if curr else None,
                    }
                )
    return {
        "resource_change_count": change_count,
        "resource_changes": changed_text,
        "identical": a["sha256"] == b["sha256"],
        "before_sha256": a["sha256"],
        "after_sha256": b["sha256"],
        "before_format": a["format"],
        "after_format": b["format"],
        "size_delta": b["size"] - a["size"],
        "sections_added": sorted(new.keys() - old.keys()),
        "sections_removed": sorted(old.keys() - new.keys()),
        "sections_changed": sorted(k for k in old.keys() & new.keys() if old[k] != new[k]),
        "dependencies_added": sorted(deps_b - deps_a),
        "dependencies_removed": sorted(deps_a - deps_b),
    }

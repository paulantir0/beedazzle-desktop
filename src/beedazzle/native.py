"""Static PE and ELF readers. The resource editor only rewrites identified text fields."""

import io
import struct
from functools import cached_property

import pefile
from elftools.elf.dynamic import DynamicSection
from elftools.elf.elffile import ELFFile
from elftools.elf.sections import SymbolTableSection

from .catalog import display_text


def overlaps(start, size, other, length):
    return bool(size and length and start < other + length and other < start + size)


class WindowsImage:
    kind = "PE"

    def __init__(self, data):
        self.data = data
        self.pe = pefile.PE(data=data, fast_load=True)
        self.pe.parse_data_directories(
            directories=[
                pefile.DIRECTORY_ENTRY[name]
                for name in (
                    "IMAGE_DIRECTORY_ENTRY_IMPORT",
                    "IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT",
                    "IMAGE_DIRECTORY_ENTRY_EXPORT",
                    "IMAGE_DIRECTORY_ENTRY_RESOURCE",
                )
            ]
        )

    @property
    def arch(self):
        name = pefile.MACHINE_TYPE.get(self.pe.FILE_HEADER.Machine, "Unknown")
        return name.removeprefix("IMAGE_FILE_MACHINE_")

    @property
    def detail(self):
        directories = self.pe.OPTIONAL_HEADER.DATA_DIRECTORY
        cert = directories[4] if len(directories) > 4 else None
        return {"bits": 64 if self.pe.PE_TYPE == 0x20B else 32, "certificate_table": bool(cert and cert.Size)}

    def sections(self):
        for sec in self.pe.sections:
            yield {
                "name": sec.Name.rstrip(b"\0").decode("ascii", "replace"),
                "offset": sec.PointerToRawData,
                "size": sec.SizeOfRawData,
            }

    @cached_property
    def imports(self):
        return getattr(self.pe, "DIRECTORY_ENTRY_IMPORT", []) + getattr(
            self.pe, "DIRECTORY_ENTRY_DELAY_IMPORT", []
        )

    def dependencies(self):
        return sorted({entry.dll.decode("ascii", "replace") for entry in self.imports})

    def symbols(self):
        for lib in self.imports:
            for sym in lib.imports:
                yield {
                    "kind": "Import",
                    "name": sym.name.decode("ascii", "replace") if sym.name else f"ordinal {sym.ordinal}",
                    "library": lib.dll.decode("ascii", "replace"),
                }
        exports = getattr(self.pe, "DIRECTORY_ENTRY_EXPORT", None)
        for sym in exports.symbols if exports else ():
            yield {
                "kind": "Export",
                "name": sym.name.decode("ascii", "replace") if sym.name else f"ordinal {sym.ordinal}",
                "library": "",
            }

    def blocks(self):
        root = getattr(self.pe, "DIRECTORY_ENTRY_RESOURCE", None)
        for typ in root.entries if root else ():
            if typ.id != 6 or not hasattr(typ, "directory"):
                continue
            for block in typ.directory.entries:
                if not block.id or not hasattr(block, "directory"):
                    continue
                for lang in block.directory.entries:
                    if lang.id is None or not hasattr(lang, "data"):
                        continue
                    entry = lang.data.struct
                    section = self.pe.get_section_by_rva(entry.OffsetToData)
                    if (
                        not section
                        or section.Name.rstrip(b"\0") != b".rsrc"
                        or section.Characteristics & 0x20000020
                    ):
                        continue
                    start = self.pe.get_offset_from_rva(entry.OffsetToData)
                    size = entry.Size
                    end = start + size
                    if (
                        size > 256 * 1024
                        or start < max(section.PointerToRawData, self.pe.OPTIONAL_HEADER.SizeOfHeaders)
                        or end > min(len(self.data), section.PointerToRawData + section.SizeOfRawData)
                    ):
                        continue
                    if any(
                        overlaps(start, size, s.PointerToRawData, s.SizeOfRawData)
                        for s in self.pe.sections
                        if s is not section
                    ):
                        continue
                    ptr, fields = start, []
                    for _ in range(16):
                        if ptr + 2 > end:
                            break
                        units = struct.unpack_from("<H", self.data, ptr)[0]
                        ptr += 2
                        if ptr + 2 * units > end:
                            break
                        fields.append(self.data[ptr : ptr + 2 * units])
                        ptr += 2 * units
                    if len(fields) == 16:
                        yield block.id, lang.id, start, ptr, fields

    def resources(self):
        for block, lang, _, _, fields in self.blocks():
            for idx, raw in enumerate(fields):
                value = raw.decode("utf-16le", "replace")
                if display_text(value):
                    number = (block - 1) * 16 + idx
                    yield {
                        "id": f"string/{lang}/{number}",
                        "kind": "Windows string",
                        "label": f"String {number} · language {lang:#06x}",
                        "value": value,
                    }

    def replace(self, resource, value):
        _, lang, number = resource.split("/")
        number = int(number)
        for block, language, start, end, fields in self.blocks():
            if (language, block) != (int(lang), number // 16 + 1):
                continue
            encoded = value.encode("utf-16le")
            if len(encoded) > len(fields[number % 16]):
                raise ValueError("The replacement must fit the existing UTF-16 string.")
            fields[number % 16] = encoded
            body = b"".join(struct.pack("<H", len(field) // 2) + field for field in fields)
            return self.data[:start] + body.ljust(end - start, b"\0") + self.data[end:]
        raise ValueError("Unknown Windows string.")


class LinuxImage:
    kind = "ELF"

    def __init__(self, data):
        self.data = data
        self.elf = ELFFile(io.BytesIO(data))
        if self.elf.num_sections() > 32768 or self.elf.num_segments() > 8192:
            raise ValueError("Oversized ELF index.")

    @property
    def arch(self):
        return self.elf.get_machine_arch()

    @property
    def detail(self):
        return {"bits": self.elf.elfclass, "type": self.elf["e_type"]}

    def sections(self):
        for s in self.elf.iter_sections():
            yield {
                "name": s.name or "(null)",
                "offset": s["sh_offset"],
                "size": 0 if s["sh_type"] == "SHT_NOBITS" else s["sh_size"],
            }

    def dependencies(self):
        return sorted(
            {
                tag.needed
                for s in self.elf.iter_sections()
                if isinstance(s, DynamicSection)
                for tag in s.iter_tags("DT_NEEDED")
            }
        )

    def symbols(self):
        for section in self.elf.iter_sections():
            if not isinstance(section, SymbolTableSection):
                continue
            for symbol in section.iter_symbols():
                if not symbol.name:
                    continue
                kind = "Import" if symbol["st_shndx"] == "SHN_UNDEF" else "Defined"
                yield {"kind": kind, "name": symbol.name, "library": section.name}

    def comments(self):
        sections = list(self.elf.iter_sections())
        for index, s in enumerate(sections):
            if s.name != ".comment" or s["sh_type"] != "SHT_PROGBITS" or s["sh_flags"] & ~0x30:
                continue
            start, size = s["sh_offset"], s["sh_size"]
            header = self.elf.header
            occupied = [
                (0, header.e_ehsize),
                (header.e_phoff, self.elf.num_segments() * header.e_phentsize),
                (header.e_shoff, len(sections) * header.e_shentsize),
            ]
            occupied.extend((p["p_offset"], p["p_filesz"]) for p in self.elf.iter_segments())
            occupied.extend(
                (t["sh_offset"], t["sh_size"])
                for j, t in enumerate(sections)
                if j != index and t["sh_type"] != "SHT_NOBITS"
            )
            if (
                size > 256 * 1024
                or start + size > len(self.data)
                or any(overlaps(start, size, offset, length) for offset, length in occupied)
            ):
                continue
            pos = start
            for field in self.data[start : start + size].split(b"\0")[:-1]:
                value = field.decode("ascii", "replace")
                if field.isascii() and display_text(value):
                    yield pos, value
                pos += len(field) + 1

    def resources(self):
        for offset, text in self.comments():
            yield {"id": f"comment/{offset}", "label": ".comment", "value": text, "kind": "ELF build comment"}

    def replace(self, resource, value):
        for offset, old in self.comments():
            if resource == f"comment/{offset}":
                encoded = value.encode("ascii")
                if len(encoded) > len(old):
                    raise ValueError("The replacement must fit the existing ASCII comment.")
                return self.data[:offset] + encoded.ljust(len(old), b"\0") + self.data[offset + len(old) :]
        raise ValueError("Unknown ELF comment.")

import gzip
import re
import struct
import tempfile
import zlib
from pathlib import Path

from geometry import Rejected, canonical, parse_state


AIR = {"air", "cave_air", "void_air"}
CHUNK = 1024 * 1024
HIGH_BYTES = re.compile(b"[\x80-\xff]")


class Reader:
    def __init__(self, stream):
        self.stream = stream

    def take(self, count):
        if count < 0:
            raise Rejected("negative NBT length")
        data = self.stream.read(count)
        if len(data) != count:
            raise Rejected("truncated NBT")
        return data

    def number(self, layout):
        return struct.unpack(layout, self.take(struct.calcsize(layout)))[0]

    def string(self):
        return self.take(self.number(">H")).decode("utf-8")

    def discard(self, count):
        if count < 0:
            raise Rejected("negative NBT length")
        while count:
            length = min(count, CHUNK)
            self.take(length)
            count -= length

    def skip(self, kind):
        pending = [(kind, 1)]
        scalar_sizes = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}
        while pending:
            current, count = pending.pop()
            if count < 0:
                raise Rejected("negative NBT list length")
            if not count:
                continue
            if current in scalar_sizes:
                self.discard(scalar_sizes[current] * count)
                continue
            if count > 1:
                pending.append((current, count - 1))
            if current in (7, 11, 12):
                size = self.number(">i")
                if size < 0:
                    raise Rejected("negative NBT array length")
                self.discard(size * {7: 1, 11: 4, 12: 8}[current])
            elif current == 8:
                self.discard(self.number(">H"))
            elif current == 9:
                element = self.number(">B")
                length = self.number(">i")
                if length < 0 or (length and element not in range(1, 13)):
                    raise Rejected("invalid NBT list")
                pending.append((element, length))
            elif current == 10:
                child = self.number(">B")
                if child:
                    self.discard(self.number(">H"))
                    pending.extend([(10, 1), (child, 1)])
            else:
                raise Rejected("unknown NBT tag")


def require_kind(actual, expected, name):
    if actual != expected:
        raise Rejected(f"{name} has wrong NBT tag type")


def read_palette(reader, kind):
    require_kind(kind, 10, "Palette")
    palette = {}
    states = set()
    while True:
        child = reader.number(">B")
        if not child:
            return palette
        state = reader.string()
        require_kind(child, 3, "palette index")
        index = reader.number(">i")
        if index < 0 or index in palette or state in states:
            raise Rejected("negative or duplicate palette index/state")
        palette[index] = state
        states.add(state)


def read_blocks(reader, kind, data_file):
    require_kind(kind, 10, "Blocks")
    values = {}
    while True:
        child = reader.number(">B")
        if not child:
            if "Palette" not in values or "Data" not in values:
                raise Rejected("missing Blocks.Palette or Blocks.Data")
            return values
        name = reader.string()
        if name in values:
            raise Rejected(f"duplicate Blocks.{name}")
        if name == "Palette":
            values[name] = read_palette(reader, child)
        elif name == "Data":
            require_kind(child, 7, "Data")
            count = reader.number(">i")
            if count < 0:
                raise Rejected("negative block data length")
            values[name] = count
            while count:
                length = min(count, CHUNK)
                data_file.write(reader.take(length))
                count -= length
        else:
            reader.skip(child)


def read_schematic_fields(reader, data_file, allow_wrapper):
    values = {}
    types = {"Version": 3, "DataVersion": 3, "Width": 2, "Height": 2, "Length": 2}
    while True:
        child = reader.number(">B")
        if not child:
            return values.get("Schematic", values)
        name = reader.string()
        if name in values:
            raise Rejected(f"duplicate {name}")
        if name == "Schematic" and allow_wrapper:
            require_kind(child, 10, name)
            values[name] = read_schematic_fields(reader, data_file, False)
        elif name in types:
            require_kind(child, types[name], name)
            values[name] = reader.number(">H" if child == 2 else ">i")
        elif name == "Blocks":
            values[name] = read_blocks(reader, child, data_file)
        else:
            reader.skip(child)


def validated_state(text, catalog, defaults):
    name, properties = parse_state(text)
    if name not in catalog:
        raise Rejected(f"unknown block ID: {name}")
    if text.count("[") > 1 or text.count("]") != text.count("["):
        raise Rejected("malformed block-state brackets")
    if "[" in text:
        parts = text.split("[", 1)[1][:-1].split(",")
        keys = [part.split("=", 1)[0].strip() for part in parts if part.strip()]
        if len(keys) != len(set(keys)):
            raise Rejected("duplicate block-state property")
    allowed = catalog[name]["properties"]
    for key, value in properties.items():
        if key not in allowed or value not in allowed[key]:
            raise Rejected(f"invalid state {name}[{key}={value}]")
    return canonical(text, defaults)


def decode_blocks(data_file, dimensions, palette, box):
    width, height, length = dimensions
    cells = width * height * length
    if not cells:
        raise Rejected("zero schematic dimension")
    air_indices = [index for index, state in palette.items() if state.split("[")[0] in AIR]
    short_air = bytes(index for index in air_indices if index < 128)
    long_air = []
    for index in air_indices:
        if index < 128:
            continue
        encoded = bytearray()
        remaining = index
        while remaining >= 128:
            encoded.append((remaining & 127) | 128)
            remaining >>= 7
        encoded.append(remaining)
        pattern = bytes(encoded) * (CHUNK // len(encoded) + 1)
        long_air.append((bytes(encoded), pattern))
    nonair_pattern = re.compile(b"[^" + re.escape(short_air) + b"]") if short_air else None
    output = {}
    position = 0
    value = 0
    shift = 0
    maximum = box[0] * box[1] * box[2]

    def add(index, cell):
        if index not in palette:
            raise Rejected("undefined palette index")
        state = palette[index]
        if state.split("[")[0] in AIR:
            return
        layer, rest = divmod(cell, width * length)
        depth, column = divmod(rest, width)
        output[(column, layer, depth)] = state
        if len(output) > maximum:
            raise Rejected("non-air block count exceeds bounding box volume")

    data_file.seek(0)
    while chunk := data_file.read(CHUNK):
        prefix = 0
        while shift and prefix < len(chunk):
            byte = chunk[prefix]
            prefix += 1
            value |= (byte & 127) << shift
            if byte & 128:
                shift += 7
                if shift >= 35:
                    raise Rejected("varint too long")
            else:
                if value > 2147483647:
                    raise Rejected("palette varint exceeds signed int range")
                add(value, position)
                position += 1
                value = 0
                shift = 0
        chunk = chunk[prefix:]
        matched_air = next((encoded for encoded, pattern in long_air
                            if not shift and chunk == pattern[:len(chunk)]), None)
        if matched_air is not None:
            count, remainder = divmod(len(chunk), len(matched_air))
            position += count
            for byte in matched_air[:remainder]:
                value |= (byte & 127) << shift
                shift += 7
        elif not shift and short_air and not chunk.translate(None, short_air):
            position += len(chunk)
        elif not shift and not HIGH_BYTES.search(chunk):
            if nonair_pattern is None:
                for offset, index in enumerate(chunk):
                    add(index, position + offset)
            else:
                for match in nonair_pattern.finditer(chunk):
                    add(chunk[match.start()], position + match.start())
            position += len(chunk)
        else:
            for byte in chunk:
                value |= (byte & 127) << shift
                if byte & 128:
                    shift += 7
                    if shift >= 35:
                        raise Rejected("varint too long")
                else:
                    if value > 2147483647:
                        raise Rejected("palette varint exceeds signed int range")
                    add(value, position)
                    position += 1
                    value = 0
                    shift = 0
        if position > cells:
            raise Rejected("too many block data entries")
    if shift or position != cells:
        raise Rejected(f"block data length mismatch: {position}, expected {cells}")
    return output


def load_schematic(path: Path, defaults, catalog, box):
    if path.is_symlink() or not path.is_file():
        raise Rejected("missing or non-regular schematic file")
    try:
        with tempfile.TemporaryFile() as data_file, gzip.open(path, "rb") as stream:
            reader = Reader(stream)
            require_kind(reader.number(">B"), 10, "root")
            reader.string()
            fields = read_schematic_fields(reader, data_file, True)
            if reader.stream.read(1):
                raise Rejected("trailing NBT data")
            if fields.get("Version") != 3:
                raise Rejected("Version must be 3")
            if fields.get("DataVersion") != 4325:
                raise Rejected("DataVersion must be 4325")
            try:
                dimensions = tuple(fields[name] for name in ("Width", "Height", "Length"))
                source_palette = fields["Blocks"]["Palette"]
            except KeyError as error:
                raise Rejected(f"missing required tag: {error}") from None
            palette = {index: validated_state(state, catalog, defaults)
                       for index, state in source_palette.items()}
            return decode_blocks(data_file, dimensions, palette, box)
    except (gzip.BadGzipFile, EOFError, UnicodeError, struct.error, zlib.error) as error:
        raise Rejected(f"invalid gzip/NBT: {type(error).__name__}") from None

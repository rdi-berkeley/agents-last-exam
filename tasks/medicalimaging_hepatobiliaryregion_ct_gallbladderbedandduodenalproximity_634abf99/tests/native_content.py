import gzip
import math
from pathlib import Path
import re
import zipfile
import zlib


class InvalidNativeContent(ValueError):
    pass


def open_zip_member(bundle, member):
    try:
        return bundle.open(member)
    except zipfile.BadZipFile as error:
        raise InvalidNativeContent(str(error)) from error


def read_zip_member(stream, size=-1):
    try:
        return stream.read(size)
    except (zipfile.BadZipFile, EOFError, zlib.error) as error:
        raise InvalidNativeContent(str(error)) from error


def check_nrrd(path):
    with Path(path).open("rb") as stream:
        magic = stream.readline(64).rstrip(b"\r\n")
        if not re.fullmatch(rb"NRRD[0-9]{4}", magic):
            raise InvalidNativeContent(f"{path}: invalid NRRD magic")
        if magic not in (b"NRRD0001", b"NRRD0002", b"NRRD0003", b"NRRD0004", b"NRRD0005"):
            return
        fields = {}
        remaining = 1024 * 1024
        while remaining > 0:
            line = stream.readline(remaining)
            remaining -= len(line)
            if not line:
                if b"data file" in fields or b"datafile" in fields:
                    return
                raise InvalidNativeContent(f"{path}: truncated NRRD header")
            if not line.strip():
                break
            if line.startswith(b"#") or b":=" in line:
                continue
            key, separator, value = line.partition(b":")
            if separator:
                fields[key.strip().lower()] = value.strip().lower()
        else:
            return
        if not {b"type", b"dimension", b"sizes", b"encoding"}.issubset(fields):
            raise InvalidNativeContent(f"{path}: missing required NRRD fields")
        try:
            dimension = int(fields[b"dimension"])
            sizes = [int(value) for value in fields[b"sizes"].split()]
        except ValueError as error:
            raise InvalidNativeContent(f"{path}: invalid NRRD dimensions") from error
        if dimension < 1 or len(sizes) != dimension or any(value < 1 for value in sizes):
            raise InvalidNativeContent(f"{path}: invalid NRRD sizes")
        if any(key in fields for key in (b"data file", b"datafile", b"line skip", b"lineskip", b"byte skip", b"byteskip")):
            return
        widths = {
            b"signed char": 1, b"int8": 1, b"int8_t": 1, b"char": 1,
            b"uchar": 1, b"unsigned char": 1, b"uint8": 1, b"uint8_t": 1,
            b"short": 2, b"short int": 2, b"signed short": 2, b"signed short int": 2, b"int16": 2, b"int16_t": 2,
            b"ushort": 2, b"unsigned short": 2, b"unsigned short int": 2, b"uint16": 2, b"uint16_t": 2,
            b"int": 4, b"signed int": 4, b"int32": 4, b"int32_t": 4,
            b"uint": 4, b"unsigned int": 4, b"uint32": 4, b"uint32_t": 4,
            b"longlong": 8, b"long long": 8, b"long long int": 8, b"signed long long": 8, b"signed long long int": 8, b"int64": 8, b"int64_t": 8,
            b"ulonglong": 8, b"unsigned long long": 8, b"unsigned long long int": 8, b"uint64": 8, b"uint64_t": 8,
            b"float": 4, b"double": 8,
        }
        width = widths.get(fields[b"type"])
        encoding = fields[b"encoding"]
        if width is None or encoding not in (b"raw", b"gzip", b"gz"):
            return
        expected = math.prod(sizes) * width
        if encoding == b"raw":
            start = stream.tell()
            available = stream.seek(0, 2) - start
        else:
            available = 0
            try:
                with gzip.GzipFile(fileobj=stream) as payload:
                    while chunk := payload.read(1024 * 1024):
                        available += len(chunk)
            except (gzip.BadGzipFile, EOFError, zlib.error) as error:
                raise InvalidNativeContent(f"{path}: damaged gzip payload: {error}") from error
        if available < expected:
            raise InvalidNativeContent(f"{path}: truncated NRRD payload ({available} < {expected} bytes)")

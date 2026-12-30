import gzip
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zlib


def embedded_nrrd(path):
    with Path(path).open("rb") as stream:
        if not stream.readline().rstrip().startswith(b"NRRD000"):
            return False
        fields = {}
        for line in stream:
            if line in (b"\n", b"\r\n"):
                break
            if line.startswith(b"#") or b":=" in line:
                continue
            key, separator, value = line.partition(b":")
            if separator:
                fields[key.strip().lower()] = value.strip().lower()
        else:
            return False
        if any(key in fields for key in (b"data file", b"datafile")):
            return False
        encoding = fields.get(b"encoding")
        if encoding not in (b"gzip", b"gz", b"raw"):
            return True
        if fields.get(b"line skip", b"0") != b"0" or fields.get(b"byte skip", b"0") != b"0":
            return True
        size = 0
        try:
            payload = gzip.GzipFile(fileobj=stream) if encoding in (b"gzip", b"gz") else stream
            while chunk := payload.read(1024 * 1024):
                size += len(chunk)
        except (gzip.BadGzipFile, EOFError, zlib.error) as error:
            raise ValueError(f"Corrupt NRRD compressed payload: {error}") from error
        if not size:
            return False
        widths = {b"uchar": 1, b"unsigned char": 1, b"uint8": 1, b"uint8_t": 1,
                  b"short": 2, b"short int": 2, b"signed short": 2, b"signed short int": 2,
                  b"int16": 2, b"int16_t": 2, b"ushort": 2, b"unsigned short": 2,
                  b"unsigned short int": 2, b"uint16": 2, b"uint16_t": 2}
        width = widths.get(fields.get(b"type"))
        if width and b"sizes" in fields:
            sizes = [int(value) for value in fields[b"sizes"].split()]
            expected = width
            for length in sizes:
                if length <= 0:
                    return False
                expected *= length
            if size < expected:
                return False
        return True


def polydata_xml(path):
    content = Path(path).read_bytes()
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        opening = next((match for match in re.finditer(rb"<!--.*?-->|<AppendedData\b[^>]*>", content, re.DOTALL)
                        if not match.group().startswith(b"<!--")), None)
        if opening is None:
            raise
        element = ET.fromstring(opening.group()[:-1] + b"/>")
        if element.get("encoding", "base64") != "raw":
            raise
        end = content.rfind(b"</AppendedData>")
        if end < opening.end() or not content[opening.end():end].lstrip().startswith(b"_"):
            return False
        root = ET.fromstring(content[:opening.end()] + b"_" + content[end:])
    return root.tag == "VTKFile" and root.get("type") == "PolyData" and root.find("PolyData") is not None

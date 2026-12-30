import gzip
import math
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path


def probe_storage(directories):
    for directory in dict.fromkeys(map(str, directories)):
        with tempfile.TemporaryDirectory(prefix="native-probe-", dir=directory) as temporary:
            probe = Path(temporary) / "probe"
            probe.write_bytes(b"native storage probe")
            if probe.read_bytes() != b"native storage probe":
                raise OSError(f"Native temporary storage readback differs: {directory}")


def nrrd_defect(stream):
    signature = stream.readline(65536)
    if not signature.startswith(b"NRRD"):
        return "Missing NRRD signature"
    header = {}
    consumed = len(signature)
    while consumed < 65536:
        line = stream.readline(65536 - consumed)
        consumed += len(line)
        if not line:
            return "Truncated NRRD header"
        if line in (b"\n", b"\r\n"):
            break
        if line.startswith(b"#") or b":=" in line:
            continue
        if b":" in line:
            name, value = line.split(b":", 1)
            header[name.strip().lower()] = value.strip().lower()
    else:
        return None
    if not {b"type", b"dimension", b"sizes", b"encoding"}.issubset(header):
        return "Missing mandatory NRRD header fields"
    if any(name in header for name in (b"data file", b"datafile", b"byte skip", b"byteskip", b"line skip", b"lineskip")):
        return None
    try:
        sizes = [int(value) for value in header[b"sizes"].split()]
        dimension = int(header[b"dimension"])
    except ValueError:
        return "Noninteger NRRD dimensions"
    if dimension < 1 or len(sizes) != dimension or any(size < 1 for size in sizes):
        return "Invalid NRRD dimensions"
    widths = {b"char": 1, b"signed char": 1, b"int8": 1, b"int8_t": 1,
              b"uchar": 1, b"unsigned char": 1, b"uint8": 1, b"uint8_t": 1,
              b"short": 2, b"short int": 2, b"signed short": 2, b"signed short int": 2,
              b"int16": 2, b"int16_t": 2, b"ushort": 2, b"unsigned short": 2,
              b"unsigned short int": 2, b"uint16": 2, b"uint16_t": 2,
              b"int": 4, b"signed int": 4, b"int32": 4, b"int32_t": 4,
              b"uint": 4, b"unsigned int": 4, b"uint32": 4, b"uint32_t": 4,
              b"float": 4, b"double": 8, b"longlong": 8, b"long long": 8,
              b"int64": 8, b"int64_t": 8, b"ulonglong": 8, b"unsigned long long": 8,
              b"uint64": 8, b"uint64_t": 8}
    width = widths.get(header[b"type"])
    encoding = header[b"encoding"]
    if width is None or encoding not in (b"raw", b"gzip", b"gz"):
        return None
    expected = math.prod(sizes) * width
    payload = gzip.GzipFile(fileobj=stream) if encoding != b"raw" else stream
    observed = 0
    try:
        while observed <= expected:
            block = payload.read(min(1024 * 1024, expected + 1 - observed))
            if not block:
                break
            observed += len(block)
    except (gzip.BadGzipFile, EOFError, zlib.error) as error:
        return f"Damaged NRRD gzip payload: {error}"
    finally:
        if payload is not stream:
            payload.close()
    return "Truncated NRRD voxel payload" if observed < expected else None


def confirmed_defect(path):
    path = Path(path)
    if path.suffix.lower() == ".nrrd":
        with path.open("rb") as stream:
            return nrrd_defect(stream)
    if path.suffix.lower() == ".mrb":
        try:
            with zipfile.ZipFile(path) as archive:
                scenes = [name for name in archive.namelist() if name.lower().endswith(".mrml")]
                if len(scenes) != 1:
                    return "MRB needs exactly one native scene"
                ET.fromstring(archive.read(scenes[0]))
        except (zipfile.BadZipFile, ET.ParseError, EOFError) as error:
            return f"Damaged MRB container or scene XML: {error}"
    return None


def candidate_load(loader, path, storage_directories=()):
    probe_storage(storage_directories)
    try:
        loaded = loader(str(path))
    except RuntimeError:
        probe_storage(storage_directories)
        defect = confirmed_defect(path)
        if defect is not None:
            print(f"Confirmed native candidate defect in {path}: {defect}", flush=True)
            return None
        raise
    if loaded is None or loaded is False:
        probe_storage(storage_directories)
        defect = confirmed_defect(path)
        if defect is not None:
            print(f"Confirmed native candidate defect in {path}: {defect}", flush=True)
            return None
        raise RuntimeError(f"Native reader returned no result without confirmed candidate damage: {path}")
    return loaded

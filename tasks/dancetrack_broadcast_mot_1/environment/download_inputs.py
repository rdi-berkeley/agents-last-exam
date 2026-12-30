#!/usr/bin/env python3
"""Fetch only the selected DanceTrack images and seqinfo through HTTP ranges."""

import argparse
import io
from pathlib import Path
import re
import struct
import time
import urllib.request
import zipfile
import zlib


URL = "https://huggingface.co/datasets/noahcao/dancetrack/resolve/main/val.zip"
SEQUENCES = {
    "dancetrack0004": 1203,
    "dancetrack0025": 803,
    "dancetrack0041": 1003,
    "dancetrack0047": 1203,
    "dancetrack0073": 703,
}


class HttpFile(io.RawIOBase):
    def __init__(self, url):
        self.pos = 0
        self.transferred = 0
        self.url = url + "?download=true&range_request=" + str(time.time_ns())
        request = urllib.request.Request(self.url, headers={"Range": "bytes=0-0"})
        with urllib.request.urlopen(request, timeout=90) as response:
            match = re.fullmatch(r"bytes 0-0/(\d+)", response.headers.get("Content-Range", ""))
            if response.status != 206 or not match or len(response.read(2)) != 1:
                raise OSError("Mirror does not honor exact HTTP ranges; refusing full archive")
            self.length = int(match.group(1))
            self.url = response.url
        self.transferred = 1

    def seekable(self):
        return True

    def readable(self):
        return True

    def seek(self, offset, whence=0):
        self.pos = (offset, self.pos + offset, self.length + offset)[whence]
        if self.pos < 0:
            raise ValueError("Negative seek")
        return self.pos

    def tell(self):
        return self.pos

    def read(self, size=-1):
        if size < 0:
            size = self.length - self.pos
        size = min(size, self.length - self.pos)
        if size <= 0:
            return b""
        start = self.pos
        end = start + size - 1
        request = urllib.request.Request(self.url, headers={"Range": f"bytes={start}-{end}"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=90) as response:
                    expected = f"bytes {start}-{end}/{self.length}"
                    if response.status != 206 or response.headers.get("Content-Range") != expected:
                        raise OSError("Mirror returned a non-exact range; refusing response")
                    content = response.read(size + 1)
                    if len(content) != size:
                        raise OSError("Short or oversized HTTP range")
                self.pos += size
                self.transferred += size
                return content
            except OSError:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)


def selected_entries(archive):
    wanted = {}
    for sequence, length in SEQUENCES.items():
        wanted[f"val/{sequence}/seqinfo.ini"] = None
        for frame in range(1, length + 1):
            wanted[f"val/{sequence}/img1/{frame:08d}.jpg"] = None
    for entry in archive.infolist():
        if entry.filename in wanted:
            if wanted[entry.filename] is not None:
                raise ValueError(f"Duplicate archive member: {entry.filename}")
            wanted[entry.filename] = entry
    missing = [name for name, entry in wanted.items() if entry is None]
    if missing:
        raise ValueError(f"Mirror is missing required input members: {missing[:3]}")
    return wanted


def selected_runs(archive, wanted):
    entries = sorted(archive.infolist(), key=lambda entry: entry.header_offset)
    runs = []
    for position, entry in enumerate(entries):
        if entry.filename not in wanted:
            continue
        boundary = entries[position + 1].header_offset if position + 1 < len(entries) else archive.start_dir
        if boundary <= entry.header_offset:
            raise ValueError("Invalid or overlapping ZIP members")
        if runs and runs[-1][1] == entry.header_offset:
            runs[-1][1] = boundary
            runs[-1][2].append(entry)
        else:
            runs.append([entry.header_offset, boundary, [entry]])
    return runs


def extract_entry(blob, offset, entry):
    header = struct.unpack("<IHHHHHIIIHH", blob[offset:offset + 30])
    signature, _, flags, method, _, _, _, _, _, name_size, extra_size = header
    if signature != 0x04034B50 or flags & 1 or method not in (0, 8):
        raise ValueError(f"Unsupported ZIP member: {entry.filename}")
    name = blob[offset + 30:offset + 30 + name_size].decode("utf-8")
    if name != entry.filename:
        raise ValueError("Local header disagrees with ZIP index")
    start = offset + 30 + name_size + extra_size
    raw = blob[start:start + entry.compress_size]
    content = zlib.decompress(raw, -15) if method == 8 else raw
    if len(content) != entry.file_size or zlib.crc32(content) != entry.CRC:
        raise ValueError(f"Corrupt member: {entry.filename}")
    return content


def open_index(remote):
    remote.seek(-22, 2)
    footer = remote.read(22)
    if len(footer) != 22 or footer[:4] != b"PK\x05\x06" or footer[-2:] != b"\x00\x00":
        raise ValueError("Unsupported ZIP footer; refusing speculative reads into member payloads")
    return zipfile.ZipFile(remote)


def download(destination):
    remote = HttpFile(URL)
    with open_index(remote) as archive:
        wanted = selected_entries(archive)
        runs = selected_runs(archive, wanted)
        for start, end, entries in runs:
            remote.seek(start)
            blob = remote.read(end - start)
            for entry in entries:
                content = extract_entry(blob, entry.header_offset - start, entry)
                target = Path(destination) / entry.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            print(f"Downloaded {len(entries)} input files ({len(blob) / 1e6:.1f} MB)", flush=True)
    print(f"Staged {len(wanted)} files; transferred {remote.transferred} bytes", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="data")
    arguments = parser.parse_args()
    download(arguments.out)

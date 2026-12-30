import bz2
import io
from pathlib import Path
import warnings
import zlib


def compressed_complete(stream, encoding):
    decoder = (zlib.decompressobj(zlib.MAX_WBITS | 16) if encoding in {'gzip', 'gz'}
               else bz2.BZ2Decompressor())
    while chunk := stream.read(1024 * 1024):
        while True:
            try:
                decoder.decompress(chunk, 1024 * 1024)
            except (zlib.error, OSError, EOFError):
                return False
            if decoder.eof:
                return True
            if encoding in {'gzip', 'gz'}:
                chunk = decoder.unconsumed_tail
                if not chunk:
                    break
            else:
                if decoder.needs_input:
                    break
                chunk = b''
    return False


def segmentation_file_valid(filename):
    import nrrd

    with Path(filename).open('rb') as stream:
        try:
            header = nrrd.read_header(stream)
            if not all(key in header for key in ('dimension', 'sizes', 'type', 'encoding')):
                return False
            if (header['dimension'] != len(header['sizes']) or header['dimension'] <= 0
                    or any(size <= 0 for size in header['sizes'])):
                return False
            if 'data file' in header or 'datafile' in header:
                return False
            encoding = header['encoding']
            offset = stream.tell()
            if encoding in {'gzip', 'gz', 'bzip2', 'bz2'}:
                line_skip = header.get('lineskip', header.get('line skip', 0))
                byte_skip = header.get('byteskip', header.get('byte skip', 0))
                if line_skip < 0 or byte_skip < -1:
                    return False
                for _ in range(line_skip):
                    stream.readline()
                if byte_skip > 0:
                    stream.seek(byte_skip, io.SEEK_CUR)
                if not compressed_complete(stream, encoding):
                    return False
                stream.seek(offset)
            with warnings.catch_warnings():
                warnings.simplefilter('error', DeprecationWarning)
                if encoding == 'hex':
                    data = bytes.fromhex(stream.read().decode('ascii'))
                    nrrd.read_data(dict(header, encoding='raw'), io.BytesIO(data))
                else:
                    nrrd.read_data(header, stream)
        except (nrrd.NRRDError, ValueError, KeyError, StopIteration, EOFError,
                zlib.error, DeprecationWarning):
            return False
    return True


def load(function, filename):
    result = function(str(filename))
    if result is None or result is False:
        raise RuntimeError(f'Native loader returned no result for {filename}')
    return result

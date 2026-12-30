import bz2
import gzip
import math
import re
import zlib


class InvalidNrrd(ValueError):
    pass


TYPE_WIDTHS = {
    alias: width
    for width, aliases in (
        (1, ('signed char', 'int8', 'int8_t', 'uchar', 'unsigned char', 'uint8', 'uint8_t')),
        (2, ('short', 'short int', 'signed short', 'signed short int', 'int16', 'int16_t',
             'ushort', 'unsigned short', 'unsigned short int', 'uint16', 'uint16_t')),
        (4, ('int', 'signed int', 'int32', 'int32_t', 'uint', 'unsigned int', 'uint32', 'uint32_t', 'float')),
        (8, ('longlong', 'long long', 'long long int', 'signed long long', 'signed long long int',
             'int64', 'int64_t', 'ulonglong', 'unsigned long long', 'unsigned long long int',
             'uint64', 'uint64_t', 'double')),
    ) for alias in aliases
}
ENCODINGS = {'raw': 'raw', 'gzip': 'gzip', 'gz': 'gzip', 'bzip2': 'bzip2', 'bz2': 'bzip2',
             'ascii': 'ascii', 'text': 'ascii', 'txt': 'ascii', 'hex': 'hex'}
CHUNK = 1024 * 1024


def integer(text, field):
    if re.fullmatch(r'[+-]?[0-9]+', text) is None:
        raise InvalidNrrd('Invalid integer field: ' + field)
    return int(text)


def optional_geometry(fields, dimension):
    space_dimension = None
    if 'space dimension' in fields:
        space_dimension = integer(fields['space dimension'], 'space dimension')
        if space_dimension <= 0:
            raise InvalidNrrd('Invalid space dimension')
    try:
        for name in ('min', 'max', 'old min', 'old max', 'oldmin', 'oldmax',
                     'spacings', 'thicknesses', 'axis mins', 'axis maxs', 'axismins', 'axismaxs'):
            if name in fields:
                for value in fields[name].split():
                    float(value)
        for name in ('space origin', 'space directions', 'measurement frame'):
            if name not in fields:
                continue
            tokens = re.findall(r'\([^()]*\)|none', fields[name], flags=re.IGNORECASE)
            if re.sub(r'\s+', '', ''.join(tokens)) != re.sub(r'\s+', '', fields[name]):
                raise InvalidNrrd('Invalid spatial vector field: ' + name)
            if not tokens or name == 'space origin' and (len(tokens) != 1 or tokens[0].lower() == 'none'):
                raise InvalidNrrd('Invalid space origin')
            if name == 'space directions' and len(tokens) != dimension:
                raise InvalidNrrd('Space directions differ from dimension')
            for token in tokens:
                if token.lower() == 'none':
                    continue
                vector = [float(value) for value in token[1:-1].split(',')]
                if space_dimension is None:
                    space_dimension = len(vector)
                if len(vector) != space_dimension:
                    raise InvalidNrrd('Inconsistent spatial vector dimensions')
    except ValueError as error:
        raise InvalidNrrd('Invalid numeric geometry: ' + str(error)) from error


def header(stream):
    signature = stream.readline()
    if re.fullmatch(rb'NRRD000[1-5]\r?\n', signature) is None:
        raise InvalidNrrd('Invalid NRRD signature: ' + repr(signature[:16]))
    fields = {}
    while True:
        line = stream.readline()
        if not line or line in (b'\n', b'\r\n'):
            break
        if line.startswith(b'#'):
            continue
        try:
            text = line.decode('utf-8').rstrip('\r\n')
        except UnicodeDecodeError as error:
            raise InvalidNrrd('Invalid header text') from error
        if ':=' in text:
            continue
        if ':' not in text:
            raise InvalidNrrd('Header line has no field separator')
        name, value = text.split(':', 1)
        name = name.strip().lower()
        name = {'datafile': 'data file', 'lineskip': 'line skip', 'byteskip': 'byte skip'}.get(name, name)
        if name in fields:
            raise InvalidNrrd('Duplicate header field: ' + name)
        fields[name] = value.strip()
        if name == 'data file' and value.strip().startswith('LIST'):
            fields['data file list'] = []
            for line in stream:
                if line.strip():
                    try:
                        fields['data file list'].append(line.decode('utf-8').strip())
                    except UnicodeDecodeError as error:
                        raise InvalidNrrd('Invalid detached filename text') from error
            break
    missing = {'type', 'dimension', 'sizes', 'encoding'} - fields.keys()
    if missing:
        raise InvalidNrrd('Missing required fields: ' + ', '.join(sorted(missing)))
    dimension = integer(fields['dimension'], 'dimension')
    sizes = [integer(value, 'sizes') for value in fields['sizes'].split()]
    if dimension <= 0 or len(sizes) != dimension or any(size <= 0 for size in sizes):
        raise InvalidNrrd('Invalid dimension or sizes')
    data_type = fields['type'].lower()
    if data_type == 'block':
        width = integer(fields.get('block size', ''), 'block size')
        if width <= 0:
            raise InvalidNrrd('Invalid block size')
    elif data_type in TYPE_WIDTHS:
        width = TYPE_WIDTHS[data_type]
    else:
        raise InvalidNrrd('Invalid NRRD type')
    encoding = ENCODINGS.get(fields['encoding'].lower())
    if encoding is None:
        raise InvalidNrrd('Invalid NRRD encoding')
    if 'endian' in fields and fields['endian'] not in ('little', 'big'):
        raise InvalidNrrd('Invalid endian field')
    if width > 1 and data_type != 'block' and encoding != 'ascii' and fields.get('endian') not in ('little', 'big'):
        raise InvalidNrrd('Missing or invalid endian field')
    for name in ('spacings', 'thicknesses', 'axis mins', 'axis maxs', 'axismins', 'axismaxs',
                 'centers', 'centerings', 'kinds'):
        if name in fields and len(fields[name].split()) != dimension:
            raise InvalidNrrd('Axis field length differs from dimension: ' + name)
    optional_geometry(fields, dimension)
    return fields, sizes, width, encoding


def decoded_chunks(stream, encoding):
    if encoding == 'gzip':
        try:
            with gzip.GzipFile(fileobj=stream) as decoded:
                while chunk := decoded.read(CHUNK):
                    yield chunk
        except (gzip.BadGzipFile, EOFError, zlib.error) as error:
            raise InvalidNrrd('Corrupt or truncated gzip payload: ' + str(error)) from error
        return
    if encoding != 'bzip2':
        while chunk := stream.read(CHUNK):
            yield chunk
        return
    decoder = None
    while chunk := stream.read(CHUNK):
        while chunk or decoder is not None:
            if decoder is None:
                decoder = bz2.BZ2Decompressor()
            try:
                decoded = decoder.decompress(chunk, CHUNK)
            except (OSError, EOFError) as error:
                raise InvalidNrrd('Corrupt ' + encoding + ' payload: ' + str(error)) from error
            yield decoded
            if decoder.eof:
                chunk = decoder.unused_data
                decoder = None
                if not chunk:
                    break
            else:
                chunk = b''
                if decoder.needs_input:
                    break
    if decoder is not None:
        raise InvalidNrrd('Truncated ' + encoding + ' payload')


def payload(stream, fields, count, width, encoding):
    line_skip = integer(fields.get('line skip', '0'), 'line skip')
    byte_skip = integer(fields.get('byte skip', '0'), 'byte skip')
    if line_skip < 0 or byte_skip < -1 or byte_skip == -1 and encoding != 'raw':
        raise InvalidNrrd('Invalid line/byte skip')
    for unused in range(0 if byte_skip == -1 else line_skip):
        if not stream.readline():
            raise InvalidNrrd('Truncated skipped lines')
    remaining_skip = max(byte_skip, 0)
    observed = 0
    pending = b''
    for chunk in decoded_chunks(stream, encoding):
        skipped = min(len(chunk), remaining_skip)
        remaining_skip -= skipped
        chunk = chunk[skipped:]
        if encoding == 'ascii':
            tokens = (pending + chunk).split()
            pending = tokens.pop() if tokens and chunk and not chunk[-1:].isspace() else b''
            for token in tokens:
                try:
                    float(token)
                except ValueError as error:
                    raise InvalidNrrd('Invalid ASCII sample') from error
            observed += len(tokens)
        elif encoding == 'hex':
            digits = b''.join(chunk.split())
            if re.fullmatch(rb'[0-9a-fA-F]*', digits) is None:
                raise InvalidNrrd('Invalid hex payload')
            observed += len(digits)
        else:
            observed += len(chunk)
    if pending:
        try:
            float(pending)
        except ValueError as error:
            raise InvalidNrrd('Invalid ASCII sample') from error
        observed += 1
    expected = count if encoding == 'ascii' else count * width * (2 if encoding == 'hex' else 1)
    if remaining_skip or observed < expected or encoding == 'hex' and observed % 2:
        raise InvalidNrrd(f'Truncated payload: expected {expected}, found {observed}')


def inspect_stream(stream, resolve=None):
    try:
        fields, sizes, width, encoding = header(stream)
        count = math.prod(sizes)
        if 'data file' not in fields:
            payload(stream, fields, count, width, encoding)
        elif resolve is None:
            raise InvalidNrrd('Standalone NRRD refers to an external payload')
        else:
            specification = fields['data file']
            if specification.startswith('LIST'):
                parts = specification.split()
                subdimension = integer(parts[1], 'data file subdimension') if len(parts) == 2 else len(sizes) - 1
                names = fields['data file list']
            elif '%' in specification:
                parts = specification.rsplit(None, 4)
                if len(parts) not in (4, 5):
                    raise InvalidNrrd('Invalid data file sequence')
                template = parts[0]
                first, last, step = [integer(value, 'data file sequence') for value in parts[1:4]]
                subdimension = integer(parts[4], 'data file subdimension') if len(parts) == 5 else len(sizes) - 1
                if step == 0 or (last - first) * step < 0:
                    raise InvalidNrrd('Invalid data file sequence step')
                try:
                    names = [template % index for index in range(first, last + (1 if step > 0 else -1), step)]
                except (ValueError, TypeError) as error:
                    raise InvalidNrrd('Invalid data file sequence format') from error
            else:
                subdimension, names = len(sizes), [specification]
            if not 0 <= subdimension <= len(sizes) or len(names) != math.prod(sizes[subdimension:]):
                raise InvalidNrrd('Detached payload count differs from sizes')
            for name in names:
                with resolve(name) as external:
                    payload(external, fields, math.prod(sizes[:subdimension]), width, encoding)
        return True, 'NRRD required fields, dimensions and payload integrity verified'
    except InvalidNrrd as error:
        return False, 'Confirmed malformed NRRD: ' + str(error)

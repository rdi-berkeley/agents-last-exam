import io
from pathlib import PurePosixPath
import re
import stat
import zlib

import nrrd


class NativeCandidateError(ValueError):
    pass


def bundle_payload_member(filename, header_member, members):
    if not filename or filename.startswith('/') or '\\' in filename or ':' in filename or '\x00' in filename:
        raise NativeCandidateError('Native payload must use an internal relative path')
    parts = list(PurePosixPath(header_member).parent.parts)
    for part in filename.split('/'):
        if part == '..':
            if not parts:
                raise NativeCandidateError('Native payload escapes the bundle')
            parts.pop()
        elif part not in ('', '.'):
            parts.append(part)
    name = '/'.join(parts)
    member = members.get(name)
    if (member is None or member.is_dir() or filename.endswith('/')
            or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG)):
        raise NativeCandidateError(f'Native payload is not an ordinary bundle member: {name}')
    return name


def decimal_template(template, maximum_length):
    tokens = list(re.finditer(r'%%|%([-+ #0]*)(\d*)(?:\.(\d*))?d', template))
    conversions = [token for token in tokens if token.group() != '%%']
    if len(conversions) != 1 or '%' in re.sub(r'%%|%([-+ #0]*)(\d*)(?:\.(\d*))?d', '', template):
        raise NativeCandidateError('Invalid NRRD decimal filename template')
    conversion = conversions[0]
    try:
        width = int(conversion[2] or '0')
        precision = None if conversion[3] is None else int(conversion[3] or '0')
    except ValueError as error:
        raise NativeCandidateError('Invalid NRRD filename width') from error
    if width > maximum_length or (precision is not None and precision > maximum_length):
        raise NativeCandidateError('NRRD filename cannot match any bundle member')
    prefix = template[:conversion.start()].replace('%%', '%')
    suffix = template[conversion.end():].replace('%%', '%')
    flags = conversion[1]

    def filename(index):
        digits = '' if index == 0 and precision == 0 else str(abs(index))
        if precision is not None:
            digits = digits.rjust(precision, '0')
        sign = '-' if index < 0 else '+' if '+' in flags else ' ' if ' ' in flags else ''
        if '0' in flags and '-' not in flags and precision is None:
            digits = digits.rjust(max(0, width - len(sign)), '0')
        number = sign + digits
        number = number.ljust(width) if '-' in flags else number.rjust(width)
        return prefix + number + suffix

    return filename


def detached_filenames(declaration, listed, members):
    if listed is not None:
        if not listed:
            raise NativeCandidateError('Empty NRRD data file list')
        return listed
    pattern = re.fullmatch(r'(.*?)\s+([+-]?\d+)\s+([+-]?\d+)\s+([+-]?\d+)(?:\s+(\d+))?', declaration)
    if pattern is None or '%' not in pattern[1]:
        return [declaration]
    try:
        start, stop, step = (int(pattern[index]) for index in (2, 3, 4))
    except ValueError as error:
        raise NativeCandidateError('Invalid NRRD filename range') from error
    if step == 0 or (stop - start) * step < 0:
        raise NativeCandidateError('Invalid NRRD filename range direction')
    count = (stop - start) // step + 1
    if count > len(members):
        raise NativeCandidateError('NRRD filename range exceeds bundle membership')
    formatter = decimal_template(pattern[1], max((len(name) for name in members), default=0))
    return (formatter(start + offset * step) for offset in range(count))


def nrrd_bytes_valid(payload, *, bundle_members=None, member_name=None):
    stream = io.BytesIO(payload)
    header_lines = []
    declaration = None
    listed = None
    try:
        while True:
            line = stream.readline()
            if not line or (listed is None and line in (b'\n', b'\r\n')):
                break
            text = line.rstrip(b'\r\n')
            if listed is not None:
                listed.append(text.decode('utf-8'))
                continue
            field, separator, value = text.partition(b':')
            if separator and field.strip().lower() in (b'data file', b'datafile'):
                if value.startswith(b'='):
                    continue
                if declaration is not None:
                    raise NativeCandidateError('Duplicate NRRD data file declaration')
                declaration = value.lstrip(b' \t').decode('utf-8')
                if re.fullmatch(r'LIST(?:\s+\d+)?\s*', declaration):
                    listed = []
                continue
            header_lines.append(line)
        header = nrrd.read_header(io.BytesIO(b''.join(header_lines) + b'\n'))
    except (nrrd.NRRDError, ValueError, UnicodeError) as error:
        raise NativeCandidateError(f'Invalid NRRD header: {error}') from error
    if declaration is not None:
        if bundle_members is None or member_name is None:
            raise NativeCandidateError('Standalone segmentation must embed its voxel data')
        for filename in detached_filenames(declaration, listed, bundle_members):
            bundle_payload_member(filename, member_name, bundle_members)
        return
    if header.get('encoding') in ('hex',):
        return
    try:
        nrrd.read_data(header, stream)
    except (nrrd.NRRDError, ValueError, zlib.error, EOFError) as error:
        raise NativeCandidateError(f'Invalid NRRD data: {error}') from error

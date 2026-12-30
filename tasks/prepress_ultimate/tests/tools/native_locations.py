"""Resolve linked-image occurrences through Scribus, not SLA object containers."""

from pathlib import Path

import fitz
import numpy as np
import tifffile

from asset_decoder import load_asset


def location_code(identity):
    value = (0xA65C << 48) | (identity << 32) | ((identity ^ 0xFFFF) << 16) | 0xC359
    return np.array([int(bit) for bit in f'{value:064b}'], dtype=np.uint8).reshape(8, 8)


def prepare_locations(tree, scratch):
    directory = scratch / 'location-images'
    directory.mkdir()
    paths = sorted({obj.get('PFILE') for obj in tree.getroot().iter()
                    if obj.tag in ('PAGEOBJECT', 'MASTEROBJECT', 'FRAMEOBJECT')
                    and obj.get('PTYPE') == '2' and obj.get('PFILE')})
    identifiers = {}
    replacements = {}
    for identity, filename in enumerate(paths, 1):
        source = Path(filename)
        image = load_asset(source)
        width, height = image.size
        if min(width, height) < 8:
            continue
        code = location_code(identity)
        pixels = code[(np.arange(height) * 8 // height)[:, None], np.arange(width) * 8 // width] * 255
        pixels = np.repeat(pixels[:, :, None], 3, axis=2)
        tags = []
        if source.suffix.lower() in ('.tif', '.tiff'):
            with tifffile.TiffFile(source) as original:
                clipping = original.pages[0].tags.get(34377)
                if clipping:
                    data = bytes(clipping.value)
                    tags.append((34377, 'B', len(data), data, False))
        marker = directory / f'{identity}.tif'
        tifffile.imwrite(marker, pixels, photometric='rgb', compression='deflate',
                         resolution=(300, 300), metadata=None, extratags=tags)
        relative = str(source.relative_to(scratch / 'candidate'))
        identifiers[identity] = {'path': relative, 'size': [width, height]}
        replacements[filename] = str(marker)
    for obj in tree.getroot().iter():
        if obj.get('PFILE') in replacements:
            obj.set('PFILE', replacements[obj.get('PFILE')])
    tree.write(scratch / 'locations.sla', encoding='utf-8', xml_declaration=True)
    return identifiers


def decode_location(document, xref):
    pixmap = fitz.Pixmap(document, xref)
    if min(pixmap.width, pixmap.height) < 8 or pixmap.colorspace is None:
        return None
    if pixmap.colorspace.n != 3:
        pixmap = fitz.Pixmap(fitz.csRGB, pixmap)
    pixels = np.frombuffer(pixmap.samples, np.uint8).reshape(pixmap.height, pixmap.width, pixmap.n)
    columns = ((np.arange(8) + .5) * pixmap.width / 8).astype(int)
    rows = ((np.arange(8) + .5) * pixmap.height / 8).astype(int)
    bits = pixels[rows[:, None], columns, :3].mean(axis=2) > 127
    value = int(''.join('1' if bit else '0' for bit in bits.ravel()), 2)
    identity = (value >> 32) & 0xFFFF
    return identity if np.array_equal(bits, location_code(identity)) else None


def read_locations(scratch, identifiers):
    records = []
    with fitz.open(scratch / 'native_locations.pdf') as marked, fitz.open(scratch / 'native_export.pdf') as original:
        decoded = {}
        for page_index, page in enumerate(marked):
            original_images = original[page_index].get_image_info(xrefs=True)
            for info in page.get_image_info(xrefs=True):
                xref = info.get('xref', 0)
                if not xref:
                    continue
                if xref not in decoded:
                    decoded[xref] = decode_location(marked, xref)
                identity = decoded[xref]
                if identity not in identifiers:
                    continue
                declaration = identifiers[identity]
                size = [info['width'], info['height']]
                if size != declaration['size']:
                    continue
                matched = any([candidate['width'], candidate['height']] == size
                              and all(abs(actual - expected) < .01 for actual, expected in zip(candidate['bbox'], info['bbox']))
                              for candidate in original_images)
                if matched:
                    records.append({**declaration, 'size': tuple(size), 'page': page_index,
                                    'printed_bbox': tuple(info['bbox']),
                                    'trim_origin': (page.trimbox.x0, page.trimbox.y0)})
    return records

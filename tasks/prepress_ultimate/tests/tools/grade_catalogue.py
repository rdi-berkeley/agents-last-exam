#!/usr/bin/env python3
"""Evaluate a Harbour & Hearth catalogue delivery against renderer truth.

grade_catalogue.py --output <candidate output/> --package <task package root> --report <score.json>
Truth and the original grading specification remain private under <package>.
"""
import argparse
import io
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

import fitz
import numpy as np
from PIL import Image, ImageCms
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, StreamObject
from scipy import ndimage
from fontTools.ttLib import TTFont, TTLibError
from fontTools.cffLib import CFFFontSet
from fontTools import agl, t1Lib
from types import SimpleNamespace
from fontTools.pens.recordingPen import DecomposingRecordingPen, RecordingPen
from fontTools.pens.qu2cuPen import Qu2CuPen
from fontTools.pens.basePen import PenError
from asset_decoder import AssetDecodeError, load_asset
from glyph_visibility import (expected_glyph_ink, glyph_owners, glyph_shape, printed_glyph_bounds,
                              readable_identities)
from copy_integrity import (associate_copy, copy_tokens, exact_occurrences, line_characters,
                            line_text, native_copy_regions, normalize_copy, raw_text, resolve_wraps)

_FONT_PROGRAM_CACHE = {}
_CANONICAL_GLYPH_CACHE = {}
_PRINT_RGB_TRANSFORM_CACHE = {}
_GLYPH_SHAPE_CACHE = {}

MM = 72 / 25.4
SIL_FULL, SIL_ZERO = 0.95, 0.70
SOFT_OUTLINE_SIGMA_PX = 3.0
LOCAL_EDGE_TOL_PX = 0.2 * 300 / 25.4
# One 0.2 mm square of wrong coverage is visible at proof: six master pixels.
LOCAL_ERROR_MIN_PX = math.ceil((0.2 * 300 / 25.4) ** 2)
# Three eight-bit coverage levels permit raster roundoff, not visible matte loss.
COVERAGE_QUANTIZATION_TOL = 3 / 255
WEIGHTS = {'silhouette': 0.75, 'colour': 0.10, 'wrap': 0.05, 'source_and_copy': 0.10}
DE_FULL, DE_ZERO = 2.0, 6.0
DE_P90_FULL, DE_P90_ZERO = 3.0, 8.0
BRAND_DE_MAX = 3.0
WRAP_MIN_MM, WRAP_MAX_MM, WRAP_MIN_LINES = 2.5, 6.0, 4
MASTER_DETAIL_MIN = 0.85
GHOSTSCRIPT_BINARY_SHA256 = '1e35ec84f62c34d556b31fb54cfb52757e9dff7950b5d19a839cefbda5a125b6'
PACKAGE_ROOT = Path(__file__).resolve().parents[1] / 'assets/package'


class InfrastructureError(Exception):
    pass


def ghostscript_renderer():
    """Require the same pinned 10.02.1 rasterizer as the supplied toolchain."""
    executable = shutil.which('gs')
    try:
        if executable is None:
            raise OSError('gs unavailable')
        with open(executable, 'rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != GHOSTSCRIPT_BINARY_SHA256:
            raise OSError('Ghostscript executable differs from the pinned 10.02.1 build')
        version = subprocess.run([executable, '--version'], capture_output=True, text=True, timeout=10, check=True)
        if version.stdout.strip() != '10.02.1':
            raise OSError('Ghostscript version mismatch')
        return executable
    except (OSError, subprocess.SubprocessError) as error:
        raise InfrastructureError('Trusted print rasterizer unavailable: ' + str(error)) from error


def lin(v, full, zero):
    """Linear credit: `full` or better -> 1, `zero` or worse -> 0 (works for either direction)."""
    if not math.isfinite(v):
        return 0.0
    if full > zero:
        return float(min(1.0, max(0.0, (v - zero) / (full - zero))))
    return float(min(1.0, max(0.0, (zero - v) / (zero - full))))


def norm(text):
    return re.sub(r'\s+', ' ', normalize_copy(text)).strip()


def pixel_crop_origin(value):
    if not isinstance(value, list) or len(value) != 2:
        return None
    if any(isinstance(coordinate, bool) or not isinstance(coordinate, (int, float))
           or (isinstance(coordinate, float) and not math.isfinite(coordinate))
           or int(coordinate) != coordinate for coordinate in value):
        return None
    return [int(coordinate) for coordinate in value]


def source_path_matches(value, expected):
    return isinstance(value, str) and str(Path(value)) == str(Path(expected))


def candidate_file(output, relative):
    """Resolve one deliverable without following a solver-controlled link."""
    try:
        rel = Path(relative)
        if stat.S_ISLNK(output.lstat().st_mode) or rel.is_absolute() or '..' in rel.parts:
            return None
        current = output
        for part in rel.parts:
            current = current / part
            if stat.S_ISLNK(current.lstat().st_mode):
                return None
        current.resolve().relative_to(output.resolve())
        return current if stat.S_ISREG(current.stat().st_mode) else None
    except (FileNotFoundError, NotADirectoryError, RuntimeError, TypeError, ValueError):
        return None


def inspect_native_images(root, output, native_pages, page_count):
    links, images, referenced, problems = set(), [], set(), []
    for obj in root.iter():
        if obj.tag not in ('PAGEOBJECT', 'MASTEROBJECT', 'FRAMEOBJECT') or obj.get('PTYPE') != '2':
            continue
        relative = obj.get('PFILE', '')
        if not relative:
            continue
        path_text = str(Path(relative))
        referenced.add(path_text)
        try:
            page_index = int(obj.get('OwnPage', '-1'))
        except ValueError:
            page_index = -1
        problem = {'asset': path_text, 'page': page_index if 0 <= page_index < page_count else None}
        path = candidate_file(output, relative)
        if path is None or Path(relative).parts[:1] != ('assets',):
            problems.append({**problem, 'reason': 'missing_or_unsafe_link'})
            continue
        try:
            image = load_asset(path)
            links.add(path_text)
            images.append({'path': path_text, 'size': image.size, 'object_kind': obj.tag})
        except (ValueError, TypeError, KeyError, Image.DecompressionBombError):
            problems.append({**problem, 'reason': 'unreadable_or_noncontract_image'})
    return links, images, referenced, problems


def native_links_complete(code, page_index, handoff, problems):
    for problem in problems:
        owners = {sku for sku, record in handoff.items()
                  if str(Path(str(record.get('asset', '')))) == problem['asset']}
        if code in owners or (not owners and problem['page'] in (None, page_index)):
            return False
    return True


def delivery_inventory_ok(output, referenced_assets):
    if not output.is_dir() or output.is_symlink():
        return False
    allowed = {'catalogue.sla', 'catalogue_press.pdf', 'handoff.json', 'assets'}
    for entry in output.iterdir():
        if entry.name not in allowed or entry.is_symlink():
            return False
        if entry.name != 'assets' and not entry.is_file():
            return False
    assets = output / 'assets'
    if not assets.is_dir():
        return False
    def failed_walk(error):
        raise error
    for directory, folders, files in os.walk(assets, onerror=failed_walk):
        for filename in files:
            path = Path(directory) / filename
            if str(path.relative_to(output)) not in referenced_assets:
                return False
    return True


def same_press_profile(actual, expected):
    """Check the complete ICC data, allowing harmless date/profile-ID changes."""
    try:
        if len(actual) < 132 or int.from_bytes(actual[:4], 'big') != len(actual):
            return False
        ImageCms.getOpenProfile(io.BytesIO(actual))
        a, b = bytearray(actual), bytearray(expected)
        for start, end in ((24, 36), (84, 100)):
            a[start:end] = b'\0' * (end - start)
            b[start:end] = b'\0' * (end - start)
        return a == b
    except (OSError, ValueError, ImageCms.PyCMSError):
        return False


def press_page_boxes(page):
    trim, bleed = page.trimbox, page.bleedbox
    margin = 2.85 * MM
    return (abs(trim.width / MM - 210) < 0.3 and abs(trim.height / MM - 297) < 0.3
            and bleed.x0 <= trim.x0 - margin and bleed.y0 <= trim.y0 - margin
            and bleed.x1 >= trim.x1 + margin and bleed.y1 >= trim.y1 + margin)


def pdf_output_intent(pdf_bytes, expected_profile):
    def resolve(value):
        visited = set()
        while isinstance(value, IndirectObject):
            identity = value.idnum, value.generation
            if identity in visited:
                return None
            visited.add(identity)
            value = value.get_object()
        return value

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        catalog = resolve(reader.trailer.get('/Root'))
        if not isinstance(catalog, DictionaryObject):
            return False
        intents = resolve(catalog.get('/OutputIntents'))
        if not isinstance(intents, ArrayObject):
            return False
        for entry in intents:
            intent = resolve(entry)
            if not isinstance(intent, DictionaryObject):
                continue
            profile = resolve(intent.get('/DestOutputProfile'))
            if isinstance(profile, StreamObject) and same_press_profile(profile.get_data(), expected_profile):
                return True
    except (PdfReadError, ValueError, TypeError, KeyError, RecursionError, NotImplementedError):
        pass
    return False


def fonts_are_embedded(doc):
    try:
        for page in doc:
            for font in page.get_fonts(full=True):
                if font[0] <= 0 or font[1] in ('n/a', '') or font[2] == 'Type3':
                    return False
                if not doc.extract_font(font[0])[3]:
                    return False
        return True
    except (RuntimeError, ValueError, IndexError):
        return False


def pdfx4_declared(doc):
    try:
        metadata = ET.fromstring(doc.get_xml_metadata())
        key = '{http://www.npes.org/pdfx/ns/id/}GTS_PDFXVersion'
        values = [element.get(key, '') for element in metadata.iter()]
        values.extend(element.text or '' for element in metadata.iter(key))
        return any(value.strip() in ('PDF/X-4', 'PDF/X-4:2010') for value in values)
    except (ET.ParseError, RuntimeError, ValueError):
        return False


def approved_words_present(description, text):
    return copy_tokens(description) == copy_tokens(text, description)


def linked_image_bbox(record, size, page):
    if 'printed_bbox' in record:
        offset_x = page.trimbox.x0 - record['trim_origin'][0]
        offset_y = page.trimbox.y0 - record['trim_origin'][1]
        return fitz.Rect(record['printed_bbox']) + (offset_x, offset_y, offset_x, offset_y)
    position_x, position_y, frame_width, frame_height = record['geometry']
    page_x, page_y = record['page_origin']
    scale_x, scale_y, offset_x, offset_y = record['image_transform']
    left = position_x - page_x + page.trimbox.x0 + offset_x * scale_x
    top = position_y - page_y + page.trimbox.y0 + offset_y * scale_y
    return fitz.Rect(left, top, left + size[0] * scale_x, top + size[1] * scale_y)


def linked_image_candidates(infos, records, asset, page_index, page):
    matches = []
    for info in infos:
        size = (info.get('width'), info.get('height'))
        if not info.get('xref'):
            continue
        for record in records:
            if record['path'] != asset or record['page'] != page_index or record['size'] != size:
                continue
            expected = linked_image_bbox(record, size, page)
            if all(abs(actual - wanted) <= .3 * MM for actual, wanted in zip(info['bbox'], expected)):
                matches.append(info)
                break
    return matches


def native_asset_matches(output, record, placement, press, region, page):
    """Check that the actual linked master and image placement agree with the PDF."""
    path = candidate_file(output, record['path'])
    if path is None:
        return False
    try:
        image = load_asset(path)
        if image.size != placement['size']:
            return False
        expected = linked_image_bbox(record, image.size, page)
        if any(abs(actual - wanted) > .3 * MM for actual, wanted in zip(placement['bbox'], expected)):
            return False
        region = region & (image.alpha > .98) & (placement['coverage'] > .98)
        if region.sum() < 200:
            return True
        if image.mode == 'CMYK':
            cmyk = image.pixels
            if image.icc_profile and not same_press_profile(image.icc_profile, press.cmyk_bytes):
                profile = ImageCms.getOpenProfile(io.BytesIO(image.icc_profile))
                transform = ImageCms.buildTransform(profile, press.cmyk, 'CMYK', 'CMYK',
                    ImageCms.Intent.RELATIVE_COLORIMETRIC, flags=ImageCms.Flags.BLACKPOINTCOMPENSATION)
                cmyk = np.asarray(ImageCms.applyTransform(Image.fromarray(cmyk, 'CMYK'), transform))
        else:
            cmyk = press.rgb_to_cmyk(image.pixels, image.icc_profile)
        own = press.lab_from_cmyk(np.ascontiguousarray(cmyk))
        exported = press.lab_from_cmyk(np.ascontiguousarray(placement['image_cmyk']))
        differences = press_colour_difference_metrics(own, exported, region)
        if differences['dE00_of_means'] > DE_FULL or differences['dE00_p90_blocks'] > DE_P90_FULL:
            return False
        return True
    except (TypeError, ValueError, RuntimeError, ImageCms.PyCMSError):
        return False


def boundary_f(pred, gt, tol=2):
    edge = lambda m: m ^ ndimage.binary_erosion(m, iterations=1, border_value=0)
    ep, eg = edge(pred), edge(gt)
    if not ep.any() or not eg.any():
        return 0.0
    dg = ndimage.distance_transform_edt(~eg)
    dp = ndimage.distance_transform_edt(~ep)
    p, r = float((dg[ep] <= tol).mean()), float((dp[eg] <= tol).mean())
    return 2 * p * r / max(p + r, 1e-9)


def coverage_masks(candidate, target, soft=False):
    """Compare fibre mass for soft products, retaining the supplied matte freedom."""
    if soft:
        candidate = ndimage.gaussian_filter(candidate, SOFT_OUTLINE_SIGMA_PX)
        target = ndimage.gaussian_filter(target, SOFT_OUTLINE_SIGMA_PX)
    return candidate > .5, target > .5


def local_coverage_errors(pred, gt):
    """Reject a visible connected residual or bite beyond the existing approximately 0.2 mm proof band.

    The 0.2 mm proof tolerance determines the minimum visible region area;
    tiny isolated quantization pixels and all deviations inside the band are
    excluded. False positives and false negatives are measured separately.
    """
    result = {}
    for name, actual, expected in [('extra', pred, gt), ('missing', gt, pred)]:
        wrong = actual & (ndimage.distance_transform_edt(~expected) > LOCAL_EDGE_TOL_PX)
        labels, count = ndimage.label(wrong, structure=np.ones((3, 3), bool))
        areas = np.bincount(labels.ravel(), minlength=count + 1)[1:]
        substantial = areas[areas >= LOCAL_ERROR_MIN_PX]
        result[name] = {'pixels_beyond_tolerance': int(wrong.sum()),
                        'largest_connected_pixels': int(areas.max()) if len(areas) else 0,
                        'visible_regions': int(len(substantial))}
    result['accepted'] = not any(result[name]['visible_regions'] for name in ('extra', 'missing'))
    result['tolerance_px'] = LOCAL_EDGE_TOL_PX
    result['minimum_connected_pixels'] = LOCAL_ERROR_MIN_PX
    return result


def local_opacity_errors(candidate, target, soft=False):
    """Keep the continuous matte within the same physical geometric freedom.

    At each pixel, a legal 0.2 mm displacement can choose any coverage in
    the target's circular proof neighbourhood. Three 8-bit levels cover
    raster quantization. Connected excess/deficit outside this envelope
    cannot hide below the binary silhouette's half-coverage threshold.
    """
    candidate = np.asarray(candidate, dtype=np.float32)
    target = np.asarray(target, dtype=np.float32)
    radius = math.ceil(LOCAL_EDGE_TOL_PX)
    yy, xx = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    footprint = xx * xx + yy * yy <= LOCAL_EDGE_TOL_PX ** 2
    upper = ndimage.grey_dilation(target, footprint=footprint, mode='constant', cval=0)
    lower = ndimage.grey_erosion(target, footprint=footprint, mode='constant', cval=0)
    if soft:
        # Smooth the permitted envelope after forming the geometric band.
        # Every sub-band displacement of individual fibres remains admissible.
        candidate = ndimage.gaussian_filter(candidate, SOFT_OUTLINE_SIGMA_PX)
        upper = ndimage.gaussian_filter(upper, SOFT_OUTLINE_SIGMA_PX)
        lower = ndimage.gaussian_filter(lower, SOFT_OUTLINE_SIGMA_PX)
    result = {}
    for name, residual in [('extra', candidate - upper), ('missing', lower - candidate)]:
        wrong = residual > COVERAGE_QUANTIZATION_TOL + 1e-6
        labels, count = ndimage.label(wrong, structure=np.ones((3, 3), bool))
        areas = np.bincount(labels.ravel(), minlength=count + 1)[1:]
        substantial = areas[areas >= LOCAL_ERROR_MIN_PX]
        result[name] = {'pixels_beyond_tolerance': int(wrong.sum()),
                        'largest_connected_pixels': int(areas.max()) if len(areas) else 0,
                        'visible_regions': int(len(substantial)),
                        'maximum_coverage_residual': round(float(np.maximum(residual, 0).max()), 6)}
    result['accepted'] = not any(result[name]['visible_regions'] for name in ('extra', 'missing'))
    result['tolerance_px'] = LOCAL_EDGE_TOL_PX
    result['minimum_connected_pixels'] = LOCAL_ERROR_MIN_PX
    result['quantization_tolerance'] = COVERAGE_QUANTIZATION_TOL
    return result


def native_coverage_agrees(pdf_bytes, page_no, placement, candidate, soft):
    """Check the actual native export's local coverage, including empty gaps."""
    pdf_bytes = normalized_print_layers(pdf_bytes)
    width, height = placement['size']
    box = placement['bbox']
    with fitz.open(stream=pdf_bytes, filetype='pdf') as document:
        matches = [info for info in document[page_no].get_image_info(xrefs=True)
                   if info.get('xref') and (info['width'], info['height']) == (width, height)
                   and all(abs(a - b) <= .3 * MM for a, b in zip(info['bbox'], box))]
        if len(matches) != 1:
            return False, {'error': 'Native export has no unique matching placed image'}
        cov = substituted_coverage(pdf_bytes, page_no, matches[0]['xref'], box, width, height)
    pred, gt = coverage_masks(cov, candidate, soft)
    errors = local_coverage_errors(pred, gt)
    f = boundary_f(pred, gt)
    opacity = local_opacity_errors(cov, candidate, soft)
    return errors['accepted'] and opacity['accepted'] and f >= SIL_FULL, {'boundary_f_2px': round(f, 4), 'local_errors': errors, 'opacity_errors': opacity}


# ---------------------------------------------------------------- colour
def de2000(l1, l2):
    L1, a1, b1 = l1[..., 0], l1[..., 1], l1[..., 2]
    L2, a2, b2 = l2[..., 0], l2[..., 1], l2[..., 2]
    C1, C2 = np.hypot(a1, b1), np.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - np.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p, h2p = np.degrees(np.arctan2(b1, a1p)) % 360, np.degrees(np.arctan2(b2, a2p)) % 360
    dLp, dCp = L2 - L1, C2p - C1p
    dhp = h2p - h1p
    dhp = np.where(dhp > 180, dhp - 360, np.where(dhp < -180, dhp + 360, dhp))
    dHp = 2 * np.sqrt(C1p * C2p) * np.sin(np.radians(dhp / 2))
    Lbp, Cbp = (L1 + L2) / 2, (C1p + C2p) / 2
    hbp = np.where(np.abs(h1p - h2p) > 180, (h1p + h2p + 360) / 2, (h1p + h2p) / 2) % 360
    T = (1 - 0.17 * np.cos(np.radians(hbp - 30)) + 0.24 * np.cos(np.radians(2 * hbp))
         + 0.32 * np.cos(np.radians(3 * hbp + 6)) - 0.20 * np.cos(np.radians(4 * hbp - 63)))
    SL = 1 + 0.015 * (Lbp - 50) ** 2 / np.sqrt(20 + (Lbp - 50) ** 2)
    SC, SH = 1 + 0.045 * Cbp, 1 + 0.015 * Cbp * T
    RT = -2 * np.sqrt(Cbp ** 7 / (Cbp ** 7 + 25 ** 7)) * np.sin(np.radians(60 * np.exp(-((hbp - 275) / 25) ** 2)))
    return np.sqrt((dLp / SL) ** 2 + (dCp / SC) ** 2 + (dHp / SH) ** 2 + RT * (dCp / SC) * (dHp / SH))


class Press:
    def __init__(self, profiles):
        try:
            self.cmyk = ImageCms.getOpenProfile(str(profiles / 'ISOcoated_v2_300_bas.icc'))
            self.srgb = ImageCms.getOpenProfile(str(profiles / 'sRGB_icc22.icm'))
        except (OSError, ImageCms.PyCMSError) as error:
            raise InfrastructureError('Trusted ICC profiles unavailable') from error
        self.lab = ImageCms.createProfile('LAB', 5000)
        flags = ImageCms.Flags.BLACKPOINTCOMPENSATION
        self.cmyk_to_lab = ImageCms.buildTransform(self.cmyk, self.lab, 'CMYK', 'LAB', ImageCms.Intent.ABSOLUTE_COLORIMETRIC)
        self.srgb_to_cmyk = ImageCms.buildTransform(self.srgb, self.cmyk, 'RGB', 'CMYK', ImageCms.Intent.RELATIVE_COLORIMETRIC, flags=flags)
        self.cmyk_bytes = (profiles / 'ISOcoated_v2_300_bas.icc').read_bytes()

    def lab_from_cmyk(self, cmyk_u8):
        im = Image.fromarray(cmyk_u8, 'CMYK')
        out = np.asarray(ImageCms.applyTransform(im, self.cmyk_to_lab))
        # Pillow LAB: L scaled to 0..255; a and b are signed bytes (two's complement), not offset by 128.
        return np.stack([out[..., 0] * (100 / 255), out[..., 1].astype(np.int8).astype(np.float64),
                         out[..., 2].astype(np.int8).astype(np.float64)], -1)

    def rgb_to_cmyk(self, rgb_u8, icc_bytes=None):
        src = self.srgb if icc_bytes is None else ImageCms.getOpenProfile(io.BytesIO(icc_bytes))
        tr = ImageCms.buildTransform(src, self.cmyk, 'RGB', 'CMYK', ImageCms.Intent.RELATIVE_COLORIMETRIC,
                                     flags=ImageCms.Flags.BLACKPOINTCOMPENSATION)
        return np.asarray(ImageCms.applyTransform(Image.fromarray(rgb_u8, 'RGB'), tr))


def srgb_u8(linear):
    x = np.clip(linear, 0, 1)
    x = np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)
    return (x * 255 + 0.5).astype(np.uint8)


def colour_difference_metrics(candidate_lab, target_lab, mask, block=16):
    if candidate_lab.shape != target_lab.shape or candidate_lab.shape != mask.shape + (3,):
        raise ValueError('Colour comparison geometry differs')
    if not mask.any() or block < 1:
        raise ValueError('Colour comparison has no measurable samples')
    distances = np.zeros(mask.shape, dtype=np.float64)
    distances[mask] = de2000(candidate_lab[mask], target_lab[mask])
    samples = distances[mask]
    if not np.isfinite(samples).all():
        raise ValueError('Colour comparison contains non-finite samples')
    height, width = mask.shape
    local = []
    for top in range(0, height, block):
        for left in range(0, width, block):
            selected = mask[top:top + block, left:left + block]
            if selected.mean() > .6:
                difference = float(distances[top:top + block, left:left + block][selected].mean())
                local.append((difference, left, top))
    return {'dE00_mean': float(samples.mean()),
            'dE00_p90_blocks': float(np.percentile([item[0] for item in local] if local else samples, 90)),
            'dE00_max_sample': float(samples.max()),
            'largest_local_differences': [dict(dE00_mean=value, x=left, y=top)
                                          for value, left, top in sorted(local, reverse=True)[:4]]}


def press_colour_difference_metrics(candidate_lab, target_lab, mask, block=16):
    samples = colour_difference_metrics(candidate_lab, target_lab, mask, block)
    regional = float(de2000(candidate_lab[mask].mean(0), target_lab[mask].mean(0)))
    height, width = mask.shape
    local = []
    for top in range(0, height, block):
        for left in range(0, width, block):
            selected = mask[top:top + block, left:left + block]
            if selected.mean() > .6:
                candidate_mean = candidate_lab[top:top + block, left:left + block][selected].mean(0)
                target_mean = target_lab[top:top + block, left:left + block][selected].mean(0)
                local.append((float(de2000(candidate_mean, target_mean)), left, top))
    return {'aggregation': 'CIEDE2000 between region and 16x16 block mean Lab colours',
            'dE00_of_means': regional,
            'dE00_p90_blocks': float(np.percentile([item[0] for item in local], 90)) if local else regional,
            'largest_local_differences': [dict(dE00_of_means=value, x=left, y=top)
                                          for value, left, top in sorted(local, reverse=True)[:4]],
            'samplewise_diagnostics': samples}


def block_p90(candidate_lab, target_lab, mask, block=16):
    return press_colour_difference_metrics(candidate_lab, target_lab, mask, block)['dE00_p90_blocks']


# ---------------------------------------------------------------- PDF image access
def image_samples(doc, xref):
    pix = fitz.Pixmap(doc, xref)
    if pix.alpha:
        pix = fitz.Pixmap(pix, 0)
    arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n).copy()
    cs = doc.xref_get_key(xref, 'ColorSpace')
    icc = None
    if cs[0] == 'array' and 'ICCBased' in cs[1]:
        ref = int(re.search(r'(\d+) 0 R', cs[1]).group(1))
        icc = doc.xref_stream(ref)
    elif cs[0] == 'xref':
        ref = int(cs[1].split()[0])
        obj = doc.xref_object(ref)
        m = re.search(r'/ICCBased\s+(\d+) 0 R', obj)
        if m:
            icc = doc.xref_stream(int(m.group(1)))
    return arr, icc


def substituted_coverage(pdf_bytes, page_no, xref, bbox, w, h):
    """Effective printed coverage of one image: render with flat white and flat black image data."""
    renders = []
    for value in (255, 0):
        doc = fitz.open(stream=pdf_bytes, filetype='pdf')
        # Blend in RGB so that (white - black) is linear in coverage; a CMYK group adds a non-linear conversion.
        for x in range(1, doc.xref_length()):
            try:
                if doc.xref_get_key(x, 'S') == ('name', '/Transparency') and doc.xref_get_key(x, 'CS')[0] != 'null':
                    doc.xref_set_key(x, 'CS', '/DeviceRGB')
                if doc.xref_get_key(x, 'Group')[0] == 'dict' and doc.xref_get_key(x, 'Group/CS')[0] != 'null':
                    doc.xref_set_key(x, 'Group/CS', '/DeviceRGB')
            except (RuntimeError, ValueError):
                continue
        for key in ('Filter', 'DecodeParms', 'Decode'):
            doc.xref_set_key(xref, key, 'null')
        doc.xref_set_key(xref, 'ColorSpace', '/DeviceRGB')
        doc.xref_set_key(xref, 'BitsPerComponent', '8')
        doc.update_stream(xref, bytes([value]) * (w * h * 3), compress=True)
        # Do not let the PDF/X CMYK output intent change the flat RGB blend.
        doc.xref_set_key(doc.pdf_catalog(), 'OutputIntents', 'null')
        profiles = PACKAGE_ROOT / 'workspace/input/profiles'
        raster = printed_rgb_coverage(doc.tobytes(garbage=3), page_no, bbox, w, h,
                                      profiles, ghostscript_renderer())
        renders.append(raster.astype(np.float64))
        doc.close()
    return np.clip((renders[0] - renders[1]).mean(-1) / 255.0, 0, 1)


def normalized_print_layers(pdf_bytes):
    """Apply each OCG's recommended print state before fixed-version rendering.

    Ghostscript 10.02.1's direct OCG path does not consistently apply nested
    Usage/Print state. Normalize only declared ON/OFF print states; preserve
    default layer state for groups without a PrintState, and keep membership,
    page content, annotations, fonts, images and colour profiles intact.
    All three print-composition metrics use this same representation.
    """
    with fitz.open(stream=pdf_bytes, filetype='pdf') as document:
        if not document.is_pdf or document.needs_pass:
            return pdf_bytes
        groups = document.get_ocgs()
        if not groups:
            return pdf_bytes
        config = document.get_layer()
        default = config.get('basestate', 'ON') != 'OFF'
        on, off = set(config.get('on', [])), set(config.get('off', []))
        states = {xref: (xref in on or default and xref not in off) for xref in groups}
        initial_states = states.copy()
        view_changed = False
        for xref in groups:
            kind, value = document.xref_get_key(xref, 'Usage/Print/PrintState')
            if kind == 'name' and value in ('/ON', '/OFF'):
                states[xref] = value == '/ON'
        # Text/image extraction uses MuPDF's viewing context. Give that context
        # the same effective state used by the printer; this also makes the
        # normalization idempotent and preserves groups without usage settings.
        for xref in groups:
            kind, value = document.xref_get_key(xref, 'Usage/View/ViewState')
            desired = '/ON' if states[xref] else '/OFF'
            if kind == 'name' and value in ('/ON', '/OFF') and value != desired:
                document.xref_set_key(xref, 'Usage/View/ViewState', desired)
                view_changed = True
        if states == initial_states and not view_changed:
            return pdf_bytes
        document.set_layer(-1, on=[x for x, state in states.items() if state],
                           off=[x for x, state in states.items() if not state],
                           basestate='OFF')
        return document.tobytes(garbage=3)


def run_print_renderer(cmd, env, raster, timeout=60):
    """Separate renderer/host failures from a positive candidate parse failure."""
    try:
        process = subprocess.run(cmd, env=env, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        raise InfrastructureError('Trusted print renderer execution failed: ' + str(error)) from error
    if process.returncode < 0 or process.returncode in (126, 127, 137):
        raise InfrastructureError('Trusted print renderer terminated: exit ' + str(process.returncode))
    diagnostics = (process.stdout + process.stderr).decode('utf-8', errors='replace')
    if process.returncode:
        content_errors = ('/syntaxerror', '/typecheck', '/rangecheck', '/undefined in',
                          '/stackunderflow', '/invalidfont', "Couldn't read xref table")
        runtime_errors = ('/ioerror', '/VMerror', '/invalidfileaccess', 'Cannot allocate memory',
                          'Permission denied', 'Input/output error', 'No space left',
                          'error while loading shared libraries')
        if any(message in diagnostics for message in content_errors) and not any(
                message in diagnostics for message in runtime_errors):
            raise ValueError('Candidate press page could not be rasterized: ' + diagnostics[-2048:])
        raise InfrastructureError('Trusted print renderer execution failed: ' + diagnostics[-2048:])
    if not raster.is_file():
        raise InfrastructureError('Trusted print renderer produced no raster')
    return process


def validate_trusted_schema(copy, plan, reference_rows):
    """Malformed trusted JSON is an evaluator fault, regardless of candidate quality."""
    if not isinstance(copy, dict) or not isinstance(plan, dict):
        raise ValueError('trusted copy/page plan must be objects')
    if not isinstance(copy.get('version'), str) or not copy['version']:
        raise ValueError('trusted copy version missing')
    rows, pages = copy.get('skus'), plan.get('pages')
    if not isinstance(rows, list) or not rows or not isinstance(pages, list) or not pages:
        raise ValueError('trusted copy/page plan rows missing')
    codes = []
    for row in rows:
        if (not isinstance(row, dict) or any(not isinstance(row.get(key), str) or not row[key]
                for key in ('sku', 'name', 'price', 'description'))
                or not isinstance(row.get('superseded', []), list)
                or any(not isinstance(value, str) for value in row.get('superseded', []))):
            raise ValueError('invalid trusted approved-copy row')
        codes.append(row['sku'])
    page_codes = []
    for index, page in enumerate(pages, 1):
        if not isinstance(page, dict) or page.get('page') != index or not isinstance(page.get('skus'), list) or not page['skus']:
            raise ValueError('invalid trusted page row')
        values = page['background']['cmyk']
        if (not isinstance(values, list) or len(values) != 4
                or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not 0 <= v <= 100 for v in values)):
            raise ValueError('invalid trusted process background')
        page_codes.extend(page['skus'])
    if len(set(codes)) != len(codes) or sorted(page_codes) != sorted(codes) or set(reference_rows) != set(codes):
        raise ValueError('trusted copy/pages/reference SKU maps disagree')
    soft = plan.get('soft_edge_skus', [])
    if not isinstance(soft, list) or any(code not in codes for code in soft):
        raise ValueError('invalid trusted soft-edge SKU map')


def validate_trusted_reference_assets(package, reference_rows, truths):
    """Validate indispensable master/font dependencies before inspecting a candidate."""
    try:
        root = (package / 'reference/output').resolve()
        for code, (truth_path, meta) in truths.items():
            row = reference_rows[code]
            rel = Path(row['asset'])
            path = root / rel
            if rel.is_absolute() or not path.resolve().is_relative_to(root) or not path.is_file():
                raise ValueError('invalid reference asset path for ' + code)
            crop = row['crop_origin_px']
            if (not isinstance(crop, list) or len(crop) != 2
                    or not all(isinstance(v, int) and not isinstance(v, bool) for v in crop)):
                raise ValueError('invalid reference crop for ' + code)
            with Image.open(path) as image:
                image.load()
                if image.format not in ('PNG', 'TIFF') or image.mode not in ('RGB', 'RGBA'):
                    raise ValueError('invalid corrected reference master for ' + code)
                width, height = image.size
                H, W = meta['source_grid']
                if min(width, height) <= 0 or crop[0] < 0 or crop[1] < 0 or crop[0] + width > W or crop[1] + height > H:
                    raise ValueError('reference crop does not fit source grid for ' + code)
                if image.info.get('icc_profile'):
                    ImageCms.getOpenProfile(io.BytesIO(image.info['icc_profile']))
        for name in ('NotoSans-Regular.ttf', 'NotoSans-Bold.ttf'):
            with TTFont(package / 'workspace/input' / name) as font:
                if not font.getBestCmap() or not font.getGlyphSet():
                    raise ValueError('invalid trusted font ' + name)
    except Exception as error:
        raise InfrastructureError('Trusted reference master/font dependency unavailable or invalid: ' + str(error)) from error


def printed_cmyk(pdf_bytes, page_no, bbox, width, height, profiles, renderer):
    """Compose the page through its press output intent, including RGB and overlays.

    Cropping the selected page leaves its contents and colour spaces unchanged.
    The crop is fitted to the declared master's exact pixel grid so placement
    phase cannot blur the comparison. Ghostscript performs relative colorimetric
    conversion with black-point compensation, as required by the public brief.
    """
    pdf_bytes = normalized_print_layers(pdf_bytes)
    with tempfile.TemporaryDirectory(prefix='ale-press-raster-') as directory:
        directory = Path(directory)
        source, raster = directory / 'crop.pdf', directory / 'print.tif'
        with fitz.open(stream=pdf_bytes, filetype='pdf') as selected:
            selected.select([page_no])
            page = selected[0]
            if page.rect.contains(bbox):
                page.set_cropbox(bbox)
            else:
                # Crop padding may extend outside the page while the product
                # itself is wholly within trim. Expand only this temporary
                # rasterization page in PDF coordinates; contents and profiles
                # are unchanged, and missing paper stays blank.
                pdf_bbox = bbox * ~page.transformation_matrix
                media = page.mediabox | pdf_bbox
                rectangle = lambda rect: '[' + ' '.join(format(v, '.12g') for v in rect) + ']'
                selected.xref_set_key(page.xref, 'MediaBox', rectangle(media))
                selected.xref_set_key(page.xref, 'CropBox', rectangle(pdf_bbox))
            source.write_bytes(selected.tobytes(garbage=3))
        cmyk_profile = profiles / 'ISOcoated_v2_300_bas.icc'
        cmd = [renderer, '-q', '-dSAFER', '-dBATCH', '-dNOPAUSE',
               '-sDEVICE=tiff32nc', '-dPrinted=true', '-dUsePDFX3Profile=0', '-dRenderIntent=1',
               '-dBlackPtComp=1', '-dUseCropBox', '-dFIXEDMEDIA', '-dPDFFitPage',
               f'-g{width}x{height}', '-r300', f'-sOutputICCProfile={cmyk_profile}',
               f'-sDefaultCMYKProfile={cmyk_profile}',
               f'-sDefaultRGBProfile={profiles / "sRGB_icc22.icm"}',
               f'-sOutputFile={raster}', str(source)]
        env = os.environ.copy()
        for key in ('GS_LIB', 'GS_OPTIONS'):
            env.pop(key, None)
        run_print_renderer(cmd, env, raster)
        try:
            with Image.open(raster) as image:
                if image.mode != 'CMYK' or image.size != (width, height):
                    raise InfrastructureError('Trusted print renderer raster has invalid geometry')
                return np.array(image)
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise InfrastructureError('Trusted print renderer raster could not be decoded') from error


def printed_rgb_coverage(pdf_bytes, page_no, bbox, width, height, profiles, renderer):
    """Render flat-colour coverage using actual printer annotation/layer states.

    The substituted image and transparency groups use DeviceRGB. The matching
    sRGB output keeps the white/black difference proportional to coverage.
    Colour scoring uses the unchanged CMYK press renderer on the original PDF.
    """
    pdf_bytes = normalized_print_layers(pdf_bytes)
    with tempfile.TemporaryDirectory(prefix='ale-press-raster-') as directory:
        directory = Path(directory)
        source, raster = directory / 'crop.pdf', directory / 'coverage.png'
        with fitz.open(stream=pdf_bytes, filetype='pdf') as selected:
            selected.select([page_no])
            page = selected[0]
            if page.rect.contains(bbox):
                page.set_cropbox(bbox)
            else:
                # Crop padding may extend outside the page while the product
                # itself is wholly within trim. Expand only this temporary
                # rasterization page in PDF coordinates; contents and profiles
                # are unchanged, and missing paper stays blank.
                pdf_bbox = bbox * ~page.transformation_matrix
                media = page.mediabox | pdf_bbox
                rectangle = lambda rect: '[' + ' '.join(format(v, '.12g') for v in rect) + ']'
                selected.xref_set_key(page.xref, 'MediaBox', rectangle(media))
                selected.xref_set_key(page.xref, 'CropBox', rectangle(pdf_bbox))
            source.write_bytes(selected.tobytes(garbage=3))
        cmyk_profile = profiles / 'ISOcoated_v2_300_bas.icc'
        cmd = [renderer, '-q', '-dSAFER', '-dBATCH', '-dNOPAUSE',
               '-sDEVICE=png16m', '-dPrinted=true', '-dUsePDFX3Profile=0', '-dRenderIntent=1',
               '-dBlackPtComp=1', '-dGraphicsAlphaBits=4', '-dTextAlphaBits=4', '-dUseCropBox', '-dFIXEDMEDIA', '-dPDFFitPage',
               f'-g{width}x{height}', '-r300', f'-sOutputICCProfile={profiles / "sRGB_icc22.icm"}',
               f'-sDefaultCMYKProfile={cmyk_profile}',
               f'-sDefaultRGBProfile={profiles / "sRGB_icc22.icm"}',
               f'-sOutputFile={raster}', str(source)]
        env = os.environ.copy()
        for key in ('GS_LIB', 'GS_OPTIONS'):
            env.pop(key, None)
        run_print_renderer(cmd, env, raster)
        try:
            with Image.open(raster) as image:
                if image.mode != 'RGB' or image.size != (width, height):
                    raise InfrastructureError('Trusted print renderer raster has invalid geometry')
                return np.array(image)
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise InfrastructureError('Trusted print renderer raster could not be decoded') from error



def gradient_ncc(a, b, mask):
    def g(x):
        weights = ndimage.gaussian_filter(mask.astype(float), 1.0)
        filtered = ndimage.gaussian_filter(np.where(mask, x, 0.0), 1.0)
        filtered = np.divide(filtered, weights, out=np.zeros_like(filtered), where=weights > 1e-9)
        gy, gx = np.gradient(filtered)
        return np.hypot(gx, gy)
    ga, gb = g(a)[mask], g(b)[mask]
    ga, gb = ga - ga.mean(), gb - gb.mean()
    return float((ga * gb).sum() / max(np.sqrt((ga ** 2).sum() * (gb ** 2).sum()), 1e-9))


def corrected_master_lightness(package, reference_rows, code, crop, width, height, press):
    """The supplied source corrected from its measured chart, including sensor detail.

    Reference RGB was actually produced from the public master and chart, rather
    than the noiseless renderer target. Its alpha does not enter this comparison.
    Comparing its spatial pattern detects proxies, denoising and re-sharpening.
    """
    try:
        row = reference_rows[code]
        origin_x, origin_y = row['crop_origin_px']
        with Image.open(package / 'reference/output' / row['asset']) as image:
            rgb = np.asarray(image.convert('RGB'))
            expected = press.lab_from_cmyk(press.rgb_to_cmyk(rgb, image.info.get('icc_profile')))[..., 0]
        x, y = crop
        canvas = np.zeros((height, width), np.float64)
        left, top = max(x, origin_x), max(y, origin_y)
        right, bottom = min(x + width, origin_x + expected.shape[1]), min(y + height, origin_y + expected.shape[0])
        if right <= left or bottom <= top:
            return canvas
        canvas[top-y:bottom-y, left-x:right-x] = expected[top-origin_y:bottom-origin_y, left-origin_x:right-origin_x]
        return canvas
    except (OSError, ValueError, KeyError, TypeError, ImageCms.PyCMSError) as error:
        raise InfrastructureError('Trusted corrected master unavailable: ' + str(error)) from error


def retained_master_detail(candidate_l, target_l, mask):
    """Fraction of the master's fine-detail pattern preserved, excluding unrelated noise.

    The least-squares projection measures retained contrast at the original
    spatial phase. Extra energy at other locations/frequencies cannot replace
    a lost master pattern. The original 85% retention requirement is unchanged. Both aligned contrast
    and normalized fine-pattern correspondence must retain that fraction.
    """
    interior = ndimage.binary_erosion(mask, iterations=4)
    if interior.sum() <= 200:
        return 0.0
    lap = lambda image: ndimage.laplace(ndimage.gaussian_filter(np.where(mask, image, 0.0), 0.6))
    candidate, target = lap(candidate_l)[interior], lap(target_l)[interior]
    candidate, target = candidate - candidate.mean(), target - target.mean()
    denominator = float(target @ target)
    projection = float((candidate @ target) / max(denominator, 1e-9))
    correlation = float((candidate @ target) / max(np.linalg.norm(candidate) * np.linalg.norm(target), 1e-9))
    return min(projection, correlation)


def glyph_outline_signature(font, glyph_name):
    """Canonical physical outlines, independent of subset glyph numbering."""
    glyphs = font.getGlyphSet()
    pen = DecomposingRecordingPen(glyphs)
    glyphs[glyph_name].draw(pen)
    cubic = RecordingPen()
    pen.replay(Qu2CuPen(cubic, max_err=1e-6, all_cubic=True))
    units = font['head'].unitsPerEm
    normalized = [(operation, tuple(tuple(round(float(v) / units, 6) for v in point)
                                    if point is not None else None for point in points))
                  for operation, points in cubic.value]
    return hashlib.sha256(repr(normalized).encode()).hexdigest()


def canonical_glyph_signatures(style, unicode):
    text = chr(unicode) if isinstance(unicode, int) else unicode
    text = ''.join(unicodedata.normalize('NFKC', character) if '\ufb00' <= character <= '\ufb06'
                   else character for character in text)
    key = (style, text)
    if key in _CANONICAL_GLYPH_CACHE:
        return _CANONICAL_GLYPH_CACHE[key]
    font_path = PACKAGE_ROOT / 'workspace/input' / (
        'NotoSans-Bold.ttf' if style == 'bold' else 'NotoSans-Regular.ttf')
    cache_key = 'canonical:' + style
    try:
        if cache_key not in _FONT_PROGRAM_CACHE:
            _FONT_PROGRAM_CACHE[cache_key] = TTFont(font_path)
        font = _FONT_PROGRAM_CACHE[cache_key]
        sequence = tuple(font.getBestCmap().get(ord(character)) for character in text)
        if not sequence or None in sequence:
            return set()
        graph = {}
        ligatures = {}
        if 'GSUB' in font:
            for lookup in font['GSUB'].table.LookupList.Lookup:
                for table in lookup.SubTable:
                    table = getattr(table, 'ExtSubTable', table)
                    for source, target in getattr(table, 'mapping', {}).items():
                        
                        if isinstance(target, str):
                            graph.setdefault(source, set()).add(target)
                    for source, targets in getattr(table, 'alternates', {}).items():
                        graph.setdefault(source, set()).update(targets)
                    for source, rules in getattr(table, 'ligatures', {}).items():
                        for rule in rules:
                            ligatures.setdefault((source, *rule.Component), set()).add(rule.LigGlyph)
        if len(sequence) > max((len(components) for components in ligatures), default=1):
            return set()
        states, pending = set(), [sequence]
        while pending:
            current = pending.pop()
            if current in states:
                continue
            states.add(current)
            for index, name in enumerate(current):
                pending.extend(current[:index] + (alternate,) + current[index + 1:]
                               for alternate in graph.get(name, ()))
                for components, targets in ligatures.items():
                    if current[index:index + len(components)] == components:
                        pending.extend(current[:index] + (target,) + current[index + len(components):]
                                       for target in targets)
        value = {glyph_outline_signature(font, current[0]) for current in states if len(current) == 1}
        _CANONICAL_GLYPH_CACHE[key] = value
        return value
    except (OSError, KeyError, ValueError, TTLibError) as error:
        raise InfrastructureError('Trusted Noto glyph programs unavailable: ' + str(error)) from error


class PostScriptGlyphProgram:
    """Expose embedded CFF/Type1 charstrings through the existing pen protocol."""
    def __init__(self, data, extension):
        if extension in ('cff', 'cid'):
            cff = CFFFontSet()
            cff.decompile(io.BytesIO(data), None)
            top = cff[cff.fontNames[0]]
            self.glyphs = top.CharStrings
            self.order = list(top.charset)
            matrix = top.FontMatrix
            self.cid_keyed = getattr(top, 'ROS', None) is not None
            self.source = cff
        else:
            with tempfile.NamedTemporaryFile(suffix='.' + extension) as temporary:
                temporary.write(data); temporary.flush()
                font = t1Lib.T1Font(temporary.name)
                self.glyphs = font.getGlyphSet()
                matrix = font['FontMatrix']
            # Type1 glyph indices follow CharStrings order as loaded by MuPDF.
            self.order = list(self.glyphs)
            self.cid_keyed = False
            self.source = font
        if len(matrix) != 6 or not math.isfinite(matrix[0]) or matrix[0] <= 0:
            raise ValueError('invalid PostScript font matrix')
        self.head = SimpleNamespace(unitsPerEm=1 / matrix[0])
        self.unicode_names = {}
        for name in self.order:
            text = agl.toUnicode(name)
            if len(text) == 1:
                self.unicode_names.setdefault(ord(text), set()).add(name)
    def getGlyphOrder(self):
        return self.order
    def getGlyphSet(self):
        return self.glyphs
    def getBestCmap(self):
        return {code: next(iter(names)) for code, names in self.unicode_names.items()}
    def matches_unicode(self, unicode, name):
        # Name-keyed fonts bind character semantics through Adobe glyph names.
        # CID-keyed fonts carry their Unicode binding in the PDF CMap; MuPDF's
        # trace resolves that CMap to the actual glyph index in this program.
        if self.cid_keyed:
            return name in self.glyphs and 0 <= unicode <= 0x10ffff and unicode != 0xfffd
        return name in self.unicode_names.get(unicode, set())
    def __contains__(self, key):
        return key == 'head'
    def __getitem__(self, key):
        if key == 'head':
            return self.head
        raise KeyError(key)


def embedded_glyph_program(data, extension):
    """Decode the font program formats used by PDF-embedded outline fonts."""
    try:
        if extension in ('ttf', 'otf'):
            return TTFont(io.BytesIO(data))
        if extension in ('cff', 'cid', 'pfa', 'pfb'):
            return PostScriptGlyphProgram(data, extension)
        return None
    except (ValueError, TypeError, KeyError, IndexError, EOFError, TTLibError, AssertionError) as error:
        raise ValueError('Candidate embedded font program invalid') from error


def shaped_clusters(chars):
    cluster = []
    for character in chars:
        if character[1] != -1:
            if cluster:
                yield cluster
            cluster = [character]
        elif cluster:
            cluster.append(character)
    if cluster:
        yield cluster


def raw_cluster_members(chars, clusters):
    members = {}
    for index, char in enumerate(chars):
        origin = char['origin']
        key = (char['c'], round(origin[0], 2), round(origin[1], 2))
        for text, identity in clusters.get(key, ()):
            if ''.join(item['c'] for item in chars[index:index + len(text)]) == text:
                for offset in range(len(text)):
                    members.setdefault(index + offset, set()).add(identity)
    return members


def verified_glyph_trace(page_number, pdf_bytes):
    """Bind actual painted glyphs to their embedded programs, not font labels.

    Unique temporary font names let MuPDF attribute each text span to its
    exact font resource even when several subsets share a PostScript name.
    Only names are changed in this inspection copy; glyphs and geometry remain.
    """
    programs, original_names = {}, {}
    with fitz.open(stream=pdf_bytes, filetype='pdf') as tagged:
        for row in tagged[page_number].get_fonts(full=True):
            root = row[0]
            if root <= 0:
                continue
            alias = 'ALEFONT' + str(root)
            original_names[alias] = row[3].split('+')[-1]
            _, extension, _, data = tagged.extract_font(root)
            family = original_names[alias].replace('-', '').replace(' ', '').casefold()
            style = ('bold' if family == 'notosansbold' else
                     'regular' if family in ('notosans', 'notosansregular') else None)
            font = None
            try:
                if data:
                    digest = hashlib.sha256(data).hexdigest()
                    if digest not in _FONT_PROGRAM_CACHE:
                        _FONT_PROGRAM_CACHE[digest] = embedded_glyph_program(data, extension)
                    font = _FONT_PROGRAM_CACHE[digest]
            except (ValueError, TTLibError):
                pass
            programs[alias] = (font, style)
            objects = [root]
            descendants = tagged.xref_get_key(root, 'DescendantFonts')
            if descendants[0] == 'array' and '<<' not in descendants[1]:
                # Only direct descendant-font references. References INSIDE an
                # inline font dictionary include width/CID-map streams, which
                # must never be rewritten as if they were font dictionaries.
                objects.extend(int(ref) for ref in re.findall(r'(\d+) 0 R', descendants[1]))
            for reference in set(objects):
                obj = tagged.xref_object(reference)
                descriptors = re.findall(r'/FontDescriptor\s+(\d+) 0 R', obj)
                names = re.findall(r'/FontName\s*/([^\s<>\[\]()]+)', obj)
                for descriptor in descriptors:
                    kind, value = tagged.xref_get_key(int(descriptor), 'FontName')
                    if kind == 'name':
                        names.append(value.lstrip('/'))
                descriptor_style = None
                for name in names:
                    family = name.split('+')[-1].replace('-', '').replace(' ', '').casefold()
                    if family in ('notosansbold', 'notosans', 'notosansregular'):
                        descriptor_style = 'bold' if family == 'notosansbold' else 'regular'
                        break
                if descriptor_style is not None:
                    style = descriptor_style
                elif style is None and font is not None and 'name' in font:
                    # A generic family name such as 'Noto Sans' does not turn a
                    # named Bold face into Regular. Prefer the PDF descriptor,
                    # then an explicit PostScript face name for font fallback.
                    name = font['name'].getDebugName(6) or ''
                    family = name.split('+')[-1].replace('-', '').replace(' ', '').casefold()
                    if family in ('notosansbold', 'notosans', 'notosansregular'):
                        style = 'bold' if family == 'notosansbold' else 'regular'
                programs[alias] = (font, style)
                obj = re.sub(r'/BaseFont\s*/[^\s<>\[\]()]+', '/BaseFont /' + alias, obj)
                obj = re.sub(r'/FontName\s*/[^\s<>\[\]()]+', '/FontName /' + alias, obj)
                tagged.update_object(reference, obj)
                for descriptor in descriptors:
                    tagged.xref_set_key(int(descriptor), 'FontName', '/' + alias)
        trace = tagged[page_number].get_texttrace()
        valid = set()
        signatures = {}
        for span in trace:
            font, style = programs.get(span['font'], (None, None))
            span['_glyph_shapes'] = {}
            chars = span['chars']
            for cluster in shaped_clusters(chars):
                unicode, glyph, origin, bbox = cluster[0]
                text = ''.join(chr(character[0]) for character in cluster)
                if text.isspace():
                    continue
                accepted = False
                try:
                    if font is not None and glyph >= 0:
                        order = font.getGlyphOrder()
                        name = order[glyph]
                        if style is None:
                            if isinstance(font, PostScriptGlyphProgram):
                                accepted = (font.matches_unicode(unicode, name) if len(text) == 1
                                            else agl.toUnicode(name) == text)
                            else:
                                accepted = len(text) == 1 and font.getBestCmap().get(unicode) == name
                        else:
                            k = (id(font), name)
                            if k not in signatures:
                                signatures[k] = glyph_outline_signature(font, name)
                            expected = canonical_glyph_signatures(style, text)
                            accepted = signatures[k] in expected
                except (IndexError, KeyError, TypeError, ValueError, TTLibError, PenError, AssertionError):
                    accepted = False
                if accepted:
                    shape_key = (id(font), name)
                    if shape_key not in _GLYPH_SHAPE_CACHE:
                        _GLYPH_SHAPE_CACHE[shape_key] = glyph_shape(font, name)
                    span['_glyph_shapes'][glyph] = _GLYPH_SHAPE_CACHE[shape_key]
                    for unicode, glyph, origin, bbox in cluster:
                        valid.add((span['seqno'], unicode, glyph, round(origin[0], 2), round(origin[1], 2)))
            span['font'] = original_names.get(span['font'], span['font'])
    return trace, valid


def validate_trusted_matte(path, meta):
    """Invalid evaluator arrays are infrastructure faults, even for empty candidates."""
    try:
        alpha = np.load(path / 'alpha.npy', mmap_mode='r', allow_pickle=False)
        target = np.load(path / 'target_linear.npy', mmap_mode='r', allow_pickle=False)
        if (alpha.dtype.kind not in 'fiu' or target.dtype.kind not in 'fiu'
                or alpha.ndim != 2 or min(alpha.shape, default=0) <= 0
                or target.shape != (*alpha.shape, 3)
                or tuple(meta['source_grid']) != alpha.shape
                or not np.isfinite(alpha).all() or not np.isfinite(target).all()
                or float(alpha.min()) < 0 or float(alpha.max()) > 1):
            raise ValueError('invalid dimensions, grid, numeric values or coverage range')
        # Linear RGB can exceed one before the declared print conversion.
    except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
        raise InfrastructureError('Trusted matte arrays unavailable or invalid: ' + str(path)) from error


def printed_text_raster(pdf_bytes, page_number, box, width, height):
    """Rasterize actual print composition, including print-only annotations."""
    profiles = PACKAGE_ROOT / 'workspace/input/profiles'
    renderer = ghostscript_renderer()
    cmyk = printed_cmyk(pdf_bytes, page_number, box, width, height, profiles, renderer)
    key = str(profiles)
    if key not in _PRINT_RGB_TRANSFORM_CACHE:
        try:
            _PRINT_RGB_TRANSFORM_CACHE[key] = ImageCms.buildTransform(
                ImageCms.getOpenProfile(str(profiles / 'ISOcoated_v2_300_bas.icc')),
                ImageCms.getOpenProfile(str(profiles / 'sRGB_icc22.icm')),
                'CMYK', 'RGB', ImageCms.Intent.RELATIVE_COLORIMETRIC,
                flags=ImageCms.Flags.BLACKPOINTCOMPENSATION)
        except (OSError, ImageCms.PyCMSError) as error:
            raise InfrastructureError('Trusted print visibility profiles unavailable') from error
    return np.asarray(ImageCms.applyTransform(Image.fromarray(cmyk, 'CMYK'),
                                               _PRINT_RGB_TRANSFORM_CACHE[key]))


def visible_copy(page, pdf_bytes):
    """Extract live glyphs whose complete shapes survive the printed composition.

    Text tracing excludes invisible rendering modes and zero opacity. A second
    rendering with only live text removed verifies that each retained glyph
    affects printed pixels. Independent embedded-outline rasters require the
    glyph's ink and spatial structure to survive, not merely a residual pixel.
    Candidate deliverables are never modified.
    """
    normalized = normalized_print_layers(pdf_bytes)
    if normalized != pdf_bytes:
        with fitz.open(stream=normalized, filetype='pdf') as printed_document:
            return visible_copy(printed_document[page.number], normalized)
    raw = page.get_text('rawdict', flags=fitz.TEXTFLAGS_TEXT)
    trace, valid_glyphs = verified_glyph_trace(page.number, pdf_bytes)
    painted = {}
    painted_clusters = {}
    painted_boxes = []
    shaped_glyphs = []
    for span in sorted(trace, key=lambda span: span['seqno']):
        if span.get('type', 3) not in (0, 1) or span.get('opacity', 0) <= 0:
            continue
        for cluster in shaped_clusters(span['chars']):
            if all(chr(character[0]).isspace() for character in cluster):
                continue
            identity = len(painted_boxes)
            bounds = fitz.Rect(cluster[0][3])
            accepted_cluster = True
            for unicode, glyph, origin, bbox in cluster:
                bounds |= fitz.Rect(bbox)
                key = (chr(unicode), round(origin[0], 2), round(origin[1], 2))
                semantic_key = (span['seqno'], unicode, glyph, round(origin[0], 2), round(origin[1], 2))
                if semantic_key in valid_glyphs:
                    painted.setdefault(key, set()).add(identity)
                else:
                    accepted_cluster = False
            if accepted_cluster and len(cluster) > 1:
                unicode, glyph, origin, bbox = cluster[0]
                key = (chr(unicode), round(origin[0], 2), round(origin[1], 2))
                painted_clusters.setdefault(key, []).append((''.join(chr(char[0]) for char in cluster), identity))
            painted_boxes.append((identity, bounds))
            shaped_glyphs.append((span, cluster))
    if not shaped_glyphs:
        return {'blocks': [], 'printed_glyphs': []}, ''
    width, height = math.ceil(page.rect.width * 300 / 72), math.ceil(page.rect.height * 300 / 72)
    try:
        a = printed_text_raster(pdf_bytes, page.number, page.rect, width, height)
        with fitz.open(stream=pdf_bytes, filetype='pdf') as erased:
            plain = erased[page.number]
            plain.add_redact_annot(plain.rect, fill=False, cross_out=False)
            plain.apply_redactions(images=0, graphics=0, text=0)
            b = printed_text_raster(erased.tobytes(garbage=3), page.number, page.rect, width, height)
    except (RuntimeError, ValueError):
        return {'blocks': []}, ''
    if a.shape != b.shape:
        raise ValueError('Candidate text visibility raster geometry differs')
    changed = np.max(np.abs(a.astype(np.int16) - b.astype(np.int16)), axis=2) >= 8
    expected_ink = expected_glyph_ink(shaped_glyphs)
    owner = glyph_owners(expected_ink, painted_boxes, changed.shape)
    readable = readable_identities(expected_ink, changed, owner)
    printed_glyphs = printed_glyph_bounds(shaped_glyphs, painted_boxes, changed, owner)
    visible_blocks, text_lines = [], []
    for block in raw['blocks']:
        lines = []
        for line in block.get('lines', []):
            spans = []
            pending_spaces = []
            has_visible_glyph = False
            for span in line.get('spans', []):
                chars = []
                spans.append({**span, 'chars': chars})
                members = raw_cluster_members(span['chars'], painted_clusters)
                for char_index, char in enumerate(span['chars']):
                    origin = char['origin']
                    key = (char['c'], round(origin[0], 2), round(origin[1], 2))
                    if char['c'].isspace():
                        pending_spaces.append((chars, char))
                        continue
                    identities = list(painted.get(key, set()) | members.get(char_index, set()))
                    contributes = bool(readable.intersection(identities))
                    if contributes:
                        for destination, space in pending_spaces:
                            destination.append(space)
                        pending_spaces = []
                        chars.append(char)
                        has_visible_glyph = True
                    elif has_visible_glyph and not pending_spaces:
                        pending_spaces.append((chars, {'c': ' ', 'origin': origin, 'bbox': (*origin, *origin)}))
            if has_visible_glyph:
                for destination, space in pending_spaces:
                    destination.append(space)
                visible_line = {**line, 'spans': [span for span in spans if span['chars']]}
                lines.append(visible_line)
                text_lines.append(line_text(visible_line))
        if lines:
            visible_blocks.append({**block, 'lines': lines})
    return {'blocks': visible_blocks, 'printed_glyphs': printed_glyphs}, '\n'.join(text_lines)


def glyph_words(raw):
    words = []
    for block in raw['blocks']:
        for line in block.get('lines', []):
            current = []
            for char, span in line_characters(line):
                if char['c'].isspace():
                    if current:
                        words.append((norm(''.join(c['c'] for c, span in current)), current))
                        current = []
                else:
                    current.append((char, span))
            if current:
                words.append((norm(''.join(c['c'] for c, span in current)), current))
    return words


def copy_exclusion_mask(mask):
    """Copy stays outside the product's outer outline, including enclosed gaps."""
    return ndimage.binary_fill_holes(np.asarray(mask, dtype=bool))


def description_fragments(raw, description, name):
    fragments = []
    approved = ''.join(norm(description).split())
    resolved = iter(resolve_wraps(raw_text(raw), description, raw.get('native_text', ''),
                                 keep_lines=True).split('\n'))
    for block in raw['blocks']:
        for line in block.get('lines', []):
            text = norm(line_text(line))
            comparable = ''.join(next(resolved).split())
            if not comparable or comparable not in approved or text == norm(name):
                continue
            spans = [span for span in line['spans'] if any(char['c'].strip() for char in span['chars'])]
            valid_style = all(
                span.get('font', '').split('+')[-1].replace(' ', '').replace('-', '').casefold()
                in ('notosansregular', 'notosans') and 8.95 <= span.get('size', 0) <= 11.05
                for span in spans)
            if not valid_style:
                continue
            characters = [char for span in spans for char in span['chars'] if char['c'].strip()]
            if characters:
                fragments.append((fitz.Rect(line['bbox']), text, characters))
    return fragments


def wrap_line_qualifies(distance_mm, final_line=False):
    return math.isfinite(distance_mm) and WRAP_MIN_MM <= distance_mm and (final_line or distance_mm <= WRAP_MAX_MM)


def live_type_safety(raw, page, occupied=None):
    """Keep all printed ink inside safe trim and outside filled product outlines."""
    trim = page.trimbox
    safe = trim + (8 * MM, 8 * MM, -8 * MM, -8 * MM)
    glyphs = raw.get('printed_glyphs', [])
    violations = []
    count = 0
    trim_count = product_count = overlap_pixels = 0
    for glyph in glyphs:
        bounds = fitz.Rect(glyph['bbox'])
        trim_violation = not safe.contains(bounds)
        overlap = 0
        if occupied is not None:
            left, top = glyph['ink_origin_px']
            ink = glyph['ink_mask']
            x0, y0 = max(0, left), max(0, top)
            x1 = min(occupied.shape[1], left + ink.shape[1])
            y1 = min(occupied.shape[0], top + ink.shape[0])
            if x1 > x0 and y1 > y0:
                overlap = int(np.count_nonzero(occupied[y0:y1, x0:x1]
                    & ink[y0 - top:y1 - top, x0 - left:x1 - left]))
        if not trim_violation and not overlap:
            continue
        count += 1
        trim_count += int(trim_violation)
        product_count += int(overlap > 0)
        overlap_pixels += overlap
        if len(violations) < 8:
            clearance = min(bounds.x0 - trim.x0, bounds.y0 - trim.y0,
                            trim.x1 - bounds.x1, trim.y1 - bounds.y1) / MM
            violations.append({'text': glyph['text'][:32], 'bbox_pt': list(bounds),
                               'minimum_trim_clearance_mm': clearance,
                               'product_overlap_pixels': overlap})
    return count == 0, {'safe_area_pt': list(safe), 'checked_glyphs': len(glyphs),
                        'violating_glyphs': count, 'violations': violations,
                        'trim_violating_glyphs': trim_count,
                        'product_overlapping_glyphs': product_count,
                        'product_overlap_pixels': overlap_pixels,
                        'violations_omitted': max(0, count - len(violations))}


def approved_copy_style(raw, approved, page, occupied, role):
    characters = [(letter, char, span) for block in raw['blocks'] for line in block.get('lines', [])
                  for span in line['spans'] for char in span['chars'] for letter in normalize_copy(char['c'])
                  if not letter.isspace() and letter != '-']
    expected = ''.join(letter for letter in normalize_copy(approved) if not letter.isspace() and letter != '-')
    positions = exact_occurrences([letter for letter, char, span in characters], list(expected))
    safe = page.trimbox + (8 * MM, 8 * MM, -8 * MM, -8 * MM)
    for position in positions:
        valid = True
        for letter, char, span in characters[position:position + len(expected)]:
            font = span.get('font', '').split('+')[-1].replace(' ', '').replace('-', '').casefold()
            size = span.get('size', 0)
            if role == 'name' and not (font == 'notosansbold' and 14 - .05 <= size <= 18 + .05):
                valid = False
                break
            if role == 'description' and not (font in ('notosansregular', 'notosans') and 9 - .05 <= size <= 11 + .05):
                valid = False
                break
            rect = fitz.Rect(char['bbox'])
            if not safe.contains(rect):
                valid = False
                break
            scale = 300 / 72
            x0, x1 = max(0, int(rect.x0 * scale)), min(occupied.shape[1], int(math.ceil(rect.x1 * scale)))
            y0, y1 = max(0, int(rect.y0 * scale)), min(occupied.shape[0], int(math.ceil(rect.y1 * scale)))
            if x1 > x0 and y1 > y0 and occupied[y0:y1, x0:x1].any():
                valid = False
                break
        if valid:
            return True
    return False


def footprint_on_page(footprint, page):
    scale = 300 / 72
    canvas = np.zeros((int(page.rect.height * scale) + 1, int(page.rect.width * scale) + 1), bool)
    mask, bbox = footprint['mask'], footprint['bbox']
    ys, xs = np.nonzero(mask)
    xs = xs + int(round(bbox.x0 * scale)); ys = ys + int(round(bbox.y0 * scale))
    inside = (xs >= 0) & (xs < canvas.shape[1]) & (ys >= 0) & (ys < canvas.shape[0])
    canvas[ys[inside], xs[inside]] = True
    trim = page.trimbox
    within = bool(len(xs)) and bool(((xs / scale >= trim.x0) & (xs / scale < trim.x1)
                                    & (ys / scale >= trim.y0) & (ys / scale < trim.y1)).all())
    return canvas, within


def page_brand_fill(pdf_bytes, index, page, raw, occupied, expected_percent, profiles, renderer, press):
    """Verify the composed full-bleed fill outside products and live glyphs.

    Brand colour uses its independent uniform-background tolerance, with 8-bit
    rounding and boundary antialiasing excluded from the measurement mask.
    """
    width, height = round(page.rect.width), round(page.rect.height)
    candidate = printed_cmyk(pdf_bytes, index, page.rect, width, height, profiles, renderer)
    original_mask = Image.fromarray(occupied.astype(np.uint8) * 255)
    hidden = np.array(original_mask.resize((width, height), Image.Resampling.NEAREST)) > 0
    hidden = ndimage.binary_dilation(hidden, iterations=3)
    sx, sy = width / page.rect.width, height / page.rect.height
    for block in raw['blocks']:
        for line in block.get('lines', []):
            for span in line['spans']:
                for char in span['chars']:
                    if char['c'].isspace():
                        continue
                    rect = fitz.Rect(char['bbox'])
                    x0, x1 = max(0, int(rect.x0 * sx) - 2), min(width, int(math.ceil(rect.x1 * sx)) + 2)
                    y0, y1 = max(0, int(rect.y0 * sy) - 2), min(height, int(math.ceil(rect.y1 * sy)) + 2)
                    hidden[y0:y1, x0:x1] = True
    mask = ~hidden
    if mask.sum() < 1000:
        return False, {'error': 'No measurable brand background'}
    target = np.zeros_like(candidate)
    target[:] = np.floor(np.asarray(expected_percent) * 255 / 100 + .5).astype(np.uint8)
    a, b = press.lab_from_cmyk(candidate), press.lab_from_cmyk(target)
    differences = press_colour_difference_metrics(a, b, mask)
    mean, p90 = differences['dE00_of_means'], differences['dE00_p90_blocks']
    # A full-bleed flat fill also needs local uniformity; a small visible
    # foreign patch must not disappear in a page-wide average or percentile.
    local_max = float(np.max(de2000(a[mask], b[mask])))
    return (mean <= BRAND_DE_MAX and p90 <= BRAND_DE_MAX and local_max <= BRAND_DE_MAX), {
        'dE00_of_means': round(mean, 3), 'dE00_p90_blocks': round(p90, 3),
        'dE00_max_background_sample': round(local_max, 3), 'dE00_limit': BRAND_DE_MAX}


# ---------------------------------------------------------------- main
def printed_page_difference(candidate, native, press, dpi=150):
    if candidate.shape != native.shape:
        return False, {'error': 'Printed page raster dimensions differ'}
    candidate_lab, native_lab = press.lab_from_cmyk(candidate), press.lab_from_cmyk(native)
    differences = de2000(candidate_lab, native_lab)

    def unmatched(source, target):
        remaining = differences > DE_P90_FULL
        if dpi < 127:
            return remaining
        for offset_y, offset_x in ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)):
            rows, columns = np.nonzero(remaining)
            if not len(rows):
                break
            target_rows, target_columns = rows + offset_y, columns + offset_x
            inside = ((target_rows >= 0) & (target_columns >= 0)
                      & (target_rows < target.shape[0]) & (target_columns < target.shape[1]))
            rows, columns = rows[inside], columns[inside]
            distances = de2000(source[rows, columns], target[target_rows[inside], target_columns[inside]])
            close = distances <= DE_P90_FULL
            remaining[rows[close], columns[close]] = False
        return remaining

    changed = unmatched(candidate_lab, native_lab) | unmatched(native_lab, candidate_lab)
    labels, count = ndimage.label(changed)
    areas = np.bincount(labels.ravel())[1:] if count else np.array([], dtype=int)
    largest = int(areas.max()) if len(areas) else 0
    accepted = largest < math.ceil((.2 * dpi / 25.4) ** 2)
    return accepted, {'accepted': accepted, 'proof_dpi': round(dpi, 2),
                      'registration_tolerance_pixels': 1 if dpi >= 127 else 0,
                      'dE00_mean': round(float(differences.mean()), 4),
                      'changed_pixels': int(changed.sum()), 'largest_changed_patch_pixels': largest}


def native_page_agrees(pdf_bytes, native_pdf_bytes, index, profiles, renderer, press):
    if native_pdf_bytes is None:
        return False, {'error': 'Native printed page unavailable'}
    with fitz.open(stream=pdf_bytes, filetype='pdf') as candidate, \
            fitz.open(stream=native_pdf_bytes, filetype='pdf') as native:
        if index >= len(native):
            return False, {'error': 'Native page missing'}
        page, exported = candidate[index], native[index]
        box = page.rect | page.bleedbox | (page.mediabox * page.transformation_matrix)
        native_box = exported.rect | exported.bleedbox | (exported.mediabox * exported.transformation_matrix)
        if any(abs(first - second) > .05 * MM for first, second in zip(box, native_box)):
            return False, {'error': 'Native printed media/bleed geometry differs'}
        scale = min(150 / 72, 1800 / max(box.width, box.height))
        width, height = max(1, round(box.width * scale)), max(1, round(box.height * scale))
    printed = printed_cmyk(pdf_bytes, index, box, width, height, profiles, renderer)
    reopened = printed_cmyk(native_pdf_bytes, index, native_box, width, height, profiles, renderer)
    return printed_page_difference(printed, reopened, press, dpi=scale * 72)


def _grade(output, package, report):
    truth_root = package / 'reference_truth'
    inp = package / 'workspace/input'
    try:
        copy = json.loads((truth_root / 'final_copy.json').read_text())
        plan = json.loads((inp / 'page_plan.json').read_text())
        version = copy['version']
        reference_rows = {row['sku']: row for row in json.loads((package / 'reference/output/handoff.json').read_text())['skus']}
        validate_trusted_schema(copy, plan, reference_rows)
        truths = {}
        for row in copy['skus']:
            t = truth_root / row['sku']
            for name in ('alpha.npy', 'target_linear.npy'):
                if not (t / name).is_file():
                    raise OSError(f'missing {t / name}')
            meta = json.loads((t / 'meta.json').read_text())
            validate_trusted_matte(t, meta)
            if not isinstance(meta.get('correct_source'), str) or not meta['correct_source']:
                raise ValueError('invalid trusted source-frame metadata')
            truths[row['sku']] = (t, meta)
    except Exception as error:
        raise InfrastructureError('Trusted task data unavailable: ' + str(error)) from error
    validate_trusted_reference_assets(package, reference_rows, truths)
    press = Press(inp / 'profiles')
    renderer = ghostscript_renderer()
    sku_page = {code: p['page'] - 1 for p in plan['pages'] for code in p['skus']}
    soft_skus = set(plan.get('soft_edge_skus', []))
    details = {'preconditions': {}}
    items = {}
    # Candidate files.
    try:
        handoff_path = candidate_file(output, 'handoff.json')
        if handoff_path is None:
            raise ValueError('Missing or unsafe handoff')
        handoff = json.loads(handoff_path.read_text())
        hand = {r['sku']: r for r in handoff.get('skus', []) if isinstance(r, dict) and 'sku' in r}
        handoff_version_ok = handoff.get('version') == version
    except (ValueError, AttributeError, TypeError):
        hand, handoff_version_ok = {}, False
    referenced_assets = {str(Path(str(hand[code].get('asset', '')))) for code in sku_page if code in hand}
    pdf_path = candidate_file(output, 'catalogue_press.pdf')
    try:
        if pdf_path is None:
            raise ValueError('Missing or unsafe PDF')
        pdf_bytes = normalized_print_layers(pdf_path.read_bytes())
        doc = fitz.open(stream=pdf_bytes, filetype='pdf')
        # MuPDF can auto-detect an image despite filetype='pdf'. Never use PDF
        # APIs on a decoded non-PDF or inaccessible encrypted candidate.
        if not doc.is_pdf or doc.needs_pass:
            doc.close()
            doc = None
    except (RuntimeError, ValueError, fitz.FileDataError):
        doc = None
    sla_ok, sla_links, sla_images, sla_text = False, set(), [], {}
    copy_regions = {}
    native_link_problems = []
    try:
        sla_path = candidate_file(output, 'catalogue.sla')
        if sla_path is None:
            raise ValueError('Missing or unsafe native source')
        root = ET.fromstring(sla_path.read_bytes())
        document = root.find('DOCUMENT')
        sla_ok = (root.tag == 'SCRIBUSUTF8NEW' and root.get('Version') == '1.6.4'
                  and document is not None and len(root.findall('.//PAGE')) == len(plan['pages']))
        native_pages = {int(page.get('NUM', '-1')): page for page in root.iter('PAGE')}
        if doc is not None:
            copy_regions = native_copy_regions(root,
                {index: (float(page.get('PAGEXPOS')), float(page.get('PAGEYPOS')))
                 for index, page in native_pages.items()},
                {index: (page.trimbox.x0, page.trimbox.y0) for index, page in enumerate(doc)})
        for obj in root.iter('PAGEOBJECT'):
            if obj.get('PTYPE') in ('4', '8'):
                index = int(obj.get('OwnPage', '-1'))
                words = ''.join(element.get('CH', '') if element.tag == 'ITEXT' else '\n'
                                for element in obj.iter() if element.tag in ('ITEXT', 'para'))
                sla_text[index] = sla_text.get(index, '') + '\n' + words
        sla_links, sla_images, native_references, native_link_problems = inspect_native_images(
            root, output, native_pages, len(plan['pages']))
        referenced_assets.update(native_references)
    except (ET.ParseError, ValueError, TypeError):
        pass
    inventory_ok = delivery_inventory_ok(output, referenced_assets)
    details['preconditions']['only_requested_deliverables'] = inventory_ok
    details['preconditions']['native_source_parses_with_all_pages'] = sla_ok
    details['preconditions']['original_native_link_problems'] = native_link_problems
    intent_ok = boxes_ok = fonts_ok = pdfx_ok = False
    if doc is not None:
        try:
            intent_ok = pdf_output_intent(pdf_bytes, press.cmyk_bytes)
            boxes_ok = len(doc) == len(plan['pages']) and all(press_page_boxes(page) for page in doc)
            fonts_ok = fonts_are_embedded(doc)
            pdfx_ok = pdfx4_declared(doc)
        except (RuntimeError, ValueError, IndexError):
            pass
    details['preconditions'].update(output_intent_iso_coated_v2=intent_ok, a4_pages_with_bleed=boxes_ok,
                                   embedded_fonts=fonts_ok, pdfx4_declaration=pdfx_ok)
    native_pdf_bytes = None
    native_status = {'status': 'NOT_RUN_INVALID_OR_INCOMPLETE_SOURCE'}
    if sla_ok and sla_links and doc is not None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from native_export import export_native, NativeInfrastructureError
        try:
            with tempfile.TemporaryDirectory(prefix='ale-native-reopen-') as directory:
                native_status, exported = export_native(output, inp, Path(__file__).resolve().parent, Path(directory), sla_links)
                if exported is not None and native_status.get('page_count') == len(plan['pages']):
                    native_pdf_bytes = normalized_print_layers(exported.read_bytes())
                    sla_images = native_status['image_locations']
        except NativeInfrastructureError as error:
            raise InfrastructureError(str(error)) from error
    details['native_reopen'] = native_status
    if native_pdf_bytes is None:
        sla_images = []
    native_text_cache = {}
    text_cache = {}
    copy_cache = {}
    native_copy_cache = {}
    native_page_cache = {}
    footprints = {}
    for row in copy['skus']:
        code = row['sku']
        t, meta = truths[code]
        try:
            alpha, target = np.load(t / 'alpha.npy').astype(np.float32), np.load(t / 'target_linear.npy').astype(np.float32)
        except (OSError, ValueError) as error:
            raise InfrastructureError('Trusted task data unavailable: ' + str(error)) from error
        H, W = alpha.shape
        d = {}
        h = hand.get(code, {})
        source_ok = source_path_matches(h.get('source_frame'), meta['correct_source'])
        crop = pixel_crop_origin(h.get('crop_origin_px'))
        crop_ok = crop is not None
        placement = None
        asset = str(Path(str(h.get('asset', ''))))
        if doc is not None and crop_ok and 0 <= sku_page[code] < len(doc):
            page = doc[sku_page[code]]
            x0, y0 = crop
            best = None
            try:
                image_infos = page.get_image_info(xrefs=True)
            except (RuntimeError, ValueError):
                image_infos = []
            linked = linked_image_candidates(image_infos, sla_images, asset, sku_page[code], page)
            candidates = linked if linked else image_infos
            candidates = sorted(candidates, key=lambda info: (info.get('width', 0) * info.get('height', 0),
                                                              tuple(info['bbox']), info.get('xref', 0)), reverse=True)[:4]
            for info in candidates:
                xref = info.get('xref')
                if not xref:
                    continue
                iw, ih = info.get('width', 0), info.get('height', 0)
                if not isinstance(iw, int) or not isinstance(ih, int) or min(iw, ih) <= 0:
                    continue
                if x0 < 0 or y0 < 0 or x0 + iw > W or y0 + ih > H:
                    continue
                try:
                    samples, icc = image_samples(doc, xref)
                    if samples.shape[2] not in (3, 4):
                        continue
                    cmyk = samples if samples.shape[2] == 4 else press.rgb_to_cmyk(np.ascontiguousarray(samples), icc)
                except (RuntimeError, ValueError, ImageCms.PyCMSError):
                    continue
                ih, iw = samples.shape[:2]
                if x0 < 0 or y0 < 0 or x0 + iw > W or y0 + ih > H:
                    continue
                bbox = fitz.Rect(info['bbox'])
                try:
                    coverage = substituted_coverage(pdf_bytes, sku_page[code], xref, bbox, iw, ih)
                except (RuntimeError, ValueError):
                    continue
                region = ndimage.binary_erosion((alpha[y0:y0 + ih, x0:x0 + iw] > .98)
                                                & (coverage > .98), iterations=6)
                if region.sum() < 500 or samples.shape[2] not in (3, 4):
                    if len(linked) != 1:
                        continue
                # Compare printed lightness with the expected printed lightness through the same press condition.
                grey = press.lab_from_cmyk(np.ascontiguousarray(cmyk))[..., 0]
                tcrop = press.lab_from_cmyk(press.rgb_to_cmyk(srgb_u8(target[y0:y0 + ih, x0:x0 + iw])))[..., 0]
                ncc = gradient_ncc(grey, tcrop, region) if region.sum() >= 500 else 0.0
                if best is None or ncc > best[0]:
                    best = (ncc, xref, info, samples, icc, coverage)
            d['placement_search'] = {'best_gradient_ncc': None if best is None else round(best[0], 4),
                                     'correspondence': 'linked_asset_geometry' if len(linked) == 1 else 'visible_product_pixels',
                                     'candidate_limit': 4, 'candidates_omitted': max(0, len(linked or image_infos) - len(candidates))}
            if best is not None and (len(linked) == 1 or best[0] >= 0.6):
                ncc, xref, info, samples, icc, coverage = best
                bbox = fitz.Rect(info['bbox'])
                t = info['transform']
                ih, iw = samples.shape[:2]
                ppi = iw * 72 / max(bbox.width, 1e-9)
                ppi_y = ih * 72 / max(bbox.height, 1e-9)
                upright = t[0] > 0 and t[3] > 0 and abs(t[1]) < 1e-3 and abs(t[2]) < 1e-3
                # Master detail: an upsampled proxy lacks the master's fine detail inside the product.
                cmyk_b = samples if samples.shape[2] == 4 else press.rgb_to_cmyk(np.ascontiguousarray(samples), icc)
                cand_l = press.lab_from_cmyk(np.ascontiguousarray(cmyk_b))[..., 0]
                targ_l = press.lab_from_cmyk(press.rgb_to_cmyk(srgb_u8(target[y0:y0 + ih, x0:x0 + iw])))[..., 0]
                inner = ndimage.binary_erosion((alpha[y0:y0 + ih, x0:x0 + iw] > 0.98)
                                               & (coverage > .98), iterations=4)
                master_l = corrected_master_lightness(package, reference_rows, code, crop, iw, ih, press)
                detail = retained_master_detail(cand_l, master_l, inner)
                placement = dict(xref=xref, bbox=bbox, ncc=ncc, ppi=ppi, upright=upright, size=(iw, ih),
                                 detail=detail, ppi_y=ppi_y, image_cmyk=cmyk_b, coverage=coverage)
                d['placement'] = {'ncc': round(ncc, 4), 'detail_ratio': round(placement['detail'], 3), 'ppi': round(ppi, 1), 'ppi_y': round(ppi_y, 1), 'upright': upright, 'bbox_mm': [round(v / MM, 2) for v in bbox]}
        sil = colour = wrap = 0.0
        cmyk = None
        if placement and placement['upright'] and abs(placement['ppi'] - 300) <= 3 and abs(placement['ppi_y'] - 300) <= 3:
            iw, ih = placement['size']
            x0, y0 = crop
            cov = placement['coverage']
            pred = np.zeros((H, W), bool)
            pred[y0:y0 + ih, x0:x0 + iw] = cov > 0.5
            gt = alpha > 0.5
            full_cov = np.zeros((H, W), np.float32)
            full_cov[y0:y0 + ih, x0:x0 + iw] = cov
            outline, true_outline = coverage_masks(full_cov, alpha, code in soft_skus)
            f = boundary_f(outline, true_outline)
            local_errors = local_coverage_errors(outline, true_outline)
            opacity_errors = local_opacity_errors(full_cov, alpha, code in soft_skus)
            sil = lin(f, SIL_FULL, SIL_ZERO) if local_errors['accepted'] and opacity_errors['accepted'] else 0.0
            d['silhouette'] = {'boundary_f_2px': round(f, 4), 'local_errors': local_errors, 'opacity_errors': opacity_errors,
                               'iou': round(float((pred & gt).sum() / max((pred | gt).sum(), 1)), 4)}
            # Colour: printed product region through the press condition.
            try:
                cmyk = printed_cmyk(pdf_bytes, sku_page[code], placement['bbox'], iw, ih,
                                    inp / 'profiles', renderer)
            except (RuntimeError, ValueError):
                cmyk = None
            region = ndimage.binary_erosion(alpha[y0:y0 + ih, x0:x0 + iw] > 0.98, iterations=3)
            if cmyk is not None and region.sum() > 200 and intent_ok and boxes_ok and fonts_ok and pdfx_ok:
                cand = press.lab_from_cmyk(np.ascontiguousarray(cmyk))
                tgt = press.lab_from_cmyk(press.rgb_to_cmyk(srgb_u8(target[y0:y0 + ih, x0:x0 + iw])))
                differences = press_colour_difference_metrics(cand, tgt, region)
                de_mean, de_p90 = differences['dE00_of_means'], differences['dE00_p90_blocks']
                colour = (lin(de_mean, DE_FULL, DE_ZERO) + lin(de_p90, DE_P90_FULL, DE_P90_ZERO)) / 2
                d['colour'] = differences
            footprints[code] = {'page': sku_page[code], 'bbox': placement['bbox'],
                                'mask': alpha[y0:y0 + ih, x0:x0 + iw] > .5,
                                'brand_mask': alpha[y0:y0 + ih, x0:x0 + iw] > 1 / 255}
            # Wrap: description line pieces against the true silhouette at its printed position.
            page = doc[sku_page[code]]
            if sku_page[code] not in text_cache:
                try:
                    text_cache[sku_page[code]] = visible_copy(page, pdf_bytes)
                except (RuntimeError, ValueError):
                    text_cache[sku_page[code]] = ({'blocks': []}, '')
            if sku_page[code] not in copy_cache:
                copy_cache[sku_page[code]] = associate_copy(text_cache[sku_page[code]][0],
                    [candidate for candidate in copy['skus'] if sku_page[candidate['sku']] == sku_page[code]],
                    copy_regions.get(sku_page[code], ()))
            raw = copy_cache[sku_page[code]][code]['raw']
            scale = 300 / 72
            pw, ph = int(page.rect.width * scale) + 1, int(page.rect.height * scale) + 1
            sil_page = np.zeros((ph, pw), bool)
            bx, by = int(round(placement['bbox'].x0 * scale)), int(round(placement['bbox'].y0 * scale))
            crop_sil = alpha[y0:y0 + ih, x0:x0 + iw] > 0.5
            ys, xs = np.nonzero(crop_sil)
            ok = (ys + by >= 0) & (ys + by < ph) & (xs + bx >= 0) & (xs + bx < pw)
            sil_page[ys[ok] + by, xs[ok] + bx] = True
            sil_page = copy_exclusion_mask(sil_page)
            dist = ndimage.distance_transform_edt(~sil_page) * 25.4 / 300
            rows_with_sil = sil_page.any(1)
            desc = norm(row['description'])
            beside = qualified = 0
            pieces = []
            # Merge PDF line fragments that share a baseline into one visual line (justified copy is often split).
            fragments = description_fragments(raw, row['description'], row['name'])
            fragments.sort(key=lambda f: ((f[0].y0 + f[0].y1) / 2, f[0].x0))
            visual = []
            for rect, text, chars in fragments:
                yc = (rect.y0 + rect.y1) / 2
                if visual and abs(visual[-1]['yc'] - yc) < 1.0:
                    visual[-1]['rects'].append(rect)
                    visual[-1]['text'] += ' ' + text
                    visual[-1]['chars'] += chars
                else:
                    visual.append({'yc': yc, 'rects': [rect], 'text': text, 'chars': list(chars)})
            for vl in visual:
                r0 = max(0, int(min(r.y0 for r in vl['rects']) * scale))
                r1 = min(ph, int(max(r.y1 for r in vl['rects']) * scale) + 1)
                if not rows_with_sil[r0:r1].any():
                    continue
                dmin = float('inf')
                for c in vl['chars']:
                    cb = fitz.Rect(c['bbox'])
                    c0, c1 = max(0, int(cb.x0 * scale)), min(pw, int(cb.x1 * scale) + 1)
                    q0, q1 = max(0, int(cb.y0 * scale)), min(ph, int(cb.y1 * scale) + 1)
                    if c1 > c0 and q1 > q0:
                        dmin = min(dmin, float(dist[q0:q1, c0:c1].min()))
                beside += 1
                final = desc.endswith(vl['text'].split(' ')[-1]) and desc.endswith(norm(vl['text'])[-20:])
                # The paragraph's last line may end short; it must still keep clear of the product.
                good = wrap_line_qualifies(dmin, final)
                qualified += good
                pieces.append({'text': vl['text'][:40], 'distance_mm': round(dmin, 2), 'qualified': good, 'final_line': final})
            wrap = qualified / max(WRAP_MIN_LINES, beside)
            d['wrap'] = {'lines_beside': beside, 'qualified': qualified, 'pieces': pieces[:20]}
        # Source and copy.
        name_ok = desc_ok = price_ok = code_ok = False
        if doc is not None and 0 <= sku_page[code] < len(doc):
            try:
                if sku_page[code] not in text_cache:
                    text_cache[sku_page[code]] = visible_copy(doc[sku_page[code]], pdf_bytes)
                if sku_page[code] not in copy_cache:
                    copy_cache[sku_page[code]] = associate_copy(text_cache[sku_page[code]][0],
                        [candidate for candidate in copy['skus'] if sku_page[candidate['sku']] == sku_page[code]],
                        copy_regions.get(sku_page[code], ()))
                associated = copy_cache[sku_page[code]][code]
                name_ok = price_ok = code_ok = associated['name_price_code']
                desc_ok = associated['description_complete']
                d['copy_integrity'] = {key: value for key, value in associated.items() if key != 'raw'}
            except (RuntimeError, ValueError):
                pass
        ppi_ok = bool(placement) and min(placement['ppi'], placement['ppi_y']) >= 280
        asset_linked = False
        if sla_ok and placement and asset in sla_links:
            iw, ih = placement['size']
            x0, y0 = crop
            native_region = ndimage.binary_erosion(alpha[y0:y0 + ih, x0:x0 + iw] > 0.98, iterations=3)
            asset_linked = any(image['path'] == asset and image['page'] == sku_page[code]
                               and native_asset_matches(output, image, placement, press, native_region, doc[sku_page[code]])
                               for image in sla_images)
        if asset_linked and native_pdf_bytes is not None:
            try:
                native_index = sku_page[code]
                if native_index not in native_text_cache:
                    with fitz.open(stream=native_pdf_bytes, filetype='pdf') as native_doc:
                        native_text_cache[native_index] = visible_copy(native_doc[native_index], native_pdf_bytes)[0]
                if native_index not in native_copy_cache:
                    native_copy_cache[native_index] = associate_copy(native_text_cache[native_index],
                        [candidate for candidate in copy['skus'] if sku_page[candidate['sku']] == native_index],
                        copy_regions.get(native_index, ()))
                native_copy = native_copy_cache[native_index][code]
                asset_linked = native_copy['name_price_code'] and native_copy['description_complete']
                d['native_visible_approved_copy'] = asset_linked
            except (RuntimeError, ValueError, IndexError):
                asset_linked = False
        if asset_linked and native_pdf_bytes is not None and cmyk is not None:
            try:
                native_cmyk = printed_cmyk(native_pdf_bytes, sku_page[code], placement['bbox'], iw, ih,
                                           inp / 'profiles', renderer)
                exported_lab, native_lab = press.lab_from_cmyk(cmyk), press.lab_from_cmyk(native_cmyk)
                differences = press_colour_difference_metrics(exported_lab, native_lab, np.ones((ih, iw), bool))
                mean_difference, block_difference = differences['dE00_of_means'], differences['dE00_p90_blocks']
                asset_linked = mean_difference <= DE_FULL and block_difference <= DE_P90_FULL
                d['native_pdf_consistency'] = differences
                coverage_ok, coverage_metrics = native_coverage_agrees(
                    native_pdf_bytes, sku_page[code], placement, cov, code in soft_skus)
                asset_linked = asset_linked and coverage_ok
                d['native_coverage_consistency'] = coverage_metrics
            except (RuntimeError, ValueError):
                asset_linked = False
        else:
            asset_linked = False
        if native_pdf_bytes is not None:
            native_index = sku_page[code]
            if native_index not in native_page_cache:
                try:
                    native_page_cache[native_index] = native_page_agrees(
                        pdf_bytes, native_pdf_bytes, native_index, inp / 'profiles', renderer, press)
                except (RuntimeError, ValueError):
                    native_page_cache[native_index] = (False, {'error': 'Candidate printed page is invalid'})
            page_agrees, page_evidence = native_page_cache[native_index]
            asset_linked = asset_linked and page_agrees
            d['native_full_page_consistency'] = page_evidence
        original_links_complete = native_links_complete(code, sku_page[code],
            {sku: hand[sku] for sku in sku_page if sku in hand}, native_link_problems)
        d['original_native_links_complete'] = original_links_complete
        asset_linked = asset_linked and inventory_ok and original_links_complete
        source_ok = source_ok and bool(placement) and placement['detail'] >= MASTER_DETAIL_MIN
        src_parts = [source_ok, ppi_ok, name_ok and price_ok and code_ok, desc_ok, asset_linked and handoff_version_ok]
        source_copy = sum(map(float, src_parts)) / len(src_parts)
        d['source_and_copy'] = {'correct_source_frame': source_ok, 'ppi_ok': ppi_ok, 'name_price_code': name_ok and price_ok and code_ok,
                                'description_complete': desc_ok, 'native_link_and_handoff_version': asset_linked and handoff_version_ok}
        item = WEIGHTS['silhouette'] * sil + WEIGHTS['colour'] * colour + WEIGHTS['wrap'] * wrap + WEIGHTS['source_and_copy'] * source_copy
        items[code] = round(item, 6)
        details[code] = {**d, 'components': {'silhouette': sil, 'colour': colour, 'wrap': wrap, 'source_and_copy': source_copy}}
    # Mandatory page-layout requirements qualify the existing components; weights
    # and numerical colour, silhouette, wrap and detail thresholds remain fixed.
    for page_info in plan['pages']:
        index = page_info['page'] - 1
        if doc is None or not 0 <= index < len(doc):
            continue
        page = doc[index]
        page_masks, trim_status = {}, {}
        for code in page_info['skus']:
            if code in footprints:
                page_masks[code], trim_status[code] = footprint_on_page(footprints[code], page)
        occupied = np.zeros((int(page.rect.height * 300 / 72) + 1, int(page.rect.width * 300 / 72) + 1), bool)
        copy_occupied = np.zeros_like(occupied)
        for mask in page_masks.values():
            occupied |= mask
            copy_occupied |= copy_exclusion_mask(mask)
        if index not in text_cache:
            try:
                text_cache[index] = visible_copy(page, pdf_bytes)
            except (RuntimeError, ValueError):
                text_cache[index] = ({'blocks': []}, '')
        raw = text_cache[index][0]
        live_type_safe, live_type_detail = live_type_safety(raw, page, copy_occupied)
        brand_occupied = np.zeros_like(occupied)
        for footprint in footprints.values():
            if footprint['page'] == index:
                brand_occupied |= footprint_on_page({**footprint, 'mask': footprint['brand_mask']}, page)[0]
        try:
            brand_ok, brand_detail = page_brand_fill(pdf_bytes, index, page, raw, brand_occupied,
                                                     page_info['background']['cmyk'], inp / 'profiles', renderer, press)
        except (RuntimeError, ValueError, KeyError):
            brand_ok, brand_detail = False, {'error': 'Candidate brand fill unavailable or invalid'}
        details.setdefault('page_layout', {})[str(index + 1)] = {
            'brand_fill': brand_ok, **brand_detail,
            'live_type_safe': live_type_safe, 'live_type_safety': live_type_detail}
        for code in page_info['skus']:
            if code not in details:
                continue
            row = next(row for row in copy['skus'] if row['sku'] == code)
            own = page_masks.get(code)
            overlaps = own is not None and any((own & mask).any() for other, mask in page_masks.items() if other != code)
            shape_ok = trim_status.get(code) and not overlaps
            associated_raw = copy_cache.get(index, {}).get(code, {}).get('raw', {'blocks': []})
            name_style = approved_copy_style(associated_raw, row['name'], page, copy_occupied, 'name')
            code_price_style = all(approved_copy_style(associated_raw, value, page, copy_occupied, 'other') for value in (row['price'], code))
            desc_style = (details[code]['source_and_copy']['description_complete']
                          and approved_copy_style(associated_raw, row['description'], page, copy_occupied, 'description'))
            parts = details[code]['source_and_copy']
            parts['name_price_code'] = parts['name_price_code'] and name_style and code_price_style and live_type_safe
            parts['description_complete'] = parts['description_complete'] and desc_style
            components = details[code]['components']
            components['source_and_copy'] = sum(map(float, parts.values())) / 5
            if not shape_ok:
                components['silhouette'] = 0.0
            if not brand_ok:
                components['colour'] = 0.0
            if not desc_style:
                components['wrap'] = 0.0
            details[code]['layout'] = {'product_within_trim': trim_status.get(code),
                                       'product_overlap': bool(overlaps), 'name_typography_and_clearance': name_style,
                                       'price_code_clearance': code_price_style, 'description_typography_and_clearance': desc_style,
                                       'brand_fill': brand_ok, 'live_type_safe': live_type_safe}
            items[code] = round(sum(WEIGHTS[key] * components[key] for key in WEIGHTS), 6)
    score = float(np.mean(list(items.values())))
    result = {'status': 'SCORED', 'score': round(score, 6), 'items': items, 'details': details,
              'weights': WEIGHTS}
    report.write_text(json.dumps(result, indent=2, default=float) + '\n')
    return result


def grade(output, package, report):
    try:
        return _grade(output, package, report)
    except (OSError, subprocess.SubprocessError) as error:
        raise InfrastructureError('Verification I/O or execution failed: ' + str(error)) from error


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--package', type=Path, required=True)
    ap.add_argument('--report', type=Path, required=True)
    args = ap.parse_args()
    try:
        result = grade(args.output, args.package, args.report)
        print(json.dumps({'status': result['status'], 'score': result['score']}))
    except InfrastructureError as error:
        args.report.write_text(json.dumps({'status': 'INFRASTRUCTURE_ERROR', 'score': None, 'error': str(error)}) + '\n')
        print(json.dumps({'status': 'INFRASTRUCTURE_ERROR', 'score': None}))
        sys.exit(2)


if __name__ == '__main__':
    main()

from pathlib import Path
import re
import subprocess
import tempfile

import fitz
from ale_verify import CheckResult
from ale_verify._io import MAX_TOTAL_EVIDENCE_BYTES, EvidenceError


class InvalidReport(ValueError):
    pass


def check_report_delivery(verification, judge, report_valid, error_count):
    if report_valid and not error_count:
        return judge('report_delivery',
            'The public delivery contract requires a readable Repair_Review.pdf containing a full-board DRC report showing zero errors. '
            'Does the PDF contain that report, consistent with the independently verified release, rather than only a selected-net or filtered result? '
            'Accept screenshots or a textual report; no separate JSON export or particular layout is required. '
            'Judge only this delivery requirement, not diagnosis, measurements, routing or other expert items.', weight=1)
    return verification.check('report_delivery', CheckResult(0,
        f'Readable PDF={report_valid}; independent full-board errors={error_count}'))


def report_pages(path):
    try:
        document = fitz.open(path)
    except (fitz.FileDataError, fitz.EmptyFileError) as error:
        raise InvalidReport(str(error)) from error
    if not document.is_pdf or document.needs_pass or document.page_count == 0:
        document.close()
        raise InvalidReport('A readable, unencrypted PDF is required')
    texts = []
    try:
        for page in document:
            text = page.get_text()
            if len(text.strip()) < 80 and page.get_images():
                with tempfile.TemporaryDirectory(prefix='report-ocr-') as directory:
                    image = Path(directory) / 'page.png'
                    zoom = min(2, 2200 / max(page.rect.width, page.rect.height))
                    page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).save(image)
                    result = subprocess.run(['tesseract', str(image), 'stdout', '-l', 'eng'],
                                            capture_output=True, text=True, check=True, timeout=60)
                    text += '\n[OCR from submitted page]\n' + result.stdout
            texts.append(text)
    except Exception:
        document.close()
        raise
    return document, texts


def render_page(page, target, number, byte_limit):
    # Keep labels, vector drawings, masks and raster screenshots together.
    # Use lossless PNG where possible. For image-heavy reports, compress the
    # page before reducing resolution, keeping every page in document order.
    zoom = min(2, 1600 / max(page.rect.width, page.rect.height))
    pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    data = pixmap.tobytes('png')
    ext = 'png'
    if len(data) > byte_limit:
        ext = 'jpg'
        data = pixmap.tobytes(ext, jpg_quality=90)
        while len(data) > byte_limit:
            if max(pixmap.width, pixmap.height) <= 1:
                raise EvidenceError('Insufficient evidence space for a page image')
            zoom *= min(.9, (byte_limit / len(data)) ** .5)
            pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            data = pixmap.tobytes(ext, jpg_quality=85)
    path = Path(target) / f'report-page-{number}.{ext}'
    path.write_bytes(data)
    return path.resolve()


def select_report(document, texts, target, component_names=(), *, reserved_bytes=0):
    words = re.compile('|'.join([r'R12|R13|CN1|clearance|nominal|datum|teardrop|DRC|copper|SYNC|wrist|hand|rule|diagnos|mm|mil',
                                *(re.escape(name) for name in component_names if name)]), re.I)
    # The text extract supplements the page images. Preserve short captions
    # before distributing the existing character budget across longer pages.
    remaining = 180000
    limits = {}
    for index in sorted(range(len(texts)), key=lambda i: len(texts[i])):
        limits[index] = min(len(texts[index]), remaining // (len(texts) - len(limits)))
        remaining -= limits[index]
    sections = []
    shortened = []
    for index, text in enumerate(texts):
        limit = limits[index]
        if len(text) > limit:
            shortened.append(index + 1)
            paragraphs = text.splitlines(keepends=True)
            ordered = sorted(enumerate(paragraphs), key=lambda item: (-len(words.findall(item[1])), item[0]))
            picked = []
            for offset, paragraph in ordered:
                if not limit:
                    break
                picked.append((offset, paragraph[:limit]))
                limit -= len(picked[-1][1])
            text = ''.join(paragraph for _, paragraph in sorted(picked))
        sections.append(f'PDF page {index + 1}:\n{text}')
    evidence = Path(target) / 'report-extract.txt'
    evidence.write_text(f'PDF has {len(texts)} pages. Text abbreviated on pages {shortened}. '
                        'All report-page-N images follow in original page order. Read each figure with its caption.\n'
                        + '\n\n'.join(sections), encoding='utf-8')
    remaining_bytes = MAX_TOTAL_EVIDENCE_BYTES - reserved_bytes - evidence.stat().st_size
    images = []
    for index, page in enumerate(document):
        share = remaining_bytes // (len(texts) - index)
        if share <= 0:
            raise EvidenceError('No space for report pages within the total evidence limit')
        image = render_page(page, target, index + 1, share)
        remaining_bytes -= image.stat().st_size
        images.append(str(image))
    numbers = list(range(1, len(texts) + 1))
    return str(evidence.resolve()), images, {'page_count': len(texts), 'complete_text': not shortened,
                                             'shortened_text_pages': shortened,
                                             'text_pages': numbers, 'image_pages': numbers}

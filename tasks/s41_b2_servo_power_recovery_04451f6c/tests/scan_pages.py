"""Bounded visual readback of PDF pages with little searchable text."""
import pymupdf as fitz
from PIL import Image, ImageDraw


def sample_pages(pages, limit):
    if len(pages) <= limit:
        return pages
    # Preserve both ends and interior pages when the visual budget is exceeded.
    return [pages[round(index * (len(pages) - 1) / (limit - 1))] for index in range(limit)]


def render_sheet(entries, destination):
    """Render up to four pages, in the same row-major order as the manifest."""
    if not 1 <= len(entries) <= 4:
        raise ValueError('Expected one to four pages per sheet')
    columns = min(2, len(entries))
    rows = (len(entries) + columns - 1) // columns
    size = 1600 if len(entries) == 1 else 1152
    sheet = Image.new('RGB', (columns * size, rows * (size + 24)), 'white')
    draw = ImageDraw.Draw(sheet)
    for index, entry in enumerate(entries):
        x, y = index % columns * size, index // columns * (size + 24)
        with fitz.open(entry['path'], filetype='pdf') as document:
            page = document[entry['page']]
            scale = size / max(page.rect.width, page.rect.height)
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
            image = Image.frombytes('RGB', (pixmap.width, pixmap.height), pixmap.samples)
        draw.text((x + 6, y + 4), f"Panel {index + 1} / PDF page {entry['page'] + 1}", fill='black')
        sheet.paste(image, (x + (size - image.width) // 2, y + 24))
    return save_bounded(sheet, destination)


def save_bounded(sheet, destination):
    # Prefer lossless diagrams and labels where they fit.
    if destination.suffix == '.png':
        sheet.save(destination)
        if destination.stat().st_size <= 1024 * 1024:
            return str(destination.resolve())
        destination.unlink()
        destination = destination.with_suffix('.jpg')
    # Reserve most of the judge's 32 MiB for other evidence, even on noisy scans.
    while True:
        sheet.save(destination, quality=90, format='JPEG')
        if destination.stat().st_size <= 1024 * 1024:
            break
        sheet = sheet.resize((int(sheet.width * .8), int(sheet.height * .8)), Image.Resampling.LANCZOS)
    return str(destination.resolve())

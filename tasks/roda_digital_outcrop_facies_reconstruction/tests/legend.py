from io import BytesIO
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def palette_evidence(source, destination):
    records = json.loads(Path(source).read_text())
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    files = [Path(source)]
    font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 20)
    for index, representation in enumerate(records['representations']):
        entries = representation.get('entries', [])
        if not entries:
            continue
        image = Image.new('RGB', (1100, 120 + 38 * len(entries)), 'white')
        draw = ImageDraw.Draw(image)
        draw.text((20, 12), f'INDEPENDENT KEY {index + 1}: expected meanings of actual mapped colors', fill='black', font=font)
        draw.text((20, 42), f"View position (layout fraction) {representation['view_position']}; representation {representation['representation_id']}",
                  fill='black', font=font)
        draw.text((20, 72), 'Not a submitted legend. Lighting/opacity can alter appearance on the outcrop.', fill='black', font=font)
        for row, entry in enumerate(entries):
            top = 110 + 38 * row
            color = tuple(entry['mapped_rgba'][:3])
            draw.rectangle((20, top, 110, top + 28), fill=color, outline='black')
            text = f"Raw code {entry['raw_code']}  ->  {entry['expected_semantic']}   RGB {color}"
            draw.text((130, top), text, fill='black', font=font)
        path, _ = bounded_image(image, destination / f'independent-key-{index + 1:02d}', 96 * 1024)
        files.append(path)
    return files


def bounded_image(image, destination, budget):
    payload = BytesIO()
    image.save(payload, format='PNG')
    encoding = {'format': 'PNG', 'lossless': True}
    if payload.tell() > budget:
        for quality in (95, 90, 85, 80, 75, 65, 50, 30, 10):
            payload = BytesIO()
            image.save(payload, format='JPEG', quality=quality, subsampling=2)
            if payload.tell() <= budget:
                break
        encoding = {'format': 'JPEG', 'lossless': False, 'quality': quality}
    if payload.tell() > budget:
        raise RuntimeError('Legend evidence encoding exceeded its bounded image budget')
    path = destination.with_suffix('.png' if encoding['lossless'] else '.jpg')
    path.write_bytes(payload.getvalue())
    return path, dict(encoding, file=path.name, pixels=list(image.size), bytes=payload.tell())


def legend_evidence(source, destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as opened:
        image = opened.convert('RGB')
    if not all(1 <= dimension <= 6000 for dimension in image.size):
        raise RuntimeError('Native legend evidence exceeds the export dimension contract')
    overview = image.copy()
    overview.thumbnail((1800, 1400), getattr(Image, 'Resampling', Image).LANCZOS)
    overview_path, overview_record = bounded_image(overview, destination / 'overview', 1024 * 1024)
    files = [overview_path]
    tiles = []
    for top in range(0, image.height, 1000):
        for left in range(0, image.width, 1000):
            box = (max(0, left - 48), max(0, top - 48),
                   min(image.width, left + 1048), min(image.height, top + 1048))
            tile = image.crop(box)
            path, record = bounded_image(tile, destination / f'tile-{len(tiles) + 1:02d}', 800 * 1024)
            tiles.append(dict(record, source_box=list(box)))
            files.append(path)
    index = destination / 'index.json'
    index.write_text(json.dumps({
        'source_pixels': list(image.size),
        'overview': overview_record,
        'overview_purpose': 'Camera and layout context only; reduced overview is not a label-readability test.',
        'tile_purpose': 'All layout regions at original pixel density, in row-major order, with overlapping margins. '
                        'Tiles are crops, not additional views or enlarged fonts. No spatial resampling is applied. '
                        'High-entropy regions may use JPEG; do not attribute encoding artifacts to the submission.',
        'tiles': tiles,
        'omitted_regions': [],
    }, indent=2))
    return [index] + files

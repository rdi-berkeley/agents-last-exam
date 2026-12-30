import json
import codecs
import hashlib
import heapq
import re
from html.parser import HTMLParser
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import pymupdf
from PIL import Image, UnidentifiedImageError
from scan_pages import render_sheet, sample_pages, save_bounded

KEYWORDS = {
    "C1": "CAN termination transceiver sample timing delay clock settle transmit receive ns HVD230 margin",
    "C2": "CAN margin switching pickup capacitance inductance common mode rail supply return bounce fixture cable dominant recessive",
    "C3": "AC1 AC2 AC voltage relay contact varistor MOV S10K275 protection repeat power supply population",
    "C4": "DC1 DC2 DC3 DC4 SMCJ TVS polarity clamp voltage lamp make inrush population contact",
    "C5": "energy pulse source inductive AC2 DC2 DC4 bounce opening repetition decay coil return suppressor joule",
    "C6": "separation insulation clearance creepage copper face mounting screw enclosure tolerance CTI OVC PD2",
    "C7": "input DI bridge TLP2361 zener controller static reverse 24 60 stress pin resistor dissipation field return",
    "C8": "track copper current width via path length drop loss energy terminal contact NC throw inrush",
    "M1": "outline height length center connector body offset mating dimension fit 157 108 7",
    "M2": "region keepout prohibited original coverage layer edge registration datum copper overlay",
    "M3": "both board review schematic PCB net pin DRC connectivity placement collision fit population interference top bottom side mounting face layer assembly through hole lead cavity stand off",
    "D1": "revision project evidence reproduce calculation editable native pending scope check change"
}

TOPICS = {
    'C1': ['termination endpoint transmit receive', 'timing delay sample clock settle margin'],
    'C2': ['dominant recessive threshold margin', 'pickup capacitance inductance coupling',
           'supply return bounce cable fixture'],
    'C3': ['contact terminal population protection working voltage', 'AC1 AC2 carry make inrush',
           'opening repetition stress suppressor', 'supply power pickup pull coil ripple drop headroom buck'],
    'C4': ['population contact terminal protection polarity', 'DC1 DC2 DC3 DC4 voltage clamp',
           'lamp inrush inductive opening pulse'],
    'C5': ['AC2 DC2 DC4 stored energy source pulse', 'repetition bounce duty suppressor',
           'coil return stress path'],
    'C6': ['clearance creepage copper separation', 'mounting screw tolerance margin',
           'isolation contact coil enclosure access'],
    'C7': ['input channel bridge field return isolation', 'active forward CTR saturated hot current low margin',
           'inactive dark leakage collector high VIH VIL margin', 'reverse stress dissipation rating restoration'],
    'C8': ['track width length via copper', 'drop loss energy make current', 'terminal contact NC throw'],
    'M1': ['outline height length dimension', 'connector body offset center mating'],
    'M2': ['region prohibited layer restriction coverage', 'datum overlay original edge copper'],
    'M3': ['schematic PCB pin net connectivity DRC', 'placement collision mating access interference',
           'top bottom side mounting face layer assembly fitted population through hole lead cavity stand off'],
    'D1': ['revision project editable native', 'reproduce calculation evidence pending dependencies'],
}

ROLES = ('report', 'narrative', 'model', 'calculation', 'reference', 'connectivity')


def evidence_role(source, text):
    filename = source.split(' [PDF page ')[0]
    if filename.lower() in ('review.md', 'review.html', 'review.pdf'):
        return 'report'
    if '"pinInfoMap"' in text and '"components"' in text:
        return 'connectivity'
    if re.search(r'(?m)^\s*(?:from\s+[\w.]+\s+import\s|import\s+\w|(?:async\s+)?def\s+\w+\s*\(|class\s+\w+)', text):
        return 'model'
    if re.search(r'(?im)^\s*(?:#!\s*/|\.(?:param|model|subckt|tran|control|measure|meas|end)\b)', text):
        return 'model'
    if text.lstrip().startswith(('{', '[')):
        try:
            json.loads(text)
        except json.JSONDecodeError:
            pass
        else:
            return 'calculation'
    reference_markers = ('absolute maximum ratings', 'electrical characteristics', 'revision history',
                         'ordering information', 'copyright', 'www.ti.com', 'product folder',
                         'recommended operating conditions', 'package information', 'datasheet')
    if sum(marker in text.lower() for marker in reference_markers) >= 2:
        return 'reference'
    return 'narrative'


def evidence_segments(text, source):
    if text.lstrip().startswith(('{', '[')):
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            pass
        else:
            def walk(value, location):
                encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=1)
                if len(encoded) <= 1800 or not isinstance(value, (dict, list)):
                    for offset, piece in segments(encoded):
                        yield offset, f'JSON {location}', piece
                elif isinstance(value, dict):
                    for key, child in sorted(value.items()):
                        yield from walk(child, f'{location}[{json.dumps(key, ensure_ascii=False)}]')
                else:
                    for index, child in enumerate(value):
                        yield from walk(child, f'{location}[{index}]')
            yield from walk(value, '$')
            return
    heading = ''
    for block in re.finditer(r'\S[\s\S]*?(?=\n\s*\n|\Z)', text):
        paragraph = block.group()
        if paragraph.startswith('#'):
            heading = paragraph.split('\n', 1)[0]
        for offset, piece in segments(paragraph):
            yield block.start() + offset, heading, piece


def relevance_scores(text, criterion):
    words = set(re.findall(r'[a-z0-9]+', text.lower()))
    return tuple(len(words & set(topic.lower().split())) for topic in TOPICS[criterion])


class HtmlText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.hidden += 1
        if tag in ("p", "tr", "h1", "h2", "h3", "li", "pre", "br"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.hidden -= 1
        if tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def text_from_html(text):
    parser = HtmlText()
    parser.feed(text)
    return "".join(parser.parts)


def read_document(path, max_bytes=None):
    if path.suffix.lower() == ".pdf" and max_bytes is None:
        try:
            document = pymupdf.open(path)
        except (pymupdf.FileDataError, pymupdf.EmptyFileError) as error:
            return f"Confirmed unreadable candidate PDF: {error}", []
        count = len(document)
        indices = list(range(count))
        chunks = [f"[PDF page {index + 1}/{count}]\n{document[index].get_text()}" for index in indices]
        document.close()
        return "\n".join(chunks), indices
    with path.open('rb') as stream:
        data = stream.read(max_bytes)
    encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    try:
        text = codecs.getincrementaldecoder(encoding)().decode(data, final=len(data) == path.stat().st_size)
    except UnicodeDecodeError:
        return None, []
    if '\x00' in text:
        return None, []
    if path.suffix.lower() in (".html", ".htm"):
        text = text_from_html(text)
    if path.suffix.lower() == ".json":
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
        except json.JSONDecodeError:
            text = "Invalid candidate JSON (content follows):\n" + text
    return text, []


def segments(text, size=1600):
    output = []
    offset = 0
    while offset < len(text):
        end = min(len(text), offset + size)
        if end < len(text):
            boundary = text.rfind("\n", offset + size // 2, end)
            if boundary > offset:
                end = boundary
        output.append((offset, text[offset:end]))
        offset = end
    return output


class TextIndex:
    def __init__(self):
        self.rows = {criterion: {role: [[] for _ in TOPICS[criterion]] for role in ROLES}
                     for criterion in KEYWORDS}
        self.total_chunks = 0
        self.total_characters = 0
        self.duplicates = 0
        self.seen = set()
        self.sources = set()
        self.references = set()

    def add(self, source, text):
        self.total_characters += len(text)
        self.sources.add(source)
        role = evidence_role(source, text)
        for offset, location, piece in evidence_segments(text, source):
            self.total_chunks += 1
            normalized = re.sub(r'\s+', ' ', piece).strip()
            digest = hashlib.sha256((role + '\n' + normalized).encode()).hexdigest()
            identity = (digest, location if location.startswith('JSON ') else '',
                        source if ' [PDF page ' in source else '')
            if identity in self.seen:
                self.duplicates += 1
                continue
            self.seen.add(identity)
            for criterion in KEYWORDS:
                scores = relevance_scores(location + '\n' + piece, criterion)
                for topic, score in enumerate(scores):
                    row = (score, sum(scores), digest, source, offset, location, piece)
                    heap = self.rows[criterion][role][topic]
                    heapq.heappush(heap, row)
                    if len(heap) > 48:
                        heapq.heappop(heap)


def gather_documents(output, evidence_dir):
    reports = [output / f"review{suffix}" for suffix in (".md", ".html", ".pdf")
               if (output / f"review{suffix}").is_file()]
    report = reports[0] if reports else None
    inventory = sorted(path for path in (output / "evidence").rglob("*") if path.is_file())
    selected = []
    documents = TextIndex()
    page_counts = {}
    media = []
    limitations = []
    report_text = []
    if not report:
        documents.add('missing review', 'No submitted review file.')
    for path in ([report] if report else []) + inventory:
        source = str(path.relative_to(output))
        with path.open('rb') as stream:
            header = stream.read(1024)
        if header.lstrip().startswith(b'%PDF-') or (path == report and path.suffix == '.pdf'):
            selected.append(path)
            try:
                pdf = pymupdf.open(path, filetype='pdf')
            except (pymupdf.FileDataError, pymupdf.EmptyFileError) as error:
                documents.add(source, f'Confirmed unreadable candidate PDF: {error}')
                continue
            with pdf:
                if pdf.needs_pass:
                    limitations.append(f'{source}: encrypted PDF, unavailable for inspection')
                    continue
                page_counts[source] = len(pdf)
                for index, page in enumerate(pdf):
                    label = f'{source} [PDF page {index + 1}/{len(pdf)}]'
                    text = page.get_text()
                    if path == report:
                        report_text.append(text)
                    documents.add(label, text.strip() or f'{label}: inspect rendered page.')
                    media.append({'source': label, 'path': str(path), 'page': index,
                                  'low_text': len(''.join(text.split())) < 80})
            continue
        # Recognize common binary formats before decoding. Use a bounded
        # prefix even when a source file has no extension or an unfamiliar one.
        if header.startswith((b'\x89PNG', b'\xff\xd8', b'RIFF', b'GIF8', b'BM', b'II*', b'MM\x00*')):
            try:
                with Image.open(path):
                    media.append({'source': source, 'path': str(path)})
                continue
            except UnidentifiedImageError:
                pass
        if path.suffix.lower() == '.zip' and header.startswith(b'PK\x03\x04'):
            continue  # manufacturing archive inspected separately
        limit = None if path == report else 2 * 1024 * 1024
        text, _ = read_document(path, limit)
        if text is None:
            limitations.append(f'{source}: unrecognized binary or text encoding, contents not inspected')
            continue
        if limit and path.stat().st_size > limit:
            limitations.append(f'{source}: indexed first {limit} bytes')
        if path == report:
            report_text.append(text)
        selected.append(path)
        documents.add(source, text)
    review = '\n'.join(report_text)
    documents.references = {str(path.relative_to(output)) for path in inventory if path.name in review}
    manufacturing = index_manufacturing(output, inventory, documents)
    manifest = {"report": str(report) if report else None,
                "files_indexed": [str(path.relative_to(output)) for path in selected[:128]],
                "indexed_file_count": len(selected),
                "inventory": [str(path.relative_to(output)) for path in inventory[:128]],
                "inventory_count": len(inventory),
                "pdf_page_counts": page_counts,
                "inspection_limitations": limitations[:64], "limitation_count": len(limitations),
                'manufacturing': manufacturing,
                "selection_rule": "Index text by paragraph/heading or JSON subtree/path. Suppress normalized duplicates while retaining PDF page identities. Retain at most 48 chunks per criterion/topic/evidence role. Reserve independent excerpt budgets for the main review, narrative support, calculations, references and connectivity captures; diversify by topic and source. Use up to six media attachments per criterion including low-text PDF panels in reading order and separately supply native board layouts. Record selected locations and omissions."}
    return documents, media, manifest


def index_manufacturing(output, inventory, documents):
    extensions = {'.gbr', '.ger', '.gerber', '.drl', '.xln', '.exc', '.gtl', '.gbl',
                  '.gko', '.g1', '.g2', '.gts', '.gbs', '.gto', '.gbo', '.net', '.ipc'}
    selected = []
    candidates = 0
    failures = []

    def index_stream(stream, source):
        offset = 0
        while chunk := stream.read(65536):
            text = chunk.decode('utf-8', errors='replace')
            documents.add(f'{source} [manufacturing byte {offset}]',
                          'Released manufacturing copper/outline/drill/netlist evidence: ' + source + '\n' + text)
            offset += len(chunk)

    for path in inventory:
        source = str(path.relative_to(output))
        if path.suffix.lower() in extensions:
            candidates += 1
            if len(selected) < 16:
                with path.open('rb') as stream:
                    index_stream(stream, source)
                selected.append(source)
        elif path.suffix.lower() == '.zip':
            try:
                with ZipFile(path) as archive:
                    for entry in sorted(archive.infolist(), key=lambda member: member.filename):
                        if Path(entry.filename).suffix.lower() not in extensions or entry.is_dir():
                            continue
                        candidates += 1
                        if len(selected) >= 16:
                            continue
                        member_source = source + '::' + entry.filename
                        if entry.flag_bits & 1:
                            failures.append(member_source + ': encrypted; no accessible manufacturing content')
                            continue
                        with archive.open(entry) as stream:
                            index_stream(stream, member_source)
                        selected.append(member_source)
            except BadZipFile as error:
                failures.append(source + ': confirmed unreadable ZIP: ' + str(error))
    return {'indexed': selected, 'candidate_count': candidates, 'unreadable': failures,
            'selection': 'First 16 manufacturing members in stable path order, streamed into the same '
                         'deduplicated topic/role index as reports and exported JSON netlists. '
                         'These are submitted production evidence, not trusted pass assertions.'}


def select_media(media, content, selection, criterion, evidence_dir):
    locations = {}
    for entry in selection['locations']:
        locations[entry['source']] = max(locations.get(entry['source'], -1), entry['relevance'])
    terms = set(KEYWORDS[criterion].lower().split())
    def rank(entry):
        source = entry['source']
        relevance = sum(term in source.lower() for term in terms)
        return (locations.get(source, -1), Path(entry['path']).name in content, relevance, source)
    scans = [entry for entry in media if entry.get('low_text')]
    ranked = sorted((entry for entry in media if not entry.get('low_text')), key=rank, reverse=True)
    # Reserve room for relevant searchable pages and independent illustrations.
    sheet_count = min((len(scans) + 3) // 4, 6 - min(2, len(ranked)))
    chosen = ranked[:6 - sheet_count]
    pages = sample_pages(scans, 4 * sheet_count) if scans else []
    rendered = []
    failures = []
    for index, entry in enumerate(chosen):
        destination = evidence_dir / f'{criterion}-attachment-{index + 1}.png'
        if 'page' in entry:
            with pymupdf.open(entry['path'], filetype='pdf') as pdf:
                page = pdf[entry['page']]
                scale = min(2, 1600 / max(page.rect.width, page.rect.height))
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
                destination = save_bounded(Image.frombytes('RGB', (pixmap.width, pixmap.height),
                                                            pixmap.samples), destination)
        else:
            try:
                with Image.open(entry['path']) as image:
                    image.thumbnail((1600, 1600))
                    destination = save_bounded(image.convert('RGB'), destination)
            except UnidentifiedImageError:
                failures.append(entry['source'])
                continue
        rendered.append(str(destination))
    panels = {}
    for start in range(0, len(pages), 4):
        group = pages[start:start + 4]
        destination = evidence_dir / f'scans-{start // 4 + 1}.jpg'
        # Reuse only sheets rendered from this run's media inventory.
        if group[0].get('sheet') != str(destination):
            render_sheet(group, destination)
            group[0]['sheet'] = str(destination)
        rendered.append(str(destination))
        panels[destination.name] = [entry['source'] for entry in group]
    return rendered, {'selected': [entry['source'] for entry in chosen + pages],
                      'scan_panels_in_reading_order': panels, 'omitted_low_text_pages': len(scans) - len(pages),
                      'candidate_count': len(media), 'confirmed_unreadable_images': failures}


def excerpt_index(documents, criterion, budget):
    selected = {}
    source_bytes = {}
    role_bytes = {role: 0 for role in ROLES}
    consumed = 0
    topics = documents.rows[criterion]
    referenced = set(documents.references)

    def key(row):
        return row[2:6]

    def formatted(row):
        return f'\nSOURCE {row[3]} OFFSET {row[4]} {row[5]}\n{row[6]}\n'

    def take(role, allowance):
        nonlocal consumed
        used = 0
        while True:
            progress = False
            for heap in topics[role]:
                choices = [row for row in heap if key(row) not in selected]
                def rank(row):
                    source = row[3].split(' [PDF page ')[0]
                    cited = source in referenced or Path(source).name in referenced
                    return (-(row[0] + 2 * cited) / (1 + source_bytes.get(source, 0) / 6000),
                            -row[1], row[3], row[4], row[5])
                for row in sorted(choices, key=rank):
                    size = len(formatted(row).encode())
                    if used + size > allowance or consumed + size > budget:
                        continue
                    selected[key(row)] = row
                    used += size
                    consumed += size
                    role_bytes[role] += size
                    source = row[3].split(' [PDF page ')[0]
                    source_bytes[source] = source_bytes.get(source, 0) + size
                    referenced.update(re.findall(r'[\w.-]+\.(?:json|py|csv|pdf|md|html)', row[6]))
                    progress = True
                    break
            if not progress:
                break

    for role, fraction in zip(ROLES, (0.15, 0.30, 0.14, 0.20, 0.17, 0.04)):
        take(role, int(budget * fraction))
    for role in ROLES[:-1]:
        take(role, budget - consumed)
    rows = sorted(selected.values(), key=lambda row: (row[3], row[4], row[5]))
    sources = {row[3] for row in rows}
    return ''.join(formatted(row) for row in rows), {
        'total_chunks': documents.total_chunks, 'selected_chunks': len(rows),
        'selected_bytes': consumed, 'omitted_chunks': documents.total_chunks - len(rows),
        'duplicate_chunks_suppressed': documents.duplicates, 'role_bytes': role_bytes,
        'omitted_sources': sorted(documents.sources - sources)[:128],
        'omitted_source_count': len(documents.sources - sources),
        'locations': [{'source': row[3], 'offset': row[4], 'location': row[5],
                       'relevance': row[1]} for row in rows]}


def excerpt_documents(documents, criterion, budget=54000):
    if isinstance(documents, TextIndex):
        return excerpt_index(documents, criterion, budget)
    candidates = []
    total_chunks = 0
    terms = set(KEYWORDS[criterion].lower().split())
    for document_index, (filename, text) in enumerate(documents):
        pieces = segments(text)
        for index, (offset, piece) in enumerate(pieces):
            words = re.findall(r"[a-z0-9]+", piece.lower())
            relevance = sum(min(words.count(term), 4) for term in terms)
            candidates.append((relevance, document_index, offset, filename, piece,
                               hashlib.sha256(piece.encode()).hexdigest()))
            total_chunks += 1
    selected = []
    consumed = 0
    for row in sorted(candidates, key=lambda row: (-row[0], row[5], row[3], row[2])):
        header = f"\nSOURCE {row[3]} OFFSET {row[2]}\n"
        size = len((header + row[4] + '\n').encode())
        if consumed + size <= budget:
            selected.append(row)
            consumed += size
    selected.sort(key=lambda row: (row[3], row[2]))
    content = "".join(f"\nSOURCE {row[3]} OFFSET {row[2]}\n{row[4]}\n" for row in selected)
    return content, {"total_chunks": total_chunks, "selected_chunks": len(selected),
                     "selected_bytes": consumed, "omitted_chunks": total_chunks - len(selected),
                     "locations": [{'source': row[3], 'offset': row[2], 'relevance': row[0]} for row in selected]}


def anomaly_evidence(inspection):
    entries = list(inspection.get('anomalies', []))
    entries.extend(entry for board in inspection['boards'] for entry in board.get('anomalies', []))
    unique = {json.dumps(entry, sort_keys=True, default=str): entry for entry in entries}
    groups = {}
    for key, entry in sorted(unique.items()):
        group_key = (str(entry['board']), str(entry['property']).split('.')[0])
        group = groups.setdefault(group_key, {'board': group_key[0], 'property_family': group_key[1],
                                             'count': 0, 'examples': []})
        group['count'] += 1
        if len(group['examples']) < 2:
            group['examples'].append({field: str(entry.get(field))[:350]
                                      for field in ('object', 'property', 'raw_value', 'reason', 'status')})
    selected = list(groups.values())[:24]
    return {'anomaly_count': len(unique), 'group_count': len(groups), 'groups': selected,
            'additional_groups': max(0, len(groups) - len(selected)),
            'complete_record': 'native-audit.json: native.anomalies and native.boards[].anomalies',
            'selection': 'Deterministic board/property groups with counts and two raw-value examples each. '
                         'When additional groups exist the native interpretation is incomplete beyond these examples; '
                         'use independent released evidence for checks requiring omitted objects.',
            'meaning': 'Omitted/uninterpreted objects, not an official-client validity verdict. '
                       'Only dependent checks need alternate evidence or explicit not established: <anomaly>.'}


def concise_native(inspection, comparisons):
    lines = [json.dumps({key: value for key, value in inspection.items() if key != "boards"})]
    for board in inspection["boards"]:
        lines.append(json.dumps({key: value for key, value in board.items()
                                 if key not in ("components", "nets", "schematics")}, ensure_ascii=False))
        lines.append("PCB COMPONENTS: ref | native-id | native mounting layer/side | fitted/default properties | pins | body bounds mm | through-hole pads")
        for reference, component in sorted(board["components"].items()):
            properties = component["properties"]
            brief = {key: properties[key] for key in ("Name", "Value", "Manufacturer Part", "DNP", "Description")
                     if key in properties}
            lines.append(f"{reference}|{component['id']}|layer={component['layer']}|"
                         f"mounting_side={component.get('mounting_side', 'unresolved')}|"
                         f"{json.dumps(brief, ensure_ascii=False)}|"
                         f"{json.dumps(component['pins'])}|pin_names={json.dumps(component.get('pin_names', {}))}|"
                         f"body={component['body_bounds_mm']}|through_hole_pads={json.dumps(component.get('through_hole_pads', {}))}")
            if component.get('body_measurement'):
                lines.append(json.dumps(component['body_measurement']))
        lines.append("NET METRICS: net | total routed mm | min width mm | via count | endpoints")
        for net, details in sorted(board["nets"].items()):
            lines.append(f"{net}|{details['length_mm']:.7f}|{details['minimum_width_mm']}|"
                         f"{details['vias']}|{','.join(details['endpoints'])}")
            if details.get('width_measurement'):
                lines.append(json.dumps(details['width_measurement']))
        lines.append("SCHEMATIC COMPONENTS AND NET GROUPS")
        for sheet in board["schematics"]:
            lines.append(json.dumps(sheet, ensure_ascii=False, separators=(",", ":")))
    lines.append("ORIGINAL COMPARISONS " + json.dumps(comparisons, ensure_ascii=False))
    return "\n".join(lines)

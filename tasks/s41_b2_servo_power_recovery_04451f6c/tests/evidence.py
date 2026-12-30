import collections
import csv
import io
import hashlib
import json
import math
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from native import digest
from scan_pages import render_sheet, sample_pages, save_bounded
from discovery import decode, discover_files, fabrication_format, fabrication_bucket, needs_visual_review, TEXT_SUFFIXES
from table_audit import assembly_readback, bounded_row, column_key, comparison_readback, comparison_snippets, component_coverage, placement_readback, reference_members


KEYWORDS = {
    'A1': 'diagnosis cause hypothesis discriminate historical noise whine hot inductor observation',
    'A2': 'shunt sense sampling phase sharing threshold limit tolerance saturation inductor ripple revert reversed',
    'A3': 'mosfet bridge vgs vds loss ringing shoot source drain gate stress recovery voltage rollback',
    'A4': 'gate ho hol lo lol resistance resistor drive current edge slew turn overlap shoot ringing rollback',
    'A5': 'compensation loop phase gain stability margin crossover pulse step capacitor pole zero ESR model',
    'A6': 'auxiliary 5v vccx bias startup start sequencing input inhibit logic retention dependency regulator',
    'A7': 'issued revised reverted rollback conditions comparison evidence history prediction variant',
    'B1': 'layout loop copper bypass bootstrap gate return decoupling width length via power',
    'B2': 'sense kelvin tap analog reference AGND differential noise return separation phase',
    'B3': 'copper outline mounting holes stack placement fabrication footprint current manufacturability enclosure',
    'C1': 'branch switch efuse trip protection overload fault imon current disable enable independent reset retry',
    'C2': 'uart ttl half duplex tx rx data H5 pin mapping released 1mbit off injection default STM32',
    'C3': 'H4 CAN FD SYNC termination enable fault presence shield drain SWD debug harness logic',
    'D1': 'native schematic PCB BOM fitted value topology netlist revision hash pin pad discrepancy',
    'D2': 'fabrication gerber drill assembly placement DRC copper routing netlist error production release',
    'D3': 'nominal edge 20 24 26 load 8 12 pulse 100ms model simulation calculation reproducible measured',
    'E1': 'first article sequence threshold test stop temperature acoustic spectral load inhibit restart branch fault trip short retention interface transmit receive released contention SYNC buses',
    'E2': 'reproduce provenance source prediction observation historical hold pending qualification release variant',
}


def paragraphs(text, path):
    sections = re.split(r'\n\s*\n', text)
    output = []
    offset = 0
    for section in sections:
        if section.strip():
            start = 0
            while start < len(section):
                end = min(start + 6000, len(section))
                if end < len(section):
                    boundary = section.rfind('\n', start + 3000, end)
                    if boundary < 0:
                        boundary = section.rfind('. ', start + 3000, end)
                    if boundary >= 0:
                        end = boundary + 1
                output.append((f'{path}:text-offset~{offset + start}', section[start:end]))
                start = end
        offset += len(section) + 2
    return output


def read_text(path):
    data = path.read_bytes()
    encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    return data.decode(encoding, errors='replace')


def tabular_summary(text, label, delimiter=','):
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    fields = reader.fieldnames or []
    rows = list(reader)
    numeric = {}
    categories = collections.defaultdict(set)
    samples = []
    count = 0
    nonfinite = []
    case_field = next((field for field in fields if field.lower().strip() in ('case', 'scenario', 'variant', 'design', 'configuration')), None)
    cases = {}
    for row in rows:
        count += 1
        if count <= 8:
            samples.append(row)
        case = None
        if case_field and (row.get(case_field) in cases or len(cases) < 24):
            case = cases.setdefault(row.get(case_field), {'rows': 0, 'numeric_min_max': {}, 'first_row': row})
            case['rows'] += 1
        for key, value in row.items():
            if not key or not isinstance(value, str) or not value.strip():
                continue
            try:
                number = float(value)
            except ValueError:
                if len(categories[key]) < 24 and len(value) < 80:
                    categories[key].add(value)
                continue
            if not math.isfinite(number):
                if len(nonfinite) < 10:
                    nonfinite.append([count, key, value])
                continue
            bounds = numeric.setdefault(key, [number, number])
            bounds[0] = min(bounds[0], number)
            bounds[1] = max(bounds[1], number)
            if case is not None:
                case_bounds = case['numeric_min_max'].setdefault(key, [number, number])
                case_bounds[0] = min(case_bounds[0], number)
                case_bounds[1] = max(case_bounds[1], number)
    return {'file': label, 'columns': fields, 'rows': count, 'numeric_min_max': numeric,
            'categorical_examples': {key: sorted(values) for key, values in categories.items()},
            'first_rows': samples, 'nonfinite_cells': nonfinite, 'case_field': case_field, 'case_summaries': cases,
            'comparison_readback': comparison_readback(rows, fields)}


def table_snippets(summary, label):
    base = {key: value for key, value in summary.items() if key not in ('case_summaries', 'comparison_readback')}
    result = paragraphs(json.dumps(base, indent=2, ensure_ascii=False), label + ':computed-table-summary')
    for case, values in summary['case_summaries'].items():
        result.extend(paragraphs(json.dumps(values, indent=2, ensure_ascii=False), label + ':computed-case:' + str(case)))
    if summary['comparison_readback']:
        result.extend(comparison_snippets(summary['comparison_readback'], label, summary['columns']))
    return result


def collect_files(root, stage):
    inventory = []
    snippets = []
    tables = []
    raw_tables = []
    table_errors = []
    images = []
    pdf_pages = []
    fabrication = []
    fabrication_inputs = []
    entries, selected_labels, role_selection = discover_files(root)
    selected = [root / label for label in selected_labels]
    for entry in entries:
        inventory.append({key: entry[key] for key in ('path', 'bytes', 'scores', 'indexed', 'comparison_declared', 'declared_roles', 'index_locations', 'identity_resolution')})
    by_path = {entry['path']: entry for entry in inventory}
    for path in selected:
        label = str(path.relative_to(root))
        comparison_declared = by_path[label]['comparison_declared']
        suffix = path.suffix.lower()
        with path.open('rb') as stream:
            sample = decode(stream.read(4096))
        artwork_kind = fabrication_format(sample)
        if artwork_kind:
            fabrication_inputs.append({'label': label, 'data': path.read_bytes(), 'kind': artwork_kind, 'comparison_declared': comparison_declared})
            fabrication.append({'file': label, 'kind': artwork_kind, 'bytes': path.stat().st_size})
        elif suffix in TEXT_SUFFIXES or (
                'calculation' in by_path[label]['scores'] and suffix not in {'.pdf', '.zip', '.xlsx', '.epro2'}
                and '\x00' not in sample and '\ufffd' not in sample[:-1]):
            text = read_text(path)
            if suffix in ('.csv', '.tsv'):
                first_line = text.splitlines()[0] if text.splitlines() else ''
                delimiter = '\t' if suffix == '.tsv' or first_line.count('\t') > first_line.count(',') else ','
                summary = tabular_summary(text, label, delimiter)
                tables.append(summary)
                raw_tables.append((label, list(csv.DictReader(io.StringIO(text), delimiter=delimiter))))
                snippets.extend(table_snippets(summary, label))
                if len(text) <= 20000:
                    snippets.extend(paragraphs(text, label))
            elif suffix == '.json':
                snippets.extend(paragraphs(text, label))
            else:
                snippets.extend(paragraphs(text, label))
        elif suffix == '.pdf':
            import fitz
            try:
                document = fitz.open(path)
            except fitz.FileDataError:
                snippets.append((label, 'Confirmed unreadable PDF'))
                continue
            for page_number in range(len(document)):
                page = document[page_number]
                text = page.get_text()
                snippets.extend(paragraphs(text, f'{label}:page{page_number + 1}'))
                pdf_pages.append((path, page_number, text))
            document.close()
        elif suffix == '.xlsx':
            import openpyxl
            try:
                workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
                expressions = openpyxl.load_workbook(path, read_only=True, data_only=False)
            except (BadZipFile, openpyxl.utils.exceptions.InvalidFileException, ParseError):
                snippets.append((label, 'Confirmed unreadable XLSX'))
                table_errors.append({'file': label, 'error': 'Confirmed unreadable XLSX'})
                continue
            for sheet in workbook.worksheets:
                buffer = io.StringIO()
                writer = csv.writer(buffer)
                # Keep table audits on cached data only. Send a separate, located
                # model readback so an empty cache never erases a formula.
                model = []
                has_formula = False
                for cached, cells in zip(sheet.values, expressions[sheet.title].rows, strict=True):
                    writer.writerow(cached)
                    row = []
                    for cell, value in zip(cells, cached, strict=True):
                        if cell.value is None:
                            continue
                        if cell.data_type == 'f':
                            has_formula = True
                            formula = getattr(cell.value, 'text', cell.value)
                            row.append(f'{cell.coordinate} formula {formula} [cached={value!r}]')
                        else:
                            row.append(f'{cell.coordinate}={cell.value!r}')
                    if row:
                        model.append(' | '.join(row))
                if has_formula:
                    snippets.extend(paragraphs('\n'.join(model), f'{label}:{sheet.title}:model-cells'))
                summary = tabular_summary(buffer.getvalue(), f'{label}:{sheet.title}')
                tables.append(summary)
                raw_tables.append((f'{label}:{sheet.title}', list(csv.DictReader(io.StringIO(buffer.getvalue())))))
                snippets.extend(table_snippets(summary, f'{label}:{sheet.title}'))
            workbook.close()
            expressions.close()
        elif suffix in ('.png', '.jpg', '.jpeg', '.webp') and len(images) < 4:
            from PIL import Image, UnidentifiedImageError
            data = path.read_bytes()
            try:
                image = Image.open(io.BytesIO(data))
                image.load()
            except (UnidentifiedImageError, OSError, SyntaxError):
                snippets.append((label, 'Confirmed unreadable image'))
                continue
            with image:
                image.thumbnail((1600, 1600))
                target = stage / f'document-{len(images)}.png'
                images.append(save_bounded(image.convert('RGB'), target))
        elif suffix == '.zip':
            try:
                with ZipFile(path) as archive:
                    members = archive.infolist()
                    entry = {'file': label, 'member_count': len(members), 'artwork_members': [], 'other_member_count': 0}
                    artwork_candidates = collections.defaultdict(list)
                    for member in sorted(members, key=lambda member: member.filename):
                        if member.is_dir():
                            continue
                        with archive.open(member) as stream:
                            sample = stream.read(4096).decode('utf-8', errors='replace')
                        kind = fabrication_format(sample)
                        if kind:
                            bucket = fabrication_bucket(sample, member.filename)
                            artwork_candidates[bucket].append((member, kind))
                        else:
                            entry['other_member_count'] += 1
                            if Path(member.filename).suffix.lower() in ('.txt', '.md'):
                                snippets.extend(paragraphs(archive.read(member).decode('utf-8-sig', errors='replace'), label + '::' + member.filename))
                    for bucket, candidates in sorted(artwork_candidates.items()):
                        maximum = 48 if bucket == 'unassigned' else 2
                        ranked = sorted(candidates, key=lambda pair: (-pair[0].file_size, pair[0].CRC))
                        for member, kind in ranked[:maximum]:
                            fabrication_inputs.append({'label': label + '::' + member.filename, 'data': archive.read(member), 'kind': kind, 'comparison_declared': comparison_declared})
                            entry['artwork_members'].append({'member': member.filename, 'bytes': member.file_size, 'kind': kind, 'role': bucket})
                        if len(candidates) > maximum:
                            entry.setdefault('omitted_duplicate_role_members', {})[bucket] = len(candidates) - maximum
                    fabrication.append(entry)
            except BadZipFile:
                fabrication.append({'file': label, 'error': 'Confirmed invalid ZIP'})
    criterion_images = {}
    grouped_artwork = collections.defaultdict(dict)
    for entry in fabrication_inputs:
        bucket = fabrication_bucket(entry['data'][:4096].decode('utf-8', errors='replace'), entry['label'])
        checksum = hashlib.sha256(entry['data']).hexdigest()
        previous = grouped_artwork[bucket].get(checksum)
        if previous is None or (previous.get('comparison_declared') and not entry.get('comparison_declared')):
            grouped_artwork[bucket][checksum] = entry
    fabrication_inputs = []
    artwork_selection = {}
    for bucket, candidates in sorted(grouped_artwork.items()):
        maximum = 48 if bucket == 'unassigned' else 2
        chosen = sorted(candidates.items(), key=lambda pair: (pair[1].get('comparison_declared', False), -len(pair[1]['data']), pair[0]))[:maximum]
        fabrication_inputs.extend(entry for checksum, entry in chosen)
        artwork_selection[bucket] = {'selected': [entry['label'] for checksum, entry in chosen],
                                     'omitted_distinct_same_role': len(candidates) - len(chosen)}
    scans = [{'source': f'{path.relative_to(root)}:page{number + 1}', 'path': path, 'page': number}
             for path, number, text in pdf_pages if needs_visual_review(text)]
    pages = sample_pages(scans, 36)
    sheets = {}
    for start in range(0, len(pages), 4):
        group = pages[start:start + 4]
        target = stage / f'scans-{start // 4 + 1}.jpg'
        sheets[render_sheet(group, target)] = [entry['source'] for entry in group]
    searchable = [item for item in pdf_pages if not needs_visual_review(item[2])]
    rendered_pages = {}
    page_selection = {}
    for identifier in (key for key in KEYWORDS if not key.startswith('gate_')):
        keywords = KEYWORDS[identifier].split()
        ranked = sorted(searchable, key=lambda item: (-sum(item[2].lower().count(word) for word in keywords), str(item[0]), item[1]))
        chosen = ranked[:2]
        criterion_images[identifier] = list(images[:2]) + list(sheets)
        page_selection[identifier] = {
            'scan_panels_in_reading_order': {Path(name).name: labels for name, labels in sheets.items()},
            'omitted_low_text_pages': len(scans) - len(pages),
            'ranked_pages': {}}
        for path, page_number, text in chosen:
            key = (str(path), page_number)
            if key not in rendered_pages:
                import fitz
                with fitz.open(path) as document:
                    page = document[page_number]
                    scale = min(1.5, 1600 / max(page.rect.width, page.rect.height))
                    target = stage / f'indexed-page-{len(rendered_pages)}.png'
                    from PIL import Image
                    pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
                    rendered_pages[key] = save_bounded(Image.frombytes('RGB', (pixmap.width, pixmap.height),
                                                                       pixmap.samples), target)
            criterion_images[identifier].append(rendered_pages[key])
            page_selection[identifier]['ranked_pages'][Path(rendered_pages[key]).name] = (
                f'{path.relative_to(root)}:page{page_number + 1}')
    return {'inventory': inventory, 'selected_files': [str(path.relative_to(root)) for path in selected],
            'snippets': snippets, 'tables': tables, 'raw_tables': raw_tables, 'table_errors': table_errors, 'images': images,
            'criterion_images': criterion_images, 'pdf_page_selection': page_selection, 'fabrication': fabrication,
            'fabrication_inputs': fabrication_inputs, 'artwork_selection': artwork_selection, 'role_selection': role_selection}


def select_text(snippets, criterion, budget=28000):
    keywords = KEYWORDS[criterion].lower().split()
    ranked = []
    for index, (location, text) in enumerate(snippets):
        lower = (location + ' ' + text).lower()
        relevance = sum(min(3, len(re.findall(r'(?<![a-z])' + re.escape(word) + r'(?![a-z])', lower))) for word in keywords)
        ranked.append((-relevance, index, location, text))
    selected = []
    used = 0
    source_counts = collections.Counter()
    balanced = []
    for negative_relevance, index, location, text in sorted(ranked):
        source = location.split(':')[0]
        balanced.append((negative_relevance / (1 + .5 * source_counts[source]), index, location, text))
        source_counts[source] += 1
    for negative_relevance, index, location, text in sorted(balanced):
        block = f'\n[{location}]\n{text}\n'
        if used + len(block) <= budget:
            selected.append((index, block))
            used += len(block)
    return ''.join(block for index, block in sorted(selected))


def compact_native(native, criterion, limit=18000):
    lines = []
    keywords = KEYWORDS[criterion].lower().split()
    for reference, part in native['parts'].items():
        attrs = part['attributes']
        pins = {terminal[len(reference) + 1:]: net for terminal, net in native['pcb_pins'].items() if terminal.startswith(reference + '.')}
        line = json.dumps([reference, attrs.get('Value', ''), attrs.get('Manufacturer Part', attrs.get('Name', '')), pins], ensure_ascii=False)
        score = sum(word in line.lower() for word in keywords)
        if criterion.startswith(('A', 'B')) and any(word in line.lower() for word in ('lm5143', 'cs1', 'cs2', 'lm_', 'vact', 'pgh', 'vcc', 'comp', 'sw1', 'sw2')):
            score += 5
        if criterion.startswith('C') and reference.startswith(('U', 'CN', 'J', 'H')):
            score += 3
        lines.append((-score, reference, line))
    output = []
    used = 0
    for score, reference, line in sorted(lines):
        if used + len(line) <= limit:
            output.append(line)
            used += len(line)
    return '\n'.join(output)


def check_export_tables(collected, native, issued=None):
    findings = []
    for filename, rows in collected['raw_tables']:
        if not rows:
            findings.append({'file': filename, 'row_count': 0, 'status': 'Confirmed empty table'})
            continue
        normalized = {column_key(column): column for column in rows[0] if column}
        inventory_entry = next((entry for entry in collected['inventory'] if filename == entry['path'] or filename.startswith(entry['path'] + ':')), {})
        role = 'declared comparison' if inventory_entry.get('comparison_declared') else 'released or unspecified; use report index and both native comparisons below'
        first_finding = len(findings)
        reference_key = next((normalized[key] for key in ('designator', 'reference', 'ref', 'refdes', 'references', 'designators', 'component') if key in normalized), None)
        pin_key = next((normalized[key] for key in ('pin', 'pinnumber', 'pad', 'padnumber', 'number', 'terminal') if key in normalized), None)
        net_key = next((normalized[key] for key in ('pcbnet', 'net', 'netname', 'signal') if key in normalized), None)
        value_key = next((normalized[key] for key in ('value', 'partvalue', 'componentvalue', 'nominalvalue') if key in normalized), None)
        termination_key = next((normalized[key] for key in ('referencetermination', 'boardterminal', 'termination', 'terminal') if key in normalized), None)
        known_pins = {**(issued['pcb_pins'] if issued else {}), **native['pcb_pins']}
        known_parts = native['parts'].keys() | (issued['parts'].keys() if issued else set())
        known_nets = set(known_pins.values())

        def inferred_column(predicate, excluded=()):
            ranked = sorted(((sum(predicate(str(row.get(column, ''))) for row in rows), column)
                             for column in normalized.values() if column not in excluded), reverse=True)
            return ranked[0][1] if ranked and ranked[0][0] >= max(1, .6 * len(rows)) else None

        full_terminal_key = inferred_column(lambda value: value in known_pins)
        if reference_key is None:
            reference_key = inferred_column(lambda value: value in known_parts)
        if net_key is None:
            net_key = inferred_column(lambda value: value in known_nets, (reference_key, full_terminal_key))
        if reference_key and pin_key is None:
            ranked = sorted(((sum(f'{row.get(reference_key)}.{row.get(column)}' in known_pins for row in rows), column)
                             for column in normalized.values() if column not in (reference_key, net_key)), reverse=True)
            if ranked and ranked[0][0] >= max(1, .6 * len(rows)):
                pin_key = ranked[0][1]
        if net_key is None and full_terminal_key:
            remaining = [column for column in normalized.values() if column != full_terminal_key]
            if len(remaining) == 1:
                net_key = remaining[0]
        if net_key is None and reference_key and pin_key:
            remaining = [column for column in normalized.values() if column not in (reference_key, pin_key)]
            if len(remaining) == 1:
                net_key = remaining[0]
        connector_key = normalized.get('boardconnector')
        contact_key = normalized.get('contactnumber')
        if connector_key and contact_key and net_key:
            readback = []
            named_mismatches = []
            canonical_names = set(native['pcb_pins'].values())
            for row in rows:
                terminal = f'{row[connector_key]}.{row[contact_key]}'
                declared = row.get(net_key, '')
                observed = native['pcb_pins'].get(terminal)
                finding = {'terminal': terminal, 'declared_signal': declared, 'native_net': observed, 'submitted_wiring': bounded_row(row)}
                readback.append(finding)
                if declared in canonical_names and observed != declared:
                    named_mismatches.append(finding)
            findings.append({'file': filename, 'mating_terminal_readback': readback[:48],
                             'mating_named_net_mismatch_count': len(named_mismatches),
                             'mating_named_net_mismatch_examples': named_mismatches[:16]})
        endpoint_keys = [column for column in normalized.values()
                         if any(str(row.get(column, '')) in native['pcb_pins'] for row in rows)]
        if termination_key and termination_key not in endpoint_keys:
            endpoint_keys.append(termination_key)
        if net_key and ('mating_assembly' in inventory_entry.get('scores', {}) or termination_key):
            canonical_names = set(native['pcb_pins'].values())
            readback = []
            named_mismatches = []
            for row in rows:
                for endpoint_key in endpoint_keys:
                    terminal = row.get(endpoint_key, '')
                    declared = row.get(net_key, '')
                    observed = native['pcb_pins'].get(terminal)
                    finding = {'terminal': terminal, 'endpoint_column': endpoint_key, 'declared_signal': declared,
                               'native_net': observed, 'submitted_wiring': bounded_row(row)}
                    readback.append(finding)
                    if terminal in native['pcb_pins'] and declared in canonical_names and observed != declared:
                        named_mismatches.append(finding)
            findings.append({'file': filename, 'mating_terminal_readback': readback[:48],
                             'mating_named_net_mismatch_count': len(named_mismatches),
                             'mating_named_net_mismatch_examples': named_mismatches[:16],
                             'scope': 'Endpoint columns are identified from actual native terminal values, not fixed headers. A named mismatch requires a known PCB terminal and canonical signal. Unknown endpoints and aliases require semantic review of the complete wiring readback, not literal-name rejection.'})
        if net_key and (full_terminal_key or (reference_key and pin_key)):
            exported = {(row[full_terminal_key] if full_terminal_key else f'{row[reference_key]}.{row[pin_key]}'): row[net_key] for row in rows}
            terminal_rows = collections.defaultdict(set)
            for row in rows:
                terminal_rows[row[full_terminal_key] if full_terminal_key else f'{row[reference_key]}.{row[pin_key]}'].add(row[net_key])
            conflicts = {terminal: sorted(str(net) for net in nets) for terminal, nets in terminal_rows.items() if len(nets) > 1}
            native_groups = collections.defaultdict(set)
            export_groups = collections.defaultdict(set)
            common_terminals = native['pcb_pins'].keys() & exported.keys()
            for terminal in common_terminals:
                native_groups[native['pcb_pins'][terminal]].add(terminal)
                export_groups[exported[terminal]].add(terminal)
            topology_conflicts = [terminal for terminal in common_terminals if native_groups[native['pcb_pins'][terminal]] != export_groups[exported[terminal]]]
            discrepancies = [[terminal, native['pcb_pins'][terminal], exported.get(terminal)] for terminal in sorted(native['pcb_pins'].keys() - exported.keys() | set(topology_conflicts))]
            findings.append({'file': filename, 'export_terminal_rows': len(rows), 'native_connected_terminals': len(native['pcb_pins']),
                             'duplicate_conflicting_terminals': dict(list(sorted(conflicts.items()))[:16]), 'duplicate_conflicting_terminal_count': len(conflicts),
                             'mismatch_count': len(discrepancies), 'mismatch_examples': discrepancies[:24],
                             'absent_native_terminal_count': sum(terminal not in exported for terminal in native['pcb_pins']),
                             'conflicting_present_terminal_count': len(topology_conflicts),
                             'net_label_difference_count': sum(exported[terminal] != native['pcb_pins'][terminal] for terminal in common_terminals),
                             'canonical_named_net_mismatch_count': sum(exported[terminal] in set(native['pcb_pins'].values()) and exported[terminal] != native['pcb_pins'][terminal] for terminal in common_terminals),
                             'identified_columns': {'reference': reference_key, 'pin': pin_key, 'terminal': full_terminal_key, 'net': net_key},
                             'scope': 'Peer-group topology, missing coverage and label differences are separate. Equivalent net aliases do not constitute opens; check functional aliases against the report. A partial warning/analysis table need not cover the whole board. Require full coverage from the released connectivity deliverable, not every supporting table.'})
            if issued:
                findings[-1]['issued_comparison'] = {'native_connected_terminals': len(issued['pcb_pins']),
                    'matching_terminals': sum(exported.get(terminal) == net for terminal, net in issued['pcb_pins'].items())}
                findings[-1]['released_matching_terminals'] = len(native['pcb_pins']) - len(discrepancies)
        if reference_key and value_key:
            discrepancies = []
            missing_values = []
            expanded = [(reference, row) for row in rows for reference in reference_members(row[reference_key], native['parts'])]
            for reference, row in expanded:
                if reference not in native['parts']:
                    continue
                exported = row[value_key]
                fitted = native['parts'][reference]['attributes'].get('Value', '')
                if fitted and not exported:
                    missing_values.append([reference, fitted])
                if exported and fitted and exported != fitted:
                    numeric_fitted = resistance_ohms(native['parts'][reference]['attributes'])
                    numeric_exported = resistance_value(exported, typed=True) if numeric_fitted is not None else value_si(exported)
                    conflicting_ratings = False
                    if numeric_fitted is not None:
                        fitted_ratings, exported_ratings = resistance_ratings(fitted), resistance_ratings(exported)
                        conflicting_ratings = any(not math.isclose(fitted_ratings[unit], exported_ratings[unit], rel_tol=1e-8)
                                                  for unit in fitted_ratings.keys() & exported_ratings.keys())
                    if numeric_fitted is None:
                        numeric_fitted = value_si(fitted)
                    if conflicting_ratings or numeric_exported is None or numeric_fitted is None or not math.isclose(numeric_exported, numeric_fitted, rel_tol=1e-8):
                        discrepancies.append([reference, fitted, exported])
            findings.append({'file': filename, 'value_mismatch_count': len(discrepancies), 'mismatch_examples': discrepancies[:24],
                             'blank_value_count_where_native_has_value': len(missing_values), 'blank_value_examples': missing_values[:16],
                             'component_coverage': component_coverage(rows, reference_key, native)})
        if reference_key:
            assembly = assembly_readback(rows, normalized, reference_key, native)
            if assembly is not None:
                findings.append({'file': filename, 'assembly': assembly})
        if reference_key and not pin_key and not full_terminal_key:
            placement = placement_readback(rows, normalized, reference_key, native)
            if placement is not None:
                findings.append({'file': filename, 'placement': placement, 'component_coverage': component_coverage(rows, reference_key, native)})
        if first_finding == len(findings):
            findings.append({'file': filename, 'row_count': len(rows), 'status': 'Schema requires semantic review; no independent match established',
                             'columns': list(rows[0]), 'first_rows': [bounded_row(row) for row in rows[:3]]})
        for finding in findings[first_finding:]:
            finding['revision_role'] = role
    return findings


def value_si(value):
    text = re.sub(r'ohms?', '', str(value).strip(), flags=re.I).replace('Ω', '').replace(' ', '').replace('μ', 'µ')
    embedded = re.fullmatch(r'(\d+)([RrpkKmnMuµ])(\d+)', text)
    if embedded:
        whole, marker, fraction = embedded.groups()
        text = whole + '.' + fraction + ('' if marker in 'Rr' else marker)
    matched = re.fullmatch(r'([0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?|\.[0-9]+)([pnumkKMµ]?)(?:[FfHhRr])?', text)
    if not matched:
        return None
    number, suffix = matched.groups()
    result = float(number) * {'': 1, 'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'µ': 1e-6, 'm': 1e-3, 'k': 1e3, 'K': 1e3, 'M': 1e6}[suffix]
    return result if math.isfinite(result) else None


def resistance_value(value, typed=False):
    text = str(value).strip().replace('μ', 'µ')
    number = r'(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?'
    unit = r'(?:[pnumkKMµ]?\s*(?i:ohms?)|[pnumkKMµ]?\s*Ω|[Rr]|(?i:milliohms?|microohms?))'
    matched = re.fullmatch(r'(?P<value>(?:\d*[Rr]\d+|\d+[pkKmnMuµ]\d+|' + number + r'\s*(?:' + unit + r'|[pnumkKMµ])?))(?P<ratings>.*)', text)
    if not matched:
        return None
    token, ratings = matched.group('value', 'ratings')
    rating = r'(?:(?:±|\+/-)?\s*' + number + r'(?:/\d+)?\s*(?:[munµkK]?[Ww]|%|[kK]?[Vv]|(?i:ppm/(?:K|°C))))'
    if ratings and not re.fullmatch(r'(?:[\s,;()/]+|' + rating + r')*', ratings):
        return None
    explicit = re.search(r'(?i:ohm)|Ω|[Rr]', token)
    if not typed and not explicit:
        return None
    token = re.sub(r'(?i:milliohms?)', 'm', token)
    token = re.sub(r'(?i:microohms?)', 'µ', token)
    token = re.sub(r'^[Rr](?=\d)', '0R', token)
    return value_si(token)


def resistance_ohms(attributes):
    declared_type = ' '.join(str(attributes.get(key, '')) for key in ('Type', 'Component Type'))
    if re.search(r'capacitor|inductor|transistor|diode|mosfet', declared_type, re.I):
        return None
    description = ' '.join(str(attributes.get(key, '')) for key in ('Type', 'Component Type', 'Description', 'LCSC Part Name', 'Name', 'DeviceName'))
    typed = bool(re.search(r'\bres(?:istor)?(?:\b|_)|shunt|ohm|Ω', description, re.I))
    typed = typed or bool(re.fullmatch(r'R(?:\d[\w.-]*|[_-]\w+)', str(attributes.get('Designator', '')), re.I))
    specified = resistance_value(attributes['Resistance'], typed=True) if attributes.get('Resistance') not in (None, '') else None
    value = resistance_value(attributes.get('Value', ''), typed=typed or specified is not None)
    if specified is not None and value is not None and not math.isclose(specified, value, rel_tol=1e-8):
        return None
    return specified if specified is not None else value


def resistance_ratings(value):
    ratings = {}
    for number, denominator, prefix, unit in re.findall(r'(?<![\w.])(\d+(?:\.\d*)?)(?:/(\d+))?\s*([munµkK]?)([WwVv%])', str(value)):
        if denominator and float(denominator) == 0:
            continue
        ratings[unit.upper()] = float(number) / float(denominator or 1) * {'': 1, 'm': .001, 'u': 1e-6, 'µ': 1e-6, 'n': 1e-9, 'k': 1e3, 'K': 1e3}[prefix]
    return ratings


def electrical_audit(native):
    result = {'scope': 'Independent arithmetic screens from fitted native values, not bench observations or universal design requirements.', 'controllers': []}
    passives = []
    for reference, part in native['parts'].items():
        value = resistance_ohms(part['attributes'])
        pins = {terminal.rsplit('.', 1)[1]: net for terminal, net in native['pcb_pins'].items() if terminal.startswith(reference + '.')}
        if value is not None:
            passives.append((reference, value, pins))
    for reference, part in native['parts'].items():
        if 'LM5143' not in str(part['attributes']):
            continue
        pins = {terminal.rsplit('.', 1)[1]: net for terminal, net in native['pcb_pins'].items() if terminal.startswith(reference + '.')}
        found = {'reference': reference, 'pins': pins, 'sense_networks': [], 'drive_legs': []}
        for positive, negative in [('27', '26'), ('4', '5')]:
            shunts = [(name, resistance) for name, resistance, terminals in passives if 0 < resistance < .1 and set(terminals.values()) == {pins.get(positive), pins.get(negative)}]
            for name, resistance in shunts:
                found['sense_networks'].append({'sense_pins': [positive, negative], 'shunt': name, 'ohms': resistance,
                                               'nominal_threshold_A_at_73mV': .073 / resistance,
                                               'static_threshold_window_A_at_66_80mV_and_1pct': [.066 / (resistance * 1.01), .080 / (resistance * .99)],
                                               'shunt_W_at_4A': 16 * resistance,
                                               'differential_error_A_per_1mV': .001 / resistance})
        for pin in ('22', '23', '18', '19', '9', '8', '12', '13'):
            for name, resistance, terminals in passives:
                if 0 < resistance <= 50 and pins.get(pin) in terminals.values():
                    found['drive_legs'].append({'pin': pin, 'resistor': name, 'ohms': resistance,
                                              'hypothetical_gate_current_A_at_2V_over_3ohm_plus_R': 2 / (3 + resistance)})
        result['controllers'].append(found)
    return result

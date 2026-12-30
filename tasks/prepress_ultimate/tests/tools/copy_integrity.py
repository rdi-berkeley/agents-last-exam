"""Associate live copy by its printed neighbourhood and compare complete fields."""

import heapq
import re
import unicodedata

import fitz


def normalize_copy(text):
    text = unicodedata.normalize('NFKC', text)
    text = text.translate(str.maketrans({'’': "'", '‘': "'", '“': '"', '”': '"',
                                        '‑': '-', '‐': '-', '–': '-', '—': '-', '\u00ad': ''}))
    return text.casefold()


def resolve_wraps(text, approved='', native='', keep_lines=False):
    """Resolve only printed line-end breaks against the corresponding editable word.

    Match a whole compound in one pass: a literal hyphen and several discretionary
    breaks can occur in the same word. Never manufacture letters or internal dashes.
    """
    text = normalize_copy(re.sub(r'\u00ad([ \t]*\n)', r'-\1', text))
    if not re.search(r'-[ \t]*\n', text):
        return text
    source = normalize_copy(re.sub(r'\u00ad[ \t]*\n[ \t]*', '', native or approved))
    # A hard hyphen at an explicit paragraph or frame boundary remains literal.
    source = re.sub(r'-[ \t]*\n[ \t]*', '-', source)
    spellings = {}
    for word in re.findall(r'\w+(?:-\w+)*', source):
        spellings.setdefault(word.replace('-', ''), []).append(word)
    seen = {}

    def resolve(match):
        word = match.group()
        key = ''.join(re.findall(r'\w+', word))
        ordinal = seen.get(key, 0)
        seen[key] = ordinal + 1
        if '\n' not in word or key not in spellings:
            return word
        choices = spellings[key]
        spelling = choices[min(ordinal, len(choices) - 1)]
        # Compare every printed segment to this spelling. A dash can disappear
        # only at the end of a printed line, never inside a printed segment.
        pieces = re.split(r'-[ \t]*\n[ \t]*', word)
        out = pieces[:1]
        offset = len(pieces[0])
        if not spelling.startswith(pieces[0]):
            return word
        for piece in pieces[1:]:
            if spelling.startswith('-', offset):
                out.append('-')
                offset += 1
            if not spelling.startswith(piece, offset):
                return word
            if keep_lines:
                out.append('\n')
            out.append(piece)
            offset += len(piece)
        return ''.join(out)

    return re.sub(r'\w+(?:-(?:[ \t]*\n[ \t]*)?\w+)*', resolve, text)


def copy_tokens(text, approved='', native=''):
    return re.findall(r'\w+|[^\w\s]', resolve_wraps(text, approved, native))


def character_gap(previous, current, direction):
    previous_char, previous_span = previous
    char, span = current
    size = min(span.get('size', 0), previous_span.get('size', 0))
    if (size <= 0 or 'bbox' not in char or 'bbox' not in previous_char
            or char['c'].isspace() or previous_char['c'].isspace()):
        return None
    if tuple(direction) == (1, 0):
        gap = char['bbox'][0] - previous_char['bbox'][2]
    else:
        first = fitz.recover_char_quad(direction, previous_span, previous_char)
        second = fitz.recover_char_quad(direction, span, char)
        project = lambda point: point.x * direction[0] + point.y * direction[1]
        gap = min(map(project, second)) - max(map(project, first))
    return gap / size


def line_characters(line):
    """Recover word gaps relative to ordinary tracking, never from span breaks."""
    characters = [(char, span) for span in line['spans'] for char in span['chars']
                  if not (char['c'].isspace() and char.get('synthetic', False))]
    gaps = [None] + [character_gap(previous, current, line.get('dir', (1, 0)))
                     for previous, current in zip(characters, characters[1:])]
    measured = sorted(gap for gap in gaps if gap is not None)
    tracking = max(0, measured[len(measured) // 2]) if len(measured) >= 3 else 0
    for (char, span), gap in zip(characters, gaps):
        if gap is not None and gap > tracking + .15:
            origin = char.get('origin', char['bbox'][:2])
            yield {'c': ' ', 'origin': origin, 'bbox': (*origin, *origin)}, span
        yield char, span


def line_text(line):
    return ''.join(char['c'] for char, span in line_characters(line))


def raw_text(raw):
    return '\n'.join(line_text(line) for block in raw['blocks'] for line in block.get('lines', []))


def line_glyph_bounds(line):
    boxes = [fitz.Rect(char['bbox']) for span in line['spans'] for char in span['chars']
             if not char['c'].isspace()]
    if not boxes:
        return fitz.Rect(line['bbox'])
    bounds = boxes[0]
    for box in boxes[1:]:
        bounds |= box
    return bounds


def exact_occurrences(tokens, expected):
    return [offset for offset in range(len(tokens) - len(expected) + 1)
            if tokens[offset:offset + len(expected)] == expected] if expected else []


def header_ranges(tokens):
    ranges = []
    for position, token in enumerate(tokens):
        if token == '£' and position + 1 < len(tokens) and tokens[position + 1].isdigit():
            end = position + 2
            while end + 1 < len(tokens) and tokens[end] in (',', '.') and tokens[end + 1].isdigit():
                end += 2
            ranges.append(('price', position, end))
        if (token == 'hh' and position + 2 < len(tokens)
                and tokens[position + 1] == '-' and tokens[position + 2].isdigit()):
            ranges.append(('sku', position, position + 3))
    return ranges


def description_without_headers(tokens, expected, ranges):
    separators = {'·', '•', '|', '(', ')', '[', ']'}
    endings = {}
    for start, end in ranges:
        endings.setdefault(start, set()).add(end)
        while start and tokens[start - 1] in separators:
            start -= 1
        while end < len(tokens) and tokens[end] in separators:
            end += 1
        endings.setdefault(start, set()).add(end)
    reachable = {0: {0}}
    for position, token in enumerate(tokens):
        for matched in tuple(reachable.pop(position, ())):
            if matched < len(expected) and token == expected[matched]:
                reachable.setdefault(position + 1, set()).add(matched + 1)
            for end in endings.get(position, ()):
                reachable.setdefault(end, set()).add(matched)
    return len(expected) in reachable.get(len(tokens), ())


def complete_fields(raw, row):
    approved = ' '.join(row[key] for key in ('name', 'price', 'sku', 'description'))
    native = raw.get('native_text', '')
    tokens = copy_tokens(raw_text(raw), approved, native)
    expected_description = copy_tokens(row['description'])
    title_lines, body_lines = [], []
    for block in raw['blocks']:
        for line in block.get('lines', []):
            title, body = [], []
            characters = list(line_characters(line))
            normalized = [normalize_copy(char['c']) for char, span in characters]
            matches = list(re.finditer(r'\w+|[^\w\s]', ''.join(normalized)))
            header_positions = {position for role, start, end in header_ranges([match.group() for match in matches])
                                for position in range(matches[start].start(), matches[end - 1].end())}
            offset = 0
            for (char, span), normalized_char in zip(characters, normalized):
                text = char['c']
                is_header = any(position in header_positions for position in range(offset, offset + len(normalized_char)))
                offset += len(normalized_char)
                font = span.get('font', '').split('+')[-1].replace(' ', '').replace('-', '').casefold()
                if text.isspace():
                    title.append(text)
                    body.append(text)
                elif is_header:
                    body.append(text)
                elif span.get('size', 0) > 11.05 and font not in ('notosansregular', 'notosans'):
                    title.append(text)
                    if not body or body[-1] != '\ufff9':
                        body.append('\ufff9')
                else:
                    body.append(text)
            title_lines.append(''.join(title))
            body_lines.append(''.join(body))
    title_tokens = copy_tokens('\n'.join(title_lines), approved, native)
    title_headers = {position for field, start, end in header_ranges(title_tokens)
                     for position in range(start, end)}
    name_tokens = [token for position, token in enumerate(title_tokens) if position not in title_headers]
    separators = {'·', '•', '|', '(', ')', '[', ']'}
    while name_tokens and name_tokens[0] in separators:
        name_tokens.pop(0)
    while name_tokens and name_tokens[-1] in separators:
        name_tokens.pop()
    expected_name = copy_tokens(row['name'])
    body_tokens = copy_tokens('\n'.join(body_lines), approved, native)
    ranges = [(start, end) for field, start, end in header_ranges(body_tokens)]
    ranges.extend((position, position + 1) for position, token in enumerate(body_tokens) if token == '\ufff9')
    fields = {}
    if name_tokens:
        fields['name'] = name_tokens == expected_name
    else:
        positions = exact_occurrences(body_tokens, expected_name)
        fields['name'] = len(positions) == len(exact_occurrences(expected_description, expected_name)) + 1
        ranges.extend((position, position + len(expected_name)) for position in positions)
    for field in ('price', 'sku'):
        actual = [tokens[start:end] for role, start, end in header_ranges(tokens) if role == field]
        expected = [expected_description[start:end] for role, start, end in header_ranges(expected_description)
                    if role == field] + [copy_tokens(row[field])]
        fields[field] = sorted(actual) == sorted(expected)
    fields['description'] = description_without_headers(body_tokens, expected_description, ranges)
    return {'name_price_code': all(fields[key] for key in ('name', 'price', 'sku')),
            'description_complete': fields['description'], 'fields': fields}


def line_distance(first, second):
    first, second = fitz.Rect(first['bbox']), fitz.Rect(second['bbox'])
    horizontal = max(first.x0 - second.x1, second.x0 - first.x1, 0)
    vertical = max(first.y0 - second.y1, second.y0 - first.y1, 0)
    centre_y = abs((first.y0 + first.y1 - second.y0 - second.y1) / 2)
    return (horizontal ** 2 + vertical ** 2) ** .5 + .05 * centre_y


def native_story_text(element):
    if element.tag == 'ITEXT':
        if 'Unicode' not in element.attrib:
            return element.get('CH', '')
        try:
            value = int(element.get('Unicode'))
            return chr(value) if 0 <= value <= 65535 and (chr(value).isprintable() or value == 173) else ''
        except (ValueError, TypeError):
            return ''
    return '1' if element.tag == 'var' else '\n'


def native_copy_regions(root, page_origins, trim_origins):
    regions = {}
    objects = [obj for obj in root.iter('PAGEOBJECT') if obj.get('PTYPE') in ('4', '8')]
    identities = {obj.get('ItemID', str(index)): obj for index, obj in enumerate(objects)}
    predecessors = {obj.get('NEXTITEM'): identity for identity, obj in identities.items()
                    if obj.get('NEXTITEM') in identities}
    for identity, obj in identities.items():
        if obj.get('BACKITEM') in identities:
            predecessors[identity] = obj.get('BACKITEM')
    stories = {}
    for identity in identities:
        if identity in stories:
            continue
        first, visited = identity, set()
        while first in predecessors and first not in visited:
            visited.add(first)
            first = predecessors[first]
        if first in visited:
            first = identity
        chain, current = [], first
        while current in identities and current not in chain:
            chain.append(current)
            following = identities[current].get('NEXTITEM')
            if following not in identities:
                following = next((key for key, previous in predecessors.items() if previous == current), None)
            current = following
        story_text = '\n'.join(''.join(native_story_text(element)
                                      for element in identities[key].iter() if element.tag in ('ITEXT', 'para')
                                      or (element.tag == 'var' and element.get('name') in ('pgno', 'pgco')))
                               for key in chain)
        codes = set(re.findall(r'HH-\d{4}', story_text))
        for order, key in enumerate(chain):
            stories[key] = (first, order, codes, story_text)
    for identity, obj in identities.items():
        try:
            index = int(obj.get('OwnPage', '-1'))
            source_x, source_y = page_origins[index]
            trim_x, trim_y = trim_origins[index]
            story, order, codes, story_text = stories[identity]
            if not any(character.isprintable() and not character.isspace() for character in story_text):
                continue
            left = float(obj.get('XPOS')) - source_x + trim_x
            top = float(obj.get('YPOS')) - source_y + trim_y
            box = fitz.Rect(left, top, left + float(obj.get('WIDTH')), top + float(obj.get('HEIGHT')))
            if not box.is_valid or box.is_infinite:
                continue
            regions.setdefault(index, []).append({
                'sku': next(iter(codes)) if len(codes) == 1 else None,
                'bbox': box, 'story': story, 'frame': identity, 'order': order,
                'native_text': story_text,
                'columns': max(1, int(obj.get('COLUMNS', '1'))),
                'column_gap': float(obj.get('COLGAP', '0')),
                'inset_left': float(obj.get('EXTRA', '0')), 'inset_right': float(obj.get('REXTRA', '0')),
                'auxiliary': not codes and is_page_furniture(story_text),
                'single_story': len(codes) <= 1})
        except (KeyError, ValueError, TypeError):
            continue
    return regions


def is_page_furniture(text):
    return re.fullmatch(r'\s*(?:page\s+)?[–—-]?\s*\d{1,3}(?:\s*(?:of|/)\s*\d{1,3})?\s*[–—-]?\s*',
                        text, re.IGNORECASE) is not None


def geometric_order(items, bounds):
    if len(items) < 2:
        return items
    for axis in (0, 1):
        ordered = sorted(items, key=lambda item: bounds(item)[axis])
        end = bounds(ordered[0])[axis + 2]
        for index, item in enumerate(ordered[1:], 1):
            if bounds(item)[axis] > end + 1:
                return geometric_order(ordered[:index], bounds) + geometric_order(ordered[index:], bounds)
            end = max(end, bounds(item)[axis + 2])
    return sorted(items, key=lambda item: (round(bounds(item)[1], 1), bounds(item)[0]))


def story_identity(region):
    return region.get('story', region.get('frame', str(region['bbox'])))


def ordered_copy(selected, lines, enclosing, block_ids):
    groups = {}
    for index in selected:
        region = enclosing.get(index)
        identity = ('story', story_identity(region)) if region else (
            'pdf_block', block_ids[index])
        groups.setdefault(identity, []).append(index)

    def bounds(indices):
        box = fitz.Rect(lines[indices[0]]['bbox'])
        for index in indices[1:]:
            box |= fitz.Rect(lines[index]['bbox'])
        return box

    ordered, native = [], []
    for indices in geometric_order(list(groups.values()), bounds):
        story = enclosing.get(indices[0], {})
        if story.get('native_text'):
            native.append(story['native_text'])
        frames = {}
        for index in indices:
            region = enclosing.get(index)
            frames.setdefault(region.get('order', 0) if region else 0, []).append(index)
        for frame_order in sorted(frames):
            indices = frames[frame_order]
            region = enclosing.get(indices[0])
            if region:
                columns = region.get('columns', 1)
                box = fitz.Rect(region['bbox'])
                left = box.x0 + region.get('inset_left', 0)
                available = box.width - region.get('inset_left', 0) - region.get('inset_right', 0)
                pitch = max((available + region.get('column_gap', 0)) / columns, 1)

                def position(index):
                    rectangle = fitz.Rect(lines[index]['bbox'])
                    column = max(0, min(columns - 1, int((rectangle.x0 + rectangle.x1 - 2 * left) / (2 * pitch))))
                    return column, round(rectangle.y0, 1), rectangle.x0

                indices = sorted(indices, key=position)
            else:
                indices = geometric_order(indices, lambda index: lines[index]['bbox'])
            ordered.extend(lines[index] for index in indices)
    return {'blocks': [{'lines': ordered}], 'native_text': '\n'.join(native)}


def product_seeds(lines, rows, anchors):
    """A unique title or price can locate a record but cannot validate its SKU."""
    seeds = dict(anchors)
    tokens = [copy_tokens(line_text(line)) for line in lines]
    for row in rows:
        code = row['sku']
        if len(anchors[code]) == 1:
            continue
        for field in ('name', 'price'):
            expected = copy_tokens(row[field])
            if sum(copy_tokens(other[field]) == expected for other in rows) != 1:
                continue
            matches = [i for i, actual in enumerate(tokens) if exact_occurrences(actual, expected)]
            if len(matches) == 1:
                seeds[code] = matches
                break
    return seeds


def shared_story_owners(lines, enclosing, block_ids, rows, seeds):
    stories = {}
    for index, region in enclosing.items():
        # A missing code can make a two-record story look like a single one.
        stories.setdefault(story_identity(region), []).append(index)
    assignments = {}
    identities = {id(line): index for index, line in enumerate(lines)}
    for selected in stories.values():
        ordered = ordered_copy(selected, lines, enclosing, block_ids)['blocks'][0]['lines']
        positions = {identities[id(line)]: i for i, line in enumerate(ordered)}
        anchored = []
        for row in rows:
            anchors = [positions[i] for i in seeds[row['sku']] if i in positions]
            if len(anchors) == 1:
                anchored.append((anchors[0], row))
        anchored.sort(key=lambda item: item[0])
        if len(anchored) == 1:
            # A second product may have copied its neighbour's SKU. Its own
            # unambiguous header still identifies the story for comparison.
            code = anchored[0][1]['sku']
            if all(enclosing[i].get('single_story') for i in selected):
                assignments.update(dict.fromkeys(selected, code))
        if len(anchored) != 2:
            continue
        choices = []
        for boundary in range(anchored[0][0] + 1, anchored[1][0] + 1):
            score = 0
            for (_, row), segment in zip(anchored, (ordered[:boundary], ordered[boundary:])):
                native = enclosing[identities[id(segment[0])]].get('native_text', '')
                result = complete_fields({'blocks': [{'lines': segment}], 'native_text': native}, row)
                score += result['fields']['name'] + result['fields']['sku'] + 2 * result['description_complete']
            choices.append((score, boundary))
        if not choices:
            continue
        best = max(score for score, boundary in choices)
        boundaries = [boundary for score, boundary in choices if score == best]
        if len(boundaries) != 1:
            continue
        boundary = boundaries[0]
        for (_, row), segment in zip(anchored, (ordered[:boundary], ordered[boundary:])):
            for line in segment:
                assignments[identities[id(line)]] = row['sku']
    return assignments


def superseded_copy(raw, rows, regions=()):
    native = {story_identity(region): region.get('native_text', '') for region in regions}
    contexts = [(raw_text(raw), '\n'.join(filter(None, native.values())))]
    lines = [line for block in raw['blocks'] for line in block.get('lines', [])]
    stories = {}
    enclosing = {}
    for index, line in enumerate(lines):
        rectangle = line_glyph_bounds(line)
        matches = [region for region in regions
                   if (fitz.Rect(region['bbox']) + (-1, -1, 1, 1)).contains(rectangle)]
        if matches:
            region = min(matches, key=lambda item: fitz.Rect(item['bbox']).get_area())
            enclosing[index] = region
            stories.setdefault(story_identity(region), []).append(index)
    for indices in stories.values():
        story = ordered_copy(indices, lines, enclosing, list(range(len(lines))))
        contexts.append((raw_text(story), story['native_text']))
    violations = {}
    for row in rows:
        found = {'header': [], 'description': []}
        for obsolete in row.get('superseded', []):
            expected = copy_tokens(obsolete)
            if not expected:
                continue
            is_price = expected[0] == '£'
            if is_price and any(copy_tokens(other['price']) == expected for other in rows):
                continue
            role = 'description' if expected[-1] in ('.', '!', '?') else 'header'
            def present(context):
                printed, editable = context
                tokens = copy_tokens(printed, obsolete, editable)
                if is_price:
                    return any(tokens[start:end] == expected for field, start, end in header_ranges(tokens)
                               if field == 'price')
                return bool(exact_occurrences(tokens, expected))

            if any(present(context) for context in contexts):
                found[role].append(obsolete)
        violations[row['sku']] = found
    return violations


def associate_copy(raw, rows, regions=()):
    prohibited = superseded_copy(raw, rows, regions)
    lines, block_ids, enclosing = [], [], {}
    for block_index, block in enumerate(raw['blocks']):
        block_text = '\n'.join(line_text(line) for line in block.get('lines', []))
        for line in block.get('lines', []):
            if not line_text(line).strip():
                continue
            rectangle = line_glyph_bounds(line)
            matches = [region for region in regions
                       if (fitz.Rect(region['bbox']) + (-1, -1, 1, 1)).contains(rectangle)]
            region = min(matches, key=lambda item: fitz.Rect(item['bbox']).get_area()) if matches else None
            if ((region and region.get('auxiliary'))
                    or (region is None and is_page_furniture(block_text))):
                continue
            if region:
                enclosing[len(lines)] = region
            lines.append(line)
            block_ids.append(block_index)
    anchors = {}
    for row in rows:
        expected = copy_tokens(row['sku'])
        anchors[row['sku']] = [index for index, line in enumerate(lines)
                              if exact_occurrences(copy_tokens(line_text(line)), expected)]
    seeds = product_seeds(lines, rows, anchors)
    shared = shared_story_owners(lines, enclosing, block_ids, rows, seeds)
    edges = [[line_distance(first, second) for second in lines] for first in lines]
    approved_pairs = set()
    approved_words = set()
    for row in rows:
        for field in ('name', 'description'):
            words = re.findall(r'\w+', normalize_copy(row[field]))
            approved_pairs.update(zip(words, words[1:]))
            approved_words.update(words)
    auxiliary = set()
    seeded = {index for indices in seeds.values() for index in indices} | set(shared)
    words_by_line = [re.findall(r'\w+', normalize_copy(line_text(line))) for line in lines]
    seeded.update(index for index, region in enclosing.items() if region.get('sku') in anchors)
    stories = {}
    for index, region in enclosing.items():
        stories.setdefault(story_identity(region), []).append(index)
    for indices in stories.values():
        if any(enclosing[index].get('sku') or not enclosing[index].get('single_story') for index in indices):
            continue
        story = ordered_copy(indices, lines, enclosing, block_ids)
        text = resolve_wraps(raw_text(story), native=story['native_text'])
        words = re.findall(r'\w+', normalize_copy(text))
        if '£' in text or re.search(r'hh-\d{4}', text) or approved_pairs.intersection(zip(words, words[1:])):
            continue
        if len(words) == 1 and words[0] in approved_words:
            # A separate tail can be near the preceding description yet far from
            # the SKU. Include adjacent repetitions so duplicates still fail.
            neighbours = set(seeded)
            first_box = fitz.Rect(story['blocks'][0]['lines'][0]['bbox'])
            for other, previous in enumerate(words_by_line):
                if other in indices or not previous:
                    continue
                box = fitz.Rect(lines[other]['bbox'])
                precedes = (round(box.y0, 1), box.x0) < (round(first_box.y0, 1), first_box.x0)
                if precedes and ((previous[-1], words[0]) in approved_pairs or previous[-1] == words[0]):
                    neighbours.add(other)
            distances = [edges[index][anchor] for index in indices for anchor in neighbours]
            heights = [fitz.Rect(lines[index]['bbox']).height for index in neighbours]
            if not distances or not heights or min(distances) <= 2 * sorted(heights)[len(heights) // 2]:
                continue
        auxiliary.update(indices)
    owners = {}
    queue = []
    for index, line in enumerate(lines):
        if index in auxiliary:
            continue
        region = enclosing.get(index)
        if region and region.get('sku') in anchors:
            heapq.heappush(queue, (-1.0, 0.0, index, region['sku']))
        if region and region.get('single_story'):
            for neighbour, other in enclosing.items():
                if story_identity(other) == story_identity(region):
                    edges[index][neighbour] = 0
    for code, indices in seeds.items():
        for index in indices:
            heapq.heappush(queue, (0.0, 0.0, index, code))
    for index, code in shared.items():
        heapq.heappush(queue, (-2.0, 0.0, index, code))
    while queue:
        gap, length, index, code = heapq.heappop(queue)
        if index in owners:
            continue
        owners[index] = code
        for neighbour, distance in enumerate(edges[index]):
            if neighbour not in owners and neighbour not in auxiliary:
                heapq.heappush(queue, (max(gap, distance), length + distance, neighbour, code))
    for index, code in owners.items():
        if index not in enclosing:
            candidates = [region for region in regions if region.get('sku') == code]
            if candidates:
                enclosing[index] = min(candidates, key=lambda region: line_distance(lines[index], region))
    results = {}
    for row in rows:
        code = row['sku']
        selected = [index for index in range(len(lines)) if owners.get(index) == code]
        associated = ordered_copy(selected, lines, enclosing, block_ids)
        result = complete_fields(associated, row)
        count = sum(owners.get(index) == code for index in anchors[code])
        if count != 1:
            result['name_price_code'] = result['fields']['sku'] = False
        if prohibited[code]['header']:
            result['name_price_code'] = False
        if prohibited[code]['description']:
            result['description_complete'] = result['fields']['description'] = False
        results[code] = {**result, 'raw': associated, 'anchor_count': count,
                         'superseded_visible_copy': prohibited[code]}
    return results

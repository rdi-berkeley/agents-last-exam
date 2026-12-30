from __future__ import annotations

from collections import Counter
import json
import re
import unicodedata

OPTIONAL_PUNCTUATION = frozenset('，。！？、；：「」『』“”‘’（）【】《》〈〉,;!?"')
FULL_TEXT_LIMIT = 256
MAX_ORDERED_CHUNKS = 32
OPTIONAL_RUN = re.compile('[啊嗯哦呀呃]{65,}')
EXACT_REPEAT = re.compile(r'(.{1,32}?)\1{7,1024}', re.DOTALL)


class EvaluationError(ValueError):
    pass


def normalize(text: str) -> str:
    text = unicodedata.normalize('NFKC', text)
    return ''.join(character for character in text
                   if not character.isspace() and character not in OPTIONAL_PUNCTUATION)


def parse_submission(text: str) -> dict[str, str]:
    try:
        data = json.loads(text.lstrip('\ufeff'))
    except (ValueError, RecursionError) as error:
        raise EvaluationError('Submission is not valid JSON') from error
    if not isinstance(data, dict):
        raise EvaluationError('Submission must be a JSON object mapping clip names to text')
    return {key.removesuffix('.wav'): value if isinstance(value, str) else ''
            for key, value in data.items()}


def uses_non_chinese_numbers(text: str) -> bool:
    return any(character != '〇' and unicodedata.category(character) in {'Nd', 'Nl', 'No'}
               for character in text)


def literal_blocks(text: str, offset: int) -> list[dict]:
    blocks = []
    position = 0
    for match in EXACT_REPEAT.finditer(text):
        if match.start() > position:
            blocks.append({'kind': 'literal', 'offset': offset + position,
                           'text': text[position:match.start()]})
        unit = match.group(1)
        count = len(match.group()) // len(unit)
        if blocks and blocks[-1]['kind'] == 'exact_repeat' and blocks[-1]['text'] == unit:
            blocks[-1]['repeat'] += count
        else:
            blocks.append({'kind': 'exact_repeat', 'offset': offset + match.start(),
                           'text': unit, 'repeat': count})
        position = match.end()
    if position < len(text):
        blocks.append({'kind': 'literal', 'offset': offset + position, 'text': text[position:]})
    return blocks


def text_evidence(text: str) -> dict:
    if len(text) <= FULL_TEXT_LIMIT:
        return {'encoding': 'complete_text', 'text': text, 'characters': len(text)}
    blocks = []
    position = 0
    for match in OPTIONAL_RUN.finditer(text):
        blocks.extend(literal_blocks(text[position:match.start()], position))
        optional = match.group()
        blocks.append({'kind': 'optional_interjections', 'offset': match.start(),
                       'characters': len(optional), 'leading_context': optional[:32],
                       'trailing_context': optional[-32:], 'counts': dict(Counter(optional))})
        position = match.end()
    blocks.extend(literal_blocks(text[position:], position))
    cursor = 0
    for block in blocks:
        if block['offset'] != cursor:
            raise RuntimeError('Candidate evidence has a gap or overlap')
        if block['kind'] == 'optional_interjections':
            cursor += block['characters']
        else:
            cursor += len(block['text']) * block.get('repeat', 1)
    if cursor != len(text):
        raise RuntimeError('Candidate evidence does not cover the complete text')
    chunk_size = max(1, (len(blocks) + MAX_ORDERED_CHUNKS - 1) // MAX_ORDERED_CHUNKS)
    return {'encoding': 'complete_ordered_chunks', 'characters': len(text),
            'chunks': [blocks[start:start + chunk_size] for start in range(0, len(blocks), chunk_size)],
            'omitted_substantive_characters': 0}


def score(prediction: dict[str, str] | None, reference: dict[str, str]) -> dict:
    items = {}
    unresolved = {}
    accepted = 0
    present = 0
    number_violations = []
    for clip, expected in reference.items():
        hypothesis = (prediction or {}).get(clip, '')
        candidate_text = normalize(hypothesis)
        expected_text = normalize(expected)
        if candidate_text:
            present += 1
            if uses_non_chinese_numbers(hypothesis):
                number_violations.append(clip)
        if candidate_text and candidate_text == expected_text:
            decision = 'accepted_exact_content'
            accepted += 1
        elif not candidate_text:
            decision = 'rejected_empty'
        else:
            decision = 'requires_contextual_judgment'
            unresolved[clip] = {'reference': expected, 'candidate': text_evidence(candidate_text)}
        items[clip] = {
            'decision': decision,
            'chinese_number_writing': bool(candidate_text) and clip not in number_violations,
            'hypothesis_excerpt': hypothesis[:48].encode('utf-8', errors='replace').decode('utf-8'),
            'hypothesis_characters': len(hypothesis),
        }
    return {'accepted_exact': accepted, 'total': len(reference),
            'present': present, 'number_violations': number_violations,
            'items': items, 'unresolved': unresolved}

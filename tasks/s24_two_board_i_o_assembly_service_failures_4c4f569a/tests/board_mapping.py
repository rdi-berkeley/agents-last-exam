def identity_features(board):
    components = board['components']
    return {
        'pcb_uuid': board['uuid'],
        'assembly_uuid': board.get('assembly_uuid'),
        'schematics': {sheet[key] for sheet in board.get('schematics', [])
                       for key in ('uuid', 'schematic') if sheet.get(key)},
        'component_ids': {(reference, component['id']) for reference, component in components.items()
                          if component.get('id')},
        'pin_signatures': {(reference, tuple(sorted(component['pins'].items())))
                           for reference, component in components.items() if component.get('pins')},
        'title': board['title'],
    }


def identity_evidence(original, candidate):
    return {
        'same_pcb_uuid': int(original['pcb_uuid'] == candidate['pcb_uuid']),
        'same_assembly_uuid': int(bool(original['assembly_uuid']) and
                                  original['assembly_uuid'] == candidate['assembly_uuid']),
        'shared_schematic_ids': len(original['schematics'] & candidate['schematics']),
        'shared_component_ids': len(original['component_ids'] & candidate['component_ids']),
        'shared_component_pin_signatures': len(original['pin_signatures'] & candidate['pin_signatures']),
        'same_title': int(bool(original['title']) and original['title'] == candidate['title']),
    }


def match_boards(original, revised):
    originals = sorted(original['boards'], key=lambda board: board['uuid'])
    candidates = sorted(revised['boards'], key=lambda board: board['uuid'])
    source_features = [identity_features(board) for board in originals]
    evidence = {(index, candidate['uuid']): identity_evidence(features, identity_features(candidate))
                for index, features in enumerate(source_features) for candidate in candidates}
    zero = (0,) * 6
    states = {0: (zero, [set([None]) for board in originals])}

    def retain(target, mask, score, options):
        previous = target.get(mask)
        if previous is None or score > previous[0]:
            target[mask] = score, [set(values) for values in options]
        elif score == previous[0]:
            target[mask] = score, [old | new for old, new in zip(previous[1], options)]

    for candidate in candidates:
        updated = {}
        for mask, (score, options) in states.items():
            retain(updated, mask, score, options)
            for index, board in enumerate(originals):
                strength = tuple(evidence[index, candidate['uuid']].values())
                if mask & (1 << index) or strength == zero:
                    continue
                assigned = [set(values) for values in options]
                assigned[index] = {candidate['uuid']}
                retain(updated, mask | (1 << index),
                       tuple(left + right for left, right in zip(score, strength)), assigned)
        states = updated
    best = max(score for score, options in states.values())
    alternatives = [set() for board in originals]
    for score, options in states.values():
        if score == best:
            for combined, values in zip(alternatives, options):
                combined.update(values)
    by_uuid = {board['uuid']: board for board in candidates}
    matches = []
    for index, board in enumerate(originals):
        options = alternatives[index]
        selected = next(iter(options)) if len(options) == 1 else None
        matches.append({
            'source_board_uuid': board['uuid'], 'source_board_title': board['title'],
            'candidate_board_uuid': selected,
            'candidate_board_title': by_uuid[selected]['title'] if selected else None,
            'status': 'matched' if selected else 'ambiguous' if len(options) > 1 else 'unestablished',
            'candidate_options': sorted(value for value in options if value is not None),
            'identity_evidence': evidence[index, selected] if selected else None,
        })
    return matches

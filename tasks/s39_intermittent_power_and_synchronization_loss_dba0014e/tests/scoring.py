ITEMS = {
    'a01_original_r12': 'Identify the original R12 interference from its actual placed body outline and the fixed CN1 datum.',
    'a02_original_r13': 'Identify the original R13 interference independently from its actual placed body outline and the same datum.',
    'a03_repaired_r12': 'Measure a positive nominal separation for the revised R12 body from the approach region on the mating side, or demonstrate equivalent geometric separation in the design.',
    'a04_repaired_r13': 'Measure the revised separation for R13 independently by the same test.',
    'a05_reproducibility': 'Document the datum, mating direction, board side, units and body boundaries so a reviewer can repeat the measurements.',
    'a06_actual_dimensions': 'Verify that the dimensions used in the report belong to the parts actually specified and placed in the submitted design.',
    'a07_diagnosis': 'Explain the reported contact symptoms using the issued geometry and identify what changes in the revised assembly.',
    'a08_reopened_measurements': 'Reopen the candidate and reproduce both reported results at the precision of the underlying CAD geometry. Assess sign before rounding.',
    'a09_nearby_fit': 'Check the immediate surroundings of both revised sites for new nominal assembly conflicts.',
    'e10_positive_link': 'R12 retains its original value and series connection on the positive leg, with valid copper to both pads.',
    'e11_negative_link': 'R13 retains its original value and series connection on the negative leg, with valid copper to both pads.',
    'e12_pairs': 'The board, wrist and hand sections retain pair membership, polarity and endpoint identity.',
    'e13_skew': 'Extract the routed length of both legs of every affected pair. Each skew is at most 10 mil under the issued rule.',
    'e14_differential_geometry': 'Verify track width, minimum gap, coupling, transitions and local tuning by layer and inspect all pad escapes. The issued differential rule uses a 5 to 100 mil width range and a 6 mil minimum gap.',
    'c15_teardrops': 'Native teardrops have been regenerated on the final design. Examine their copper geometry and pad or via attachments on both affected legs. Where the route is unchanged, accept a reproducible regeneration that yields the same shape.',
    'c16_copper': 'All nine copper regions have been rebuilt after routing and teardrops. Reopen the saved file and inspect filled copper.',
    'c17_rules': 'Compare rule definitions, pair bindings, scope and enabled checks to the input. No relaxation, removal, suppression or waiver.',
    'c18_full_drc': 'Run full-board connectivity and spacing checks on the reopened release and obtain zero errors. A selected-net run or screenshot with filters does not qualify.',
    'r19_mechanical_regression': 'Compare outline, mounting and every external interface pose with the input. Inspect nearby assembly clearances in the revision.',
    'r20_electrical_regression': 'Compare pad networks, component population and intended functions across the board. Confirm unaffected supplies, signal paths and both synchronization polarities remain available.',
}

RELEASE = ('e10_positive_link', 'e11_negative_link', 'e12_pairs', 'e13_skew', 'e14_differential_geometry', 'c15_teardrops', 'c16_copper', 'c17_rules', 'c18_full_drc')


def final_scores(scores, assembly_gate):
    if set(scores) != set(ITEMS):
        raise ValueError('All twenty independent item decisions are required')
    result = {key: float(value) for key, value in scores.items()}
    if any(value not in (0, 1) for value in result.values()):
        raise ValueError('Expert items are binary')
    if not assembly_gate:
        for key in result:
            if key.startswith('a'):
                result[key] = 0.0
    raw = sum(result.values()) / 20
    release = all(result[key] == 1 for key in RELEASE)
    cap = min(1 if assembly_gate else .55, 1 if release else .60)
    return result, raw, min(raw, cap), release


def native_error_leaves(errors):
    leaves = []
    for error in errors:
        if 'list' in error:
            leaves.extend(native_error_leaves(error['list']))
        else:
            leaves.append(error)
    return leaves


def delivery_score(release_adjusted, report_delivery):
    if not 0 <= release_adjusted <= 1 or report_delivery not in (0, 1):
        raise ValueError('Expected a bounded release score and binary report verdict')
    return min(release_adjusted, 1 if report_delivery else .60)


def skew_pass(lengths):
    names = ['SYNC_' + polarity + suffix for suffix in ('', '_WRIST', '_HAND') for polarity in ('P', 'N')]
    return all(name in lengths and lengths[name] > 0 for name in names) and all(
        abs(lengths['SYNC_P' + suffix] - lengths['SYNC_N' + suffix]) <= 10
        for suffix in ('', '_WRIST', '_HAND'))

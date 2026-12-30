import math


ALIGNMENT_LIMIT_M = 1.0
ALIGNMENT_ZERO_M = 2.0
BUFFER_SLACK_M = 0.0001
BUFFER_QUADRANT_SEGMENTS = 128
DISTANCE_ITERATIONS = 20


def local_boundary_alignment(candidate, expected):
    if candidate.is_empty or expected.is_empty:
        equivalent = candidate.is_empty and expected.is_empty
        return {'score': float(equivalent), 'aligned': equivalent, 'distance_lower_m': 0.0 if equivalent else ALIGNMENT_ZERO_M,
                'distance_upper_m': 0.0 if equivalent else None, 'coverage_tests': 0}
    candidate_boundary = candidate.boundary.simplify(0.0, preserve_topology=True)
    expected_boundary = expected.boundary.simplify(0.0, preserve_topology=True)
    if candidate_boundary.equals(expected_boundary):
        return {'score': 1.0, 'aligned': True, 'distance_lower_m': 0.0, 'distance_upper_m': 0.0, 'coverage_tests': 0}
    coverage_tests = 0

    def covered(radius):
        nonlocal coverage_tests
        coverage_tests += 1
        candidate_buffer = candidate_boundary.buffer(radius + BUFFER_SLACK_M, quad_segs=BUFFER_QUADRANT_SEGMENTS)
        expected_buffer = expected_boundary.buffer(radius + BUFFER_SLACK_M, quad_segs=BUFFER_QUADRANT_SEGMENTS)
        return bool(expected_buffer.covers(candidate_boundary) and candidate_buffer.covers(expected_boundary))

    if covered(ALIGNMENT_LIMIT_M):
        return {'score': 1.0, 'aligned': True, 'distance_lower_m': 0.0,
                'distance_upper_m': ALIGNMENT_LIMIT_M + BUFFER_SLACK_M, 'coverage_tests': coverage_tests}
    if not covered(ALIGNMENT_ZERO_M):
        return {'score': 0.0, 'aligned': False, 'distance_lower_m': ALIGNMENT_ZERO_M,
                'distance_upper_m': None, 'coverage_tests': coverage_tests}
    lower, upper = ALIGNMENT_LIMIT_M, ALIGNMENT_ZERO_M
    for iteration in range(DISTANCE_ITERATIONS):
        midpoint = (lower + upper) / 2.0
        if covered(midpoint):
            upper = midpoint
        else:
            lower = midpoint
    distance = (lower + upper) / 2.0
    score = (ALIGNMENT_ZERO_M - distance) / (ALIGNMENT_ZERO_M - ALIGNMENT_LIMIT_M)
    if not math.isfinite(score) or not 0.0 <= score <= 1.0:
        raise RuntimeError('Illegal local boundary quality')
    return {'score': score, 'aligned': False, 'distance_lower_m': lower,
            'distance_upper_m': upper + BUFFER_SLACK_M, 'coverage_tests': coverage_tests}

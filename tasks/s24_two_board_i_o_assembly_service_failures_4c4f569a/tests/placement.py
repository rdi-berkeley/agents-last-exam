from collections import Counter

from shapely.strtree import STRtree


def placement_candidates(components, bodies, through_holes, unit_mm=0.0254):
    references = sorted(reference for reference, body in bodies.items() if not body.is_empty)
    shapes = [bodies[reference] for reference in references]
    tree = STRtree(shapes)
    counts = Counter()
    examples = {}

    def component_record(reference):
        component = components[reference]
        return {'ref': reference, 'native_id': component['id'], 'layer': component['layer'],
                'mounting_side': component.get('mounting_side', 'unresolved'),
                'DNP': component.get('properties', {}).get('DNP')}

    def add(category, details):
        counts[category] += 1
        selected = examples.setdefault(category, [])
        if len(selected) < 32:
            selected.append(details)

    for index, shape in enumerate(shapes):
        for other_index in sorted(tree.query(shape, predicate='intersects')):
            if other_index <= index:
                continue
            first = component_record(references[index])
            second = component_record(references[other_index])
            area = shape.intersection(shapes[other_index]).area * unit_mm ** 2
            sides = {first['mounting_side'], second['mounting_side']}
            category = ('opposite_face_body_projection' if sides == {'TOP', 'BOTTOM'} else
                        'same_face_body_overlap' if len(sides) == 1 and sides <= {'TOP', 'BOTTOM'} else
                        'unresolved_face_body_projection')
            if area == 0:
                category = 'nominal_body_boundary_contact'
            add(category, {'first': first, 'second': second, 'projected_area_mm2': area})

    for label, hole in sorted(through_holes.items()):
        for index in sorted(tree.query(hole['shape'], predicate='intersects')):
            reference = references[index]
            if reference == hole['component']:
                continue
            add('through_hole_body_projection', {
                'pad': label, 'owner': component_record(hole['component']),
                'body': component_record(reference), 'plated': hole['plated'],
                'projected_area_mm2': hole['shape'].intersection(shapes[index]).area * unit_mm ** 2})

    return {
        'basis': 'Intersections of transformed native nominal body contours, not bounding boxes. '
                 'Mounting sides come from native LAYER declarations. Through-hole projections use '
                 'multilayer component pad drills, not surface-pad stored hole fields or copper lands.',
        'interpretation': 'These are review candidates, not collision verdicts. Opposite-face body '
                          'projection alone is not interference. Check actual fitted bodies, DNP and '
                          'exclusive populations, cavities/stand-offs, mating access, and protruding '
                          'leads on either face. Drill contours do not establish lead diameter, length '
                          'or Z clearance. Same-face nominal overlap needs fitted-part resolution; '
                          'unknown sides and omitted bodies do not establish clearance.',
        'mounting_side_counts': dict(Counter(component.get('mounting_side', 'unresolved')
                                            for component in components.values())),
        'components_without_nominal_body': sorted(set(components) - set(references)),
        'through_hole_pad_count': len(through_holes),
        'candidate_counts': dict(counts), 'candidates': examples,
        'selection': 'Counts cover all interpreted bodies and component drills; first 32 candidates '
                     'per class in stable reference/pad order are detailed. Additional candidates '
                     'remain unreviewed by this summary, not automatically clear or colliding.',
        'additional_candidate_counts': {category: count - len(examples[category])
                                        for category, count in counts.items() if count > len(examples[category])}}

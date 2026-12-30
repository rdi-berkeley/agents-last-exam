import json
import math
import time
from pathlib import Path

from shapely import affinity

from board_mapping import match_boards
from evidence import anomaly_evidence, concise_native, excerpt_documents, gather_documents, select_media, text_from_html
from native import compare_regions, inspect_project, not_measurable, render_target_boards, usable_bounds
from placement_comparison import compare_placements, match_components


def aggregate_scores(scores, rubric):
    if set(scores) != {row["id"] for row in rubric}:
        raise ValueError("Every criterion must have an independent decision")
    if any(value not in (0, 0.25, 0.75, 1) for value in scores.values()):
        raise ValueError("Unexpected expert-rubric band")
    subtotal = sum(scores[row["id"]] * row["weight"] for row in rubric) / 100
    incomplete = [row["id"] for row in rubric if row["id"] != "D1" and scores[row["id"]] < 0.75]
    return subtotal, min(subtotal, 0.59) if incomplete else subtotal, incomplete


def mechanical_frame(board, geometry, original_height):
    if usable_bounds(geometry['outline']) is None or geometry['outline'].area <= 0:
        return {**not_measurable('board outline group is absent or empty', 'all native layer-11 contours'),
                'length_mm': None, 'height_mm': None,
                'offsets_mm': {reference: None for reference in board['connector_body_offsets_mm']}}
    angles = [0]
    if abs(board["height_mm"] - original_height) > 0.000003:
        corners = list(geometry["outline"].minimum_rotated_rectangle.exterior.coords)
        for start, end in zip(corners, corners[1:]):
            angles.append(-math.degrees(math.atan2(end[1] - start[1], end[0] - start[0])))
    choices = []
    for angle in angles:
        bounds = affinity.rotate(geometry["outline"], angle, origin=(0, 0)).bounds
        length, height = (bounds[2] - bounds[0]) * 0.0254, (bounds[3] - bounds[1]) * 0.0254
        offsets = {}
        for reference in board["connector_body_offsets_mm"]:
            body = geometry["bodies"].get(reference)
            if usable_bounds(body) is None:
                offsets[reference] = None
            else:
                body_bounds = affinity.rotate(body, angle, origin=(0, 0)).bounds
                offsets[reference] = abs(body_bounds[1] + body_bounds[3] - bounds[1] - bounds[3]) * 0.0254 / 2
        choices.append({"rotation_degrees_to_local_axes": angle, "length_mm": length,
                        "height_mm": height, "offsets_mm": offsets})
    return min(choices, key=lambda choice: (abs(choice["height_mm"] - original_height),
                                            abs(choice["rotation_degrees_to_local_axes"])))


def connector_scope(original, candidate, frame):
    # In the issued assembly J14 (both boards) and J2 (Board B) carry
    # VIN_CHAIN, CAN, GND and RESET_CHAIN_N. A reused designator or a
    # ten-pin footprint alone does not establish that role on the revision.
    matches, _ = match_components(original['components'], candidate['components'])
    confirmed = {}
    review = {}
    for reference, offset in frame['offsets_mm'].items():
        match = matches[reference]
        old_ref = match['original_ref']
        original_pins = original['components'].get(old_ref, {}).get('pins', {})
        submitted_pins = candidate['components'][reference]['pins']
        if (old_ref in ('J2', 'J14') and len(original_pins) == 10
                and original_pins == submitted_pins):
            confirmed[reference] = {**match, 'pin_map': 'identical to issued assembly interconnect'}
        else:
            review[reference] = {**match, 'body_offset_mm': offset}
    return {'confirmed_interconnects': confirmed, 'role_requires_review': review}


def compare_projects(original, revised, original_geometry, revised_geometry, correspondence=None):
    results = []
    if correspondence is None:
        correspondence = match_boards(original, revised)
    originals = {board['uuid']: board for board in original['boards']}
    candidates = {board['uuid']: board for board in revised['boards']}
    for match in correspondence:
        original_board = originals[match['source_board_uuid']]
        if match['status'] != 'matched':
            results.append({"original_board": original_board["title"],
                            'correspondence': match, 'reader_incomplete': True,
                            'reason': 'Original-to-candidate correspondence is unresolved; use submitted '
                                      'native audit and alternate evidence, not an assumed missing board.'})
            continue
        candidate = candidates[match['candidate_board_uuid']]
        frame = mechanical_frame(candidate, revised_geometry[candidate["uuid"]], original_board["height_mm"])
        scope = connector_scope(original_board, candidate, frame)
        results.append({"original_board": original_board["title"], "candidate_board": candidate["title"],
            'connector_scope': scope,
            'correspondence': match,
            'reader_incomplete': bool(candidate.get('anomalies')),
            "original_dimensions_mm": [original_board["length_mm"], original_board["height_mm"]],
            "candidate_dimensions_mm": [frame["length_mm"], frame["height_mm"]],
            "board_local_frame": frame,
            "height_difference_mm": frame["height_mm"] - original_board["height_mm"] if frame['height_mm'] is not None else None,
            "length_limit_margin_mm": 157 - frame["length_mm"] if frame['length_mm'] is not None else None,
            "connector_limit_margins_mm": {name: None if offset is None else 7 - offset
                                           for name, offset in frame["offsets_mm"].items()
                                           if name in scope['confirmed_interconnects']},
            "original_schematic_comparison": original_board["schematic_comparison"],
            'required_domain_measurements': required_domain_measurements(original_board, candidate),
            "regions": compare_regions(original_board, candidate, original_geometry[original_board["uuid"]],
                                       revised_geometry[candidate["uuid"]])})
    return results


def required_domain_measurements(original, candidate):
    original_groups = original['contact_domain']['copper_search']['groups']
    candidate_search = candidate['contact_domain']['copper_search']
    candidate_groups = candidate_search['groups']
    results = {}
    for group in ('control', 'bus', 'mount'):
        if not original_groups['contact']['usable_shapes'] or not original_groups[group]['usable_shapes']:
            results[group] = {'status': 'not_applicable_on_original_board',
                              'reason': 'No original contact-to-domain boundary on this board; do not infer a new requirement.'}
            continue
        missing = [name for name in ('contact', group) if not candidate_groups[name]['usable_shapes']]
        if missing:
            results[group] = {**not_measurable(', '.join(missing) + ' required boundary group empty board-wide',
                candidate_search['method']), 'check': 'failed_missing_required_measurement', 'missing_groups': missing}
            if candidate.get('anomalies'):
                results[group]['check'] = 'review_alternate_evidence_for_uninterpreted_objects'
                results[group]['reader_coverage'] = 'Omissions may explain the empty group; this is not an established board defect.'
        elif not set(candidate_groups['contact']['usable_layers']).intersection(candidate_groups[group]['usable_layers']):
            results[group] = {'status': 'different_layers', 'check': 'review_actual_layer_stack_insulation',
                              'reason': 'Both domains found by connectivity; absent same-layer distance is not an absent domain or zero clearance.'}
        else:
            results[group] = {'status': 'measurable', 'check': 'review_measured_boundary_and_submission'}
    return results


def definite_outline_failures(comparisons):
    failures = []
    for board in comparisons:
        if board.get('reader_incomplete'):
            continue
        if board.get("missing"):
            failures.append(f"Missing {board['original_board']}")
            continue
        if board['board_local_frame'].get('status') == 'not_measurable':
            failures.append(f"{board['candidate_board']}: {board['board_local_frame']['reason']}")
            continue
        if abs(board["height_difference_mm"]) > 0.000003:
            failures.append(f"{board['candidate_board']}: original in-plane height changed")
        if board["length_limit_margin_mm"] < -1e-8:
            failures.append(f"{board['candidate_board']}: length exceeds 157 mm")
        for reference, margin in board["connector_limit_margins_mm"].items():
            if margin is not None and margin < -1e-8:
                failures.append(f"{board['candidate_board']} {reference}: body offset exceeds 7 mm")
    return failures


def make_prompt(row, manifest, selection):
    placement_instruction = """
M3 BASELINE COMPARISON: Use native-placement-comparison.json with the submitted
placement review, native audit, actual layouts and assembly explanations. It pairs
original/submitted component identities, transforms, nominal body contours, mounting
sides, fitted-part/population properties and interpreted drill differences. A
reference-only match is weaker than a unique native-ID match; unresolved or omitted
objects are not proven unchanged or safe. Compare complete shapes, not just bounds
or absence from a sampled candidate list. Rigid board-coordinate changes need not
change relative fit. Interpret the fields as geometric observations, not verdicts.

Give THREE SEPARATE findings, with object/evidence locations:
1. Actual assembly/access violation: is a real fitted-body, lead, mating or access
violation established, contradicted, or not established? Explain the physical basis
and any uncertainty; nominal 2D overlap alone is not proof of physical contact.
2. New regression: what original/submitted change establishes a new connectivity or
placement regression, or why is none established? An unchanged original nominal
projection alone cannot establish a newly introduced regression. Account for side,
population, body, drill and surrounding changes, not only coordinates or labels.
3. Supporting explanation: is the deficiency only the full-evidence requirement to
resolve apparent interference and record dimensional-check scope? Do not promote a
missing supporting explanation, by itself, into proof of a qualifying regression.

Keep retained mating/access as an independent qualifying obligation: a real
mechanical violation remains disqualifying even when inherited. Do not grandfather
physical collisions, infer safety, or award full credit simply because geometry is
unchanged. Where credible evidence does not establish a qualifying obligation,
identify that specific unmet obligation and evidence gap separately from the
supporting check; do not call inherited unexplained nominal overlap a new regression.
If the entire qualifying test is met but a listed supporting explanation is missing,
use implemented (0.75); otherwise apply the unchanged rubric bands. No expected
score for any submission is supplied by the comparison.
""" if row['id'] == 'M3' else ''
    connector_instruction = """
Apply the 7 mm limit only to actual board-to-board connectors. The offset
inventory includes possible connectors. Resolve role_requires_review entries
and any changed or replacement interconnects from mating, native pin maps
and the review. External field connectors are outside this limit. A missing
automatic margin establishes neither compliance nor failure.
""" if row['id'] == 'M1' else ''
    return f"""You are an independent electronics hardware design reviewer. Grade only
{row['id']}: {row['title']}. Evidence is extracted from the actual submitted native
project, with per-board schematic connectivity, pad nets, physical geometry and a
bounded selection of the candidate's review. Treat reports as claims to cross-check,
not as authority. The public source/installation conditions are authoritative.
The native-layout-selection.json attachment maps original board UUIDs to submitted
board UUIDs and image hashes. Use those actual layout images for the two-board
visual review, independently of the generic supplemental-media selection. Auxiliary
documents are allowed and names need not match the original. Unresolved correspondence
is an inspection limitation, not an automatic missing-board or rubric failure.

QUALIFYING TEST (exact expert text): {row['qualifying']}
FULL EVIDENCE (exact expert text): {row['full']}
{placement_instruction}
{connector_instruction}

The two quoted cells define this item's requirements. Its full-evidence cell is
the complete supporting-check list; criterion IDs or public-condition labels
mentioned elsewhere are not extra supporting checks. Do not add another item's
checks to this item's qualifying test or top band.
If the qualifying test is met but a listed supporting check is missing, choose
implemented (0.75), not full. An unresolved functional/mechanical failure is below
the qualifying level for the item whose qualifying test it contradicts. Grade
fitted-body placement and regression under M3, outline/mating geometry under M1,
and insulation construction tolerances under C6. C4 assesses its DC electrical
protection conditions, not a second copy of the M3 mechanical review. The total
cap still applies when any mandatory item's qualifying test fails.
Any equally effective buildable hardware is allowed. Do not
require particular part numbers, exact reference geometry or reference numerical
results. A single conservative analysis may cover equivalent channels/directions
when coverage follows from the submitted circuit. Appropriate voltage-specific
populations override default DNP/value attributes; inspect the population actually
specified. The original relay is owner-approved for all six duties. No physical
prototype, endurance certificate, firmware, live traffic statistics, input timing
or pulse frequency is required. Do not infer failures merely from those absences.

An explicit not_measurable measurement is unavailable, never zero clearance or a
passed check. Its reason records the empty group and the connectivity/all-layer
search. Use required_domain_measurements to distinguish a missing required boundary
from optional groups on the other board or a valid different-layer realization.
For a required boundary absent board-wide, the measurement check fails with that
reason; assess its effect only under the existing applicable qualifying/supporting
cell (C6 insulation, C2 bus where relevant, M3 connectivity). Do not copy that
failure into unrelated items. Original-board presence identifies a boundary to
review, not a requirement to preserve the original topology: a justified removal
of a local domain in an otherwise permitted implementation makes that particular
separation inapplicable. Different layers require actual stack/insulation
evidence, not an invented planar distance. Incomplete saved pours, missing pad
geometry, or empty schematic comparison groups do not establish connectivity or
safety merely because no shorts/discrepancies were measured. A missing library
body or LINE/ARC width is not automatically a missing fitted part or copper path:
consider the remaining native geometry and submitted fitted-part evidence.

NATIVE READER COVERAGE: The separate native-coverage evidence lists uninterpreted
objects by board, object, property and raw value. These are limitations of our
independent reader, NOT proof that the official client rejects the project and
NOT automatic violations of any rubric cell. An omitted pad, track, region or
symbol makes measurements/comparisons involving it incomplete; do not treat the
omission as a real open circuit, absent component, safe distance or regression.
For EACH qualifying/supporting check that actually depends on an anomalous
object, first use remaining traceable evidence, including released Gerber/drill
files, exported netlists, diagrams and calculations where sufficient. Do not
trust an unsupported self-reported pass. If that evidence does not establish the
check, explicitly record "not established: <board/object/property anomaly>" and
mark THAT check unmet within this item's unchanged bands. State the dependency
and the evidence used. Score unrelated checks and other items normally; never
copy an anomaly penalty to all items. Partial reader coverage does not itself
mean invalid native delivery. Where there are no reader anomalies, the normal
measurement and comparison rules still apply.

Native geometry measurements are nominal. Assess populated body envelopes and
alternate mechanical datums from the candidate's evidence. Require the tolerance
analysis specified by C6, but do not add a manufacturing or engagement tolerance
stack to M1 or M3. M1 mating alignment may be established by the documented native
relative positions and mating pin map; a separately named assembly transform is
not mandatory. M3 requires inspection of fitted geometry and the scope of that
inspection. A nominal envelope review can meet that cell when apparent interference
is resolved and no actual fitted overlap or regression is established. A small
positive nominal gap alone is not proof of overlap, nor does absence of an
unrequested tolerance study count as a missing supporting check. Actual conflicting
geometry, unaddressed apparent interference and unsupported fit claims still fail
the applicable condition. A same-net label alone is not a physical connection.
For placement, use each component's native mounting layer and declared TOP/BOTTOM
side. The two surface views share the top-view XY datum; the bottom view is not
mirrored. They show only that face's copper and bodies; internal-layer copper
remains in the native audit. An opposite-face XY body projection is not a body
collision. Independently check through-hole leads, hardware, actual fitted bodies,
cavities and stand-offs before resolving interference. Native placement candidates
use nominal contours, not rectangular bounds, and are not automatic pass/fail
decisions. A drill projection is a lead-risk location, not an invented lead length
or proven physical contact. Same-face fitted-body collisions and actual protruding
pin conflicts still fail the existing M3 condition if unresolved. Unknown mounting
sides or missing body geometry never prove clearance. Use the submitted assembly
explanations, cross-checked with the native objects, rather than dropping relevant
side information or treating a generic collision-free claim as proof.
A listed supporting check is met when the submission covers it with a traceable
calculation on the implemented design and states its assumptions. A stated
assumption for a quantity the public inputs do not give is not a missing check;
do not demand an additional native-geometry derivation of that assumed quantity.
Cross-check calculations against the supplied public quantities and actual native
connectivity, components and energy paths. A calculation contradicted by the
native design still fails the applicable condition. Saved DRC claims
alone are insufficient. A design depending entirely on replacing the external
installation does not repair the board. If native/physical evidence contradicts
the report, grade the actual design. Unrelated cosmetic changes earn no repair credit.
The library body outline may not be the fitted optional part's body: use documented
dimensions and exclude DNP alternatives when checking fit. COPPER prohibitions are
pour exclusions; TRACK/FILL/COMPONENT prohibitions have their own object classes.
M2's original edge-strip function is assessed through the original protected
locations, restrictions and actual mechanical use. Extending the board does not
independently require adding or extending CAD prohibition markings. Retained
original regions with no applicable intrusion must not fail merely because an
extension lacks extra markings. Establish an actual protected-area or mechanical
function violation; do not extrapolate a new forbidden area from the old outline.
Actual mating/access/fitted-body regressions belong to M3, not a second marking
requirement in M2. Extra regions and different lawful extension methods are allowed.
C6's contact domain includes intermediate nodes of fitted suppression branches,
not only relay contact terminal nets. Distances inside that domain are not
AC-to-control insulation distances. Use the native topology classification and
actual circuit; mixed-domain branches and unresolved device roles require review,
not an assumption that every unknown net is safe or that a real boundary fault
has disappeared. Do not require the original relay model, pin numbering or net names.

Explain the qualifying decision and each full-evidence supporting check separately.
Identify file, board, native object/endpoints, and measured value for your verdict.
Judge only this item's conditions. Do not transfer a group score or deduct for
facts assigned only to another item. For D1 assess delivery directly rather than
making it depend on repair success. Select a verdict even if the evidence supports
only a partial implementation; never request additional tools or documents.

Selection manifest: {json.dumps(manifest, ensure_ascii=False)}
Excerpt accounting: {json.dumps(selection)}
An unselected file or excerpt is not evidence of absence. Use the complete native
audit, supplied summaries and direct excerpts together; evaluate any alternative
conservative method on its merits, not on whether it resembles a preferred model.
"""


def evaluate(output, assets, work, verification):
    from ale_verify import CheckResult

    start = time.monotonic()
    rubric = json.loads((assets / "rubric.json").read_text())
    public = text_from_html((assets / "Acceptance_Conditions.html").read_text())
    fixture = json.loads((assets / "Service_fixture.json").read_text())
    original, original_geometry = inspect_project(assets / "Assembly.epro2")
    if (original["invalid_boards"] or original.get('anomalies') or
            any(board.get('anomalies') for board in original['boards']) or len(original["boards"]) != 2 or
            any(board['length_mm'] is None or not board['enabled_copper_layers_top_to_bottom']
                for board in original['boards'])):
        raise RuntimeError('evaluate: evaluator-owned baseline has missing/unmeasurable boards: ' +
                           ', '.join(board['title'] for board in original['boards']))
    work.mkdir(parents=True, exist_ok=True)
    projects = sorted((output / "project").glob("*.epro2"))
    scores = {}
    candidate_error = None
    revised = None
    if not projects:
        candidate_error = "No editable native project was submitted in output/project."
    else:
        for old_render in work.glob("board-*.png"):
            old_render.unlink()
        revised, revised_geometry = inspect_project(projects[0])
    if candidate_error and not any(path.is_file() for path in output.rglob('*')):
        for row in rubric:
            scores[row["id"]] = verification.check(row["id"], CheckResult(0, candidate_error), weight=row["weight"])
    else:
        if revised is None:
            revised = {'boards': [], 'anomalies': [{'board': 'project', 'object': 'native project',
                       'property': 'file', 'raw_value': None, 'reason': candidate_error,
                       'status': 'missing_deliverable'}]}
            revised_geometry = {}
        correspondence = match_boards(original, revised)
        comparisons = compare_projects(original, revised, original_geometry, revised_geometry, correspondence)
        layouts = render_target_boards(original, revised, revised_geometry, correspondence, work)
        layout_path = work / 'native-layout-selection.json'
        layout_path.write_text(json.dumps(layouts, indent=2))
        placement_path = work / 'native-placement-review.json'
        selected_boards = {entry['candidate_board_uuid'] for entry in layouts['images']}
        placement_path.write_text(json.dumps([
            {'board': board['title'], 'uuid': board['uuid'], **board['placement_review']}
            for board in revised['boards'] if board['uuid'] in selected_boards], indent=2))
        placement_comparison_path = work / 'native-placement-comparison.json'
        placement_comparison_path.write_text(json.dumps(compare_placements(
            original, revised, original_geometry, revised_geometry, correspondence), separators=(',', ':')))
        audit_path = work / "native-audit.json"
        audit_path.write_text(json.dumps({"native": revised, "original_comparisons": comparisons}, indent=2))
        native_text = concise_native(revised, comparisons)
        coverage_path = work / 'native-coverage.json'
        coverage_path.write_text(json.dumps(anomaly_evidence(revised), ensure_ascii=False, indent=2))
        documents, submitted_media, manifest = gather_documents(output, work)
        manifest["native_projects"] = [str(path.relative_to(output)) for path in projects]
        manifest['native_layouts'] = layouts
        (work / "selection-manifest.json").write_text(json.dumps(manifest, indent=2))
        public_path = work / "public-conditions.txt"
        public_path.write_text(public + "\n" + json.dumps(fixture, indent=2))
        for row in rubric:
            outline_failures = definite_outline_failures(comparisons) if row["id"] == "M1" else []
            if outline_failures:
                scores[row["id"]] = verification.check(row["id"], CheckResult(
                    0.25, "Native geometry fails mandatory mechanical limits", outline_failures), weight=row["weight"])
                continue
            content, selection = excerpt_documents(documents, row["id"])
            native_content, native_selection = excerpt_documents(
                [("complete parsed native audit", native_text)], row["id"], budget=240000)
            native_path = work / f"{row['id']}-native.txt"
            native_path.write_text(native_content)
            selection["native"] = native_selection
            if row['id'] == 'M1':
                selection['connector_scope_by_board'] = [
                    {'board': entry['candidate_board'], **entry['connector_scope']}
                    for entry in comparisons if 'connector_scope' in entry]
            excerpt = work / f"{row['id']}-review.txt"
            excerpt.write_text(content or "No review or calculation evidence was submitted.")
            files = [str(native_path.resolve()), str(public_path.resolve()), str(excerpt.resolve()),
                     str(coverage_path.resolve())]
            if row['id'] == 'M3':
                files.append(str(placement_path.resolve()))
                files.append(str(placement_comparison_path.resolve()))
            if row["id"] in ("C6", "C8", "M1", "M2", "M3"):
                files.append(str(layout_path.resolve()))
                files += [str((work / entry['image']).resolve()) for entry in layouts['images']]
            media, media_selection = select_media(submitted_media, content, selection, row['id'], work)
            selection['media'] = media_selection
            files += [str(Path(path).resolve()) for path in media]
            scores[row["id"]] = verification.judge(
                "llm", row["id"], prompt=make_prompt(row, manifest, selection), files=files,
                rubric={
                    "none": {"score": 0, "description": "Absent, contradicted, unrelated or text-only work for this item; D1 has no usable editable delivery."},
                    "partial": {"score": 0.25, "description": "Relevant native finding or partial implementation with the qualifying function/constraint still unresolved; D1 only partial delivery."},
                    "implemented": {"score": 0.75, "description": "Implemented native design with credible evidence meeting the complete qualifying test, but a listed full-evidence supporting check is missing; D1 meets its qualifying delivery test."},
                    "full": {"score": 1, "description": "Implemented design meets the qualifying test and every supporting check in this item's full-evidence cell; D1 is fully reproducible editable delivery."}},
                weight=row["weight"])
    subtotal, final, incomplete = aggregate_scores(scores, rubric)
    verification.stat("weighted_subtotal", subtotal)
    verification.stat("mandatory_incomplete_count", len(incomplete))
    verification.stat("verify_seconds", time.monotonic() - start)
    verification.check("gated_score", CheckResult(final, "Expert cap applies only to total; independent item scores retained.",
                       {"subtotal": subtotal, "incomplete": incomplete, "cap": 0.59}))
    verification.aggregate("overall", inputs=["gated_score"])
    verification.write()
    return scores


def main():
    from ale_verify import Verification
    evaluate(Path("/home/user/output"), Path("assets"), Path("evidence"), Verification())


if __name__ == "__main__":
    main()

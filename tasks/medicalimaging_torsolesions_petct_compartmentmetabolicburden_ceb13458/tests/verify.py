import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from ale_verify import CheckResult, Verification

from contour_review import render_evidence, review_overlap
from domain import (CandidateError, ROWS, WEIGHTS, command, exchange, inventory, label_grid,
                    method_evidence, native_workspace, nifti, product_pass, professional,
                    provenance, read_json, reports, sha, statistics)


def reference_context(assets):
    manifest = read_json(assets / 'input/manifest.json')
    for name, key in [('suv.nii.gz', 'suv_sha256'), ('ct_resampled.nii.gz', 'ct_resampled_sha256'),
                      ('initial_labels.nii.gz', 'initial_labels_sha256')]:
        if sha(assets / 'input' / name) != manifest[key]:
            raise RuntimeError(f'Protected input hash mismatch: {name}')
    image, suv = nifti(assets / 'input/suv.nii.gz')
    ct_image, hu = nifti(assets / 'input/ct_resampled.nii.gz')
    if image.shape != ct_image.shape or not np.allclose(image.affine, ct_image.affine, rtol=0, atol=.0001):
        raise RuntimeError('Evaluator CT/PET source geometry mismatch')
    initial = label_grid(assets / 'input/initial_labels.nii.gz', image)
    if initial.any():
        raise RuntimeError('Evaluator initial segmentation is not blank')
    truth = label_grid(assets / 'reference/final_labels.nii.gz', image)
    rows, qc = statistics(truth, suv, hu, image.affine, manifest['cut_plane_s_mm'])
    for name in ROWS[1:]:
        if not qc['structures'][name]['voxel_count'] or qc['structures'][name]['wrong_side_voxels']:
            raise RuntimeError('Protected reference has invalid compartment support')
    reports(assets / 'reference', rows, qc)
    for executable in ('itksnap', 'itksnap-wt', 'c3d', 'xvfb-run', 'xdotool'):
        if shutil.which(executable) is None:
            raise RuntimeError(f'Missing evaluator tool: {executable}')
    return manifest, image, suv, hu, truth, rows


def record_zeros(verification, reason):
    for name, weight in WEIGHTS.items():
        verification.check(name, CheckResult(0.0, reason), weight=weight)
    verification.check('product_acceptance', CheckResult(0.0, reason))
    verification.aggregate('overall', inputs=list(WEIGHTS))
    verification.write()


def main():
    started = time.monotonic()
    verification = Verification()
    manifest, image, suv, hu, truth, reference_rows = reference_context(Path('assets'))
    folder = Path('/home/user/output')
    try:
        inventory(folder)
        labels = label_grid(folder / 'final_labels.nii.gz', image)
        if not labels.any():
            raise CandidateError('Legal all-zero foreground')
    except CandidateError as error:
        record_zeros(verification, str(error))
        return
    rows, qc = statistics(labels, suv, hu, image.affine, manifest['cut_plane_s_mm'])
    scores, findings = professional(labels, truth, image.affine, rows, reference_rows, qc)
    evidence = Path(tempfile.mkdtemp(prefix='audit-', dir=Path.cwd())).resolve()
    anchor_scores = dict(scores)
    adjudicated = {}
    judged = {}
    for code, prefix in enumerate(('superior', 'inferior'), 1):
        compartment = qc['structures'][ROWS[code]]
        if (compartment['voxel_count'] and compartment['wrong_side_voxels'] == 0
                and any(scores[prefix + '_' + metric] < 1 for metric in ('dice', 'coverage'))):
            files = render_evidence(labels, truth, suv, hu, image.affine, code, evidence / prefix)
            reviewed = review_overlap(verification, prefix, scores, files, WEIGHTS)
            judged.update(reviewed)
            adjudicated[prefix] = {metric: reviewed.get(prefix + '_' + metric) == 1
                                   for metric in ('dice', 'coverage')}
    scores, findings = professional(labels, truth, image.affine, rows, reference_rows, qc, adjudicated)
    (evidence / 'audit.json').write_text(json.dumps({'measurements': rows, 'qc': qc,
                                                   'anchor_scores': anchor_scores,
                                                   'compartments': findings}, indent=2))
    for name, score in scores.items():
        if name in judged:
            if judged[name] != score:
                raise RuntimeError('Contour adjudication and criterion aggregation disagree')
            continue
        prefix = name.split('_', 1)[0]
        verification.check(name, CheckResult(score, json.dumps(findings[prefix])), weight=WEIGHTS[name])
    for name, check in [('reports', lambda: reports(folder, rows, qc)),
                        ('exchange', lambda: exchange(folder, image, labels, evidence))]:
        try:
            check()
            scores[name] = verification.check(name, CheckResult(1.0, 'Native deliverable check passed'),
                                               weight=WEIGHTS[name])
        except CandidateError as error:
            scores[name] = verification.check(name, CheckResult(0.0, str(error)), weight=WEIGHTS[name])
    try:
        workspace = native_workspace(folder, manifest, evidence)
    except CandidateError as error:
        scores['workspace'] = verification.check('workspace', CheckResult(0.0, str(error)), weight=8)
    else:
        command(['xvfb-run', '-a', '-e', evidence / 'xvfb.log', '-s', '-screen 0 1280x960x24', sys.executable,
                 Path('gui_capture.py').resolve(), workspace, evidence], evidence, 'gui-capture', timeout=70)
        scores['workspace'] = verification.judge(
            'llm', 'workspace', weight=8,
            prompt=(
                'Assess ONLY the native workspace delivery. Deterministic checks already confirmed '
                'three ordered co-located layers (Main SUVbw, Overlay CT, Segmentation labels), '
                'byte-exact source hashes, no transforms, exact supplied label names and RGB colors, '
                'full palette opacity, both visibility flags, positive overall segmentation opacity, '
                'and native path resolution after '
                'copying the workspace and images to a new directory. The PNG is the actual '
                'ITK-SNAP GUI reopening that relocated copy. Decide whether the image workspace '
                'has opened rather than failing with a file/geometry/format error. Do not grade '
                'segmentation accuracy, preferred cursor, zoom, layout, empty current slice, '
                'or whether every lesion is visible simultaneously. A benign first-run/update '
                'notice is not a candidate defect. The saved view is free. Give a yes/no verdict '
                'with the screenshot location supporting it.'),
            files=[str(evidence / 'workspace.png'), str(evidence / 'window-titles.txt')],
            rubric={'no': {'score': 0.0, 'description': 'Native project failed to reopen its image layers.'},
                    'yes': {'score': 1.0, 'description': 'Native image workspace reopened successfully.'}})
    try:
        method = provenance(folder, manifest)
    except CandidateError as error:
        scores['provenance'] = verification.check('provenance', CheckResult(0.0, str(error)), weight=2)
    else:
        selected = method_evidence(method)
        selected['delivered_geometry'] = 'Native PET lattice; codes restricted to 0/1/2; foreground classes are disjoint.'
        selected['compartment_voxel_counts'] = {name: qc['structures'][name]['voxel_count'] for name in ROWS[1:]}
        selected['cut_plane_s_mm'] = manifest['cut_plane_s_mm']
        selected['wrong_side_voxels'] = {name: qc['structures'][name]['wrong_side_voxels'] for name in ROWS[1:]}
        selected['nrrd_exchange_valid'] = scores['exchange'] == 1
        (evidence / 'method.json').write_text(json.dumps(selected, ensure_ascii=False, indent=2))
        scores['provenance'] = verification.judge(
            'llm', 'provenance', weight=2,
            prompt=(
                'Judge ONLY method accuracy in the provenance deliverable. Ordered schema, task '
                'identity, ITK-SNAP 4.4.0 build 20250909 strings, source hashes and empty transforms '
                'already passed exact checks. Accept concise or detailed prose that meaningfully '
                'describes paired PET/CT image assessment, physical compartment partition, and '
                'native/export handling without materially contradicting the actual delivered '
                'geometry. Equal-to-plane belongs to superior. Do not require named algorithms, '
                'a particular tool route, slice-by-slice narrative, or claims about the solver history. '
                'Do not grade contour accuracy or quantitative agreement here. A reference-assisted '
                'or programmatic method is not penalized for its origin. A broken exchange elsewhere '
                'is not itself a provenance failure unless the prose materially misdescribes it. '
                'Reject blank-equivalent, unrelated or substantively contradictory prose. If the '
                'method is long, the supplied bounded location-tagged excerpts are selected by '
                'topic; do not reject solely for omitted text. Return one verdict and cite evidence offsets.'),
            files=[str(evidence / 'method.json')],
            rubric={'no': {'score': 0.0, 'description': 'Method is meaningless, incomplete or materially contradictory.'},
                    'yes': {'score': 1.0, 'description': 'Meaningful product-consistent assessment, partition and export method.'}})
    verification.check('product_acceptance', CheckResult(
        float(product_pass(scores, findings, qc)),
        'Requires >=85 points, full delivery, both classes, per-class Dice/coverage >=.78 '
        'or affirmative independent source-image support for the respective criterion, '
        'TLG relative error <=.24, and no wrong-side voxels.'))
    verification.stat('elapsed_seconds', time.monotonic() - started)
    for prefix, record in findings.items():
        for key, value in record.items():
            if value is not None:
                verification.stat(prefix + '_observed_' + key, value)
    verification.aggregate('overall', inputs=list(WEIGHTS))
    verification.write()


if __name__ == '__main__':
    main()

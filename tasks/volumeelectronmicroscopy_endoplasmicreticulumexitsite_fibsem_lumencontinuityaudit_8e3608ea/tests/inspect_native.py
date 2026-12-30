import csv
import os
from pathlib import Path
import sys
import time
import traceback

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ExportVEM import same_grid
from scoring import (
    CandidateInvalid, PARSE_ERRORS, archive_safe, csv_valid, inventory, nrrd_valid, professional,
    provenance_valid, qc_valid, read_labels, require,
)
from vem_core import (
    AFFINE_MM, AFFINE_TOL_MM, AUDIT_FIELDS, CLASSES, FILES, FIELDS,
    OPENING_FIELDS, SHAPE_ZYX, SPACING_NM_XYZ, TASK_ID, VERSION,
    digest, stats, validate_labels, write_json,
)
from weights import WEIGHTS


def get_named(name, class_name):
    matches = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(matches) == 1, 'Expected exactly one ' + name)
    return matches[0]


def check_tags(node):
    require(node.GetAttribute('TaskID') == TASK_ID, 'Wrong TaskID on ' + node.GetName())
    require(node.GetAttribute('TaskRevision') == VERSION, 'Wrong revision on ' + node.GetName())
    require(node.GetAttribute('CellMapCrop') == 'crop8', 'Wrong crop on ' + node.GetName())


def extract(segmentation, volume):
    require(segmentation is not None and segmentation.IsA('vtkMRMLSegmentationNode'), 'No segmentation node')
    require(not segmentation.GetTransformNodeID(), 'Transformed segmentation')
    values = np.zeros(SHAPE_ZYX, dtype=np.uint16)
    segments = segmentation.GetSegmentation()
    require(segments.GetNumberOfSegments() == 2, 'Expected both named segments')
    for index, (code, name) in enumerate(CLASSES):
        identifier = segments.GetNthSegmentID(index)
        segment = segments.GetSegment(identifier)
        require(identifier == name and segment.GetName() == name, 'Wrong segment ID/name/order')
        binary = slicer.vtkOrientedImageData()
        if not segmentation.GetBinaryLabelmapRepresentation(identifier, binary):
            representation = segment.GetRepresentation('Binary labelmap')
            require(representation is None or representation.GetPointData().GetScalars() is None, 'No editable binary representation')
            continue
        scalars = binary.GetPointData().GetScalars()
        if scalars is None or not np.any(vtk_to_numpy(scalars)):
            continue
        transform = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(transform)
        affine = slicer.util.arrayFromVTKMatrix(transform)
        require(np.allclose(affine[:3, :3], AFFINE_MM[:3, :3], atol=AFFINE_TOL_MM, rtol=0), 'Wrong segment spacing/directions')
        shift = affine[:3, 3] / (SPACING_NM_XYZ / 1e6)
        require(np.allclose(shift, np.rint(shift), atol=AFFINE_TOL_MM / (SPACING_NM_XYZ / 1e6), rtol=0), 'Off-lattice segment origin')
        extent = np.array(binary.GetExtent()).reshape(3, 2)
        voxels = np.argwhere(vtk_to_numpy(scalars).reshape(tuple(binary.GetDimensions()[::-1])) != 0)
        positions = voxels[:, ::-1] + extent[:, 0] + np.rint(shift).astype(int)
        require(np.all(positions >= 0) and np.all(positions < np.array(SHAPE_ZYX[::-1])), 'Positive voxel outside crop')
        mask = slicer.util.arrayFromSegmentBinaryLabelmap(segmentation, identifier, volume) != 0
        require(mask.shape == SHAPE_ZYX and not np.any(values[mask]), 'Wrong shape or overlapping classes')
        values[mask] = code
    return values


def load_candidate(loader, path):
    try:
        node = loader(str(path))
    except RuntimeError as error:
        # Only attribute explicit format diagnostics to the submitted file.
        detail = str(error).lower()
        if (('nrrd' in detail or path.suffix.lower() == '.nrrd') and any(marker in detail for marker in (
                'couldn\'t parse', 'could not parse', 'error parsing', 'failed to parse',
                'unrecognized encoding', 'unknown encoding', 'invalid encoding',
                'unexpected end of file', 'truncated voxel'))):
            raise CandidateInvalid(str(error)) from error
        raise
    if node is None or node is False:
        raise RuntimeError('Native loader returned no result for ' + str(path) + '; candidate corruption is not established')
    return node


def evaluate(output, source, reference_path):
    started = time.monotonic()
    require(slicer.app.applicationVersion == '5.12.4', 'Evaluator Slicer version mismatch')
    require(str(slicer.app.repositoryRevision) == '4e21c19', 'Evaluator Slicer revision mismatch')
    require('.'.join(map(str, sys.version_info[:3])) == '3.12.10', 'Evaluator Python mismatch')
    slicer.mrmlScene.Clear(0)
    source_volume = slicer.util.loadVolume(str(source / 'em_crop.nrrd'))
    source_parent = slicer.util.loadLabelVolume(str(source / 'parent_er_lumen.nrrd'))
    same_grid(source_volume)
    same_grid(source_parent)
    raw = slicer.util.arrayFromVolume(source_volume).copy()
    parent = slicer.util.arrayFromVolume(source_parent).copy()
    require(raw.shape == SHAPE_ZYX and raw.dtype == np.uint8, 'Invalid evaluator raw data')
    require(parent.shape == SHAPE_ZYX and parent.dtype == np.uint8 and set(np.unique(parent)) == {0, 1}, 'Invalid evaluator landmark')
    reference = np.load(reference_path, allow_pickle=False)
    validate_labels(reference, parent)
    require(all(np.any(reference == code) for code, _ in CLASSES), 'Invalid evaluator reference')
    result = {'status': 'scored', 'points': {name: 0.0 for name in WEIGHTS}, 'diagnostics': {}, 'metrics': {}}
    receipt = inventory(output)
    result['inventory'] = receipt
    if any(receipt[key] for key in ('missing', 'unexpected', 'invalid')):
        result['status'] = 'invalid_inventory'
        return result
    try:
        labels = read_labels(output / 'final_labels.nii.gz')
        validate_labels(labels, parent, error_type=CandidateInvalid)
    except PARSE_ERRORS as error:
        result['status'] = 'invalid_target_or_grid'
        result['diagnostics'] = {name: str(error) for name in WEIGHTS}
        return result
    points, metrics = professional(labels, reference, parent)
    result['points'].update(points)
    result['metrics'] = metrics
    rows, qc, audit, faces = stats(labels, raw, parent)

    def check(name, operation):
        try:
            valid = bool(operation())
        except PARSE_ERRORS as error:
            valid = False
            result['diagnostics'][name] = str(error)
        else:
            result['diagnostics'][name] = 'Valid' if valid else 'Content mismatch'
        result['points'][name] = WEIGHTS[name] if valid else 0
        return valid

    def check_nifti():
        node = load_candidate(slicer.util.loadLabelVolume, output / 'final_labels.nii.gz')
        same_grid(node, error_type=CandidateInvalid)
        return np.array_equal(slicer.util.arrayFromVolume(node), labels)

    def check_segmentation():
        nrrd_valid(output / 'final.seg.nrrd')
        node = load_candidate(slicer.util.loadSegmentation, output / 'final.seg.nrrd')
        return np.array_equal(extract(node, source_volume), labels)

    check('nifti', check_nifti)
    check('seg_nrrd', check_segmentation)
    measurements_ok = check('measurements_csv', lambda: csv_valid(output / 'measurements.csv', rows, FIELDS))
    audit_ok = check('continuity_csv', lambda: csv_valid(output / 'continuity_audit.csv', audit, AUDIT_FIELDS))
    faces_ok = check('opening_faces_csv', lambda: csv_valid(output / 'opening_faces.csv', faces, OPENING_FIELDS))
    check('qc', lambda: qc_valid(output / 'qc_report.json', qc))
    check('provenance', lambda: provenance_valid(output / 'provenance.json', source))

    def check_scene():
        volume = get_named('Cell FIB-SEM', 'vtkMRMLScalarVolumeNode')
        domain = get_named('ParentERLumen', 'vtkMRMLLabelMapVolumeNode')
        for node, original in ((volume, raw), (domain, parent)):
            same_grid(node, error_type=CandidateInvalid)
            actual = slicer.util.arrayFromVolume(node)
            require(actual.dtype == np.uint8 and np.array_equal(actual, original), 'Changed original volume ' + node.GetName())
            check_tags(node)
        template = get_named('StartingTemplate', 'vtkMRMLSegmentationNode')
        require(not template.GetTransformNodeID(), 'Transformed template')
        original_segments = template.GetSegmentation()
        require(original_segments.GetNumberOfSegments() == 1, 'Changed template count')
        empty = original_segments.GetNthSegment(0)
        require(original_segments.GetNthSegmentID(0) == 'Empty' and empty.GetName() == 'Empty', 'Changed Empty segment')
        representation = empty.GetRepresentation('Binary labelmap')
        scalars = None if representation is None else representation.GetPointData().GetScalars()
        require(scalars is None or not np.any(vtk_to_numpy(scalars)), 'Nonempty starter template')
        segmentation = get_named('ExitSiteCompartments', 'vtkMRMLSegmentationNode')
        for node in (template, segmentation):
            check_tags(node)
        require(np.array_equal(extract(segmentation, volume), labels), 'Scene/exchange voxel mismatch')
        if np.any(labels):
            require(segmentation.CreateClosedSurfaceRepresentation(), 'Cannot derive closed surface')
        return True

    def check_table(name, fields, filename):
        table = get_named(name, 'vtkMRMLTableNode')
        check_tags(table)
        require(tuple(table.GetColumnName(index) for index in range(table.GetNumberOfColumns())) == fields, 'Wrong embedded columns')
        with (output / filename).open(encoding='utf-8', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            next(reader)
            for row_index in range(table.GetNumberOfRows()):
                row = next(reader, [])
                if len(row) != len(fields) or any(table.GetCellText(row_index, column) != value for column, value in enumerate(row)):
                    return False
            return next(reader, None) is None

    try:
        archive_safe(output / 'scene.mrb')
        slicer.mrmlScene.Clear(0)
        load_candidate(slicer.util.loadScene, output / 'scene.mrb')
    except PARSE_ERRORS as error:
        for name in ('mrb_scene', 'mrb_measurements', 'embedded_audit_tables'):
            result['diagnostics'][name] = str(error)
    else:
        check('mrb_scene', check_scene)
        check('mrb_measurements', lambda: measurements_ok and check_table('Measurements', FIELDS, 'measurements.csv'))
        check('embedded_audit_tables', lambda: audit_ok and faces_ok and check_table('ContinuityAudit', AUDIT_FIELDS, 'continuity_audit.csv') and check_table('OpeningFaces', OPENING_FIELDS, 'opening_faces.csv'))
    delivery = sum(result['points'][name] for name in list(WEIGHTS)[6:])
    total = sum(result['points'].values())
    result['score'] = total
    result['product_pass'] = bool(total >= 90 and delivery == 25 and all(np.any(labels == code) for code, _ in CLASSES)
                                  and metrics['lumen_dice'] >= .80 and metrics['membrane_dice'] >= .72
                                  and metrics['component_f1'] >= .80 and metrics['opening_face_macro_dice'] >= .70
                                  and metrics['opening_state_macro_f1'] >= .85)
    result['artifact_sha256'] = {name: digest(output / name) for name in FILES}
    result['elapsed_seconds'] = time.monotonic() - started
    return result


def main():
    try:
        temporary = os.environ['VEM_TEMP']
        slicer.app.temporaryPath = temporary
        slicer.app.applicationLogic().SetTemporaryPath(temporary)
        result = evaluate(Path('/home/user/workspace/output'), Path('/home/user/workspace/input'), Path(__file__).resolve().parent / 'assets/reference_labels.npy')
        write_json(Path(os.environ['VEM_REPORT']), result)
    except Exception:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)


if __name__ == '__main__':
    main()

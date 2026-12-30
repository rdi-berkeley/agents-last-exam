import os
from pathlib import Path
from unittest.mock import patch

import numpy as np
import slicer
import vtk

from core import FIELDS, csv_bytes, write_labels_nii
from errors import CandidateError, record_candidate_operation


def run(extract, volume, check_nifti, check_proximity, check_table):
    results = {}
    segmentation = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLSegmentationNode', 'VerifierFixture')
    segmentation.CreateDefaultDisplayNodes()
    segmentation.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    segments = segmentation.GetSegmentation()
    for identifier, title in (('arbitrary_er_id', 'EndoplasmicReticulum'), ('arbitrary_mito_id', 'M00001')):
        segments.AddEmptySegment(identifier, title)
    er = np.zeros((100, 100, 100), dtype=np.uint8)
    mitochondrion = np.zeros_like(er)
    er[10:12, 10:12, 10:12] = 1
    mitochondrion[40:43, 40:43, 40:43] = 1
    slicer.util.updateSegmentBinaryLabelmapFromArray(er, segmentation, 'arbitrary_er_id', volume)
    slicer.util.updateSegmentBinaryLabelmapFromArray(mitochondrion, segmentation, 'arbitrary_mito_id', volume)
    expected = er.astype(np.uint16) + mitochondrion.astype(np.uint16) * 2

    def check(name, operation, valid):
        try:
            actual = bool(operation())
        except CandidateError:
            actual = False
        results[name] = actual == valid
        assert results[name], 'Native verifier preflight failed: ' + name

    try:
        check('arbitrary_segment_ids_and_extra_zero_padding', lambda: np.array_equal(extract(segmentation, volume), expected), True)
        segments.GetSegment('arbitrary_mito_id').SetName('M' + '0' * 5000 + '1')
        check('unbounded_zero_padding', lambda: np.array_equal(extract(segmentation, volume), expected), True)
        segments.GetSegment('arbitrary_mito_id').SetName('M' + '9' * 5000)
        check('oversized_ordinal', lambda: extract(segmentation, volume), False)
        segments.GetSegment('arbitrary_mito_id').SetName('M0001')
        check('standard_padding', lambda: np.array_equal(extract(segmentation, volume), expected), True)
        segments.GetSegment('arbitrary_mito_id').SetName('M1')
        check('insufficient_padding', lambda: extract(segmentation, volume), False)
        segments.GetSegment('arbitrary_mito_id').SetName('M0001')
        slicer.util.updateSegmentBinaryLabelmapFromArray(er, segmentation, 'arbitrary_mito_id', volume)
        check('overlapping_segments', lambda: extract(segmentation, volume), False)
        slicer.util.updateSegmentBinaryLabelmapFromArray(np.zeros_like(er), segmentation, 'arbitrary_mito_id', volume)
        check('blank_segment', lambda: extract(segmentation, volume), False)
        slicer.util.updateSegmentBinaryLabelmapFromArray(mitochondrion, segmentation, 'arbitrary_mito_id', volume)
        transform = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLLinearTransformNode', 'VerifierTransform')
        segmentation.SetAndObserveTransformNodeID(transform.GetID())
        check('parent_transform', lambda: extract(segmentation, volume), False)
        segmentation.SetAndObserveTransformNodeID(None)
        slicer.mrmlScene.RemoveNode(transform)
        binary = segments.GetSegment('arbitrary_mito_id').GetRepresentation('Binary labelmap')
        original_origin = binary.GetOrigin()
        binary.SetOrigin(original_origin[0] + 8e-7, original_origin[1], original_origin[2])
        check('off_lattice_origin', lambda: extract(segmentation, volume), False)
        binary.SetOrigin(*original_origin)
        check('restored_valid_lattice', lambda: np.array_equal(extract(segmentation, volume), expected), True)
        check('closed_surfaces_available', lambda: segmentation.CreateClosedSurfaceRepresentation(), True)
        temporary = Path(os.environ['TMPDIR'])
        nifti_path = temporary / 'preflight-labels.nii.gz'
        write_labels_nii(nifti_path, expected)
        check('native_nifti_roundtrip', lambda: check_nifti(nifti_path, expected), True)
        check('native_nifti_wrong_codes', lambda: check_nifti(nifti_path, expected + 1), False)
        write_labels_nii(nifti_path, np.zeros_like(expected))
        check('native_zero_only_proximity', lambda: check_nifti(nifti_path, np.zeros_like(expected)), True)
        faults = (PermissionError('injected native read permission failure'),
                  OSError(5, 'injected native device failure'), MemoryError('injected native allocation failure'),
                  RuntimeError('injected native loader failure'), ImportError('injected native dependency failure'),
                  AssertionError('injected native invariant failure'), ValueError('injected native internal failure'))
        for fault in faults:
            record = {'errors': {}}
            with patch.object(slicer.util, 'loadVolume', side_effect=fault):
                try:
                    record_candidate_operation(record, 'nifti', lambda: check_nifti(nifti_path, np.zeros_like(expected)))
                except type(fault) as caught:
                    assert caught is fault and record == {'errors': {}}
                else:
                    raise AssertionError('Native loader failure became a candidate verdict')
            results['loader_fault_' + type(fault).__name__] = True
        proximal = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLLabelMapVolumeNode', 'VerifierProximity')
        slicer.util.updateVolumeFromArray(proximal, expected)
        matrix = vtk.vtkMatrix4x4()
        volume.GetIJKToRASMatrix(matrix)
        proximal.SetIJKToRASMatrix(matrix)
        for key, value in {'TaskID': 'VEM-SEG-017', 'TaskRevision': 'v2', 'CellMapCrop': 'crop140'}.items():
            proximal.SetAttribute(key, value)
        check('embedded_proximity_valid', lambda: check_proximity(proximal, expected), True)
        check('embedded_proximity_wrong_map', lambda: check_proximity(proximal, np.zeros_like(expected)), False)
        proximal.SetAttribute('TaskID', 'wrong')
        check('embedded_proximity_wrong_tags', lambda: check_proximity(proximal, expected), False)
        slicer.mrmlScene.RemoveNode(proximal)
        table = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLTableNode', 'VerifierTable')
        for key, value in {'TaskID': 'VEM-SEG-017', 'TaskRevision': 'v2', 'CellMapCrop': 'crop140'}.items():
            table.SetAttribute(key, value)
        row = {field: '' if field == 'instance_id' else '0' for field in FIELDS}
        for field in FIELDS:
            column = vtk.vtkStringArray()
            column.SetName(field)
            column.InsertNextValue(row[field])
            table.AddColumn(column)
        csv_path = temporary / 'preflight-table.csv'
        csv_path.write_bytes(csv_bytes([row]))
        check('string_table_valid', lambda: check_table(table, csv_path), True)
        csv_path.write_text('wrong,columns\n0,0\n', encoding='utf-8')
        check('string_table_invalid_csv_schema', lambda: check_table(table, csv_path), False)
        csv_path.write_bytes(b'\xff')
        check('string_table_invalid_csv_encoding', lambda: check_table(table, csv_path), False)
        csv_path.write_bytes(csv_bytes([row]))
        for fault in faults:
            record = {'errors': {}}
            with patch.object(Path, 'open', side_effect=fault):
                try:
                    record_candidate_operation(record, 'table', lambda: check_table(table, csv_path))
                except type(fault) as caught:
                    assert caught is fault and record == {'errors': {}}
                else:
                    raise AssertionError('Native table read failure became a candidate verdict')
            results['table_read_fault_' + type(fault).__name__] = True
        table.SetCellText(0, 0, 'wrong')
        check('string_table_wrong_cell', lambda: check_table(table, csv_path), False)
        table.SetCellText(0, 0, row[FIELDS[0]])
        table.SetAttribute('CellMapCrop', 'wrong')
        check('string_table_wrong_tags', lambda: check_table(table, csv_path), False)
        slicer.mrmlScene.RemoveNode(table)
    finally:
        slicer.mrmlScene.RemoveNode(segmentation)
    return results

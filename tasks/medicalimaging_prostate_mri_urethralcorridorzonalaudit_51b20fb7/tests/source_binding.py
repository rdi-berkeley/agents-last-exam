import itertools
import json
from pathlib import Path

import nibabel as nib
import nrrd
import numpy as np
import SimpleITK as sitk

from core import sha


def ensure(condition, message):
    if not condition:
        raise RuntimeError('Protected source audit: ' + message)


def integer_binding(source_affine, shape, canonical_affine):
    continuous = np.linalg.solve(canonical_affine, source_affine)
    integer = np.rint(continuous).astype(int)
    corners = np.array(list(itertools.product(*[(0, size - 1) for size in shape])))
    physical = nib.affines.apply_affine(source_affine, corners)
    bound = nib.affines.apply_affine(canonical_affine @ integer, corners)
    residual = float(np.linalg.norm(physical - bound, axis=1).max())
    ensure(residual <= 0.06, f'non-integer spatial binding; corner residual {residual} mm')
    return integer, residual


def audit_sources(assets, source, references):
    root = Path(assets) / 'source_audit'
    record = json.loads((root / 'evidence/source_record.json').read_text())
    selected = record['selected_source_checks']
    ensure(sha(Path(assets) / 'mri.nii.gz') == selected['output_sha256']['mri.nii.gz'], 'canonical MRI identity')
    label_receipt = json.loads((root / 'source_original/LABEL_MEMBERS_RECEIPT.json').read_text())
    dicom_receipt = json.loads((root / 'source_original/DICOM/SERIES_RECEIPT.json').read_text())
    ensure(label_receipt == record['source_label_binding'], 'annotation receipt consistency')
    ensure(dicom_receipt == record['source_dicom_binding'], 'DICOM receipt consistency')
    conversion = {int(key): value for key, value in selected['source_label_mapping']['task_source_to_output'].items()}
    ensure(conversion == {0: 0, 1: 1, 2: 0, 3: 2, 4: 0, 5: 3}, 'declared source semantic mapping')
    lps_to_ras = np.diag([-1.0, -1.0, 1.0, 1.0])
    audit = {'source_record_sha256': sha(root / 'evidence/source_record.json'), 'readers': {}, 'dicom': [],
             'scope': 'Original-object identity, physical binding and voxel/sample equality; not clinical adjudication.',
             'external_identity_basis': 'Supplied publisher archive/workflow receipts; no fresh external download.'}
    for reader_index, receipt in enumerate(label_receipt['masks']):
        reader = receipt['reader']
        path = root / 'source_original/labels' / receipt['file']
        ensure(sha(path) == receipt['sha256'] and path.stat().st_size == receipt['bytes'], f'{reader} original identity')
        raw, header = nrrd.read(str(path), index_order='F')
        ensure(header['space'] == 'left-posterior-superior', f'{reader} original coordinate convention')
        ensure(raw.shape == source.shape and set(np.unique(raw)) <= set(conversion), f'{reader} original grid/codes')
        raw_affine = np.eye(4)
        raw_affine[:3, :3] = np.asarray(header['space directions']).T
        raw_affine[:3, 3] = header['space origin']
        binding, residual = integer_binding(lps_to_ras @ raw_affine, raw.shape, source.affine)
        declared = selected['source_spatial_binding'][reader_index]['integer_nrrd_ijk_to_dicom_ijk']
        ensure(np.array_equal(binding[:3], declared), f'{reader} declared integer binding')
        ensure(np.array_equal(binding[:3, :3], np.eye(3)), f'{reader} supplied native axis binding')
        reference = references[reader]
        class_checks = {}
        for source_code, output_code in conversion.items():
            if output_code == 0:
                continue
            positions = np.argwhere(raw == source_code)
            bound = nib.affines.apply_affine(binding, positions).astype(int)
            ensure(np.all(bound >= 0) and np.all(bound < np.array(source.shape)), f'{reader} bounds')
            count = int((reference == output_code).sum())
            ensure(count == len(bound) and np.all(reference[tuple(bound.T)] == output_code),
                   f'{reader} source class {source_code} does not match canonical label {output_code}')
            class_checks[str(output_code)] = {'source_label': source_code, 'count': count, 'all_members_match': True}
        audit['readers'][reader] = {'source_member': receipt['member'], 'sha256': receipt['sha256'],
                                    'integer_source_to_canonical_ijk': binding.tolist(),
                                    'maximum_corner_residual_mm': residual, 'class_checks': class_checks}
    signal = np.asarray(source.dataobj)
    expected_sops = selected['slope_and_coordinates']['k_order_sop_instance_uids']
    levels = set()
    sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(1)
    for receipt in dicom_receipt['instances']:
        path = root / 'source_original/DICOM' / receipt['name']
        ensure(sha(path) == receipt['sha256'] and path.stat().st_size == receipt['bytes'], 'original DICOM identity')
        image = sitk.ReadImage(str(path))
        ensure(image.GetMetaData('0020|000e').strip() == dicom_receipt['SeriesInstanceUID'], 'DICOM series identity')
        ensure(image.GetMetaData('0010|0020').strip() == record['case'], 'DICOM case identity')
        raw = sitk.GetArrayFromImage(image).transpose(2, 1, 0)
        original_affine = np.eye(4)
        original_affine[:3, :3] = np.array(image.GetDirection()).reshape(3, 3) @ np.diag(image.GetSpacing())
        original_affine[:3, 3] = image.GetOrigin()
        binding, residual = integer_binding(lps_to_ras @ original_affine, raw.shape, source.affine)
        ensure(raw.shape == (*source.shape[:2], 1), 'DICOM native slice dimensions')
        positions = np.indices(raw.shape).reshape(3, -1).T
        bound = nib.affines.apply_affine(binding, positions).astype(int)
        ensure(np.all(bound >= 0) and np.all(bound < np.array(source.shape)), 'DICOM bounds')
        occupied = np.unique(bound[:, 2])
        ensure(len(occupied) == 1, 'DICOM axial slice binding')
        native_k = int(occupied[0])
        ensure(native_k not in levels, 'duplicate DICOM slice')
        ensure(image.GetMetaData('0008|0018').strip() == expected_sops[native_k], 'DICOM SOP ordering')
        ensure(np.array_equal(signal[tuple(bound.T)], raw.reshape(-1)), 'DICOM rescaled samples differ from MRI')
        levels.add(native_k)
        audit['dicom'].append({'file': receipt['name'], 'sha256': receipt['sha256'], 'canonical_k': native_k,
                               'integer_source_to_canonical_ijk': binding.tolist(),
                               'maximum_corner_residual_mm': residual, 'all_rescaled_samples_match': True})
    ensure(levels == set(range(source.shape[2])), 'complete DICOM slice coverage')
    audit['dicom'].sort(key=lambda item: item['canonical_k'])
    audit['all_checks_passed'] = True
    return audit

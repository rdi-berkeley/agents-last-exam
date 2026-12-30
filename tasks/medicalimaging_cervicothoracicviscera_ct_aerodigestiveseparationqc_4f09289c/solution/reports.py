import csv
import hashlib
import json
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree


def export(ct_path, output):
    image = nib.load(ct_path)
    values = np.asarray(image.dataobj)
    labels = np.asarray(nib.load(output / 'final_labels.nii.gz').dataobj)
    names = ('thyroid_gland', 'trachea', 'esophagus')
    rows = []
    boundaries = {}
    components = {}
    voxel_ml = abs(np.linalg.det(image.affine[:3, :3])) / 1000
    for value, name in enumerate(names, 1):
        mask = labels == value
        count = int(np.count_nonzero(mask))
        points = nib.affines.apply_affine(image.affine, np.argwhere(mask))
        centroid = points.mean(axis=0).tolist() if count else [None] * 3
        span = float(np.ptp(points[:, 2])) if count else None
        mean = float(np.mean(values[mask], dtype=np.float64)) if count else None
        rows.append([value, name, count, float(count * voxel_ml), mean, span, *centroid])
        border = mask & ~ndimage.binary_erosion(mask, structure=ndimage.generate_binary_structure(3, 1))
        boundaries[name] = nib.affines.apply_affine(image.affine, np.argwhere(border))
        components[name] = int(ndimage.label(mask, structure=np.ones((3, 3, 3), dtype=bool))[1])
    with (output / 'measurements.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['label', 'segment_id', 'voxel_count', 'volume_ml', 'mean_hu', 'span_s_mm',
                         'centroid_r_mm', 'centroid_a_mm', 'centroid_s_mm'])
        writer.writerows(rows)
    gaps = {}
    airway = boundaries['trachea']
    for name in ('thyroid_gland', 'esophagus'):
        gaps[name + '__trachea'] = (float(cKDTree(airway).query(boundaries[name])[0].min())
                                   if len(airway) and len(boundaries[name]) else None)
    qc = {'task_id': 'MEDSEG-QC-034', 'components_26': components, 'pair_gaps_mm': gaps}
    (output / 'qc_report.json').write_text(json.dumps(qc, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    with ct_path.open('rb') as stream:
        ct_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    provenance = {'task_id': 'MEDSEG-QC-034', 'software': '3D Slicer', 'software_version': '5.12.4',
                  'ct_sha256': ct_hash,
                  'method': 'Exact protected mask replay; editable native files constructed and reopened in Linux 3D Slicer. Reports recomputed from CT samples and physical voxel centers with NumPy and SciPy.'}
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    export(Path('/home/user/input/ct.nii.gz'), Path('/home/user/output'))

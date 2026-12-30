import hashlib
import json

import nibabel as nib
import numpy as np
from scipy import ndimage


def verify_reference_basis(assets, basis, reference):
    source = assets / 'source_basis'
    identity = json.loads((source / 'identity.json').read_text())
    receipt = json.loads((source / 'source_case_receipt.json').read_text())
    release = json.loads((source / 'figshare_27919209_v1.json').read_text())
    dataset = next(item for item in release['files'] if item['id'] == identity['dataset_file_id'])
    if (release['doi'] != identity['release_doi'] or release['version'] != identity['version']
            or dataset['computed_md5'] != identity['dataset_archive_md5']):
        raise RuntimeError('Annotation release identity mismatch')
    masks, observations = [], []
    voxel_mm3 = abs(float(np.linalg.det(basis.affine[:3, :3])))
    for visit in identity['visits']:
        path = source / visit['file']
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        member = receipt['original_members'][visit['file']]
        if digest != visit['sha256'] or digest != member['sha256'] or member['member'] != visit['dataset_member']:
            raise RuntimeError(f'Original annotation identity mismatch: {visit["name"]}')
        image = nib.load(path)
        if image.shape != basis.shape or not np.allclose(image.affine, basis.affine, atol=0.0001, rtol=0):
            raise RuntimeError(f'Original annotation grid mismatch: {visit["name"]}')
        samples = np.asanyarray(image.dataobj)
        if not np.isin(samples, [0, 1]).all():
            raise RuntimeError(f'Original annotation is not binary: {visit["name"]}')
        components, count = ndimage.label(samples != 0, structure=np.ones((3, 3, 3), dtype=bool))
        sizes = np.bincount(components.ravel(), minlength=count + 1)
        retained = sizes * voxel_mm3 >= 15.0
        retained[0] = False
        mask = retained[components]
        masks.append(mask)
        observations.append({'visit': visit['name'], 'source_sha256': digest,
                             'retained_components': int(retained.sum()),
                             'excluded_voxels': int(np.count_nonzero(samples) - mask.sum())})
    reconstructed = np.where(masks[0], np.where(masks[1], 2, 1), np.where(masks[1], 3, 0))
    if not np.array_equal(reconstructed, reference):
        raise RuntimeError('Protected union differs from independently filtered original visit annotations')
    return observations

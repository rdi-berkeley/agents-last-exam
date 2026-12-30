import json
import stat
import zipfile
import zlib
from pathlib import Path

import numpy as np


SHAPE = (1360, 256, 256)
CLASS_NAMES = ('neoplastic', 'inflammatory', 'connective', 'dead', 'epithelial')


class InvalidPrediction(ValueError):
    pass


def load_prediction(path: Path, expected_shape=SHAPE):
    try:
        metadata = path.lstat()
    except (FileNotFoundError, NotADirectoryError) as error:
        raise InvalidPrediction(f'Prediction file is missing: {path}') from error
    if stat.S_ISLNK(metadata.st_mode) or stat.S_ISLNK(path.parent.lstat().st_mode):
        raise InvalidPrediction('Prediction file and output directory must not be symbolic links.')
    if not stat.S_ISREG(metadata.st_mode):
        raise InvalidPrediction('Prediction must be a regular NPZ file.')

    try:
        with zipfile.ZipFile(path) as archive:
            try:
                member_info = archive.getinfo('type_maps.npy')
            except KeyError as error:
                raise InvalidPrediction('Prediction is missing the type_maps array.') from error
            if member_info.flag_bits & (0x01 | 0x20 | 0x40):
                raise InvalidPrediction('Encrypted or patched ZIP members are not supported.')
            if member_info.compress_type not in (
                zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA,
            ):
                raise InvalidPrediction('Unsupported ZIP compression for type_maps.')
            with archive.open(member_info) as member:
                version = np.lib.format.read_magic(member)
                if version == (1, 0):
                    shape, _, dtype = np.lib.format.read_array_header_1_0(member)
                elif version in ((2, 0), (3, 0)):
                    shape, _, dtype = np.lib.format.read_array_header_2_0(member)
                else:
                    raise InvalidPrediction(f'Unsupported NPY version: {version}.')
            if tuple(shape) != tuple(expected_shape):
                raise InvalidPrediction(f'type_maps shape {shape}; expected {expected_shape}.')
            if not np.issubdtype(dtype, np.integer):
                raise InvalidPrediction(f'type_maps must use an integer dtype, not {dtype}.')
            with archive.open(member_info) as member:
                prediction = np.lib.format.read_array(member, allow_pickle=False)
        if prediction.min() < 0 or prediction.max() > 5:
            raise InvalidPrediction('Every type_maps value must be in 0–5.')
        return prediction
    except InvalidPrediction:
        raise
    except (ValueError, EOFError, zipfile.BadZipFile, zlib.error) as error:
        raise InvalidPrediction(f'Cannot read prediction: {error}') from error


def dense_instances(instance_map):
    identifiers = np.unique(instance_map)
    identifiers = identifiers[identifiers > 0]
    dense = np.searchsorted(identifiers, instance_map) + 1
    dense[instance_map == 0] = 0
    return dense, len(identifiers)


def majority_labels(dense, type_map, count, include_background=True):
    keys = dense.ravel() * 6 + type_map.ravel().astype(np.int64)
    counts = np.bincount(keys, minlength=(count + 1) * 6).reshape(count + 1, 6)
    if not include_background:
        counts[:, 0] = 0
    return counts.argmax(axis=1)


def true_mask_labels(true_instances, true_types, mask_instances):
    labels = []
    for annotation, annotation_types, masks in zip(true_instances, true_types, mask_instances):
        dense_masks, mask_count = dense_instances(masks)
        dense_truth, truth_count = dense_instances(annotation)
        matched = np.zeros(mask_count + 1, dtype=np.int64)
        if mask_count and truth_count:
            classes = majority_labels(dense_truth, annotation_types, truth_count, False)
            truth_areas = np.bincount(dense_truth.ravel(), minlength=truth_count + 1)
            mask_areas = np.bincount(dense_masks.ravel(), minlength=mask_count + 1)
            foreground = (dense_truth > 0) & (dense_masks > 0)
            pair_keys, intersections = np.unique(
                dense_truth[foreground] * (mask_count + 1) + dense_masks[foreground],
                return_counts=True,
            )
            truth_ids, mask_ids = np.divmod(pair_keys, mask_count + 1)
            unions = truth_areas[truth_ids] + mask_areas[mask_ids] - intersections
            matched_pairs = intersections / unions > 0.5
            matched[mask_ids[matched_pairs]] = classes[truth_ids[matched_pairs]]
        labels.append(matched[1:])
    return labels


def predicted_mask_labels(prediction, mask_instances):
    labels = []
    for type_map, masks in zip(prediction, mask_instances):
        dense, count = dense_instances(masks)
        labels.append(majority_labels(dense, type_map, count)[1:])
    return labels


def classification_metrics(true_labels, predicted_labels):
    truth = np.concatenate(true_labels)
    prediction = np.concatenate(predicted_labels)
    confusion = np.bincount(truth * 6 + prediction, minlength=36).reshape(6, 6)
    diagonal = np.diag(confusion)
    recall = diagonal[1:] / np.maximum(confusion[1:].sum(axis=1), 1)
    precision = diagonal[1:] / np.maximum(confusion[:, 1:].sum(axis=0), 1)
    f1 = 2 * precision * recall / np.maximum(precision + recall, 1e-12)
    return {
        'accuracy': float(diagonal.sum() / max(confusion.sum(), 1)),
        'macro_f1': float(f1.mean()),
        'per_class_f1': dict(zip(CLASS_NAMES, map(float, f1))),
        'n_masks': int(confusion.sum()),
        'confusion': confusion.tolist(),
    }


def normalized_score(metrics, baseline):
    gain_accuracy = (metrics['accuracy'] - baseline['accuracy']) / (1 - baseline['accuracy'])
    gain_macro_f1 = (metrics['macro_f1'] - baseline['macro_f1']) / (1 - baseline['macro_f1'])
    return {
        **metrics,
        'gain_accuracy': gain_accuracy,
        'gain_macro_f1': gain_macro_f1,
        'score': max(0.0, (gain_accuracy + gain_macro_f1) / 2),
    }


def load_references(reference_dir: Path):
    with np.load(reference_dir / 'test_ground_truth.npz', allow_pickle=False) as archive:
        true_instances = archive['inst_maps']
        true_types = archive['type_maps']
    with np.load(reference_dir / 'test_promptnucseg_masks.npz', allow_pickle=False) as archive:
        mask_instances = archive['inst_maps']
    if any(array.shape != SHAPE for array in (true_instances, true_types, mask_instances)):
        raise ValueError('Protected reference arrays have unexpected shapes.')
    baseline = json.loads((reference_dir / 'baseline.json').read_text())
    if not all(0 <= baseline[metric] < 1 for metric in ('accuracy', 'macro_f1')):
        raise ValueError('Protected baseline metrics must be in [0, 1).')
    true_labels = true_mask_labels(true_instances, true_types, mask_instances)
    if sum(len(labels) for labels in true_labels) != baseline['n_masks']:
        raise ValueError('Protected baseline and masks disagree on mask count.')
    return mask_instances, true_labels, baseline


def evaluate_file(prediction_path: Path, reference_dir: Path):
    mask_instances, true_labels, baseline = load_references(reference_dir)
    try:
        prediction = load_prediction(prediction_path)
    except InvalidPrediction as error:
        return {'score': 0.0, 'valid': False, 'diagnostic': str(error)}

    metrics = classification_metrics(
        true_labels,
        predicted_mask_labels(prediction, mask_instances),
    )
    return {
        **normalized_score(metrics, baseline),
        'valid': True,
        'diagnostic': 'All fixed masks scored against the supplied protected annotations.',
    }

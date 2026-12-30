import itertools
import math

import numpy as np


LENGTH_SCALES_M = (1.0, 0.5, 0.75, 1.25, 1.5, 2.0, 3.0)
VALIDATION_RADIUS_M = 0.5
MAX_VALIDATION_CENTERS = 64
MAX_VALIDATION_GROUP = 64
VALIDATION_RADII_M = (0.25, 0.5, 1.0)
REGULARIZATION_FACTORS = (1.0, 0.25, 0.5, 2.0, 4.0)
BOOTSTRAP_REPLICATES = 128


def radio_correlation(distance, length):
    if not math.isfinite(length) or length <= 0:
        raise ValueError('Radio correlation length must be positive and finite.')
    distance = np.asarray(distance, dtype=np.float64)
    if not np.isfinite(distance).all() or np.any(distance < 0):
        raise ValueError('Radio distances must be finite and nonnegative.')
    scaled = math.sqrt(5.0) * distance / length
    return (1.0 + scaled + scaled * scaled / 3.0) * np.exp(-scaled)


def _fit_candidates(distance, residual, count, noise, signal_scales, length):
    root = np.sqrt(count)
    covariance = root[:, None] * radio_correlation(distance, length) * root
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    eigenvalues = np.maximum(eigenvalues, 0.0)
    projected = eigenvectors.T @ (root * residual)
    noises = [noise] if noise else np.square(signal_scales)
    floor = np.finfo(np.float64).eps * max(1.0, float(eigenvalues[-1]))

    def likelihood(parameters):
        scale, variance = parameters
        spectrum = np.maximum(scale * scale * eigenvalues + variance, floor)
        return -0.5 * float(np.sum(projected * projected / spectrum + np.log(spectrum)))

    scale, variance = max(itertools.product(signal_scales, noises), key=likelihood)
    for factor in REGULARIZATION_FACTORS:
        ratio = factor * variance / (scale * scale)
        spectrum = np.maximum(eigenvalues + ratio, floor)
        weights = root * (eigenvectors @ (projected / spectrum))
        precision = root[:, None] * ((eigenvectors / spectrum) @ eigenvectors.T) * root
        yield weights, precision, ratio


def _fit_at_length(distance, residual, count, noise, signal_scales, length):
    return next(_fit_candidates(distance, residual, count, noise, signal_scales, length))


def _validation_groups(positions, distance, radius=VALIDATION_RADIUS_M):
    order = np.lexsort((positions[:, 1], positions[:, 0]))
    centers = [int(order[0])]
    separation = distance[centers[0]].copy()
    for _ in range(min(MAX_VALIDATION_CENTERS, len(positions)) - 1):
        center = int(order[np.argmax(separation[order])])
        if separation[center] <= 1e-12:
            break
        centers.append(center)
        separation = np.minimum(separation, distance[center])
    groups = []
    for center in centers:
        members = np.flatnonzero(distance[center] <= radius)
        if len(members) > len(positions) - 3:
            members = np.array([center])
        elif len(members) > MAX_VALIDATION_GROUP:
            nearest = order[np.argsort(distance[center, order], kind='stable')]
            members = nearest[nearest != center][:MAX_VALIDATION_GROUP - 1]
            members = np.sort(np.r_[center, members])
        groups.append((center, members))
    return groups


def _held_out_errors(weights, precision, groups):
    errors = []
    for center, members in groups:
        residuals = np.linalg.solve(precision[np.ix_(members, members)], weights[members])
        errors.append(residuals[np.flatnonzero(members == center)[0]])
    return np.asarray(errors)


def _radio_models(positions, residual, count, noise, signal_scales):
    positions = np.asarray(positions, dtype=np.float64)
    residual = np.asarray(residual, dtype=np.float64)
    count = np.asarray(count, dtype=np.float64)
    signal_scales = np.asarray(signal_scales, dtype=np.float64)
    if positions.ndim != 2 or positions.shape[1] != 2 or len(positions) == 0:
        raise ValueError('Radio positions must be a nonempty XY array.')
    if residual.shape != (len(positions),) or count.shape != residual.shape:
        raise ValueError('Radio residuals and counts must align with positions.')
    if (not np.isfinite(positions).all() or not np.isfinite(residual).all()
            or not np.isfinite(count).all() or np.any(count <= 0)):
        raise ValueError('Radio observations must be finite with positive counts.')
    if (signal_scales.ndim != 1 or not len(signal_scales)
            or not np.isfinite(signal_scales).all() or np.any(signal_scales <= 0)):
        raise ValueError('Radio signal scales must be finite and positive.')
    if noise is not None and (not math.isfinite(noise) or noise < 0):
        raise ValueError('Radio noise variance must be nonnegative and finite.')
    distance = np.hypot(positions[:, 0, None] - positions[:, 0],
                        positions[:, 1, None] - positions[:, 1])
    groups = [group for radius in VALIDATION_RADII_M
              for group in _validation_groups(positions, distance, radius)]
    models = []
    for length in LENGTH_SCALES_M:
        for weights, precision, _ in _fit_candidates(
                distance, residual, count, noise, signal_scales, length):
            errors = _held_out_errors(weights, precision, groups)
            models.append((weights, length, errors))
    return models


def fit_radio_residual(positions, residual, count, noise, signal_scales):
    """Select residual correlation and smoothing by spatial prediction error."""
    best_error = math.inf
    best_weights, best_length = None, LENGTH_SCALES_M[0]
    for weights, length, errors in _radio_models(positions, residual, count, noise, signal_scales):
        error = float(np.mean(errors * errors))
        if error < best_error - 1e-12:
            best_error = error
            best_weights, best_length = weights, length
    return best_weights, best_length


def _model_frequencies(errors):
    errors = np.asarray(errors, dtype=np.float64)
    if (errors.ndim != 2 or not errors.shape[0] or not errors.shape[1]
            or errors.shape[1] % len(VALIDATION_RADII_M) or not np.isfinite(errors).all()):
        raise ValueError('Spatial validation errors must be finite aligned model rows.')
    centers = errors.shape[1] // len(VALIDATION_RADII_M)
    loss = np.mean(errors.reshape(len(errors), len(VALIDATION_RADII_M), centers) ** 2, axis=1)
    generator = np.random.default_rng(0)
    counts = np.zeros(len(errors))
    for _ in range(BOOTSTRAP_REPLICATES):
        sampled = generator.integers(centers, size=centers)
        scores = np.mean(loss[:, sampled], axis=1)
        selected = np.flatnonzero(scores <= np.min(scores) + 1e-12)[0]
        counts[selected] += 1
    return counts / BOOTSTRAP_REPLICATES


def fit_radio_ensemble(positions, residual, count, noise, signal_scales):
    """Average covariance choices across spatial-center bootstrap resamples."""
    models = _radio_models(positions, residual, count, noise, signal_scales)
    frequencies = _model_frequencies([model[2] for model in models])
    combined = {}
    for (weights, length, _), frequency in zip(models, frequencies):
        if frequency:
            combined[length] = combined.get(length, 0.0) + frequency * weights
    return np.stack(list(combined.values())), tuple(combined)


def predict_radio_ensemble(distance, weights, lengths):
    distance = np.asarray(distance, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    if (distance.ndim != 2 or weights.ndim != 2 or weights.shape != (len(lengths), distance.shape[1])
            or not len(lengths) or not np.isfinite(weights).all()):
        raise ValueError('Radio ensemble weights must align with lengths and observed bins.')
    prediction = np.zeros(distance.shape[0])
    for coefficients, length in zip(weights, lengths):
        prediction += radio_correlation(distance, length) @ coefficients
    return prediction

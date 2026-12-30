TOLERANCE_PIXELS = 2
FULL_GRID = (1 << 65536) - 1
LEFT_COLUMN = sum(1 << (row * 256) for row in range(256))
RIGHT_COLUMN = LEFT_COLUMN << 255


def dilate(mask, radius):
    for _ in range(radius):
        horizontal = mask | ((mask & ~RIGHT_COLUMN) << 1) | ((mask & ~LEFT_COLUMN) >> 1)
        mask = (horizontal | (horizontal << 256) | (horizontal >> 256)) & FULL_GRID
    return mask


def erode(mask, radius):
    for _ in range(radius):
        horizontal = mask & ((mask & ~RIGHT_COLUMN) << 1) & ((mask & ~LEFT_COLUMN) >> 1)
        mask = horizontal & (horizontal << 256) & (horizontal >> 256)
    return mask


def raster_geometry(pixels):
    packed = bytearray(8192)
    for pixel in pixels:
        packed[pixel // 8] |= 1 << (pixel % 8)
    mask = int.from_bytes(packed, "little")
    boundary = mask & ~erode(mask, 1)
    return {
        "mask": mask,
        "area": mask.bit_count(),
        "core": erode(mask, TOLERANCE_PIXELS),
        "envelope": dilate(mask, TOLERANCE_PIXELS),
        "boundary": boundary,
        "boundary_band": dilate(boundary, TOLERANCE_PIXELS),
    }


def contour_quality(reference, submission):
    union = (reference["mask"] | submission["mask"]).bit_count()
    missing_core = (reference["core"] & ~submission["mask"]).bit_count()
    excess = (submission["mask"] & ~reference["envelope"]).bit_count()
    reference_boundary = reference["boundary"].bit_count()
    submission_boundary = submission["boundary"].bit_count()
    reference_near = (reference["boundary"] & submission["boundary_band"]).bit_count()
    submission_near = (submission["boundary"] & reference["boundary_band"]).bit_count()
    area_score = 1 - (missing_core + excess) / union
    boundary_score = (reference_near + submission_near) / (reference_boundary + submission_boundary)
    return {
        "score": (area_score + boundary_score) / 2,
        "area_score": area_score,
        "boundary_score": boundary_score,
        "missing_core_pixels": missing_core,
        "excess_pixels": excess,
        "reference_boundary_pixels": reference_boundary,
        "submission_boundary_pixels": submission_boundary,
        "reference_boundary_within_tolerance": reference_near,
        "submission_boundary_within_tolerance": submission_near,
    }

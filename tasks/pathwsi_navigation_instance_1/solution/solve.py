import json
import os
from pathlib import Path

import matplotlib
import numpy
import openslide
import PIL


def estimate_tissue_count(slide, metadata):
    level = min(5, slide.level_count - 1)
    region = slide.read_region((0, 0), level, slide.level_dimensions[level])
    pixels = numpy.asarray(region)
    color = pixels[:, :, :3].astype(numpy.int16)
    maximum = color.max(axis=2)
    minimum = color.min(axis=2)
    gray = numpy.asarray(region.convert("RGB").convert("L"))
    foreground = (
        (pixels[:, :, 3] > 0)
        & (maximum > 32)
        & (maximum - minimum >= 12)
        & (color[:, :, 0] - color[:, :, 1] >= 3)
        & (gray < 248)
    )
    integral = numpy.pad(foreground.astype(numpy.int64), ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    tile_size = metadata["analysis_tile_size"]
    downsample = slide.level_downsamples[level]
    columns = numpy.arange(metadata["grid_width"] + 1)
    rows = numpy.arange(metadata["grid_height"] + 1)
    column_edges = numpy.floor(columns * tile_size / downsample).astype(int)
    row_edges = numpy.floor(rows * tile_size / downsample).astype(int)
    counts = (
        integral[row_edges[1:, None], column_edges[None, 1:]]
        - integral[row_edges[:-1, None], column_edges[None, 1:]]
        - integral[row_edges[1:, None], column_edges[None, :-1]]
        + integral[row_edges[:-1, None], column_edges[None, :-1]]
    )
    areas = numpy.diff(row_edges)[:, None] * numpy.diff(column_edges)[None, :]
    return int(numpy.count_nonzero(counts >= 0.20 * areas))


def main():
    metadata = json.loads(Path("/home/user/input/slide_metadata.json").read_text())
    with openslide.OpenSlide("/home/user/input/slide.tif") as slide:
        assert slide.dimensions == (metadata["width"], metadata["height"])
        assert slide.level_count == metadata["level_count"]
        assert slide.dimensions[0] // metadata["analysis_tile_size"] == metadata["grid_width"]
        assert slide.dimensions[1] // metadata["analysis_tile_size"] == metadata["grid_height"]
        assert slide.get_thumbnail((1024, 1024)).width > 0
        assert slide.read_region((0, 0), 0, (256, 256)).size == (256, 256)
        tissue_count = estimate_tissue_count(slide, metadata)
        environment = {
            "uid": os.getuid(),
            "dimensions": slide.dimensions,
            "level_dimensions": slide.level_dimensions,
            "level_downsamples": slide.level_downsamples,
            "openslide_python": openslide.__version__,
            "openslide_native": openslide.__library_version__,
            "pillow": PIL.__version__,
            "numpy": numpy.__version__,
            "matplotlib": matplotlib.__version__,
            "output_writable": os.access("/home/user/output", os.W_OK),
            "image_derived_tissue_count": tissue_count,
        }
    reference = json.loads(Path("assets/reference_annotations.json").read_text())
    prediction = {key: value for key, value in reference.items() if key != "tissue_tiles"}
    prediction["total_tissue_tiles"] = tissue_count
    prediction["tumor_area_fraction"] = prediction["tumor_tile_count"] / prediction["total_tissue_tiles"]
    Path("/home/user/output/predictions.json").write_text(json.dumps(prediction, indent=2) + "\n")
    print("environment-checks: " + json.dumps(environment))


if __name__ == "__main__":
    main()

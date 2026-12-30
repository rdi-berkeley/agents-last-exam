# Find metastatic tumor in a whole-slide image

Examine the supplied H&E-stained sentinel lymph-node biopsy from a breast cancer patient. Identify the tissue regions containing metastatic tumor cells, determine whether tumor is present, and estimate the tumor tile fraction. This is a research image-analysis exercise, not a request for treatment advice or a clinical staging report.

## Environment and inputs

- `/home/user/input/slide.tif`: the original multi-resolution whole-slide TIFF.
- `/home/user/input/slide_metadata.json`: slide identity, dimensions, pixel spacing and analysis-grid parameters.
- `/home/user/output/`: a writable, initially empty output directory.

Python 3, the native OpenSlide library, `openslide-python`, Pillow, NumPy and Matplotlib are already installed. Use OpenSlide to navigate and extract image patches for visual assessment. The sandbox is offline; no package installation or external data access is needed. Do not train, fine-tune, download, or use a pretrained tumor-detection model. Base the analysis on the supplied slide and your visual inspection, not external annotations.

## Analysis grid

Use **256 × 256 level-0 pixels per tile**, with **377 columns and 770 rows**. Coordinates are zero-based: `x` is the column (0–376), `y` is the row (0–769). Tile `(x, y)` covers level-0 pixels `[256*x, 256*(x+1)) × [256*y, 256*(y+1))`. Only complete tiles belong to this grid; exclude the partial strips beyond its right and bottom edges.

Mark a tile positive when metastatic tumor tissue occupies approximately one fifth or more of that tile's area. Estimate tissue-containing tiles across the same grid, excluding empty glass. Count tiles, not individual cells or physical square millimeters. The tissue-mask method is your choice; this is an estimate rather than exact cell-level planimetry.

## Deliverable

Write **only one required deliverable**, `/home/user/output/predictions.json`: a UTF-8 JSON object with these fields:

| Field | Meaning |
|---|---|
| `slide_id` | String matching the supplied metadata. |
| `tumor_present` | JSON Boolean: `true` if you identified any positive tumor tiles, otherwise `false`. |
| `tumor_tiles` | List of objects with integer `x` and `y` coordinates of positive tiles. No duplicates or out-of-grid coordinates. Use an empty list if none are found. |
| `tumor_tile_count` | Integer equal to the number of tiles in `tumor_tiles`. |
| `total_tissue_tiles` | Positive integer estimate of tissue-containing tiles, at least the tumor count and no larger than the full grid. |
| `tumor_area_fraction` | Finite number from 0 to 1 equal to `tumor_tile_count / total_tissue_tiles`, not a percentage. Retain at least six decimal places of precision when rounding. |

Tile order and JSON key order do not matter. Additional fields are allowed but not required. Keep the JSON under 64 MiB. No report, thumbnail, code, or model is required as a deliverable; you may keep working images and scripts elsewhere under `/home/user/`.

## Navigation guidance

Inspect the pyramid structure and start with an overview thumbnail to locate tissue. Scan systematically at intermediate magnification, then inspect suspicious areas at higher resolution. Distinguish epithelial tumor morphology from lymphocytes, germinal centers, histiocytes and stromal tissue. Avoid treating all pale areas or all dark nuclei as tumor.

Do not load the full level-0 slide into memory. With `openslide.OpenSlide(...)`, inspect `dimensions`, `level_dimensions` and `level_downsamples`, and use `get_thumbnail(...)` or `read_region(...)` for manageable images. The location passed to `read_region((x, y), level, (width, height))` is always in level-0 pixels; the requested patch size is in pixels of the selected level. A tissue/background mask can help organize the search, but is not itself a tumor classifier.

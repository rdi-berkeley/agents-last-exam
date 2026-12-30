# Quartz grain fabric inventory

A petrography laboratory needs an editable inventory of complete quartz grains in a polished thin section. Reconcile the boundaries between coherent crystallographic domains with the calibrated optical evidence, then assign one representative c-axis to each grain. Each outline and its axis must describe the same physical grain.

The supplied workspace is `/case`. Open `/case/specimen.qgz`; `/case/task.md` describes the specimen assignment and `/case/inputs.md` documents the registered images, analysis footprint, grid and camera-axis convention. The five original microscope recordings and their source documentation are in `/case/recordings`.

Map complete grains with at least 256 µm² of support (64 cells of the supplied 2 µm grid). Use 5° as the nominal axial misorientation criterion between adjacent coherent domains and corroborate boundaries with visible optical evidence. Exclude grains clipped by the common analysis footprint. Use the project's micrometre engineering CRS, not a geographic CRS.

## Deliverables

Save the following in `/home/user/results`:

- `grain_fabric.gpkg`: a GeoPackage containing an editable polygon or multipolygon layer named `grains`, one feature per grain. Holes are allowed. Include a unique, non-null integer `grain_id` and real numeric fields `axis_x`, `axis_y`, `axis_z`. These are unit-vector components toward camera right, camera up and out of the section toward the viewer, respectively, as documented in `/case/inputs.md`. Either antipodal sign is equivalent. If an outline is recoverable but its axis is unresolved, retain it with all three axis fields null. Do not use partial-null vectors. Feature order, integer IDs, extra attributes and styling are unrestricted.
- `grain_fabric.qgz`: a QGIS project opening the actual submitted `grains` layer, the common analysis footprint and at least one supplied crossed-polars image, with all three visible. The grains must remain editable in QGIS. Use a relative project reference to the submitted GeoPackage. Supplied inputs remain at `/case`; any other files needed by your project must be copied into the results directory and referenced appropriately. Copies or lossless re-encodings of the supplied images are allowed.

Outputs may not contain symbolic links; every needed additional file must be copied in. No report or preview export is required.

## Offline workspace

Complete the entire task offline. External search, web browsing, remote APIs and downloads are prohibited. Use the supplied files and preinstalled software only. QGIS, QGIS Processing, GDAL, Python and manual editing are allowed. The container provides 4 CPUs and 8 GiB RAM, with a 150-minute working limit.

QGIS and the scientific/vision libraries are already installed for `/usr/bin/python3`: NumPy, SciPy, GDAL, Fiona, Rasterio, Shapely, scikit-image and OpenCV. Use that interpreter for PyQGIS. The source documentation's optional ARM64 wheel setup is not needed in this workspace. FFmpeg is also available for the recordings.

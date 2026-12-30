# Roda digital-outcrop facies reconstruction

Reconstruct the published DOM facies-map group architecture of the **Las Forcas and Meander** outcrops in the Eocene Roda Sandstone, South Pyrenean Basin. These are two measured, naturally textured digital outcrop models from Perrine Mas's published doctoral field study, which uses this deltaic sandbody as a field analogue for sedimentary heterogeneity in geothermal sandstone reservoirs.

## Inputs and interpretation

Your materials are in `/workspace/input`. Use the georeferenced surface geometry, measured photograph colors/textures, sedimentological field logs, surveyed paths and sparse original native interpreted profiles. Interpret the sedimentary architecture in three dimensions, correlate the logs onto the outcrops, and assign facies consistently across each exposed surface. Natural texture colors are photographic observations, not a cartographic class legend.

The `*_measured.vtp` files contain the complete measured triangulated surfaces in **EPSG:32631, metres, elevation positive up**, with measured vertex colors `MeasuredRGB`, but no facies answers. Original OBJ meshes, published local-origin offsets and textures are also supplied. Meander's 16384-pixel texture derivative preserves measured imagery while fitting this workstation's 6 GiB memory; its source and resampling are documented. Treat the VTP world coordinates as the common frame. Field paths use the same projected coordinates and have Petrel-style headers. The field-log PNGs contain sedimentary observations and local facies/stratigraphic ties; their legend explains the symbols. Published site spellings vary between spaces and underscores. The geometry-query NPZs contain measured geometry locations only.

The target is the original study's **DOM map-group interpretation level**. `published_native_profile_conditions.json` supplies 33 original author log-unit records in four sparse profiles, bound geometrically to the supplied survey paths. Located top/base coordinates and facies IDs are extracted directly from the published native project. These are authentic expert interpretation conditions, not the full three-dimensional paint. Original unlocated/zero-thickness records retain their flags. Other paths retain their original data without guessed shifts or native-version joins.

The photographed field logs contain finer sedimentological observations; their detailed local facies track can differ from the DOM grouping. Use the native profile conditions as map-group ties and the original descriptions, stratigraphic markers and photographic architecture to correlate between them. Database creation timestamps establish file provenance, not a chronology of geological reinterpretation.

Use the following verified semantic crosswalk. Integer `0` means abstention/uninterpreted.

| Code | Name | Sedimentological meaning |
|---|---|---|
| 3 | F2a | Medium sandstone with trough cross-bedding |
| 4 | F2b | Medium sandstone with planar cross-bedding |
| 5 | F2c | Medium sandstone with cross- or compound-bedding |
| 6 | F2d | Massive, structureless medium sandstone |
| 7 | TD | Tidal dunes and bars (the pink field-log category) |
| 8 | FA3 | Deltaic mouth-bar bottomsets (cream in the field legend) |
| 9 | FA4 | Low-energy mixed distal deposits (light blue in the field legend) |

F2a–F2d are distinguished by sedimentary structure and architectural context, not color alone. Cross- and compound-bedded packages can show reactivation surfaces and subordinate current directions. Use the logs to tie their vertical and lateral relationships to the three-dimensional exposures. The field legend includes categories outside this task's painted surface class set, including fine prodelta FA5; no extra category is required. Use this table and `VERIFIED_FACIES_LEGEND.json`, not similarly named fields in archived metadata. You may abstain where cover or unresolved evidence prevents interpretation.

## Deliverables

Save all deliverables in `/workspace/output`:

1. **A classified three-dimensional surface or point cloud for each outcrop**, as VTK XML PolyData (`.vtp`) or UnstructuredGrid (`.vtu`). Include an integer point- or cell-data array carrying the facies interpretation. Geometry may be remeshed, segmented or resampled; world position and geological content matter. Point clouds need enough spatial support to resolve the architecture (support within 1 m is accepted). Continuous classified surfaces may use different vertex sampling.
2. **An editable native ParaView project (`.pvsm`) for each outcrop**, actually loading its delivered classified geometry and displaying its declared facies array in at least one three-dimensional view. Choose useful cameras and a distinguishable legend. Source-comparison views are optional. Dependencies must be supplied under output or refer to unchanged public `/workspace/input` files.
3. **A PNG exported from a layout in each project**, at least 400 pixels in each dimension and at most 6000 in either. Save the camera/layout so reopening reproduces the image. There is no prescribed palette, layout, project name or vertex numbering.
4. **`deliverables.json`**, locating the files with this schema. Paths are relative to output; filenames and array names are unrestricted. Use the site keys shown. `layout_name` identifies the saved layout used for the PNG. If geometry uses local or scaled coordinates, add a 4×4 affine `coordinate_transform` mapping it into the metre world frame, and show the same placement in the native scene. If your integer IDs differ, add `code_map`, an object mapping your ID strings to the semantic names in the table (`"NULL"` for abstention). Omit these optional fields for standard codes and world coordinates.

```json
{
  "sites": {
    "Las_Forcas": {
      "classified_mesh": "Las_Forcas_interpreted.vtp",
      "facies_array": "Facies",
      "native_project": "Las_Forcas_interpretation.pvsm",
      "native_image": "Las_Forcas_overview.png",
      "layout_name": "Las_Forcas overview"
    },
    "Meander": {
      "classified_mesh": "Meander_interpreted.vtp",
      "facies_array": "Facies",
      "native_project": "Meander_interpretation.pvsm",
      "native_image": "Meander_overview.png",
      "layout_name": "Meander overview"
    }
  }
}
```

Outputs may not contain symbolic links. Copy every needed file into output rather than linking it (unchanged public inputs may be referenced directly). Do not include a virtual environment with linked interpreters.

## Workstation

Linux, **8 CPU cores, 6 GiB RAM, four hours, offline**. Python, image processing, numerical methods and native scripting are permitted. ParaView **5.13.3** is installed at `/opt/paraview/bin/pvpython`; QGIS 3.22 and GRASS 7.8 are auxiliary tools. Scientific Python, NumPy, SciPy, Pillow, Matplotlib and VTK are available. `/usr/bin/python3.10` accesses the distribution's scientific/GIS packages; `python3` is the system Python used by the task framework. For ParaView's additional distribution packages, use `PYTHONPATH=/opt/paraview/lib/python3.10/site-packages:/usr/lib/python3/dist-packages`. Use `xvfb-run -a` with `QT_QPA_PLATFORM=xcb` if native rendering needs a display. There is no required processing method.

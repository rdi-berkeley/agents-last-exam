# Hokkaido coseismic landslide inventory

Rebuild the object-level inventory of coseismic landslides in the supplied 1.5 km
assessment square in Iburi, Hokkaido, Japan, for the M 6.6 Hokkaido Eastern Iburi
earthquake of **6 September 2018**. Use the supplied pre/post Sentinel-2 scenes,
high-resolution post-event GSI orthophoto, and terrain context. Deliver an editable
GeoPackage and its inventory table.

## Inputs and workspace

Inputs are read-only in `/home/user/inputs/`. The square is the single polygon in
`study_area.gpkg`, layer `study_area`, in **EPSG:3100 (JGD2000 / UTM zone 54N)**.
Its extent in EPSG:32654 is approximately x 575750–577250, y 4730250–4731750,
covering 225 ha. Every raster is north-up in **EPSG:32654 (WGS 84 / UTM zone 54N)**.
The two realizations differ by much less than one 10 m cell here.

- `pre_2017-09-05_B02.tif`, `_B03.tif`, `_B04.tif`, `_B08.tif`, `_B11.tif`,
  `_B12.tif`, and `_SCL.tif`: Sentinel-2A L2A from 5 September 2017,
  granule `S2A_54TWN_20170905_0_L2A`, the previous year in the same season.
- `post_2018-10-20_B02.tif`, `_B03.tif`, `_B04.tif`, `_B08.tif`, `_B11.tif`,
  `_B12.tif`, and `_SCL.tif`: Sentinel-2A L2A from 20 October 2018,
  granule `S2A_54TWN_20181020_0_L2A`.
- B02/B03/B04/B08 are blue/green/red/NIR, 150 × 150 cells at 10 m, with upper-left
  corner (575750, 4731750). B11/B12 are SWIR, 75 × 75 cells at 20 m, upper-left
  corner (575740, 4731760). Reflectance is BOA reflectance × 10000, UInt16.
  SCL is UInt8 on the 20 m grid, with standard Sentinel-2 scene-classification
  codes. Both scenes have zero SCL cloud fraction over this square. Resampling
  is allowed but not required.
- `gsi_atsuma_20180906_0p597m_epsg32654.tif`: GSI Atsuma District post-event
  orthophoto, acquired 6 and 8 September 2018, approximately 0.597 m pixels, RGBA.
  Low sun/shadows and local orthorectification offsets are image limitations.
- `gsi_dem10b_10m_epsg32654.tif`: primary terrain context, GSI DEM10B, 150 × 150
  cells at 10 m, Float32 metres, no no-data cells, approximately 39.19–190.42 m.
  Retrieved in 2026; its underlying acquisition/update date is unknown. It is
  current terrain context, not a claimed 2018 pre-event surface.
- `dem_30m_epsg32654.tif`: legacy Copernicus GLO-30 comparison only, 30 m,
  Float32. Its 41 zero-valued rim cells are unknown elevation, not flat ground.
  Do not use the legacy raster for slope/relief evidence or infer an extension
  of an object from that no-data rim.

Source attribution is in `/home/user/SOURCES.md`. QGIS, GDAL, Python and PyQGIS
are installed; GUI/manual editing or scripts may be used. `python3` has NumPy,
SciPy, Shapely, Rasterio, Fiona and PyProj. Use `/usr/bin/python3` for PyQGIS and
the system GDAL bindings; QGIS Processing is under `/usr/share/qgis/python/plugins`.
There is no network access. The machine has **2 CPUs and 4096 MiB memory**.

## Inventory scope

One object is one coseismic slope failure: the **whole mapped failure**, including
its depleted source and deposited material. Deposits can retain green vegetation
or entrained plant material. Distinct source areas belong to separate objects even
where deposits meet. A MultiPolygon is one object only when all parts belong to
the same failure. Already-bare terrain and movements predating the earthquake
are not coseismic inventory objects.

Include only whole objects with at least **10000 m²** mapped planimetric area.
Do not deliver an object that touches, is clipped by, or crosses the study-area
boundary, not even its in-square remnant. A **1.0 m** numerical tolerance absorbs
projection noise: an outline whose edge is within 1 m of the square boundary
counts as touching and is excluded. There is no ignore region or not-visible list.

Do not modify the inputs. Do not obtain a published landslide inventory, old-landslide
layer, or other reference product for this ground.

## Deliverables

Deliver these two required regular, self-contained files in `/results`. Outputs may
not contain symbolic links; copy in every needed file. No project, report,
excluded-object list or other deliverable is requested.

1. **`/results/landslides.gpkg`** — opens in QGIS, with a vector layer named
   **`coseismic_landslides`**, Polygon or MultiPolygon, one object per feature.
   Declare **EPSG:3100**. At least 99% of features must have valid geometry.
   Required fields:
   - `fid`: a unique, non-null integer identifier per object. The GeoPackage
     integer feature identifier/primary key is accepted without a separate field.
     Identifier numbering is otherwise unrestricted.
   - `area_m2`: a non-null **real** numeric field, the whole polygon's planimetric
     geometry area in square metres in EPSG:3100. Values must be finite and agree
     with geometry within **max(1.0 m², 0.1% of geometry area)**. Additional attributes
     are allowed but not required.
2. **`/results/inventory.csv`** — UTF-8, optionally with a BOM, comma-separated,
   with header **`fid,area_m2`** in that order and exactly one data row per feature.
   Repeat that feature's identifier and area, matched by `fid`, not row position.
   Row order is unrestricted; IDs must be unique integers. Areas use a decimal
   point, no thousands separator, and may use fixed-point or scientific notation;
   precision is unrestricted within the same area tolerance. No empty/null or
   non-finite values. Standard CSV quoting and LF or CRLF line endings are accepted.

If you identify no qualifying objects, retain the layer schema and CSV header
rather than substituting a report.

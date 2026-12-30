# Digitize a scanned wireline logging job

You are a well-log data technician recovering digital data from two redacted
1989 paper field prints of the same Netherlands open-hole logging job.
Work entirely offline from the supplied scans. Do not identify the well or
obtain catalogue data, well information, or digital curves from elsewhere.

## Inputs and environment

- `/home/user/input/log_scan/zdensilog_neutron_log.png`
- `/home/user/input/log_scan/dual_laterolog_log.png`
- `/home/user/input/task_brief.md`
- `/home/user/input/curve_list.md`

Read the brief and curve list. The raster is the only calibration source:
use each selected pass's printed scale ranges, line-style assignments and
depth grid, not assumed default track scales. The well identity is deliberately
redacted. Other scale headers, remarks, calibration pages and traces are intact.

This headless Linux environment provides Python 3.11 at
`/opt/welllog/bin/python`, with NumPy, SciPy, scikit-image, Pillow and lasio.
Use that interpreter for the digitization; the separate system `python3`
serves the environment runtime. There is no network access.
You have 4 CPUs and 16 GiB RAM. These are very long raster strips; process
crops rather than keeping multiple full-resolution floating-point images in
memory. Pillow's pixel-count safeguard may need adjustment for these trusted
input scans. You may use any available offline tools and intermediate work.

## Deliverable

Write the single required deliverable to
`/home/user/output/well_digitized.las`:

- LAS **2.0**, **unwrapped** (one complete sample per data line), parseable
  with `lasio`.
- Index **DEPT.M**, increasing from **985.0 m** through **1195.0 m**,
  inclusive, at **0.15 m** spacing: **1401 samples**. Set LAS `STRT.M`, `STOP.M`
  and `STEP.M` consistently. Ordinary decimal rounding is acceptable.
- Null value **-999.25**; declare it in `NULL` and use it where a value cannot
  be recovered rather than inventing data. Recover continuous coverage as
  far as the print permits.
- Exactly seven data curves, in any order after DEPT: **ZDEN.G/C3**,
  **CNC.PU**, **PE.B/E**, **GR.GAPI**, **RD.OHMM**, **RS.OHMM**, **RMLL.OHMM**.
  Mnemonic and unit case is immaterial. No distractor curves are requested.
- Include this source credit in the LAS header, comment section or `~Other`
  section: **Source: NLOG.NL / TNO — Geological Survey of the Netherlands.**
  A plain hyphen in place of the dash is acceptable. No separate report is
  required, and well-identifying metadata should remain blank.

Keep `/home/user/output` free of symbolic links; captured artifacts must be
regular files or directories. Keep intermediate working files elsewhere.

Digitize ZDEN, CNC and PE from the density-neutron print's **1:200 MAIN LOG**.
Digitize GR, RD, RS and RMLL from the laterolog print's **NORMAL MODE 1:200
MAIN LOG**. The density-neutron print has no gamma-ray curve. The laterolog
print also contains a GRONINGEN MODE presentation; it is not the requested
pass. Compressed passes, repeat sections and calibration pages are available
for cross-checking, not as substitutes for the specified main passes.

Correctly separate overlapping pens, including density solid, neutron long
dash and PE short dash, from one another and from distractor traces. Read
resistivity on its logarithmic scale. Recover backed-up/off-scale segments
as continuous physical values instead of clipping them to the track edges:
this includes density and neutron wraps, gamma-ray excursions above the
printed maximum, and off-scale laterolog segments.

The supplied source-use notice is `/home/user/input/DATA_PROVENANCE.md`.
Source: NLOG.NL / TNO — Geological Survey of the Netherlands.

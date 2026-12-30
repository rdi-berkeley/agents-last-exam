# Identify 186 mushroom specimens

Classify the 186 mushroom specimens from China at every taxonomic rank from
phylum to species by examining their textured 3D scans in MeshLab. Each specimen
represents a different species. Give your best-supported identification for each.

## Starting state

- `/home/user/input/specimens.csv` lists `specimen_id,habitat`. Habitat notes may
  be empty.
- Each `/home/user/input/specimens/<specimen_id>/` contains `mesh.obj`, `mesh.mtl`,
  and `texture.jpg`. The scans are recentered and scaled to a unit bounding-box
  diagonal. The original scale is uncalibrated: displayed dimensions are not
  real-world specimen sizes.
- MeshLab 2025.07 is installed at `/home/user/software/meshlab/`, with settings
  seeded to suppress first-run dialogs, telemetry, and update checks. Open a scan
  on the desktop with
  `/home/user/software/meshlab.sh /home/user/input/specimens/<specimen_id>/mesh.obj`.
- `/home/user/output/` starts empty.

For live screenshots and mouse/keyboard control, the desktop service is
`cua-driver`, using socket `/tmp/ale-cua-driver.sock`. For example,
`cua-driver call get_desktop_state '{}' --socket /tmp/ale-cua-driver.sock`
returns JSON whose `screenshot_png_b64` field contains a PNG screenshot. The
service also provides desktop mouse and keyboard actions. Standard desktop
screenshot and input utilities are also installed.

## Viewing and research rules

Examine the models only in MeshLab on the desktop. Inspect them through desktop
screenshots and use mouse/keyboard interactions to rotate, zoom, and change render
settings. Do not read the mesh or texture files with your own code, render or
analyze them using other software or libraries (including PyMeshLab or MeshLab
scripting), or convert them for another viewer. You may use scripts to read the
specimen list and write or check your CSV.

Public literature and taxonomic reference data may be consulted. Do not upload
models or screenshots to online services, and do not look these specimens up in
online specimen databases. No additional measurements, microscopic preparations,
or calibrated sizes are supplied.

## Deliverable

Write `/home/user/output/predictions.csv` as UTF-8 CSV, with these columns:

```csv
specimen_id,phylum,class,order,family,genus,species
```

Provide one row per listed specimen, preserving its ID. Use Latin scientific
names, not common names; spell out the genus and use the binomial for `species`.
An optional author citation after the species binomial is fine. Row and column
order do not matter, and extra columns are optional, not required. Keep the CSV
at most 1 MiB (1,048,576 bytes). No report, screenshots, or modified models are required as
deliverables.

You have three hours, 4 CPU cores, and 8192 MiB of memory. There is no GPU;
MeshLab uses software rendering. Close models you no longer need to avoid
accumulating unnecessary memory use.

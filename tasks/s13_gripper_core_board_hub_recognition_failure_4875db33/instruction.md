# Gripper core board: hub recognition failure

The hub on the first V3.0 gripper core board prototype is not recognized by its host.
Inspect the supplied schematic and PCB, diagnose the problem, and specify the repair.
Support the diagnosis with traceable evidence from both design views. Identify the
changes needed on the prototype and explain how to verify host recognition after repair.

The supplied files are in `/home/user/input/`:
- `Gripper_Core_V3.epro2`: native EasyEDA project containing the schematic and PCB.
- `V3_Schematic.enet`: schematic netlist export.
- `V3_PCB_BOM.csv`: PCB bill of materials.
- `V3_Gerber.zip`: fabrication and board test-data exports.
- `START_HERE.txt`: the original problem statement.

This is a desk-based engineering handoff. No physical prototype is connected to this
computer, so propose the repair and test procedure; do not present unperformed bench
tests as observations. You do not need to edit the CAD project or produce a manufacturing
release. Evidence may be cited by source file, sheet, component, pin/net, board position,
or a clearly annotated figure; screenshots are not mandatory.

## Deliverable

Write `/home/user/output/report.md` as a UTF-8 Markdown report (a UTF-8 BOM and either
common line-ending convention are accepted). Include your diagnosis, evidence from the
schematic and PCB, prototype repair specification, and verification procedure. Choose
your own headings, order, language, and use of prose or tables. Keep the report within
32,000 characters, counting each line break once; no particular section titles or
machine-readable fields are required.

If helpful, include up to four supporting PNG or JPEG figures, named `figure1.png`
through `figure4.png` or `figure1.jpg` through `figure4.jpg`, using only one extension
per number. Each figure should be at most 2048 pixels in either dimension and 8 MiB in
size. Put all decisive content in the report
and those figures; other working files need not be delivered. Outputs may not contain
symbolic links; copy in every needed file.

## Environment

You have 2 CPUs and 4 GiB RAM in a Linux desktop container. EasyEDA Pro is installed
and can be launched with `easyeda-pro`; its installed CLI documentation is in
`/opt/easyeda-pro/docs/`. Linux replaces the source workstation's Windows OS, not the
EDA application. Python 3, unzip, gerbv, and text tools are also available for inspecting
the supplied exports. Internet access is available for component documentation.

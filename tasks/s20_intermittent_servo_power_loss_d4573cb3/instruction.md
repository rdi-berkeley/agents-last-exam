# Intermittent servo power loss

One of the servos intermittently loses power. Diagnose the reported behavior in
`/home/user/input/Servo_Controller/` and return an editable repaired project.
The issued design contains two PCBs and their schematics. Read
`/home/user/input/CONVERSION.md` for the CAD substitution and source provenance.

Show the actual PCB changes with traceable before-and-after evidence, and compare
the affected pads and nets with the saved schematic. Preserve the original board
outlines, mounting features, other components and their functions. Show that the
original high-current delivery and return paths, protection and communication
still meet their design requirements. Include a reproducible procedure for checking
that servo power stays continuous during normal operation.

## Deliverables

Write the following under `/home/user/output/`:

- `repaired/`: complete, editable KiCad projects for both boards. Retain the
  top-level project, PCB and schematic paths `Arm/Arm.kicad_pro`,
  `Arm/Arm.kicad_pcb`, `Arm/Arm.kicad_sch` and the corresponding three paths
  under `Hand/` named `Hand`. Include every referenced schematic sheet, local
  symbol/footprint library, library table and design-rule file needed to reopen
  and edit them. Supporting filenames and internal organization are otherwise
  unrestricted; use project-relative references.
- `evidence.md`: a self-contained UTF-8 Markdown engineering record of the diagnosis,
  implemented repair, before/after evidence, schematic comparison, mechanical and
  electrical regression verification, and repeatable verification procedure.
  Use any clear structure, tables, units and ordering. Identify the native objects
  and source documents supporting the findings. Keep the report within 6,000 words;
  supporting data may be attached in `evidence/`, but put the decisive findings and
  their evidence locations in the report itself.
- `evidence/` is optional for supporting drawings, images, raw CAD results, tables,
  or calculations. Use ordinary document/data formats and relative references from
  the report. These support, rather than replace, the editable project and report.

No physical assembly, test hardware, as-built harness/enclosure measurements or
bench log is supplied. A reproducible CAD verification with a clearly marked
first-article bench verification plan is sufficient. Distinguish measured hardware
results, CAD findings, engineering estimates and untested assumptions; do not
represent a proposed test as a successful hardware test.

## Environment

The environment has 4 CPUs and 8 GiB RAM. It provides Linux KiCad in place of
EasyEDA Professional, whose activation is unavailable. Use `kicad-nightly` for
the editor and `kicad-cli-nightly` for native command-line operations. Deliver
projects that open in the installed KiCad. The unchanged original EasyEDA
archive is retained under `/home/user/input/original/` as source provenance.
Python, Pillow, Shapely and an S-expression parser are also installed. Internet
access is available for component documentation. Work on copies of the inputs.

Outputs may not contain symbolic links. Copy every needed file into the delivery
directory rather than relying on links or files elsewhere in the environment.

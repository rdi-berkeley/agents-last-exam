# Repair the two-board I/O assembly

CAN communication is intermittent. When equipment is connected to the relay
outputs, the assembly can suddenly lose power and suffer damage. Equipment
includes both AC and DC loads. Inspect both boards, diagnose the reported
behavior, and submit the repaired editable design for the complete assembly.

The issued native project is `/home/user/input/Assembly.epro2`. The complete
operating and installation conditions are in
`/home/user/input/Acceptance_Conditions.html` and the numerical installation
equivalent is `/home/user/input/Service_fixture.json`. Use both documents,
including the control supply, qualification cable lengths, contact timing and
electrical port bounds.

Keep each board at its original in-plane height. Board length may change up to
157 mm inclusive. The center of each board-to-board connector must be within
7 mm of the board width centerline, measured across the fixed height using the
center of the connector body. Retain all original prohibited areas and their
restrictions. Preserve mating, access, fit and operation of other components.

Each output must support all six load cases in Acceptance_Conditions.html,
through one on-board COM–NO contact pair, one energized output at a time,
5 s on and 5 s off. Separate installation populations for the three supply
voltages are allowed. The owner accepts the original relay type in every listed
duty, including the 220 V AC contactor coil. You may retain it; all operating
and protection requirements still apply.

Use two nodes on one linear Classical CAN 2.0B bus at 500 kbit/s, up to 1 m
of external 120 Ω twisted pair, one 120 Ω termination at each physical end
(two in total), and an 80% nominal sample point. Both nodes must transmit and
receive, including during load switching. All eight existing inputs must retain
their 0 V inactive and 9–24 V active static function with an independent field
return and no supplied common ground to the controller. Each must survive a
reversed 24 V field connection for 60 s without permanent damage or controller
pin over-stress, and work again when normal wiring is restored.

## Deliverables

Write the final deliverables under `/home/user/output/`:

- `project/`: one native `.epro2` project archive, with any filename, containing
  both editable schematics, both PCB layouts, and the libraries needed to reopen
  them in EasyEDA/LCEDA Professional. Do not place historical or alternate final
  projects in this directory.
- One `review.md`, `review.html`, or `review.pdf`: a short record of the checks
  on each board, changes made, and native evidence for each result. Identify the
  exact submitted project and any controlling fitted populations. Review the
  as-submitted hardware under all public conditions. You may retain a function
  already meeting the requirements with supporting evidence. Report organization
  and calculation methods are your choice; there is no required table schema.
- Any supporting calculations, component information or configuration files
  needed to reproduce your results: use any filenames below `evidence/` and
  refer to them from the review. These may be text, HTML, PDF, images, JSON/CSV,
  or source scripts; include their dependencies or describe the installed tools
  needed to use them. Extra files do not substitute for the editable project.

Outputs may not contain symbolic links. Copy in every needed file rather than
linking to another directory. Acceptance is a hardware design review; firmware,
prototypes, live traffic runs, frame-loss/dropout statistics and physical load
tests are outside the deliverable.

## Workstation

The native LCEDA (EasyEDA) Professional Linux client is installed and activated;
it replaces the Windows workstation while retaining the native project format.
Launch it with `lceda-pro` or the desktop launcher. Python with NumPy, SciPy,
Shapely, NetworkX and Pillow is also available. The workstation has 4 CPUs and
8 GiB RAM. Manufacturer websites are accessible for component documentation.

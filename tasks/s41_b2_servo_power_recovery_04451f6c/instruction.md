# S41 B2 Servo Power Recovery

The predecessor hand power module could indicate approximately 8 V at low load.
Its inductors became very hot and the board produced an audible whine. The owner
reports that a later build resolved those symptoms. Exact incident current,
temperature and waveforms are unavailable.

Diagnose the issued EasyEDA Professional module and integrate a corrected 24 V
to 8 V source into a fully routed B2 hand actuator and power board using
STM32G474VET6. The power module is the only issued native design; a fresh B2
outline and new circuitry are permitted. Include five protected electronic
output switches, five near-end half-duplex UART paths for five servo groups,
independent logic power, diagnostics and the required upstream interfaces.

Apply `/home/user/input/Interface_and_Test_Spec.txt` in full. The other issued
files in `/home/user/input` are `Power_Module.epro2`, `Components.csv`,
`Connections.csv` and `START_HERE.txt`. Reconcile differences between design
views rather than treating an export as authoritative over the native design.

## Deliverables

Place the complete release package under `/home/user/output`:

- `B2_Revised.epro2`: an archive that opens in EasyEDA Professional with editable
  schematic, fully routed PCB and embedded symbols, footprints and devices.
- A usable copy of the issued native comparison design (`.epro2`).
- Component/BOM and assembly-placement tables, plus pin-level connectivity
  covering the released design, as CSV/TSV (UTF-8 or BOM-marked UTF-16) or XLSX. Design the release
  table schemas yourself and document column meanings and units in the report.
  Each fitted component and terminal must be unambiguously identifiable across
  native views and exports. Identify assembly options and unfitted parts.
- Fabrication outputs: Gerber copper/mask/silkscreen/outline and drill data,
  with the stack and manufacturing notes needed to use them. A ZIP is permitted.
- Mating-side H4/H5 pin order, direction and actuator-lead mapping, in a table
  or the report. If an adapter is used, include its buildable wiring/assembly
  definition and necessary manufacturing information.
- A UTF-8 text/Markdown or PDF engineering report identifying the exact native
  revision and the supporting files. Show the physical implementation in both
  schematic and PCB design views, and report DRC and
  independent netlist reconciliation. Cover diagnosis, circuit and physical
  implementation, interface behavior, design verification and first-article
  release disposition. Organization and supporting filenames are your choice;
  identify their roles in the report. Additional files are allowed.
- Reproducible calculations or simulation materials supporting the report,
  including inputs, assumptions, models/equations, results and reproduction
  instructions. Use ordinary text, source code, CSV/TSV, XLSX, or the installed
  tool's native format, and document the meaning of result fields and units.

Compare the issued design, the revised design and the revised design with each
decisive repair separately reversed or disabled. Use valid, matched stated
circuit conditions within each pair. Trace material changes and retained
power-stage functions to the actual fitted and routed circuit. A reproducible
analytical or simulation comparison can establish design merit; new bench
testing is optional. Clearly distinguish design evidence, predictions,
historical observations and tests actually performed. Provide first-article
pass/fail criteria, stop conditions and any release holds. Do not represent
planned tests as completed measurements.

Outputs may not contain symbolic links; copy every needed file into the package.

## Environment

This Linux workstation provides the EasyEDA Professional desktop client
(`easyeda-pro`, including its CLI), Python with NumPy/SciPy/Matplotlib/Shapely,
ngspice, PDF tools and a desktop. It uses the same native project format as the
Windows client; the deliverable must open in EasyEDA Professional. The installed
client's own documentation is under `/opt/easyeda-pro/docs`. There are 4 CPUs
and 12 GiB RAM. Internet access is available for manufacturer documentation and
component resources. No physical bench or actuator is attached.

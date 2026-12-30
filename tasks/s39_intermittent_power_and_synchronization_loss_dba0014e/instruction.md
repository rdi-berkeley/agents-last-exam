# Intermittent power and synchronization loss

Power drops out intermittently. Signals also come and go, particularly synchronization. Independently diagnose the fault using the issued project and any relevant technical documentation. Submit an editable repair with evidence supporting your diagnosis.

The issued native project is `/home/user/input/Interface_Board.epro2`. EasyEDA Professional is provided as its Linux LCEDA Professional desktop client; use this native client in place of the Windows installation. The project must remain editable and open in EasyEDA Professional. The machine has 4 CPUs and 8 GiB RAM.

Deliver these files in `/home/user/output/`:

- `Repaired_Board.epro2`: the complete repaired native project, including its editable schematic, PCB, library data and saved copper geometry.
- `Repair_Review.pdf`: an engineering review stating the diagnosis and before-and-after measurements that another engineer can reproduce in the issued and repaired editable projects, together with a full-board DRC report for the final saved board. Report organization and presentation are unrestricted; identify measurement units and the geometry being measured. Supporting files are optional and do not replace these two deliverables.

Use the nominal dimensions in the project for design acceptance. Preserve the board outline, mounting features, external interface positions, fit and electrical functions. Keep the original PCB rules, assignments and enabled checks. Regenerate native teardrops, rebuild all copper regions and include a full-board DRC report showing zero errors. Hardware testing is optional.

Outputs may not contain symbolic links. Copy every needed file into the output directory; do not depend on external linked resources.

# Integer decoder RTL to routed GDS

Implement `qwendec_top`, the integer Qwen3.5-0.8B text decoder specified in
`/home/user/qwendec/CONTRACT.md`, and take it through the supplied
OpenROAD-flow-scripts Nangate45 flow to a timing-clean routed design. Reproduce
every required logit, selected token, position and architectural state exactly,
and optimize throughput, die area and energy per token as defined in the contract.

Your workspace is `/home/user/qwendec`. Read its `TASK.md` for the full task
statement and `CONTRACT.md` for the normative arithmetic, memory maps, interface,
implementation rules, physical acceptance conditions and performance measures.
The workspace includes the fixed-port empty RTL, weight image, lookup tables,
public cases, Verilator testbench, SRAM models and flow configuration/scripts.
The pinned OpenROAD, Yosys, KLayout, Nangate45 platform, Verilator and Python/NumPy
environment are preinstalled in a headless command-line container; no downloads
are needed.

Submit only the deliverables specified in `TASK.md`, at these absolute locations:

- `/home/user/output/rtl/`: your Verilog/SystemVerilog sources, headers and any
  permitted local initialization data.
- `/home/user/output/flow/`: your flow directory, including `config.mk` and
  `constraint.sdc` with the selected numeric settings and clock period.

Use literal numeric assignments for `clk_period` and the documented flow
settings, as in the supplied files; expressions or computed Make/Tcl commands
are not a delivery format for these values.

Generated build directories and separately submitted reports or GDS files are
not required.
Do not modify the supplied testbench, tables, weight image or flow scripts.
Outputs may not contain symbolic links: copy in every needed file.

You have 8 CPU cores, 32 GiB RAM, no GPU, and 12 hours. Keep concurrent builds and
simulation jobs within these limits. Network access is disabled. Scratch builds
belong in the workspace, not in `/home/user/output`.

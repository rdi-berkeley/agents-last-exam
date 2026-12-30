Our sensor front end on SKY130 has a programmable-gain stage in front of the ADC, and what we need from you is the amplifier inside it. The stage itself is done: a fully differential switched-capacitor gain stage, bottom-plate sampled, reset every cycle, 6-bit gain code, gain (8 + code)/8 from 1 to 8.875, 40 MS/s, 1 pF load on each output. We own the capacitors and switches and you cannot change them. You give us the OTA, and with it everything the OTA needs: bias currents, reference voltages, common-mode feedback.

We drive it to +-1 V differential at the output, on a 1.8 V supply that can sag to 1.62 V, from -40 to 125 C, on all five process corners. What we care about is how close the output gets to the ideal gain at the end of the amplify phase, at the worst of all those conditions, and how much current it takes to get there.

Design it at transistor level with the SKY130 devices listed in `/opt/ale/vga/interface.md`: MOSFETs, poly resistors, MIM caps, and the pnps if you want a bandgap-style reference. No ideal elements of any kind. You get vdd, vss, an ideal VCM = VDD/2 to use as a reference (not as a supply), and the two clock phases p1, p2. The interface, netlist rules, fixed testbench and engineering measurement tools are in `/opt/ale/vga`. ngspice 47 is installed with the SKY130 models at `$SKY130A`.

Put these in `/output`:
- `ota.sp`, your netlist, top subckt `ota` with the port order in the interface
- `notes.md`, a short description of the design (kept for review, not graded)

## Engineering requirements

The OTA must operate throughout the full gain and output range at 45 PVT points (TT, SS, FF, SF, FS x -40, 27, 125 C x VDD 1.62, 1.8, 1.98 V). At each point, accuracy is log2(1 V / worst absolute error). Maximize worst-case accuracy, with lower average supply current as the secondary objective. Meet these requirements:
- the netlist follows the rules
- every run completes, and the average current into vcm, p1 and p2 is below 5 uA each
- accuracy is at least 7 bits at every one of the 45 points
- average supply current over the 45 points at most 2.42 mA, area at most 2138 um^2 (W*L for transistors, w*l for MIM caps, see the interface).

## Environment and delivery

You have 4 CPU cores, 8 GiB RAM, and 2 hours, with no network access. All models
and tools are installed. `python3` is Python 3.12 for the environment and measurement tools;
`/usr/bin/python3.10` is also available. Both have NumPy and SciPy. Work files may
be kept under `/home/user/work`; only `/output` is collected.

Outputs may not contain symbolic links. Copy every needed file into the output
directory rather than linking to it. `ota.sp` must be a regular UTF-8 text file;
`notes.md` is retained for review and does not affect the score. The public tools
provide practice measurements. Do not change the fixed
stage, its models, or its measurement conventions.

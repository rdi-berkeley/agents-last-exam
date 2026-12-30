#!/usr/bin/env python3
"""SC PGA testbench. usage: tbgen.py ota.sp corner temp vdd out.cir meta.json [vectors.json]
vectors.json (optional): list of [code, a] measured after the warm-up; the input is vid = a/gain, so a is the ideal
differential output in volts. Default: the public example set below.
Fully differential, bottom-plate sampled, reset-to-VCM (non-autozeroing) fixed SC gain stage.
Per side: array = base 8 Cu (always used) + binary groups 1..32 Cu (code bits), all top plates on the
virtual ground x; a used group's bottom plate takes Vin in p1 and VCM in p2, an unused one stays at VCM.
Cf = 8 Cu, left plate on x, right plate at VCM in p1 and on OUT in p2. x reset to VCM in p1e (opens
early), OUT reset to VCM in p1. Gain = (8 + code)/8."""
import json, sys, random
ota, corner, temp, vdd, out, mf = sys.argv[1:7]
temp, vdd = float(temp), float(vdd)
import os
from check_netlist import check, load_model_parameters
PDK = os.environ.get("SKY130A") or open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".pdkpath")).read().strip()
netlist = check(ota, model_parameters=load_model_parameters(PDK))
if not netlist["ok"]:
    raise SystemExit("Invalid OTA netlist: " + "; ".join(netlist["errors"]))
TCK = 25.0; NOV = 1.0; EARLY = 0.5
CU = 25e-15; CF = 8 * CU; CL = 1e-12
VCM = vdd / 2
GROUPS = [8, 1, 2, 4, 8, 16, 32]           # group 0 = base (always used)
codes = [0, 8, 24, 56, 63]
vecs = [(0, 0.3), (24, -0.1), (63, 0.05), (8, -0.4), (0, 0.0), (56, 0.08)] * 10   # warm-up (60 cycles, 1.5 us), not measured
NWARM = len(vecs)
if len(sys.argv) > 7:
    scored = [(int(c), float(a)) for c, a in json.load(open(sys.argv[7]))]
else:
    scored = [(c, a) for c in codes for a in (1.0, -1.0, 0.5, -0.25, 0.0, 0.9, -0.9)]
for c, a in scored:
    vecs.append((c, a / ((8 + c) / 8)))
L = [f"* SC PGA tb {corner} {temp} {vdd}", f'.lib "{PDK}/libs.tech/ngspice/sky130.lib.spice" {corner.lower()}',
     f".temp {temp}", f'.include "{ota}"',
     ".subckt sky130_ale_sc_tg a b c cb vdd vss w=4 nf=1", "Xn a c b vss sky130_fd_pr__nfet_01v8_lvt W={w} L=0.15 nf={nf}", "Xp a cb b vdd sky130_fd_pr__pfet_01v8_lvt W={2*w} L=0.35 nf={nf}", ".ends",
     f"Vdd vdd 0 {vdd}", "Vss vss 0 0", f"Vcm vcm 0 {VCM}"]
ev = {"p1": [], "p1e": [], "p2": []}; samples = []
for i in range(len(vecs)):
    t0 = i * TCK
    a, b = t0 + NOV, t0 + TCK / 2 - NOV
    ev["p1"].append((a, b)); ev["p1e"].append((a, b - EARLY)); ev["p2"].append((t0 + TCK / 2, t0 + TCK - NOV))
    samples.append(t0 + TCK - NOV - 0.05)
tend = len(vecs) * TCK
def pwl(pts):
    return "PWL(" + " ".join(f"{t:.3f}n {v:g}" for t, v in pts) + ")"
def clock(n):
    s = [(0, 0)]
    for a, b in ev[n]: s += [(a, 0), (a + 0.1, vdd), (b, vdd), (b + 0.1, 0)]
    return s
def held(vals):        # value per cycle, switched at the start of each cycle (all switches off then)
    s = [(0, vals[0])]
    for i, v in enumerate(vals):
        t0 = i * TCK
        if i: s += [(t0 - 0.4, vals[i - 1]), (t0 - 0.2, v)]
    return s
for n in ev:
    L.append(f"V{n} {n} 0 {pwl(clock(n))}"); L.append(f"B{n}b {n}b 0 V={vdd}-V({n})")
L.append(f"Vip vip 0 {pwl(held([VCM + v / 2 for c, v in vecs]))}")
L.append(f"Vin vin 0 {pwl(held([VCM - v / 2 for c, v in vecs]))}")
for g in range(1, len(GROUPS)):
    L.append(f"Vk{g} k{g} 0 {pwl(held([vdd if (c >> (g - 1)) & 1 else 0 for c, v in vecs]))}")
L.append(f"Vk0 k0 0 {vdd}")
for g in range(len(GROUPS)):
    # s1 = p1 & used, s2 = p2 | ~used (ideal digital gate drive)
    L.append(f"Bs1_{g} s1_{g} 0 V={vdd}*(V(p1)/{vdd})*(V(k{g})/{vdd})"); L.append(f"Bs1b_{g} s1b_{g} 0 V={vdd}-V(s1_{g})")
    L.append(f"Bs2_{g} s2_{g} 0 V={vdd}*(1-(1-V(p2)/{vdd})*(V(k{g})/{vdd}))"); L.append(f"Bs2b_{g} s2b_{g} 0 V={vdd}-V(s2_{g})")
for side, vi, x, o in (("p", "vip", "xm", "outp"), ("n", "vin", "xp", "outn")):
    for g, m in enumerate(GROUPS):
        w = max(4, 4 * m); nf = max(1, w // 4)
        L.append(f"Cs{side}{g} b{side}{g} {x} {CU*m:g}")
        L.append(f"Xa{side}{g} {vi} b{side}{g} s1_{g} s1b_{g} vdd vss sky130_ale_sc_tg w={w} nf={nf}")
        L.append(f"Xb{side}{g} b{side}{g} vcm s2_{g} s2b_{g} vdd vss sky130_ale_sc_tg w={w} nf={nf}")
    L.append(f"Cf{side} {x} f{side} {CF:g}")
    L.append(f"Xf1{side} f{side} vcm p1 p1b vdd vss sky130_ale_sc_tg w=16 nf=4")
    L.append(f"Xf2{side} f{side} {o} p2 p2b vdd vss sky130_ale_sc_tg w=32 nf=8")
    L.append(f"Xr{side} {x} vcm p1e p1eb vdd vss sky130_ale_sc_tg w=16 nf=4")
    L.append(f"Xo{side} {o} vcm p1 p1b vdd vss sky130_ale_sc_tg w=16 nf=4")
    L.append(f"Cl{side} {o} 0 {CL:g}")
# ammeters on the OTA's reference/clock pins: these are ideal sources and must not feed the OTA DC current
L += ["Vavcm vcm vcm_o 0", "Vap1 p1 p1_o 0", "Vap2 p2 p2_o 0"]
L.append("Xota vdd vss xp xm outp outn vcm_o p1_o p2_o ota")
L.append(f".tran 0.02n {tend}n")
L.append(".control\nrun\nlet vod = v(outp)-v(outn)")
for i, ts in enumerate(samples):
    L.append(f"meas tran o{i} FIND vod AT={ts:.3f}n")
L.append(f"meas tran omax MAX V(outp) FROM=1n TO={tend}n\nmeas tran omin MIN V(outp) FROM=1n TO={tend}n")
L.append("meas tran iavg AVG I(Vdd) FROM=50n TO=%gn" % tend)
for n in ("vcm", "p1", "p2"):
    L.append(f"meas tran ia{n} AVG I(Va{n}) FROM=50n TO={tend}n")
L.append(".endc\n.end")
open(out, "w").write("\n".join(L) + "\n")
json.dump(dict(vecs=vecs, samples=samples, nwarm=NWARM), open(mf, "w"))

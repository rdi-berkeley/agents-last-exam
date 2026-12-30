"""MANDREL hard feasibility checker (2D/2.5D planar duct cavity, mm).
The placement overlay is snapped to a 1e-6 mm grid
for GEOS robustness.
usage: python3 check.py INSTANCE_DIR PLAN_JSON  -> prints JSON {pass, fails, ...}"""
import json, math, sys
from pathlib import Path
import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely.prepared import prep

STEP = 0.5          # max vertex displacement between checked samples (mm)
AREA_TOL = 0.25     # mm^2, tolerance for wall / remaining-piece intrusion and for lying outside the cavity
INSIDE_PAD = 0.25   # mm, placement: pieces may exceed the cavity outline by this much
OVERLAP_TOL = 12.5  # mm^2, placement: total pairwise overlap allowed
COVER = 0.995       # fraction of the cavity area that must be covered
OUT_OFF = 1.0       # mm, final pose must lie this far beyond the port line
SNAP = 1e-6         # mm, grid used only for the placement overlay (union / coverage)


def load(d):
    cav = json.loads((Path(d) / "cavity.json").read_bytes())
    par = json.loads((Path(d) / "params.json").read_bytes())
    return cav, par


def exit_halfplane(cav, C, off):
    A = np.array(cav["port"][0], float); B = np.array(cav["port"][1], float)
    t = (B - A) / np.linalg.norm(B - A); nrm = np.array([-t[1], t[0]])
    c = np.array(C.representative_point().coords[0])
    if np.dot(c - A, nrm) > 0: nrm = -nrm
    A2 = A + nrm * off; Big = 1e5
    return Polygon([A2 - t*Big, A2 + t*Big, A2 + t*Big + nrm*Big, A2 - t*Big + nrm*Big])


def pose_xy(V, p):
    # Exact quarter turns keep a vertex on the port boundary on that boundary.
    if p[2] % 90 == 0:
        quadrant = int((p[2] % 360) // 90)
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[quadrant]
    else:
        th = math.radians(p[2])
        c, s = math.cos(th), math.sin(th)
    return np.stack([c*V[:,0] - s*V[:,1] + p[0], s*V[:,0] + c*V[:,1] + p[1]], 1)


def score(inst_dir, plan_path):
    fails = []
    cav, par = load(inst_dir)
    C = Polygon(cav["polygon"]); delta = par["delta"]
    plan_bytes = Path(plan_path).read_bytes()
    try:
        plan = json.loads(plan_bytes)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        return {"pass": False, "fails": [f"malformed JSON: {error!r}"[:300]]}
    if not isinstance(plan, dict):
        return {"pass": False, "fails": ["plan must be a JSON object"]}
    pcs = plan.get("pieces")
    if not isinstance(pcs, list) or not pcs: return {"pass": False, "fails": ["no pieces"]}
    if len(pcs) > par["N_max"]: fails.append(f"count {len(pcs)} > N_max {par['N_max']}")
    polys = []; ids = set()
    for k, pc in enumerate(pcs):
        if not isinstance(pc, dict) or "outer" not in pc or "path" not in pc:
            return {"pass": False, "fails": fails + [f"piece {k} must contain outer and path"]}
        try:
            V = np.asarray(pc["outer"], float); path = np.asarray(pc["path"], float)
        except (TypeError, ValueError, OverflowError) as error:
            return {"pass": False, "fails": fails + [f"piece {k} malformed numbers: {error!r}"[:200]]}
        if not (V.ndim == 2 and V.shape[1] == 2 and len(V) >= 3 and np.isfinite(V).all()):
            return {"pass": False, "fails": fails + [f"piece {k} needs finite polygon coordinates"]}
        if not (path.ndim == 2 and path.shape[1] == 3 and len(path) >= 2 and np.isfinite(path).all()):
            return {"pass": False, "fails": fails + [f"piece {k} needs at least two finite pose triples"]}
        P = Polygon(V)
        pid = str(pc.get("id", k))
        if pid in ids: fails.append(f"dup id {pid}")
        ids.add(pid)
        if not P.is_valid: fails.append(f"{pid}: invalid polygon")
        if P.area < par["A_min"]: fails.append(f"{pid}: area {P.area:.1f} < A_min")
        if np.abs(path[0]).max() > 1e-9: fails.append(f"{pid}: path must start at [0,0,0]")
        polys.append((pid, V, P, path))
    if fails: return {"pass": False, "fails": fails[:20]}
    # placement: inside cavity, no overlap, coverage (overlay on a 1e-6 mm grid for robustness)
    Cb = C.buffer(INSIDE_PAD)
    for pid, V, P, _ in polys:
        e = P.difference(Cb).area
        if e > AREA_TOL: fails.append(f"{pid}: outside cavity by {e:.3f} mm2")
    Ps = [shapely.set_precision(p[2], SNAP) for p in polys]
    Cs = shapely.set_precision(C, SNAP)
    U = unary_union(Ps)
    ov = sum(p.area for p in Ps) - U.area
    if ov > OVERLAP_TOL: fails.append(f"pieces overlap total {ov:.2f} mm2")
    miss = Cs.difference(U).area
    if miss > (1 - COVER) * C.area: fails.append(f"coverage: {miss:.1f} mm2 of cavity uncovered ({100*miss/C.area:.2f}%)")
    if fails: return {"pass": False, "fails": fails[:20]}
    # extraction in list order
    F = C.buffer(delta).union(exit_halfplane(cav, C, 0.0)); Fp = prep(F)
    OUT = prep(exit_halfplane(cav, C, OUT_OFF))
    nsamp = 0
    for k, (pid, V, P, path) in enumerate(polys):
        rest = [q[2] for q in polys[k+1:]]
        R = unary_union(rest).buffer(-delta) if rest else None
        Rp = prep(R) if R is not None and not R.is_empty else None
        bad = None
        for j in range(len(path) - 1):
            a, b = path[j], path[j+1]
            disp = np.linalg.norm(pose_xy(V, b) - pose_xy(V, a), axis=1).max()
            if not math.isfinite(disp):
                bad = f"{pid}: path displacement exceeds finite numeric range"; break
            n = max(1, int(math.ceil(disp / STEP)))
            for i in range(1, n + 1):
                p = a + (b - a) * (i / n)
                if not np.isfinite(p).all():
                    bad = f"{pid}: interpolated pose exceeds finite numeric range"; break
                M = Polygon(pose_xy(V, p)); nsamp += 1
                if not Fp.contains(M):
                    e = M.difference(F).area
                    if e > AREA_TOL: bad = f"{pid}: hits wall at waypoint {j}->{j+1} t={i/n:.2f} (area {e:.2f} mm2 beyond delta)"; break
                if Rp is not None and Rp.intersects(M):
                    e = M.intersection(R).area
                    if e > AREA_TOL: bad = f"{pid}: hits remaining pieces at waypoint {j}->{j+1} t={i/n:.2f} (area {e:.2f} mm2)"; break
            if bad: break
        if not bad and not OUT.contains(Polygon(pose_xy(V, path[-1]))):
            bad = f"{pid}: final pose not fully outside the port"
        if bad: fails.append(bad); break
    return {"pass": not fails, "fails": fails, "n_pieces": len(polys), "samples": nsamp}


if __name__ == "__main__":
    print(json.dumps(score(sys.argv[1], sys.argv[2])))

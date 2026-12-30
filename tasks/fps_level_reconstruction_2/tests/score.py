"""Deterministic scorer for fps_level_reconstruction (two storeys, 20 piece types, 0.5 m prop lattice).

    python scripts/score.py --output <dir containing final.blend> --reference reference [--json <out.json>]
                            [--blender <blender.exe>]

1. Blender (headless, --factory-startup, autoexec disabled) runs scripts/extract_level.py on <output>/final.blend.
   It walks the LEVEL collection of the active scene iteratively and writes every visible kit piece with its world
   pose.  Only rendered content counts: objects / child collections with "Disable in Renders" or "Disable in
   Viewports", objects with camera-ray visibility off, and child collections excluded from the view layer are
   skipped; LEVEL itself counts only if some path to it from the scene collection has no excluded or disabled
   collection (a render-disabled or excluded parent collection of LEVEL = no delivery).  Geometry is evaluated in
   its render state, and a mesh object whose viewport and render geometry can differ (a modifier with show_viewport
   != show_render, Subdivision Surface / Multires levels != render levels, a Geometry Nodes tree with an "Is
   Viewport" node) is never a kit piece. Every visible surface object, recognized or not, supplies triangulated
   physical evidence independently of piece credit. Pieces are recognised against reference/kit_fingerprints.json, never
   by name: a collection
   instance counts only if the instanced collection's visible content (object count, evaluated mesh signatures incl.
   face connectivity, internal transforms relative to its instance offset) equals a kit collection, and its pose is
   the instancing empty's world matrix; mesh objects count if their evaluated mesh is a kit mesh.  A LEVEL
   collection not linked into the active scene (or excluded / disabled) is an error (score 0).  A door leaf +
   doorway frame in one edge slot is a door; a frame alone is a doorway; a leaf without a frame is invalid (false
   positive).
2. Pieces are snapped to slots in half-metre units: X = round(2x), Y = round(2y), storey k = round(z / 3).
   Position tolerance 0.20 m, z tolerance 0.15 m, yaw tolerance 5 deg (multiples of 90), upright (<= 5 deg tilt),
   unit scale (+-5 %), not mirrored, not sheared (|cos| between two local axes <= 0.01), and the slot kind must fit
   the type (cell / edge with matching orientation / corner / prop lattice point).  Anything else is invalid and
   counts as a false positive.
3. Four weighted F1 components (precision vs ALL hidden pieces, recall vs OBSERVABLE hidden pieces,
   duplicates in one slot are false positives):
     floor  0.20  walkable cells: (cell, storey) -> walk | stairs + ascent direction
     edges  0.30  wall-type modules: (edge, storey) -> solid | window | passage | railing
     detail 0.25  look-alike variants and landmarks: (slot) -> exact type (+ facing side for decorated walls);
                  types floor_grate, wall_cracked, doorway, doorway_arch, door, wall_torch, wall_lantern,
                  wall_banner_red, wall_banner_blue, wall_shield.  Recall uses the "type observable" flag.
     props  0.25  pillar, crate, crate_small, barrel, chest: (0.5 m lattice point, storey) -> type (+ chest facing)
   piece_score = sum(weight * F1)
4. Navigation graph QA plays (scoring_graph; BFS, one step per cell): floor cells of a storey are linked across an
   edge unless a solid wall, window or railing stands on it. All rendered geometry additionally participates in
   continuous swept clearance checks across passages and along stairs, independent of its identity or pose credit.
   Collision uses actual surface triangles and closed-shell interiors, not filled doorway/stair bounding boxes.
   A 0.4 m wide walking body can move laterally within the cell or stair tread; clearance extends from 0.1 to 1.8 m
   above the support. Recognized opening door leaves remain dynamic. Stair support geometry is excluded only from
   its own flight's clearance check, with the kit's sixteen 0.25 m treads rising 0.1875 m each.
   Given geometry: every floor / stairs piece of the original whose slot is NOT observable (truth.json obs_slot
   false) is added as walkable unless the rebuild already has a cell piece / flight there -- leaving out a
   piece the capture does not show never cuts a route and never makes a level unplayable.
   A stairs piece at cell c with ascent d occupies c and c+d on its storey (floor slabs there are ignored); the
   flight is walkable ONLY if no blocking module stands on the entry edge (c-d | c, storey k), inside the flight
   (c | c+d, storeys k and k+1) or on the arrival edge (c+d | c+2d, storey k+1), and no floor slab of storey k+1
   covers c or c+d (head room).  A walkable flight links c-d (entry) -> c -> c+d -> c+2d on the storey above
   (arrival); a blocked or covered flight is not walkable from either end.
   Hole tolerance (capped): a cell without a floor slab whose four sides are all present in the rebuild (each side a
   floor cell across a free edge or a blocking module, >= 2 floor neighbours) is walked over, but at most ONE such
   cell per room / gallery-storey / corridor region of the original layout (truth.json meta; the lexicographically
   first candidate).  Every other missing slab cuts the routes across it; every missing slab costs its piece credit.
5. route_quality Q: for every scored anchor pair (a, b) (truth.json; original walking distance d*),
   with d the walking distance on the rebuild,
       q_ab = I(both endpoints exist as floor cells and are connected) * exp(-|d - d*| / max(d*, 1))
   Q = sum w_ab q_ab / sum w_ab,  w_ab = W(g_a) W(g_b) / (n_g(a) * n_g(b)), where n_g is the number of anchors in the
   anchor's group (truth.json anchor_groups) and W its group weight (anchor_group_weights): the groups are rooms
   (centre, corners and up to four landmark cells off the walked path; incl. side rooms only looked into), gallery
   ends, stairs ends (W = 1) and one group per corridor (its two entrance cells, W = 1/2), so every pair of rooms /
   galleries / stairs weighs at most W W in total however many anchors it has and corridor entrances do not
   dominate.  Scored pairs (evidenced_pairs, used by generator/make_truth.py): every connected pair whose d* is
   also realised by the reference rebuilt from its required pieces alone on this same graph (same given cells, same
   hole rule); a pair that fails this test would be absent from truth.json without re-weighting (for this level
   none fails: all 11781 connected pairs are scored).  So a rebuild with every required piece right has Q = 1.
   An unplayable or mis-connected level (missing, unreachable or detoured routes) loses this
   factor.  The exact-distance share (route_exact) and endpoint/connectivity shares are reported as diagnostics.
6. Acceptance (art/level QA sign-off): the rebuild is accepted only if
     (a) piece_score >= 0.90 AND every component F1 (floor, edges, detail, props) >= 0.85, i.e. it reproduces the
         original layout, variants and props to professional standard with no group largely missing,
     (b) it is playable: from the start cell, every room / gallery anchor group has at least one anchor reached and
         every stairs flight of the original has both cells walkable and reached (playability()).
   Sign-off is separate from continuous quality: score = piece_score * route_quality for every evaluable rebuild,
   including ones that fail sign-off (rejected_by names the failed requirement).
   One global alignment (4 rotations x +-2 cells in x and y) is
   searched by piece_score; the route quality is evaluated at that alignment.
Error classification.  Deliverable problems -> score 0 with an error string, exit code 0: output/final.blend missing,
not a Blender file (successfully read header) or explicitly reported corrupt / unsupported by Blender,
no LEVEL collection, LEVEL not linked into the scene / excluded / disabled.  Evaluator faults -> diagnostic JSON with
infrastructure_error = true and exit code 2 (main.py raises instead of reporting a contestant score): truth.json or
kit_fingerprints.json unreadable or not the expected schema / version (checked at startup), Blender executable
missing, Blender timing out, crashing or exiting without a result and without a deliverable-related message, an
unparseable extractor result, an extractor result flagged infrastructure_error (fingerprint check inside Blender,
an exception in extract_level.py), stat/read failures, ambiguous Blender load failures, or an exception in the scorer.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import stat
import subprocess
import sys
import tempfile
from collections import deque
from collision import SurfaceIndex
from navigation import PhysicalNavigation

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_BLENDER = r"C:\software\Blender-5.0.1\Blender Foundation\Blender 5.0\blender.exe"

CELL_T = ("floor", "floor_grate", "stairs")
SOLID_T = ("wall", "wall_cracked", "wall_torch", "wall_lantern", "wall_banner_red", "wall_banner_blue",
           "wall_shield")
DECOR_T = ("wall_torch", "wall_lantern", "wall_banner_red", "wall_banner_blue", "wall_shield")
PASSAGE_T = ("doorway", "doorway_arch", "door")
EDGE_T = SOLID_T + PASSAGE_T + ("wall_window", "railing")
CORNER_T = ("pillar",)
PROP_T = ("crate", "crate_small", "barrel", "chest")
DETAIL_T = ("floor_grate", "wall_cracked", "doorway", "doorway_arch", "door") + DECOR_T
ALL_T = CELL_T + EDGE_T + CORNER_T + PROP_T
WEIGHTS = {"floor": 0.20, "edges": 0.30, "detail": 0.25, "props": 0.25}
POS_TOL, Z_TOL, YAW_TOL = 0.20, 0.15, 5.0
ACCEPT_PIECE_SCORE = 0.90
MIN_COMPONENT_F1 = 0.85
STOREY = 3.0
DIRS4 = ((1, 0), (-1, 0), (0, 1), (0, -1))
BLOCK_T = tuple(t for t in EDGE_T if t not in PASSAGE_T)       # solid walls, windows, railings
FORM_ONLY = "tilted/scaled/mirrored/sheared"
OBST_HALF_LEN, OBST_HALF_THICK, OBST_Z = 0.6, 0.1, (0.1, 1.8)   # edge-slot footprint of an obstacle (m)
OBST_RANGE = 150.0                                              # obstacle extents are clipped to +-150 m
FINGERPRINT_VERSION = 3


# ----------------------------------------------------------------------------- slots
def edge_class(t):
    if t in SOLID_T:
        return "solid"
    if t in PASSAGE_T:
        return "passage"
    return t  # wall_window -> window, railing


def snap(p):
    """Piece dict (type, x, y, z, yaw, upright, scale_ok, sheared) -> (slot tuple, yaw_q) or (None, reason)."""
    t = p.get("type")
    if t not in ALL_T:
        return None, "unknown type"
    try:
        x, y, z, yaw = float(p["x"]), float(p["y"]), float(p["z"]), float(p["yaw"])
    except Exception:
        return None, "bad pose"
    if not all(math.isfinite(v) for v in (x, y, z, yaw)):
        return None, "bad pose"
    if not p.get("upright", True) or not p.get("scale_ok", True) or p.get("sheared", False):
        return None, FORM_ONLY
    X, Y = int(round(2 * x)), int(round(2 * y))
    k = int(round(z / STOREY))
    if round(abs(x - X / 2.0), 5) > POS_TOL or round(abs(y - Y / 2.0), 5) > POS_TOL or round(abs(z - STOREY * k), 5) > Z_TOL:
        return None, "off grid"
    q = int(round(yaw / 90.0))
    if abs(yaw - 90.0 * q) > YAW_TOL:
        return None, "yaw not a multiple of 90"
    q %= 4
    mx, my = X % 4, Y % 4
    if t in CELL_T:
        if mx or my:
            return None, "not on a cell"
    elif t in EDGE_T:
        if mx == 2 and my == 0:
            if q not in (1, 3):
                return None, "wall across its edge"
        elif mx == 0 and my == 2:
            if q not in (0, 2):
                return None, "wall across its edge"
        else:
            return None, "not on an edge"
    elif t in CORNER_T:
        if mx != 2 or my != 2:
            return None, "not on a corner"
    return (X, Y, k), q


def rot_xy(X, Y, r):
    for _ in range(r % 4):
        X, Y = -Y, X
    return X, Y


def items_of(t, slot, q):
    """Category items {cat: (key, label)} of one snapped piece (truth frame)."""
    X, Y, k = slot
    out = {}
    if t in CELL_T:
        out["floor"] = (slot, ("stairs", q) if t == "stairs" else "walk")
    if t in EDGE_T:
        out["edges"] = (slot, edge_class(t))
    if t in DETAIL_T:
        out["detail"] = (slot, (t, q) if t in DECOR_T else t)
    if t in CORNER_T or t in PROP_T:
        out["props"] = (slot, (t, q) if t == "chest" else t)
    return out


def categories_of(t):
    c = []
    if t in CELL_T:
        c.append("floor")
    if t in EDGE_T:
        c.append("edges")
    if t in DETAIL_T:
        c.append("detail")
    if t in CORNER_T or t in PROP_T:
        c.append("props")
    return c


# ----------------------------------------------------------------------------- navigation
STAIR_D = {0: (0, 1), 1: (-1, 0), 2: (0, -1), 3: (1, 0)}


def nav_graph(pieces, regions=None, given=None, blockers=(), collision=None):
    """pieces: [(type, (X, Y, k), q)] in the truth frame -> adjacency dict over nodes.
    Floor nodes ('F', i, j, k); stair nodes ('S', i, j, k). Disconnected physical components use an extra index.
    regions: {(i, j, k): region id} of the original layout (region_map) -- enables the capped hole tolerance.
    given: [(type, (X, Y, k), q)] reference floor / stairs pieces whose slot is NOT observable (given_cells): each is
    added as walkable geometry unless the rebuild already has a cell piece / flight there, so leaving out a piece
    that the capture does not show never cuts a route (it still costs nothing in the piece match: recall only counts
    observable pieces).
    blockers: additional blocked edge slots for pose-only or legacy bounding-box fixtures.
    collision: rendered surface index used by production for passage and continuous flight clearance."""
    floors = set()
    block = set(blockers)
    stairs = []
    for (t, (X, Y, k), q) in pieces:
        if t in ("floor", "floor_grate"):
            floors.add((X // 4, Y // 4, k))
        elif t in EDGE_T and edge_class(t) != "passage":
            block.add((X, Y, k))
        elif t == "stairs":
            stairs.append((X // 4, Y // 4, k, q))
    if given:
        built_cells = floors | {(i, j, k) for (i, j, k, q) in stairs}
        built_stairs = {(i, j, k) for (i, j, k, q) in stairs}
        for (t, (X, Y, k), q) in given:
            c = (X // 4, Y // 4, k)
            if t == "stairs":
                if c not in built_stairs:
                    stairs.append(c + (q,))
            elif c not in built_cells:
                floors.add(c)
    upper_floors = set(floors)
    occupied = set()
    for (i, j, k, q) in stairs:              # the flight occupies its two cells: no floor node under it
        d = STAIR_D[q]
        occupied |= {(i, j, k), (i + d[0], j + d[1], k)}
    floors -= occupied
    if regions is not None:
        # hole tolerance (capped): a cell without a slab whose four sides are all present in the rebuild -- each side
        # either a floor slab across a free edge or a blocking wall-type module, at least two floor slabs -- is
        # walked over for the route check, but at most ONE such cell per room / gallery-storey / corridor region of
        # the original layout (the lexicographically first candidate of the region); every other missing slab cuts
        # the routes across it.  The missing slab itself is always counted by the piece score.
        cand = {}
        for c in {(i + di, j + dj, k) for (i, j, k) in floors for (di, dj) in DIRS4}:
            if c in floors or c in occupied:
                continue
            i, j, k = c
            sides = [("wall" if (4 * i + 2 * di, 4 * j + 2 * dj, k) in block else
                      "floor" if (i + di, j + dj, k) in floors else None) for (di, dj) in DIRS4]
            if None not in sides and sides.count("floor") >= 2:
                reg = regions.get(c)
                if reg is not None:
                    cand.setdefault(reg, []).append(c)
        holes = {min(cs) for cs in cand.values()}
        floors |= holes
    adj = {}
    physical = PhysicalNavigation(collision, floors) if collision is not None else None

    def link(a, b):
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    for (i, j, k) in floors:
        nodes = physical.floor_nodes((i, j, k)) if physical is not None else {("F", i, j, k)}
        for node in nodes:
            adj.setdefault(node, set())
        for (di, dj) in ((1, 0), (0, 1)):
            n = (i + di, j + dj, k)
            if n in floors and (4 * i + 2 * di, 4 * j + 2 * dj, k) not in block:
                connections = (physical.floor_connections((i, j, k), n) if physical is not None
                               else {(("F", i, j, k), ("F",) + n)})
                for first, second in connections:
                    link(first, second)
    for (i, j, k, q) in stairs:
        d = STAIR_D[q]
        c0 = (i - d[0], j - d[1])            # entry cell (storey k)
        c1 = (i, j)
        c2 = (i + d[0], j + d[1])
        c3 = (i + 2 * d[0], j + 2 * d[1])    # arrival cell (storey k + 1)

        def edge(c, kk):                     # half-metre slot of the edge between cell c and c + d
            return (4 * c[0] + 2 * d[0], 4 * c[1] + 2 * d[1], kk)
        if ((c1[0], c1[1], k + 1) in upper_floors or (c2[0], c2[1], k + 1) in upper_floors   # no head room
                or edge(c0, k) in block                                   # entry edge blocked
                or edge(c1, k) in block or edge(c1, k + 1) in block       # wall inside the flight
                or edge(c2, k + 1) in block):                             # arrival edge blocked
            continue                         # the flight is not walkable at all (neither from below nor above)
        connections = (physical.stair_connections((i, j, k, q), d) if physical is not None else
                       [({("F",) + c0 + (k,)}, {("F",) + c3 + (k + 1,)})])
        for component, (entries, arrivals) in enumerate(connections):
            suffix = (component,) if component else ()
            s1 = ("S", i, j, k) + suffix
            s2 = ("S", c2[0], c2[1], k) + suffix
            link(s1, s2)
            if c0 + (k,) in floors:
                for entry in entries:
                    link(s1, entry)
            if c3 + (k + 1,) in floors:
                for arrival in arrivals:
                    link(s2, arrival)
    return adj


def given_cells(truth):
    """Reference floor / floor_grate / stairs pieces whose slot is not observable (truth.json obs_slot = false), in
    the truth frame: walkable 'given' geometry of the scoring navigation graph (nav_graph(given=...))."""
    out = []
    for p in truth["pieces"]:
        if p["type"] in CELL_T and not p["obs_slot"]:
            slot, q = snap(dict(p, upright=True, scale_ok=True))
            out.append((p["type"], slot, q))
    return out


def scoring_graph(pieces, truth, blockers=(), collision=None):
    """The navigation graph QA plays: the rebuild's pieces (truth frame) + its physical blockers + the given
    unobservable reference cells, with the capped hole tolerance over the original's regions.  Used by score_level()
    and, for the reference built from its required pieces only, by generator/make_truth.py (evidenced_pairs)."""
    return nav_graph(pieces, regions=region_map(truth), given=given_cells(truth), blockers=blockers, collision=collision)


def blocker_slot(p):
    """Edge slot (X, Y, k) of an extracted wall-type module of a blocking class that is invalid ONLY for its form
    (tilted / scaled / mirrored / sheared): it still stands there and blocks the edge.  None otherwise."""
    if p.get("type") not in BLOCK_T:
        return None
    slot, why = snap(p)
    if slot is not None or why != FORM_ONLY:
        return None
    slot, _ = snap(dict(p, upright=True, scale_ok=True, sheared=False))
    return slot


def obstacle_edges(obstacles):
    """Edge slots (X, Y, k) (submission frame) blocked by unrecognised surfaces: every edge whose footprint -- the
    central 2 * OBST_HALF_LEN m of the edge, 2 * OBST_HALF_THICK m thick, OBST_Z m above the storey floor -- has a
    positive-volume overlap with the obstacle's world bounding box (clipped to +-OBST_RANGE m)."""
    out = set()
    for o in obstacles or ():
        try:
            x0, x1, y0, y1, z0, z1 = (float(o[k]) for k in ("x0", "x1", "y0", "y1", "z0", "z1"))
        except Exception:
            continue
        if not all(math.isfinite(v) for v in (x0, x1, y0, y1, z0, z1)) or x1 < x0 or y1 < y0 or z1 < z0:
            continue
        x0, y0 = max(x0, -OBST_RANGE), max(y0, -OBST_RANGE)
        x1, y1 = min(x1, OBST_RANGE), min(y1, OBST_RANGE)
        if x1 < x0 or y1 < y0:
            continue
        k_lo, k_hi = int(math.floor((z0 - OBST_Z[1]) / STOREY)), int(math.ceil((z1 - OBST_Z[0]) / STOREY))
        ks = [k for k in range(max(k_lo, -4), min(k_hi, 6) + 1)
              if z0 < STOREY * k + OBST_Z[1] and z1 > STOREY * k + OBST_Z[0]]
        if not ks:
            continue
        # edges on the line x = 2i + 1 (between cells i and i + 1) at y = 2j run along y; edges on y = 2j + 1 run
        # along x.  (along, across) half sizes swap with the orientation.
        for (ax, ay) in ((OBST_HALF_THICK, OBST_HALF_LEN), (OBST_HALF_LEN, OBST_HALF_THICK)):
            odd_x = ax == OBST_HALF_THICK                      # edge centre x = 2i + 1, y = 2j
            for i in range(int(math.floor((x0 - 1) / 2.0)) - 1, int(math.ceil((x1 + 1) / 2.0)) + 2):
                cx = 2 * i + (1 if odd_x else 0)
                if not (x0 < cx + ax and x1 > cx - ax):
                    continue
                for j in range(int(math.floor((y0 - 1) / 2.0)) - 1, int(math.ceil((y1 + 1) / 2.0)) + 2):
                    cy = 2 * j + (0 if odd_x else 1)
                    if y0 < cy + ay and y1 > cy - ay:
                        for k in ks:
                            out.add((2 * cx, 2 * cy, k))
    return out


def evidenced_pairs(truth, anchors):
    """Scored anchor pairs [a, b, d*] (generator use, make_truth.py): d* = walking distance on the full original;
    a pair is scored only if the reference rebuilt from its REQUIRED pieces alone (obs_slot; every other piece left
    out) realises the same distance on the scoring graph -- so a rebuild with every required piece right has
    route quality 1, and leaving out pieces the capture does not show never changes a scored route.
    Returns (pairs, number of connected pairs dropped)."""
    snapped = []
    for p in truth["pieces"]:
        slot, q = snap(dict(p, upright=True, scale_ok=True))
        snapped.append((p["type"], slot, q, bool(p["obs_slot"])))
    full = nav_graph([(t, s, q) for (t, s, q, o) in snapped])
    req = scoring_graph([(t, s, q) for (t, s, q, o) in snapped if o], truth)
    pairs, dropped = [], 0
    for ia, a in enumerate(anchors):
        na = ("F",) + tuple(a)
        df = bfs_all(full, na)
        do = bfs_all(req, na) if na in req else {}
        for ib in range(ia + 1, len(anchors)):
            b = ("F",) + tuple(anchors[ib])
            d = df.get(b)
            if d is None:
                continue
            if do.get(b) == d:
                pairs.append([ia, ib, d])
            else:
                dropped += 1
    return pairs, dropped


def bfs_all(adj, src):
    dist = {src: 0}
    q = deque([src])
    while q:
        n = q.popleft()
        for m in adj.get(n, ()):
            if m not in dist:
                dist[m] = dist[n] + 1
                q.append(m)
    return dist


def pair_weights(anchors, groups, pairs, gweights=None):
    """w_ab = W(g_a) W(g_b) / (n_g(a) n_g(b)): every pair of anchor groups weighs W(g_a) W(g_b) in total, however many
    anchors the groups have (truth.json anchor_group_weights: rooms / galleries / stairs 1, corridors 1/2)."""
    if not groups:
        groups = ["a%d" % i for i in range(len(anchors))]
    gweights = gweights or {}
    n = {}
    for g in groups:
        n[g] = n.get(g, 0) + 1
    return [gweights.get(groups[a], 1.0) * gweights.get(groups[b], 1.0) / (n[groups[a]] * n[groups[b]])
            for (a, b, d) in pairs]


def route_quality(adj, anchors, groups, pairs, gweights=None):
    """Q = weighted mean of I(endpoints exist and connected) * exp(-|d - d*| / max(d*, 1)) over the anchor pairs.
    Returns (Q, diagnostics)."""
    if not pairs:
        return 1.0, dict(route_exact=1.0, pairs_exact=0, endpoints_present=1.0, connected=1.0)
    w = pair_weights(anchors, groups, pairs, gweights)
    by_src = {}
    for idx, (a, b, d) in enumerate(pairs):
        by_src.setdefault(a, []).append((b, d, idx))
    present = {i: (("F",) + tuple(anchors[i])) in adj for i in range(len(anchors))}
    num = den = 0.0
    exact = both = conn = 0
    for a in sorted(by_src):
        na = ("F",) + tuple(anchors[a])
        dist = bfs_all(adj, na) if present[a] else {}
        for (b, ds, idx) in by_src[a]:
            den += w[idx]
            if present[a] and present[b]:
                both += 1
            d = dist.get(("F",) + tuple(anchors[b]))
            if d is None:
                continue
            conn += 1
            if d == ds:
                exact += 1
            num += w[idx] * math.exp(-abs(d - ds) / max(ds, 1))
    n = len(pairs)
    return num / den, dict(route_exact=round(exact / n, 6), pairs_exact=exact, pairs=n,
                           endpoints_present=round(both / n, 6), connected=round(conn / n, 6))


def region_map(truth):
    """{(i, j, k): region id} of the original layout (truth.json meta): room rectangles (a hall's upper storey is
    its gallery region) and corridor cells.  Used for the capped hole tolerance."""
    reg = {}
    meta = truth.get("meta", {})
    for r in meta.get("rooms", []):
        levels = [r["level"]] + ([1] if r.get("kind") == "hall" else [])
        for k in levels:
            for x in range(r["x0"], r["x1"] + 1):
                for y in range(r["y0"], r["y1"] + 1):
                    reg.setdefault((x, y, k), "%s:%d" % (r["id"], k))
    for c in meta.get("corridors", []):
        for (x, y) in c["cells"]:
            reg.setdefault((x, y, c["level"]), c["id"])
    return reg


def playability(adj, truth):
    """Hard playability requirement: from the start cell, every room (incl. the side rooms only looked into), every
    gallery and every stairs flight of the original must be reachable on foot in the rebuild.
    A room / gallery counts as reached if at least one of its anchor cells is reached; a stairs flight if both of
    its cells are walkable stairs nodes reached from the start.  Returns (ok, list of unreachable places)."""
    start = ("F",) + tuple(truth.get("start_cell", (0, 0, 0)))
    reach = bfs_all(adj, start) if start in adj else {}
    groups = {}
    for a, g in zip(truth["anchors"], truth.get("anchor_groups") or []):
        if g.split(":")[0] in ("room", "gallery"):
            groups.setdefault(g, []).append(("F",) + tuple(a))
    missing = sorted(g for g, nodes in groups.items() if not any(n in reach for n in nodes))
    for st in truth.get("meta", {}).get("stairs", []):
        nodes = [("S", st["s1"][0], st["s1"][1], 0), ("S", st["s2"][0], st["s2"][1], 0)]
        if not all(any(reached[:4] == node for reached in reach) for node in nodes):
            missing.append("stairs:" + st["area"])
    if start not in adj:
        missing.insert(0, "start cell")
    return not missing, missing


# ----------------------------------------------------------------------------- scoring
def f1(tp, tp_obs, n_sub, n_obs):
    p = tp / n_sub if n_sub else (1.0 if n_obs == 0 else 0.0)
    r = tp_obs / n_obs if n_obs else 1.0
    return (2 * p * r / (p + r)) if (p + r) > 0 else 0.0, p, r


def build_truth(truth):
    T = {c: {} for c in WEIGHTS}
    tpieces = []
    for p in truth["pieces"]:
        slot, q = snap(dict(p, upright=True, scale_ok=True))
        assert slot is not None, p
        tpieces.append((p["type"], slot, q))
        for cat, (key, label) in items_of(p["type"], slot, q).items():
            obs = p["obs_type"] if cat == "detail" else p["obs_slot"]
            T[cat][key] = (label, bool(obs))
    return T, tpieces


def evaluate(sub_valid, invalid_counts, T, r, dx, dy):
    """sub_valid: [(type, (X, Y, k), q)] in submission frame. Returns per-category (tp, tp_obs, n_sub)."""
    res = {}
    used = {c: set() for c in WEIGHTS}
    cnt = {c: [0, 0, invalid_counts.get(c, 0)] for c in WEIGHTS}
    for (t, (X, Y, k), q) in sub_valid:
        X2, Y2 = rot_xy(X, Y, r)
        slot = (X2 + 4 * dx, Y2 + 4 * dy, k)
        for cat, (key, label) in items_of(t, slot, (q + r) % 4).items():
            cnt[cat][2] += 1
            tr = T[cat].get(key)
            if tr is not None and key not in used[cat] and tr[0] == label:
                used[cat].add(key)
                cnt[cat][0] += 1
                if tr[1]:
                    cnt[cat][1] += 1
    for c in WEIGHTS:
        res[c] = tuple(cnt[c])
    return res


def score_pieces(sub_pieces, truth, obstacles=None):
    """Piece match at the best global alignment, plus legacy edge blockers and physical-evidence diagnostics.
    Production rendered surfaces are queried separately after applying this same alignment."""
    T, tpieces = build_truth(truth)
    n_obs = {c: sum(1 for v in T[c].values() if v[1]) for c in WEIGHTS}
    valid, invalid_counts, reasons, blockers = [], {}, {}, []
    for p in sub_pieces:
        slot, q = (None, p["invalid"]) if p.get("invalid") else snap(p)
        if slot is None:
            if not p.get("invalid"):
                bs = blocker_slot(p)
                if bs is not None:
                    blockers.append(bs)
            reasons[q] = reasons.get(q, 0) + 1
            for c in categories_of(p.get("type")):
                invalid_counts[c] = invalid_counts.get(c, 0) + 1
            continue
        valid.append((p["type"], slot, q))
    best = None
    for r in range(4):
        for dx in (0, 1, -1, 2, -2):
            for dy in (0, 1, -1, 2, -2):
                res = evaluate(valid, invalid_counts, T, r, dx, dy)
                ps = sum(WEIGHTS[c] * f1(res[c][0], res[c][1], res[c][2], n_obs[c])[0] for c in WEIGHTS)
                if best is None or ps > best[0] + 1e-12:
                    best = (ps, r, dx, dy, res)
    ps, r, dx, dy, res = best
    comps = {}
    for c in WEIGHTS:
        f, p, rc = f1(res[c][0], res[c][1], res[c][2], n_obs[c])
        comps[c] = dict(f1=round(f, 6), precision=round(p, 6), recall=round(rc, 6), tp=res[c][0],
                        tp_observable=res[c][1], submitted=res[c][2], observable=n_obs[c], hidden=len(T[c]))
    aligned = []
    for (t, (X, Y, k), q) in valid:
        X2, Y2 = rot_xy(X, Y, r)
        aligned.append((t, (X2 + 4 * dx, Y2 + 4 * dy, k), (q + r) % 4))
    obst = obstacle_edges([obstacle for obstacle in obstacles or () if 'surfaces' not in obstacle])
    phys = set()
    fallback_blockers = set(blockers) if obstacles is None else set()
    for (X, Y, k) in fallback_blockers | obst:
        X2, Y2 = rot_xy(X, Y, r)
        phys.add((X2 + 4 * dx, Y2 + 4 * dy, k))
    diag = dict(invalid_wall_modules=len(blockers), obstacles=len(obstacles or ()), obstacle_edges=len(obst),
                blocked_edges=len(phys))
    return ps, comps, dict(rotation_deg=90 * r, shift_cells=[dx, dy]), aligned, reasons, len(valid), phys, diag


def merge_doors(pieces):
    """door_leaf parts (from mesh copies / non-kit groups) + doorway frame in the same edge slot -> door.
    A frame alone stays a doorway; a leaf without a frame in its edge slot is invalid (a false positive)."""
    leaves = [p for p in pieces if p.get("type") == "door_leaf"]
    rest = [p for p in pieces if p.get("type") != "door_leaf"]
    if not leaves:
        return rest
    by_slot = {}
    for idx, p in enumerate(rest):
        if p.get("type") == "doorway":
            s, _ = snap(p)
            if s is not None:
                by_slot.setdefault(s, []).append(idx)
    for lf in leaves:
        s, _ = snap(dict(lf, type="door"))
        if s is not None and by_slot.get(s):
            rest[by_slot[s].pop(0)]["type"] = "door"
        else:
            rest.append(dict(lf, type="door", invalid="door leaf without a doorway frame"))
    return rest


def score_level(sub_pieces, truth, obstacles=None):
    """Piece identity and physical rendered-surface clearance are independent evidence."""
    sub_pieces = merge_doors(sub_pieces)
    ps, comps, align, aligned, reasons, n_valid, phys, pdiag = score_pieces(sub_pieces, truth, obstacles)
    collision = SurfaceIndex(obstacles, align['rotation_deg'] // 90, align['shift_cells'])
    adj = scoring_graph(aligned, truth, blockers=phys, collision=collision)
    pdiag.update(surface_components=len(collision.surfaces), blocked_passages=collision.blocked_passages,
                 blocked_stairs=collision.blocked_stairs,
                 split_floor_cells=[list(cell) + [count] for cell, count in sorted(collision.floor_component_counts.items())
                                    if count > 1],
                 blocked_floor_cells=[list(cell) for cell, count in sorted(collision.floor_component_counts.items())
                                      if count == 0])
    rq, diag = route_quality(adj, truth["anchors"], truth.get("anchor_groups"), truth["pairs"],
                             truth.get("anchor_group_weights"))
    playable, unreachable = playability(adj, truth)
    weak = [c for c in WEIGHTS if comps[c]["f1"] < MIN_COMPONENT_F1]
    accepted = ps >= ACCEPT_PIECE_SCORE and not weak and playable
    score = ps * rq
    rejected_by = [] if accepted else (
        (["piece_score < %.2f" % ACCEPT_PIECE_SCORE] if ps < ACCEPT_PIECE_SCORE else [])
        + (["component F1 < %.2f: %s" % (MIN_COMPONENT_F1, ", ".join(weak))] if weak else [])
        + ([] if playable else ["unreachable: " + ", ".join(unreachable)]))
    return dict(score=round(score, 6), accepted=accepted, piece_score=round(ps, 6), route_quality=round(rq, 6),
                playable=playable, unreachable=unreachable, rejected_by=rejected_by, route=diag,
                components=comps, alignment=align, n_pieces_submitted=len(sub_pieces), n_pieces_valid=n_valid,
                invalid_reasons=reasons, physical_blockers=pdiag)


# ----------------------------------------------------------------------------- reference checks
def fingerprint_problems(fp):
    """Schema / version check of kit_fingerprints.json (same check in extract_level.py): [] if usable."""
    if not isinstance(fp, dict):
        return ["not a JSON object"]
    bad = []
    if fp.get("version") != FINGERPRINT_VERSION:
        bad.append("version %r != %d" % (fp.get("version"), FINGERPRINT_VERSION))
    types = fp.get("types")
    if not (isinstance(types, list) and types and all(isinstance(t, str) for t in types)):
        bad.append("types: not a non-empty list of names")
        types = []
    elif set(types) != set(ALL_T):
        bad.append("types: not the 20 kit piece types")
    for key, extra in (("mesh", {"door_leaf"}), ("collections", set())):
        d = fp.get(key)
        if not (isinstance(d, dict) and d):
            bad.append("%s: not a non-empty object" % key)
        elif not all(isinstance(k, str) and v in set(types) | extra for k, v in d.items()):
            bad.append("%s: signature -> unknown type" % key)
    amb = fp.get("colour_disambiguated", [])
    if not (isinstance(amb, list) and all(isinstance(x, str) for x in amb)):
        bad.append("colour_disambiguated: not a list of signatures")
    return bad


def truth_problems(truth):
    """Minimal schema check of truth.json: [] if usable."""
    if not isinstance(truth, dict):
        return ["not a JSON object"]
    bad = []
    for key in ("pieces", "anchors", "pairs"):
        if not isinstance(truth.get(key), list) or not truth.get(key):
            bad.append("%s: not a non-empty list" % key)
    if not bad:
        need = ("type", "x", "y", "z", "yaw", "obs_slot", "obs_type")
        if not all(isinstance(p, dict) and all(k in p for k in need) and p["type"] in ALL_T for p in truth["pieces"]):
            bad.append("pieces: entries without type / pose / observability flags")
        else:
            try:
                build_truth(truth)
            except Exception as e:  # noqa
                bad.append("pieces: not on valid slots (%r)" % (e,))
    return bad


def load_reference(reference):
    """(truth, fingerprint path); raises InfrastructureError if either file is unreadable or malformed."""
    tp = os.path.join(reference, "truth.json")
    fp = os.path.join(reference, "kit_fingerprints.json")
    try:
        with open(tp) as f:
            truth = json.load(f)
    except Exception as e:
        raise InfrastructureError("reference/truth.json unreadable: %r" % (e,))
    bad = truth_problems(truth)
    if bad:
        raise InfrastructureError("reference/truth.json malformed: " + "; ".join(bad))
    try:
        with open(fp) as f:
            fpj = json.load(f)
    except Exception as e:
        raise InfrastructureError("reference/kit_fingerprints.json unreadable: %r" % (e,))
    bad = fingerprint_problems(fpj)
    if bad:
        raise InfrastructureError("reference/kit_fingerprints.json invalid: " + "; ".join(bad))
    return truth, fp


# ----------------------------------------------------------------------------- blender extraction
BLEND_MAGIC = (b"BLENDER", b"\x28\xb5\x2f\xfd", b"\x1f\x8b")       # plain, zstd-compressed, gzip-compressed
BLEND_FORMAT_ERRORS = ("file format is not supported", "not a blend file", "missing dna block")
BLEND_ENVIRONMENT_ERRORS = ("permission denied", "operation not permitted", "input/output error", "i/o error",
                            "no such file or directory", "no space left", "read-only file system", "stale file handle",
                            "too many open files", "cannot allocate memory", "out of memory", "resource temporarily")


def candidate_problem(blend):
    try:
        metadata = os.stat(blend)
    except FileNotFoundError:
        return "missing output/final.blend"
    except OSError as error:
        raise InfrastructureError("Cannot stat output/final.blend: %r" % (error,)) from error
    if not stat.S_ISREG(metadata.st_mode):
        return "output/final.blend is not a regular file"
    return None


def blend_header_ok(blend):
    try:
        with open(blend, "rb") as handle:
            head = handle.read(8)
    except OSError as error:
        raise InfrastructureError("Cannot read output/final.blend after stat: %r" % (error,)) from error
    return any(head.startswith(magic) for magic in BLEND_MAGIC)


def explicit_format_failure(log):
    message = log.casefold()
    return (any(text in message for text in BLEND_FORMAT_ERRORS)
            and not any(text in message for text in BLEND_ENVIRONMENT_ERRORS))


def extract(blend, reference, blender, evidence_directory=None):
    """(extraction dict, None) or (None, deliverable error string); raises InfrastructureError on evaluator faults."""
    problem = candidate_problem(blend)
    if problem:
        return None, problem
    if not blend_header_ok(blend):
        return None, "output/final.blend is not a Blender file (unrecognised header)"
    fp = os.path.join(reference, "kit_fingerprints.json")
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "pieces.json")
        cmd = [blender, "-b", "--factory-startup", "--disable-autoexec", blend, "--python-exit-code", "3",
               "--python", os.path.join(HERE, "extract_level.py"), "--", fp, out]
        if evidence_directory is not None:
            cmd.append(str(evidence_directory))
        env = dict(os.environ, CUDA_VISIBLE_DEVICES="-1")
        try:
            pr = subprocess.run(cmd, capture_output=True, text=True, timeout=900, env=env)
        except subprocess.TimeoutExpired:
            raise InfrastructureError("Blender extraction timed out after 900 s")
        except OSError as e:
            raise InfrastructureError("Blender could not be started: %r" % (e,))
        log = (pr.stdout or "") + "\n" + (pr.stderr or "")
        if pr.returncode < 0:
            raise InfrastructureError("Blender was terminated by signal %s: %s" % (-pr.returncode, log.strip()[-800:]))
        try:
            os.stat(out)
        except FileNotFoundError:
            tail = log.strip()[-800:]
            if explicit_format_failure(log):
                return None, "output/final.blend could not be read by Blender: %s" % tail
            raise InfrastructureError("Blender exited (rc=%s) without an extraction result and without a "
                                      "deliverable-related message: %s" % (pr.returncode, tail))
        except OSError as error:
            raise InfrastructureError("Cannot stat extractor result: %r" % (error,)) from error
        try:
            with open(out) as f:
                res = json.load(f)
            assert isinstance(res, dict)
        except Exception as e:
            raise InfrastructureError("extractor result unreadable: %r" % (e,))
    if res.get("infrastructure_error"):
        raise InfrastructureError(str(res.get("error")))
    if pr.returncode != 0:
        raise InfrastructureError("Blender exited with rc=%s after writing a result" % pr.returncode)
    if res.get("error"):
        return None, res["error"]
    if not isinstance(res.get("pieces"), list):
        raise InfrastructureError("extractor result without a piece list")
    return res, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--reference", required=True)
    ap.add_argument("--json", default=None)
    ap.add_argument("--blender", default=os.environ.get("BLENDER", DEFAULT_BLENDER))
    ap.add_argument("--pieces", default=None, help="score an already extracted pieces.json (testing)")
    a = ap.parse_args()
    result, rc = dict(score=0.0), 0
    try:
        truth, _ = load_reference(a.reference)          # evaluator side: reference + Blender must be usable
        if not a.pieces and not os.path.isfile(a.blender):
            raise InfrastructureError("Blender executable not found: %s" % a.blender)
        if a.pieces:
            with open(a.pieces) as f:
                ext = dict(pieces=json.load(f))
            err = None
        else:
            blend = os.path.join(a.output, "final.blend")
            ext, err = extract(blend, a.reference, a.blender)
        if err:
            result = dict(score=0.0, error=err)
        else:
            result = score_level(ext["pieces"], truth, ext.get("obstacles"))
            for k in ("ignored_objects", "warnings"):
                if k in ext:
                    result[k] = ext[k]
    except Exception as e:  # an evaluator fault, not the deliverable's: reported with exit code 2
        kind = "evaluator" if isinstance(e, InfrastructureError) else "scorer exception"
        result = dict(score=0.0, error="%s: %s" % (kind, e if isinstance(e, InfrastructureError) else repr(e)),
                      infrastructure_error=True)
        rc = 2
    txt = json.dumps(result, indent=1, sort_keys=True)
    if a.json:
        with open(a.json, "w") as f:
            f.write(txt)
    print(txt)
    return rc


class InfrastructureError(Exception):
    pass


if __name__ == "__main__":
    sys.exit(main())

"""Division (mitosis) scoring for CTMC lineage outputs.

A division event is a parent track P together with its daughter tracks:
  * P must have at least 2 daughters listed in the lineage file (single-child
    relations are not divisions and are ignored);
  * every counted daughter must start strictly after P's last frame
    (daughters that overlap the parent's lifetime are ignored; if fewer than
    2 valid daughters remain, P is not a division).
Event = (P's last frame, P's last box centre, [(first frame, first box centre) of each daughter]).

A predicted event matches a reference event only if the LINKAGE is right:
  * mother:    |last frame difference| <= FT and last-centre distance <= DT, and
  * daughters: at least 2 predicted daughters are matched one-to-one (Hungarian)
               to distinct reference daughters with |first-frame diff| <= FT and
               first-centre distance <= DT.
Predicted and reference events are then matched one-to-one (Hungarian) over
the valid pairs; division F1 = 2TP / (2TP + FP + FN) pooled over sequences.
The same assignments also count matched and extra predicted daughters within
matched events, so scoring can penalize erroneous attachments without imposing
a fixed daughter count or discarding credit for correctly recovered events.
"""
import collections

import numpy as np
from scipy.optimize import linear_sum_assignment

FT, DT = 30, 50.0
BIG = 1e6


def load_tracks(path):
    """id -> (first_frame, first_cx, first_cy, last_frame, last_cx, last_cy)."""
    first, last = {}, {}
    for l in open(path):
        r = l.strip().split(",")
        if len(r) < 6:
            continue
        f, i = int(float(r[0])), int(float(r[1]))
        x, y, w, h = map(float, r[2:6])
        c = (f, x + w / 2, y + h / 2)
        if i not in first or f < first[i][0]:
            first[i] = c
        if i not in last or f > last[i][0]:
            last[i] = c
    return {i: first[i] + last[i] for i in first}


def gt_parents(man_track):
    return {int(t[0]): int(t[3]) for t in (l.split() for l in open(man_track)) if t}


def read_lineage(path):
    return {int(t[0]): int(t[1]) for t in (l.split() for l in open(path)) if t}


def events(tracks, parent_of):
    kids = collections.defaultdict(list)
    for c, p in parent_of.items():
        if p and p != c and c in tracks and p in tracks and tracks[c][0] > tracks[p][3]:
            kids[p].append(c)
    ev = []
    for p, cs in kids.items():
        if len(cs) < 2:
            continue
        P = tracks[p]
        ev.append(((P[3], P[4], P[5]), [tracks[c][:3] for c in cs]))
    return ev


def _near(a, b):
    return abs(a[0] - b[0]) <= FT and np.hypot(a[1] - b[1], a[2] - b[2]) <= DT


def _cost(a, b):
    return np.hypot(a[1] - b[1], a[2] - b[2]) / DT + abs(a[0] - b[0]) / FT


def _pair_match(predicted_event, reference_event):
    predicted_mother, predicted_daughters = predicted_event
    reference_mother, reference_daughters = reference_event
    if not _near(predicted_mother, reference_mother):
        return BIG, 0
    costs = np.full((len(predicted_daughters), len(reference_daughters)), BIG)
    for predicted_index, predicted in enumerate(predicted_daughters):
        for reference_index, reference in enumerate(reference_daughters):
            if _near(predicted, reference):
                costs[predicted_index, reference_index] = _cost(predicted, reference)
    predicted_indices, reference_indices = linear_sum_assignment(costs)
    selected_costs = costs[predicted_indices, reference_indices]
    valid = selected_costs < BIG
    matched = int(valid.sum())
    if matched < 2:
        return BIG, matched
    return _cost(predicted_mother, reference_mother) + float(selected_costs[valid].mean()), matched


def pair_cost(predicted_event, reference_event):
    return _pair_match(predicted_event, reference_event)[0]


def match_with_daughters(predicted_events, reference_events):
    predicted_events = sorted((mother, sorted(daughters)) for mother, daughters in predicted_events)
    reference_events = sorted((mother, sorted(daughters)) for mother, daughters in reference_events)
    if not predicted_events or not reference_events:
        return 0, len(predicted_events), len(reference_events), 0, 0
    costs = np.full((len(predicted_events), len(reference_events)), BIG)
    daughter_matches = np.zeros(costs.shape, dtype=int)
    for predicted_index, predicted in enumerate(predicted_events):
        for reference_index, reference in enumerate(reference_events):
            costs[predicted_index, reference_index], daughter_matches[predicted_index, reference_index] = _pair_match(
                predicted, reference)
    predicted_indices, reference_indices = linear_sum_assignment(costs)
    true_positive, matched_daughters, extra_daughters = 0, 0, 0
    for predicted_index, reference_index in zip(predicted_indices, reference_indices):
        if costs[predicted_index, reference_index] < BIG:
            true_positive += 1
            matched = int(daughter_matches[predicted_index, reference_index])
            matched_daughters += matched
            extra_daughters += len(predicted_events[predicted_index][1]) - matched
    return (true_positive, len(predicted_events) - true_positive,
            len(reference_events) - true_positive, matched_daughters, extra_daughters)


def match(pred, gt):
    return match_with_daughters(pred, gt)[:3]


def heuristic_parents(tracks, maxgap=30, dist=60.0):
    """Naive baseline: a track born after frame 1 near the end of a track that ended
    0..maxgap frames earlier gets that track as parent."""
    par = {}
    for i, t in tracks.items():
        f, x, y = t[:3]
        if f <= 1:
            continue
        best = None
        for j, u in tracks.items():
            if j == i:
                continue
            lf, lx, ly = u[3:]
            d = np.hypot(lx - x, ly - y)
            if 0 < f - lf <= maxgap and d <= dist and (best is None or d < best[0]):
                best = (d, j)
        if best:
            par[i] = best[1]
    return par

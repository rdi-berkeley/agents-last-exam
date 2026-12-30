#!/usr/bin/env python3
"""Staged scoring of a P&ID page annotation against the human-verified reference.

Reference: one page of PnIDAgent/verified_annotations_v2 (labels/, symbol_classes/, lines/, text/,
topology_verified/).  Prediction: either the session folder (or ZIP) written by the PnIDAgentWebBased
annotator, or a folder in the same layout as the reference.

Five stages, each a score in [0, 1]:

  1. symbol_detection       F1 of symbol boxes at IoU >= 0.7 (greedy matching, highest IoU first;
                            the protocol of verified_annotations/eval_soup5_f1.py, with a stricter IoU).
  2. symbol_classification  F1 of symbol boxes that are matched AND carry the right class and, where
                            one applies (valves, dampers, pumps), the right actuator.  Accuracies on
                            the matched boxes are reported as diagnostics.
  3. line_detection         pixel F1 of the pipe lines, by geometry only.  A pixel of a line counts as
                            correct when it lies within `tol` px of a line of the other set (tol = 5 px on
                            a page 3300 px long, scaled to the page). Symbol-edge tolerance bands are
                            ignored, but deep-interior invented pipes are false positives. Containers
                            enclosing at least three other symbols are not cut. Solid / dashed type
                            is recorded in the output but not scored. Equivalent equipment cuts are
                            tolerated along existing pipe endpoints; page-edge pixels are included.
  4. text_detection_ocr     soft F1 of the text lines: boxes matched at IoU >= 0.7, each match weighted
                            by its case- and whitespace-insensitive character accuracy and counted only when
                            its reading direction (rot: 0, cw, ccw, 180; missing = 0) is the reference
                            one.  Detection-only F1, the exact-transcription rate and the soft F1 that
                            ignores the direction are reported too.
  5. connection             F1 over symbol-to-symbol connections (unordered pairs), after mapping the
                            predicted symbols onto the reference symbols with the detection matching.
                            The reference pairs are `neighbors` of topology_verified/<page>.json.

overall = product of the five stage scores: the digital twin is only as good as its weakest layer, and a
symbol that is missed also loses its class and its connections.

Usage
  python score_pnid.py --ref verified_annotations_v2 --pred <session dir | zip | dataset dir> [--page NAME]
  python score_pnid.py --ref verified_annotations_v2 --pred-root <dir with one session per page> --out all.json
  python score_pnid.py --ref verified_annotations_v2 --pred verified_annotations_v2 --page pseudo_SCS_APR1400   # = 1.0

Needs numpy and Pillow only.
"""
import argparse, csv, glob, json, os, re, shutil, sys, tempfile, zipfile
import math
from collections import Counter, defaultdict

import numpy as np
from PIL import Image, ImageDraw

Image.MAX_IMAGE_PIXELS = None

STAGES = ['symbol_detection', 'symbol_classification', 'line_detection', 'text_detection_ocr', 'connection']
IOU_THR = 0.7           # box matching threshold (symbols and text)
LINE_TOL_PX = 5         # line tolerance in px on a page 3300 px long, scaled to the page size
NO_ACTUATOR = '-'   # actuator value of the reference for symbols that are not a valve, damper or pump


# ----------------------------------------------------------------------------------------------
# Annotation container
# ----------------------------------------------------------------------------------------------
def empty_annotation(width, height):
    return {
        'width': width, 'height': height,
        'symbols': [],          # [{'bbox': [x0, y0, x1, y1], 'cls': str|None, 'act': str|None}]
        'lines': None,          # {'solid': [[x1, y1, x2, y2], ...], 'dashed': [...]}  or None if absent
        'texts': None,          # [{'bbox': [...], 'text': str, 'rot': str|None}]      or None if absent
        'links': None,          # set of frozenset({i, j}) over symbol indices              or None if absent
        'source': {},           # which files were read
    }


def _norm_code(s):
    """Class / actuator code normalisation: upper case, spaces and dashes to underscores.
    The bare '-' (actuator not applicable) is kept as '-'."""
    if s is None:
        return None
    s = str(s).strip()
    if s == NO_ACTUATOR:
        return NO_ACTUATOR
    s = s.upper().replace(' ', '_').replace('-', '_')
    return s or None


def parse_label(label, actuator=None):
    """'VLV_GATE', 'VLV_GATE/MOTOR', 'VLV_GATE | MOTOR', 'vlv_gate motor' -> ('VLV_GATE', 'MOTOR').
    A separate actuator value wins over one embedded in the label."""
    if label is None:
        return None, _norm_code(actuator)
    parts = [p for p in re.split(r'[\s/|,;:]+', str(label).strip()) if p]
    cls = _norm_code(parts[0]) if parts else None
    act = _norm_code(actuator) if actuator not in (None, '') else (_norm_code(parts[1]) if len(parts) > 1 else None)
    return cls, act


# ----------------------------------------------------------------------------------------------
# Loader: dataset layout (reference, or a prediction written in the same layout)
# ----------------------------------------------------------------------------------------------
def load_dataset(root, page, class_table=None):
    """verified_annotations_v2 layout.  Missing layers are left as None (symbols are required)."""
    size_src = None
    W = H = None
    for cand in (os.path.join(root, 'text', page + '.json'), os.path.join(root, 'topology_verified', page + '.json')):
        if os.path.exists(cand):
            d = json.load(open(cand, encoding='utf-8'))
            if 'width' in d and 'height' in d:
                W, H, size_src = int(d['width']), int(d['height']), cand
                break
    if W is None:
        img = _find_image(os.path.join(root, 'topology_verified', 'images'), page) or _find_image(os.path.join(root, 'images'), page)
        if not img:
            raise FileNotFoundError(f'cannot find the page size of {page} in {root} (text/, topology_verified/ or an image)')
        W, H = Image.open(img).size
        size_src = img
    a = empty_annotation(W, H)
    a['source']['size'] = size_src

    lab = os.path.join(root, 'labels', page + '.txt')
    if not os.path.exists(lab):
        raise FileNotFoundError(lab)
    for line in open(lab, encoding='utf-8'):
        p = line.split()
        if len(p) < 5:
            continue
        cx, cy, w, h = map(float, p[1:5])
        a['symbols'].append({'bbox': [(cx - w / 2) * W, (cy - h / 2) * H, (cx + w / 2) * W, (cy + h / 2) * H],
                             'cls': None, 'act': None})
    a['source']['symbols'] = lab

    # classes: symbol_classes/symbol_classes.csv, rows of this page by box_id (= line index of labels)
    if class_table is None:
        csv_path = os.path.join(root, 'symbol_classes', 'symbol_classes.csv')
        class_table = load_class_table(csv_path) if os.path.exists(csv_path) else {}
        if os.path.exists(csv_path):
            a['source']['classes'] = csv_path
    for box_id, (cls, act) in class_table.get(page, {}).items():
        if 0 <= box_id < len(a['symbols']):
            a['symbols'][box_id]['cls'], a['symbols'][box_id]['act'] = cls, act

    ln = os.path.join(root, 'lines', page + '.json')
    if os.path.exists(ln):
        d = json.load(open(ln, encoding='utf-8'))
        a['lines'] = {'solid': [list(map(float, s)) for s in d.get('solid', [])],
                      'dashed': [list(map(float, s)) for s in d.get('dashed', [])]}
        a['source']['lines'] = ln

    tx = os.path.join(root, 'text', page + '.json')
    if os.path.exists(tx):
        d = json.load(open(tx, encoding='utf-8'))
        a['texts'] = [{'bbox': list(map(float, it['box'])), 'text': it.get('text', ''), 'rot': it.get('rot')}
                      for it in d.get('items', [])]
        a['source']['texts'] = tx

    tp = os.path.join(root, 'topology_verified', page + '.json')
    if not os.path.exists(tp):
        tp = os.path.join(root, 'topology', page + '.json')
    if os.path.exists(tp):
        d = json.load(open(tp, encoding='utf-8'))
        links = set()
        for k, vs in d.get('neighbors', {}).items():
            for v in vs:
                if int(k) != int(v):
                    links.add(frozenset((int(k), int(v))))
        a['links'] = links
        a['source']['links'] = tp
    return a


def load_class_table(csv_path):
    """symbol_classes.csv -> {page: {box_id: (class, actuator)}}"""
    table = defaultdict(dict)
    for r in csv.DictReader(open(csv_path, encoding='utf-8')):
        table[r['page']][int(r['box_id'])] = (_norm_code(r['class']), _norm_code(r['actuator']) or NO_ACTUATOR)
    return table


def _find_image(folder, page):
    if not os.path.isdir(folder):
        return None
    for ext in ('.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp'):
        p = os.path.join(folder, page + ext)
        if os.path.exists(p):
            return p
    return None


# ----------------------------------------------------------------------------------------------
# Loader: PnIDAgentWebBased session folder
# ----------------------------------------------------------------------------------------------
def _find(session_dir, suffix):
    m = sorted(glob.glob(os.path.join(glob.escape(session_dir), '*' + suffix)))
    return m[0] if m else None


def load_annotator(session_dir, image_size=None):
    """Session folder of the web annotator:
         <stem>_symbols.json    masks_info[{id, bbox}]            symbol boxes (image pixels)
         <stem>_classification.json  symbols[{mask_id, category}]      class ("CLASS" or "CLASS/ACTUATOR")
         <stem>_text.json      [{bbox, text}]                    text, in the resized coordinates
         <stem>_lines.json     {solid, dashed, resized_shape|target_width|scale}   lines, resized coords
         <stem>_connections.json       nodes[{id, mask_id, bbox}], links[{source, target}]  connections
       Text and line coordinates are divided by the resize factor of the lines file (resized_shape / target_width /
       scale, in that order of preference, exactly as the editor does); without one they are taken as
       image pixels.  image_size (W, H), the size of the reference drawing, is used when given; otherwise the
       page image in the folder (any other image, such as a screenshot, must not decide the size)."""
    if image_size:
        W, H = image_size
    else:
        img = None
        for ext in ('.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp'):
            for m in glob.glob(os.path.join(glob.escape(session_dir), '*' + ext)):
                b = os.path.basename(m).lower()
                if not any(k in b for k in ('visualization', 'overlay', 'masks', 'clusters', 'categorized')):
                    img = m
                    break
            if img:
                break
        if not img:
            raise FileNotFoundError(f'no page image in {session_dir}; pass the page size')
        W, H = Image.open(img).size
    a = empty_annotation(W, H)

    f = _find(session_dir, '_symbols.json')
    if not f:
        raise FileNotFoundError(f'no *_symbols.json (symbol boxes) in {session_dir}')
    masks = sorted(json.load(open(f, encoding='utf-8')).get('masks_info', []), key=lambda m: m['id'])
    idx_of_mask = {}
    for m in masks:
        idx_of_mask[m['id']] = len(a['symbols'])
        a['symbols'].append({'bbox': list(map(float, m['bbox'])), 'cls': None, 'act': None, 'mask_id': m['id']})
    a['source']['symbols'] = f

    f = _find(session_dir, '_classification.json')
    if f:
        d = json.load(open(f, encoding='utf-8'))
        for s in d.get('symbols', []) + d.get('discarded_symbols', []):
            key = s.get('mask_id', s.get('id'))
            if key in idx_of_mask:
                cls, act = parse_label(s.get('category'), s.get('actuator'))
                a['symbols'][idx_of_mask[key]]['cls'] = cls
                a['symbols'][idx_of_mask[key]]['act'] = act
        a['source']['classes'] = f

    scale = 1.0
    f = _find(session_dir, '_lines.json')
    if f:
        d = json.load(open(f, encoding='utf-8'))
        if d.get('resized_shape'):
            scale = W / float(d['resized_shape'][1])
        elif d.get('target_width'):
            scale = W / float(d['target_width'])
        elif d.get('scale'):
            scale = 1.0 / float(d['scale'])
        a['lines'] = {'solid': [[v * scale for v in s] for s in d.get('solid', [])],
                      'dashed': [[v * scale for v in s] for s in d.get('dashed', [])]}
        a['source']['lines'] = f
        a['source']['coord_scale'] = scale

    f = _find(session_dir, '_text.json')
    if f:
        d = json.load(open(f, encoding='utf-8'))
        dets = d if isinstance(d, list) else d.get('detections', [])
        a['texts'] = [{'bbox': [v * scale for v in t['bbox']], 'text': t.get('text', ''), 'rot': t.get('rot')}
                      for t in dets if t.get('bbox')]
        a['source']['texts'] = f

    f = _find(session_dir, '_connections.json')
    if f:
        d = json.load(open(f, encoding='utf-8'))
        node_to_idx = {}
        for n in d.get('nodes', []):
            mid = n.get('mask_id')
            if mid in idx_of_mask:
                node_to_idx[n['id']] = idx_of_mask[mid]
            elif n.get('bbox'):
                # fall back on the box: the symbol with the highest IoU
                ious = [iou(n['bbox'], s['bbox']) for s in a['symbols']]
                if ious and max(ious) > 0.5:
                    node_to_idx[n['id']] = int(np.argmax(ious))
        links = set()
        for l in d.get('links', []):
            s, t = node_to_idx.get(l.get('source')), node_to_idx.get(l.get('target'))
            if s is not None and t is not None and s != t:
                links.add(frozenset((s, t)))
        a['links'] = links
        a['source']['links'] = f
    return a


def load_prediction(path, fmt, page, image_size):
    """path: session folder, session ZIP, or dataset-layout folder."""
    tmp = None
    if os.path.isfile(path) and path.lower().endswith('.zip'):
        tmp = tempfile.mkdtemp(prefix='pnid_pred_')
        with zipfile.ZipFile(path) as zf:
            zf.extractall(tmp)
        sub = [d for d in os.listdir(tmp) if os.path.isdir(os.path.join(tmp, d)) and d != '__MACOSX']
        path = os.path.join(tmp, sub[0]) if len(sub) == 1 and not glob.glob(os.path.join(tmp, '*_symbols.json')) else tmp
        if fmt == 'auto':
            fmt = 'annotator'
    if fmt == 'auto':
        fmt = 'annotator' if glob.glob(os.path.join(glob.escape(path), '*_symbols.json')) else 'dataset'
    try:
        if fmt == 'annotator':
            return load_annotator(path, image_size)
        return load_dataset(path, page)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def guess_page(path):
    """Page name of a session folder / ZIP (image_stem of session.json, else the *_symbols.json prefix)."""
    if os.path.isfile(path) and path.lower().endswith('.zip'):
        with zipfile.ZipFile(path) as zf:
            for n in zf.namelist():
                if n.endswith('_symbols.json'):
                    return os.path.basename(n)[:-len('_symbols.json')]
        return None
    sj = os.path.join(path, 'session.json')
    if os.path.exists(sj):
        stem = json.load(open(sj)).get('image_stem')
        if stem:
            return stem
    f = _find(path, '_symbols.json')
    return os.path.basename(f)[:-len('_symbols.json')] if f else None


# ----------------------------------------------------------------------------------------------
# Matching
# ----------------------------------------------------------------------------------------------
def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    i = (x1 - x0) * (y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def iou_matrix(pa, pb):
    if not pa or not pb:
        return np.zeros((len(pa), len(pb)))
    A, B = np.array(pa, float), np.array(pb, float)
    x0 = np.maximum(A[:, None, 0], B[None, :, 0]); y0 = np.maximum(A[:, None, 1], B[None, :, 1])
    x1 = np.minimum(A[:, None, 2], B[None, :, 2]); y1 = np.minimum(A[:, None, 3], B[None, :, 3])
    inter = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    area_a = (A[:, 2] - A[:, 0]) * (A[:, 3] - A[:, 1]); area_b = (B[:, 2] - B[:, 0]) * (B[:, 3] - B[:, 1])
    union = area_a[:, None] + area_b[None, :] - inter
    with np.errstate(divide='ignore', invalid='ignore'):
        m = np.where(union > 0, inter / union, 0.0)
    return m


def greedy_match(pred_boxes, ref_boxes, thr=IOU_THR):
    """Highest-IoU-first one-to-one matching. Returns [(pred_i, ref_j, iou)]."""
    m = iou_matrix(pred_boxes, ref_boxes)
    if m.size == 0:
        return []
    order = np.dstack(np.unravel_index(np.argsort(-m, axis=None), m.shape))[0]
    used_p, used_r, out = set(), set(), []
    for i, j in order:
        v = m[i, j]
        if v < thr:
            break
        if i in used_p or j in used_r:
            continue
        used_p.add(i); used_r.add(j); out.append((int(i), int(j), float(v)))
    return out


def prf(tp, n_pred, n_ref):
    p = tp / n_pred if n_pred else 0.0
    r = tp / n_ref if n_ref else 0.0
    f = 2 * p * r / (p + r) if p + r > 0 else 0.0
    return p, r, f


# ----------------------------------------------------------------------------------------------
# Stage 1: symbol detection
# ----------------------------------------------------------------------------------------------
def score_symbols(pred, ref, thr=IOU_THR):
    pb = [s['bbox'] for s in pred['symbols']]; rb = [s['bbox'] for s in ref['symbols']]
    matches = greedy_match(pb, rb, thr)
    p, r, f = prf(len(matches), len(pb), len(rb))
    return {'n_pred': len(pb), 'n_ref': len(rb), 'tp': len(matches), 'fp': len(pb) - len(matches),
            'fn': len(rb) - len(matches), 'precision': p, 'recall': r, 'f1': f, 'iou_threshold': thr,
            'mean_iou_matched': float(np.mean([m[2] for m in matches])) if matches else 0.0,
            'score': f}, matches


# ----------------------------------------------------------------------------------------------
# Stage 2: symbol classification
# ----------------------------------------------------------------------------------------------
def score_classes(pred, ref, matches, ft_map=None):
    n_pred, n_ref = len(pred['symbols']), len(ref['symbols'])
    cls_ok = act_ok = joint_ok = 0
    act_applicable = 0
    confusions = Counter()
    ft_ok = ft_n = 0
    pred_has_labels = any(s['cls'] for s in pred['symbols'])
    for i, j, _ in matches:
        ps, rs = pred['symbols'][i], ref['symbols'][j]
        c_ok = ps['cls'] is not None and ps['cls'] == rs['cls']
        if rs['act'] in (None, NO_ACTUATOR):
            a_ok = True
        else:
            act_applicable += 1
            a_ok = (ps['act'] or 'NONE') == rs['act']
            act_ok += a_ok
        cls_ok += c_ok
        joint_ok += c_ok and a_ok
        if not c_ok:
            confusions[(rs['cls'], ps['cls'] or '(none)')] += 1
        if ft_map:
            ft_r = ft_map.get((rs['cls'], rs['act'])) or ft_map.get((rs['cls'], '*'))
            if ft_r:
                ft_n += 1
                ft_p = ft_map.get((ps['cls'], ps['act'] or 'NONE')) or ft_map.get((ps['cls'], '*'))
                ft_ok += ft_p == ft_r
    p_c, r_c, f_c = prf(cls_ok, n_pred, n_ref)
    p_j, r_j, f_j = prf(joint_ok, n_pred, n_ref)
    out = {'n_matched': len(matches), 'pred_has_labels': pred_has_labels,
           'class_accuracy_matched': cls_ok / len(matches) if matches else 0.0,
           'actuator_accuracy_matched': act_ok / act_applicable if act_applicable else None,
           'n_actuator_applicable': act_applicable,
           'joint_accuracy_matched': joint_ok / len(matches) if matches else 0.0,
           'f1_class': f_c, 'precision_class': p_c, 'recall_class': r_c,
           'f1_class_actuator': f_j, 'precision_class_actuator': p_j, 'recall_class_actuator': r_j,
           'top_confusions': [{'ref': a, 'pred': b, 'n': n} for (a, b), n in confusions.most_common(8)],
           'score': f_j}
    if ft_map:
        out['ft_component_type_accuracy_matched'] = ft_ok / ft_n if ft_n else None
    return out


def load_ft_map(csv_path):
    """ft_component_types.csv: 'class|actuator,ft_component_type' -> {(class, actuator|'*'): code}"""
    m = {}
    if not os.path.exists(csv_path):
        return None
    for r in csv.DictReader(open(csv_path, encoding='utf-8')):
        key = r.get('class|actuator') or r.get('class')
        if not key:
            continue
        cls, act = (key.split('|') + ['*'])[:2]
        m[(_norm_code(cls), act.strip() if act == '*' else _norm_code(act))] = r['ft_component_type'].strip()
    return m


# ----------------------------------------------------------------------------------------------
# Stage 3: line detection (pixel F1 with tolerance at pipe centerlines and symbol edges)
# ----------------------------------------------------------------------------------------------
def _merged_segments(segs):
    """Union touching/overlapping intervals on each supporting line before pixel rounding."""
    groups = defaultdict(list)
    for x1, y1, x2, y2 in segs:
        dx, dy = x2 - x1, y2 - y1
        if dx == dy == 0:
            yield (x1, y1, x2, y2)
            continue
        # Project onto the longer axis to keep slopes bounded, including verticals.
        # Round only the grouping key for floating-point noise from editor scaling.
        vertical = abs(dy) > abs(dx) * (1 + 1e-12)
        start, end = ((y1, x1), (y2, x2)) if vertical else ((x1, y1), (x2, y2))
        if start > end:
            start, end = end, start
        slope = (end[1] - start[1]) / (end[0] - start[0])
        intercept = start[1] - slope * start[0]
        groups[vertical, round(slope, 11), round(intercept, 8)].append((start, end))

    # Equal lines can straddle a rounding boundary. Check neighboring keys
    # in a fixed order, with no chaining of the coefficient tolerances.
    for key in sorted(groups):
        pieces = groups.pop(key, None)
        if pieces is None:
            continue
        vertical, slope, intercept = key
        for ds in (-1e-11, 0, 1e-11):
            for di in (-1e-8, 0, 1e-8):
                neighbor = vertical, round(slope + ds, 11), round(intercept + di, 8)
                pieces.extend(groups.pop(neighbor, ()))
        pieces.sort()
        start, end = pieces[0]
        for left, right in pieces[1:]:
            if left[0] > end[0]:
                yield start[::-1] + end[::-1] if vertical else start + end
                start, end = left, right
            else:
                end = max(end, right)
        yield start[::-1] + end[::-1] if vertical else start + end


def _draw_lines(W, H, segs, width, *, merge=True):
    """Raster of the segments.  A width above 1 is the tolerance band: every pixel within width // 2 of a segment,
    so the band has round ends (a line end 1 px off along the pipe is still within the tolerance)."""
    im = Image.new('1', (W, H), 0)
    d = ImageDraw.Draw(im)
    w = max(1, int(width)); r = w // 2
    for s in (_merged_segments(segs) if merge else segs):
        d.line([(s[0], s[1]), (s[2], s[3])], fill=1, width=w)
        if w > 1:
            for x, y in ((s[0], s[1]), (s[2], s[3])):
                d.ellipse([x - r, y - r, x + r, y + r], fill=1)
    return np.array(im, dtype=bool)


def _symbol_mask(W, H, boxes, pad):
    im = Image.new('1', (W, H), 0)
    d = ImageDraw.Draw(im)
    for b in boxes:
        d.rectangle([b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad], fill=1)
    return np.array(im, dtype=bool)


def _equipment_indices(symbols):
    boxes = [symbol['bbox'] for symbol in symbols]
    equipment = []
    for index, box in enumerate(boxes):
        enclosed = sum(
            other_index != index and other != box
            and box[0] <= other[0] and box[1] <= other[1]
            and box[2] >= other[2] and box[3] >= other[3]
            for other_index, other in enumerate(boxes)
        )
        if enclosed < 3:
            equipment.append(index)
    return equipment


def _pipe_masks(width, height, symbols, tolerance):
    equipment = [symbols[index]['bbox'] for index in _equipment_indices(symbols)]
    interiors = []
    for left, top, right, bottom in equipment:
        inner = [int(np.floor(left + tolerance)) + 1,
                 int(np.floor(top + tolerance)) + 1,
                 int(np.ceil(right - tolerance)) - 1,
                 int(np.ceil(bottom - tolerance)) - 1]
        if inner[0] <= inner[2] and inner[1] <= inner[3]:
            interiors.append(inner)
    interior = _symbol_mask(width, height, interiors, 0)
    keep = ~_symbol_mask(width, height, equipment, tolerance) | interior
    return keep, interior, len(symbols) - len(equipment)


def _box_entry(point, direction, box):
    entry, exit_distance = -math.inf, math.inf
    for axis in range(2):
        if abs(direction[axis]) < 1e-12:
            if not box[axis] <= point[axis] <= box[axis + 2]:
                return None
        else:
            first = (box[axis] - point[axis]) / direction[axis]
            second = (box[axis + 2] - point[axis]) / direction[axis]
            entry = max(entry, min(first, second))
            exit_distance = min(exit_distance, max(first, second))
    return entry if entry <= exit_distance and exit_distance > 0 else None


def _endpoint_adjustments(pred, ref, tolerance):
    """Equivalent cuts along reference pipe directions, not whole-box exclusion zones."""
    predicted_boxes = [symbol['bbox'] for symbol in pred['symbols']]
    reference_boxes = [symbol['bbox'] for symbol in ref['symbols']]
    associations = greedy_match(predicted_boxes, reference_boxes, .5)
    equipment = set(_equipment_indices(ref['symbols']))
    adjustments = []
    for predicted_index, reference_index, overlap in associations:
        if reference_index not in equipment:
            continue
        for kind, segments in ref['lines'].items():
            for segment_index, segment in enumerate(segments):
                for point, previous in ((segment[:2], segment[2:]), (segment[2:], segment[:2])):
                    length = math.hypot(point[0] - previous[0], point[1] - previous[1])
                    if not length:
                        continue
                    direction = [(point[axis] - previous[axis]) / length for axis in range(2)]
                    reference_entry = _box_entry(point, direction, reference_boxes[reference_index])
                    if reference_entry is None or abs(reference_entry) > tolerance:
                        continue
                    predicted_entry = _box_entry(point, direction, predicted_boxes[predicted_index])
                    if predicted_entry is None or abs(predicted_entry) <= tolerance:
                        continue
                    cut = [point[axis] + predicted_entry * direction[axis] for axis in range(2)]
                    adjustments.append({'reference_symbol': reference_index,
                                        'predicted_symbol': predicted_index, 'box_iou': overlap,
                                        'reference_line_type': kind, 'reference_line': segment_index,
                                        'segment': point + cut})
    return adjustments


def _line_prf(W, H, pred_segs, ref_segs, tol, keep, interior):
    if not ref_segs and not pred_segs:
        return {'precision': 1.0, 'recall': 1.0, 'f1': 1.0, 'pred_px': 0, 'ref_px': 0,
                'interior_pred_px': 0, 'interior_ref_px': 0, 'interior_fp_px': 0}
    p_thin = _draw_lines(W, H, pred_segs, 1) & keep
    r_thin = _draw_lines(W, H, ref_segs, 1) & keep
    p_thick = _draw_lines(W, H, pred_segs, 2 * tol + 1)
    r_thick = _draw_lines(W, H, ref_segs, 2 * tol + 1)
    n_p, n_r = int(p_thin.sum()), int(r_thin.sum())
    tp_p = int((p_thin & r_thick).sum()); tp_r = int((r_thin & p_thick).sum())
    p = tp_p / n_p if n_p else (1.0 if n_r == 0 else 0.0)
    r = tp_r / n_r if n_r else (1.0 if n_p == 0 else 0.0)
    f = 2 * p * r / (p + r) if p + r > 0 else 0.0
    return {'precision': p, 'recall': r, 'f1': f, 'pred_px': n_p, 'ref_px': n_r,
            'interior_pred_px': int((p_thin & interior).sum()),
            'interior_ref_px': int((r_thin & interior).sum()),
            'interior_fp_px': int((p_thin & interior & ~r_thick).sum())}


def score_lines(pred, ref):
    """Pixel F1 of the pipe lines by geometry only.  The solid / dashed type of a segment is recorded in the
    output but not scored: the reference records pipe geometry only."""
    W, H = ref['width'], ref['height']
    tol = max(3, int(round(LINE_TOL_PX * max(W, H) / 3300.0)))
    raster_width, raster_height = W + 1, H + 1
    keep, interior, containers = _pipe_masks(raster_width, raster_height, ref['symbols'], tol)
    if pred['lines'] is None:
        return {'available': False, 'tolerance_px': tol, 'score': 0.0,
                'note': 'no line file in the prediction'}
    rl, pl = ref['lines'], pred['lines']
    adjustments = _endpoint_adjustments(pred, ref, tol)
    keep &= ~_draw_lines(raster_width, raster_height,
                        [item['segment'] for item in adjustments], 2 * tol + 1, merge=False)
    out = {'available': True, 'tolerance_px': tol,
           'n_pred': {'solid': len(pl['solid']), 'dashed': len(pl['dashed'])},
           'n_ref': {'solid': len(rl['solid']), 'dashed': len(rl['dashed'])},
           'line_type_scored': False, 'uncut_containers': containers,
           'endpoint_adjustments': adjustments, 'raster_size': [raster_width, raster_height]}
    out['all'] = _line_prf(raster_width, raster_height, pl['solid'] + pl['dashed'],
                           rl['solid'] + rl['dashed'], tol, keep, interior)
    out['score'] = out['all']['f1']
    return out


# ----------------------------------------------------------------------------------------------
# Stage 4: text detection + OCR
# ----------------------------------------------------------------------------------------------
def norm_text(s):
    s = (s or '').upper().replace('–', '-').replace('—', '-').replace('°', 'DEG')
    return re.sub(r'\s+', '', s)


def levenshtein(a, b):
    if a == b:
        return 0
    if not a or not b:
        return len(a) + len(b)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def char_accuracy(pred_text, ref_text):
    p, r = norm_text(pred_text), norm_text(ref_text)
    if not r:
        return 1.0 if not p else 0.0
    return max(0.0, 1.0 - levenshtein(p, r) / len(r))


def norm_rot(r):
    """Reading direction as the editor writes it: '0' (upright), 'cw', 'ccw', '180'; missing = upright."""
    s = str(r).strip().lower() if r is not None else ''
    return '0' if s in ('', '0', '0.0', 'none', 'null') else s


def score_text(pred, ref, thr=IOU_THR):
    if pred['texts'] is None:
        return {'available': False, 'score': 0.0, 'note': 'no text file in the prediction'}
    pb = [t['bbox'] for t in pred['texts']]; rb = [t['bbox'] for t in ref['texts']]
    matches = greedy_match(pb, rb, thr)
    p_d, r_d, f_d = prf(len(matches), len(pb), len(rb))
    accs, credits, exact, rot_ok = [], [], 0, 0
    for i, j, _ in matches:
        pt, rt = pred['texts'][i], ref['texts'][j]
        acc = char_accuracy(pt['text'], rt['text'])
        accs.append(acc)
        exact += norm_text(pt['text']) == norm_text(rt['text'])
        rot_right = norm_rot(pt.get('rot')) == norm_rot(rt.get('rot'))
        rot_ok += rot_right
        credits.append(acc if rot_right else 0.0)   # the reading direction is part of the credit
    p_s, r_s, f_s = prf(float(sum(credits)), len(pb), len(rb))
    _, _, f_s_norot = prf(float(sum(accs)), len(pb), len(rb))
    p_e, r_e, f_e = prf(exact, len(pb), len(rb))
    return {'available': True, 'n_pred': len(pb), 'n_ref': len(rb), 'n_matched': len(matches),
            'detection': {'precision': p_d, 'recall': r_d, 'f1': f_d},
            'ocr_on_matched': {'exact_rate': exact / len(matches) if matches else 0.0,
                               'char_accuracy': float(np.mean(accs)) if accs else 0.0},
            'end_to_end_soft': {'precision': p_s, 'recall': r_s, 'f1': f_s},
            'end_to_end_exact': {'precision': p_e, 'recall': r_e, 'f1': f_e},
            'rotation_accuracy_matched': rot_ok / len(matches) if matches else None,
            'soft_f1_ignoring_rot': f_s_norot,
            'score': f_s}


# ----------------------------------------------------------------------------------------------
# Stage 5: connection
# ----------------------------------------------------------------------------------------------
def score_links(pred, ref, matches):
    if pred['links'] is None:
        return {'available': False, 'score': 0.0, 'note': 'no connectivity file in the prediction'}
    p2r = {i: j for i, j, _ in matches}
    matched_ref = set(p2r.values())
    ref_pairs = ref['links'] or set()
    mapped, unmapped = set(), 0
    for pair in pred['links']:
        i, k = tuple(pair)
        if i in p2r and k in p2r and p2r[i] != p2r[k]:
            mapped.add(frozenset((p2r[i], p2r[k])))
        else:
            unmapped += 1
    tp = len(mapped & ref_pairs)
    n_pred = len(pred['links'])
    p, r, f = prf(tp, n_pred, len(ref_pairs))
    # conditional on detection: only pairs whose two symbols were both matched
    ref_cond = {q for q in ref_pairs if q <= matched_ref}
    tp_c = len(mapped & ref_cond)
    p_c, r_c, f_c = prf(tp_c, len(mapped), len(ref_cond))
    deg_ref = Counter(); deg_pred = Counter()
    for q in ref_pairs:
        for v in q: deg_ref[v] += 1
    for q in mapped:
        for v in q: deg_pred[v] += 1
    return {'available': True, 'n_pred_pairs': n_pred, 'n_ref_pairs': len(ref_pairs), 'tp': tp,
            'pairs_with_unmatched_symbol': unmapped,
            'precision': p, 'recall': r, 'f1': f,
            'given_detection': {'n_ref_pairs_both_matched': len(ref_cond), 'precision': p_c, 'recall': r_c, 'f1': f_c},
            'isolated_ref_symbols_in_pred': sum(1 for j in matched_ref if deg_ref[j] > 0 and deg_pred[j] == 0),
            'score': f}


# ----------------------------------------------------------------------------------------------
# Page score
# ----------------------------------------------------------------------------------------------
def score_page(pred, ref, ft_map=None, iou_thr=IOU_THR):
    det, matches = score_symbols(pred, ref, iou_thr)
    stages = {'symbol_detection': det,
              'symbol_classification': score_classes(pred, ref, matches, ft_map),
              'line_detection': score_lines(pred, ref),
              'text_detection_ocr': score_text(pred, ref, iou_thr),
              'connection': score_links(pred, ref, matches)}
    scores = {k: float(stages[k]['score']) for k in STAGES}
    overall = 1.0
    for k in STAGES:
        overall *= scores[k]
    scores['overall'] = overall
    return {'image_size': [ref['width'], ref['height']], 'stages': stages, 'scores': scores,
            'files': {'pred': pred['source'], 'ref': ref['source']}}


def print_report(name, rep):
    s = rep['scores']
    print(f"{name}")
    print(f"  symbol detection       F1 {s['symbol_detection']:.3f}   ({rep['stages']['symbol_detection']['tp']}/{rep['stages']['symbol_detection']['n_ref']} ref boxes matched, {rep['stages']['symbol_detection']['fp']} extra)")
    c = rep['stages']['symbol_classification']
    acc_a = c['actuator_accuracy_matched']
    print(f"  symbol classification  F1 {s['symbol_classification']:.3f}   (class acc on matched {c['class_accuracy_matched']:.3f}, actuator acc {acc_a if acc_a is None else round(acc_a, 3)})")
    l = rep['stages']['line_detection']
    if l.get('available'):
        print(f"  line detection         F1 {s['line_detection']:.3f}   (P {l['all']['precision']:.3f} R {l['all']['recall']:.3f}; tol {l['tolerance_px']} px; line type not scored)")
    else:
        print(f"  line detection         F1 {s['line_detection']:.3f}   ({l.get('note')})")
    t = rep['stages']['text_detection_ocr']
    if t.get('available'):
        print(f"  text detection + OCR   F1 {s['text_detection_ocr']:.3f}   (box F1 {t['detection']['f1']:.3f}, exact {t['ocr_on_matched']['exact_rate']:.3f}, char acc {t['ocr_on_matched']['char_accuracy']:.3f}, rot acc {(t['rotation_accuracy_matched'] or 0.0):.3f})")
    else:
        print(f"  text detection + OCR   F1 {s['text_detection_ocr']:.3f}   ({t.get('note')})")
    k = rep['stages']['connection']
    if k.get('available'):
        print(f"  connection             F1 {s['connection']:.3f}   ({k['tp']}/{k['n_ref_pairs']} ref pairs, {k['n_pred_pairs']} predicted; given detection F1 {k['given_detection']['f1']:.3f})")
    else:
        print(f"  connection             F1 {s['connection']:.3f}   ({k.get('note')})")
    print(f"  overall (product)         {s['overall']:.3f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ref', required=True, help='verified_annotations_v2 folder')
    ap.add_argument('--pred', help='prediction: annotator session folder, session ZIP, or a folder in the reference layout')
    ap.add_argument('--pred-root', help='folder with one prediction per page (sub-folder or ZIP named after the page)')
    ap.add_argument('--page', help='page name (e.g. pseudo_SCS_APR1400); guessed from the session files if omitted')
    ap.add_argument('--pred-format', default='auto', choices=['auto', 'annotator', 'dataset'])
    ap.add_argument('--iou', type=float, default=IOU_THR)
    ap.add_argument('--out', help='write the JSON report here')
    args = ap.parse_args()
    ft_map = load_ft_map(os.path.join(args.ref, 'symbol_classes', 'ft_component_types.csv'))
    class_table_path = os.path.join(args.ref, 'symbol_classes', 'symbol_classes.csv')
    class_table = load_class_table(class_table_path) if os.path.exists(class_table_path) else {}

    jobs = []
    if args.pred_root:
        for entry in sorted(os.listdir(args.pred_root)):
            p = os.path.join(args.pred_root, entry)
            page = entry[:-4] if entry.lower().endswith('.zip') else entry
            if os.path.isdir(p) or entry.lower().endswith('.zip'):
                jobs.append((page, p))
    else:
        if not args.pred:
            ap.error('--pred or --pred-root is required')
        page = args.page
        if page is None and args.pred_format != 'dataset':
            page = guess_page(args.pred)
        if page is None:
            ap.error('--page is required for a prediction in the dataset layout')
        jobs.append((page, args.pred))

    reports = {}
    for page, p in jobs:
        ref = load_dataset(args.ref, page, class_table)
        try:
            pred = load_prediction(p, args.pred_format, page, (ref['width'], ref['height']))
        except FileNotFoundError as e:
            print(f'{page}: cannot load prediction ({e})')
            continue
        rep = score_page(pred, ref, ft_map, args.iou)
        rep['page'] = page
        reports[page] = rep
        print_report(page, rep)

    if len(reports) > 1:
        macro = {k: float(np.mean([r['scores'][k] for r in reports.values()])) for k in STAGES + ['overall']}
        print(f"\nmacro average over {len(reports)} pages: " + '  '.join(f"{k} {v:.3f}" for k, v in macro.items()))
        result = {'pages': reports, 'macro_average': macro}
    else:
        result = next(iter(reports.values())) if reports else {}
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(result, f, indent=1, ensure_ascii=False)
        print(f'report written to {args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

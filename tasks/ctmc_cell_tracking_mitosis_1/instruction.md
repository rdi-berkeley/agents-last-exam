# Cell tracking and mitosis in DIC microscopy

You are an image-analysis engineer at a cell-biology core facility. Build and run
a tracking and mitosis-detection pipeline on the five evaluation movies in
`/home/user/ctmc/data`. For every frame, provide a bounding box around every cell
and an ID that stays with that cell while it remains in view. At division, end the
mother track and start each daughter with a new ID. Report the daughter–mother
lineage as well. Migration, cell-cycle and proliferation analyses depend on these
outputs: missed cells, merged neighbours, identity switches, missed divisions and
spurious divisions all matter.

These are label-free differential-interference-contrast movies of adherent
mammalian cells. Cells touch and overlap, have irregular shapes and faint
boundaries, change shape and divide. The evaluation cell lines differ from the
labelled examples, so your approach needs to generalize.

## Inputs and offline environment

All inputs are already staged under `/home/user/ctmc`:

- `data/<SEQ>/img1/*.jpg` and `data/<SEQ>/seqinfo.ini`: evaluation frames and metadata.
- `examples/<SEQ>/img1/`, `seqinfo.ini`, `gt/gt.txt` and `gt/man_track.txt`:
  three labelled example movies, A-10-run07, LLC-MK2-run07 and U2O-S-run05.
  Example boxes use MOT format; lineage rows are
  `id first_frame last_frame parent_id`, with 0 indicating no parent.

The five evaluation sequences are MDBK-run07 (1824 frames), OK-run03 (1350),
CRE-BAG2-run03 (1652), PL1Ut-run03 (1848) and 3T3-run05 (2039).
Their frames are 400×320 JPEGs at 30 fps, indexed from 1.
The example labels illustrate what counts as a cell, box tightness and division
annotation conventions.

Run `source /home/user/ctmc/env.sh` to activate the CPU-only Python 3.12
environment. `/home/user/ctmc/ENVIRONMENT.md` lists the installed libraries and
generic public pretrained weights; exact package pins are in
`/home/user/ctmc/requirements.lock`. PyTorch, torchvision, Ultralytics YOLO,
Cellpose, OpenCV, scikit-image, scikit-learn and SciPy are available. No detector
or tracker has been fitted to this dataset. Any approach using the staged tools
and inputs is allowed. You have 8 CPUs, 16 GiB RAM, no GPU, and four hours.

The run is fully offline; do not rely on downloads. Do not obtain, read or use
annotations for the five evaluation movies, or models trained or tuned on those
annotations. You may use all three labelled examples and the unlabelled
evaluation frames. Held-out annotations and scoring assets are not available in
your environment.

## Deliverables

Write the following two files per evaluation sequence directly in
`/home/user/output`. No source code, report or trained model is required as a
deliverable. Other files do not contribute to grading. Outputs may not contain
symbolic links; copy every needed file into the output directory.

### Tracks: `<SEQ>.txt`

One row per tracked cell per frame, in MOTChallenge format:

```text
<frame>,<id>,<bb_left>,<bb_top>,<bb_width>,<bb_height>,<conf>,-1,-1,-1
```

Each nonblank row must contain exactly 10 comma-separated finite numbers.
Frame must be an integer in `1..seqLength`, ID a positive integer, width and height
positive, and the final three fields exactly -1. Coordinates are in original-image
pixels. There may be at most one row per `(frame, id)`. IDs need not be consecutive;
row order is unrestricted. Confidence may be any finite number and is not used
to filter your predictions. Each track file must contain detections.

### Lineage: `<SEQ>_lineage.txt`

One whitespace-separated pair per daughter:

```text
<child_id> <parent_id>
```

Both IDs must appear in that sequence's track file. List each child at most once.
A child must start after its parent starts. A lineage file may be empty if you
predict no divisions. A scored division is a mother with at least two listed
daughters that each start strictly after the mother's last frame. Single-child
relations and daughters overlapping their mother's lifetime do not count as
division events.

Missing files or any format violation invalidate the entire submission before
metrics are computed. Blank lines are ignored.

## Evaluation

Outputs are compared with held-out CTMC-v1 annotations in two equally weighted
parts: official TrackEval HOTA combined over all five movies, and pooled
linkage-aware division F1. A division match requires the mother's last-box centre
to match within 30 frames and 50 pixels, and at least two predicted daughters'
first-box centres to match distinct reference daughters within the same bounds.
Both daughter matching and division matching are one-to-one. Each part is
normalized between calibrated floor and target values.
False detections and extra daughter tracks in matched divisions also reduce the respective scores.

Dataset attribution: CTMC-v1, Anjum and Gurari, CVPR Workshops 2020, distributed
by MOTChallenge under CC BY-NC-SA 3.0. This task is for non-commercial research.

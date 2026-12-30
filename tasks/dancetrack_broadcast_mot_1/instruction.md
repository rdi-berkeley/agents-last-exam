# Per-dancer tracking for broadcast analytics

You are a computer-vision engineer at a sports and entertainment analytics company.
Build and run a multi-object tracking pipeline for five group-dance clips. Deliver
one bounding box per visible dancer per frame, with a positive track ID that stays
with the same dancer throughout that clip, including crossings and occlusion
re-entry. Identity switches undermine the downstream choreography analytics,
performer highlight reels and motion statistics, so prioritize identity continuity
as well as detection and localization accuracy.

## Inputs and environment

The complete JPEG frames and `seqinfo.ini` files are already staged at
`/home/user/data/val/<sequence>/`. Images are in `img1/%08d.jpg`, starting at
`00000001.jpg`. Use each sequence's metadata for its original resolution and length;
all clips are 20 fps.

| Sequence | Frames |
|---|---:|
| dancetrack0004 | 1203 |
| dancetrack0025 | 803 |
| dancetrack0041 | 1003 |
| dancetrack0047 | 1203 |
| dancetrack0073 | 703 |

There are 4,915 frames in total. No annotations or precomputed detections are
supplied. You have four CPU cores, 8 GiB RAM and up to six hours; no GPU is allocated.
Internet access is blocked. Linux, Python, NumPy, SciPy, Pillow, OpenCV, CPU
PyTorch, TorchVision, Ultralytics, LAP and FilterPy are installed. The installed
Ultralytics source includes ByteTrack and BoT-SORT association implementations.

Three COCO-trained detector checkpoints are available locally:

- `/home/user/models/yolov8n.pt` — YOLOv8 nano.
- `/home/user/models/yolov8s.pt` — YOLOv8 small.
- `/home/user/models/ssdlite320_mobilenet_v3_large_coco.pth` — TorchVision SSDLite320
  with a MobileNetV3 Large backbone.

`/home/user/models/README.md` lists the installed versions, checkpoint interfaces
and upstream provenance. Choose among these models, adapt the installed code or
write your own detector and association method using the available tools. No
particular model, tracker, parameter choice or pipeline implementation is required.

These are DanceTrack validation clips, for non-commercial research evaluation.
Do not read or use ground-truth annotations from any DanceTrack validation
or test sequence, or models trained or tuned on those splits. Models trained on
DanceTrack **train**, COCO, CrowdHuman or MOT17 are allowed. All required frames,
software and the listed weights are already present; no input or model download
is needed or available during the task.

## Deliverable

Write exactly these five regular plain-text files in `/home/user/submission`:

- `dancetrack0004.txt`
- `dancetrack0025.txt`
- `dancetrack0041.txt`
- `dancetrack0047.txt`
- `dancetrack0073.txt`

Keep code, models, logs and other intermediate files outside this submission
directory. No report or pipeline-source deliverable is required.

Every nonblank line must contain exactly ten comma-separated finite numbers, with
no header, in MOTChallenge format:

```text
frame,id,bb_left,bb_top,bb_width,bb_height,conf,-1,-1,-1
```

- `frame` is an integer from 1 through that sequence's `seqLength`, matching the
  JPEG filename. Use original image pixel coordinates, not resized inference coordinates.
- `id` is a strictly positive integer. IDs are local to a sequence; their specific
  values do not matter. Never assign the same ID twice in one frame.
- Width and height must be positive. Coordinates may be fractional or extend
  beyond an image edge when appropriate.
- `conf` is a finite detection confidence; use 1 when it is not applicable.
  The last three fields must each be -1.
- Include one line per tracked dancer per frame. Do not submit empty sequence files.
  Row order, ordinary whitespace and numeric notation do not matter.

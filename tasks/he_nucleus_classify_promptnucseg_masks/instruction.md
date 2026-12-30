# Classify fixed nucleus masks in H&E tissue patches

Assign a class to each of the 33,968 fixed PromptNucSeg nucleus masks in the
1,360 held-out PanNuke test patches. Improve on PromptNucSeg's supplied classes
using the images and annotated examples. This is classification, not segmentation:
do not change the masks or introduce new masks.

Class codes are **1 neoplastic**, **2 inflammatory**, **3 connective/soft tissue**,
**4 dead**, **5 epithelial (non-neoplastic)**, and **0 background** when a mask does
not correspond to an annotated nucleus.

## Workstation and inputs

You have an offline Ubuntu CPU workstation with **4 CPUs and 16 GiB RAM**, no GPU,
and up to 8 hours. Use only installed software; do not train neural networks.
Do not modify `/home/user/input/`.

Run `/home/user/software/python.sh` for Python 3.12 with NumPy 2.2.6, SciPy 1.15.3,
scikit-image 0.25.2 and Pillow 11.3.0. The pinned project and lockfile are in
`/home/user/input/runtime_env/`; its dependencies and offline uv cache are already
installed. The runtime lives outside the output directory. Use writable locations
under `/home/user/` for working files. Data and model licensing are documented in
`/home/user/NOTICE.md`.

The patches cover 19 tissue types. Training uses a subset of PanNuke fold 1,
validation a subset of fold 2, and test a shuffled subset of fold 3.

- `/home/user/input/train/`: 795 annotated patches.
- `/home/user/input/val/`: 757 annotated patches, in the same format.
- `/home/user/input/test/`: 1,360 patches without annotations.

In each split, `images.npy` is an RGB uint8 array `(N, 256, 256, 3)` at 40x
magnification, and `tissue.csv` has columns `index,tissue`, aligned with array order.
Training and validation also contain `inst_maps.npy` (int32, `(N,256,256)`, zero
background and positive nucleus IDs unique within a patch) and `type_maps.npy`
(uint8, `(N,256,256)`, per-pixel class codes 0–5).

Every split also has `promptnucseg_predictions.npz`, containing integer arrays
`inst_maps` and `type_maps` of shape `(N,256,256)` in the same patch order.
These are PromptNucSeg's fixed masks and original classes. PromptNucSeg's Prompter
and SAM-H Segmentor were trained on all of PanNuke fold 1. The test `inst_maps`
are the masks you must classify.

## Deliverable

Write **`/home/user/output/predictions.npz`**, as produced by `numpy.savez` or
`numpy.savez_compressed`, containing an integer **`type_maps`** array of shape
**`(1360,256,256)`**, with every value in **0–5**, in test image order.

A mask's assigned class is the majority value of your array over that mask's
pixels, including zero; ties select the lowest class code. Values outside masks
do not affect classification, but must still be in 0–5. Other arrays in the NPZ
are ignored. You need not submit code, a report, or new instance maps.

Outputs may not contain symbolic links. Copy every needed file into the output
directory rather than linking it; keep virtual environments and working files
outside that directory.

## Evaluation

Each mask is matched class-agnostically to an annotated nucleus when their IoU
exceeds 0.5. Its true class is the matched nucleus's class, or zero if unmatched.
Every test mask is counted.

Accuracy is the fraction of correctly classified masks. Macro-F1 averages the
F1 scores of classes 1–5; assigning zero affects their precision and recall,
but background F1 is not averaged. For each metric, improvement is normalized
as `gain(m) = (m - m_ref) / (1 - m_ref)`, where `m_ref` is PromptNucSeg's own
result under the same evaluation. The score is
`max(0, (gain(accuracy) + gain(macro-F1)) / 2)`.

Thus resubmitting the original classes earns no improvement credit, while
correctly classifying every mask earns full credit. A missing, unreadable or
symbolic-link prediction file, a missing `type_maps` array, wrong shape,
non-integer dtype, or values outside 0–5 earns zero.

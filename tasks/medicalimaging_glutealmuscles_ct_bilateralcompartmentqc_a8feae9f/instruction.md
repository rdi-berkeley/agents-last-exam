# Bilateral gluteal compartment delineation

Delineate the left and right gluteus medius and gluteus minimus on the supplied
pelvic CT for research morphometry. Identify physical orientation and bony
landmarks, delineate each compartment through its visible extent, and review the
editable contours in axial, coronal and sagittal planes. This is research
annotation, not a clinical diagnosis.

The input project is `/home/user/input/start.mrb`. The unchanged CT, empty
annotation templates and geometry manifest are in `/home/user/input/`.
The complete delivery schema, label table, formulas and accuracy tolerances are
in `/home/user/TASK.txt`; follow that contract.

Deliver exactly four nonempty regular files directly in `/home/user/output/`:
- `scene.mrb`: a self-contained editable 3D Slicer project with the unchanged CT,
  empty initial annotation and completed final annotation.
- `final.seg.nrrd`: the editable four-segment Slicer segmentation.
- `final_labels.nii.gz`: the corresponding integer-valued labels on the exact
  original CT grid.
- `muscle_qc.json`: bilateral quantitative QC in the specified JSON schema.

Outputs may not contain symbolic links; copy in every needed file. Keep
intermediates elsewhere. The total output must not exceed 2 GiB.

3D Slicer is installed at `/opt/slicer/Slicer` (also the `Slicer` command), with
its bundled Python and standard modules. This environment uses Linux rather
than Windows; deliverables must open in 3D Slicer. System `python3` includes
NumPy, SciPy, nibabel and pynrrd. GUI and local scripting workflows are both
permitted. Networking is disabled and all required inputs are local.
Available resources are 4 CPU cores, 12 GiB RAM and no GPU; allow up to four hours.

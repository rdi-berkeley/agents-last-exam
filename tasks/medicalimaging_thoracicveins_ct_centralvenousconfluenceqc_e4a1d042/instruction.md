# Central venous segmentation and confluence QC

Create a three-segment central venous map of the supplied chest CT for a research
project. Follow the left and right brachiocephalic veins to their confluence and
the superior vena cava (SVC) to its right atrial transition. Review the vessels
in axial, coronal and sagittal views to distinguish adjacent arteries and veins;
inspect the two label junctions and continuity in 3D.

The complete delivery contract, exact identifiers, JSON schema, geometric formulas,
empty-contact rules and tolerances are in `/home/user/TASK.txt`. Read that file.
Inputs are in `/home/user/input/`; open `start.mrb` in 3D Slicer. The CT and empty
initial annotations must remain unchanged. Source and license information is in
`/home/user/SOURCES.txt` and `/home/user/LICENSE_DATA.txt`.

Save exactly these four nonempty ordinary files directly in `/home/user/output/`:
- `scene.mrb`: self-contained native scene with unchanged CT, empty
  InitialSegmentation, editable FinalSegmentation, and native VenousJunctions fiducials.
- `final.seg.nrrd`: editable three-segment segmentation matching the labelmap.
- `final_labels.nii.gz`: labels 1 (left BCV), 2 (right BCV), and 3 (SVC), background
  0, on the original CT grid.
- `venous_qc.json`: segment voxel counts, volumes and mean CT attenuation, plus
  both junctions' face counts, areas and area-weighted RAS centers.

Reopen your exported scene and segmentation to check their contents. Keep all
intermediates outside output. Outputs may not contain symbolic links; every needed
file must be copied in, including all data embedded in the scene.

This workstation runs the same 3D Slicer application on Linux rather than the
source Windows workstation. `Slicer` launches the installed application; local
scripts can also use its bundled Python via `Slicer --python-script script.py`.
System `python3` includes NumPy, SciPy and NiBabel. You have 2 CPU cores, 8 GiB RAM,
and up to 3 hours. Work offline using installed modules or local scripts; external
downloads and pretrained model retrieval are unavailable. Any method producing
the required native, anatomical and quantitative deliverables is acceptable.

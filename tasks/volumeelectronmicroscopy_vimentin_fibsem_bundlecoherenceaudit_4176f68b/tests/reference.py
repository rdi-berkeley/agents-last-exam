import vtk
from vtk.util.numpy_support import vtk_to_numpy
from vif_core import *

def reference_geometry(directory):
    reader = vtk.vtkXMLPolyDataReader()
    reader.SetFileName(str(directory / "bundle_paths.vtp"))
    reader.Update()
    if reader.GetErrorCode():
        raise RuntimeError("Protected reference VTP cannot be read")
    poly = reader.GetOutput()
    points = vtk_to_numpy(poly.GetPoints().GetData())
    offsets = vtk_to_numpy(poly.GetLines().GetOffsetsArray())
    point = {name: vtk_to_numpy(poly.GetPointData().GetArray(name)) for name in POINT_FIELDS}
    cell = {name: vtk_to_numpy(poly.GetCellData().GetArray(name)) for name in CELL_FIELDS}
    fibers = []
    for index, fiber_id in enumerate(cell["fiber_id"]):
        section = slice(offsets[index], offsets[index + 1])
        fibers.append({
            "fiber_id": int(fiber_id), "evaluable_path": True,
            "path_nm_zyx": ((points[section] - ORIGIN_MM) * 1e6)[:, ::-1],
            "length_nm": float(cell["observed_length_nm"][index]),
            "sample_weight_nm": point["support_weight_nm"][section],
            "valid_neighborhood": point["valid_neighborhood"][section].astype(bool),
            "nearest_other_id": point["nearest_other_id"][section],
            "nearest_distance_nm": point["nearest_distance_nm"][section],
            "nearest_acute_angle_deg": point["nearest_acute_angle_deg"][section],
        })
    qc = load_json(directory / "qc_report.json")
    fibers.extend({"fiber_id": fiber_id, "evaluable_path": False} for fiber_id in qc["failed_path_fiber_ids"])
    rows = read_csv(directory / "fiber_relations.csv", RELATIONS)
    pairs = [{name: int(value) if name in ("fiber_a", "fiber_b") else value if name == "relation" else float(value)
              for name, value in zip(RELATIONS, row)} for row in rows]
    return fibers, pairs



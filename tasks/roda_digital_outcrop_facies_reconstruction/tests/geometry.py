import math

import numpy as np
from scipy.spatial import cKDTree
from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
from vtkmodules.vtkCommonCore import reference, vtkIdList, vtkSMPTools
from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
from vtkmodules.vtkIOXML import vtkXMLPolyDataReader, vtkXMLUnstructuredGridReader

from common import CandidateError, coordinate_matrix, output_file, read_candidate_bytes, semantic_values
from project import displayed_association


def read_surface(root, specification):
    path = output_file(root, specification.get('classified_mesh'))
    readers = {'.vtp': vtkXMLPolyDataReader, '.vtu': vtkXMLUnstructuredGridReader}
    if path.suffix.lower() not in readers:
        raise CandidateError('Classified geometry must be VTP or VTU')
    reader = readers[path.suffix.lower()]()
    errors = []
    reader.AddObserver('ErrorEvent', lambda *arguments: errors.append('VTK reader error'))
    reader.ReadFromInputStringOn()
    reader.SetInputString(read_candidate_bytes(path))
    reader.Update()
    data = reader.GetOutput()
    if errors or not data or not data.GetNumberOfPoints():
        raise CandidateError('Empty or unreadable classified geometry')
    points = vtk_to_numpy(data.GetPoints().GetData()).astype(float)
    if not np.isfinite(points).all():
        raise CandidateError('Nonfinite geometry')
    matrix = coordinate_matrix(specification)
    world = points @ matrix[:3, :3].T + matrix[:3, 3]
    if not np.isfinite(world).all():
        raise CandidateError('Coordinate transform produces nonfinite world geometry')
    data.GetPoints().SetData(numpy_to_vtk(world, deep=True))
    data.Modified()
    return data, world


def facies_field(data, specification, preferred_association=None):
    name = specification.get('facies_array', 'Facies')
    if not isinstance(name, str) or not name:
        raise CandidateError('Invalid facies_array name')
    associations = ('CELLS', 'POINTS') if preferred_association == 'CELLS' else ('POINTS', 'CELLS')
    array = None
    for association in associations:
        attributes = data.GetPointData() if association == 'POINTS' else data.GetCellData()
        array = attributes.GetArray(name)
        if array is not None:
            break
    if array is None:
        raise CandidateError('Missing declared facies array')
    values = semantic_values(vtk_to_numpy(array), specification)
    expected_count = data.GetNumberOfPoints() if association == 'POINTS' else data.GetNumberOfCells()
    if len(values) != expected_count or not len(values):
        raise CandidateError('Facies array has the wrong tuple count')
    return values, association


def read_geometry(root, specification):
    data, world = read_surface(root, specification)
    name = specification.get('facies_array', 'Facies')
    if not isinstance(name, str) or not name:
        raise CandidateError('Invalid facies_array name')
    multiple = data.GetPointData().GetArray(name) is not None and data.GetCellData().GetArray(name) is not None
    preferred = displayed_association(root, specification) if multiple else None
    values, association = facies_field(data, specification, preferred)
    return data, world, values, association


class LabelProjector:
    def __init__(self, data, points, values, association):
        self.data = data
        self.values = values
        self.association = association
        self.tree = cKDTree(points)
        self.minimum = points.min(0)
        self.maximum = points.max(0)
        self.locator = None

    def cell_locator(self):
        if self.locator is not None:
            return self.locator
        vtkSMPTools.SetBackend('Sequential')
        if vtkSMPTools.GetBackend() != 'Sequential':
            raise RuntimeError('Deterministic spatial lookup requires the Sequential VTK backend')
        self.locator = vtkStaticCellLocator()
        self.locator.SetDataSet(self.data)
        # Surface meshes occupy only a fraction of the 3D bins. Keep the
        # neighborhood small when enumerating incident triangles.
        self.locator.SetNumberOfCellsPerNode(1)
        self.locator.BuildLocator()
        return self.locator

    def _boundary_owner(self, closest, initial, neighbors):
        """Choose among faces containing the same projection in world space."""
        # Allow for roundoff at projected map coordinates. This small box is
        # around the projection, not the query; the 1 m support test is separate.
        tol = 8 * math.ulp(max(1., *map(abs, closest)))
        bounds = [v for x in closest for v in (x - tol, x + tol)]
        neighbors.Reset()
        self.locator.FindCellsWithinBounds(bounds, neighbors)
        owners = [initial]
        sub_id, dist2 = reference(0), reference(0.0)
        box = [0.] * 6
        for i in range(neighbors.GetNumberOfIds()):
            other = neighbors.GetId(i)
            if other == initial:
                continue
            self.data.GetCellBounds(other, box)
            if (box[1] < bounds[0] or box[0] > bounds[1] or
                    box[3] < bounds[2] or box[2] > bounds[3] or
                    box[5] < bounds[4] or box[4] > bounds[5]):
                continue
            cell = self.data.GetCell(other)
            status = cell.EvaluatePosition(closest, [0.] * 3, sub_id, [0.] * 3, dist2,
                                           [0.] * cell.GetNumberOfPoints())
            if status >= 0 and float(dist2) <= tol * tol:
                owners.append(other)
        if len(owners) == 1:
            return initial

        def spatial_key(index):
            cell = self.data.GetCell(index)
            ids = [cell.GetPointId(i) for i in range(cell.GetNumberOfPoints())]
            vertices = sorted(self.data.GetPoint(i) for i in ids)
            # Only coincident faces require a further tie-breaker.
            labels = (self.values[index] if self.association == 'CELLS' else
                      sorted((self.data.GetPoint(i), self.values[i]) for i in ids))
            return vertices, labels

        return min(owners, key=spatial_key)

    def __call__(self, queries):
        prediction = np.zeros(len(queries), dtype=np.int16)
        distance = np.full(len(queries), np.inf)
        nearest_distance, nearest_index = self.tree.query(queries, workers=1)
        exact = nearest_distance < 1e-7 if self.association == 'POINTS' else np.zeros(len(queries), dtype=bool)
        prediction[exact] = self.values[nearest_index[exact]]
        distance[exact] = nearest_distance[exact]
        possible = np.linalg.norm(np.maximum(np.maximum(self.minimum - queries, queries - self.maximum), 0), axis=1) <= 1
        pending = ~exact & possible
        if self.data.GetNumberOfCells() and np.any(pending):
            locator = self.cell_locator()
            neighbors = vtkIdList()
            closest = [0.0, 0.0, 0.0]
            cell_id, sub_id, squared_distance = reference(0), reference(0), reference(0.0)
            for query_index in np.flatnonzero(pending):
                locator.FindClosestPoint(queries[query_index], closest, cell_id, sub_id, squared_distance)
                distance[query_index] = float(squared_distance) ** 0.5
                if distance[query_index] > 1:
                    continue
                owner = self._boundary_owner(closest, int(cell_id), neighbors)
                if self.association == 'CELLS':
                    prediction[query_index] = self.values[owner]
                else:
                    cell = self.data.GetCell(owner)
                    point_ids = [cell.GetPointId(index) for index in range(cell.GetNumberOfPoints())]
                    weights = [0.0] * len(point_ids)
                    cell.EvaluatePosition(closest, [0.0] * 3, sub_id, [0.0] * 3, squared_distance, weights)
                    votes = np.bincount(self.values[point_ids], weights=np.maximum(weights, 0), minlength=10)
                    prediction[query_index] = int(np.argmax(votes))
        elif self.association == 'POINTS':
            prediction[pending] = self.values[nearest_index[pending]]
            distance[pending] = nearest_distance[pending]
        prediction[distance > 1] = 0
        return prediction, distance


def project_labels(data, points, values, association, queries):
    return LabelProjector(data, points, values, association)(queries)

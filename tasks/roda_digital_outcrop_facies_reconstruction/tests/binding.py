import numpy as np
from scipy.spatial import cKDTree
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonCore import reference, vtkIdList
from vtkmodules.vtkFiltersCore import vtkCellCenters

from common import CandidateError, semantic_values
from geometry import LabelProjector


def field_locations(data, association):
    if association == 'POINTS':
        points = data.GetPoints() if hasattr(data, 'GetPoints') else None
        if points is not None:
            return vtk_to_numpy(points.GetData())
        return np.asarray([data.GetPoint(index) for index in range(data.GetNumberOfPoints())])
    centers = vtkCellCenters()
    centers.SetInputData(data)
    centers.CopyArraysOff()
    centers.Update()
    output = centers.GetOutput()
    return vtk_to_numpy(output.GetPoints().GetData()) if output.GetNumberOfPoints() else np.empty((0, 3))


class DisplayBinding:
    def __init__(self, data, points, values, association, specification):
        self.projector = LabelProjector(data, points, values, association)
        self.values = values
        self.association = association
        self.specification = specification
        self.locations = field_locations(data, association)
        self.tree = self.projector.tree if association == 'POINTS' else cKDTree(self.locations)
        self.semantic_trees = {}

    def boundary_equivalents(self, queries, actual, expected, distances):
        if self.association != 'CELLS':
            return
        candidates = np.flatnonzero((expected != actual) & (distances <= 1.0))
        if not len(candidates):
            return
        locator = self.projector.cell_locator()
        identifiers = vtkIdList()
        sub_id, squared_distance = reference(0), reference(0.0)
        for index in candidates:
            radius = distances[index] + 1e-7
            bounds = np.column_stack((queries[index] - radius, queries[index] + radius)).ravel()
            identifiers.Reset()
            locator.FindCellsWithinBounds(bounds, identifiers)
            for offset in range(identifiers.GetNumberOfIds()):
                cell_id = identifiers.GetId(offset)
                if self.values[cell_id] != actual[index]:
                    continue
                cell = self.projector.data.GetCell(cell_id)
                status = cell.EvaluatePosition(queries[index], [0.0] * 3, sub_id, [0.0] * 3,
                                               squared_distance, [0.0] * cell.GetNumberOfPoints())
                if status >= 0 and float(squared_distance) ** 0.5 <= radius:
                    expected[index] = actual[index]
                    break

    def check(self, data, association, transform):
        attributes = data.GetPointData() if association == 'POINTS' else data.GetCellData()
        array = attributes.GetArray(self.specification.get('facies_array', 'Facies'))
        if array is None:
            raise CandidateError('A displayed classified block lacks the declared field')
        actual = semantic_values(vtk_to_numpy(array), self.specification)
        locations = field_locations(data, association)
        if not len(actual) or len(actual) != len(locations):
            raise CandidateError('A displayed classified block has an invalid tuple count')
        mismatches = 0
        unsupported = 0
        exact_count = 0
        for start in range(0, len(actual), 65536):
            stop = min(start + 65536, len(actual))
            queries = transform(locations[start:stop])
            if not np.isfinite(queries).all():
                raise CandidateError('Nonfinite displayed world geometry')
            expected = np.zeros(stop - start, dtype=np.int16)
            distances = np.full(stop - start, np.inf)
            if association == self.association:
                distance, indices = self.tree.query(queries, workers=1)
                exact = distance < 1e-7
                expected[exact] = self.values[indices[exact]]
                distances[exact] = distance[exact]
                conflicting = exact & (expected != actual[start:stop])
                for code in np.unique(actual[start:stop][conflicting]):
                    if code not in self.semantic_trees:
                        self.semantic_trees[code] = cKDTree(self.locations[self.values == code])
                    selected = np.flatnonzero(conflicting & (actual[start:stop] == code))
                    same_distance, _ = self.semantic_trees[code].query(queries[selected], workers=1)
                    expected[selected[same_distance < 1e-7]] = code
            else:
                exact = np.zeros(stop - start, dtype=bool)
            if np.any(~exact):
                expected[~exact], distances[~exact] = self.projector(queries[~exact])
            self.boundary_equivalents(queries, actual[start:stop], expected, distances)
            exact_count += int(np.count_nonzero(exact))
            unsupported += int(np.count_nonzero(distances > 1.0))
            mismatches += int(np.count_nonzero(expected != actual[start:stop]))
        return {'tuples_checked': len(actual), 'exact_locations': exact_count,
                'unsupported': unsupported, 'semantic_mismatches': mismatches,
                'field_consistent': unsupported == 0 and mismatches == 0,
                'displayed_association': association, 'delivered_association': self.association}

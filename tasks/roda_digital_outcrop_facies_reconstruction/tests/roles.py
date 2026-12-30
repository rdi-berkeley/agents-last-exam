from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkIOXML import vtkXMLGenericDataObjectReader

from common import output_file, resolve_candidate_path


def dependency_path(filename, root, project, public_input=Path('/workspace/input')):
    if filename.startswith('/workspace/output/'):
        path = Path(root) / filename[len('/workspace/output/'):]
    elif filename.startswith('/workspace/input/'):
        path = public_input / filename[len('/workspace/input/'):]
    else:
        path = Path(filename)
        if not path.is_absolute():
            path = project.parent / path
    return resolve_candidate_path(path)


def leaves(data):
    if data is None:
        return
    if data.IsA('vtkCompositeDataSet'):
        iterator = data.NewIterator()
        iterator.SkipEmptyNodesOn()
        if hasattr(iterator, 'VisitOnlyLeavesOn'):
            iterator.VisitOnlyLeavesOn()
        iterator.InitTraversal()
        while not iterator.IsDoneWithTraversal():
            yield from leaves(iterator.GetCurrentDataObject())
            iterator.GoToNextItem()
    else:
        yield data


class ClassificationOrigins:
    def __init__(self, root, specification):
        self.root = root
        self.specification = specification
        self.mesh = output_file(root, specification.get('classified_mesh'))
        self.references = None
        self.files = {self.mesh: True}

    def reference_geometry(self):
        if self.references is None:
            from geometry import LabelProjector, read_surface

            self.references = []
            specifications = [self.specification]
            if 'coordinate_transform' in self.specification:
                specifications.append({key: value for key, value in self.specification.items()
                                       if key != 'coordinate_transform'})
            for specification in specifications:
                data, points = read_surface(self.root, specification)
                projector = LabelProjector(data, points, np.zeros(len(points), dtype=np.int16), 'POINTS')
                self.references.append((data, points, projector))
        return self.references

    def matches(self, data, transform=None):
        from geometry import LabelProjector

        for leaf in leaves(data):
            if not leaf.IsA('vtkPointSet') or not leaf.GetNumberOfPoints():
                continue
            points = vtk_to_numpy(leaf.GetPoints().GetData()).astype(float)
            if transform is not None:
                points = transform(points)
            if not np.isfinite(points).all():
                continue
            for reference_data, reference_points, reference_projector in self.reference_geometry():
                if np.any(np.abs(points.min(0) - reference_points.min(0)) > 1.0) or np.any(
                        np.abs(points.max(0) - reference_points.max(0)) > 1.0):
                    continue
                candidate_tree = cKDTree(points)
                candidate = None
                equivalent = True
                for queries, tree, forward in ((points, reference_projector.tree, True),
                                               (reference_points, candidate_tree, False)):
                    for start in range(0, len(queries), 65536):
                        batch = queries[start:start + 65536]
                        distance, _ = tree.query(batch, workers=1)
                        pending = distance > 1.0
                        if np.any(pending):
                            if forward:
                                projector = reference_projector
                            else:
                                if candidate is None:
                                    from vtkmodules.util.numpy_support import numpy_to_vtk

                                    copied = leaf.NewInstance()
                                    copied.DeepCopy(leaf)
                                    copied.GetPoints().SetData(numpy_to_vtk(points, deep=True))
                                    candidate = LabelProjector(copied, points, np.zeros(len(points), dtype=np.int16), 'POINTS')
                                projector = candidate
                            _, distance = projector(batch[pending])
                            if np.any(distance > 1.0):
                                equivalent = False
                                break
                    if not equivalent:
                        break
                if equivalent:
                    return True
        return False

    def file_role(self, path):
        path = resolve_candidate_path(path)
        if path not in self.files:
            self.files[path] = False
            reader = vtkXMLGenericDataObjectReader()
            if path.is_file():
                errors = []
                reader.AddObserver('ErrorEvent', lambda *arguments: errors.append('Unreadable geometry origin'))
                reader.SetFileName(str(path))
                reader.Update()
                if not errors:
                    self.files[path] = self.matches(reader.GetOutputDataObject(0))
        return self.files[path]

    def native_role(self, source, project, public_input, cache):
        from paraview import servermanager

        identifier = str(source.SMProxy.GetGlobalID())
        if identifier in cache:
            return cache[identifier]
        cache[identifier] = False
        filenames = source.GetProperty('FileName')
        if filenames is not None:
            for filename in filenames:
                path = dependency_path(str(filename), self.root, project, public_input)
                if path == self.mesh:
                    cache[identifier] = True
                    return True
        upstream = []
        for name in source.ListProperties():
            prop = source.SMProxy.GetProperty(name)
            if prop is not None and prop.IsA('vtkSMInputProperty'):
                upstream.extend(source.GetProperty(name))
        if upstream:
            cache[identifier] = any(self.native_role(parent, project, public_input, cache) for parent in upstream)
        else:
            source.UpdatePipeline()
            cache[identifier] = self.matches(servermanager.Fetch(source))
        return cache[identifier]

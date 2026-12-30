import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops
from vtkmodules.vtkCommonTransforms import vtkTransform

from binding import DisplayBinding
from common import CandidateError, output_file, require_regular_file, resolve_candidate_path
from geometry import read_geometry
from palette import extract_palettes
from project import read_project
from roles import ClassificationOrigins


def scene_state(root, specification, work, public_input):
    project, tree, manager = read_project(root, specification)
    output_file(root, specification.get('classified_mesh'))
    proxies = {proxy.get('id'): proxy for proxy in manager.findall('Proxy')}

    def elements(proxy, name):
        return proxy.findall(f"Property[@name='{name}']/Element")

    def values(proxy, name, default=()):
        selected = elements(proxy, name)
        return [element.get('value') for element in selected] if selected else list(default)

    def references(proxy, name):
        return [element.get('value') for element in proxy.findall(f"Property[@name='{name}']/Proxy")]

    for identifier, proxy in proxies.items():
        if proxy.get('group') not in ('sources', 'filters'):
            continue
        for element in elements(proxy, 'FileName'):
            filename = element.get('value', '')
            if not filename:
                continue
            path = Path(filename)
            if filename.startswith('/workspace/output/'):
                path = root / filename[len('/workspace/output/'):]
            elif filename.startswith('/workspace/input/'):
                path = public_input / filename[len('/workspace/input/'):]
            elif not path.is_absolute():
                path = project.parent / path
            path = resolve_candidate_path(path)
            if root not in path.parents and public_input not in path.parents:
                raise CandidateError(f'Project dependency outside output/public input: {filename}')
            require_regular_file(path)
            element.set('value', str(path))

    selected = []
    for view_id, view in proxies.items():
        if view.get('group') != 'views' or view.get('type') != 'RenderView':
            continue
        for representation_id in references(view, 'Representations'):
            representation = proxies.get(representation_id)
            if representation is None:
                continue
            try:
                visible = float(values(representation, 'Visibility', ['0'])[0]) > 0
                opaque = float(values(representation, 'Opacity', ['1'])[0]) > 0
            except (ValueError, TypeError) as error:
                raise CandidateError('Invalid representation properties') from error
            colors = values(representation, 'ColorArrayName')
            if visible and opaque and colors and colors[-1] == specification.get('facies_array', 'Facies'):
                selected.append({'representation': representation_id, 'view': view_id})
    state = work / 'resolved-state.pvsm'
    tree.write(state, encoding='utf-8', xml_declaration=True)
    return state, selected


def dataset_leaves(data, representation=None):
    if data.IsA('vtkCompositeDataSet'):
        if representation is not None and representation.GetProperty('BlockSelectors') is not None:
            selectors = list(representation.BlockSelectors)
            if not selectors:
                return
            if selectors != ['/']:
                from vtkmodules.vtkFiltersExtraction import vtkExtractBlockUsingDataAssembly

                extract = vtkExtractBlockUsingDataAssembly()
                extract.SetInputDataObject(data)
                assembly = representation.SMProxy.GetProperty('Assembly')
                extract.SetAssemblyName(assembly.GetElement(0) if assembly is not None else 'Hierarchy')
                for selector in selectors:
                    extract.AddSelector(selector)
                errors = []
                extract.AddObserver('ErrorEvent', lambda *arguments: errors.append('Native block extraction failed'))
                extract.Update()
                if errors:
                    raise RuntimeError(errors[0])
                data = extract.GetOutputDataObject(0)
        iterator = data.NewIterator()
        iterator.SkipEmptyNodesOn()
        if hasattr(iterator, 'VisitOnlyLeavesOn'):
            iterator.VisitOnlyLeavesOn()
        iterator.InitTraversal()
        while not iterator.IsDoneWithTraversal():
            child = iterator.GetCurrentDataObject()
            if child is not None:
                yield from dataset_leaves(child)
            iterator.GoToNextItem()
    else:
        yield data


def representation_points(representation, points):
    transformation = vtkTransform()
    def vector(name, default):
        prop = representation.SMProxy.GetProperty(name)
        return np.asarray([prop.GetElement(index) for index in range(3)] if prop else default, dtype=float)
    origin = vector('Origin', [0, 0, 0])
    angles = vector('Orientation', [0, 0, 0])
    transformation.Translate(vector('Translation', [0, 0, 0]) + origin)
    transformation.RotateZ(float(angles[2]))
    transformation.RotateX(float(angles[0]))
    transformation.RotateY(float(angles[1]))
    transformation.Scale(vector('Scale', [1, 1, 1]))
    transformation.Translate(-origin)
    matrix = np.asarray([[transformation.GetMatrix().GetElement(row, column) for column in range(4)]
                         for row in range(4)])
    user = representation.SMProxy.GetProperty('UserTransform')
    if user is not None:
        user_matrix = np.asarray([user.GetElement(index) for index in range(16)]).reshape(4, 4)
        matrix = user_matrix @ matrix
    homogeneous = points @ matrix[:3, :3].T + matrix[:3, 3]
    weights = points @ matrix[3, :3] + matrix[3, 3]
    return homogeneous / weights[:, None]


def inspect_native(root, specification, work, public_input, dimensions):
    from paraview import servermanager
    import paraview.simple as simple

    state, structure = scene_state(root, specification, work, public_input)
    data, expected_points, labels, association = read_geometry(root, specification)
    simple._DisableFirstRenderCameraReset()
    simple.LoadState(str(state))
    simple.RenderAllViews()
    layouts = [(key[0], layout) for key, layout in simple.GetLayouts().items()]
    name = specification.get('layout_name')
    matching = [layout for label, layout in layouts if label == name]
    manager = servermanager.ProxyManager()
    views = list({view.SMProxy.GetGlobalID(): view for view in manager.GetProxiesInGroup('views').values()
                  if view.SMProxy.GetXMLName() == 'RenderView'}.values())
    selected = []
    for view in views:
        for representation in view.Representations:
            if representation.GetProperty('Input') is None or representation.GetProperty('ColorArrayName') is None:
                continue
            colors = list(representation.ColorArrayName)
            if not colors or colors[-1] != specification.get('facies_array', 'Facies'):
                continue
            if not representation.Visibility or (representation.GetProperty('Opacity') is not None and representation.Opacity <= 0):
                continue
            selected.append((representation, view))
    if not selected:
        raise CandidateError('No visible 3D representation of the declared facies array')
    layout_found = bool(matching)
    layout = matching[0] if matching else layouts[0][1] if layouts else selected[0][1]
    simple.SaveScreenshot(str(work / 'replayed.png'), layout, ImageResolution=list(dimensions))
    preview(work / 'replayed.png', work / 'layout-preview.png')
    binding = DisplayBinding(data, expected_points, labels, association, specification)
    origins = ClassificationOrigins(root, specification)
    origin_cache = {}
    classified = []
    observations = []
    validated = []
    for representation, view in selected:
        if str(representation.Representation) == 'Outline':
            observations.append({'visible_geometry': False, 'reason': 'An outline is not the classified outcrop geometry'})
            continue
        source = representation.Input
        if source is None:
            observations.append({'nonempty': False, 'field_consistent': True})
            continue
        source.UpdatePipeline()
        represented = servermanager.Fetch(source)
        if represented is None:
            observations.append({'nonempty': False, 'field_consistent': True})
            continue
        inherited = origins.native_role(source, state, public_input, origin_cache)
        equivalent = not inherited and origins.matches(represented,
                                                       lambda points: representation_points(representation, points))
        if not inherited and not equivalent:
            observations.append({'representation': str(representation.SMProxy.GetGlobalID()),
                                 'view': str(view.SMProxy.GetGlobalID()), 'role': 'auxiliary',
                                 'field_consistent': True,
                                 'reason': 'Independent geometry, not the delivered classification or its pipeline'})
            del represented
            continue
        classified.append((representation, view))
        displayed_association = str(representation.ColorArrayName[0])
        if displayed_association not in ('POINTS', 'CELLS'):
            raise CandidateError('The displayed facies field must use points or cells')
        blocks = []
        for leaf in dataset_leaves(represented, representation):
            if not leaf.IsA('vtkDataSet') or not leaf.GetNumberOfPoints():
                continue
            try:
                blocks.append(binding.check(leaf, displayed_association,
                                            lambda points: representation_points(representation, points)))
            except CandidateError as error:
                blocks.append({'field_consistent': False, 'candidate_error': str(error)})
        del represented
        consistent = all(block['field_consistent'] for block in blocks)
        observations.append({'representation': str(representation.SMProxy.GetGlobalID()),
                             'view': str(view.SMProxy.GetGlobalID()), 'blocks': blocks,
                             'role': 'classification', 'classification_origin': 'pipeline' if inherited else 'geometry',
                             'field_consistent': consistent,
                             'binding': 'complete world-space semantic comparison'})
        if blocks and consistent:
            validated.append((representation, view))
    extract_palettes(classified, layout, specification, work)
    if any(not observation.get('field_consistent', False) for observation in observations
           if observation.get('reason') != 'An outline is not the classified outcrop geometry'):
        return {'scene': False, 'field_consistent': False, 'observations': observations,
                'reason': 'Displayed classification is not semantically bound to the delivered geometry'}
    for representation, view in validated:
        simple.Render(view)
        size = [int(value) for value in view.ViewSize]
        simple.SaveScreenshot(str(work / 'visible.png'), view, ImageResolution=size)
        previous = representation.Visibility
        representation.Visibility = 0
        simple.Render(view)
        simple.SaveScreenshot(str(work / 'hidden.png'), view, ImageResolution=size)
        representation.Visibility = previous
        simple.Render(view)
        with Image.open(work / 'visible.png') as visible, Image.open(work / 'hidden.png') as hidden:
            changed = ImageChops.difference(visible.convert('RGB'), hidden.convert('RGB')).getbbox() is not None
        if changed:
            preview(work / 'visible.png', work / 'view-preview.png')
            return {'scene': True, 'nonempty': True, 'world_placement': True, 'visible_geometry': True,
                    'displayed_association': str(representation.ColorArrayName[0]), 'delivered_association': association,
                    'field_consistent': True,
                    'layout': name, 'layout_found': layout_found, 'observations': observations}
    return {'scene': False, 'observations': observations, 'reason': 'No nonempty, correctly placed, visibly rendered classified geometry'}


def preview(source, destination):
    with Image.open(source) as image:
        image = image.convert('RGB')
        image.thumbnail((1800, 1400), getattr(Image, 'Resampling', Image).LANCZOS)
        image.save(destination)

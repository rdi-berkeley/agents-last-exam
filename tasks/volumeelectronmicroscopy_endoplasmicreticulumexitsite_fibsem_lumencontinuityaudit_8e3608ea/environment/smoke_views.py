import hashlib
import time

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy


def settle():
    for unused in range(6):
        slicer.app.processEvents()
        time.sleep(.025)


def pixels(image):
    return vtk_to_numpy(image.GetPointData().GetScalars()).reshape(tuple(image.GetDimensions()[::-1]) + (-1,))[0]


def check_frame(logic, raw, parent):
    node = logic.GetSliceNode()
    dimensions = node.GetDimensions()
    field = node.GetFieldOfView()
    origin = node.GetXYZOrigin()
    expected = np.eye(4)
    for axis in range(3):
        expected[axis, axis] = field[axis] / dimensions[axis]
        expected[axis, 3] = -field[axis] / 2 + origin[axis]
    expected[2, 3] = 0
    expected = slicer.util.arrayFromVTKMatrix(node.GetSliceToRAS()) @ expected
    assert np.allclose(slicer.util.arrayFromVTKMatrix(node.GetXYToRAS()), expected, atol=1e-15, rtol=0), 'Stale slice display matrix'
    columns, rows = np.meshgrid(np.arange(dimensions[0]), np.arange(dimensions[1]))
    canvas = np.stack((columns.ravel(), rows.ravel(), np.zeros(columns.size), np.ones(columns.size)))
    world = expected @ canvas
    continuous = world[:3] / np.array([4e-6, 4e-6, 5.24e-6])[:, None]
    indices = np.floor(continuous + .5).astype(int)
    valid = np.all((indices >= 1) & (indices < np.array(raw.shape[::-1])[:, None] - 1), axis=0)
    valid &= np.all(np.abs(continuous - np.floor(continuous) - .5) > 1e-6, axis=0)
    assert valid.sum() > 1000
    locations = tuple(indices[::-1, valid])
    for layer, values in ((logic.GetBackgroundLayer(), raw), (logic.GetLabelLayer(), parent)):
        reslice = layer.GetReslice()
        reslice.Update()
        actual = pixels(reslice.GetOutput())[..., 0].ravel()[valid]
        if not np.array_equal(actual, values[locations]):
            mismatch = np.flatnonzero(actual != values[locations])
            raise AssertionError('Displayed pixel mismatch: ' + str(dict(
                view=node.GetName(), layer=layer.GetVolumeNode().GetName(), count=len(mismatch),
                interpolation=reslice.GetInterpolationModeAsString(),
                samples=[(indices[:, valid][:, index].tolist(), int(actual[index]), int(values[locations][index]))
                         for index in mismatch[:8]])))
    mapped = pixels(logic.GetLabelLayer().GetImageData()).reshape(-1, 4)[valid]
    assert np.array_equal(mapped[:, 3] > 0, parent[locations] > 0), 'Stale label overlay alpha'
    connection = logic.GetImageDataConnection()
    connection.GetProducer().Update()
    composite = pixels(connection.GetProducer().GetOutputDataObject(connection.GetIndex()))
    return hashlib.sha256(composite.tobytes()).hexdigest(), int(valid.sum())


def check_views():
    layout = slicer.app.layoutManager()
    assert layout is not None, 'Display smoke requires a GUI under Xvfb'
    records = []
    for cycle in range(2):
        slicer.mrmlScene.Clear(0)
        assert slicer.util.loadScene('/home/user/workspace/input/start.mrb')
        volume = slicer.util.getNode('Cell FIB-SEM')
        landmark = slicer.util.getNode('ParentERLumen')
        raw = slicer.util.arrayFromVolume(volume).copy()
        parent = slicer.util.arrayFromVolume(landmark).copy()
        display = volume.GetDisplayNode()
        display.SetInterpolate(False)
        display.SetAutoWindowLevel(False)
        display.SetWindowLevel(255, 127.5)
        slicer.util.setSliceViewerLayers(background=volume, label=landmark, labelOpacity=.5)
        layout.setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView if cycle == 0 else slicer.vtkMRMLLayoutNode.SlicerLayoutOneUpRedSliceView)
        layout.setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView)
        slicer.util.resetSliceViews()
        settle()
        for name, axis in (('Red', 2), ('Yellow', 0), ('Green', 1)):
            center = raw.shape[2 - axis] // 2
            widget = layout.sliceWidget(name)
            logic = widget.sliceLogic()
            node = logic.GetSliceNode()
            step = volume.GetSpacing()[axis]
            direction = node.GetSliceToRAS().GetElement(axis, 2)
            slider = widget.sliceController().sliceOffsetSlider()
            assert slider.decimals >= 9
            assert abs(slider.singleStep - step) < 1e-12
            logic.SetSliceOffset(center * step * direction)
            settle()
            slider.value = (center + 1) * step * direction
            settle()
            assert abs(logic.GetSliceOffset() - (center + 1) * step * direction) < 1e-12
            hashes = []
            for offset in (0, 1, 2, -1, 15):
                logic.SetSliceOffset((center + offset) * step * direction)
                settle()
                digest, count = check_frame(logic, raw, parent)
                hashes.append(digest)
                records.append(dict(cycle=cycle, view=name, slice=center + offset, checked_pixels=count, digest=digest))
            assert len(set(hashes)) == len(hashes), 'Displayed composite did not follow slice changes'
            field = node.GetFieldOfView()
            node.SetFieldOfView(field[0] * .8, field[1] * .8, field[2])
            settle()
            digest, count = check_frame(logic, raw, parent)
            assert digest != hashes[-1], 'Displayed composite did not follow zoom'
            records.append(dict(cycle=cycle, view=name, zoom=.8, checked_pixels=count, digest=digest))
            field = node.GetFieldOfView()
            node.SetFieldOfView(field[0] * 32, field[1] * 32, field[2])
            settle()
            logic.SetSliceOffset((center + 3) * step * direction)
            settle()
            cached = np.linalg.inv(slicer.util.arrayFromVTKMatrix(node.GetSliceToRAS())) @ slicer.util.arrayFromVTKMatrix(node.GetXYToRAS())
            assert np.allclose(np.diag(cached)[:3], np.array(node.GetFieldOfView()) / node.GetDimensions(), rtol=0, atol=1e-15)
            assert abs(cached[2, 3]) < 1e-15, 'Stale slice translation after zooming out'
            records.append(dict(cycle=cycle, view=name, zoom=25.6, matrix_check=True))
        assert np.array_equal(slicer.util.arrayFromVolume(volume), raw)
        assert np.array_equal(slicer.util.arrayFromVolume(landmark), parent)
        assert np.allclose(volume.GetSpacing(), [4e-6, 4e-6, 5.24e-6], rtol=0, atol=1e-15)
        assert volume.GetOrigin() == (0.0, 0.0, 0.0)
    return records

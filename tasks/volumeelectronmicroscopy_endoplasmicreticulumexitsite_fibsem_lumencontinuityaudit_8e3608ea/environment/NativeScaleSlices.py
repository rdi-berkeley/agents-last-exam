import qt
import slicer
import vtk
from slicer.ScriptedLoadableModule import ScriptedLoadableModule


class NativeScaleSlices(ScriptedLoadableModule):
    def __init__(self, parent):
        super().__init__(parent)
        parent.title = 'Native-scale slice display'
        parent.categories = ['Utilities']
        parent.hidden = True
        self.refresh = NativeScaleSliceRefresh()
        slicer.app.connect('startupCompleted()', self.refresh.start)
        slicer.app.connect('aboutToQuit()', self.refresh.stop)


class NativeScaleSliceRefresh:
    def __init__(self):
        self.timer = qt.QTimer()
        self.timer.setInterval(20)
        self.timer.connect('timeout()', self.update)
        self.updating = False

    def start(self):
        self.timer.start()
        self.update()

    def stop(self):
        self.timer.stop()

    @staticmethod
    def copy_if_changed(target, expected):
        if all(target.GetElement(row, column) == expected.GetElement(row, column)
               for row in range(4) for column in range(4)):
            return False
        target.DeepCopy(expected)
        return True

    def update(self):
        if self.updating or slicer.mrmlScene.IsBatchProcessing():
            return
        native_scale = any(volume.GetImageData() is not None and 0 < min(volume.GetSpacing()) < 1e-4
                           for volume in slicer.util.getNodesByClass('vtkMRMLVolumeNode'))
        if not native_scale:
            return
        self.updating = True
        try:
            for node in slicer.util.getNodesByClass('vtkMRMLSliceNode'):
                if min(node.GetDimensions()) <= 0:
                    continue
                selection = slicer.app.applicationLogic().GetSelectionNode()
                unit = slicer.mrmlScene.GetNodeByID(selection.GetUnitNodeID('length'))
                if unit and unit.GetDisplayCoefficient() == 1 and unit.GetPrecision() < 9:
                    unit.SetPrecision(9)
                xy = vtk.vtkMatrix4x4()
                dimensions = node.GetDimensions()
                field = node.GetFieldOfView()
                origin = node.GetXYZOrigin()
                if min(dimensions) > 0:
                    for axis in range(3):
                        xy.SetElement(axis, axis, field[axis] / dimensions[axis])
                        xy.SetElement(axis, 3, -field[axis] / 2 + origin[axis])
                    xy.SetElement(2, 3, 0)
                uvw = vtk.vtkMatrix4x4()
                dimensions = node.GetUVWDimensions()
                field = node.GetUVWExtents()
                origin = node.GetUVWOrigin()
                if min(dimensions) > 0:
                    for axis in range(2):
                        uvw.SetElement(axis, axis, field[axis] / dimensions[axis])
                        uvw.SetElement(axis, 3, -field[axis] / 2 + origin[axis])
                xy_ras = vtk.vtkMatrix4x4()
                uvw_ras = vtk.vtkMatrix4x4()
                vtk.vtkMatrix4x4.Multiply4x4(node.GetSliceToRAS(), xy, xy_ras)
                vtk.vtkMatrix4x4.Multiply4x4(node.GetSliceToRAS(), uvw, uvw_ras)
                changed = self.copy_if_changed(node.GetXYToSlice(), xy)
                changed = self.copy_if_changed(node.GetXYToRAS(), xy_ras) or changed
                changed = self.copy_if_changed(node.GetUVWToSlice(), uvw) or changed
                changed = self.copy_if_changed(node.GetUVWToRAS(), uvw_ras) or changed
                if changed:
                    node.Modified()
        finally:
            self.updating = False

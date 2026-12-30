import os
import sys
import traceback

try:
    import numpy
    import scipy
    import SimpleITK
    import slicer
    import vtk

    assert slicer.app.applicationVersion == '5.12.4'
    assert str(slicer.app.repositoryRevision) == '4e21c19'
    assert '.'.join(map(str, sys.version_info[:3])) == '3.12.10'
    assert os.getuid() != 0
    assert slicer.util.loadScene('/home/user/workspace/input/start.mrb')
    volume = slicer.util.getNode('Cell FIB-SEM')
    assert slicer.util.arrayFromVolume(volume).shape == (100, 200, 200)
    sys.path.insert(0, '/opt')
    from smoke_views import check_views
    checks = check_views()
    assert len(checks) == 42
    print('Native-scale display checks passed:', len(checks), flush=True)
    print('Slicer runtime smoke check passed', flush=True)
except Exception:
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)

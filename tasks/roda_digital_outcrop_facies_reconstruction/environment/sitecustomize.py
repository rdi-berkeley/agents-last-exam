from importlib.machinery import PathFinder
import sys

specification = PathFinder.find_spec('matplotlib', sys.path)
if specification and specification.origin and specification.origin.startswith('/opt/paraview/'):
    import mpl_toolkits
    selected = '/opt/paraview/lib/python3.10/site-packages/mpl_toolkits'
    mpl_toolkits.__path__ = [selected] + [path for path in mpl_toolkits.__path__ if path != selected]

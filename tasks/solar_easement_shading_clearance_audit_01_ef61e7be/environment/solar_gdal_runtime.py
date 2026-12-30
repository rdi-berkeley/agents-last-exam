from pathlib import Path
import sys

from osgeo import gdal, osr


prefix = Path(sys.prefix)
gdal.SetConfigOption("GDAL_DATA", str(prefix / "share/gdal"))
osr.SetPROJSearchPaths([str(prefix / "share/proj")])

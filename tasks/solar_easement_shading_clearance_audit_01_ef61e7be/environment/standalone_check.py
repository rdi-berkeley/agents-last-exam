import json
import os

from osgeo import gdal, osr


gdal.UseExceptions()
osr.UseExceptions()
assert os.getuid() != 0
assert int(gdal.VersionInfo()) >= 3080000
geographic = osr.SpatialReference()
projected = osr.SpatialReference()
assert geographic.ImportFromEPSG(4326) == 0
assert projected.ImportFromEPSG(32613) == 0
assert geographic.Validate() == 0 and projected.Validate() == 0
geographic.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
projected.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
forward = osr.CoordinateTransformation(geographic, projected)
easting, northing, height = forward.TransformPoint(-105, 40, 0)
assert abs(easting - 500000) < 0.001 and 4400000 < northing < 4500000
inverse = osr.CoordinateTransformation(projected, geographic)
longitude, latitude, height = inverse.TransformPoint(easting, northing, height)
assert abs(longitude + 105) < 1e-8 and abs(latitude - 40) < 1e-8
print(json.dumps({"standalone_gdal": gdal.VersionInfo(), "uid": os.getuid(), "proj_search_paths": osr.GetPROJSearchPaths(), "easting": easting, "northing": northing, "longitude": longitude, "latitude": latitude}), flush=True)

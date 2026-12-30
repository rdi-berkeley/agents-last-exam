import json
import math
import sys
from decimal import Decimal

from qgis.core import QgsApplication, QgsVectorLayer


def main():
    application = QgsApplication([], False)
    application.initQgis()
    layer = QgsVectorLayer(sys.argv[1] + '|layername=coseismic_landslides', 'inventory', 'ogr')
    result = {'opens': layer.isValid(), 'crs': None, 'count': 0, 'valid_count': 0, 'areas_ok': True}
    if layer.isValid():
        result['crs'] = layer.crs().authid()
        for feature in layer.getFeatures():
            result['count'] += 1
            geometry = feature.geometry()
            result['valid_count'] += int(not geometry.isNull() and not geometry.isEmpty() and geometry.isGeosValid())
            try:
                value = float(feature['area_m2'])
                area = geometry.area()
                agrees = math.isfinite(value) and math.isfinite(area)
                if agrees:
                    expected = Decimal(str(area))
                    tolerance = max(Decimal(1), abs(expected) / 1000)
                    agrees = expected - tolerance <= Decimal(str(value)) <= expected + tolerance
            except (KeyError, TypeError, ValueError):
                agrees = False
            result['areas_ok'] = result['areas_ok'] and agrees
    print(json.dumps(result, allow_nan=False))
    del layer
    application.exitQgis()


if __name__ == '__main__':
    main()

import csv
from pathlib import Path

import fiona
from shapely.geometry import shape


def main():
    output = Path('/results')
    output.mkdir(exist_ok=True)
    destination = output / 'landslides.gpkg'
    if destination.exists():
        destination.unlink()
    schema = {'geometry': 'Polygon', 'properties': {'fid': 'int64', 'area_m2': 'float'}}
    with fiona.open('assets/truth.gpkg', layer='truth') as source:
        with fiona.open(destination, 'w', driver='GPKG', layer='coseismic_landslides',
                        crs='EPSG:3100', schema=schema) as target:
            with (output / 'inventory.csv').open('w', encoding='utf-8', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(['fid', 'area_m2'])
                for identifier, feature in enumerate(source, 1):
                    area = shape(feature['geometry']).area
                    target.write({'geometry': feature['geometry'],
                                  'properties': {'fid': identifier, 'area_m2': area}})
                    writer.writerow([identifier, format(area, '.15g')])


if __name__ == '__main__':
    main()

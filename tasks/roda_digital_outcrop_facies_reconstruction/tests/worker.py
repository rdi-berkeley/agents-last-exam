import argparse
import json
from pathlib import Path
import time

import numpy as np

from common import CandidateError, read_manifest, site_spec
from geometry import project_labels, read_geometry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=('content', 'native', 'smoke'), required=True)
    parser.add_argument('--root', type=Path, default=Path('/workspace/output'))
    parser.add_argument('--input', type=Path, default=Path('/workspace/input'))
    parser.add_argument('--site')
    parser.add_argument('--work', type=Path, required=True)
    options = parser.parse_args()
    started = time.monotonic()
    if options.mode == 'smoke':
        import paraview.simple as simple
        source = simple.Sphere()
        view = simple.CreateView('RenderView')
        simple.Show(source, view)
        simple.Render(view)
        simple.SaveScreenshot(str(options.work / 'smoke.png'), view, ImageResolution=[400, 400])
        result = {'environment': 'ready', 'paraview_version': str(simple.GetParaViewVersion()),
                  'numpy_version': np.__version__}
    else:
        try:
            specification = site_spec(read_manifest(options.root), options.site)
            if options.mode == 'content':
                data, points, values, association = read_geometry(options.root, specification)
                with np.load(options.input / (options.site + '_geometry_queries.npz'), allow_pickle=False) as archive:
                    queries = archive['query']
                prediction, distance = project_labels(data, points, values, association, queries)
                np.savez_compressed(options.work / 'prediction.npz', prediction=prediction, distance=distance)
                result = {'valid': True, 'points': len(points), 'cells': data.GetNumberOfCells(),
                          'association': association, 'queries': len(queries),
                          'supported_fraction': float(np.mean(distance <= 1))}
            else:
                from native import inspect_native
                dimensions = json.loads((options.work / 'dimensions.json').read_text())
                result = inspect_native(options.root.resolve(), specification, options.work,
                                        options.input.resolve(), dimensions)
        except CandidateError as error:
            result = {'valid': False, 'scene': False, 'candidate_error': str(error)}
    result['seconds'] = time.monotonic() - started
    (options.work / 'receipt.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()

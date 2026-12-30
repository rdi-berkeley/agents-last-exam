import os


OUTPUT_FILES = frozenset(('reconciled_airspace_audit.gpkg', 'zone_obstruction_audit.csv'))


def output_inventory_errors(output):
    try:
        entries = os.scandir(output)
    except FileNotFoundError:
        return ['Output directory is missing']
    except NotADirectoryError:
        return ['Output path is not a directory']
    observed = set()
    with entries:
        for entry in entries:
            if entry.name not in OUTPUT_FILES:
                return ['Output directory contains entries beyond the two required deliverables']
            observed.add(entry.name)
    missing = sorted(OUTPUT_FILES - observed)
    return ['Output directory is missing required entries: ' + ', '.join(missing)] if missing else []

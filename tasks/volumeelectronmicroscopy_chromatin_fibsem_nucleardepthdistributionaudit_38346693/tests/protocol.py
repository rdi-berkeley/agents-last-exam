CHECKS = ('nifti', 'seg_nrrd', 'scene_loaded', 'mrb_scene', 'mrb_table', 'embedded_radial_profile')


def validate_native_report(report):
    def expect(condition, description):
        if not condition:
            raise RuntimeError('Invalid internal native report: ' + description)

    expect(type(report) is dict, 'expected object')
    expect(set(report) == {'schema_version', 'healthy', 'errors', 'software', *CHECKS}, 'field set')
    expect(type(report['schema_version']) is int and report['schema_version'] == 1, 'schema version')
    expect(report['healthy'] is True, 'native inspection did not complete')
    expect(all(type(report[name]) is bool for name in CHECKS), 'non-boolean verdict')
    software = report['software']
    expect(type(software) is dict and set(software) == {'version', 'revision'}, 'software fields')
    expect(all(type(value) is str and value.strip() for value in software.values()), 'software values')
    errors = report['errors']
    expect(type(errors) is dict, 'error object')
    expect(set(errors) == {name for name in CHECKS if not report[name]}, 'missing or inconsistent rejection reasons')
    expect(all(type(value) is str and value.strip() for value in errors.values()), 'rejection reasons')
    expect(report['scene_loaded'] or not any(report[name] for name in ('mrb_scene', 'mrb_table', 'embedded_radial_profile')),
           'scene-dependent result without a loaded scene')
    return report

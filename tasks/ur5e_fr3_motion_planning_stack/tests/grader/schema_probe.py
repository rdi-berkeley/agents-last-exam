import json
import sys

import jsonschema

from benchmark_checks import finite_tree
from common import CandidateFailure


def validate_candidate(candidate_path, schema_path):
    with open(schema_path) as handle:
        schema = json.load(handle)
    jsonschema.validators.validator_for(schema).check_schema(schema)
    try:
        with open(candidate_path) as handle:
            candidate = json.load(handle)
        finite_tree(candidate)
        jsonschema.validate(candidate, schema)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, json.JSONDecodeError,
            UnicodeDecodeError, jsonschema.ValidationError, CandidateFailure) as error:
        return {'valid': False, 'detail': str(error)[:300]}
    return {'valid': True, 'detail': 'schema-valid'}


if __name__ == '__main__':
    print(json.dumps(validate_candidate(*sys.argv[1:])))

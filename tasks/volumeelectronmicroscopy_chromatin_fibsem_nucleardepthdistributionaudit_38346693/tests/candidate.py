import csv
from functools import wraps
import itertools
from pathlib import Path


class CandidateInvalid(Exception):
    pass


def require(condition, message='Candidate content does not satisfy the output contract'):
    if not condition:
        raise CandidateInvalid(message)


def content_errors(*exceptions):
    def decorate(action):
        @wraps(action)
        def wrapped(*args, **kwargs):
            try:
                return action(*args, **kwargs)
            except exceptions as error:
                raise CandidateInvalid(f'{type(error).__name__}: {error}') from error
        return wrapped
    return decorate


def candidate_result(action):
    try:
        result = action()
    except CandidateInvalid as error:
        return False, str(error)[:2000] or type(error).__name__
    if type(result) is not bool:
        raise RuntimeError('Candidate check returned a non-boolean result')
    return result, ''


@content_errors(UnicodeDecodeError, csv.Error)
def read_csv(path, row_limit):
    with Path(path).open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream)
        rows = list(itertools.islice(reader, row_limit))
        return tuple(reader.fieldnames or ()), rows

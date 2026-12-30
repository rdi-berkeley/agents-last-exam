from contextlib import contextmanager
import zlib


class CandidateError(Exception):
    """A demonstrated defect in the submitted content, not an inspection failure."""


def require(condition, message):
    if not condition:
        raise CandidateError(message)


@contextmanager
def content_errors(description, *error_types):
    try:
        yield
    except error_types as error:
        raise CandidateError(f'{description}: {error}') from error


@contextmanager
def compressed_content(description, *error_types):
    with content_errors(description, *error_types):
        try:
            yield
        except zlib.error as error:
            if str(error).startswith('Error -3 '):
                raise CandidateError(f'{description}: {error}') from error
            raise


def candidate_check(action):
    try:
        return bool(action()), ''
    except CandidateError as error:
        return False, f'{type(error).__name__}: {error}'[:1500]


def record_candidate_operation(result, name, operation):
    passed, diagnostic = candidate_check(operation)
    result[name] = passed
    if diagnostic:
        result['errors'][name] = diagnostic

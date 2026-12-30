from dataclasses import dataclass
import re

from .common import num
from .dictionaries import tokens


@dataclass
class UniformList:
    count: int
    value: object


class LiteralReader:
    def __init__(self, text):
        self.stream = tokens(text or '')
        self.index = 0

    def peek(self):
        return self.stream[self.index] if self.index < len(self.stream) else (None, False)

    def take(self, expected=None):
        value, quoted = self.peek()
        if value is None or expected is not None and (quoted or value != expected):
            raise ValueError('incomplete or invalid OpenFOAM literal')
        self.index += 1
        return value, quoted

    def dictionary(self, enclosed=False, expected=None):
        result = {}
        if enclosed:
            self.take('{')
        while self.peek()[0] is not None and self.peek() != ('}', False):
            if self.peek() == (';', False):
                self.take(';')
                continue
            key, quoted = self.take()
            if not quoted and (key in '{}();' or key.startswith(('$', '#'))):
                raise ValueError('unresolved dictionary entry')
            nested = self.peek() == ('{', False)
            result[key] = self.value(expected.get(key) if isinstance(expected, dict) else None)
            if self.peek() == (';', False):
                self.take(';')
            elif not nested:
                raise ValueError('missing entry terminator')
        if enclosed:
            self.take('}')
        return result

    def sequence(self, expected=None):
        self.take('(')
        result = []
        while self.peek() != (')', False):
            element = expected[len(result)] if isinstance(expected, (list, tuple)) and len(result) < len(expected) else None
            result.append(self.value(element))
        self.take(')')
        return result

    def value(self, expected=None):
        value, quoted = self.peek()
        if not quoted and value == '{':
            return self.dictionary(enclosed=True, expected=expected)
        if not quoted and value == '(':
            return self.sequence(expected)
        value, quoted = self.take()
        if quoted:
            return value
        if value in '{}();' or value.startswith(('$', '#')):
            raise ValueError('unresolved or invalid literal')
        if re.fullmatch(r'List<.+>', value):
            result = self.value(expected)
            if not isinstance(result, (list, UniformList)):
                raise ValueError('invalid typed list')
            return result
        counted = expected is None or isinstance(expected, (list, tuple)) or isinstance(expected, str) and num(expected) is None
        if re.fullmatch(r'\+?\d+', value) and self.peek() in (('(', False), ('{', False)) and counted:
            count = int(value)
            if self.peek() == ('(', False):
                result = self.sequence(expected)
                if len(result) != count:
                    raise ValueError('list count disagrees with its contents')
                return result
            self.take('{')
            element = expected[0] if isinstance(expected, (list, tuple)) and expected else None
            result = UniformList(count, self.value(element))
            self.take('}')
            return result
        number = num(value)
        return number if number is not None else value


def dictionary_values(text, expected=None):
    reader = LiteralReader(text)
    result = reader.dictionary(enclosed=reader.peek() == ('{', False), expected=expected)
    if reader.peek() == (';', False):
        reader.take(';')
    if reader.peek()[0] is not None:
        raise ValueError('trailing dictionary tokens')
    return result


def switch_value(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        value = value.lower()
        if value in ('true', 'yes', 'on', 'any', 't', 'y', '1'):
            return True
        if value in ('false', 'no', 'off', 'none', 'f', 'n', '0'):
            return False
    elif isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    return None


def numerical_equivalent(actual, expected):
    from .structured_evidence import equivalent

    if isinstance(expected, str) and isinstance(actual, (dict, list, UniformList)):
        try:
            expected = dictionary_values('value ' + expected + ';')['value']
        except (ValueError, KeyError, RecursionError):
            return False
    if isinstance(expected, UniformList):
        if isinstance(actual, UniformList):
            return actual.count == expected.count and (not expected.count or numerical_equivalent(actual.value, expected.value))
        return isinstance(actual, (list, tuple)) and len(actual) == expected.count and all(
            numerical_equivalent(value, expected.value) for value in actual)
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and numerical_equivalent(actual[key], value) for key, value in expected.items())
    if isinstance(expected, (list, tuple)):
        if isinstance(actual, UniformList):
            return actual.count == len(expected) and all(numerical_equivalent(actual.value, value) for value in expected)
        return isinstance(actual, (list, tuple)) and len(actual) == len(expected) and all(
            numerical_equivalent(left, right) for left, right in zip(actual, expected))
    if any(isinstance(value, bool) or isinstance(value, str) and num(value) is None and switch_value(value) is not None
           for value in (actual, expected)):
        return switch_value(actual) is switch_value(expected)
    return equivalent(actual, expected)

import ast
import math
import operator
import re


REFERENCE = re.compile(r'\$(?:<(scalar|label|vector)>)?(?:\{([^{}]+)\}|([!A-Za-z_][A-Za-z_0-9/]*|(?:\.\./)+[A-Za-z_][A-Za-z_0-9/]*))')
NUMBER = re.compile(r'[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?\Z')
FUNCTIONS = {name: getattr(math, name) for name in
             ('sqrt', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'atan2',
              'sinh', 'cosh', 'tanh', 'exp', 'log', 'log10', 'pow', 'fabs')}
FUNCTIONS.update({'abs': abs, 'min': min, 'max': max, 'sqr': lambda value: value * value,
                  'scalar': float, 'label': int, 'int': int, 'double': float,
                  'floor': lambda value: float(math.floor(value)),
                  'ceil': lambda value: float(math.ceil(value)),
                  'degToRad': math.radians, 'radToDeg': math.degrees})
QUALIFIED_FUNCTIONS = {
    'Foam': set(FUNCTIONS).difference(('int', 'double')) | {'vector', 'point', 'mag', 'magSqr'},
    'std': set(FUNCTIONS).difference(('sqr', 'scalar', 'label', 'int', 'double', 'degToRad', 'radToDeg')),
}


class QuotedToken(str):
    pass


class NativeInteger(int):
    def __new__(cls, value, bits, unsigned=False, rank=None):
        if unsigned:
            value %= 2 ** bits
        elif not -(2 ** (bits - 1)) <= value < 2 ** (bits - 1):
            raise ValueError('integer calculation overflow')
        result = super().__new__(cls, value)
        result.bits = bits
        result.unsigned = unsigned
        result.rank = rank if rank is not None else (1 if bits == 32 else 2)
        result.kind = ('uint' if unsigned else 'int', bits, result.rank)
        return result


INTEGER_SUFFIX = r'(?:[uU](?:ll|LL|[lL])?|(?:ll|LL|[lL])[uU]?)?'
INTEGER_DIGITS = r'(?:0[xX][0-9a-fA-F](?:\x27?[0-9a-fA-F])*|0[bB][01](?:\x27?[01])*|[0-9](?:\x27?[0-9])*)'
INTEGER_LITERAL = re.compile('(' + INTEGER_DIGITS + ')(' + INTEGER_SUFFIX + r')\Z')
FLOAT_LITERAL = r'(?:[0-9]+\.[0-9]*(?:[eE][+-]?[0-9]+)?|\.[0-9]+(?:[eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+)'


def numeric_literal(token):
    match = INTEGER_LITERAL.fullmatch(token)
    if match is None:
        return float(token)
    digits, suffix = match.groups()
    digits, suffix = digits.replace("'", ''), suffix.lower()
    base = 16 if digits.startswith(('0x', '0X')) else 2 if digits.startswith(('0b', '0B')) else 8 if digits.startswith('0') else 10
    value = int(digits, base)
    minimum_rank = 3 if 'll' in suffix else 2 if 'l' in suffix else 1
    signs = (True,) if 'u' in suffix else (False,) if base == 10 else (False, True)
    for rank in range(minimum_rank, 4):
        bits = 32 if rank == 1 else 64
        for unsigned in signs:
            if value < 2 ** (bits if unsigned else bits - 1):
                return NativeInteger(value, bits, unsigned, rank)
    raise ValueError('integer literal is out of range')


class NumericParser:
    token = re.compile(r'\s*(?:(' + FLOAT_LITERAL + '|' + INTEGER_DIGITS + INTEGER_SUFFIX + r')|([A-Za-z_]\w*)|(&&|\|\||==|!=|<=|>=|<<|>>|[()+*/%<>&|^!~?:,\-]))')
    binary = {
        '||': (1, ast.Or), '&&': (2, ast.And), '|': (3, ast.BitOr),
        '^': (4, ast.BitXor), '&': (5, ast.BitAnd),
        '==': (6, ast.Eq), '!=': (6, ast.NotEq),
        '<': (7, ast.Lt), '<=': (7, ast.LtE), '>': (7, ast.Gt), '>=': (7, ast.GtE),
        '<<': (8, ast.LShift), '>>': (8, ast.RShift),
        '+': (9, ast.Add), '-': (9, ast.Sub),
        '*': (10, ast.Mult), '/': (10, ast.Div), '%': (10, ast.Mod),
    }
    aliases = {'and': '&&', 'or': '||', 'not': '!', 'bitand': '&',
               'bitor': '|', 'xor': '^', 'compl': '~', 'not_eq': '!='}

    def __init__(self, expression):
        self.tokens = []
        position = 0
        expression = expression.strip()
        while position < len(expression):
            match = self.token.match(expression, position)
            if not match:
                raise ValueError('not a C++ numeric expression')
            number, name, punctuation = match.groups()
            self.tokens.append((number, self.aliases.get(name, name) if name else punctuation))
            position = match.end()
        if len(self.tokens) > 512:
            raise ValueError('calculation is too complex')
        self.position = 0

    def peek(self):
        return self.tokens[self.position][1] if self.position < len(self.tokens) else None

    def take(self, token):
        if self.peek() != token:
            raise ValueError('incomplete C++ numeric expression')
        self.position += 1

    def expression(self, minimum=0):
        if self.position >= len(self.tokens):
            raise ValueError('missing numeric operand')
        number, token = self.tokens[self.position]
        self.position += 1
        if number is not None:
            left = ast.Constant(value=numeric_literal(number))
        elif token in ('+', '-', '!', '~'):
            operation = {'+': ast.UAdd, '-': ast.USub, '!': ast.Not, '~': ast.Invert}[token]
            left = ast.UnaryOp(op=operation(), operand=self.expression(11))
        elif token == '(':
            left = self.expression()
            self.take(')')
        elif re.fullmatch(r'[A-Za-z_]\w*', token):
            left = ast.Name(id=token)
            if self.peek() == '(':
                self.take('(')
                arguments = []
                if self.peek() != ')':
                    arguments.append(self.expression())
                    while self.peek() == ',':
                        self.take(',')
                        arguments.append(self.expression())
                self.take(')')
                left = ast.Call(func=left, args=arguments, keywords=[])
        else:
            raise ValueError('invalid numeric operand')
        while self.peek() in self.binary:
            precedence, operation = self.binary[self.peek()]
            if precedence < minimum:
                break
            self.position += 1
            right = self.expression(precedence + 1)
            if issubclass(operation, ast.cmpop):
                left = ast.Compare(left=left, ops=[operation()], comparators=[right])
            elif issubclass(operation, ast.boolop):
                left = ast.BoolOp(op=operation(), values=[left, right])
            else:
                left = ast.BinOp(left=left, op=operation(), right=right)
        if minimum == 0 and self.peek() == '?':
            self.take('?')
            selected = self.expression()
            self.take(':')
            alternative = self.expression()
            left = ast.IfExp(test=left, body=selected, orelse=alternative)
        return left

    def parse(self):
        result = self.expression()
        if self.position != len(self.tokens) or sum(1 for node in ast.walk(result)) > 512:
            raise ValueError('unsupported or excessive calculation')
        return result


def numeric_reference(entries, name, kind='scalar'):
    scopes = [{}]
    pending = [[]]
    dictionaries = []
    parentheses = 0
    input_mode = 'merge'

    def merge(previous, incoming):
        combined = dict(previous)
        for key, value in incoming.items():
            existing = combined.get(key)
            combined[key] = merge(existing, value) if isinstance(existing, dict) and isinstance(value, dict) else value
        return combined

    def lookup(reference, seen=frozenset()):
        if reference in seen:
            raise ValueError('cyclic numeric reference')
        available = scopes[:]
        if reference.startswith('!'):
            available, reference = scopes[:1], reference[1:]
        while reference.startswith('../'):
            available = available[:-1]
            reference = reference[3:]
        parts = reference.split('/')
        if not available or not all(re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', part) for part in parts):
            raise ValueError('external or unsupported numeric reference')
        for scope in reversed(available):
            if parts[0] not in scope:
                continue
            value = scope[parts[0]]
            for part in parts[1:]:
                if not isinstance(value, dict) or part not in value:
                    raise ValueError('unresolved numeric reference')
                value = value[part]
            if isinstance(value, list) and len(value) == 1 and not isinstance(value[0], QuotedToken) and value[0].startswith('$'):
                return lookup(value[0][1:].strip('{}'), seen | {reference})
            return value
        raise ValueError('unresolved numeric reference')

    def context_tokens():
        nonlocal input_mode
        conditions = []
        active = True
        index = 0

        def condition_value(entry):
            value, quoted = entry
            if not quoted and value.startswith('$'):
                value = lookup(value[1:].strip('{}'))
                if not isinstance(value, list) or len(value) != 1:
                    raise ValueError('condition is not a primitive value')
                value = value[0]
                quoted = isinstance(value, QuotedToken)
            return value, quoted

        def condition(arguments):
            values = [condition_value(argument) for argument in arguments]
            if len(values) == 2:
                numeric = [not quoted and bool(NUMBER.fullmatch(value)) for value, quoted in values]
                if all(numeric):
                    return float(values[0][0]) == float(values[1][0])
                if any(numeric):
                    return False
                return values[0][0] == values[1][0]
            if values[0][0] in ('true', 'yes', 'on', '1'):
                return True
            if values[0][0] in ('false', 'no', 'off', '0'):
                return False
            raise ValueError('unsupported dictionary condition')

        while index < len(entries):
            value, quoted = entries[index]
            index += 1
            if not quoted and value in ('#if', '#ifeq', '#elif'):
                count = 2 if value == '#ifeq' else 1
                arguments = entries[index:index + count]
                index += count
                if len(arguments) != count:
                    raise ValueError('incomplete dictionary condition')
                if value == '#elif':
                    if not conditions:
                        raise ValueError('unmatched dictionary condition')
                    parent, matched = conditions[-1]
                    active = parent and not matched and condition(arguments)
                    conditions[-1] = (parent, matched or active)
                else:
                    parent = active
                    active = parent and condition(arguments)
                    conditions.append((parent, active))
            elif not quoted and value == '#else':
                if not conditions:
                    raise ValueError('unmatched dictionary condition')
                parent, matched = conditions[-1]
                active = parent and not matched
                conditions[-1] = (parent, True)
            elif not quoted and value == '#endif':
                if not conditions:
                    raise ValueError('unmatched dictionary condition')
                active = conditions.pop()[0]
            elif active and not quoted and value in ('#inputMode', '#remove'):
                if index == len(entries):
                    raise ValueError('missing dictionary directive argument')
                argument = entries[index][0]
                index += 1
                if value == '#inputMode':
                    if argument not in ('merge', 'default', 'overwrite', 'protect', 'warn', 'error'):
                        raise ValueError('unsupported dictionary input mode')
                    input_mode = 'merge' if argument == 'default' else argument
                else:
                    try:
                        pattern = re.compile(argument)
                    except re.error as error:
                        raise ValueError('invalid dictionary removal pattern') from error
                    for key in list(scopes[-1]):
                        if pattern.fullmatch(key):
                            del scopes[-1][key]
            elif active:
                if not quoted and value.startswith('#'):
                    raise ValueError('unsupported numeric reference context')
                yield value, quoted

    for token, quoted in context_tokens():
        if quoted:
            token = QuotedToken(token)
        if not quoted and token == '(':
            parentheses += 1
        elif not quoted and token == ')':
            parentheses -= 1
        if not quoted and token == '{' and parentheses == 0:
            child = {}
            key = None
            if len(pending[-1]) == 1:
                key = pending[-1][0]
                previous = scopes[-1].get(key)
                if input_mode in ('error', 'warn') and previous is not None:
                    raise ValueError('duplicate entry stops native dictionary reading')
            dictionaries.append((key, input_mode))
            pending[-1] = []
            scopes.append(child)
            pending.append([])
        elif not quoted and token == '}' and parentheses == 0:
            if len(scopes) > 1:
                child = scopes.pop()
                pending.pop()
                key, mode = dictionaries.pop()
                previous = scopes[-1].get(key)
                if key is not None and (mode not in ('protect', 'warn') or previous is None):
                    scopes[-1][key] = merge(previous, child) if mode == 'merge' and isinstance(previous, dict) else child
        elif not quoted and token == ';' and parentheses == 0:
            statement = pending[-1]
            if len(statement) >= 2:
                value = statement[1:]
                if len(value) == 1 and not isinstance(value[0], QuotedToken) and value[0].startswith('$'):
                    try:
                        value = lookup(value[0][1:].strip('{}'))
                    except ValueError:
                        pass
                key = statement[0]
                if input_mode in ('error', 'warn') and key in scopes[-1]:
                    raise ValueError('duplicate entry stops native dictionary reading')
                if input_mode not in ('protect', 'warn') or key not in scopes[-1]:
                    scopes[-1][key] = value
            elif len(statement) == 1 and statement[0].startswith('$'):
                value = lookup(statement[0][1:].strip('{}'))
                if isinstance(value, dict):
                    scopes[-1].update(value)
            pending[-1] = []
        else:
            pending[-1].append(token)
    value = lookup(name)
    if not isinstance(value, list):
        raise ValueError('numeric reference is not a primitive entry')
    if kind == 'vector':
        if len(value) != 5 or value[0] != '(' or value[-1] != ')' or any(isinstance(part, QuotedToken) for part in value):
            raise ValueError('numeric reference is not a vector')
        return tuple(float(component) for component in value[1:-1])
    if len(value) != 1 or isinstance(value[0], QuotedToken) or not NUMBER.fullmatch(value[0]):
        raise ValueError('numeric reference is not a scalar')
    result = float(value[0])
    if kind == 'label':
        if not re.fullmatch(r'[-+]?[0-9]+', value[0]):
            raise ValueError('noninteger label reference')
        return NativeInteger(int(value[0]), 32)
    return result


def calculate(expression, entries=()):
    if len(expression) > 16000 or '\\' in expression or '++' in expression or '--' in expression or re.search(r'\bcalc_', expression):
        raise ValueError('unsupported calculation string')
    references = {}

    def substitute(match):
        name = f'calc_reference_{len(references)}'
        references[name] = numeric_reference(entries, match[2] or match[3], match[1] or 'scalar')
        return name

    expression = REFERENCE.sub(substitute, expression)
    expression = re.sub(r'\b(?:Foam::)?constant::mathematical::pi\b', 'calc_pi', expression)
    qualified_functions = {}

    def qualify(match):
        namespace, function = match.groups()
        if function not in QUALIFIED_FUNCTIONS[namespace]:
            raise ValueError('unsupported qualified numeric function')
        name = f'calc_function_{len(qualified_functions)}'
        qualified_functions[name] = (namespace, function)
        return name

    expression = re.sub(r'\b(Foam|std)::([A-Za-z_][A-Za-z_0-9]*)', qualify, expression)
    tree = NumericParser(expression).parse()

    def finite(value):
        components = value if isinstance(value, tuple) else (value,)
        if not all(type(component) in (bool, int, float, NativeInteger) and math.isfinite(component) for component in components):
            raise ValueError('nonfinite or nonnumeric calculation')
        if any(type(component) is int and not -(2**63) <= component < 2**63 for component in components):
            raise ValueError('integer calculation overflow')
        return value

    scalar_type, vector_type, bool_type = ('float', 0), ('vector', 0), ('bool', 0)
    int_type = ('int', 32, 1)
    types = {}

    def common_type(left, right):
        if vector_type in (left, right):
            if left != right:
                raise ValueError('incompatible vector and scalar types')
            return vector_type
        if scalar_type in (left, right):
            return scalar_type
        left = int_type if left == bool_type else left
        right = int_type if right == bool_type else right
        if left[0] == right[0]:
            return max((left, right), key=lambda kind: kind[2])
        unsigned, signed = (left, right) if left[0] == 'uint' else (right, left)
        if unsigned[2] >= signed[2]:
            return unsigned
        if signed[1] > unsigned[1]:
            return signed
        return ('uint', signed[1], signed[2])

    def infer(node):
        if isinstance(node, (ast.Constant, ast.Name)):
            value = evaluate(node)
            if type(value) is bool:
                result = bool_type
            elif isinstance(value, NativeInteger):
                result = value.kind
            else:
                result = vector_type if isinstance(value, tuple) else scalar_type
        elif isinstance(node, ast.IfExp):
            condition, selected, alternative = infer(node.test), infer(node.body), infer(node.orelse)
            if condition == vector_type:
                raise ValueError('vector is not a condition')
            result = selected if selected == alternative else common_type(selected, alternative)
        elif isinstance(node, ast.BoolOp):
            if vector_type in [infer(value) for value in node.values]:
                raise ValueError('vector is not a logical operand')
            result = bool_type
        elif isinstance(node, ast.Compare):
            left, right = infer(node.left), infer(node.comparators[0])
            common_type(left, right)
            if left == vector_type and not isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
                raise ValueError('vector is not an ordered operand')
            result = bool_type
        elif isinstance(node, ast.UnaryOp):
            operand = infer(node.operand)
            if isinstance(node.op, ast.Not):
                if operand == vector_type:
                    raise ValueError('vector is not a logical operand')
                result = bool_type
            elif isinstance(node.op, ast.Invert):
                if operand[0] not in ('int', 'uint', 'bool'):
                    raise ValueError('bitwise operation requires integers')
                result = common_type(operand, operand)
            else:
                result = common_type(operand, operand)
        elif isinstance(node, ast.BinOp):
            left, right = infer(node.left), infer(node.right)
            if vector_type in (left, right):
                valid = (left == right and isinstance(node.op, (ast.Add, ast.Sub))) or (
                    left == vector_type and right != vector_type and isinstance(node.op, (ast.Mult, ast.Div))) or (
                    right == vector_type and left != vector_type and isinstance(node.op, ast.Mult))
                if not valid:
                    raise ValueError('unsupported vector operation')
                result = vector_type
            else:
                result = common_type(left, right)
                if isinstance(node.op, (ast.Mod, ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift)):
                    if result[0] not in ('int', 'uint'):
                        raise ValueError('operation requires integers')
                    if isinstance(node.op, (ast.LShift, ast.RShift)):
                        result = common_type(left, left)
        elif isinstance(node, ast.Call):
            namespace, function = qualified_functions.get(node.func.id, ('', node.func.id))
            arguments = [infer(argument) for argument in node.args]
            if function in ('vector', 'point') and len(arguments) == 3 and vector_type not in arguments:
                result = vector_type
            elif function in ('mag', 'magSqr') and arguments == [vector_type]:
                result = scalar_type
            elif function in FUNCTIONS and vector_type not in arguments:
                expected = 2 if function in ('min', 'max', 'pow', 'atan2') else 1
                if len(arguments) != expected:
                    raise ValueError('wrong numeric function arity')
                if namespace == 'std' and function in ('min', 'max') and arguments[0] != arguments[1]:
                    raise ValueError('std min/max require matching argument types')
                if namespace != 'std' and function in (
                        'sqrt', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
                        'sinh', 'cosh', 'tanh', 'exp', 'log', 'log10', 'sqr'):
                    if arguments[0] != scalar_type:
                        raise ValueError('ambiguous OpenFOAM scalar overload')
                if function in ('min', 'max'):
                    if namespace != 'std':
                        arguments = [int_type if kind == bool_type else kind for kind in arguments]
                        if any(len(kind) == 3 and kind[2] == 3 for kind in arguments) or (
                                any(kind[0] == 'uint' for kind in arguments) and
                                not all(kind[0] == 'uint' for kind in arguments)):
                            raise ValueError('ambiguous OpenFOAM min/max overload')
                    result = arguments[0] if arguments[0] == arguments[1] else common_type(*arguments)
                elif function in ('int', 'label'):
                    result = int_type
                elif function in ('abs', 'sqr'):
                    if function == 'abs' and namespace == 'Foam':
                        raise ValueError('abs is not a Foam function')
                    if function == 'abs' and namespace == 'std' and arguments[0][0] == 'uint':
                        raise ValueError('ambiguous unsigned abs overload')
                    result = int_type if function == 'abs' and not namespace else common_type(arguments[0], arguments[0])
                else:
                    result = scalar_type
            else:
                raise ValueError('not a side-effect-free numeric function')
        else:
            raise ValueError('not a side-effect-free numeric calculation')
        types[id(node)] = result
        return result

    def convert(value, kind):
        if kind == scalar_type:
            return finite(float(value))
        if kind[0] in ('int', 'uint'):
            if isinstance(value, int) and kind[0] == 'int':
                value = (value + 2 ** (kind[1] - 1)) % 2 ** kind[1] - 2 ** (kind[1] - 1)
            elif isinstance(value, float):
                value = int(value)
            return NativeInteger(value, kind[1], kind[0] == 'uint', kind[2])
        return value

    def integer_result(value, kind):
        return NativeInteger(value, kind[1], kind[0] == 'uint', kind[2])

    def evaluate(node):
        if isinstance(node, ast.Constant) and type(node.value) in (NativeInteger, float):
            return finite(node.value)
        if isinstance(node, ast.Name) and node.id in ('true', 'false'):
            return node.id == 'true'
        if isinstance(node, ast.Name) and node.id in references:
            return finite(references[node.id])
        if isinstance(node, ast.Name) and node.id == 'calc_pi':
            return math.pi
        if isinstance(node, ast.IfExp):
            selected = node.body if evaluate(node.test) else node.orelse
            return convert(evaluate(selected), types[id(node)])
        if isinstance(node, ast.BoolOp):
            left = bool(evaluate(node.values[0]))
            if isinstance(node.op, ast.And):
                return left and bool(evaluate(node.values[1]))
            return left or bool(evaluate(node.values[1]))
        if isinstance(node, ast.Compare):
            left, right = evaluate(node.left), evaluate(node.comparators[0])
            operation = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
                         ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}[type(node.ops[0])]
            kind = common_type(types[id(node.left)], types[id(node.comparators[0])])
            return operation(convert(left, kind), convert(right, kind))
        if isinstance(node, ast.UnaryOp):
            operand = evaluate(node.operand)
            if isinstance(node.op, ast.Not):
                return not operand
            if type(operand) is bool:
                operand = NativeInteger(int(operand), 32)
            if isinstance(node.op, ast.Invert):
                return integer_result(~operand, operand.kind)
            sign = -1 if isinstance(node.op, ast.USub) else 1
            if isinstance(operand, NativeInteger):
                return integer_result(sign * operand, operand.kind)
            return finite(tuple(sign * part for part in operand) if isinstance(operand, tuple) else sign * operand)
        if isinstance(node, ast.BinOp):
            left, right = evaluate(node.left), evaluate(node.right)
            if type(left) is bool:
                left = NativeInteger(int(left), 32)
            if type(right) is bool:
                right = NativeInteger(int(right), 32)
            operation = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                         ast.Div: operator.truediv, ast.Mod: operator.mod, ast.BitAnd: operator.and_,
                         ast.BitOr: operator.or_, ast.BitXor: operator.xor,
                         ast.LShift: operator.lshift, ast.RShift: operator.rshift}[type(node.op)]
            if isinstance(left, tuple) or isinstance(right, tuple):
                if isinstance(left, tuple) and isinstance(right, tuple) and isinstance(node.op, (ast.Add, ast.Sub)) and len(left) == len(right):
                    return finite(tuple(operation(first, second) for first, second in zip(left, right)))
                if isinstance(left, tuple) and not isinstance(right, tuple) and isinstance(node.op, (ast.Mult, ast.Div)):
                    return finite(tuple(operation(part, right) for part in left))
                if not isinstance(left, tuple) and isinstance(right, tuple) and isinstance(node.op, ast.Mult):
                    return finite(tuple(left * part for part in right))
                raise ValueError('unsupported vector operation')
            integers = isinstance(left, NativeInteger) and isinstance(right, NativeInteger)
            kind = types[id(node)]
            if isinstance(node.op, (ast.LShift, ast.RShift)):
                if not 0 <= right < left.bits:
                    raise ValueError('undefined shift count')
                result = operation(left, right)
                if isinstance(node.op, ast.LShift) and not left.unsigned:
                    if left < 0 or result >= 2**left.bits:
                        raise ValueError('undefined signed left shift')
                    if result >= 2**(left.bits - 1):
                        result -= 2**left.bits
                return integer_result(result, left.kind)
            if isinstance(node.op, ast.Mod) and not integers:
                raise ValueError('C++ remainder requires integers')
            left, right = convert(left, kind), convert(right, kind)
            if integers and isinstance(node.op, (ast.Div, ast.Mod)):
                quotient = (abs(left) // abs(right)) * (-1 if (left < 0) != (right < 0) else 1)
                integer_result(quotient, kind)
                return integer_result(quotient if isinstance(node.op, ast.Div) else left - quotient * right, kind)
            result = operation(left, right)
            return integer_result(result, kind) if integers else finite(result)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            arguments = [evaluate(argument) for argument in node.args]
            namespace, function = qualified_functions.get(node.func.id, ('', node.func.id))
            if function in ('vector', 'point') and len(arguments) == 3 and all(not isinstance(value, tuple) for value in arguments):
                return finite(tuple(float(value) for value in arguments))
            if function in ('mag', 'magSqr') and len(arguments) == 1 and isinstance(arguments[0], tuple):
                squared = sum(component * component for component in arguments[0])
                return finite(math.sqrt(squared) if function == 'mag' else squared)
            if function in FUNCTIONS and all(not isinstance(value, tuple) for value in arguments):
                expected = 2 if function in ('min', 'max', 'pow', 'atan2') else 1
                if len(arguments) != expected:
                    raise ValueError('wrong numeric function arity')
                kind = types[id(node)]
                if function in ('min', 'max'):
                    arguments = [convert(argument, kind) for argument in arguments]
                if function == 'abs' and not namespace:
                    arguments = [convert(arguments[0], int_type)]
                if function in ('int', 'label'):
                    return convert(arguments[0], int_type)
                result = FUNCTIONS[function](*arguments)
                if function in ('min', 'max') and any(type(argument) is float for argument in arguments):
                    result = float(result)
                if isinstance(result, int) and all(isinstance(argument, NativeInteger) for argument in arguments):
                    return integer_result(result, kind)
                return convert(finite(result), kind)
        raise ValueError('not a side-effect-free numeric calculation')

    result_type = infer(tree)
    if len(result_type) == 3 and result_type[2] == 3:
        raise ValueError('ambiguous OpenFOAM long long output overload')
    result = evaluate(tree)
    if isinstance(result, tuple):
        return '(' + ' '.join(format(value, '.17g') for value in result) + ')'
    if type(result) is bool:
        return 'true' if result else 'false'
    return str(int(result)) if isinstance(result, int) else format(result, '.17g')

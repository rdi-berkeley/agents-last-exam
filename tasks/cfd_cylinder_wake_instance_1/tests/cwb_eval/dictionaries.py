"""Inspect dictionary syntax without invoking OpenFOAM's executable directives."""
from __future__ import annotations

from contextlib import contextmanager
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .calculations import calculate


CORE_INPUTS = ("0/U", "0/p", "constant/physicalProperties", "system/blockMeshDict",
               "system/controlDict", "system/fvSchemes", "system/fvSolution")
OPTIONAL_INPUTS = ("system/functions",)
SAFE_LIB = re.compile(r"lib[A-Za-z0-9]+\.so\Z")
TRUSTED_ETC = Path("/opt/openfoam12/etc")
TYPE_KEYS = ("type", "functionObject", "redirectType", "uniformValue", "omega")
LIB_KEYS = ("libs", "functionObjectLibs", "motionSolverLibs", "solverLibs", "fvModelLibs", "fvConstraintLibs")
LEXER = re.compile(r'\s+|//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\$\{[^}]+\}[^\s{}();"]*|[{}();]|(?:(?!//|/\*)[^\s{}();"])+', re.DOTALL)


class UnsafeDictionary(ValueError):
    pass


def dictionary_text(path: Path) -> str:
    data = path.read_bytes()
    text = data.decode("utf-8", errors="surrogateescape")
    stream = iter_tokens(text)
    header = []
    if next(stream, None) == ("FoamFile", False) and next(stream, None) == ("{", False):
        depth = 1
        for value, quoted in stream:
            header.append((value, quoted))
            if not quoted:
                depth += int(value == "{") - int(value == "}")
            if depth == 0:
                break
    if any(key[0] == "format" and value[0] == "binary" for key, value in zip(header, header[1:])):
        from cwbench import foam
        result = subprocess.run(["foamDictionary", "-writePrecision", "17", path.name],
                                cwd=path.parent, env=foam.foam_env(), capture_output=True,
                                text=True, errors="surrogateescape", timeout=60)
        foam.check_runtime_exit(result.returncode, result.stdout + result.stderr)
        if result.returncode != 0:
            raise UnsafeDictionary("invalid binary dictionary")
        return result.stdout
    return text


def iter_tokens(text: str):
    for value, quoted, start, end in token_spans(text):
        yield value, quoted


def token_spans(text: str):
    position = 0
    while position < len(text):
        match = LEXER.match(text, position)
        if match is None:
            raise UnsafeDictionary("unterminated string")
        start = position
        value = match.group()
        position = match.end()
        if value.isspace() or value.startswith("//"):
            continue
        if value.startswith("/*"):
            if not value.endswith("*/"):
                raise UnsafeDictionary("unterminated comment")
            continue
        quoted = value.startswith('"')
        yield value[1:-1] if quoted else value, quoted, start, position


def tokens(text: str) -> list[tuple[str, bool]]:
    return list(iter_tokens(text))


def contained_file(root: Path, parent: Path, value: str) -> Path:
    value = value.replace("${FOAM_CASE}", str(root)).replace("$FOAM_CASE", str(root))
    if any(character in value for character in ("$", "~", "\\", "\x00")):
        raise UnsafeDictionary("unresolved or external include path")
    path = parent / value
    try:
        relative = path.relative_to(root)
    except ValueError as error:
        raise UnsafeDictionary("external include") from error
    current = root
    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise UnsafeDictionary("symlink input")
    path = path.resolve()
    if not path.is_relative_to(root):
        raise UnsafeDictionary("include escapes case")
    return path


def input_files(case: Path, normalized=None) -> set[Path]:
    if any(parent.is_symlink() for parent in (case, *case.parents)):
        raise UnsafeDictionary("symlink case")
    root = case.resolve()
    files = set()
    active = set()
    normalized = {} if normalized is None else normalized

    def expand(path: Path, inherited=()):
        if path in active:
            raise UnsafeDictionary("cyclic include")
        if not path.is_file():
            raise UnsafeDictionary("missing dictionary or include")
        active.add(path)
        files.add(path)
        text = dictionary_text(path)
        spans = list(token_spans(text))
        entries = [(value, quoted) for value, quoted, start, end in spans]
        expanded = []
        replacements = []
        index = 0
        while index < len(entries):
            value, quoted = entries[index]
            if not quoted and value.startswith("#"):
                if value == "#calc":
                    if index + 1 == len(entries) or not entries[index + 1][1]:
                        raise UnsafeDictionary('calculation must be a numeric expression string')
                    try:
                        literal = calculate(entries[index + 1][0], (*inherited, *expanded))
                    except (ValueError, SyntaxError, ArithmeticError, TypeError, RecursionError) as error:
                        raise UnsafeDictionary('unsafe or invalid numeric calculation') from error
                    replacements.append((spans[index][2], spans[index + 1][3], literal))
                    expanded.extend(tokens(literal))
                    index += 1
                elif value in ("#include", "#includeIfPresent"):
                    directive_index = index
                    index += 1
                    if index == len(entries):
                        raise UnsafeDictionary("missing include path")
                    target = contained_file(root, path.parent, entries[index][0])
                    if target.exists() or value == "#include":
                        child_entries, child_data = expand(target, (*inherited, *expanded))
                        expanded.extend(child_entries)
                        if child_data != target.read_bytes():
                            replacements.append((spans[directive_index][2], spans[index][3],
                                                 '\n' + child_data.decode('utf-8', errors='surrogateescape') + '\n'))
                elif value in ("#includeEtc", "#includeFunc"):
                    index += 1
                    if index == len(entries):
                        raise UnsafeDictionary("missing installed include name")
                    name = entries[index][0]
                    if not re.fullmatch(r"[A-Za-z0-9_./-]+", name) or ".." in Path(name).parts or Path(name).is_absolute():
                        raise UnsafeDictionary("external installed include")
                    if value == "#includeEtc":
                        if not (TRUSTED_ETC / name).is_file():
                            raise UnsafeDictionary("unknown installed include")
                    else:
                        local = contained_file(root, root / "system", name)
                        if local.exists():
                            previous = normalized.get(local)
                            child_entries, child_data = expand(local, (*inherited, *expanded))
                            if previous is not None and previous != child_data:
                                raise UnsafeDictionary('function include has conflicting numeric contexts')
                            expanded.extend(child_entries)
                        elif not any((TRUSTED_ETC / "caseDicts/functions").rglob(name)):
                            raise UnsafeDictionary("unknown installed function")
                    expanded.extend(((value, False), entries[index]))
                    if value == "#includeFunc" and index + 1 < len(entries) and entries[index + 1][0] == "(":
                        depth = 0
                        while index + 1 < len(entries):
                            index += 1
                            argument, argument_quoted = entries[index]
                            depth += int(argument == "(") - int(argument == ")")
                            if not argument_quoted and "#" in argument:
                                raise UnsafeDictionary("executable function argument")
                            key, separator, setting = argument.partition("=")
                            if not argument_quoted and separator and key in TYPE_KEYS + LIB_KEYS:
                                expanded.append((key, False))
                                if setting:
                                    expanded.append((setting.split(",", 1)[0], False))
                            elif argument == "=" and expanded[-1][0] in TYPE_KEYS + LIB_KEYS:
                                pass
                            else:
                                expanded.append((argument, argument_quoted))
                            if depth == 0:
                                break
                elif value in ("#inputMode", "#remove", "#neg", "#if", "#ifeq", "#else", "#elif", "#endif"):
                    expanded.append((value, False))
                else:
                    raise UnsafeDictionary("executable or unknown directive")
            else:
                expanded.append((value, quoted))
            index += 1
        active.remove(path)
        for start, end, literal in reversed(replacements):
            text = text[:start] + literal + text[end:]
        data = path.read_bytes()
        if replacements:
            text = re.sub(r'(\bformat\s+)binary(\s*;)', r'\1ascii\2', text, count=1)
            data = text.encode('utf-8', errors='surrogateescape')
        normalized[path] = data
        return expanded, data

    for relative in CORE_INPUTS + OPTIONAL_INPUTS:
        path = contained_file(root, root, relative)
        if not path.exists():
            continue
        if relative in OPTIONAL_INPUTS and path in files:
            continue
        entries, data = expand(path)
        scalars = {}
        lists = {}
        for index in range(len(entries) - 2):
            if entries[index + 2][0] == ";":
                scalars.setdefault(entries[index][0], set()).add(entries[index + 1][0])
            if entries[index + 1][0] == "(":
                end = index + 2
                while end < len(entries) and entries[end][0] not in ("(", ")", ";", "{", "}"):
                    end += 1
                if end < len(entries) and entries[end][0] == ")":
                    lists.setdefault(entries[index][0], []).append([entry[0] for entry in entries[index + 2:end]])

        def safe_library(value: str, seen: frozenset = frozenset()) -> bool:
            if SAFE_LIB.fullmatch(value):
                return True
            if not value.startswith("$") or value in seen:
                return False
            name = value[1:].strip("{}").split("/")[-1].lstrip("!:")
            choices = [[candidate] for candidate in scalars.get(name, ())] + lists.get(name, [])
            return bool(choices) and all(safe_library(candidate, seen | {value}) for choice in choices for candidate in choice)

        def executable_type(value: str, seen: frozenset = frozenset()) -> bool:
            if value in ("codeStream", "systemCall") or re.fullmatch(r"coded[A-Za-z]*", value):
                return True
            if value.startswith("$") and value not in seen:
                name = value[1:].strip("{}").split("/")[-1].lstrip("!:")
                return any(executable_type(candidate, seen | {value}) for candidate in scalars.get(name, ()))
            return False

        for index, (value, quoted) in enumerate(entries):
            previous = entries[index - 1][0] if index else None
            if previous in TYPE_KEYS and executable_type(value):
                raise UnsafeDictionary("executable runtime type")
            following = entries[index + 1][0] if index + 1 < len(entries) else None
            if value in LIB_KEYS and (previous in (None, ";", "{", "}") or following == "(" or (following or "").startswith("$")):
                if following and following.startswith("$") and safe_library(following):
                    continue
                if index + 1 >= len(entries) or entries[index + 1][0] != "(":
                    raise UnsafeDictionary("nonliteral library list")
                end = index + 2
                while end < len(entries) and entries[end][0] != ")":
                    if not safe_library(entries[end][0]):
                        raise UnsafeDictionary("untrusted library reference")
                    end += 1
                if end == len(entries):
                    raise UnsafeDictionary("unterminated library list")
    return files


def inputs_are_safe(case: Path) -> bool:
    try:
        input_files(case)
    except UnsafeDictionary:
        return False
    return True


def copy_inputs(case: Path, scratch: Path, required=CORE_INPUTS) -> bool:
    normalized = {}
    try:
        files = input_files(case, normalized)
    except UnsafeDictionary:
        return False
    root = case.resolve()
    if not all(root / relative in files for relative in required):
        return False
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    for source in sorted(files):
        target = scratch / source.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(normalized[source].replace(str(root).encode(), str(scratch.resolve()).encode()))
    return True


@contextmanager
def dictionary_case(case: Path):
    with tempfile.TemporaryDirectory(prefix='cwb-dictionary-') as temporary:
        scratch = Path(temporary) / 'case'
        yield scratch if copy_inputs(case, scratch, required=()) else None

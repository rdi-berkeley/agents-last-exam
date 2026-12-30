import ast
import json
from pathlib import Path


def complete(starter, functions):
    for module, replacements in functions.items():
        path = starter / 'src' / 'cwbench' / f'{module}.py'
        lines = path.read_text().splitlines(keepends=True)
        definitions = [node for node in ast.parse(''.join(lines)).body
                       if isinstance(node, ast.FunctionDef) and node.name in replacements]
        if {node.name for node in definitions} != set(replacements):
            raise ValueError(f'Missing starter function in {module}')
        for node in reversed(definitions):
            lines[node.lineno - 1:node.end_lineno] = [replacements[node.name].rstrip() + '\n']
        path.write_text(''.join(lines))


if __name__ == '__main__':
    complete(Path('/home/user/input'), json.loads(Path('assets/starter-functions.json').read_text()))

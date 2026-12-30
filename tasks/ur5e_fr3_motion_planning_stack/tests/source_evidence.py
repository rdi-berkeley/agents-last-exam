import ast
from collections import deque
import json
import os
from pathlib import Path
import re

SKIP_DIRECTORIES = {'.git', '.venv', 'venv', '__pycache__', 'node_modules', 'site-packages',
                    'dist-packages', 'build', 'install', 'log', 'logs'}
MAX_ENTRIES = 60000
MAX_FILES = 4096
MAX_MODULES = 24
MAX_PARSE_BYTES = 262144
MAX_FILE_BYTES = 24000
MAX_SOURCE_BYTES = 144000


def source_index(output):
    root = Path(output).resolve()
    paths = []
    visited = 0
    limited = False
    for directory, subdirs, files in os.walk(root, onerror=lambda error: (_ for _ in ()).throw(error)):
        subdirs[:] = sorted(name for name in subdirs if name not in SKIP_DIRECTORIES and not name.startswith('.'))
        visited += len(subdirs) + len(files)
        for name in sorted(files):
            path = Path(directory) / name
            if path.suffix == '.py' or path.parent == root / 'bin':
                if path.is_file() and path.resolve().is_relative_to(root):
                    paths.append(path.relative_to(root))
            if len(paths) >= MAX_FILES:
                limited = True
                break
        if limited or visited >= MAX_ENTRIES:
            limited = True
            break
    return paths, {'entries_visited': visited, 'indexed_source_files': len(paths), 'index_limited': limited}


def module_targets(module, importer, level, paths):
    components = module.split('.') if module else []
    endings = []
    if components:
        module_path = Path(*components)
        endings = [module_path.with_suffix('.py'), module_path / '__init__.py']
    if level:
        base = importer.parent
        for index in range(level - 1):
            base = base.parent
        wanted = [base / ending for ending in endings] if endings else [base / '__init__.py']
        return [path for path in paths if path in wanted]
    return [path for path in paths if any(path == ending or path.as_posix().endswith('/' + ending.as_posix())
                                         for ending in endings)]


def dependencies(content, relative, paths):
    edges = []
    tree = None
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        pass
    if tree is not None:
        for node in ast.walk(tree):
            imports = []
            if isinstance(node, ast.Import):
                imports = [(alias.name, 0) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ''
                imports = [(module, node.level)]
                imports.extend(('.'.join(filter(None, (module, alias.name))), node.level)
                               for alias in node.names if alias.name != '*')
            elif isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
                function = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
                if function in ('import_module', '__import__') and node.args and isinstance(node.args[0], ast.Constant):
                    value = node.args[0].value
                    if isinstance(value, str):
                        imports = [(value.lstrip('.'), len(value) - len(value.lstrip('.')))]
            for module, level in imports:
                edges.extend((str(relative), str(target), f'import {"." * level}{module}')
                             for target in module_targets(module, relative, level, paths))
    script_text = content if tree is None else '\n'.join(
        argument.value for node in ast.walk(tree) if isinstance(node, ast.Call)
        for argument in ast.walk(node) if isinstance(argument, ast.Constant) and isinstance(argument.value, str))
    for module in re.findall(r'(?:\s-m\s+)([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)', script_text):
        edges.extend((str(relative), str(target), f'python -m {module}')
                     for target in module_targets(module, relative, 0, paths))
    for filename in re.findall(r'([A-Za-z_]\w*(?:/[A-Za-z_]\w*)*\.py)\b', script_text):
        edges.extend((str(relative), str(target), f'script {filename}') for target in paths
                     if target.as_posix() == filename or target.as_posix().endswith('/' + filename))
    return sorted(set(edges)), tree


def source_excerpt(content, tree, budget):
    encoded = content.encode('utf-8')
    if len(encoded) <= budget:
        return content, False
    prefix = encoded[:budget // 3].decode('utf-8', errors='ignore')
    definitions = [] if tree is None else [node for node in ast.walk(tree)
                                           if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    relevant = ('plan', 'search', 'astar', 'rrt', 'compute', 'controller', 'step', 'steer', 'sample', 'neighbor')
    definitions.sort(key=lambda node: (not any(word in node.name.lower() for word in relevant), node.lineno))
    remaining = budget - len(prefix.encode('utf-8')) - 100
    sections = [prefix, '\n[bounded excerpts of implementation definitions; intervening text omitted]\n']
    for node in definitions[:16]:
        if remaining <= 0:
            break
        text = f'\nLINE {node.lineno}:\n' + (ast.get_source_segment(content, node) or '')
        excerpt = text.encode('utf-8')[:remaining].decode('utf-8', errors='ignore')
        sections.append(excerpt)
        remaining -= len(excerpt.encode('utf-8'))
    return ''.join(sections), True


def implementation_evidence(output, stage):
    root = Path(output).resolve()
    paths, inventory = source_index(root)
    entry = 'api/controller_api.py' if stage == 2 else 'api/planner_api.py'
    primary = [Path(entry)]
    if stage == 3:
        primary.append(Path('bin/plan'))
    indexed = set(paths)
    queue = deque(path for path in primary if path in indexed)
    seen = set()
    chunks = []
    graph = []
    omissions = []
    used = 0
    fallback = False
    while len(seen) < MAX_MODULES and used < MAX_SOURCE_BYTES:
        if not queue:
            if fallback:
                break
            fallback = True
            candidates = [path for path in paths if path not in seen and (
                path.parts[0] == f'stage{stage}' or path.parent == Path('bin') or
                any(word in path.as_posix().lower() for word in ('controller', 'planner', 'astar', 'rrt')))]
            priority_words = ('controller', 'trajectory', 'runner') if stage == 2 else ('planner', 'astar', 'rrt')
            queue.extend(sorted(candidates, key=lambda path: (
                not any(word in path.as_posix().lower() for word in priority_words),
                path.parts[0] != f'stage{stage}', path)))
            if not queue:
                break
        relative = queue.popleft()
        if relative in seen:
            continue
        seen.add(relative)
        path = root / relative
        with path.open('rb') as handle:
            data = handle.read(MAX_PARSE_BYTES)
        content = data.decode('utf-8', errors='replace')
        edges, tree = dependencies(content, relative, paths)
        graph.extend(edges)
        for origin, target, relation in reversed(edges):
            if Path(target) not in seen:
                queue.appendleft(Path(target))
        budget = min(MAX_FILE_BYTES, MAX_SOURCE_BYTES - used)
        excerpt, shortened = source_excerpt(content, tree, budget)
        used += len(excerpt.encode('utf-8'))
        if shortened or path.stat().st_size > len(data):
            omissions.append(str(relative))
        calls = [] if tree is None else sorted({ast.unparse(node.func)[:160] for node in ast.walk(tree)
                                               if isinstance(node, ast.Call)})[:64]
        chunks.append(f'IMPLEMENTATION {relative}; bytes={path.stat().st_size}; calls={calls}\n{excerpt}')
    metadata = dict(inventory, selected_modules=[str(path) for path in sorted(seen)],
                    source_bytes=used, excerpted_modules=omissions,
                    pending_modules=sorted({str(path) for path in queue if path not in seen})[:100],
                    omitted_indexed_files=len(indexed - seen), import_edges=graph[:256])
    return ('Static artifact-only implementation evidence. Import edges/call names are evidence, not proof of '
            'execution; inspect actual code and runtime results. Index excludes generated/dependency trees. '
            'Budgets are fixed; omitted or excerpted code is NOT evidence of absent functionality.\n' +
            json.dumps(metadata, ensure_ascii=False) + '\n\n' + '\n\n'.join(chunks))

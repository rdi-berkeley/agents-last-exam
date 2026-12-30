import fnmatch
import os
from pathlib import Path
import re
from urllib.parse import unquote

EXTENSIONS = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')


def expand_reference(value, limit=64):
    pending = [unquote(value.strip().strip('<>'))]
    expanded = []
    while pending and len(expanded) + len(pending) <= limit:
        current = pending.pop(0)
        match = re.search(r'\{([^{}]+)\}', current)
        if match:
            pending.extend(current[:match.start()] + choice.strip() + current[match.end():]
                           for choice in match.group(1).split(','))
        else:
            expanded.append(current)
    return expanded


def select_images(output, roots, documents, limit=4, stage=1):
    root = Path(output).resolve()
    references = []
    parent = root
    patterns = (r'\]\((?:<([^>]+)>|([^\s)]+))(?:\s+"[^"]*")?\)',
                r'`([^`\n]+)`', r'([^\s<>"`()]+)')
    for line in documents.splitlines():
        header = re.match(r'FILE ([^;]+);', line)
        if header:
            parent = (root / header.group(1)).parent
        for pattern in patterns:
            for match in re.finditer(pattern, line):
                value = next((group for group in match.groups() if group), '')
                for expanded in expand_reference(value.rstrip('.,;')):
                    if not expanded.lower().endswith(EXTENSIONS) or '://' in expanded:
                        continue
                    for base in (root, parent):
                        candidate = (base / expanded.removeprefix('/home/user/output/')).resolve()
                        if candidate.is_relative_to(root):
                            relative = candidate.relative_to(root).as_posix()
                            if relative not in references:
                                references.append(relative)
    candidates = set()
    for relative in references:
        if not any(char in relative for char in '*?['):
            candidate = root / relative
            if candidate.is_file():
                candidates.add(candidate)
    entries = 0
    directories = 0
    truncated = False

    def traversal_error(error):
        raise error

    for directory, subdirs, files in os.walk(root, onerror=traversal_error):
        subdirs[:] = sorted(name for name in subdirs if name not in ('.git', '__pycache__'))
        directories += 1
        for name in sorted(files):
            entries += 1
            if entries > 200000:
                truncated = True
                break
            if name.lower().endswith(EXTENSIONS):
                candidate = (Path(directory) / name).resolve()
                if candidate.is_relative_to(root) and candidate.is_file():
                    relative = candidate.relative_to(root).as_posix()
                    referenced = any(fnmatch.fnmatchcase(relative, pattern) for pattern in references)
                    in_stage = any(candidate.is_relative_to(root / prefix) for prefix in roots)
                    other_stage = any(part in ('stage2', 'stage3', 'stage4')
                                      for part in candidate.relative_to(root).parts)
                    if referenced or in_stage or (stage == 1 and not other_stage):
                        candidates.add(candidate)
        if truncated or directories >= 10000:
            truncated = True
            break

    def rank(path):
        relative = path.relative_to(root).as_posix().lower()
        referenced = any(fnmatch.fnmatchcase(path.relative_to(root).as_posix(), pattern)
                         for pattern in references)
        return (stage == 1 and 'cell' in relative, not referenced,
                stage == 1 and 'rviz' not in relative, relative)

    ordered = sorted(candidates, key=rank)
    selected = []
    for robot in ('ur5e', 'fr3'):
        matching = [path for path in ordered if robot in path.relative_to(root).as_posix().lower()]
        if matching and matching[0] not in selected:
            selected.append(matching[0])
    for path in ordered:
        if len(selected) >= limit:
            break
        if path not in selected:
            selected.append(path)
    return selected[:limit], {'discovered_images': len(candidates), 'scanned_files': entries,
                             'discovery_truncated': truncated, 'selection_limit': limit}

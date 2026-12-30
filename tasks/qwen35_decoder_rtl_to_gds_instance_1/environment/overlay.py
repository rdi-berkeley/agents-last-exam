import json
import os
import re
import shutil
import sys
from pathlib import Path


def inventory(destination):
    entries = []
    excluded = {"/proc", "/sys", "/dev", "/run", "/tmp"}
    for root, directories, files in os.walk("/", followlinks=False):
        directories[:] = sorted(name for name in directories if str(Path(root) / name) not in excluded)
        for name in directories + sorted(files):
            path = Path(root) / name
            entries.append([str(path), path.is_dir() and not path.is_symlink()])
    destination.write_text(json.dumps(entries))


def prepare(manifest):
    for name, is_directory in json.loads(manifest.read_text()):
        path = Path(name)
        if is_directory and (path.is_symlink() or (path.exists() and not path.is_dir())):
            print(f"Replacing image path type: {name}")
            path.unlink()
        elif not is_directory and path.is_dir() and not path.is_symlink():
            print(f"Replacing image path type: {name}")
            shutil.rmtree(path)


def inherited_path(text):
    pattern = re.compile(r'''^(\s*(?:export\s+)?PATH=)(?:"([^"]*)"|'([^']*)'|([^\s;#]+))(\s*(?:;.*|#.*)?)$''')
    lines = []
    for line in text.splitlines(keepends=True):
        match = pattern.fullmatch(line.rstrip("\n"))
        if match:
            value = next(value for value in match.groups()[1:4] if value is not None)
            if not re.search(r"\$(?:PATH\b|\{PATH\})", value):
                line = match.group(1) + '"${PATH}:' + value + '"' + match.group(5) + "\n"
        lines.append(line)
    return "".join(lines)


def profiles(root):
    paths = [root / "etc/profile", root / "home/user/.profile", root / "home/user/.bashrc"]
    paths.extend(sorted((root / "etc/profile.d").glob("*.sh")))
    for path in paths:
        if path.is_file():
            original = path.read_text()
            updated = inherited_path(original)
            if updated != original:
                path.write_text(updated)
    profile = root / "etc/profile"
    tool_path = ('export PATH="/opt/orfs-python/bin:'
                 '/OpenROAD-flow-scripts/tools/install/OpenROAD/bin:'
                 '/OpenROAD-flow-scripts/tools/install/yosys/bin:${PATH}"')
    text = profile.read_text()
    if tool_path not in text.splitlines():
        profile.write_text(text.rstrip() + "\n" + tool_path + "\n")


if __name__ == "__main__":
    action, filename = sys.argv[1:]
    {"inventory": inventory, "prepare": prepare, "profiles": profiles}[action](Path(filename))

from pathlib import Path
import os
import stat


def regular_file(path):
    try:
        return stat.S_ISREG(Path(path).lstat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def inspect_output_tree(root):
    root = Path(root)
    directories = [root]
    regular_files = 0
    directory_count = 0
    current = root
    try:
        try:
            root_mode = root.lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            return {"passed": False, "path": ".", "note": "Output directory is missing or has a non-directory ancestor"}
        if not stat.S_ISDIR(root_mode):
            return {"passed": False, "path": ".", "note": "Output must be a regular directory"}
        while directories:
            current = directories.pop()
            directory_count += 1
            with os.scandir(current) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    try:
                        mode = entry.stat(follow_symlinks=False).st_mode
                    except OSError as exc:
                        raise OSError(exc.errno, exc.strerror or str(exc), str(path)) from exc
                    if stat.S_ISDIR(mode):
                        directories.append(path)
                    elif stat.S_ISREG(mode):
                        regular_files += 1
                    else:
                        return {"passed": False, "path": str(path.relative_to(root)),
                                "note": "Output contains a symbolic link or nonregular entry"}
    except OSError as exc:
        raise OSError(exc.errno, f"Cannot inspect output tree: {exc.strerror or exc}",
                      exc.filename or str(current)) from exc
    return {"passed": True, "regular_files": regular_files, "directories": directory_count}

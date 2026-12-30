from contextlib import contextmanager
from pathlib import Path
import shutil
import tempfile
import xml.etree.ElementTree as ET


class InspectionWorkspace:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()

    def path(self, original):
        return self.directory / Path(original).resolve().relative_to("/")

    def relocate(self, source):
        for prefix in ("/vsizip/", "/vsitar/", "/vsigzip/"):
            if source.startswith(prefix):
                return prefix + self.relocate(source[len(prefix):])
        if not source.startswith("/") or source.startswith("/vsimem/"):
            return source
        original = Path(source)
        if original.is_relative_to(self.directory):
            return source
        return str(self.path(original))

    def copy_tree(self, source):
        destination = self.path(source)
        if source.is_dir():
            shutil.copytree(source, destination)
        else:
            destination.mkdir(parents=True)
        for path in destination.rglob("*"):
            if not path.is_file() or path.suffix.lower() != ".vrt":
                continue
            try:
                document = ET.parse(path)
            except ET.ParseError:
                continue
            changed = False
            for element in document.iter():
                if element.tag in {"SourceFilename", "SourceDataset", "SrcDataSource"} and element.text:
                    relocated = self.relocate(element.text)
                    if relocated != element.text:
                        element.text = relocated
                        changed = True
            if changed:
                document.write(path, encoding="utf-8", xml_declaration=True)
        return destination


@contextmanager
def inspection_workspace(root, public, scratch):
    if not public.is_dir():
        raise RuntimeError("Public case directory is unavailable")
    with tempfile.TemporaryDirectory(prefix="inspection-", dir=scratch) as directory:
        workspace = InspectionWorkspace(directory)
        workspace.root = workspace.copy_tree(root)
        workspace.public = workspace.copy_tree(public)
        yield workspace

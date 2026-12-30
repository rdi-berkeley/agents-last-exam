import stat
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import PurePosixPath

from nrrd_content import InvalidNrrd, inspect_stream


def inspect_segmentation_header(path):
    with path.open("rb") as stream:
        return inspect_stream(stream)


def local_path(name):
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and ":" not in name and "\\" not in name


def inspect_bundle(path):
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if len(names) != len(entries):
                return False, "Duplicate archive entries"
            for entry in entries:
                mode = entry.external_attr >> 16
                if not local_path(entry.filename) or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                    return False, "Unsafe or nonordinary archive member"
            scenes = [name for name in names if name.lower().endswith(".mrml")]
            if len(scenes) != 1:
                return False, "Expected one embedded MRML scene"
            scene_path = PurePosixPath(scenes[0])
            document = ET.fromstring(archive.read(scenes[0]))
            storage_nodes = {}
            for element in document.iter():
                if "Storage" not in element.tag:
                    continue
                storage_nodes[element.get("id")] = element
                for key, value in element.attrib.items():
                    if key.lower().startswith("uri") and value:
                        return False, "External URI storage"
                    if key == "fileName" or key.startswith("fileListMember"):
                        if value and (not local_path(value) or str(scene_path.parent / value) not in names):
                            return False, "Storage is not embedded: " + value
            for node_name in ("CT", "InitialSegmentation", "FinalSegmentation"):
                nodes = [element for element in document.iter() if element.get("name") == node_name]
                if len(nodes) != 1:
                    return False, "Missing/duplicate node: " + node_name
                references = {}
                for part in nodes[0].get("references", "").split(";"):
                    if ":" in part:
                        key, value = part.split(":", 1)
                        references[key] = value
                storage_id = references.get("storage") or nodes[0].get("storageNodeRef")
                storage = storage_nodes.get(storage_id)
                if storage is None or not storage.get("fileName"):
                    return False, "Required node has no embedded storage: " + node_name
                stored_path = scene_path.parent / storage.get("fileName")
                if stored_path.suffix.lower() in (".nrrd", ".nhdr"):
                    def resolve_payload(name):
                        member = str(stored_path.parent / name)
                        if not local_path(name) or member not in names:
                            raise InvalidNrrd("Detached payload is not embedded: " + name)
                        return archive.open(member)
                    with archive.open(str(stored_path)) as stream:
                        valid, reason = inspect_stream(stream, resolve_payload)
                    if not valid:
                        return False, node_name + ": " + reason
            return True, "All required nodes have embedded local storage"
    except (zipfile.BadZipFile, zlib.error, ET.ParseError, UnicodeError) as error:
        return False, "Unreadable MRB: " + str(error)

from pathlib import PurePosixPath
from xml.etree import ElementTree
import zipfile


def check_bundle(path):
    try:
        with zipfile.ZipFile(path) as bundle:
            members = bundle.namelist()
            if len(members) != len(set(members)):
                return False
            for item in bundle.infolist():
                member = PurePosixPath(item.filename)
                if member.is_absolute() or '..' in member.parts or ':' in item.filename or '\\' in item.filename:
                    return False
                if (item.external_attr >> 16) & 0o170000 == 0o120000:
                    return False
            scenes = [PurePosixPath(member) for member in members if member.endswith('.mrml')]
            if len(scenes) != 1:
                return False
            root = scenes[0].parent
            for element in ElementTree.fromstring(bundle.read(scenes[0].as_posix())).iter():
                if not element.tag.endswith('Storage'):
                    continue
                for key, value in element.attrib.items():
                    if value and key.lower().startswith('uri'):
                        return False
                    if value and (key == 'fileName' or key.startswith('fileListMember')):
                        relative = PurePosixPath(value.replace('\\', '/'))
                        if relative.is_absolute() or ':' in value or '..' in relative.parts:
                            return False
                        if (root / relative).as_posix() not in members:
                            return False
            return True
    except (zipfile.BadZipFile, ElementTree.ParseError, UnicodeError, ValueError, EOFError):
        return False

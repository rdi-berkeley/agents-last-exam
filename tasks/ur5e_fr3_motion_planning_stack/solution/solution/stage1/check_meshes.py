#!/usr/bin/env python3
"""Resolve every mesh URI of a URDF (package:// via the ament index, file://) and report whether the file exists."""
import json
import os
import sys
import xml.etree.ElementTree as ET

from ament_index_python.packages import get_package_share_directory

out = []
for m in sorted({e.get('filename') for e in ET.parse(sys.argv[1]).getroot().iter('mesh')}):
    if m.startswith('package://'):
        pkg, _, rel = m[len('package://'):].partition('/')
        path = os.path.join(get_package_share_directory(pkg), rel)
    elif m.startswith('file://'):
        path = m[len('file://'):]
    else:
        path = m
    out.append({'uri': m, 'path': path, 'exists': os.path.isfile(path)})
json.dump({'meshes': out, 'all_resolved': all(x['exists'] for x in out) and bool(out)}, sys.stdout, indent=1)
sys.exit(0 if out and all(x['exists'] for x in out) else 1)
